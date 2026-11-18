"""인터뷰 작업본과 승인 판본. 승인 판본은 수정하지 않는다."""

from __future__ import annotations

import uuid
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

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

    async def approve(
        self, interview_id: str, revision: int, payload: dict[str, Any], reviewer: str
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
