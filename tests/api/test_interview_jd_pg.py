"""채팅 답변에서 공고 초안을 만들고 기존 등록 흐름에 연결한다."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from task_spec.api.app import create_app
from task_spec.api.deps import PostingsContext
from task_spec.interview_store import InterviewStore
from task_spec.llm import Completion, FakeBackend, LLMClient
from task_spec.ontology.repository import OntologyRepository
from task_spec.postings.store import PostingStore
from task_spec.postings.suggest import load_lists
from task_spec.prompting import PromptRegistry
from tests.api.conftest import make_settings
from tests.graph.test_postgres import test_db_url  # noqa: F401

pytestmark = pytest.mark.pg
VERSION = "v2026-11-06f@60d5031+dirty"


async def test_chat_jd_to_confirmed_posting(test_db_url: str, tmp_path: Path) -> None:  # noqa: F811
    ontology = await OntologyRepository.open(test_db_url, VERSION)
    interview_store = await InterviewStore.open(test_db_url)
    posting_store = await PostingStore.open(test_db_url)
    lists = await load_lists(ontology)
    industry = next(iter(lists.industries))
    jd = {
        "team_intro": "가상 서비스의 API를 운영합니다.",
        "duties": ["재시도 API를 개발하고 장애를 분석합니다."],
        "required": ["Python으로 API를 개발한 경험이 있는 분을 찾습니다."],
        "preferred": [],
        "questions": [],
    }
    fake_jd = FakeBackend().push(Completion(json.dumps(jd, ensure_ascii=False)))
    fake_suggest = FakeBackend().push(
        Completion(
            json.dumps({"sub_ids": ["sw.backend"], "industry_id": industry}, ensure_ascii=False)
        ),
    )
    app = create_app(settings=make_settings(tmp_path))
    app.state.interview_store = interview_store
    app.state.postings = PostingsContext(
        store=posting_store,
        lists=lists,
        llm=LLMClient({"opencode": fake_jd, "openai": fake_suggest}),
        prompts=PromptRegistry(Path("prompts")),
    )
    interview_id = ""
    suggestion_id = ""
    posting_id = ""
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            state = (
                await client.post(
                    "/interviews", json={"company": "가상 회사", "title": "백엔드 개발자"}
                )
            ).json()
            interview_id = state["interview_id"]
            for answer in (
                "재시도 요청의 안정적인 처리",
                "API 개발과 장애 원인 분석",
                "Python API 경험은 필수이며 우대 조건은 미정",
            ):
                response = await client.post(
                    f"/interviews/{interview_id}/messages",
                    json={"text": answer, "revision": state["revision"]},
                )
                assert response.status_code == 200, response.text
                state = response.json()
            assert state["stage"] == "brief" and "90일" in state["messages"][-1]["text"]
            rejected = await client.post(
                f"/interviews/{interview_id}/messages",
                json={"text": "password=fake-secret", "revision": state["revision"]},
            )
            assert rejected.status_code == 422
            for answer, next_text in (
                ("운영팀이 중복 없이 배치 실패를 복구할 수 있다", "판단이 갈렸던"),
                (
                    "가상 회사의 팀에서 재처리 범위 의견이 갈렸고 운영 인력 한 명이 검증할 범위를 택했다",
                    "공고 초안",
                ),
            ):
                response = await client.post(
                    f"/interviews/{interview_id}/messages",
                    json={"text": answer, "revision": state["revision"]},
                )
                assert response.status_code == 200, response.text
                state = response.json()
                assert next_text in state["messages"][-1]["text"]
            assert state["stage"] == "jd_review" and "담당업무" in state["jd_text"]
            assert "중복 없이" in state["team_context"]["expected_outcome_90_days"]
            assert "운영 인력 한 명" in state["team_context"]["decision_situation"]
            assert "가상 회사" not in state["team_context"]["decision_situation"]
            suggested = await client.post(
                f"/interviews/{interview_id}/jd",
                json={"text": state["jd_text"], "revision": state["revision"]},
            )
            assert suggested.status_code == 200, suggested.text
            state = suggested.json()
            suggestion_id = state["suggestion"]["suggestion_id"]
            confirmed = await client.post(
                f"/interviews/{interview_id}/posting",
                json={
                    "suggestion_id": suggestion_id,
                    "sub": "sw.backend",
                    "industry_id": industry,
                    "confirmed_by": "가상 담당자",
                    "revision": state["revision"],
                },
            )
            assert confirmed.status_code == 200, confirmed.text
            posting_id = confirmed.json()["posting_id"]
            assert confirmed.json()["stage"] == "project"
    finally:
        async with posting_store._pool.connection() as conn:
            if posting_id:
                await conn.execute(
                    "DELETE FROM public.provisional_posting WHERE id = %s", (posting_id,)
                )
            if suggestion_id:
                await conn.execute(
                    "DELETE FROM public.posting_suggestion WHERE id = %s", (suggestion_id,)
                )
        if interview_id:
            async with interview_store.pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM public.recruiter_interview WHERE id = %s", (interview_id,)
                )
        await posting_store.close()
        await interview_store.close()
        await ontology.close()
