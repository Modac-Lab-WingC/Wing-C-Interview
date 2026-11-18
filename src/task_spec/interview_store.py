"""인터뷰 작업본과 승인 판본. 승인 판본은 수정하지 않는다."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from task_spec.spec.store import approve_common

DDL = """
CREATE TABLE IF NOT EXISTS public.recruiter_interview (
    id text PRIMARY KEY,
    revision integer NOT NULL DEFAULT 1,
    state jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS public.evaluation_spec (
    interview_id text NOT NULL REFERENCES public.recruiter_interview(id),
    revision integer NOT NULL,
    payload jsonb NOT NULL,
    approved_by text NOT NULL,
    approved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (interview_id, revision)
);
ALTER TABLE public.recruiter_interview ADD COLUMN IF NOT EXISTS ui_drafts jsonb NOT NULL DEFAULT '{}';
ALTER TABLE public.recruiter_interview ADD COLUMN IF NOT EXISTS draft_revision integer NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS public.interview_success_trace (
    id text PRIMARY KEY,
    interview_id text NOT NULL REFERENCES public.recruiter_interview(id) ON DELETE CASCADE,
    context_sha256 text NOT NULL,
    record jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS interview_success_trace_context
ON public.interview_success_trace (interview_id, context_sha256, created_at DESC);
"""


class InterviewStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    @classmethod
    async def open(cls, conninfo: str) -> InterviewStore:
        pool = AsyncConnectionPool(
            conninfo, min_size=1, max_size=4, open=False, kwargs={"autocommit": True}
        )
        await pool.open(wait=True)
        async with pool.connection() as conn:
            await conn.execute(DDL)
        return cls(pool)

    async def close(self) -> None:
        await self.pool.close()

    async def create(self, state: dict[str, Any]) -> dict[str, Any]:
        interview_id = f"int-{uuid.uuid4().hex}"
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO public.recruiter_interview (id, state) VALUES (%s, %s)",
                (interview_id, Jsonb(state)),
            )
        row = await self.get(interview_id)
        assert row is not None
        return row

    async def get(self, interview_id: str) -> dict[str, Any] | None:
        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM public.recruiter_interview WHERE id = %s", (interview_id,)
            )
            return await cur.fetchone()

    async def save(
        self, interview_id: str, revision: int, state: dict[str, Any]
    ) -> dict[str, Any] | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE public.recruiter_interview SET state = %s, revision = revision + 1, updated_at = now() "
                "WHERE id = %s AND revision = %s",
                (Jsonb(state), interview_id, revision),
            )
            if cur.rowcount != 1:
                return None
        return await self.get(interview_id)

    async def save_drafts(
        self, interview_id: str, revision: int, steps: dict[str, Any]
    ) -> dict[str, Any] | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE public.recruiter_interview SET ui_drafts = ui_drafts || %s, "
                "draft_revision = draft_revision + 1, updated_at = now() "
                "WHERE id = %s AND draft_revision = %s AND state->>'stage' != 'approved'",
                (Jsonb(steps), interview_id, revision),
            )
            if cur.rowcount != 1:
                return None
        return await self.get(interview_id)

    async def approve(
        self,
        interview_id: str,
        revision: int,
        payload: dict[str, Any],
        reviewer: str,
        common_id: str | None = None,
    ) -> bool:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                cur = await conn.execute(
                    "UPDATE public.recruiter_interview SET state = jsonb_set(state, '{stage}', '\"approved\"'::jsonb), "
                    "revision = revision + 1, updated_at = now() WHERE id = %s AND revision = %s "
                    "AND state->>'stage' = 'task_review'",
                    (interview_id, revision),
                )
                if cur.rowcount != 1:
                    return False
                if common_id is not None:
                    await approve_common(conn, common_id, reviewer, datetime.now(UTC))
                await conn.execute(
                    "INSERT INTO public.evaluation_spec (interview_id, revision, payload, approved_by) "
                    "VALUES (%s, %s, %s, %s)",
                    (interview_id, revision, Jsonb(payload), reviewer),
                )
        return True

    async def list_approved(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT interview_id, revision, approved_by, approved_at, "
                "payload->>'posting_id' AS posting_id, payload->>'ontology_version' AS ontology_version, "
                "payload->'job_posting'->>'company' AS company, payload->'job_posting'->>'title' AS title "
                "FROM public.evaluation_spec ORDER BY approved_at DESC LIMIT %s",
                (limit,),
            )
            return await cur.fetchall()

    async def approved(self, interview_id: str, revision: int) -> dict[str, Any] | None:
        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM public.evaluation_spec WHERE interview_id = %s AND revision = %s",
                (interview_id, revision),
            )
            return await cur.fetchone()

    async def success_trace(self, interview_id: str, context_sha256: str) -> dict[str, Any] | None:
        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT record FROM public.interview_success_trace "
                "WHERE interview_id = %s AND context_sha256 = %s ORDER BY created_at DESC, id DESC LIMIT 1",
                (interview_id, context_sha256),
            )
            row = await cur.fetchone()
        return row["record"] if row else None

    async def save_success_trace(
        self, interview_id: str, revision: int, context_sha256: str, record: dict[str, Any]
    ) -> bool:
        # 도출한 연결은 별도 기록으로만 추가한다. 승인 스냅샷·업무 판본·원문을 바꾸지 않는다.
        async with self.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT revision FROM public.recruiter_interview WHERE id = %s FOR UPDATE",
                (interview_id,),
            )
            row = await cur.fetchone()
            if row is None or row[0] != revision:
                return False
            await conn.execute(
                "INSERT INTO public.interview_success_trace (id, interview_id, context_sha256, record) "
                "VALUES (%s, %s, %s, %s)",
                (f"trace-{uuid.uuid4().hex}", interview_id, context_sha256, Jsonb(record)),
            )
        return True
