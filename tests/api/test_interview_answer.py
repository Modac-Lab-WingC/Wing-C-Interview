"""기준 답안은 근거를 확인하고 담당자 승인 뒤 생성기로 전달한다."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from task_spec.interviews import InterviewSpec, ProjectTags, TargetedQuestion
from task_spec.llm import LLMClient
from task_spec.schemas import TaskItem
from task_spec.schemas.interview_answer import TargetedAnswerDraftOutput
from task_spec.spec.incidents import incident_block
from tests.api.test_interview_incident import (
    PROJECT,
    SUCCESS,
    answer_output,
    case,
    check_output,
    complete_output,
    post,
    push,
    success_step,
)
from tests.api.test_interview_incident import session as session
from tests.spec.test_feature import _skeleton


def _task(**over: Any) -> TaskItem:
    base = _skeleton().model_dump()
    base |= {
        "title": "가상 주문 상태 변경 이력 추가",
        "scenario": "가상의 물류 회사가 주문 상태 변경마다 이력을 남기려 한다.",
        "requirements": [
            {"req_id": "r1", "text": "상태 변경 요청마다 이력을 남긴다"},
            {"req_id": "r2", "text": "이력을 최신순으로 조회한다"},
        ],
        "acceptance_public": [
            {"ac_id": "p1", "text": "성공한 변경 1건이면 이력 1건"},
            {"ac_id": "p2", "text": "조회 결과는 최신순"},
        ],
        "deliverables": ["핵심 구현", "테스트", "설계 메모"],
        "traps": [
            {
                "trap_id": "t1",
                "description": "요청 하나가 연결을 둘 쥐지 않는다",
                "why_ai_fails": "기록을 별도 단위로 즉시 쓴다",
            }
        ],
        "acceptance_hidden": [
            {"ac_id": "h1", "trap_id": "t1", "text": "동시 요청에서 모두 정상 응답"}
        ],
        "artifacts": [
            {
                "artifact_id": "a1",
                "title": "운영 설정",
                "content": "pool: 8\nthreads: 32",
                "role": "key",
            }
        ],
        "clarifications": [
            {
                "clarification_id": "c1",
                "topic": "피크 요청량",
                "answer": "마감 직전 동시 요청은 최대 32건입니다.",
                "reveals": ["t1"],
            }
        ],
    }
    base |= over
    return TaskItem.model_validate(base)


@pytest.mark.parametrize(
    "rejected_answers",
    [
        (),
        ("운영 설정(a2)을 참고해 주세요.",),
        ("_A6_을 확인해 주세요.",),
        ("a4에서 확인해 주세요.", "운영 설정(`a99`)을 참고해 주세요."),
    ],
    ids=["clean", "lowercase-id", "formatted-uppercase-id", "repeated-id"],
)
async def test_targeted_answer_draft_uses_edited_question_without_saving(
    session, monkeypatch, rejected_answers
):
    client, backend, store, app, _ = session
    incident = case()
    spec = InterviewSpec(
        posting_id="test-posting",
        ontology_version="onto-test",
        competency_ids=["c1", "c2"],
        project=ProjectTags(),
        incident_source="public_fixed",
        incident=incident,
        common_task=_task(),
        general_questions=[],
        targeted_questions=[
            TargetedQuestion(question_id="q1", question="원래 질문", hidden_condition="감사 기록")
        ],
        evaluation_intent=[],
    )
    store.row["state"].update(
        stage="task_review",
        incident_source="public_fixed",
        incident_confirmed=incident.model_dump(mode="json"),
        spec=spec.model_dump(mode="json"),
    )
    before = copy.deepcopy(store.row)
    for suffix, question, status in (
        ("answers/unknown/draft", "수정한 질문", 422),
        ("answers/q1/draft", "password=private", 422),
        ("answers/q1/draft", "수정한 질문", 409),
    ):
        response = await post(
            client,
            store,
            suffix,
            question=question,
            revision=before["revision"] + (status == 409),
        )
        assert response.status_code == status
    assert not backend.calls

    call = app.state.postings.llm.call

    async def check_question(prompt, output_model):
        message = prompt.messages[-1].content
        assert "수정한 질문" in message
        task_data = json.loads(message.split("과제 맥락과 자료: ", 1)[1])
        assert task_data["artifacts"] == [{"title": "운영 설정", "content": "pool: 8\nthreads: 32"}]
        assert set(task_data["requirements"][0]) == {"text"}
        assert "clarification_id" not in task_data["clarifications"][0]
        assert "자료 제목만 사용하세요" in prompt.messages[0].content
        return await call(prompt, output_model)

    monkeypatch.setattr(app.state.postings.llm, "call", check_question)
    draft = TargetedAnswerDraftOutput(answer="운영 설정에서 감사 기록의 보존 조건을 확인해 주세요.")
    for answer in rejected_answers:
        push(backend, TargetedAnswerDraftOutput(answer=answer))
    if len(rejected_answers) < 2:
        push(backend, draft)
    response = await post(client, store, "answers/q1/draft", question="수정한 질문")
    assert store.row == before
    if len(rejected_answers) == 2:
        assert len(backend.calls) == 2
        assert response.status_code == 503, response.text
        assert "a4" not in response.text and "a99" not in response.text
        return
    assert response.status_code == 200, response.text
    assert response.json() == draft.model_dump()
    assert len(backend.calls) == len(rejected_answers) + 1

    response = await post(client, store, "answers", answers={"q1": draft.answer})
    assert response.status_code == 200, response.text
    assert response.json()["spec"]["targeted_questions"][0]["answer"] == draft.answer


async def ready(client, backend, store):
    push(backend, complete_output())
    await post(client, store, "project", text=PROJECT)
    response = await post(client, store, "trap", unknown=True)
    assert response.status_code == 200, response.text
    assert response.json()["stage"] == "success_interview"


async def test_missing_criteria_followup_then_confirmed_answers_reach_incident(session):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    push(
        backend,
        answer_output(
            answer_text="",
            trap_answer_text="",
            missing_fields=["verification"],
            question="저장 결과는 어떻게 대조하나요?",
        ),
    )
    reply = await post(client, store, "success", **{**SUCCESS, "verification": "모름"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["stage"] == "success_interview"
    assert reply.json()["answer_question"] == "저장 결과는 어떻게 대조하나요?"
    draft = reply.json()["incident_draft"]
    assert (
        await post(client, store, "incident/confirm", incident=draft, reviewer="확인자")
    ).status_code == 409
    data = await success_step(client, backend, store)
    assert data["stage"] == "incident_review"
    assert len(data["answer_provenance"]) == 2
    assert data["answer_evidence"] == answer_output().evidence
    draft = data["incident_draft"]
    assert draft["known_incident_cases"][0]["answer_text"] == answer_output().answer_text
    from task_spec.schemas import PublicIncident

    assert answer_output().answer_text in incident_block(PublicIncident.model_validate(draft))
    empty = copy.deepcopy(draft)
    empty["known_incident_cases"][0]["answer_text"] = " "
    assert (
        await post(client, store, "incident/confirm", incident=empty, reviewer="확인자")
    ).status_code == 422
    draft["known_incident_cases"][0]["answer_text"] += "\n담당자가 확인한 검증 기준"
    assert (
        await post(client, store, "incident/confirm", incident=draft, reviewer="확인자")
    ).status_code == 422
    edited_answer = answer_output(answer_text=draft["known_incident_cases"][0]["answer_text"])
    push(backend, check_output(answer=edited_answer, trap=False))
    checked = await post(client, store, "incident/validate", incident=draft)
    assert checked.status_code == 200, checked.text
    assert checked.json()["answer_validation"]["passed"]
    confirmed = await post(client, store, "incident/confirm", incident=draft, reviewer="확인자")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["incident_confirmed"] == draft
    revised = await post(client, store, "revise", target="success", note="조건 보완")
    assert revised.json()["stage"] == "success_interview"
    assert revised.json()["incident_confirmed"] is None
    assert revised.json()["spec"] is None


@pytest.mark.parametrize(
    "update",
    [
        {"evidence": ["없는 근거"]},
        {"answer_text": "처리 시간은 999 밀리초 이하여야 한다"},
        {"answer_text": ""},
    ],
)
async def test_invalid_model_answer_does_not_advance_or_persist(session, update):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    previous = copy.deepcopy(store.row)
    push(backend, answer_output(**update))
    response = await post(client, store, "success", **SUCCESS)
    assert response.status_code == 503, response.text
    assert store.row == previous


async def test_success_inputs_are_sanitized_before_model_and_whitespace_rejected(session):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    before = len(backend.calls)
    for value in (" ", "password=private", "hello@example.com"):
        response = await post(client, store, "success", **{**SUCCESS, "verification": value})
        assert response.status_code == 422, response.text
    assert len(backend.calls) == before


@pytest.mark.parametrize("trap", [None, {"unknown": True}])
async def test_old_unapproved_case_requires_new_interview_steps(session, trap):
    client, _, store, _, _ = session
    from tests.api.test_interview_incident import case

    store.row["state"].update(
        stage="incident_review",
        incident_source="known_problem",
        incident_draft=case().model_dump(mode="json"),
        trap_answers=trap,
    )
    state = (await client.get("/interviews/int-fake")).json()
    assert state["stage"] == ("trap_interview" if trap is None else "success_interview")
    assert len(state["incident_draft"]["known_incident_cases"]) == 1
    assert state["incident_confirmed"] is None and state["spec"] is None


async def submit_checked(client, backend, store, report):
    push(backend, answer_output())
    push(backend, report)
    return await post(client, store, "success", **SUCCESS)


async def test_checker_asks_critical_followup_then_uses_answer_as_evidence(session):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    question = "업무 처리가 실패하면 기록도 취소해야 하나요?"
    report = check_output(trap=False)
    report.checks[2] = report.checks[2].model_copy(
        update={"status": "needs_information", "reason": "실패 시 기록 정책이 미확인"}
    )
    report = report.model_copy(update={"questions": [question]})
    response = await submit_checked(client, backend, store, report)
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["stage"] == "success_interview" and not state["answer_validation"]["passed"]
    q = state["answer_questions"][0]
    assert q["question"] == question
    assert (
        await post(
            client, store, "incident/confirm", incident=state["incident_draft"], reviewer="확인자"
        )
    ).status_code == 409
    push(backend, answer_output())
    push(backend, check_output(trap=False))
    reply = await post(
        client,
        store,
        "success",
        **SUCCESS,
        clarification_answers={q["question_id"]: "실패하면 업무 기록도 함께 취소해야 합니다"},
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["answer_validation"]["passed"]
    assert reply.json()["answer_questions"] == []
    assert (
        reply.json()["answer_clarifications"][0]["answer"]
        == "실패하면 업무 기록도 함께 취소해야 합니다"
    )
    assert all(
        set(case) == {"case_id", "interview_text", "answer_text", "is_trap"}
        for case in reply.json()["incident_draft"]["known_incident_cases"]
    )


@pytest.mark.parametrize("bad", ["unsupported", "reversed_probe", "missing_claim"])
async def test_semantic_failure_blocks_confirmation_even_with_valid_quotes(session, bad):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    report = check_output(trap=False)
    if bad == "unsupported":
        report.claims[0] = report.claims[0].model_copy(
            update={"status": "fail", "reason": "인용은 존재하지만 이 주장을 뒷받침하지 않음"}
        )
    elif bad == "reversed_probe":
        report.probes[0] = report.probes[0].model_copy(
            update={"verdict": "reject", "reason": "확인된 올바른 해법을 오답으로 판정함"}
        )
    else:
        report = report.model_copy(update={"claims": report.claims[:-1]})
    response = await submit_checked(client, backend, store, report)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["stage"] == "incident_review" and not data["answer_validation"]["passed"]
    assert data["answer_validation"]["issues"]
    assert (
        await post(
            client, store, "incident/confirm", incident=data["incident_draft"], reviewer="확인자"
        )
    ).status_code == 422
    assert (await post(client, store, "generate", competency_ids=["a", "b"])).status_code == 409


@pytest.mark.parametrize(
    "bad", ["quote", "empty_evidence", "duplicate_topic", "missing_probe", "missing_question"]
)
async def test_malformed_checker_result_preserves_previous_state(session, bad):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    before = copy.deepcopy(store.row)
    report = check_output(trap=False)
    if bad == "quote":
        report.claims[0] = report.claims[0].model_copy(update={"evidence": ["존재하지 않는 근거"]})
    elif bad == "empty_evidence":
        report.claims[0] = report.claims[0].model_copy(update={"evidence": []})
    elif bad == "duplicate_topic":
        report.checks[-1] = report.checks[0]
    elif bad == "missing_probe":
        report.probes[0] = report.probes[0].model_copy(update={"probe_id": "unknown"})
    else:
        report.checks[0] = report.checks[0].model_copy(update={"status": "needs_information"})
    response = await submit_checked(client, backend, store, report)
    assert response.status_code == 503, response.text
    assert store.row == before


async def test_clarification_input_guards_before_model_call(session):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    before = len(backend.calls)
    response = await post(
        client, store, "success", **SUCCESS, clarification_answers={"fabricated-id": "새로운 사실"}
    )
    assert response.status_code == 422
    store.row["state"]["answer_questions"] = [{"question_id": "q1", "question": "확인 방법은?"}]
    response = await post(
        client, store, "success", **SUCCESS, clarification_answers={"q1": "password=private"}
    )
    assert response.status_code == 422
    assert len(backend.calls) == before


async def test_validation_uses_interview_not_edited_incident_as_truth(session):
    client, backend, store, app, _ = session
    await ready(client, backend, store)
    captured = []
    original = backend.complete

    async def capture(model, messages, params):
        captured.append(messages[-1].content)
        return await original(model, messages, params)

    app.state.postings.llm = LLMClient({"opencode": backend})
    backend.complete = capture
    response = await submit_checked(client, backend, store, check_output(trap=False))
    assert response.status_code == 200, response.text
    source_text = captured[-1].split("검증할 사례와 기준 답안:")[0]
    assert "요청 식별자 검증 누락을 코드에서 확인" in source_text
    assert '"expected"' not in captured[-1]
    assert '"org"' not in source_text
    assert (
        response.json()["answer_validation"]["provenance"]["prompt"] == "interview_answer_check@2"
    )


async def test_claim_coverage_accepts_split_sentences_and_inline_section_titles(session):
    import re

    client, backend, store, _, _ = session
    await ready(client, backend, store)
    report = check_output(trap=False)
    fragments = []
    for claim in report.claims:
        body = re.sub(r"^\[[^\]]+\]\s*", "", claim.text)
        pieces = body.split("복구를", 1)
        if len(pieces) == 2:
            fragments.extend(
                [
                    claim.model_copy(update={"text": pieces[0]}),
                    claim.model_copy(update={"text": "복구를" + pieces[1]}),
                ]
            )
        else:
            fragments.append(claim.model_copy(update={"text": body}))
    report = report.model_copy(update={"claims": fragments})
    response = await submit_checked(client, backend, store, report)
    assert response.status_code == 200, response.text
    assert response.json()["answer_validation"]["passed"]


def test_source_fingerprint_is_stable_after_jsonb_key_reordering():
    from task_spec.interview_answers import answer_sources, digest

    a = {
        "company": "가상 회사",
        "project": {"overview": "개요", "known_problem": "문제"},
        "success_answers": SUCCESS,
        "trap_answers": {"attempted_fix": "시도", "why_failed": "실패", "unknown": False},
    }
    b = {
        **a,
        "project": dict(reversed(list(a["project"].items()))),
        "success_answers": dict(reversed(list(SUCCESS.items()))),
        "trap_answers": dict(reversed(list(a["trap_answers"].items()))),
    }
    assert digest(answer_sources(a)) == digest(answer_sources(b))


async def test_formatter_single_question_is_followup_even_without_missing_field(session):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    push(
        backend,
        answer_output(
            answer_text="", trap_answer_text="", question="업무 실패 시 감사 이력도 취소하나요?"
        ),
    )
    response = await post(client, store, "success", **SUCCESS)
    assert response.status_code == 200, response.text
    assert response.json()["stage"] == "success_interview"
    assert (
        response.json()["answer_questions"][0]["question"] == "업무 실패 시 감사 이력도 취소하나요?"
    )


async def test_source_ids_resolve_to_original_text_without_model_quote_rewriting(session):
    from task_spec.interview_answers import answer_sources
    from task_spec.schemas.interview_answer import InterviewAnswerGroundedOutput
    from tests.api.test_interview_incident import FACTS

    client, backend, store, _, _ = session
    await ready(client, backend, store)
    source = next(s for s in answer_sources(store.row["state"]) if FACTS["root_cause"] in s["text"])
    draft = InterviewAnswerGroundedOutput.model_validate(
        {**answer_output().model_dump(), "source_ids": [source["source_id"]], "evidence": []}
    )
    report = check_output(trap=False)
    for claim in report.claims:
        claim.source_ids[:] = [source["source_id"]]
        claim.evidence[:] = ["모델이 바꿔 쓴 인용은 표시하지 않음"]
    push(backend, draft)
    push(backend, report)
    response = await post(client, store, "success", **SUCCESS)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["answer_validation"]["passed"]
    assert data["answer_evidence"] == [source["text"]]
    assert data["answer_validation"]["claims"][0]["evidence"] == [source["text"]]


async def test_unknown_source_id_cannot_become_supporting_evidence(session):
    client, backend, store, _, _ = session
    await ready(client, backend, store)
    before = copy.deepcopy(store.row)
    report = check_output(trap=False)
    report.claims[0].source_ids[:] = ["source-999"]
    response = await submit_checked(client, backend, store, report)
    assert response.status_code == 503, response.text
    assert store.row == before
