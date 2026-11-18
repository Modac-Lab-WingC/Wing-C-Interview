"""채용담당자 입력 경계와 질문·공개 자료 계약."""

from __future__ import annotations

import pytest

from task_spec.interviews import (
    ResultCriterion,
    ResultRubric,
    jd_warnings,
    parse_known_problem,
    parse_project,
    questions_for,
    validate_result_rubrics,
)
from task_spec.schemas import Artifact, TargetCompetency, TaskItem, TechEnv
from task_spec.schemas.domain import Observable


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


def test_result_rubric_covers_each_task_with_100_points() -> None:
    tasks = [
        TaskItem(
            task_id=task_id,
            track=track,
            target_competencies=[TargetCompetency(competency_id="comp:1", label="진단")],
            tech_env=TechEnv(basis="공고"),
            difficulty_target="medium",
            time_limit_min=60,
            deliverables=["원인 보고서", "개선안"],
            invariant="보유한 자원을 놓지 않아 대기 순환이 생긴다",
            artifacts=[
                Artifact(artifact_id="a1", title="가상 로그", content="가상 내용", role="key")
            ],
        )
        for task_id, track in (("common-1", "common"), ("s1", "extension_slot"))
    ]
    rubrics = [
        ResultRubric(
            task_id=task.task_id,
            criteria=[
                ResultCriterion(
                    criterion_id="r1",
                    expected_result="대기 순환을 자료로 입증",
                    evidence=["자료 a1의 대기 기록"],
                    partial_credit="원인만 언급",
                    full_credit="자료와 원인 구조를 연결",
                    max_points=100,
                )
            ],
        )
        for task in tasks
    ]
    validate_result_rubrics(tasks, rubrics)
    assert [r.task_id for r in rubrics] == ["common-1", "s1"]
    assert all(sum(c.max_points for c in r.criteria) == 100 for r in rubrics)
    assert "자료 a1" in rubrics[0].criteria[0].evidence[0]
    with pytest.raises(ValueError, match="모든 확장 슬롯"):
        validate_result_rubrics(tasks, rubrics[:1])
    wrong_evidence = rubrics[0].model_copy(
        update={
            "criteria": [
                rubrics[0].criteria[0].model_copy(update={"evidence": ["자료 a9의 대기 기록"]})
            ]
        }
    )
    with pytest.raises(ValueError, match="없는 자료 ID"):
        validate_result_rubrics(tasks, [wrong_evidence, rubrics[1]])
    with pytest.raises(ValueError, match="100점"):
        ResultRubric(
            task_id="common-1",
            criteria=[
                ResultCriterion(
                    criterion_id="r1",
                    expected_result="원인",
                    evidence=["보고서"],
                    partial_credit="일부",
                    full_credit="전체",
                    max_points=99,
                )
            ],
        )
