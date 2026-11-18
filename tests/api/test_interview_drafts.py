"""단계 임시 저장은 업무 판본·검증 상태와 독립적이며 서로의 내용을 덮지 않는다."""

from __future__ import annotations

import copy

import pytest

from tests.api.test_interview_incident import case
from tests.api.test_interview_incident import session as session


@pytest.fixture
def draft_store(session, monkeypatch):
    _, _, store, _, _ = session
    store.row.update(ui_drafts={}, draft_revision=0)

    async def save_drafts(interview_id, revision, steps):
        if store.row["draft_revision"] != revision:
            return None
        store.row["ui_drafts"].update(copy.deepcopy(steps))
        store.row["draft_revision"] += 1
        return copy.deepcopy(store.row)

    monkeypatch.setattr(store, "save_drafts", save_drafts, raising=False)
    return store


async def test_drafts_survive_loading_and_do_not_advance_or_invalidate_work(session, draft_store):
    client, backend, store, _, _ = session
    before = copy.deepcopy(store.row["state"])
    step = {"values": {"trap-attempt": "캐시를 비웠다", "trap-unknown": False}, "applied": {}}
    response = await client.patch(
        "/interviews/int-fake/drafts", json={"draft_revision": 0, "steps": {"4": step}}
    )
    assert response.status_code == 200
    assert response.json()["draft_revision"] == 1
    loaded = (await client.get("/interviews/int-fake")).json()
    assert loaded["ui_drafts"]["4"] == step
    assert loaded["revision"] == store.row["revision"] == 1
    assert store.row["state"] == before and not backend.calls
    await store.save("int-fake", 1, {**before, "stage": "incident_interview"})
    assert (await client.get("/interviews/int-fake")).json()["ui_drafts"]["4"] == step


async def test_draft_conflict_preserves_existing_inputs_and_rejects_unknown_steps(
    session, draft_store
):
    client, _, store, _, _ = session
    body = {
        "draft_revision": 0,
        "steps": {"5": {"values": {"success:verification": "검색 결과를 확인한다"}, "applied": {}}},
    }
    assert (await client.patch("/interviews/int-fake/drafts", json=body)).status_code == 200
    before = copy.deepcopy(store.row)
    assert (await client.patch("/interviews/int-fake/drafts", json=body)).status_code == 409
    assert store.row == before
    assert (
        await client.patch(
            "/interviews/int-fake/drafts",
            json={"draft_revision": 1, "steps": {"10": {"values": {}, "applied": {}}}},
        )
    ).status_code == 422
    store.row["state"]["stage"] = "approved"
    assert (
        await client.patch("/interviews/int-fake/drafts", json={**body, "draft_revision": 1})
    ).status_code == 409


async def test_imported_posting_context_edit_keeps_answers_and_requires_review(session):
    client, backend, store, _, _ = session
    store.row["state"].update(
        stage="success_interview",
        posting_id="existing",
        incident_draft=case().model_dump(mode="json"),
        trap_answers={"attempted_fix": "캐시 삭제"},
        success_answers={"expected_result": "정상 검색"},
        answer_validation={"passed": True},
    )
    response = await client.post(
        "/interviews/int-fake/context",
        json={"revision": 1, "brief": ["채용 목적", "담당 업무", "필요 역량"]},
    )
    assert response.status_code == 200
    state = response.json()
    assert state["posting_id"] == "existing"
    assert state["trap_answers"]["attempted_fix"] == "캐시 삭제"
    assert state["success_answers"]["expected_result"] == "정상 검색"
    assert state["answer_validation"] is None and state["incident_confirmation"] is None
    assert not backend.calls


async def test_editing_unconfirmed_posting_text_requires_a_new_classification(session):
    client, backend, store, _, _ = session
    store.row["state"].update(
        stage="posting_review", posting_id=None, suggestion={"suggestion_id": "old"}
    )
    response = await client.post(
        "/interviews/int-fake/context",
        json={
            "revision": 1,
            "jd_text": "담당 업무\n- API 개발과 장애 분석\n자격 요건\n- 백엔드 개발 경험\n우대 사항\n- 미정",
        },
    )
    assert response.status_code == 200
    assert response.json()["stage"] == "jd_review"
    assert response.json()["suggestion"] is None
    assert not backend.calls
