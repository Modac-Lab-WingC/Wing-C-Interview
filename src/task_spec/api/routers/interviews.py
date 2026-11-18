"""채용담당자 대화 → 공고 확인 → 과제 승인 → 평가팀 인계."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, Field

from task_spec.api.deps import OntologyDep, PostingsDep, get_postings
from task_spec.api.errors import DomainError, PostingNotFound, ServiceUnavailable
from task_spec.api.routers.postings import ConfirmRequest, confirm_posting, suggest_posting
from task_spec.interview_incidents import prepare_incident, reset_incident, validate_incident
from task_spec.interviews import (
    GeneralQuestion,
    InterviewSpec,
    JDDraftInput,
    JDDraftOutput,
    ProjectTags,
    ResultRubric,
    ResultRubricDraftInput,
    ResultRubricDraftOutput,
    TargetedQuestion,
    TeamContext,
    jd_warnings,
    parse_project,
    posting_team_context,
    questions_for,
    render_jd,
    sanitize_interview_text,
    validate_result_rubrics,
)
from task_spec.llm import SchemaViolation, TransientLLMError
from task_spec.llm.client import EmptyResponse
from task_spec.ontology.queries import evidence, posting_lines, posting_profile
from task_spec.postings.store import is_provisional, provisional_profile
from task_spec.prompting import assemble
from task_spec.schemas import PostingProfile, Provenance, PublicIncident, TaskItem
from task_spec.schemas.interview_incident import IncidentInterviewInput, IncidentInterviewOutput
from task_spec.spec.build import build_common
from task_spec.spec.common import plan_common
from task_spec.spec.draft import FLAG_DRAFT_FAILED, FLAG_DRAFT_INVALID, apply, draft_task
from task_spec.spec.slots import build_slots

router = APIRouter(prefix="/interviews", tags=["recruiter-interviews"])
handoff_router = APIRouter(prefix="/evaluation/specs", tags=["evaluation-handoff"])

_JD_QUESTIONS = (
    "이 역할을 채용하는 목적과 입사 후 해결할 문제를 알려주세요.",
    "담당할 업무와 책임 범위를 구체적으로 알려주세요.",
    "필수 조건과 우대 조건의 근거를 구분해 알려주세요. 미확정 조건은 미정이라고 답해도 됩니다.",
)
_TEAM_QUESTIONS = {
    "expected_outcome_90_days": (
        "입사 후 90일 안에 어떤 결과가 나오면 채용을 잘했다고 판단하나요? "
        "개인·고객 정보 없이 확인할 산출물이나 지표를 알려주세요. 미정이면 미정이라고 답해도 됩니다."
    ),
    "decision_situation": (
        "새 팀원이 맡을 일 중 팀에서 실제로 판단이 갈렸던 상황 한 가지를 알려주세요. "
        "어떤 선택지가 있었고, 시간·인력·권한 등 어떤 제약 아래 무엇을 기준으로 결정했나요? "
        "실명과 고객 정보는 빼 주세요. 공유할 사례가 없으면 미정이라고 답해도 됩니다."
    ),
}
_PROMPTS = (*_JD_QUESTIONS, *_TEAM_QUESTIONS.values())
_PROJECT_INTRO = "평가할 업무 상황에 맞는 실제 사례나 공개 사례를 선택해 주세요."
TEAM_DECISION_DELIVERABLE = (
    "주어진 제약 아래 선택한 조치, 선택 근거, 계획을 바꿀 조건을 담은 실행 계획"
)


class InterviewInvalid(DomainError):
    code = "interview_invalid"
    status_code = 422


class InterviewMissing(DomainError):
    code = "interview_not_found"
    status_code = 404


class InterviewConflict(DomainError):
    code = "interview_conflict"
    status_code = 409


class ServiceUnauthorized(DomainError):
    code = "service_unauthorized"
    status_code = 401


class StartRequest(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)


class RegisteredPostingStartRequest(BaseModel):
    posting_id: str = Field(min_length=1, max_length=300)


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    revision: int = Field(ge=1)


class JDConfirmRequest(BaseModel):
    text: str = Field(min_length=20, max_length=40000)
    revision: int = Field(ge=1)


class PostingConfirmRequest(ConfirmRequest):
    revision: int = Field(ge=1)


class ProjectRequest(BaseModel):
    text: str = Field(max_length=20000)
    revision: int = Field(ge=1)


class IncidentSourceRequest(BaseModel):
    source: Literal["known_problem", "public_fixed"]
    revision: int = Field(ge=1)


class IncidentConfirmRequest(BaseModel):
    incident: PublicIncident
    reviewer: str = Field(min_length=1, max_length=200)
    revision: int = Field(ge=1)


class SelectionRequest(BaseModel):
    competency_ids: list[str] = Field(min_length=2, max_length=3)
    revision: int = Field(ge=1)


class RevisionRequest(BaseModel):
    target: Literal["jd", "project", "incident", "common", "questions", "rubrics", "all"]
    revision: int = Field(ge=1)
    note: str = Field(min_length=1, max_length=1000)
    text: str | None = Field(default=None, max_length=40000)
    task: TaskItem | None = None
    general_questions: list[GeneralQuestion] | None = None
    targeted_questions: list[TargetedQuestion] | None = None


class AnswersRequest(BaseModel):
    answers: dict[str, str]
    revision: int = Field(ge=1)


class RubricsRequest(BaseModel):
    result_rubrics: list[ResultRubric] = Field(min_length=1)
    revision: int = Field(ge=1)


class ApproveRequest(BaseModel):
    reviewer: str = Field(min_length=1, max_length=200)
    revision: int = Field(ge=1)


def _store(request: Request):
    store = getattr(request.app.state, "interview_store", None)
    if store is None:
        raise ServiceUnavailable("인터뷰 저장소가 준비되지 않았습니다")
    return store


async def _load(request: Request, interview_id: str) -> dict[str, Any]:
    row = await _store(request).get(interview_id)
    if row is None:
        raise InterviewMissing("인터뷰를 찾을 수 없습니다")
    # 기존 승인 판본은 보존하고, 확인 절차가 없던 작업본만 사례 인터뷰로 되돌린다.
    state = row["state"]
    if state["stage"] in ("competencies", "task_review") and not state.get("incident_confirmed"):
        state["stage"] = "incident_interview"
    return row


async def _save(
    request: Request, row: dict[str, Any], revision: int, state: dict[str, Any]
) -> dict[str, Any]:
    if row["revision"] != revision:
        raise InterviewConflict("인터뷰 판본이 바뀌었습니다. 새로고침 후 다시 시도해 주세요")
    updated = await _store(request).save(row["id"], revision, state)
    if updated is None:
        raise InterviewConflict("인터뷰 판본이 바뀌었습니다. 새로고침 후 다시 시도해 주세요")
    return _view(updated)


def _view(row: dict[str, Any]) -> dict[str, Any]:
    return {"interview_id": row["id"], "revision": row["revision"], **row["state"]}


def _require(state: dict[str, Any], *stages: str) -> None:
    if state["stage"] not in stages:
        raise InterviewConflict(f"현재 단계에서는 이 작업을 할 수 없습니다 ({state['stage']})")


def _expect_revision(row: dict[str, Any], revision: int) -> None:
    if row["revision"] != revision:
        raise InterviewConflict("인터뷰 판본이 바뀌었습니다. 새로고침 후 다시 시도해 주세요")


def _incident_digest(incident: PublicIncident) -> str:
    return hashlib.sha256(incident.model_dump_json().encode()).hexdigest()


def _has_registered_context(state: dict[str, Any]) -> bool:
    return bool(
        state.get("registered_posting") and (state.get("jd_text") or state.get("team_context"))
    )


async def _incident_turn(request: Request, interview_id: str, state: dict[str, Any]) -> None:
    ctx = getattr(request.app.state, "postings", None)
    if ctx is None or ctx.llm is None or ctx.prompts is None:
        raise ServiceUnavailable("사례 인터뷰 생성기가 준비되지 않았습니다")
    if not state.get("incident_sub"):
        profile = await _profile(
            request, getattr(request.app.state, "ontology", None), state["posting_id"]
        )
        state["incident_sub"] = profile.sub
    if not state["incident_sub"]:
        raise InterviewInvalid("사례를 작성할 직군을 먼저 확인해 주세요")
    try:

        def safe(text: str) -> str:
            return sanitize_interview_text(text, company=state["company"])

        context = {
            "brief": [safe(t) for t in state.get("brief", [])[: len(_JD_QUESTIONS)]],
            "project": {k: safe(v) for k, v in state["project"].items()},
            "jd_text": safe(state.get("jd_text") or ""),
        }
        if state.get("registered_posting"):
            context["brief"] = [safe(t) for t in (state.get("team_context") or {}).values() if t]
        conversation = [
            {"role": m["role"], "text": safe(m["text"])} for m in state.get("incident_messages", [])
        ]
        result = await ctx.llm.call(
            assemble(
                ctx.prompts.get("interview_incident"),
                IncidentInterviewInput(
                    sub=state["incident_sub"],
                    context_json=json.dumps(context, ensure_ascii=False),
                    conversation_json=json.dumps(conversation, ensure_ascii=False),
                ),
                ontology_version=ctx.lists.version,
            ),
            IncidentInterviewOutput,
        )
        source = "\n".join(
            [
                *context["brief"],
                *context["project"].values(),
                context["jd_text"],
                *(m["text"] for m in conversation if m["role"] == "user"),
            ]
        )
        draft, missing, question = prepare_incident(
            result.parsed,
            interview_id=interview_id,
            sub=state["incident_sub"],
            source=source,
            company=state["company"],
        )
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        raise ServiceUnavailable(
            "사례를 정리하지 못했습니다. 마지막 저장 상태에서 답변을 보완해 다시 시도해 주세요"
        ) from exc
    state.update(
        incident_draft=draft.model_dump(mode="json") if draft else None,
        incident_confirmed=None,
        incident_confirmation=None,
        incident_source="known_problem",
        incident_evidence=result.parsed.evidence,
        incident_missing=missing,
        incident_messages=conversation,
        spec=None,
        result_rubrics_confirmed=False,
        competency_ids=[],
        stage="incident_review" if draft else "incident_interview",
    )
    state["incident_provenance"] = [
        *state.get("incident_provenance", []),
        result.provenance.model_dump(mode="json"),
    ]
    if question:
        state["incident_messages"].append({"role": "assistant", "text": question})


async def _provisional_posting(
    request: Request, posting_id: str
) -> tuple[PostingProfile, list[dict[str, Any]]]:
    ctx = get_postings(request)
    row = await ctx.store.get_provisional(posting_id)
    if row is None:
        raise PostingNotFound(posting_id)
    return provisional_profile(row, ctx.lists), row["lines"]


async def _profile(request: Request, ontology: OntologyDep, posting_id: str) -> PostingProfile:
    if is_provisional(posting_id):
        profile, _ = await _provisional_posting(request, posting_id)
        return profile
    if ontology is not None:
        profile = await posting_profile(ontology, posting_id)
        if profile is not None:
            return profile
    raise PostingNotFound(posting_id)


async def _registered_start(
    request: Request, ontology: OntologyDep, posting_id: str
) -> dict[str, Any]:
    if is_provisional(posting_id):
        profile, lines = await _provisional_posting(request, posting_id)
    else:
        profile = await _profile(request, ontology, posting_id)
        assert ontology is not None
        lines = await posting_lines(ontology, posting_id)
    if not profile.sub:
        raise InterviewInvalid("문항 출제에 사용할 직군이 등록된 공고를 선택해 주세요")

    company = profile.company or ""
    safe_lines = []
    for line in lines:
        text = line.get("text")
        if isinstance(text, str):
            try:
                safe_lines.append(sanitize_interview_text(text, company=company))
            except ValueError:
                continue
    jd_text = "\n".join(safe_lines)[:40000]
    context = posting_team_context(jd_text).model_dump(mode="json", exclude_none=True)
    questions = [field for field in _TEAM_QUESTIONS if field not in context]
    return {
        "stage": "brief" if questions else "project",
        "company": company,
        "title": profile.position_name or profile.posting_id,
        "messages": [
            {
                "role": "assistant",
                "text": _TEAM_QUESTIONS[questions[0]] if questions else _PROJECT_INTRO,
            }
        ],
        "jd_text": jd_text,
        "posting_id": profile.posting_id,
        "incident_sub": profile.sub,
        "registered_posting": {"question_fields": questions},
        "team_context": context or None,
    }


async def _competencies(
    ontology: OntologyDep, profile: PostingProfile
) -> tuple[list[Any], list[Any]]:
    if ontology is None:
        raise ServiceUnavailable("온톨로지가 준비되지 않았습니다")
    matches = await evidence(
        ontology,
        profile.competency_ids,
        sub=profile.sub or "",
        industry_id=profile.industry_id or "",
        secondary_sub=profile.secondary_sub,
        in_pilot=profile.in_pilot,
    )
    supported = {e.competency_id for e in matches if any(u.n_criteria for u in e.ncs_units)}
    available = [c for c in profile.competencies if c.competency_id in supported]
    return available, matches


@router.post("", status_code=201)
async def start(
    body: RegisteredPostingStartRequest | StartRequest, request: Request, ontology: OntologyDep
) -> dict[str, Any]:
    state = {
        "brief": [],
        "jd_text": None,
        "posting_id": None,
        "project": ProjectTags().model_dump(),
        "competency_ids": [],
        "spec": None,
        "review_note": None,
        "result_rubrics_confirmed": False,
    }
    reset_incident(state)
    if isinstance(body, RegisteredPostingStartRequest):
        state.update(await _registered_start(request, ontology, body.posting_id))
    else:
        state.update(
            stage="brief",
            company=body.company,
            title=body.title,
            messages=[{"role": "assistant", "text": _PROMPTS[0]}],
        )
    return _view(await _store(request).create(state))


@router.get("/{interview_id}")
async def get_interview(interview_id: str, request: Request) -> dict[str, Any]:
    return _view(await _load(request, interview_id))


@router.get("/{interview_id}/posting-options")
async def posting_options(interview_id: str, request: Request, postings: PostingsDep):
    row = await _load(request, interview_id)
    _require(row["state"], "posting_review")
    return {
        "subs": [
            {"id": key, "label": value["label"]} for key, value in postings.lists.subs.items()
        ],
        "industries": [
            {"id": key, "label": value} for key, value in postings.lists.industries.items()
        ],
    }


@router.post("/{interview_id}/messages")
async def message(interview_id: str, body: MessageRequest, request: Request) -> dict[str, Any]:
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "brief", "incident_interview", "incident_review")
    if state["stage"] != "brief":
        try:
            text = sanitize_interview_text(body.text, company=state["company"])
        except ValueError as exc:
            raise InterviewInvalid(str(exc)) from None
        if not text:
            raise InterviewInvalid("빈 답변은 저장할 수 없습니다")
        state["incident_messages"] = [
            *state.get("incident_messages", []),
            {"role": "user", "text": text},
        ]
        await _incident_turn(request, interview_id, state)
        return await _save(request, row, body.revision, state)
    text = body.text.strip()
    registered = state.get("registered_posting")
    if registered or len(state["brief"]) >= len(_JD_QUESTIONS):
        try:
            text = sanitize_interview_text(text, company=state["company"])
        except ValueError as exc:
            raise InterviewInvalid(str(exc)) from None
    if not text:
        raise InterviewInvalid("빈 답변은 저장할 수 없습니다")
    brief = [*state["brief"], text]
    messages = [*state["messages"], {"role": "user", "text": text}]
    if registered:
        fields = registered["question_fields"]
        context = {**(state.get("team_context") or {})}
        if text not in ("미정", "아직 미정"):
            context[fields[len(brief) - 1]] = text
        state["team_context"] = context or None
        if len(brief) < len(fields):
            next_question = _TEAM_QUESTIONS[fields[len(brief)]]
        else:
            state["stage"] = "project"
            next_question = _PROJECT_INTRO
        messages.append({"role": "assistant", "text": next_question})
    elif len(brief) < len(_PROMPTS):
        messages.append({"role": "assistant", "text": _PROMPTS[len(brief)]})
    else:
        ctx = getattr(request.app.state, "postings", None)
        if ctx is None or ctx.llm is None or ctx.prompts is None:
            raise ServiceUnavailable("공고 생성기가 준비되지 않았습니다")
        template = ctx.prompts.get("recruiter_jd")
        inp = JDDraftInput(
            company=state["company"],
            title=state["title"],
            hiring_purpose=brief[0],
            responsibilities=brief[1],
            requirements=brief[2],
        )
        try:
            result = await ctx.llm.call(
                assemble(template, inp, ontology_version=ctx.lists.version), JDDraftOutput
            )
        except (SchemaViolation, EmptyResponse, TransientLLMError) as exc:
            raise ServiceUnavailable("공고 초안을 만들지 못했습니다. 다시 시도해 주세요") from exc
        state["jd_text"] = render_jd(result.parsed)
        state["jd_warnings"] = (
            jd_warnings(state["jd_text"], brief[: len(_JD_QUESTIONS)]) + result.parsed.questions
        )
        outcome, decision = (None if answer == "미정" else answer for answer in brief[-2:])
        team_context = TeamContext(expected_outcome_90_days=outcome, decision_situation=decision)
        state["team_context"] = (
            team_context.model_dump(mode="json") if outcome or decision else None
        )
        state["stage"] = "jd_review"
        messages.append(
            {
                "role": "assistant",
                "text": "공고 초안을 만들었습니다. 사실과 필수·우대 조건을 확인하고 문안을 확정해 주세요.",
            }
        )
    state["brief"] = brief
    state["messages"] = messages
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/jd")
async def confirm_jd(
    interview_id: str, body: JDConfirmRequest, request: Request, postings: PostingsDep
):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "jd_review")
    warnings = jd_warnings(body.text, state["brief"])
    if warnings:
        raise InterviewInvalid("; ".join(warnings))
    result = await suggest_posting(
        request.app.state.settings,
        postings,
        company=state["company"],
        title=state["title"],
        text=body.text,
    )
    state["jd_text"] = body.text
    state["suggestion"] = result.model_dump(mode="json")
    state["stage"] = "posting_review"
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/posting")
async def confirm_interview_posting(
    interview_id: str,
    body: PostingConfirmRequest,
    request: Request,
    postings: PostingsDep,
):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "posting_review")
    if body.suggestion_id != state["suggestion"]["suggestion_id"]:
        raise InterviewInvalid("이 인터뷰의 공고 추천 결과가 아닙니다")
    result = await confirm_posting(body, postings)
    state["posting_id"] = result.posting_id
    state["incident_sub"] = body.sub
    state["stage"] = "project"
    state["messages"].append(
        {
            "role": "assistant",
            "text": "공고를 등록했습니다. 프로젝트와 실제 장애 사례를 자유롭게 설명해 주세요. 부족한 정보는 이어서 질문합니다.",
        }
    )
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/project")
async def set_project(interview_id: str, body: ProjectRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(
        state,
        "project",
        "incident_interview",
        "incident_review",
        "competencies",
        "task_review",
        "approved",
    )
    try:
        state["project"] = parse_project(
            sanitize_interview_text(body.text, company=state["company"])
        ).model_dump()
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    reset_incident(state)
    state["stage"] = "incident_interview"
    if body.text.strip() or _has_registered_context(state):
        await _incident_turn(request, interview_id, state)
    return await _save(request, row, body.revision, state)


@router.get("/{interview_id}/competencies")
async def competency_preview(interview_id: str, request: Request, ontology: OntologyDep):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "competencies", "task_review", "approved")
    profile = await _profile(request, ontology, state["posting_id"])
    available, matches = await _competencies(ontology, profile)
    plan = plan_common(profile, matches)
    return {
        "ontology_version": profile.ontology_version,
        "competencies": [
            {
                "competency_id": c.competency_id,
                "label": c.label,
                "primary": c.primary,
                "ncs_units": [
                    u.model_dump()
                    for e in matches
                    if e.competency_id == c.competency_id
                    for u in e.ncs_units
                    if u.n_criteria
                ],
            }
            for c in available
        ],
        "suggested_ids": [c.competency_id for c in plan.competencies],
    }


@router.post("/{interview_id}/competencies")
async def select_competencies(
    interview_id: str,
    body: SelectionRequest,
    request: Request,
    ontology: OntologyDep,
):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "competencies")
    profile = await _profile(request, ontology, state["posting_id"])
    available, _ = await _competencies(ontology, profile)
    if len(set(body.competency_ids)) != len(body.competency_ids) or not set(
        body.competency_ids
    ) <= {c.competency_id for c in available}:
        raise InterviewInvalid("수행준거 근거가 있는 공고 역량 2~3개를 고르세요")
    state["competency_ids"] = body.competency_ids
    return await _save(request, row, body.revision, state)


def _incident(
    state: dict[str, Any],
) -> tuple[PublicIncident, Literal["public_fixed", "known_problem"]]:
    confirmation = state.get("incident_confirmation")
    if not state.get("incident_confirmed") or not confirmation:
        raise InterviewInvalid("사례 JSON을 담당자가 먼저 확인해야 합니다")
    incident = PublicIncident.model_validate(state["incident_confirmed"])
    source = state.get("incident_source")
    if source not in ("public_fixed", "known_problem") or confirmation.get(
        "sha256"
    ) != _incident_digest(incident):
        raise InterviewInvalid("사례 확인본이 바뀌었습니다. 다시 확인해 주세요")
    return incident, source


@router.post("/{interview_id}/incident/source")
async def select_incident_source(interview_id: str, body: IncidentSourceRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(
        state,
        "project",
        "incident_interview",
        "incident_review",
        "competencies",
        "task_review",
        "approved",
    )
    if not state.get("incident_sub"):
        profile = await _profile(
            request, getattr(request.app.state, "ontology", None), state["posting_id"]
        )
        state["incident_sub"] = profile.sub
    messages = state.get("incident_messages", [])
    provenance = state.get("incident_provenance", [])
    reset_incident(state)
    state.update(incident_messages=messages, incident_provenance=provenance)
    if body.source == "known_problem":
        state["stage"] = "incident_interview"
        if messages or any(state["project"].values()) or _has_registered_context(state):
            await _incident_turn(request, interview_id, state)
    else:
        sub = state.get("incident_sub")
        if not sub:
            raise InterviewInvalid("사례를 사용할 직군을 먼저 확인해 주세요")
        path = Path(request.app.state.settings.incidents_dir) / f"{sub}.json"
        try:
            fixed = PublicIncident.model_validate_json(
                await asyncio.to_thread(path.read_text, "utf-8")
            )
        except (OSError, ValueError) as exc:
            raise ServiceUnavailable("이 직군의 공개 사례를 읽을 수 없습니다") from exc
        state.update(
            incident_draft=fixed.model_dump(mode="json"),
            incident_source="public_fixed",
            stage="incident_review",
        )
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/incident/confirm")
async def confirm_incident(interview_id: str, body: IncidentConfirmRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "incident_review")
    draft = PublicIncident.model_validate(state["incident_draft"])
    source = state["incident_source"]
    if not body.reviewer.strip():
        raise InterviewInvalid("사례 확인자를 입력해 주세요")
    if source == "public_fixed":
        if body.incident != draft:
            raise InterviewInvalid("공개 사례를 수정하려면 인터뷰 사례로 다시 작성해 주세요")
        incident = draft
    else:
        identity = ("incident_id", "sub", "org", "url", "published", "source_lang", "verified")
        if any(getattr(body.incident, k) != getattr(draft, k) for k in identity):
            raise InterviewInvalid("사례 ID·직군·출처와 원문 검증 상태는 변경할 수 없습니다")
        if state.get("incident_missing"):
            raise InterviewInvalid("부족한 사례 정보를 먼저 확인해 주세요")
        try:
            incident = validate_incident(body.incident, company=state["company"])
        except ValueError as exc:
            raise InterviewInvalid(str(exc)) from None
    state.update(
        incident_draft=incident.model_dump(mode="json"),
        incident_confirmed=incident.model_dump(mode="json"),
        incident_confirmation={
            "reviewer": body.reviewer.strip(),
            "at": datetime.now(UTC).isoformat(),
            "revision": body.revision,
            "sha256": _incident_digest(incident),
        },
        spec=None,
        result_rubrics_confirmed=False,
        competency_ids=[],
        stage="competencies",
    )
    return await _save(request, row, body.revision, state)


async def draft_result_rubrics(
    tasks: list[TaskItem],
    llm: Any,
    prompts: Any,
    ontology_version: str,
    *,
    team_context: TeamContext | None = None,
) -> tuple[list[ResultRubric], Provenance]:
    data = [
        {
            "task_id": task.task_id,
            "title": task.title,
            "scenario": task.scenario,
            "deliverables": task.deliverables,
            "max_requests": task.max_requests,
            "invariant": task.invariant,
            "traps": [trap.model_dump() for trap in task.traps],
            "artifacts": [
                {
                    "artifact_id": a.artifact_id,
                    "title": a.title,
                    "role": a.role,
                    "content": a.content if a.role == "key" else a.content[:400],
                }
                for a in task.artifacts
            ],
        }
        for task in tasks
    ]
    if team_context is not None:
        context_json = team_context.model_dump(mode="json")
        for task, item in zip(tasks, data, strict=True):
            if task.track == "common":
                item["team_context"] = context_json
    prompt_id = "interview_result_rubric" if team_context is not None else "result_rubric"
    try:
        result = await llm.call(
            assemble(
                prompts.get(prompt_id),
                ResultRubricDraftInput(tasks_json=json.dumps(data, ensure_ascii=False)),
                ontology_version=ontology_version,
            ),
            ResultRubricDraftOutput,
        )
        rubrics = result.parsed.result_rubrics
        validate_result_rubrics(tasks, rubrics)
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        raise ServiceUnavailable(
            "결과 평가 루브릭을 만들지 못했습니다. 다시 시도해 주세요"
        ) from exc
    return rubrics, result.provenance


@router.post("/{interview_id}/generate")
async def generate(
    interview_id: str, body: SelectionRequest, request: Request, ontology: OntologyDep
):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "competencies", "task_review")
    if state["competency_ids"] != body.competency_ids:
        raise InterviewInvalid("먼저 확정한 역량과 생성 요청이 다릅니다")
    ctx = getattr(request.app.state, "postings", None)
    if ontology is None or ctx is None or ctx.llm is None or ctx.prompts is None:
        raise ServiceUnavailable("과제 생성기가 준비되지 않았습니다")
    profile = await _profile(request, ontology, state["posting_id"])
    _, matches = await _competencies(ontology, profile)
    selected = set(body.competency_ids)
    profile = profile.model_copy(
        update={"competencies": [c for c in profile.competencies if c.competency_id in selected]}
    )
    matches = [e for e in matches if e.competency_id in selected]
    project = ProjectTags.model_validate(state["project"])
    incident, source = _incident(state)
    team_context = (
        TeamContext.model_validate(state["team_context"]) if state.get("team_context") else None
    )
    built = await build_common(
        profile,
        matches,
        task_id=f"{interview_id}-common-{row['revision']}",
        ontology_version=profile.ontology_version,
        ontology=ontology,
        incidents={profile.sub or "": incident},
    )
    if built.task is None or built.ctx is None:
        raise InterviewInvalid("선택 역량의 과제 근거가 부족합니다")
    result = await draft_task(
        built.ctx,
        llm=ctx.llm,
        prompts=ctx.prompts,
        reviewer_note=state.get("review_note"),
        task="draft_interview_task" if team_context is not None else "draft_task",
        extra_input={"team_context": team_context.model_dump_json()} if team_context else None,
    )
    if result.output is None:
        raise ServiceUnavailable("과제 초안을 만들지 못했습니다. 다시 시도해 주세요")
    task = apply(built.task, result)
    if team_context and team_context.decision_situation:
        task.deliverables.append(TEAM_DECISION_DELIVERABLE)
    if task.behavioral_anchors is None:
        raise InterviewInvalid("평가 행동 기준이 생성되지 않아 명세를 승인할 수 없습니다")
    if {c.competency_id for c in task.target_competencies} != selected:
        raise InterviewInvalid(
            "선택한 역량 일부가 공통 과제에 포함되지 않았습니다. 측정 역량을 다시 골라 주세요"
        )
    slots = await build_slots(
        profile, matches, task, built.ctx, ontology=ontology, llm=ctx.llm, prompts=ctx.prompts
    )
    task = task.model_copy(update={"slots": slots.slots})
    general, targeted = questions_for(task)
    if not general or not targeted:
        raise InterviewInvalid("자료와 숨은 조건에 연결된 질문을 만들지 못했습니다")
    rubrics, rubric_provenance = await draft_result_rubrics(
        [task, *slots.slots],
        ctx.llm,
        ctx.prompts,
        profile.ontology_version,
        team_context=team_context,
    )
    spec = InterviewSpec(
        posting_id=state["posting_id"],
        ontology_version=profile.ontology_version,
        competency_ids=body.competency_ids,
        project=project,
        incident_source=source,
        incident=incident,
        incident_confirmation=state["incident_confirmation"],
        incident_provenance=state.get("incident_provenance", []),
        team_context=team_context,
        common_task=task,
        common_task_provenance=result.provenance,
        extension_slots=slots.slots,
        general_questions=general,
        targeted_questions=targeted,
        hidden_requirements=[task.invariant or "", *(q.hidden_condition for q in targeted)],
        evaluation_intent=[
            f"{c.label}: 근거 자료를 요청하고 AI의 답을 검증하는 과정" for c in profile.competencies
        ],
        evaluation_criteria=(
            [
                f"수준 {level}: {getattr(task.behavioral_anchors, f'level_{level}').behavior}"
                for level in (1, 3, 5)
            ]
            if task.behavioral_anchors
            else []
        ),
        result_rubrics=rubrics,
        result_rubric_provenance=rubric_provenance,
        review_flags=[
            *built.flags,
            *task.review_flags,
            *slots.flags,
            *(["알려진 문제가 없어 공개 사례를 사용함"] if source == "public_fixed" else []),
        ],
    )
    state["spec"] = spec.model_dump(mode="json")
    state["stage"] = "task_review"
    state["review_note"] = None
    state["result_rubrics_confirmed"] = False
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/answers")
async def answers(interview_id: str, body: AnswersRequest, request: Request):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "task_review")
    spec = InterviewSpec.model_validate(state["spec"])
    ids = {q.question_id for q in spec.targeted_questions}
    if set(body.answers) - ids or any(not answer.strip() for answer in body.answers.values()):
        raise InterviewInvalid("질문 ID와 답을 확인해 주세요")
    spec = spec.model_copy(
        update={
            "targeted_questions": [
                q.model_copy(update={"answer": body.answers[q.question_id].strip()})
                if q.question_id in body.answers
                else q
                for q in spec.targeted_questions
            ]
        }
    )
    state["spec"] = spec.model_dump(mode="json")
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/rubrics")
async def confirm_rubrics(interview_id: str, body: RubricsRequest, request: Request):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "task_review")
    spec = InterviewSpec.model_validate(state["spec"])
    try:
        validate_result_rubrics([spec.common_task, *spec.extension_slots], body.result_rubrics)
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    spec = spec.model_copy(update={"result_rubrics": body.result_rubrics})
    state["spec"] = spec.model_dump(mode="json")
    state["result_rubrics_confirmed"] = True
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/revise")
async def revise(interview_id: str, body: RevisionRequest, request: Request):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(
        state,
        "jd_review",
        "posting_review",
        "project",
        "incident_interview",
        "incident_review",
        "competencies",
        "task_review",
        "approved",
    )
    _expect_revision(row, body.revision)
    if state.get("registered_posting") and body.target in ("jd", "all"):
        raise InterviewInvalid("등록된 공고를 바꾸려면 과제 작업대에서 공고를 다시 선택해 주세요")
    if body.target not in ("jd", "all", "project", "incident"):
        _incident(state)
    state["review_note"] = body.note
    if body.target in ("jd", "all"):
        reset_incident(state)
        state.update(
            stage="jd_review",
            jd_text=body.text or state["jd_text"],
            posting_id=None,
            suggestion=None,
            competency_ids=[],
            spec=None,
            result_rubrics_confirmed=False,
        )
    elif body.target == "project":
        if body.text is None:
            raise InterviewInvalid("프로젝트 수정 내용이 필요합니다")
        try:
            state["project"] = parse_project(
                sanitize_interview_text(body.text, company=state["company"])
            ).model_dump()
        except ValueError as exc:
            raise InterviewInvalid(str(exc)) from None
        reset_incident(state)
        state["stage"] = "incident_interview"
        if body.text.strip() or _has_registered_context(state):
            await _incident_turn(request, interview_id, state)
    elif body.target == "incident":
        state.update(
            incident_confirmed=None,
            incident_confirmation=None,
            spec=None,
            result_rubrics_confirmed=False,
            competency_ids=[],
            stage="incident_review" if state.get("incident_draft") else "incident_interview",
        )
    elif body.target == "common":
        if body.task is None or state["spec"] is None:
            state.update(stage="competencies", spec=None, result_rubrics_confirmed=False)
        else:
            spec = InterviewSpec.model_validate(state["spec"])
            if (
                body.task.track != "common"
                or body.task.target_competencies != spec.common_task.target_competencies
            ):
                raise InterviewInvalid("공통 과제의 트랙·측정 역량은 바꿀 수 없습니다")
            general, targeted = questions_for(body.task)
            rubrics, rubric_provenance = await draft_result_rubrics(
                [body.task, *body.task.slots],
                request.app.state.postings.llm,
                request.app.state.postings.prompts,
                spec.ontology_version,
                team_context=spec.team_context,
            )
            old_task_flags = {
                *spec.common_task.review_flags,
                *(flag for slot in spec.extension_slots for flag in slot.review_flags),
            }
            new_task_flags = [
                *body.task.review_flags,
                *(flag for slot in body.task.slots for flag in slot.review_flags),
            ]
            review_flags = list(
                dict.fromkeys(
                    [
                        *(
                            flag
                            for flag in spec.review_flags
                            if flag not in old_task_flags
                            and not (
                                flag.startswith((FLAG_DRAFT_FAILED, FLAG_DRAFT_INVALID))
                                and flag not in new_task_flags
                            )
                        ),
                        *new_task_flags,
                    ]
                )
            )
            spec = spec.model_copy(
                update={
                    "common_task": body.task,
                    "extension_slots": body.task.slots,
                    "general_questions": general,
                    "targeted_questions": targeted,
                    "hidden_requirements": [
                        body.task.invariant or "",
                        *(q.hidden_condition for q in targeted),
                    ],
                    "evaluation_criteria": (
                        [
                            f"수준 {level}: {getattr(body.task.behavioral_anchors, f'level_{level}').behavior}"
                            for level in (1, 3, 5)
                        ]
                        if body.task.behavioral_anchors
                        else []
                    ),
                    "result_rubrics": rubrics,
                    "result_rubric_provenance": rubric_provenance,
                    "review_flags": review_flags,
                }
            )
            state.update(
                stage="task_review",
                spec=spec.model_dump(mode="json"),
                result_rubrics_confirmed=False,
            )
    elif body.target == "rubrics":
        if state["spec"] is None:
            raise InterviewInvalid("결과 루브릭을 먼저 생성해 주세요")
        state.update(stage="task_review", result_rubrics_confirmed=False)
    else:
        if state["spec"] is None:
            raise InterviewInvalid("질문 목록을 먼저 생성해 주세요")
        spec = InterviewSpec.model_validate(state["spec"])
        general = body.general_questions or spec.general_questions
        targeted = body.targeted_questions or spec.targeted_questions
        artifact_ids = {a.artifact_id for a in spec.common_task.artifacts}
        if (
            not general
            or not targeted
            or any(not set(q.artifact_ids) <= artifact_ids for q in general)
        ):
            raise InterviewInvalid(
                "일반 질문은 실제 자료 ID에 연결하고 짚은 질문을 한 개 이상 남겨 주세요"
            )
        if len({q.question_id for q in targeted}) != len(targeted):
            raise InterviewInvalid("짚은 질문 ID가 중복되었습니다")
        spec = spec.model_copy(
            update={
                "general_questions": general,
                "targeted_questions": [q.model_copy(update={"answer": None}) for q in targeted],
                "hidden_requirements": [
                    spec.common_task.invariant or "",
                    *(q.hidden_condition for q in targeted),
                ],
            }
        )
        state.update(stage="task_review", spec=spec.model_dump(mode="json"))
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/approve")
async def approve(interview_id: str, body: ApproveRequest, request: Request):
    row = await _load(request, interview_id)
    state = row["state"]
    _require(state, "task_review")
    spec = InterviewSpec.model_validate(state["spec"])
    incident, source = _incident(state)
    if (
        spec.incident != incident
        or spec.incident_source != source
        or spec.incident_confirmation != state["incident_confirmation"]
    ):
        raise InterviewInvalid("확인한 사례로 과제를 다시 생성해 주세요")
    if not all(q.answer for q in spec.targeted_questions):
        raise InterviewInvalid("짚은 질문의 답을 모두 확인해야 합니다")
    if not state.get("result_rubrics_confirmed"):
        raise InterviewInvalid("결과 평가 루브릭을 확인해야 합니다")
    try:
        validate_result_rubrics([spec.common_task, *spec.extension_slots], spec.result_rubrics)
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    if (
        not spec.general_questions
        or not spec.targeted_questions
        or not spec.hidden_requirements
        or not spec.evaluation_criteria
    ):
        raise InterviewInvalid("자료 질문·숨은 요구·평가 기준을 모두 확인해야 합니다")
    if row["revision"] != body.revision:
        raise InterviewConflict("인터뷰 판본이 바뀌었습니다")
    payload = {
        **spec.model_dump(mode="json"),
        "interview_id": interview_id,
        "revision": body.revision,
        "job_posting": {
            "company": state["company"],
            "title": state["title"],
            "text": state["jd_text"],
        },
        "image_ref": None,
    }
    if not await _store(request).approve(interview_id, body.revision, payload, body.reviewer):
        raise InterviewConflict("인터뷰 판본이 바뀌었거나 이미 승인되었습니다")
    return {"interview_id": interview_id, "revision": body.revision, "status": "approved"}


def _service(request: Request, authorization: str | None) -> None:
    secret = request.app.state.settings.evaluation_service_token
    if secret is None or not secret.get_secret_value():
        raise ServiceUnavailable("평가팀 서비스 토큰이 설정되지 않았습니다")
    token = authorization.removeprefix("Bearer ") if authorization else ""
    if (
        not authorization
        or not authorization.startswith("Bearer ")
        or not hmac.compare_digest(token, secret.get_secret_value())
    ):
        raise ServiceUnauthorized("서비스 Bearer 토큰이 필요합니다")


@handoff_router.get("")
async def list_specs(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    _service(request, authorization)
    return await _store(request).list_approved(limit)


@handoff_router.get("/{interview_id}/revisions/{revision}")
async def get_spec(
    interview_id: str,
    revision: int,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    _service(request, authorization)
    row = await _store(request).approved(interview_id, revision)
    if row is None:
        raise InterviewMissing("승인된 명세 판본을 찾을 수 없습니다")
    return {
        **row["payload"],
        "approved_by": row["approved_by"],
        "approved_at": row["approved_at"].isoformat(),
    }


async def _approved(request: Request, interview_id: str, revision: int) -> dict[str, Any]:
    row = await _store(request).approved(interview_id, revision)
    if row is None:
        raise InterviewMissing("승인된 명세 판본을 찾을 수 없습니다")
    return row["payload"]


def _task(spec: dict[str, Any], task_id: str | None) -> dict[str, Any]:
    if task_id is None or task_id == spec["common_task"]["task_id"]:
        return spec["common_task"]
    for slot in spec["extension_slots"]:
        if slot["task_id"] == task_id:
            return slot
    raise InterviewMissing("승인된 명세에서 과제를 찾을 수 없습니다")


@handoff_router.get("/{interview_id}/revisions/{revision}/candidate")
async def candidate_task(
    interview_id: str,
    revision: int,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    task_id: str | None = None,
):
    _service(request, authorization)
    spec = await _approved(request, interview_id, revision)
    task = _task(spec, task_id)
    return {
        "interview_id": interview_id,
        "revision": revision,
        "task_id": task["task_id"],
        "task_mode": "diagnostic",
        "title": task["title"],
        "scenario": task["scenario"],
        "deliverables": task["deliverables"],
        "time_limit_min": task["time_limit_min"],
        "constraints": task["constraints"],
        "max_requests": task["max_requests"],
        "materials": [
            {"artifact_id": a["artifact_id"], "title": a["title"]} for a in task["artifacts"]
        ],
        "code_package_ref": None,
    }


@handoff_router.get("/{interview_id}/revisions/{revision}/materials/{artifact_id}")
async def material(
    interview_id: str,
    revision: int,
    artifact_id: str,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    task_id: str | None = None,
):
    _service(request, authorization)
    spec = await _approved(request, interview_id, revision)
    task = _task(spec, task_id)
    for item in task["artifacts"]:
        if item["artifact_id"] == artifact_id:
            return {
                "interview_id": interview_id,
                "revision": revision,
                "task_id": task["task_id"],
                "artifact_id": artifact_id,
                "title": item["title"],
                "content": item["content"],
            }
    raise InterviewMissing("승인된 과제에서 자료를 찾을 수 없습니다")


@handoff_router.get("/{interview_id}/revisions/{revision}/report")
async def report_spec(
    interview_id: str,
    revision: int,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    _service(request, authorization)
    spec = await _approved(request, interview_id, revision)
    if not spec.get("result_rubrics"):
        raise InterviewConflict("이 승인 판본에는 결과 루브릭이 없습니다")
    task = spec["common_task"]
    return {
        "interview_id": interview_id,
        "revision": revision,
        "posting_id": spec["posting_id"],
        "job_posting": spec["job_posting"],
        "problem": {
            "task_id": task["task_id"],
            "title": task["title"],
            "scenario": task["scenario"],
            "deliverables": task["deliverables"],
            "extension_slots": [
                {"task_id": slot["task_id"], "title": slot["title"]}
                for slot in spec["extension_slots"]
            ],
        },
        "result_rubrics": spec["result_rubrics"],
    }
