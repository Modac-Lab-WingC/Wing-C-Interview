"""승인 판본은 고정되고 평가팀만 조회할 수 있다."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from task_spec.api.app import create_app
from task_spec.api.routers import interviews
from task_spec.interview_store import InterviewStore
from task_spec.interviews import (
    GeneralQuestion,
    InterviewSpec,
    ProjectTags,
    ResultCriterion,
    ResultRubric,
    TargetedQuestion,
)
from task_spec.schemas import Artifact, PublicIncident, TargetCompetency, TaskItem, TechEnv
from tests.api.conftest import make_settings
from tests.graph.test_postgres import test_db_url  # noqa: F401

pytestmark = pytest.mark.pg


async def test_approval_handoff_is_authenticated_and_immutable(
    test_db_url: str,  # noqa: F811
    tmp_path,
    monkeypatch,
) -> None:
    app = create_app(
        settings=make_settings(tmp_path, evaluation_service_token=SecretStr("test-service-token"))
    )
    store = await InterviewStore.open(test_db_url)
    app.state.interview_store = store
    headers = {"Authorization": "Bearer test-service-token"}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            start = await client.post(
                "/interviews", json={"company": "가상 회사", "title": "백엔드 개발자"}
            )
            assert start.status_code == 201
            interview_id = start.json()["interview_id"]
            row = await store.get(interview_id)
            assert row is not None
            incident = PublicIncident.model_validate_json(
                Path("incidents/public_v1/sw.backend.json").read_text("utf-8")
            )
            incident_confirmation = {
                "reviewer": "사례 확인자",
                "revision": 1,
                "sha256": interviews._incident_digest(incident),
            }
            task = TaskItem(
                task_id="common-1",
                track="common",
                target_competencies=[
                    TargetCompetency(competency_id="comp:1", label="진단"),
                    TargetCompetency(competency_id="comp:2", label="검증"),
                ],
                tech_env=TechEnv(basis="공고"),
                difficulty_target="medium",
                time_limit_min=60,
                title="장애 원인 진단",
                scenario="간헐적인 오류가 발생합니다. 자료를 요청해 원인을 찾으세요.",
                deliverables=["원인 분석 보고서", "재발 방지 방안"],
                invariant="같은 풀의 자원을 보유한 채 추가 자원을 기다리면 교착이 생긴다",
                review_flags=["수정 전 경고"],
                artifacts=[
                    Artifact(artifact_id="a1", title="운영 로그", content="가상 로그", role="key")
                ],
            )
            slot = task.model_copy(
                update={
                    "task_id": "s1",
                    "track": "extension_slot",
                    "parent_task_id": task.task_id,
                    "title": "추가 진단",
                    "review_flags": [],
                    "artifacts": [
                        Artifact(
                            artifact_id="a1", title="슬롯 로그", content="슬롯 본문", role="support"
                        )
                    ],
                }
            )
            spec = InterviewSpec(
                posting_id="prov-fake",
                ontology_version="v2026-11-06f@60d5031+dirty",
                competency_ids=["comp:1", "comp:2"],
                project=ProjectTags(),
                incident_source="public_fixed",
                incident=incident,
                incident_confirmation=incident_confirmation,
                common_task=task,
                extension_slots=[slot],
                general_questions=[GeneralQuestion(question="자료가 있나요?", artifact_ids=["a1"])],
                targeted_questions=[
                    TargetedQuestion(
                        question_id="q1", question="확인 질문", hidden_condition="숨은 조건"
                    )
                ],
                hidden_requirements=["숨은 조건"],
                evaluation_intent=["자료와 판단을 검증"],
                evaluation_criteria=["자료를 확인해 판단"],
                result_rubrics=[
                    ResultRubric(
                        task_id=one.task_id,
                        criteria=[
                            ResultCriterion(
                                criterion_id="r1",
                                expected_result="교착의 원인과 재발 방지 방안",
                                evidence=["자료 a1의 대기 기록", "원인 분석 보고서"],
                                partial_credit="교착을 언급하지만 자료 근거가 부족함",
                                full_credit="자료를 근거로 교착과 개선안을 설명함",
                                max_points=100,
                            )
                        ],
                    )
                    for one in (task, slot)
                ],
                review_flags=[
                    "수정 전 경고",
                    "과제 서술 자동 검증 실패 (재요청 후에도) — 고쳐 쓴 항목 확인 필요: 과거 판본",
                    "공개 사례 확인 필요",
                ],
            )
            state = {
                **row["state"],
                "stage": "task_review",
                "posting_id": "prov-fake",
                "jd_text": "가상 공고",
                "spec": spec.model_dump(mode="json"),
                "incident_draft": incident.model_dump(mode="json"),
                "incident_confirmed": incident.model_dump(mode="json"),
                "incident_confirmation": incident_confirmation,
                "incident_source": "public_fixed",
            }
            updated = await store.save(interview_id, row["revision"], state)
            assert updated is not None
            revision = updated["revision"]
            blocked = await client.post(
                f"/interviews/{interview_id}/approve",
                json={"reviewer": "담당자", "revision": revision},
            )
            assert blocked.status_code == 422
            answered = await client.post(
                f"/interviews/{interview_id}/answers",
                json={"answers": {"q1": "이 범위까지 알려주세요"}, "revision": revision},
            )
            assert answered.status_code == 200
            revision = answered.json()["revision"]
            still_blocked = await client.post(
                f"/interviews/{interview_id}/approve",
                json={"reviewer": "담당자", "revision": revision},
            )
            assert still_blocked.status_code == 422
            rubrics = answered.json()["spec"]["result_rubrics"]
            invalid_rubrics = [
                {**rubrics[0], "criteria": [{**rubrics[0]["criteria"][0], "max_points": 99}]}
            ]
            invalid = await client.post(
                f"/interviews/{interview_id}/rubrics",
                json={"result_rubrics": invalid_rubrics, "revision": revision},
            )
            assert invalid.status_code == 422
            confirmed = await client.post(
                f"/interviews/{interview_id}/rubrics",
                json={"result_rubrics": rubrics, "revision": revision},
            )
            assert confirmed.status_code == 200
            revision = confirmed.json()["revision"]
            approved = await client.post(
                f"/interviews/{interview_id}/approve",
                json={"reviewer": "담당자", "revision": revision},
            )
            assert approved.status_code == 200
            detail_path = f"/evaluation/specs/{interview_id}/revisions/{revision}"
            assert (await client.get(detail_path)).status_code == 401
            assert (
                await client.get(detail_path, headers={"Authorization": "Bearer wrong"})
            ).status_code == 401
            detail = await client.get(detail_path, headers=headers)
            assert detail.status_code == 200
            assert detail.json()["targeted_questions"][0]["answer"] == "이 범위까지 알려주세요"
            assert detail.json()["common_task"]["artifacts"][0]["content"] == "가상 로그"
            assert (
                sum(c["max_points"] for c in detail.json()["result_rubrics"][0]["criteria"]) == 100
            )
            candidate_path = f"{detail_path}/candidate"
            for endpoint in (
                candidate_path,
                f"{detail_path}/materials/a1",
                f"{detail_path}/report",
            ):
                assert (await client.get(endpoint)).status_code == 401
                assert (await client.get(endpoint, headers=headers)).status_code == 200
            candidate = (await client.get(candidate_path, headers=headers)).json()
            assert candidate["task_mode"] == "diagnostic"
            assert candidate["code_package_ref"] is None
            assert candidate["materials"] == [{"artifact_id": "a1", "title": "운영 로그"}]
            assert candidate["max_requests"] is None
            slot_candidate = (
                await client.get(candidate_path, params={"task_id": "s1"}, headers=headers)
            ).json()
            assert slot_candidate["task_id"] == "s1"
            assert slot_candidate["materials"] == [{"artifact_id": "a1", "title": "슬롯 로그"}]
            assert (
                await client.get(candidate_path, params={"task_id": "missing"}, headers=headers)
            ).status_code == 404
            for secret in ("가상 로그", "숨은 조건", "교착", "result_rubrics", "role", "trap"):
                assert secret not in str(candidate)
            material = (await client.get(f"{detail_path}/materials/a1", headers=headers)).json()
            assert material["content"] == "가상 로그" and "role" not in material
            slot_material = (
                await client.get(
                    f"{detail_path}/materials/a1", params={"task_id": "s1"}, headers=headers
                )
            ).json()
            assert slot_material["content"] == "슬롯 본문"
            assert (
                await client.get(f"{detail_path}/materials/a2", headers=headers)
            ).status_code == 404
            report = (await client.get(f"{detail_path}/report", headers=headers)).json()
            assert report["job_posting"]["text"] == "가상 공고"
            assert report["problem"]["task_id"] == task.task_id
            assert report["result_rubrics"] == rubrics
            assert (
                await client.get(
                    f"/evaluation/specs/{interview_id}/revisions/{revision + 1}/candidate",
                    headers=headers,
                )
            ).status_code == 404
            listed = await client.get("/evaluation/specs", headers=headers)
            assert any(
                x["interview_id"] == interview_id
                and x["revision"] == revision
                and x["title"] == "백엔드 개발자"
                for x in listed.json()
            )
            revised = await client.post(
                f"/interviews/{interview_id}/revise",
                json={"target": "rubrics", "note": "배점 검토", "revision": revision + 1},
            )
            assert revised.status_code == 200
            assert revised.json()["result_rubrics_confirmed"] is False

            async def fake_rubrics(*_, **kwargs):
                assert kwargs["team_context"] is None
                return [ResultRubric.model_validate(rubric) for rubric in rubrics], None

            monkeypatch.setattr(interviews, "draft_result_rubrics", fake_rubrics)
            app.state.postings = SimpleNamespace(llm=object(), prompts=object())
            updated_task = task.model_copy(update={"slots": [slot], "review_flags": []})
            common_changed = await client.post(
                f"/interviews/{interview_id}/revise",
                json={
                    "target": "common",
                    "note": "경고 원인을 수정함",
                    "task": updated_task.model_dump(mode="json"),
                    "revision": revised.json()["revision"],
                },
            )
            assert common_changed.status_code == 200
            assert common_changed.json()["spec"]["review_flags"] == ["공개 사례 확인 필요"]
            changed = await client.post(
                f"/interviews/{interview_id}/project",
                json={"text": "", "revision": common_changed.json()["revision"]},
            )
            assert changed.status_code == 200 and changed.json()["stage"] == "incident_interview"
            assert changed.json()["incident_confirmed"] is None
            assert (await client.get(detail_path, headers=headers)).json() == detail.json()
            assert (await client.get(candidate_path, headers=headers)).json() == candidate
    finally:
        async with store.pool.connection() as conn:
            await conn.execute(
                "DELETE FROM public.evaluation_spec WHERE interview_id = %s", (interview_id,)
            )
            await conn.execute(
                "DELETE FROM public.recruiter_interview WHERE id = %s", (interview_id,)
            )
        await store.close()
