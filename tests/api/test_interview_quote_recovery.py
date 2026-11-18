"""따옴표 모양 때문에 조치 근거가 누락되거나 단계가 막히지 않는다."""

from __future__ import annotations

import copy

import pytest

from task_spec.interview_incidents import align_incident_evidence
from task_spec.schemas.interview_incident import IncidentInterviewOutput
from tests.api.test_interview_incident import FACTS, PROJECT, post, push
from tests.api.test_interview_incident import session as session

ORIGINAL = "색인 저장이 끝나면 상태를 ‘완료’로 바꿨고 재시도 후 정상 검색됐습니다."
MODEL_QUOTE = ORIGINAL.replace("‘", "'").replace("’", "'")


@pytest.mark.parametrize(
    ("original", "quote"),
    [
        (ORIGINAL, MODEL_QUOTE),
        (MODEL_QUOTE, ORIGINAL),
        ("상태를 “완료”로 바꿨다.", '상태를 "완료"로 바꿨다.'),
        ("상태를\n‘완료’로 바꿨다.", "상태를 '완료'로 바꿨다."),
        ("상태를 ⟦담당업무⟧‘완료’로 바꿨다.", "상태를 '완료'로 바꿨다."),
    ],
)
def test_aligns_only_quote_shape_and_keeps_the_original_span(original, quote):
    evidence, repaired = align_incident_evidence(
        {"accepted_fixes": [quote]}, "앞 문장\n" + original + "\n뒤 문장"
    )
    assert evidence["accepted_fixes"] == [original]
    assert repaired == {"accepted_fixes"}


@pytest.mark.parametrize("quote", ["상태를 '실패'로 바꿨다.", "'완료'는 20건이다."])
def test_does_not_accept_changed_words_or_numbers(quote):
    evidence, repaired = align_incident_evidence(
        {"accepted_fixes": [quote]}, "상태를 ‘완료’로 바꿨다. ‘완료’는 2건이다."
    )
    assert evidence["accepted_fixes"] == [quote]
    assert not repaired


def output():
    return IncidentInterviewOutput(
        conditions=FACTS["conditions"],
        evidence={
            **{key: [FACTS[key]] for key in ("symptom", "root_cause", "conditions")},
            "accepted_fixes": [MODEL_QUOTE],
        },
        missing_fields=["naive_fix", "why_naive_fails"],
        question="먼저 시도한 대응은 무엇이었나요?",
    )


async def test_sending_verified_fixes_advances_to_the_failed_attempt_step(session):
    client, backend, store, _, _ = session
    store.row["state"].update(
        stage="incident_interview", incident_messages=[{"role": "user", "text": PROJECT}]
    )
    push(backend, output())
    response = await post(client, store, "messages", text=ORIGINAL)
    assert response.status_code == 200
    state = response.json()
    assert state["stage"] == "trap_interview"
    assert state["incident_evidence"]["accepted_fixes"] == [ORIGINAL]
    assert state["incident_missing"] == ["naive_fix", "why_naive_fails"]


async def test_blocked_working_copy_is_repaired_once_without_resending_or_calling_the_model(
    session,
):
    client, backend, store, _, _ = session
    store.row["state"].update(
        stage="incident_interview",
        incident_messages=[{"role": "user", "text": PROJECT + "\n" + ORIGINAL}],
        incident_evidence=output().evidence,
        incident_missing=["accepted_fixes", "naive_fix", "why_naive_fails"],
    )
    before = copy.deepcopy(store.row)
    response = await client.get("/interviews/int-fake")
    assert response.status_code == 200
    state = response.json()
    assert state["stage"] == "trap_interview"
    assert state["revision"] == before["revision"] + 1
    assert state["incident_messages"] == before["state"]["incident_messages"]
    assert state["incident_evidence"]["accepted_fixes"] == [ORIGINAL]
    assert store.row["state"]["stage"] == "trap_interview"
    assert (await client.get("/interviews/int-fake")).json()["revision"] == state["revision"]
    assert not backend.calls


@pytest.mark.parametrize(
    "defect", ["unknown_cause", "fabricated_quote", "other_missing", "already_recorded"]
)
async def test_recovery_keeps_other_missing_or_unknown_facts_blocked(session, defect):
    client, backend, store, _, _ = session
    state = store.row["state"]
    state.update(
        stage="incident_interview",
        incident_messages=[
            {"role": "user", "text": PROJECT + "\n" + ORIGINAL + "\n원인은 아직 모름"}
        ],
        incident_evidence=output().evidence,
        incident_missing=["accepted_fixes", "naive_fix", "why_naive_fails"],
    )
    if defect == "unknown_cause":
        state["incident_evidence"]["root_cause"] = ["원인은 아직 모름"]
    elif defect == "fabricated_quote":
        state["incident_evidence"]["accepted_fixes"].append("만들어낸 인용")
    elif defect == "other_missing":
        state["incident_missing"].append("conditions")
    else:
        state["trap_answers"] = {"unknown": True}
    before = copy.deepcopy(store.row)
    response = await client.get("/interviews/int-fake")
    assert response.status_code == 200 and response.json()["stage"] == "incident_interview"
    assert store.row == before and not backend.calls
