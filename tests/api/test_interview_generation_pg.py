"""고정 사례와 실제 온톨로지로 역량 선택부터 승인까지 연결한다."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from task_spec.api.app import create_app
from task_spec.api.routers import interviews
from task_spec.interview_store import InterviewStore
from task_spec.interviews import ResultCriterion, ResultRubric, ResultRubricDraftOutput, TeamContext
from task_spec.llm import Completion, FakeBackend, LLMClient
from task_spec.ontology.repository import OntologyRepository
from task_spec.prompting import PromptRegistry
from task_spec.schemas import (
    Anchor,
    Artifact,
    BehavioralAnchors,
    DraftTaskOutputV3,
    Observable,
    Trap,
)
from task_spec.spec.draft import draft_task
from task_spec.spec.slots import SlotsResult
from tests.api.conftest import make_settings
from tests.api.test_interview_incident import PROJECT, complete_output
from tests.graph.test_postgres import test_db_url  # noqa: F401

pytestmark = pytest.mark.pg
VERSION = "v2026-11-06f@60d5031+dirty"
POSTING = "autoever_3_coding#012"


@pytest.mark.parametrize("incident_source", ["public_fixed", "known_problem"])
async def test_confirmed_incident_generation_to_handoff(
    test_db_url: str,  # noqa: F811
    tmp_path,
    monkeypatch,
    incident_source,
) -> None:  # noqa: F811
    team_context = (
        TeamContext(
            expected_outcome_90_days="운영팀이 요청을 안전하게 복구할 수 있다",
            decision_situation="전체 재처리와 일부 재처리 중 운영 인력 한 명이 검증할 수 있는 범위로 결정했다",
        )
        if incident_source == "known_problem"
        else None
    )
    scenario = "가상 서비스에서 처리가 간헐적으로 실패합니다. 아래 자료를 요청해 판단하세요."
    if team_context:
        scenario += "다음 실행까지 운영자 한 명이 검증할 수 있는 복구 범위를 제안하세요."

    async def draft_with_fake_completion(ctx, **kwargs):
        if incident_source == "known_problem":
            assert "요청 식별자 검증 누락" in ctx.incident.root_cause
            assert "응답 유실 뒤 재시도 시" in ctx.incident.symptom
        anchor = Anchor(behavior="자료를 근거로 판단한다", criterion_ids=sorted(ctx.criterion_ids))
        output = DraftTaskOutputV3(
            title="주기적 처리 실패 진단",
            scenario=scenario,
            deliverables=["자료 요청 순서와 이유", "AI 제안의 채택·기각 근거"],
            invariant="자원을 보유한 채 같은 풀의 추가 자원을 요청하면 대기 순환이 생긴다.",
            variable=["domain_surface"],
            traps=[
                Trap(
                    trap_id="t1",
                    description="근거 없이 풀을 늘린다",
                    why_ai_fails="대기 순환을 해소하지 못한다",
                )
            ],
            observables=[Observable(kind="first_mention_of", value="대기 순환")],
            behavioral_anchors=BehavioralAnchors(level_1=anchor, level_3=anchor, level_5=anchor),
            artifacts=[
                Artifact(
                    artifact_id=f"a{i}",
                    title=f"가상 로그 {i}",
                    content=f"metric={i}",
                    role="key" if i < 3 else "distractor",
                )
                for i in range(1, 7)
            ],
            max_requests=2,
        )
        backend.push(Completion(output.model_dump_json()))
        return await draft_task(ctx, **kwargs)

    async def fake_slots(*_, **__):
        return SlotsResult()

    def rubric_output(task_id):
        return ResultRubricDraftOutput(
            result_rubrics=[
                ResultRubric(
                    task_id=task_id,
                    criteria=[
                        ResultCriterion(
                            criterion_id="r1",
                            expected_result="운영자가 검증 가능한 복구 범위"
                            if team_context
                            else "대기 순환 원인 분석",
                            evidence=["자료 a1의 metric"],
                            partial_credit="원인만 언급",
                            full_credit="자료를 근거로 원인과 개선안을 설명",
                            max_points=100,
                        )
                    ],
                )
            ]
        )

    monkeypatch.setattr(interviews, "draft_task", draft_with_fake_completion)
    monkeypatch.setattr(interviews, "build_slots", fake_slots)
    ontology = await OntologyRepository.open(test_db_url, VERSION)
    store = await InterviewStore.open(test_db_url)
    app = create_app(
        settings=make_settings(tmp_path, evaluation_service_token=SecretStr("test-service-token"))
    )
    app.state.ontology = ontology
    app.state.interview_store = store
    backend = FakeBackend()
    llm = LLMClient({"opencode": backend})
    call = llm.call

    async def call_with_team_context_assertion(prompt, output_model):
        prompt_id = prompt.template.meta.id
        if prompt_id == "interview_incident":
            return await call(prompt, output_model)
        user_text = prompt.messages[-1].content
        if prompt_id in {"draft_task", "draft_interview_task"}:
            assert prompt_id == ("draft_interview_task" if team_context else "draft_task")
            if team_context:
                assert team_context.model_dump_json() in user_text
        else:
            assert prompt_id == ("interview_result_rubric" if team_context else "result_rubric")
            data = json.JSONDecoder().raw_decode(user_text.split("\n", 1)[1])[0]
            assert data[0].get("team_context") == (
                team_context.model_dump() if team_context else None
            )
            assert data[0]["scenario"] == scenario
            assert data[0]["max_requests"] == 2
            assert (interviews.TEAM_DECISION_DELIVERABLE in data[0]["deliverables"]) == bool(
                team_context
            )
            backend.push(Completion(rubric_output(data[0]["task_id"]).model_dump_json()))
        return await call(prompt, output_model)

    monkeypatch.setattr(llm, "call", call_with_team_context_assertion)
    app.state.postings = SimpleNamespace(
        llm=llm,
        prompts=PromptRegistry(app.state.settings.prompts_dir),
        lists=SimpleNamespace(version=VERSION),
    )
    interview_id = ""
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            created = (
                await client.post("/interviews", json={"company": "가상 회사", "title": "백엔드"})
            ).json()
            interview_id = created["interview_id"]
            row = await store.get(interview_id)
            assert row is not None
            state = {
                **row["state"],
                "stage": "project",
                "posting_id": POSTING,
                "incident_sub": "sw.backend",
            }
            if team_context:
                state["team_context"] = team_context.model_dump()
            saved = await store.save(interview_id, row["revision"], state)
            assert saved is not None
            if incident_source == "public_fixed":
                review = await client.post(
                    f"/interviews/{interview_id}/incident/source",
                    json={"source": "public_fixed", "revision": saved["revision"]},
                )
            else:
                backend.push(Completion(complete_output().model_dump_json()))
                review = await client.post(
                    f"/interviews/{interview_id}/project",
                    json={"text": PROJECT, "revision": saved["revision"]},
                )
            assert review.status_code == 200, review.text
            reviewed = review.json()
            confirmation = await client.post(
                f"/interviews/{interview_id}/incident/confirm",
                json={
                    "incident": reviewed["incident_draft"],
                    "reviewer": "가상 확인자",
                    "revision": reviewed["revision"],
                },
            )
            assert confirmation.status_code == 200, confirmation.text
            preview = await client.get(f"/interviews/{interview_id}/competencies")
            assert preview.status_code == 200
            ids = preview.json()["suggested_ids"]
            assert 2 <= len(ids) <= 3
            selected = await client.post(
                f"/interviews/{interview_id}/competencies",
                json={"competency_ids": ids, "revision": confirmation.json()["revision"]},
            )
            assert selected.status_code == 200
            generated = await client.post(
                f"/interviews/{interview_id}/generate",
                json={"competency_ids": ids, "revision": selected.json()["revision"]},
            )
            assert generated.status_code == 200, generated.text
            data = generated.json()
            assert data["spec"]["incident_source"] == incident_source
            assert data["spec"]["incident"] == confirmation.json()["incident_confirmed"]
            assert data["spec"]["incident_confirmation"]["reviewer"] == "가상 확인자"
            assert data["spec"]["common_task"]["source_incident"].startswith("pub:sw.backend:")
            assert data["spec"]["general_questions"][0]["artifact_ids"]
            assert len(data["spec"]["result_rubrics"]) == 1
            assert (
                sum(c["max_points"] for c in data["spec"]["result_rubrics"][0]["criteria"]) == 100
            )
            answers = {
                q["question_id"]: "자료 범위만 알려주고 원인은 말하지 않습니다"
                for q in data["spec"]["targeted_questions"]
            }
            answered = await client.post(
                f"/interviews/{interview_id}/answers",
                json={"answers": answers, "revision": data["revision"]},
            )
            assert answered.status_code == 200
            confirmed = await client.post(
                f"/interviews/{interview_id}/rubrics",
                json={
                    "result_rubrics": answered.json()["spec"]["result_rubrics"],
                    "revision": answered.json()["revision"],
                },
            )
            assert confirmed.status_code == 200
            approved = await client.post(
                f"/interviews/{interview_id}/approve",
                json={"reviewer": "가상 담당자", "revision": confirmed.json()["revision"]},
            )
            assert approved.status_code == 200
            path = f"/evaluation/specs/{interview_id}/revisions/{confirmed.json()['revision']}"
            headers = {"Authorization": "Bearer test-service-token"}
            handoff = await client.get(path, headers=headers)
            assert handoff.status_code == 200
            assert handoff.json()["targeted_questions"][0]["answer"]
            assert handoff.json()["hidden_requirements"]
            assert len(handoff.json()["evaluation_criteria"]) == 3
            if team_context:
                assert handoff.json()["team_context"] == team_context.model_dump()
                assert handoff.json()["result_rubrics"][0]["criteria"][0]["expected_result"] == (
                    "운영자가 검증 가능한 복구 범위"
                )
                candidate = await client.get(f"{path}/candidate", headers=headers)
                assert candidate.status_code == 200
                assert "운영자 한 명" in candidate.json()["scenario"]
                assert interviews.TEAM_DECISION_DELIVERABLE in candidate.json()["deliverables"]
                assert "team_context" not in candidate.json()
                assert "result_rubrics" not in candidate.json()
    finally:
        if interview_id:
            async with store.pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM public.evaluation_spec WHERE interview_id = %s", (interview_id,)
                )
                await conn.execute(
                    "DELETE FROM public.recruiter_interview WHERE id = %s", (interview_id,)
                )
        await store.close()
        await ontology.close()
