"""MVP: 기존 공고 → 한 사건 → 실패한 첫 시도 → 사례 확인. 첨부는 없다."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from task_spec.api.routers import interviews
from task_spec.schemas import PostingProfile
from task_spec.schemas.interview_case import KnownIncidentCase
from task_spec.spec.incidents import incident_block
from tests.api.test_interview_incident import (
    FACTS,
    PROJECT,
    case,
    complete_output,
    post,
    push,
    success_step,
)
from tests.api.test_interview_incident import session as session


@pytest.mark.parametrize(
    ("jd_context", "fields"),
    [
        ([], ["expected_outcome_90_days", "decision_situation"]),
        (["입사 후 90일 안에 처리 결과를 검증합니다."], ["decision_situation"]),
        (
            [
                "입사 후 90일 안에 처리 결과를 검증합니다.",
                "판단이 갈린 상황과 기준: 지연 영향에 따라 복구 순서를 정합니다.",
            ],
            [],
        ),
    ],
)
async def test_existing_posting_asks_only_missing_scope(session, monkeypatch, jd_context, fields):
    client, backend, store, app, _ = session
    profile = PostingProfile(
        posting_id="fake_2026#004",
        ontology_version="onto-test",
        company="가상 게임사",
        position_name="게임 플랫폼 백엔드",
        sub="sw.backend",
        industry_id="game",
    )

    async def lookup(*args):
        return profile

    async def lines(*args):
        return [
            {"section": "duties", "text": text}
            for text in ["플랫폼 API 개발", *jd_context, "문의: hello@example.test"]
        ]

    monkeypatch.setattr(interviews, "_profile", lookup)
    app.state.ontology = SimpleNamespace(fetch=lines)
    response = await client.post(
        "/interviews/from-posting", json={"posting_id": profile.posting_id}
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["stage"] == ("scope_interview" if fields else "incident_interview")
    assert data["posting_id"] == profile.posting_id and data["incident_sub"] == "sw.backend"
    assert data["posting_context"]["sub"] == "sw.backend"
    assert data["jd_text"].startswith("[duties] 플랫폼 API 개발")
    assert "hello@example.test" not in data["jd_text"]
    assert data["scope_fields"] == fields
    if jd_context:
        assert data["team_context"]["expected_outcome_90_days"] == "처리 결과를 검증합니다."

    for field in fields:
        text = "미정" if field == "decision_situation" else "복구 결과를 문서화합니다."
        since = data["revision"]
        message_id = str(uuid.uuid4())
        payload = {"revision": since, "text": text, "message_id": message_id}
        saved = await client.post("/interviews/int-fake/messages", json=payload)
        assert saved.status_code == 200, saved.text
        data = saved.json()
        assert data["scope_answers"][field] == text
        replay = await client.post("/interviews/int-fake/messages", json=payload)
        assert replay.json()["revision"] == data["revision"]
    assert data["stage"] == "incident_interview"
    assert data["incident_messages"][0]["role"] == "assistant"
    assert not backend.calls


async def test_trap_step_requires_all_fields_and_creates_boolean_records(session):
    client, backend, store, _, _ = session
    push(backend, complete_output())
    data = (await post(client, store, "project", text=PROJECT)).json()
    assert data["stage"] == "trap_interview"
    assert (
        await post(
            client, store, "incident/confirm", incident=data["incident_draft"], reviewer="확인자"
        )
    ).status_code == 409
    assert (await post(client, store, "trap", attempted_fix="풀 증설")).status_code == 422
    response = await post(
        client,
        store,
        "trap",
        attempted_fix="재시도 금지",
        observed_result="일시적인 통신 실패도 복구하지 못함",
        why_failed="통신 실패 복구를 막음",
    )
    assert response.status_code == 200, response.text
    assert response.json()["stage"] == "success_interview"
    draft = (await success_step(client, backend, store))["incident_draft"]
    records = draft["known_incident_cases"]
    assert len(records) == 2 and [r["is_trap"] for r in records] == [False, True]
    for record in records:
        uuid.UUID(record["case_id"])
        assert set(record) == {"case_id", "interview_text", "answer_text", "is_trap"}
    assert "통신 실패" in records[1]["interview_text"]
    assert "실패한 첫 시도" in incident_block(type(case()).model_validate(draft))
    confirmed = await post(client, store, "incident/confirm", incident=draft, reviewer="확인자")
    assert confirmed.status_code == 200, confirmed.text
    changed = await post(client, store, "revise", target="trap", note="실패 이유 정정")
    assert (
        changed.json()["stage"] == "trap_interview" and changed.json()["incident_confirmed"] is None
    )
    assert (
        await client.post(
            "/interviews/int-fake/materials",
            data={"revision": store.row["revision"]},
            files={"file": ("log.txt", b"example")},
        )
    ).status_code == 404


async def test_unknown_attempt_is_not_recorded_as_actual_failed_case(session):
    client, backend, store, _, _ = session
    push(backend, complete_output())
    await post(client, store, "project", text=PROJECT)
    response = await post(client, store, "trap", unknown=True)
    assert response.status_code == 200, response.text
    draft = response.json()["incident_draft"]
    assert len(draft["known_incident_cases"]) == 1
    assert not draft["known_incident_cases"][0]["is_trap"]
    assert "가상 함정" in draft["notes"]


async def test_missing_failed_attempt_routes_to_trap_before_case_completion(session):
    client, backend, store, _, _ = session
    push(
        backend,
        complete_output(
            incident=None,
            missing_fields=["naive_fix", "why_naive_fails"],
            question="처음에는 어떤 대응을 시도했나요?",
        ),
    )
    first = await post(client, store, "project", text=PROJECT)
    assert first.json()["stage"] == "trap_interview" and first.json()["incident_draft"] is None
    assert not any(message["role"] == "assistant" for message in first.json()["incident_messages"])
    push(backend, complete_output())
    response = await post(
        client,
        store,
        "trap",
        attempted_fix=FACTS["naive_fix"],
        observed_result="복구가 안 됨",
        why_failed=FACTS["why_naive_fails"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["stage"] == "success_interview"


def test_case_shape_excludes_materials_and_multiple_real_incidents():
    record = KnownIncidentCase(
        case_id=str(uuid.uuid4()), interview_text="확인한 방법과 근거", is_trap=False
    )
    with pytest.raises(ValidationError):
        KnownIncidentCase(**record.model_dump(), materials=[])
    with pytest.raises(ValidationError):
        type(case()).model_validate(
            {
                **case().model_dump(),
                "known_incident_cases": [
                    record.model_dump(),
                    {**record.model_dump(), "case_id": str(uuid.uuid4())},
                ],
            }
        )
