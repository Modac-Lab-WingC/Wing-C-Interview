"""가상 사실과 가짜 LLM으로 추가 질문·사례 확인·과제 인계를 검증한다."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from task_spec.api.app import create_app
from task_spec.api.routers import interviews
from task_spec.interview_incidents import prepare_incident
from task_spec.llm import LLMClient
from task_spec.llm.backend import Completion
from task_spec.llm.fake import FakeBackend
from task_spec.prompting import PromptRegistry
from task_spec.schemas import PublicIncident
from task_spec.schemas.interview_answer import (
    InterviewAnswerCheckOutput,
    InterviewAnswerOutput,
)
from task_spec.schemas.interview_incident import IncidentInterviewOutput
from tests.api.conftest import make_settings

FACTS = {
    "symptom": "재시도 때 중복 저장",
    "root_cause": "요청 식별자 검증 누락을 코드에서 확인",
    "accepted_fixes": "요청 식별자를 검증해 중복 저장이 사라짐",
    "naive_fix": "재시도 금지",
    "why_naive_fails": "통신 실패 복구를 막음",
    "conditions": "응답 유실 뒤 재시도 시",
}
PROJECT = "[개요]\n가상 배송 서비스\n[기능 명세]\n상태 기록 API\n[알려진 문제]\n" + "\n".join(
    FACTS.values()
)


SUCCESS = {
    "reproduction": "응답 유실 뒤 같은 요청을 재시도한다",
    "expected_result": "상태가 중복 저장되지 않아야 한다",
    "invariants": "통신 실패 뒤에도 정상 복구할 수 있어야 한다",
    "verification": "같은 요청을 재시도하고 저장 결과를 대조한다",
    "alternatives": "중복 저장을 막고 복구를 유지하는 방법을 인정한다",
}


def answer_output(**updates):
    return InterviewAnswerOutput(
        **{
            "answer_text": "[재현 조건] 응답 유실 뒤 재시도\n[성공 기준] 상태가 중복 저장되지 않아야 한다\n[지켜야 할 조건] 통신 실패 뒤에도 정상 복구할 수 있어야 한다\n[확인 방법] 같은 요청을 재시도하고 저장 결과를 대조한다\n[인정할 해법과 조건] 중복 저장을 막고 복구를 유지하는 방법을 인정한다",
            "trap_answer_text": "[실패한 판단] 재시도 금지\n[실패를 가르는 근거] 통신 실패 복구를 막음\n[올바른 판단 기준] 중복 저장을 막으면서 복구를 유지한다",
            "evidence": [SUCCESS["expected_result"], FACTS["root_cause"]],
            **updates,
        }
    )


def check_output(*, answer=None, trap=True, updates=None):
    answer = answer or answer_output()
    texts = [(False, answer.answer_text), *([(True, answer.trap_answer_text)] if trap else [])]
    return InterviewAnswerCheckOutput.model_validate(
        {
            "claims": [
                {
                    "text": line,
                    "is_trap": is_trap,
                    "status": "pass",
                    "evidence": [SUCCESS["expected_result"]],
                    "reason": "담당자 입력과 조건을 대조함",
                }
                for is_trap, text in texts
                for line in text.splitlines()
                if line.strip()
                and not (line.strip().startswith("[") and line.strip().endswith("]"))
            ],
            "checks": [
                {
                    "topic": topic,
                    "status": "pass",
                    "reason": "원문 요구와 답안의 판정 조건이 일치함",
                }
                for topic in (
                    "grounding",
                    "causality",
                    "correct_solution",
                    "alternatives",
                    "trap_discrimination",
                    "verification",
                )
            ],
            "probes": [
                {"probe_id": "p1", "verdict": "accept", "reason": "성공 조건을 만족함"},
                *(
                    [
                        {
                            "probe_id": "p2",
                            "verdict": "reject",
                            "reason": "실패 관찰과 복구 요구 위반",
                        }
                    ]
                    if trap
                    else []
                ),
            ],
            "questions": [],
            **(updates or {}),
        }
    )


async def success_step(client, backend, store):
    push(backend, answer_output())
    push(backend, check_output(trap=not store.row["state"]["trap_answers"].get("unknown")))
    response = await post(client, store, "success", **SUCCESS)
    assert response.status_code == 200, response.text
    return response.json()


def case() -> PublicIncident:
    return PublicIncident(
        incident_id="pub:sw.backend:interview-draft",
        sub="sw.backend",
        title="중복 저장 사례",
        org="잘못된 조직",
        url="https://invalid.example",
        published="2020",
        source_lang="ko",
        verified=True,
        symptom=FACTS["symptom"],
        root_cause=FACTS["root_cause"],
        naive_fix=FACTS["naive_fix"],
        why_naive_fails=FACTS["why_naive_fails"],
        key_insight="요청 식별자의 검증 여부",
        deep_structure="동일 요청을 다시 처리하지 않는다",
        accepted_fixes=[FACTS["accepted_fixes"]],
        tech=[],
    )


def complete_output(**updates) -> IncidentInterviewOutput:
    return IncidentInterviewOutput(
        **{
            "incident": case(),
            "conditions": FACTS["conditions"],
            "evidence": {k: [v] for k, v in FACTS.items()},
            **updates,
        }
    )


class MemoryStore:
    def __init__(self):
        self.row = None
        self.snapshots = {}

    async def create(self, state):
        self.row = {"id": "int-fake", "revision": 1, "state": copy.deepcopy(state)}
        return copy.deepcopy(self.row)

    async def get(self, interview_id):
        return copy.deepcopy(self.row) if self.row and self.row["id"] == interview_id else None

    async def save(self, interview_id, revision, state):
        if not self.row or self.row["revision"] != revision:
            return None
        self.row.update(revision=revision + 1, state=copy.deepcopy(state))
        return copy.deepcopy(self.row)

    async def approve(self, interview_id, revision, payload, reviewer):
        if self.row["revision"] != revision:
            return False
        self.snapshots[revision] = {
            "payload": copy.deepcopy(payload),
            "approved_by": reviewer,
            "approved_at": datetime.now(UTC),
        }
        self.row["revision"] += 1
        self.row["state"]["stage"] = "approved"
        return True

    async def approved(self, interview_id, revision):
        return copy.deepcopy(self.snapshots.get(revision))


@pytest.fixture
async def session(tmp_path):
    backend = FakeBackend()
    store = MemoryStore()
    app = create_app(settings=make_settings(tmp_path))
    app.state.interview_store = store
    app.state.postings = SimpleNamespace(
        llm=LLMClient({"opencode": backend}),
        prompts=PromptRegistry(Path("prompts")),
        lists=SimpleNamespace(version="onto-test"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = (
            await client.post("/interviews", json={"company": "가상 회사", "title": "백엔드"})
        ).json()
        store.row["state"].update(
            stage="project", posting_id="test-posting", incident_sub="sw.backend"
        )
        yield client, backend, store, app, created


def push(backend, output):
    backend.push(Completion(output.model_dump_json()))


async def post(client, store, suffix, **data):
    return await client.post(
        f"/interviews/int-fake/{suffix}", json={"revision": store.row["revision"], **data}
    )


async def confirmed_case(client, backend, store):
    push(backend, complete_output())
    review = await post(client, store, "project", text=PROJECT)
    assert review.status_code == 200, review.text
    trapped = await post(
        client,
        store,
        "trap",
        attempted_fix=FACTS["naive_fix"],
        observed_result="복구가 막힘",
        why_failed=FACTS["why_naive_fails"],
    )
    assert trapped.status_code == 200, trapped.text
    draft = (await success_step(client, backend, store))["incident_draft"]
    confirmed = await post(
        client, store, "incident/confirm", incident=draft, reviewer="가상 확인자"
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


async def test_followup_then_fresh_json_confirmation_and_invalidation(session):
    client, backend, store, app, _ = session
    # 인터뷰 사례는 공개 사례 파일이 없어도 생성된다.
    app.state.settings = make_settings(Path("/tmp"), incidents_dir=Path("/missing-incidents"))
    push(
        backend,
        IncidentInterviewOutput(
            missing_fields=["root_cause"], question="원인은 어떻게 확인했나요?"
        ),
    )
    first = await post(client, store, "project", text=PROJECT.replace(FACTS["root_cause"], ""))
    assert first.status_code == 200
    assert first.json()["stage"] == "incident_interview"
    assert first.json()["incident_messages"][-1]["text"] == "원인은 어떻게 확인했나요?"
    assert (await post(client, store, "generate", competency_ids=["c1", "c2"])).status_code == 409
    push(backend, complete_output())
    reply = await post(client, store, "messages", text=FACTS["root_cause"])
    assert reply.status_code == 200, reply.text
    assert reply.json()["stage"] == "trap_interview"
    trapped = await post(
        client,
        store,
        "trap",
        attempted_fix=FACTS["naive_fix"],
        observed_result="복구가 막힘",
        why_failed=FACTS["why_naive_fails"],
    )
    assert trapped.status_code == 200, trapped.text
    assert trapped.json()["stage"] == "success_interview"
    state = await success_step(client, backend, store)
    assert state["stage"] == "incident_review" and state["incident_confirmed"] is None
    draft = PublicIncident.model_validate(state["incident_draft"])
    assert draft.incident_id == "pub:sw.backend:interview-fake"
    assert draft.org == "[ORG_1]" and draft.url == draft.published == "" and not draft.verified
    assert FACTS["conditions"] in draft.symptom
    assert len(state["incident_provenance"]) == 2
    assert state["incident_evidence"]["root_cause"] == [FACTS["root_cause"]]
    tampered = {**state["incident_draft"], "sub": "sw.frontend"}
    assert (
        await post(client, store, "incident/confirm", incident=tampered, reviewer="확인자")
    ).status_code == 422
    assert (
        await post(
            client, store, "incident/confirm", incident=state["incident_draft"], reviewer=" "
        )
    ).status_code == 422
    confirmed = await post(
        client, store, "incident/confirm", incident=state["incident_draft"], reviewer="확인자"
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["stage"] == "competencies"
    assert not confirmed.json()["incident_confirmed"]["verified"]
    stale = await client.post(
        "/interviews/int-fake/incident/confirm",
        json={
            "revision": state["revision"],
            "incident": state["incident_draft"],
            "reviewer": "확인자",
        },
    )
    assert stale.status_code == 409
    revised = await post(client, store, "revise", target="incident", note="원인 설명 정정")
    assert revised.status_code == 200 and revised.json()["incident_confirmed"] is None
    assert revised.json()["stage"] == "incident_review"


async def test_public_case_requires_explicit_selection_and_confirmation(session):
    client, _, store, _, _ = session
    empty = await post(client, store, "project", text="")
    assert empty.json()["stage"] == "incident_interview"
    assert empty.json()["incident_draft"] is None
    selected = await post(client, store, "incident/source", source="public_fixed")
    assert selected.status_code == 200
    assert selected.json()["stage"] == "incident_review"
    assert selected.json()["incident_confirmed"] is None
    draft = selected.json()["incident_draft"]
    assert (
        await post(
            client,
            store,
            "incident/confirm",
            incident={**draft, "title": "수정"},
            reviewer="확인자",
        )
    ).status_code == 422
    response = await post(client, store, "incident/confirm", incident=draft)
    assert response.status_code == 200
    assert interviews._incident(store.row["state"])[1] == "public_fixed"


async def test_secrets_and_bad_model_output_do_not_advance_or_save(session):
    client, backend, store, _, _ = session
    assert (await post(client, store, "project", text="password=private")).status_code == 422
    assert not backend.calls
    await post(client, store, "project", text="")
    assert (await post(client, store, "messages", text="hello@example.com")).status_code == 422
    previous = copy.deepcopy(store.row)
    backend.push(Completion("broken-json")).push(Completion("broken-again"))
    response = await post(client, store, "messages", text="중복 저장이 발생했다")
    assert response.status_code == 503
    assert store.row == previous


def test_grounding_blocks_fake_quotes_unknown_cause_and_invented_numbers():
    kwargs = dict(interview_id="int-fake", sub="sw.backend", source=PROJECT, company="가상 회사")
    bad = complete_output(evidence={k: ["존재하지 않는 근거"] for k in FACTS})
    assert prepare_incident(bad, **kwargs)[0] is None
    unknown = {k: [v] for k, v in FACTS.items()}
    unknown["root_cause"] = ["원인은 모름"]
    assert (
        prepare_incident(
            complete_output(evidence=unknown), **{**kwargs, "source": PROJECT + "\n원인은 모름"}
        )[0]
        is None
    )
    undecided = {**{k: [v] for k, v in FACTS.items()}, "symptom": ["미정"]}
    draft, missing, _ = prepare_incident(
        complete_output(evidence=undecided), **{**kwargs, "source": PROJECT + "\n미정"}
    )
    assert draft is None and missing == ["symptom"]
    invented = complete_output(incident=case().model_copy(update={"symptom": "동시 요청 999개"}))
    with pytest.raises(ValueError, match="수치"):
        prepare_incident(invented, **kwargs)


async def test_legacy_working_copy_returns_to_incident_review_but_snapshots_survive(session):
    client, _, store, _, _ = session
    store.snapshots[1] = {
        "payload": {"legacy": "approved"},
        "approved_by": "확인자",
        "approved_at": datetime.now(UTC),
    }
    store.row["state"].update(stage="task_review", spec={"legacy": "draft"})
    state = (await client.get("/interviews/int-fake")).json()
    assert state["stage"] == "incident_interview"
    assert store.snapshots[1]["payload"] == {"legacy": "approved"}


async def test_continue_without_reviewer_keeps_validation_and_records_the_selected_version(session):
    client, backend, store, _, _ = session
    push(backend, complete_output())
    await post(client, store, "project", text=PROJECT)
    await post(client, store, "trap", unknown=True)
    state = await success_step(client, backend, store)
    draft = state["incident_draft"]
    edited = copy.deepcopy(draft)
    edited["known_incident_cases"][0]["answer_text"] += "\n추가로 쓴 기준"
    assert (await post(client, store, "incident/confirm", incident=edited)).status_code == 422
    response = await post(client, store, "incident/confirm", incident=draft)
    assert response.status_code == 200, response.text
    selected = response.json()
    assert selected["stage"] == "competencies"
    assert selected["incident_confirmed"] == draft
    record = selected["incident_confirmation"]
    assert set(record) == {"at", "revision", "sha256"}
    assert record["revision"] == state["revision"]
    assert record["sha256"] == interviews._incident_digest(PublicIncident.model_validate(draft))
