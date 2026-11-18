"""채용담당자 입력 경계와 질문·공개 자료 계약."""

from __future__ import annotations

import pytest

from task_spec.api.routers import interviews
from task_spec.interviews import (
    jd_warnings,
    parse_known_problem,
    parse_project,
    questions_for,
)
from task_spec.schemas import Artifact, TargetCompetency, TaskItem, TechEnv
from task_spec.schemas.domain import Observable


def test_interview_view_hides_legacy_rubrics_without_changing_saved_data():
    row = {
        "id": "int-legacy",
        "revision": 1,
        "state": {
            "stage": "task_review",
            "result_rubrics_confirmed": False,
            "spec": {"title": "기존 과제", "result_rubrics": [{"legacy": True}]},
        },
    }
    view = interviews._view(row)
    assert "result_rubrics_confirmed" not in view
    assert view["spec"] == {"title": "기존 과제"}
    assert row["state"]["spec"]["result_rubrics"] == [{"legacy": True}]


@pytest.mark.parametrize("legacy_rubrics", [None, [{"task_id": "legacy-task"}]])
async def test_report_supports_new_specs_and_preserves_legacy_rubrics(monkeypatch, legacy_rubrics):
    payload = {
        "posting_id": "posting-fake",
        "job_posting": {"title": "가상 직무"},
        "common_task": {
            "task_id": "common-1",
            "title": "가상 과제",
            "scenario": "가상 상황",
            "deliverables": ["진단 보고서"],
        },
        "extension_slots": [],
    }
    if legacy_rubrics is not None:
        payload["result_rubrics"] = legacy_rubrics

    async def approved(*_):
        return payload

    monkeypatch.setattr(interviews, "_service", lambda *_: None)
    monkeypatch.setattr(interviews, "_approved", approved)
    report = await interviews.report_spec("int-fake", 1, None)
    assert report["problem"]["task_id"] == "common-1"
    if legacy_rubrics is None:
        assert "result_rubrics" not in report
    else:
        assert report["result_rubrics"] == legacy_rubrics


def test_project_accepts_partial_tags_and_free_text_for_followup() -> None:
    assert parse_project("").overview == ""
    known = "증상: 중복 저장\n원인: 재시도 키 누락\n해결: 키 검증\n흔한 오답: 재시도 금지"
    parsed = parse_project(f"[개요]\n가상 서비스\n[기능 명세]\n재시도 API\n[알려진 문제]\n{known}")
    assert parsed.known_problem == known
    assert parse_project("[알려진 문제]\n- 증상: 중복 저장").known_problem
    assert parse_project("가상 서비스에서 중복 저장이 발생했다").overview
    assert "[ORG_1]" in parse_project("[개요]\n회사명: 비공개회사\n[기능 명세]\nAPI").overview
    assert parse_project("[개요]\n가상 서비스").overview
    with pytest.raises(ValueError, match="중복"):
        parse_project("[개요]\n가상\n[개요]\n중복\n[기능 명세]\nAPI")


def test_known_problem_accepts_issue_format_without_overwriting_multiple_cases() -> None:
    text = "- 증상: 중복 저장\n  원인: 키 누락\n  조치: 키 검증\n  흔한 오답: 재시도 금지"
    assert parse_known_problem(text).fix == "키 검증"
    with pytest.raises(ValueError, match="한 건"):
        parse_known_problem(text + "\n" + text)


def test_project_rejects_secrets_and_contacts() -> None:
    with pytest.raises(ValueError, match="비밀"):
        parse_project("[개요]\npassword=abc123\n[기능 명세]\nAPI")
    with pytest.raises(ValueError, match="연락처"):
        parse_project("[개요]\nhello@example.com\n[기능 명세]\nAPI")


def test_jd_guard_keeps_unverified_numbers_out() -> None:
    text = "## 담당업무\n- API를 만든다.\n## 자격요건\n- 5년 경력이 필요하다.\n## 우대사항\n- 미정"
    assert jd_warnings(text, ["API 개발", "Python", "미정"])
    assert not jd_warnings(text.replace("5년", "Python"), ["API 개발", "Python", "미정"])


def test_questions_reference_artifacts_and_keep_answer_private() -> None:
    task = TaskItem(
        task_id="common-1",
        track="common",
        target_competencies=[TargetCompetency(competency_id="comp:1", label="진단")],
        tech_env=TechEnv(basis="공고"),
        difficulty_target="medium",
        time_limit_min=60,
        artifacts=[
            Artifact(
                artifact_id=f"a{i}",
                title=f"자료 {i}",
                content="원시 로그",
                role="key" if i == 1 else "support",
            )
            for i in range(1, 7)
        ],
        observables=[Observable(kind="first_mention_of", value="대기 순환")],
    )
    general, targeted = questions_for(task)
    assert general[0].artifact_ids == ["a1", "a2", "a3"]
    assert "a1" in general[1].artifact_ids
    assert "정답은 알려주지" in general[0].response_rule
    assert targeted[0].hidden_condition == "대기 순환" and targeted[0].answer is None


def test_jd_section_labels_accept_normal_korean_spacing():
    text = "담당 업무\n- API 운영\n자격 요건\n- Python 개발\n우대 사항\n- 미정"
    assert not jd_warnings(text, ["API 운영", "Python 개발", "우대 사항은 미정"])
