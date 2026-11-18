"""단계 입력과 생성 결과의 별도 판본이 PostgreSQL에서 서로 덮어쓰지 않는다."""

from __future__ import annotations

import asyncio

import pytest

from task_spec.interview_store import InterviewStore
from tests.graph.test_postgres import test_db_url  # noqa: F401

pytestmark = pytest.mark.pg


async def test_draft_and_workflow_revisions_are_independent(test_db_url: str):  # noqa: F811
    store = await InterviewStore.open(test_db_url)
    row = await store.create({"stage": "incident_interview", "company": "가상 회사"})
    interview_id = row["id"]
    draft = {"4": {"values": {"trap-attempt": "캐시 삭제"}, "applied": {}}}
    try:
        # Both operations start from the same load; the model response may finish last.
        result, saved = await asyncio.gather(
            store.save(interview_id, 1, {"stage": "trap_interview", "company": "가상 회사"}),
            store.save_drafts(interview_id, 0, draft),
        )
        assert result is not None and saved is not None
        loaded = await store.get(interview_id)
        assert loaded["revision"] == 2 and loaded["draft_revision"] == 1
        assert loaded["state"]["stage"] == "trap_interview"
        assert loaded["ui_drafts"] == draft
        assert await store.save_drafts(interview_id, 0, {}) is None
        # An unchanged page refresh reads the same draft from a new store connection.
        reopened = await InterviewStore.open(test_db_url)
        try:
            assert (await reopened.get(interview_id))["ui_drafts"] == draft
        finally:
            await reopened.close()
        assert await store.approve(interview_id, 2, {}, "가상 확인자") is False
        await store.save(interview_id, 2, {"stage": "task_review"})
        assert await store.approve(interview_id, 3, {"title": "고정 판본"}, "가상 확인자")
        assert await store.save_drafts(interview_id, 1, draft) is None
        assert (await store.approved(interview_id, 3))["payload"] == {"title": "고정 판본"}
    finally:
        async with store.pool.connection() as connection:
            await connection.execute(
                "DELETE FROM public.evaluation_spec WHERE interview_id = %s", (interview_id,)
            )
            await connection.execute(
                "DELETE FROM public.recruiter_interview WHERE id = %s", (interview_id,)
            )
        await store.close()


async def test_success_trace_is_append_only_without_changing_approved_snapshot(test_db_url):  # noqa: F811
    store = await InterviewStore.open(test_db_url)
    row = await store.create({"stage": "task_review"})
    iid = row["id"]
    try:
        assert await store.approve(iid, 1, {"title": "원본 승인 명세"}, "가상 담당자")
        before = await store.get(iid)
        snapshot = await store.approved(iid, 1)
        assert not await store.save_success_trace(iid, 1, "context-a", {"value": "오래된 판본"})
        assert await store.save_success_trace(iid, 2, "context-a", {"value": "첫 연결"})
        assert await store.save_success_trace(iid, 2, "context-a", {"value": "다시 검토한 연결"})
        assert await store.success_trace(iid, "context-a") == {"value": "다시 검토한 연결"}
        assert await store.success_trace(iid, "context-b") is None
        assert await store.get(iid) == before
        assert await store.approved(iid, 1) == snapshot
        async with store.pool.connection() as conn:
            result = await conn.execute(
                "SELECT count(*) FROM public.interview_success_trace WHERE interview_id=%s", (iid,)
            )
            assert (await result.fetchone())[0] == 2
    finally:
        async with store.pool.connection() as conn:
            await conn.execute("DELETE FROM public.evaluation_spec WHERE interview_id=%s", (iid,))
            await conn.execute("DELETE FROM public.recruiter_interview WHERE id=%s", (iid,))
        await store.close()
