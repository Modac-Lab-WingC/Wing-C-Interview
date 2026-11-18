"""고정 사례와 실제 온톨로지로 역량 선택부터 승인까지 연결한다."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from task_spec.api.app import create_app
from task_spec.api.routers import interviews
from task_spec.interview_store import InterviewStore
from task_spec.llm import Completion, FakeBackend, LLMClient
from task_spec.ontology.repository import OntologyRepository
from task_spec.prompting import PromptRegistry
from task_spec.schemas import (
    Anchor,
    BehavioralAnchors,
    DraftFeatureOutput,
)
from task_spec.spec.analysis_request import AnalysisResult
from task_spec.spec.draft import DraftResult
from task_spec.spec.incidents import load_incidents
from task_spec.spec.slots import SlotsResult
from task_spec.spec.store import CommonTaskStore
from task_spec.starter.store import PgBuildStore
from tests.api.conftest import make_settings
from tests.api.test_interview_incident import (
    PROJECT,
    SUCCESS,
    answer_output,
    check_output,
    complete_output,
)
from tests.graph.test_postgres import test_db_url  # noqa: F401
from tests.spec.test_feature import _fdraft

pytestmark = pytest.mark.pg
VERSION = "v2026-11-06f@60d5031+dirty"
POSTING = "autoever_3_coding#012"


@pytest.mark.parametrize(
    ("incident_source", "reviewer"),
    [("public_fixed", "가상 확인자"), ("known_problem", "가상 확인자"), ("known_problem", None)],
)
async def test_confirmed_incident_generation_to_handoff(
    test_db_url: str,  # noqa: F811
    tmp_path,
    monkeypatch,
    incident_source,
    reviewer,
) -> None:  # noqa: F811
    async def fake_draft(ctx, **_):
        if incident_source == "known_problem":
            assert "요청 식별자 검증 누락" in ctx.incident.root_cause
            assert "응답 유실 뒤 재시도 시" in ctx.incident.symptom
            assert ctx.incident.known_incident_cases[0].answer_text == answer_output().answer_text
        criterion = ctx.criteria[0].criterion_id
        anchor = Anchor(behavior="자료를 근거로 판단한다", criterion_ids=[criterion])
        raw = _fdraft()
        raw["behavioral_anchors"] = BehavioralAnchors(
            level_1=anchor, level_3=anchor, level_5=anchor
        ).model_dump()
        return DraftResult(
            output=DraftFeatureOutput.model_validate(raw),
            incident_id=ctx.incident.incident_id,
            seed=ctx.incident.feature,
        )

    async def fake_seed(incident, template, **_):
        seed = load_incidents(Path("incidents/public_v1"))["sw.backend"].feature
        return incident.model_copy(
            update={"feature": seed, "templates": [template.manifest.template_id]}
        ), []

    async def fake_analysis(*_, **__):
        return AnalysisResult()

    async def fake_slots(*_, **__):
        return SlotsResult()

    monkeypatch.setattr(interviews, "draft_feature_task", fake_draft)
    monkeypatch.setattr(interviews, "prepare_coding_incident", fake_seed)
    monkeypatch.setattr(interviews, "draft_analysis_request", fake_analysis)
    monkeypatch.setattr(interviews, "build_slots", fake_slots)
    ontology = await OntologyRepository.open(test_db_url, VERSION)
    store = await InterviewStore.open(test_db_url)
    app = create_app(
        settings=make_settings(tmp_path, evaluation_service_token=SecretStr("test-service-token"))
    )
    common_store = await CommonTaskStore.open(test_db_url)
    builds = await PgBuildStore.open(test_db_url)
    app.state.common_store = common_store
    app.state.builds = builds
    app.state.ontology = ontology
    app.state.interview_store = store
    backend = FakeBackend().push(Completion(complete_output().model_dump_json()))
    app.state.postings = SimpleNamespace(
        llm=LLMClient({"opencode": backend}),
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
            saved = await store.save(interview_id, row["revision"], state)
            assert saved is not None
            if incident_source == "public_fixed":
                review = await client.post(
                    f"/interviews/{interview_id}/incident/source",
                    json={"source": "public_fixed", "revision": saved["revision"]},
                )
            else:
                review = await client.post(
                    f"/interviews/{interview_id}/project",
                    json={"text": PROJECT, "revision": saved["revision"]},
                )
            assert review.status_code == 200, review.text
            reviewed = review.json()
            if reviewed["stage"] == "trap_interview":
                trapped = await client.post(
                    f"/interviews/{interview_id}/trap",
                    json={"revision": reviewed["revision"], "unknown": True},
                )
                assert trapped.status_code == 200, trapped.text
                reviewed = trapped.json()
            if reviewed["stage"] == "success_interview":
                backend.push(
                    Completion(answer_output(trap_answer_text="").model_dump_json()),
                    Completion(check_output(trap=False).model_dump_json()),
                )
                formatted = await client.post(
                    f"/interviews/{interview_id}/success",
                    json={"revision": reviewed["revision"], **SUCCESS},
                )
                assert formatted.status_code == 200, formatted.text
                reviewed = formatted.json()
            confirmation = await client.post(
                f"/interviews/{interview_id}/incident/confirm",
                json={
                    "incident": reviewed["incident_draft"],
                    **({"reviewer": reviewer} if reviewer is not None else {}),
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
            assert data["spec"]["incident_confirmation"].get("reviewer") == reviewer
            assert data["spec"]["common_task"]["source_incident"].startswith("pub:sw.backend:")
            assert data["spec"]["general_questions"][0]["artifact_ids"]
            assert "result_rubrics" not in data["spec"]
            before_approval = await client.post(
                f"/interviews/{interview_id}/builds", json={"revision": data["revision"]}
            )
            assert before_approval.status_code == 409
            original_common_id = data["spec"]["common_task"]["task_id"]
            edited = {**data["spec"]["common_task"], "title": "담당자가 수정한 코딩 과제"}
            revised = await client.post(
                f"/interviews/{interview_id}/revise",
                json={
                    "target": "common",
                    "note": "문안 수정",
                    "task": edited,
                    "revision": data["revision"],
                },
            )
            assert revised.status_code == 200, revised.text
            data = revised.json()
            assert data["spec"]["common_task"]["task_id"] != original_common_id
            assert data["spec"]["common_task"]["title"] == "담당자가 수정한 코딩 과제"
            assert data["spec"]["common_task"]["task_kind"] == "feature"
            assert data["spec"]["common_task"]["task_id"].startswith("ct-")
            assert data["spec"]["common_task"]["feature_seed"]
            assert data["spec"]["common_task"]["template_id"] == "backend/java-spring-boot3-jpa"
            assert data["spec"]["common_task"]["tech_env"]["frameworks"] == ["spring-boot"]
            answers = {
                q["question_id"]: "자료 범위만 알려주고 원인은 말하지 않습니다"
                for q in data["spec"]["targeted_questions"]
            }
            answered = await client.post(
                f"/interviews/{interview_id}/answers",
                json={"answers": answers, "revision": data["revision"]},
            )
            assert answered.status_code == 200
            approved = await client.post(
                f"/interviews/{interview_id}/approve",
                json={"reviewer": "가상 담당자", "revision": answered.json()["revision"]},
            )
            assert approved.status_code == 200, approved.text
            queued = await client.post(
                f"/interviews/{interview_id}/builds",
                json={"revision": answered.json()["revision"] + 1},
            )
            assert queued.status_code == 202, queued.text
            assert queued.json()["created"] and queued.json()["status"] == "pending"
            stored_task = await builds.task(data["spec"]["common_task"]["task_id"])
            assert stored_task.title == "담당자가 수정한 코딩 과제"
            assert stored_task.feature_seed is not None
            duplicate = await client.post(
                f"/interviews/{interview_id}/builds",
                json={"revision": answered.json()["revision"] + 1},
            )
            assert duplicate.status_code == 202 and not duplicate.json()["created"]
            assert duplicate.json()["build_id"] == queued.json()["build_id"]
            async with store.pool.connection() as conn:
                await conn.execute(
                    "UPDATE public.common_task_build SET status='review' WHERE id=%s",
                    (queued.json()["build_id"],),
                )
            completed_retry = await client.post(
                f"/interviews/{interview_id}/builds",
                json={"revision": answered.json()["revision"] + 1},
            )
            assert completed_retry.status_code == 202 and not completed_retry.json()["created"]
            assert completed_retry.json()["build_id"] == queued.json()["build_id"]
            handoff = await client.get(
                f"/evaluation/specs/{interview_id}/revisions/{answered.json()['revision']}",
                headers={"Authorization": "Bearer test-service-token"},
            )
            assert handoff.status_code == 200
            assert handoff.json()["targeted_questions"][0]["answer"]
            assert handoff.json()["hidden_requirements"]
            if incident_source == "known_problem":
                assert handoff.json()["incident"]["known_incident_cases"][0]["answer_text"]
                assert handoff.json()["answer_validation"]["passed"]
                assert (
                    handoff.json()["answer_validation"]["provenance"]["prompt"]
                    == "interview_answer_check@2"
                )
                assert any(
                    p["prompt"] == "interview_answer@4"
                    for p in handoff.json()["incident_provenance"]
                )
            candidate = await client.get(
                f"/evaluation/specs/{interview_id}/revisions/{answered.json()['revision']}/candidate",
                headers={"Authorization": "Bearer test-service-token"},
            )
            assert candidate.status_code == 200, candidate.text
            assert candidate.json()["task_mode"] == "coding"
            assert (
                candidate.json()["code_package_ref"]["common_id"]
                == data["spec"]["common_task"]["task_id"]
            )
            assert (
                "answer_text" not in candidate.text and "known_incident_cases" not in candidate.text
            )
            assert len(handoff.json()["evaluation_criteria"]) == 3
    finally:
        if interview_id:
            async with store.pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM public.evaluation_spec WHERE interview_id = %s", (interview_id,)
                )
                await conn.execute(
                    "DELETE FROM public.common_task_build WHERE common_id IN (SELECT id FROM public.common_task WHERE prompt_ref = %s)",
                    (f"interview:{interview_id}",),
                )
                await conn.execute(
                    "DELETE FROM public.common_task WHERE prompt_ref = %s",
                    (f"interview:{interview_id}",),
                )
                await conn.execute(
                    "DELETE FROM public.recruiter_interview WHERE id = %s", (interview_id,)
                )
        await store.close()
        await builds.close()
        await common_store.close()
        await ontology.close()
