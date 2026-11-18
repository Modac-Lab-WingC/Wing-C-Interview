"""채용담당자 대화 → 공고 확인 → 과제 승인 → 평가팀 인계."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, StrictBool, StrictStr, model_validator

from task_spec.api.deps import OntologyDep, PostingsDep
from task_spec.api.errors import DomainError, PostingNotFound, ServiceUnavailable
from task_spec.api.routers.postings import ConfirmRequest, confirm_posting, suggest_posting
from task_spec.interview_answers import (
    answer_sources,
    check_answer,
    collect_clarifications,
    set_answer_questions,
    validation_current,
)
from task_spec.interview_coding import CODING_TEMPLATES, coding_template, prepare_coding_incident
from task_spec.interview_incidents import (
    align_incident_evidence,
    attach_interview_cases,
    prepare_incident,
    recover_trap_step,
    reset_incident,
    validate_incident,
)
from task_spec.interview_stream import QuestionStream
from task_spec.interview_trace import (
    acceptances as trace_acceptances,
)
from task_spec.interview_trace import (
    projection as trace_projection,
)
from task_spec.interview_trace import (
    source_current as trace_source_current,
)
from task_spec.interview_trace import (
    success_units,
    trace_key,
    validate_links,
)
from task_spec.interviews import (
    GeneralQuestion,
    InterviewSpec,
    JDDraftInput,
    JDDraftOutput,
    ProjectTags,
    TargetedQuestion,
    jd_warnings,
    parse_project,
    posting_team_context,
    questions_for,
    render_jd,
    sanitize_interview_text,
)
from task_spec.llm import SchemaViolation, TransientLLMError
from task_spec.llm.backend import TextCallback
from task_spec.llm.client import EmptyResponse
from task_spec.llm.quotes import quote_in
from task_spec.ontology.queries import evidence, posting_profile
from task_spec.postings.store import is_provisional, provisional_profile
from task_spec.prompting import assemble
from task_spec.schemas import PostingProfile, PublicIncident, TaskItem
from task_spec.schemas.interview_answer import (
    AnswerValidationRecord,
    InterviewAnswerGroundedInput,
    InterviewAnswerGroundedOutput,
    TargetedAnswerDraftInput,
    TargetedAnswerDraftOutput,
)
from task_spec.schemas.interview_incident import IncidentInterviewInput, IncidentInterviewOutput
from task_spec.schemas.interview_trace import SuccessTraceInput, SuccessTraceOutput
from task_spec.spec.analysis_request import apply_analysis, draft_analysis_request
from task_spec.spec.build import build_common
from task_spec.spec.common import plan_common
from task_spec.spec.draft import FLAG_DRAFT_FAILED
from task_spec.spec.feature import apply_feature, draft_feature_task
from task_spec.spec.slots import build_slots
from task_spec.spec.store import CommonKey
from task_spec.starter.store import BuildRuleError
from task_spec.starter.templates import TEMPLATE_FOR_SUB

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/interviews", tags=["recruiter-interviews"])
handoff_router = APIRouter(prefix="/evaluation/specs", tags=["evaluation-handoff"])

_PROMPTS = (
    "이 역할을 채용하는 목적과 입사 후 해결할 문제를 알려주세요.",
    "담당할 업무와 책임 범위를 구체적으로 알려주세요.",
    "필수 조건과 우대 조건의 근거를 구분해 알려주세요. 미확정 조건은 미정이라고 답해도 됩니다.",
)


_SCOPE_QUESTIONS = {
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
_CASE_OPENING = (
    "선택한 공고의 업무 중 이번 과제로 다룰 실제 문제 한 가지를 알려주세요. "
    "공고와 앞선 답변에 없는 사례 내용을 보태 주세요."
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


class ExistingPostingRequest(BaseModel):
    posting_id: str = Field(min_length=1, max_length=500)


class TrapRequest(BaseModel):
    revision: int = Field(ge=1)
    attempted_fix: str = Field(default="", max_length=2000)
    observed_result: str = Field(default="", max_length=2000)
    why_failed: str = Field(default="", max_length=2000)
    unknown: bool = False


class SuccessRequest(BaseModel):
    revision: int = Field(ge=1)
    reproduction: str = Field(min_length=1, max_length=2000)
    expected_result: str = Field(min_length=1, max_length=2000)
    invariants: str = Field(min_length=1, max_length=2000)
    verification: str = Field(min_length=1, max_length=2000)
    alternatives: str = Field(default="", max_length=2000)
    clarification_answers: dict[str, Annotated[str, Field(min_length=1, max_length=2000)]] = Field(
        default_factory=dict, max_length=30
    )


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    revision: int = Field(ge=1)
    message_id: UUID | None = None


DraftText = Annotated[StrictStr, Field(max_length=40000)]
DraftValue = DraftText | StrictBool | list[Annotated[StrictStr, Field(max_length=1000)]]


class StepDraft(BaseModel):
    values: dict[Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_:.-]{0,199}$")], DraftValue] = (
        Field(max_length=500)
    )
    applied: dict[
        Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_:.-]{0,199}$")], DraftValue
    ] = Field(default_factory=dict, max_length=500)


class DraftRequest(BaseModel):
    draft_revision: int = Field(ge=0)
    steps: dict[Annotated[str, Field(pattern=r"^[1-9]$")], StepDraft] = Field(max_length=9)

    @model_validator(mode="after")
    def bounded_payload(self) -> DraftRequest:
        if len(self.model_dump_json().encode()) > 400_000:
            raise ValueError("임시 저장할 내용이 너무 깁니다")
        return self


class ContextRequest(BaseModel):
    revision: int = Field(ge=1)
    brief: list[Annotated[str, Field(max_length=4000)]] | None = Field(
        default=None, min_length=3, max_length=3
    )
    jd_text: str | None = Field(default=None, min_length=20, max_length=40000)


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


class IncidentValidateRequest(BaseModel):
    incident: PublicIncident
    revision: int = Field(ge=1)


class IncidentConfirmRequest(IncidentValidateRequest):
    reviewer: str | None = Field(default=None, min_length=1, max_length=200)


class SelectionRequest(BaseModel):
    template_id: str | None = None
    competency_ids: list[str] = Field(min_length=2, max_length=3)
    revision: int = Field(ge=1)


class RevisionRequest(BaseModel):
    target: Literal["jd", "project", "incident", "trap", "success", "common", "questions", "all"]
    revision: int = Field(ge=1)
    note: str = Field(min_length=1, max_length=1000)
    text: str | None = Field(default=None, max_length=40000)
    task: TaskItem | None = None
    general_questions: list[GeneralQuestion] | None = None
    targeted_questions: list[TargetedQuestion] | None = None


class AnswersRequest(BaseModel):
    answers: dict[str, str]
    revision: int = Field(ge=1)


class TargetedAnswerDraftRequest(BaseModel):
    revision: int = Field(ge=1)
    question: str = Field(min_length=1, max_length=4000)


class BuildInterviewRequest(BaseModel):
    revision: int = Field(ge=1)


class SuccessTraceRequest(BuildInterviewRequest):
    refresh: bool = False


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
    if state.get("stage") == "incident_interview" and state.get("incident_evidence"):
        source = "\n".join(entry["text"] for entry in answer_sources(state))
        if recover_trap_step(state, source):
            updated = await _store(request).save(interview_id, row["revision"], state)
            if updated is None:
                raise InterviewConflict(
                    "인터뷰 판본이 바뀌었습니다. 새로고침 후 다시 시도해 주세요"
                )
            row = updated
            state = row["state"]
    if state["stage"] in ("competencies", "task_review") and not state.get("incident_confirmed"):
        state["stage"] = "incident_interview"
    if state.get("incident_source") == "known_problem" and state["stage"] in (
        "incident_review",
        "competencies",
        "task_review",
    ):
        draft = state.get("incident_draft") or {}
        cases = draft.get("known_incident_cases", [])
        if (
            state.get("trap_answers") is None
            or not state.get("success_answers")
            or not cases
            or any(not c.get("answer_text", "").strip() for c in cases)
        ):
            if draft and not cases:
                state["incident_draft"] = attach_interview_cases(
                    PublicIncident.model_validate(draft), state
                ).model_dump(mode="json")
            state.update(
                stage="trap_interview"
                if state.get("trap_answers") is None
                else "success_interview",
                incident_confirmed=None,
                incident_confirmation=None,
                spec=None,
                competency_ids=[],
            )
        elif not validation_current(PublicIncident.model_validate(draft), state):
            state.update(
                stage="incident_review",
                incident_confirmed=None,
                incident_confirmation=None,
                spec=None,
                competency_ids=[],
            )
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
    return {
        "interview_id": row["id"],
        "revision": row["revision"],
        "ui_drafts": row.get("ui_drafts", {}),
        "draft_revision": row.get("draft_revision", 0),
        **{key: value for key, value in row["state"].items() if key != "result_rubrics_confirmed"},
        "spec": (
            {key: value for key, value in row["state"]["spec"].items() if key != "result_rubrics"}
            if row["state"].get("spec")
            else None
        ),
    }


def _require(state: dict[str, Any], *stages: str) -> None:
    if state["stage"] not in stages:
        raise InterviewConflict(f"현재 단계에서는 이 작업을 할 수 없습니다 ({state['stage']})")


def _expect_revision(row: dict[str, Any], revision: int) -> None:
    if row["revision"] != revision:
        raise InterviewConflict("인터뷰 판본이 바뀌었습니다. 새로고침 후 다시 시도해 주세요")


def _incident_digest(incident: PublicIncident) -> str:
    return hashlib.sha256(incident.model_dump_json().encode()).hexdigest()


async def _incident_turn(
    request: Request,
    interview_id: str,
    state: dict[str, Any],
    *,
    on_delta: TextCallback | None = None,
) -> None:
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

        context: dict[str, Any] = {
            "brief": [safe(t) for t in state.get("brief", [])],
            "project": {k: safe(v) for k, v in state["project"].items()},
            "jd_text": safe(state.get("jd_text") or ""),
            "trap_answers": state.get("trap_answers"),
        }
        if state.get("team_context"):
            context["assessment_context"] = state["team_context"]
        conversation = [{**m, "text": safe(m["text"])} for m in state.get("incident_messages", [])]
        result = await ctx.llm.call(
            assemble(
                ctx.prompts.get("interview_incident_extended"),
                IncidentInterviewInput(
                    sub=state["incident_sub"],
                    context_json=json.dumps(context, ensure_ascii=False),
                    conversation_json=json.dumps(
                        [{"role": m["role"], "text": m["text"]} for m in conversation],
                        ensure_ascii=False,
                    ),
                ),
                ontology_version=ctx.lists.version,
            ),
            IncidentInterviewOutput,
            **({"on_delta": on_delta} if on_delta is not None else {}),
        )
        source = "\n".join(
            [
                *context["brief"],
                *context["project"].values(),
                context["jd_text"],
                *(m["text"] for m in conversation if m["role"] == "user"),
                *(v for v in (state.get("trap_answers") or {}).values() if isinstance(v, str)),
            ]
        )
        aligned, _ = align_incident_evidence(result.parsed.evidence, source)
        normalized = result.parsed.model_copy(update={"evidence": aligned})
        draft, missing, question = prepare_incident(
            normalized,
            interview_id=interview_id,
            sub=state["incident_sub"],
            source=source,
            company=state["company"],
        )
        if draft:
            draft = attach_interview_cases(draft, state)
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        raise ServiceUnavailable(
            "사례를 정리하지 못했습니다. 마지막 저장 상태에서 답변을 보완해 다시 시도해 주세요"
        ) from exc
    only_trap_missing = set(missing) <= {"naive_fix", "why_naive_fails"}
    needs_trap = state.get("trap_answers") is None and (draft is not None or only_trap_missing)
    if needs_trap:
        question = ""
    elif draft is None and only_trap_missing:
        raise ServiceUnavailable(
            "처음 시도한 대응을 사례에 반영하지 못했습니다. 다시 시도해 주세요"
        )
    state.update(
        incident_draft=draft.model_dump(mode="json") if draft else None,
        incident_confirmed=None,
        incident_confirmation=None,
        incident_source="known_problem",
        incident_evidence=normalized.evidence,
        incident_missing=missing,
        incident_messages=conversation,
        spec=None,
        competency_ids=[],
        success_answers=None,
        answer_provenance=[],
        answer_evidence=[],
        answer_missing=[],
        answer_question="",
        answer_questions=[],
        answer_clarifications=[],
        answer_validation=None,
        answer_validation_provenance=[],
        stage="trap_interview"
        if needs_trap
        else "success_interview"
        if draft
        else "incident_interview",
    )
    state["incident_provenance"] = [
        *state.get("incident_provenance", []),
        result.provenance.model_dump(mode="json"),
    ]
    if question:
        state["incident_messages"].append({"role": "assistant", "text": question})


async def _profile(request: Request, ontology: OntologyDep, posting_id: str) -> PostingProfile:
    if is_provisional(posting_id):
        ctx = getattr(request.app.state, "postings", None)
        if ctx is None:
            raise ServiceUnavailable("공고 저장소가 준비되지 않았습니다")
        row = await ctx.store.get_provisional(posting_id)
        if row is not None:
            return provisional_profile(row, ctx.lists)
    elif ontology is not None:
        profile = await posting_profile(ontology, posting_id)
        if profile is not None:
            return profile
    raise PostingNotFound(posting_id)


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


def _initial_state(company: str, title: str) -> dict[str, Any]:
    state = {
        "stage": "brief",
        "company": company,
        "title": title,
        "messages": [{"role": "assistant", "text": _PROMPTS[0]}],
        "brief": [],
        "jd_text": None,
        "posting_id": None,
        "project": ProjectTags().model_dump(),
        "competency_ids": [],
        "spec": None,
        "review_note": None,
    }
    reset_incident(state)
    return state


@router.post("", status_code=201)
async def start(
    body: ExistingPostingRequest | StartRequest, request: Request, ontology: OntologyDep
) -> dict[str, Any]:
    if isinstance(body, ExistingPostingRequest):
        return await from_posting(body, request, ontology)
    state = _initial_state(body.company, body.title)
    return _view(await _store(request).create(state))


@router.get("/{interview_id}")
async def get_interview(interview_id: str, request: Request) -> dict[str, Any]:
    return _view(await _load(request, interview_id))


async def _trace_context(request: Request, row: dict[str, Any]):
    state = row["state"]
    if state.get("incident_source") != "known_problem":
        return None, None, None
    if state["stage"] == "approved":
        approved = await _store(request).approved(row["id"], row["revision"] - 1)
        if approved is None:
            raise InterviewConflict("승인한 명세 판본을 찾을 수 없습니다")
        payload = approved["payload"]
        return (
            PublicIncident.model_validate(payload["incident"]) if payload.get("incident") else None,
            AnswerValidationRecord.model_validate(payload["answer_validation"])
            if payload.get("answer_validation")
            else None,
            TaskItem.model_validate(payload["common_task"]),
        )
    raw = state.get("incident_confirmed") or state.get("incident_draft")
    if not raw:
        return None, None, None
    incident = PublicIncident.model_validate(raw)
    record = (
        AnswerValidationRecord.model_validate(state["answer_validation"])
        if state.get("answer_validation")
        else None
    )
    if not validation_current(incident, state):
        record = None
    spec = InterviewSpec.model_validate(state["spec"]) if state.get("spec") else None
    task = (
        spec.common_task
        if spec and spec.incident == incident and spec.answer_validation == record
        else None
    )
    return incident, record, task


async def _success_trace_view(request: Request, row: dict[str, Any]) -> dict[str, Any]:
    incident, record, task = await _trace_context(request, row)
    if incident is None:
        return {
            "revision": row["revision"],
            "conditions": [],
            "can_link": False,
            "linked": False,
            "source_current": False,
            "build": None,
        }
    key = trace_key(incident, record, task) if record and task else None
    cached = await _store(request).success_trace(row["id"], key) if key else None
    if cached and record and task and trace_source_current(incident, record):
        try:
            validate_links(
                SuccessTraceOutput.model_validate(cached["output"]),
                success_units(incident),
                task,
                record,
            )
        except ValueError:
            logger.warning("성공 조건 연결 기록 재확인 필요 interview=%s", row["id"])
            cached = None
    builds = getattr(request.app.state, "builds", None)
    candidates = await builds.builds(task.task_id) if task and builds else []
    build = max((b for b in candidates if b.origin == "request"), key=lambda b: b.seq, default=None)
    data = trace_projection(incident, record, task, cached=cached, build=build)
    data["revision"] = row["revision"]
    return data


@router.get("/{interview_id}/success-trace")
async def get_success_trace(interview_id: str, request: Request):
    return await _success_trace_view(request, await _load(request, interview_id))


@router.post("/{interview_id}/success-trace")
async def link_success_trace(interview_id: str, body: SuccessTraceRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    incident, record, task = await _trace_context(request, row)
    if (
        not incident
        or not record
        or not task
        or task.task_kind != "feature"
        or not trace_source_current(incident, record)
    ):
        raise InterviewInvalid("답안을 검토하고 코딩 명세를 만든 뒤 성공 조건을 연결해 주세요")
    units = success_units(incident)
    if not units:
        raise InterviewInvalid("기준 답안의 성공 기준·지켜야 할 조건을 먼저 정리해 주세요")
    key = trace_key(incident, record, task)
    if not body.refresh:
        existing = await _success_trace_view(request, row)
        if existing["linked"]:
            return existing
    ctx = getattr(request.app.state, "postings", None)
    if ctx is None or ctx.llm is None or ctx.prompts is None:
        raise ServiceUnavailable("성공 조건 연결기가 준비되지 않았습니다")
    try:
        result = await ctx.llm.call(
            assemble(
                ctx.prompts.get("interview_success_trace"),
                SuccessTraceInput(
                    success_units_json=json.dumps(units, ensure_ascii=False),
                    acceptance_json=json.dumps(trace_acceptances(task), ensure_ascii=False),
                ),
                ontology_version=row["state"]["spec"]["ontology_version"],
            ),
            SuccessTraceOutput,
        )
        validate_links(result.parsed, units, task, record)
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        raise ServiceUnavailable(
            "성공 조건의 원문·검사 연결을 확인하지 못했습니다. 다시 시도해 주세요"
        ) from exc
    latest = await _load(request, interview_id)
    current_incident, current_record, current_task = await _trace_context(request, latest)
    if (
        not current_incident
        or not current_record
        or not current_task
        or trace_key(current_incident, current_record, current_task) != key
    ):
        raise InterviewConflict("사례 또는 명세가 바뀌었습니다. 현재 판본으로 다시 연결해 주세요")
    saved = await _store(request).save_success_trace(
        interview_id,
        latest["revision"],
        key,
        {
            "context_sha256": key,
            "output": result.parsed.model_dump(mode="json"),
            "provenance": result.provenance.model_dump(mode="json"),
        },
    )
    if not saved:
        raise InterviewConflict("인터뷰 판본이 바뀌었습니다. 다시 연결해 주세요")
    return await _success_trace_view(request, latest)


@router.patch("/{interview_id}/drafts")
async def save_step_drafts(
    interview_id: str, body: DraftRequest, request: Request
) -> dict[str, Any]:
    row = await _store(request).get(interview_id)
    if row is None:
        raise InterviewMissing("인터뷰를 찾을 수 없습니다")
    if row["state"]["stage"] == "approved":
        raise InterviewConflict("승인된 판본은 편집할 수 없습니다")
    updated = await _store(request).save_drafts(
        interview_id,
        body.draft_revision,
        {step: draft.model_dump() for step, draft in body.steps.items()},
    )
    if updated is None:
        raise InterviewConflict("다른 화면에서 작성 내용이 변경됐습니다. 새로고침 후 확인해 주세요")
    return {"ui_drafts": updated["ui_drafts"], "draft_revision": updated["draft_revision"]}


@router.post("/{interview_id}/context")
async def update_context(
    interview_id: str, body: ContextRequest, request: Request
) -> dict[str, Any]:
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    if state["stage"] == "approved":
        raise InterviewConflict("승인된 판본은 편집할 수 없습니다")
    before = (state.get("brief"), state.get("jd_text"))
    try:
        if body.brief is not None:
            state["brief"] = [
                sanitize_interview_text(text, company=state["company"]) for text in body.brief
            ]
            if not state.get("posting_id") and not all(state["brief"]):
                raise ValueError("채용 목적·담당 업무·필요 역량을 입력해 주세요")
        if body.jd_text is not None:
            text = sanitize_interview_text(body.jd_text, company=state["company"])
            warnings = jd_warnings(text, [*state.get("brief", []), state.get("jd_text") or ""])
            if warnings:
                raise ValueError("; ".join(warnings))
            state["jd_text"] = text
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    if before == (state.get("brief"), state.get("jd_text")):
        return _view(row)
    if not state.get("posting_id") and body.brief is not None:
        await _draft_hiring_jd(request, state, state["brief"])
        state["suggestion"] = None
    elif not state.get("posting_id") and body.jd_text is not None:
        state.update(stage="jd_review", suggestion=None)
    elif state.get("incident_draft"):
        state.update(
            incident_confirmed=None,
            incident_confirmation=None,
            answer_validation=None,
            spec=None,
            competency_ids=[],
            stage="trap_interview"
            if state.get("trap_answers") is None
            else "success_interview"
            if not state.get("success_answers")
            else "incident_review",
        )
    return await _save(request, row, body.revision, state)


@router.post("/from-posting", status_code=201)
async def from_posting(body: ExistingPostingRequest, request: Request, ontology: OntologyDep):
    profile = await _profile(request, ontology, body.posting_id)
    if not profile.sub:
        raise InterviewInvalid("직군이 확인된 공고를 선택해 주세요")
    if is_provisional(body.posting_id):
        row = await request.app.state.postings.store.get_provisional(body.posting_id)
        lines = row.get("lines", []) if row else []
    else:
        assert ontology is not None
        lines = await ontology.fetch(
            "SELECT section, text FROM posting_line WHERE position_id = %s ORDER BY id",
            (body.posting_id,),
        )
    company = profile.company or "공고 등록 조직"
    state = _initial_state(company, profile.position_name or "선택한 채용 공고")
    jd_lines = []
    facts = []
    for line in lines:
        try:
            fact = sanitize_interview_text(line["text"], company=company)
        except ValueError:
            continue
        if fact:
            facts.append(fact)
            jd_lines.append(f"[{line.get('section', '')}] {fact}")
    scope = posting_team_context("\n".join(facts)).model_dump(mode="json", exclude_none=True)
    fields = [field for field in _SCOPE_QUESTIONS if field not in scope]
    state.update(
        stage="scope_interview" if fields else "incident_interview",
        posting_id=body.posting_id,
        incident_sub=profile.sub,
        posting_context={
            "posting_id": body.posting_id,
            "sub": profile.sub,
            "industry_id": profile.industry_id,
            "ontology_version": profile.ontology_version,
        },
        jd_text="\n".join(jd_lines)[:40000],
        team_context=scope,
        scope_fields=fields,
        scope_answers={},
        scope_messages=[{"role": "assistant", "text": _SCOPE_QUESTIONS[fields[0]]}]
        if fields
        else [],
        incident_messages=[{"role": "assistant", "text": _CASE_OPENING}],
    )
    return _view(await _store(request).create(state))


@router.post("/{interview_id}/trap")
async def record_trap(interview_id: str, body: TrapRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "trap_interview", "success_interview", "incident_review")
    if state.get("incident_source") != "known_problem":
        raise InterviewInvalid("실패한 시도를 추가하려면 인터뷰 사례 작성으로 전환해 주세요")
    try:
        answers = {
            k: sanitize_interview_text(getattr(body, k), company=state["company"])
            for k in ("attempted_fix", "observed_result", "why_failed")
        }
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    if not body.unknown and not all(answers.values()):
        raise InterviewInvalid("처음 시도한 대응·관찰 결과·실패 이유를 모두 입력해 주세요")
    state["trap_answers"] = {**answers, "unknown": body.unknown}
    state.update(
        incident_confirmed=None,
        incident_confirmation=None,
        spec=None,
        competency_ids=[],
        success_answers=None,
        answer_provenance=[],
        answer_evidence=[],
        answer_missing=[],
        answer_question="",
        answer_questions=[],
        answer_clarifications=[],
        answer_validation=None,
        answer_validation_provenance=[],
    )
    if state.get("incident_draft"):
        incident = PublicIncident.model_validate(state["incident_draft"])
        if not body.unknown:
            incident = incident.model_copy(
                update={
                    "naive_fix": answers["attempted_fix"],
                    "why_naive_fails": answers["why_failed"],
                }
            )
        else:
            incident = incident.model_copy(
                update={
                    "notes": incident.notes
                    + "\n실제 실패 시도는 확인되지 않음. 흔한 대응은 가상 함정 후보입니다."
                }
            )
        state.update(
            incident_draft=attach_interview_cases(incident, state).model_dump(mode="json"),
            stage="success_interview",
        )
    else:
        await _incident_turn(request, interview_id, state)
    return await _save(request, row, body.revision, state)


def _record_answer_validation(state: dict[str, Any], record: AnswerValidationRecord) -> None:
    state.update(
        answer_validation=record.model_dump(mode="json"),
        incident_confirmed=None,
        incident_confirmation=None,
        spec=None,
        competency_ids=[],
        stage="success_interview" if record.questions else "incident_review",
    )
    state["answer_validation_provenance"] = [
        *state.get("answer_validation_provenance", []),
        record.provenance,
    ]
    set_answer_questions(state, record.questions)


@router.post("/{interview_id}/success")
async def record_success(interview_id: str, body: SuccessRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "success_interview", "incident_review")
    if (
        state.get("incident_source") != "known_problem"
        or not state.get("incident_draft")
        or state.get("trap_answers") is None
    ):
        raise InterviewInvalid("사례와 처음 시도한 대응을 먼저 확인해 주세요")
    ctx = getattr(request.app.state, "postings", None)
    if ctx is None or ctx.llm is None or ctx.prompts is None:
        raise ServiceUnavailable("기준 답안 정리기가 준비되지 않았습니다")
    incident = PublicIncident.model_validate(state["incident_draft"])
    try:
        success = {
            k: sanitize_interview_text(getattr(body, k), company=state["company"])
            for k in (
                "reproduction",
                "expected_result",
                "invariants",
                "verification",
                "alternatives",
            )
        }
        if any(not value.strip() for key, value in success.items() if key != "alternatives"):
            raise ValueError("재현 조건·성공 결과·불변 조건·검증 방법을 입력해 주세요")
        collect_clarifications(state, body.clarification_answers)
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    state["success_answers"] = success
    try:
        facts = {
            k: getattr(incident, k)
            for k in (
                "symptom",
                "root_cause",
                "accepted_fixes",
                "naive_fix",
                "why_naive_fails",
                "deep_structure",
            )
        }
        result = await ctx.llm.call(
            assemble(
                ctx.prompts.get("interview_answer"),
                InterviewAnswerGroundedInput(
                    incident_json=json.dumps(facts, ensure_ascii=False),
                    sources_json=json.dumps({"sources": answer_sources(state)}, ensure_ascii=False),
                    success_json=json.dumps(
                        {**success, "clarifications": state["answer_clarifications"]},
                        ensure_ascii=False,
                    ),
                    trap_json=json.dumps(state["trap_answers"], ensure_ascii=False),
                ),
                ontology_version=ctx.lists.version,
            ),
            InterviewAnswerGroundedOutput,
        )
        output = result.parsed
        state["answer_provenance"] = [
            *state.get("answer_provenance", []),
            result.provenance.model_dump(mode="json"),
        ]
        if output.missing_fields or output.questions or output.question.strip():
            questions = output.questions or [
                output.question or "성공 조건과 확인 방법을 보완해 주세요"
            ]
            set_answer_questions(
                state, [sanitize_interview_text(q, company=state["company"]) for q in questions]
            )
            state.update(
                answer_missing=output.missing_fields,
                answer_validation=None,
                incident_confirmed=None,
                incident_confirmation=None,
                spec=None,
                competency_ids=[],
                stage="success_interview",
            )
            return await _save(request, row, body.revision, state)
        source_by_id = {s["source_id"]: s["text"] for s in answer_sources(state)}
        if output.source_ids:
            if any(key not in source_by_id for key in output.source_ids):
                raise ValueError("기준 답안 근거의 원문 ID가 없습니다")
            output.evidence[:] = [source_by_id[key] for key in dict.fromkeys(output.source_ids)]
        source = "\n".join(s["text"] for s in answer_sources(state))
        if (
            not output.answer_text.strip()
            or (
                any(c.is_trap for c in incident.known_incident_cases)
                and not output.trap_answer_text.strip()
            )
            or not output.evidence
            or not all(quote_in(q, source) for q in output.evidence)
        ):
            raise ValueError("기준 답안의 근거를 확인할 수 없습니다")

        def numbers(text: str) -> set[str]:
            return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\[(?:ORG|PERSON)_\d+\]", "", text)))

        if numbers(output.answer_text + "\n" + output.trap_answer_text) - numbers(source):
            raise ValueError("확인되지 않은 수치가 기준 답안에 추가되었습니다")
        normal = sanitize_interview_text(output.answer_text, company=state["company"])
        trap = sanitize_interview_text(output.trap_answer_text, company=state["company"])
        cases = [
            c.model_copy(update={"answer_text": trap if c.is_trap else normal})
            for c in incident.known_incident_cases
        ]
        incident = validate_incident(
            incident.model_copy(update={"known_incident_cases": cases}), company=state["company"]
        )
        state.update(
            incident_draft=incident.model_dump(mode="json"),
            answer_evidence=output.evidence,
            answer_missing=[],
        )
        record = await check_answer(incident, state, ctx)
        _record_answer_validation(state, record)
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        logger.warning(
            "interview_answer_rejected type=%s reason=%s",
            type(exc).__name__,
            str(exc) if type(exc) is ValueError else "model_output_invalid",
        )
        raise ServiceUnavailable(
            "기준 답안을 정리·검증하지 못했습니다. 마지막 저장 상태에서 입력을 확인해 다시 시도해 주세요"
        ) from exc
    return await _save(request, row, body.revision, state)


def _edited_incident(incident: PublicIncident, state: dict[str, Any]) -> PublicIncident:
    draft = PublicIncident.model_validate(state["incident_draft"])
    identity = ("incident_id", "sub", "org", "url", "published", "source_lang", "verified")
    if any(getattr(incident, k) != getattr(draft, k) for k in identity):
        raise InterviewInvalid("사례 ID·직군·출처와 원문 검증 상태는 변경할 수 없습니다")
    if [(c.case_id, c.is_trap) for c in incident.known_incident_cases] != [
        (c.case_id, c.is_trap) for c in draft.known_incident_cases
    ]:
        raise InterviewInvalid("확인된 사례와 실패한 시도의 UUID·구분은 바꿀 수 없습니다")
    if not incident.known_incident_cases or any(
        not c.answer_text.strip() for c in incident.known_incident_cases
    ):
        raise InterviewInvalid("모든 기준 답안을 입력해 주세요")
    try:
        return validate_incident(incident, company=state["company"])
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None


@router.post("/{interview_id}/incident/validate")
async def validate_answer(interview_id: str, body: IncidentValidateRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "incident_review")
    if state.get("incident_source") != "known_problem" or not state.get("success_answers"):
        raise InterviewInvalid("성공 기준 인터뷰를 먼저 완료해 주세요")
    incident = _edited_incident(body.incident, state)
    ctx = getattr(request.app.state, "postings", None)
    if ctx is None or ctx.llm is None or ctx.prompts is None:
        raise ServiceUnavailable("기준 답안 검증기가 준비되지 않았습니다")
    try:
        record = await check_answer(incident, state, ctx)
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        raise ServiceUnavailable(
            "기준 답안을 검증하지 못했습니다. 마지막 저장 상태에서 다시 시도해 주세요"
        ) from exc
    state["incident_draft"] = incident.model_dump(mode="json")
    _record_answer_validation(state, record)
    return await _save(request, row, body.revision, state)


@router.get("/{interview_id}/posting-options")
async def posting_options(interview_id: str, request: Request, postings: PostingsDep):
    await _load(request, interview_id)
    return {
        "subs": [
            {"id": key, "label": value["label"]} for key, value in postings.lists.subs.items()
        ],
        "industries": [
            {"id": key, "label": value} for key, value in postings.lists.industries.items()
        ],
    }


def _message_received(row: dict[str, Any], body: MessageRequest) -> bool:
    if body.message_id is None:
        return False
    for key in ("messages", "scope_messages", "incident_messages"):
        for entry in row["state"].get(key, []):
            if entry.get("message_id") == str(body.message_id) and entry["role"] == "user":
                text = (
                    body.text.strip()
                    if key == "messages"
                    else sanitize_interview_text(body.text, company=row["state"]["company"])
                )
                if entry["text"] != text:
                    raise InterviewConflict("같은 메시지 ID로 다른 답변을 보낼 수 없습니다")
                return True
    return False


async def _draft_hiring_jd(request: Request, state: dict[str, Any], brief: list[str]) -> None:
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
    state["jd_warnings"] = jd_warnings(state["jd_text"], brief) + result.parsed.questions
    state["stage"] = "jd_review"


async def _message_turn(
    interview_id: str,
    body: MessageRequest,
    request: Request,
    *,
    on_delta: TextCallback | None = None,
) -> dict[str, Any]:
    row = await _load(request, interview_id)
    if _message_received(row, body):
        return _view(row)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "brief", "scope_interview", "incident_interview", "incident_review")
    if state["stage"] == "scope_interview":
        try:
            answer = sanitize_interview_text(body.text, company=state["company"])
        except ValueError as exc:
            raise InterviewInvalid(str(exc)) from None
        if not answer:
            raise InterviewInvalid("빈 답변은 저장할 수 없습니다")
        fields = state["scope_fields"]
        answers = state["scope_answers"]
        field = fields[len(answers)]
        answers[field] = answer
        if answer not in ("미정", "아직 미정"):
            state["team_context"][field] = answer
        messages = state["scope_messages"]
        messages.append(
            {
                "role": "user",
                "text": answer,
                **({"message_id": str(body.message_id)} if body.message_id else {}),
            }
        )
        if len(answers) < len(fields):
            messages.append({"role": "assistant", "text": _SCOPE_QUESTIONS[fields[len(answers)]]})
        else:
            state["stage"] = "incident_interview"
        return await _save(request, row, body.revision, state)
    if state["stage"] != "brief":
        try:
            text = sanitize_interview_text(body.text, company=state["company"])
        except ValueError as exc:
            raise InterviewInvalid(str(exc)) from None
        if not text:
            raise InterviewInvalid("빈 답변은 저장할 수 없습니다")
        state["incident_messages"] = [
            *state.get("incident_messages", []),
            {
                "role": "user",
                "text": text,
                **({"message_id": str(body.message_id)} if body.message_id else {}),
            },
        ]
        await _incident_turn(request, interview_id, state, on_delta=on_delta)
        return await _save(request, row, body.revision, state)
    brief = [*state["brief"], body.text.strip()]
    messages = [
        *state["messages"],
        {
            "role": "user",
            "text": body.text.strip(),
            **({"message_id": str(body.message_id)} if body.message_id else {}),
        },
    ]
    if len(brief) < len(_PROMPTS):
        messages.append({"role": "assistant", "text": _PROMPTS[len(brief)]})
    else:
        await _draft_hiring_jd(request, state, brief)
        messages.append(
            {
                "role": "assistant",
                "text": "공고 초안을 만들었습니다. 사실과 필수·우대 조건을 확인하고 문안을 확정해 주세요.",
            }
        )
    state["brief"] = brief
    state["messages"] = messages
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/messages")
async def message(interview_id: str, body: MessageRequest, request: Request) -> dict[str, Any]:
    return await _message_turn(interview_id, body, request)


async def _stream_input(
    interview_id: str, body: MessageRequest, request: Request
) -> tuple[dict[str, Any], str]:
    row = await _load(request, interview_id)
    if not _message_received(row, body):
        _expect_revision(row, body.revision)
        _require(row["state"], "brief", "scope_interview", "incident_interview", "incident_review")
    try:
        text = sanitize_interview_text(body.text, company=row["state"]["company"])
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    if not text:
        raise InterviewInvalid("빈 답변은 저장할 수 없습니다")
    return row, text


@router.post("/{interview_id}/messages/stream", response_class=EventSourceResponse)
async def stream_message(
    interview_id: str,
    body: MessageRequest,
    request: Request,
    incoming: Annotated[tuple[dict, str], Depends(_stream_input)],
) -> AsyncIterator[ServerSentEvent]:
    row, text = incoming

    yield ServerSentEvent(event="accepted", data={"text": text})
    queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue(maxsize=32)

    async def emit(event: str, data: dict) -> None:
        await queue.put((event, data))

    async def process() -> None:
        try:
            result = await _message_turn(interview_id, body, request, on_delta=QuestionStream(emit))
            if row["state"]["stage"] == "brief":
                messages = result.get("messages")
            elif result["stage"] == "scope_interview":
                messages = result.get("scope_messages")
            else:
                messages = result.get("incident_messages")
            if messages and messages[-1]["role"] == "assistant":
                await emit("assistant", {"text": messages[-1]["text"]})
            await emit("done", result)
        except DomainError as exc:
            await emit("error", {"code": exc.code, "message": exc.message})
        except Exception as exc:
            logger.error("interview stream failed type=%s", type(exc).__name__)
            await emit(
                "error",
                {
                    "code": "service_unavailable",
                    "message": "답변을 받지 못했습니다. 입력 내용을 확인하고 다시 보내 주세요.",
                },
            )
        finally:
            current = asyncio.current_task()
            if current is not None and not current.cancelling():
                await queue.put(None)

    task = asyncio.create_task(process())
    try:
        while (item := await queue.get()) is not None:
            yield ServerSentEvent(event=item[0], data=item[1])
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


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
        "trap_interview",
        "success_interview",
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
    if body.text.strip():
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
        "coding_templates": CODING_TEMPLATES,
        "default_template_id": state.get("template_id") or TEMPLATE_FOR_SUB.get(profile.sub or ""),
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
    try:
        template = coding_template(profile.sub or "", body.template_id or state.get("template_id"))
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None
    state["template_id"] = template.manifest.template_id
    state["competency_ids"] = body.competency_ids
    return await _save(request, row, body.revision, state)


def _incident(
    state: dict[str, Any],
) -> tuple[PublicIncident, Literal["public_fixed", "known_problem"]]:
    confirmation = state.get("incident_confirmation")
    if not state.get("incident_confirmed") or not confirmation:
        raise InterviewInvalid("사례·답안 확인 단계를 먼저 완료해 주세요")
    incident = PublicIncident.model_validate(state["incident_confirmed"])
    source = state.get("incident_source")
    if source not in ("public_fixed", "known_problem") or confirmation.get(
        "sha256"
    ) != _incident_digest(incident):
        raise InterviewInvalid("사례 확인본이 바뀌었습니다. 다시 확인해 주세요")
    if source == "known_problem" and (
        not incident.known_incident_cases
        or any(not c.answer_text.strip() for c in incident.known_incident_cases)
    ):
        raise InterviewInvalid("성공 기준을 바탕으로 정리한 기준 답안을 확인해 주세요")
    if source == "known_problem" and not validation_current(incident, state):
        raise InterviewInvalid("기준 답안 검증을 완료하고 담당자가 다시 확인해 주세요")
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
        "trap_interview",
        "success_interview",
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
        if messages or any(state["project"].values()):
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
    if source == "known_problem" and state.get("trap_answers") is None:
        raise InterviewInvalid("처음 시도한 대응 스텝을 먼저 확인해 주세요")
    if source == "known_problem" and any(
        not c.answer_text.strip() for c in body.incident.known_incident_cases
    ):
        raise InterviewInvalid("성공 기준을 바탕으로 정리한 기준 답안을 확인해 주세요")
    if body.reviewer is not None and not body.reviewer.strip():
        raise InterviewInvalid("사례 확인자를 입력해 주세요")
    if source == "public_fixed":
        if body.incident != draft:
            raise InterviewInvalid("공개 사례를 수정하려면 인터뷰 사례로 다시 작성해 주세요")
        incident = draft
    else:
        if state.get("incident_missing"):
            raise InterviewInvalid("부족한 사례 정보를 먼저 확인해 주세요")
        incident = _edited_incident(body.incident, state)
        if not validation_current(incident, state):
            raise InterviewInvalid("변경한 사례·답안의 근거와 해법·함정 판별을 다시 검증해 주세요")
    state.update(
        incident_draft=incident.model_dump(mode="json"),
        incident_confirmed=incident.model_dump(mode="json"),
        incident_confirmation={
            **({"reviewer": body.reviewer.strip()} if body.reviewer is not None else {}),
            "at": datetime.now(UTC).isoformat(),
            "revision": body.revision,
            "sha256": _incident_digest(incident),
        },
        spec=None,
        competency_ids=[],
        stage="competencies",
    )
    return await _save(request, row, body.revision, state)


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
    common_store = getattr(request.app.state, "common_store", None)
    if common_store is None:
        raise ServiceUnavailable("공통 과제 저장소가 준비되지 않았습니다")
    profile = await _profile(request, ontology, state["posting_id"])
    _, matches = await _competencies(ontology, profile)
    selected = set(body.competency_ids)
    profile = profile.model_copy(
        update={"competencies": [c for c in profile.competencies if c.competency_id in selected]}
    )
    matches = [e for e in matches if e.competency_id in selected]
    project = ProjectTags.model_validate(state["project"])
    incident, source = _incident(state)
    try:
        template = coding_template(profile.sub or "", body.template_id or state.get("template_id"))
        coding_incident, seed_provenance = await prepare_coding_incident(
            incident,
            template,
            llm=ctx.llm,
            prompts=ctx.prompts,
            ontology_version=profile.ontology_version,
        )
    except (ValueError, SchemaViolation, EmptyResponse, TransientLLMError) as exc:
        raise InterviewInvalid(
            "인터뷰의 성공 기준을 코딩 과제로 정리하지 못했습니다. 코딩 환경과 기준 답안을 확인해 주세요"
        ) from exc
    built = await build_common(
        profile,
        matches,
        task_id=f"{interview_id}-common-{row['revision']}",
        ontology_version=profile.ontology_version,
        ontology=ontology,
        incidents={profile.sub or "": coding_incident},
        task_kind="feature",
    )
    if built.task is None or built.ctx is None:
        raise InterviewInvalid("선택 역량의 과제 근거가 부족합니다")
    assert template.manifest.stack is not None
    language = template.manifest.stack.language
    env = built.task.tech_env.model_copy(
        update={
            "languages": ["Java" if language.lower() == "java" else language],
            "frameworks": [template.manifest.stack.framework]
            if template.manifest.stack.framework
            else [],
            "basis": "담당자가 선택한 코딩 환경",
        }
    )
    built.task = built.task.model_copy(update={"tech_env": env})
    built.ctx.env = env
    reviewer_note = state.get("review_note") or ""
    if scope := state.get("team_context"):
        labels = {
            "expected_outcome_90_days": "90일 내 기대 성과",
            "decision_situation": "평가할 판단 상황과 기준",
        }
        scope_note = "\n".join(f"{labels[field]}: {value}" for field, value in scope.items())
        reviewer_note = (
            "확인된 사례와 기준 답안을 유지하며 아래 채용 맥락을 과제의 소재와 산출물에 반영하세요.\n"
            f"{scope_note}\n{reviewer_note}"
        )
    result = await draft_feature_task(
        built.ctx, llm=ctx.llm, prompts=ctx.prompts, reviewer_note=reviewer_note or None
    )
    if result.output is None:
        raise ServiceUnavailable("과제 초안을 만들지 못했습니다. 다시 시도해 주세요")
    task = apply_feature(built.task, result)
    task = task.model_copy(
        update={
            "template_id": template.manifest.template_id,
            "feature_seed": coding_incident.feature,
        }
    )
    if source == "known_problem":
        task = task.model_copy(
            update={
                "review_flags": [
                    flag for flag in task.review_flags if not flag.startswith("공개 사례 기반")
                ]
            }
        )
    if task.behavioral_anchors is None:
        raise InterviewInvalid("평가 행동 기준이 생성되지 않아 명세를 승인할 수 없습니다")
    if {c.competency_id for c in task.target_competencies} != selected:
        raise InterviewInvalid(
            "선택한 역량 일부가 공통 과제에 포함되지 않았습니다. 측정 역량을 다시 골라 주세요"
        )
    analysis = await draft_analysis_request(task, built.ctx, llm=ctx.llm, prompts=ctx.prompts)
    task = apply_analysis(task, analysis)
    slots = await build_slots(
        profile, matches, task, built.ctx, ontology=ontology, llm=ctx.llm, prompts=ctx.prompts
    )
    task = task.model_copy(update={"slots": slots.slots})
    provenance = [*seed_provenance, *result.provenance, *analysis.provenance, *slots.provenance]
    saved = await common_store.save_draft(
        CommonKey(state["posting_id"], profile.ontology_version, f"interview:{interview_id}"),
        task,
        provenance,
    )
    task = saved.task
    general, targeted = questions_for(task)
    if not general or not targeted:
        raise InterviewInvalid("자료와 숨은 조건에 연결된 질문을 만들지 못했습니다")
    spec = InterviewSpec(
        posting_id=state["posting_id"],
        ontology_version=profile.ontology_version,
        competency_ids=body.competency_ids,
        project=project,
        incident_source=source,
        incident=incident,
        incident_confirmation=state["incident_confirmation"],
        incident_provenance=[
            *state.get("incident_provenance", []),
            *state.get("answer_provenance", []),
            *state.get("answer_validation_provenance", []),
        ],
        answer_validation=state.get("answer_validation") if source == "known_problem" else None,
        team_context=state.get("team_context") or None,
        common_task=task,
        extension_slots=task.slots,
        generation_provenance=provenance,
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
    return await _save(request, row, body.revision, state)


@router.post("/{interview_id}/answers/{question_id}/draft")
async def draft_targeted_answer(
    interview_id: str, question_id: str, body: TargetedAnswerDraftRequest, request: Request
) -> TargetedAnswerDraftOutput:
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    state = row["state"]
    _require(state, "task_review")
    spec = InterviewSpec.model_validate(state["spec"])
    question = next((q for q in spec.targeted_questions if q.question_id == question_id), None)
    if question is None:
        raise InterviewInvalid("현재 과제의 심화 질문을 선택해 주세요")
    try:
        text = sanitize_interview_text(body.question, company=state["company"]).strip()
        if not text:
            raise ValueError("심화 질문을 입력해 주세요")
    except ValueError as exc:
        raise InterviewInvalid(str(exc)) from None

    ctx = getattr(request.app.state, "postings", None)
    if ctx is None or ctx.llm is None or ctx.prompts is None:
        raise ServiceUnavailable("기준 답안 초안 생성기가 준비되지 않았습니다")
    task_json = spec.common_task.model_dump_json(
        include={
            "scenario": True,
            "requirements": {"__all__": {"text"}},
            "facts": {"__all__": {"topic", "ask_when", "answer", "answer_hint"}},
            "clarifications": {
                "__all__": {"topic", "ask_when", "match_terms", "answer", "answer_hint"}
            },
            "artifacts": {"__all__": {"title", "content"}},
        }
    )
    try:
        prompt = assemble(
            ctx.prompts.get("interview_targeted_answer"),
            TargetedAnswerDraftInput(
                question=text, hidden_condition=question.hidden_condition, task_json=task_json
            ),
            ontology_version=spec.ontology_version,
        )
        for _ in range(2):
            result = await ctx.llm.call(prompt, TargetedAnswerDraftOutput)
            answer = sanitize_interview_text(result.parsed.answer, company=state["company"])
            # 한글 조사나 마크다운 기호에 붙은 자료 ID도 검출한다.
            if not re.search(r"(?<![A-Za-z0-9])[aA][0-9]+(?![A-Za-z0-9])", answer):
                draft = TargetedAnswerDraftOutput(answer=answer)
                break
        else:
            raise ValueError("기준 답안 초안에 내부 자료 ID가 포함되었습니다")
    except (SchemaViolation, EmptyResponse, TransientLLMError, ValueError) as exc:
        raise ServiceUnavailable("기준 답안 초안을 만들지 못했습니다. 다시 시도해 주세요") from exc
    _expect_revision(await _load(request, interview_id), body.revision)
    return draft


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
        "trap_interview",
        "success_interview",
        "incident_review",
        "competencies",
        "task_review",
        "approved",
    )
    _expect_revision(row, body.revision)
    if body.target not in ("jd", "all", "project", "incident", "trap", "success"):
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
        if body.text.strip():
            await _incident_turn(request, interview_id, state)
    elif body.target == "success":
        state.update(
            incident_confirmed=None,
            incident_confirmation=None,
            spec=None,
            competency_ids=[],
            stage="success_interview",
            answer_validation=None,
        )
    elif body.target == "trap":
        state.update(
            incident_confirmed=None,
            incident_confirmation=None,
            spec=None,
            competency_ids=[],
            stage="trap_interview",
            answer_validation=None,
        )
    elif body.target == "incident":
        state.update(
            incident_confirmed=None,
            incident_confirmation=None,
            spec=None,
            competency_ids=[],
            stage="incident_review" if state.get("incident_draft") else "incident_interview",
        )
    elif body.target == "common":
        if body.task is None or state["spec"] is None:
            state.update(stage="competencies", spec=None)
        else:
            spec = InterviewSpec.model_validate(state["spec"])
            if (
                body.task.track != "common"
                or body.task.task_kind != "feature"
                or body.task.template_id != spec.common_task.template_id
                or body.task.feature_seed != spec.common_task.feature_seed
                or body.task.target_competencies != spec.common_task.target_competencies
            ):
                raise InterviewInvalid("공통 과제의 트랙·측정 역량은 바꿀 수 없습니다")
            common_store = getattr(request.app.state, "common_store", None)
            if common_store is None:
                raise ServiceUnavailable("공통 과제 저장소가 준비되지 않았습니다")
            saved = await common_store.save_draft(
                CommonKey(spec.posting_id, spec.ontology_version, f"interview:{interview_id}"),
                body.task,
                spec.generation_provenance,
            )
            edited_task = saved.task
            general, targeted = questions_for(edited_task)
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
                                flag.startswith((FLAG_DRAFT_FAILED, "과제 서술 자동 검증 실패"))
                                and flag not in new_task_flags
                            )
                        ),
                        *new_task_flags,
                    ]
                )
            )
            spec = spec.model_copy(
                update={
                    "common_task": edited_task,
                    "extension_slots": edited_task.slots,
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
                    "review_flags": review_flags,
                }
            )
            state.update(
                stage="task_review",
                spec=spec.model_dump(mode="json"),
            )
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
    if (
        spec.common_task.task_kind != "feature"
        or not spec.common_task.template_id
        or spec.common_task.feature_seed is None
    ):
        raise InterviewInvalid(
            "이전 진단 명세입니다. 평가 역량 단계에서 코딩 과제를 다시 생성해 주세요"
        )
    common_store = getattr(request.app.state, "common_store", None)
    if common_store is None or await common_store.missing([spec.common_task.task_id]):
        raise InterviewInvalid("공통 과제 저장본이 없습니다. 코딩 과제를 다시 생성해 주세요")
    incident, source = _incident(state)
    if (
        spec.incident != incident
        or spec.incident_source != source
        or spec.incident_confirmation != state["incident_confirmation"]
        or (
            source == "known_problem"
            and (
                spec.answer_validation is None
                or spec.answer_validation.model_dump(mode="json") != state.get("answer_validation")
            )
        )
    ):
        raise InterviewInvalid("확인한 사례로 과제를 다시 생성해 주세요")
    if not all(q.answer for q in spec.targeted_questions):
        raise InterviewInvalid("짚은 질문의 답을 모두 확인해야 합니다")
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
    if not await _store(request).approve(
        interview_id, body.revision, payload, body.reviewer, common_id=spec.common_task.task_id
    ):
        raise InterviewConflict("인터뷰 판본이 바뀌었거나 이미 승인되었습니다")
    return {"interview_id": interview_id, "revision": body.revision, "status": "approved"}


@router.post("/{interview_id}/builds", status_code=202)
async def build_interview(interview_id: str, body: BuildInterviewRequest, request: Request):
    row = await _load(request, interview_id)
    _expect_revision(row, body.revision)
    _require(row["state"], "approved")
    approved = await _store(request).approved(interview_id, body.revision - 1)
    if approved is None:
        raise InterviewInvalid("승인한 명세 판본을 찾을 수 없습니다")
    task = TaskItem.model_validate(approved["payload"]["common_task"])
    builds = getattr(request.app.state, "builds", None)
    if builds is None:
        raise ServiceUnavailable("코딩 과제 빌더가 준비되지 않았습니다")
    try:
        ready = next(
            (
                item
                for item in await builds.builds(task.task_id)
                if item.status in ("review", "approved", "published")
            ),
            None,
        )
        if ready is not None:
            build, created = ready, False
        else:
            build, created = await builds.request_build(task.task_id, approved["approved_by"])
    except (KeyError, BuildRuleError) as exc:
        raise InterviewInvalid("코딩 과제 명세를 다시 생성하고 승인해 주세요") from exc
    return {
        "build_id": build.build_id,
        "status": build.status,
        "created": created,
        "url": f"/ui/builds.html#{build.build_id}",
    }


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
        "task_mode": "coding" if task.get("task_kind") == "feature" else "diagnostic",
        "title": task["title"],
        "scenario": task["scenario"],
        "deliverables": task["deliverables"],
        "time_limit_min": task["time_limit_min"],
        "constraints": task["constraints"],
        "max_requests": task["max_requests"],
        "materials": [
            {"artifact_id": a["artifact_id"], "title": a["title"]} for a in task["artifacts"]
        ],
        "code_package_ref": {"common_id": task["task_id"], "template_id": task["template_id"]}
        if task.get("task_kind") == "feature" and task.get("template_id")
        else None,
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
        **({"result_rubrics": spec["result_rubrics"]} if spec.get("result_rubrics") else {}),
    }
