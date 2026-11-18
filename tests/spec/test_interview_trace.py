"""원문·명세 판본과 실제 케이스 결과를 섞지 않는 성공 조건 연결."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import pytest

from task_spec.interview_answers import digest
from task_spec.interview_trace import projection, success_units, trace_key, validate_links
from task_spec.schemas import AcceptedDesign, HiddenPlan
from task_spec.schemas.build_record import BuildOutcome, BuildRecord
from task_spec.schemas.interview_answer import AnswerCheckTopic, AnswerValidationRecord
from task_spec.schemas.interview_case import KnownIncidentCase
from task_spec.schemas.interview_trace import SuccessTraceOutput
from task_spec.spec.incidents import load_incidents
from tests.starter.test_plan_contract import _task
from tests.starter.test_render import _contract_with_list

FIRST = "실패한 문서는 완료로 표시되면 안 된다."
SECOND = "다른 정상 문서의 검색 결과는 바뀌면 안 된다."


def fixture():
    case = KnownIncidentCase(
        case_id="11111111-1111-4111-8111-111111111111",
        interview_text=FIRST + " " + SECOND,
        answer_text=f"[성공 기준]\n{FIRST}\n[지켜야 할 조건]\n{SECOND}\n[확인 방법]\n저장 결과를 확인한다.",
        is_trap=False,
    )
    incident = load_incidents(Path("incidents/public_v1"))["sw.backend"].model_copy(
        update={"known_incident_cases": [case]}
    )
    sources = [{"source_id": "source-1", "text": "원문에서 확인: " + FIRST + " " + SECOND}]
    record = AnswerValidationRecord.model_validate(
        {
            "claims": [
                {
                    "text": case.answer_text,
                    "is_trap": False,
                    "status": "pass",
                    "source_ids": ["source-1"],
                    "evidence": [sources[0]["text"]],
                    "reason": "원문과 일치",
                }
            ],
            "checks": [
                {"topic": t, "status": "pass", "reason": "원문과 일치"}
                for t in get_args(AnswerCheckTopic)
            ],
            "probes": [{"probe_id": "p1", "verdict": "accept", "reason": "조건 충족"}],
            "incident_sha256": digest(incident.model_dump(mode="json")),
            "sources_sha256": digest(sources),
            "sources": sources,
            "passed": True,
            "issues": [],
            "provenance": {},
        }
    )
    task = _task().model_copy(
        update={
            "task_id": "ct-aaaaaaaaaaaa",
            "template_id": "backend/java-spring-boot3-jpa",
            "acceptance_hidden": [
                _task().acceptance_hidden[0].model_copy(update={"text": FIRST}),
                _task().acceptance_hidden[0].model_copy(update={"ac_id": "h2", "text": SECOND}),
            ],
            "accepted_designs": [
                AcceptedDesign(
                    design_id=d,
                    summary="허용 해법 " + d,
                    conditions="성공 조건을 지킨다",
                    trap_ids=["t1"],
                )
                for d in ("d1", "d2")
            ],
        }
    )
    output = SuccessTraceOutput.model_validate(
        {
            "conditions": [
                {
                    "unit_id": f"u{i}",
                    "text": text,
                    "acceptance_ids": [f"h{i}"],
                    "coverage": "full",
                    "reason": "수용 기준에서 같은 결과를 요구한다",
                }
                for i, text in enumerate((FIRST, SECOND), 1)
            ]
        }
    )
    return incident, record, task, output


def cache(incident, record, task, output):
    return {
        "context_sha256": trace_key(incident, record, task),
        "output": output.model_dump(mode="json"),
    }


def test_inline_section_headers_are_supported_without_including_other_sections():
    incident, _, _, _ = fixture()
    case = incident.known_incident_cases[0].model_copy(
        update={"answer_text": f"[성공 기준] {FIRST}\n[지켜야 할 조건] {SECOND}\n[확인 방법] 대조"}
    )
    incident = incident.model_copy(update={"known_incident_cases": [case]})
    assert success_units(incident) == [
        {"unit_id": "u1", "text": FIRST},
        {"unit_id": "u2", "text": SECOND},
    ]


def build(task):
    plan = HiddenPlan.model_validate(
        {
            "harness": {},
            "cases": [
                {
                    "case_id": f"hc{i}",
                    "ac_id": f"h{i}",
                    "trap_id": "t1",
                    "scenario": "저장 오류를 주입한다",
                    "expect": text,
                    "intended_reason": "injected_failure_ignored",
                }
                for i, text in enumerate((FIRST, SECOND), 1)
            ],
        }
    )
    verification = {
        label: {
            "hidden_passed": 2 if label != "naive-all" else 1,
            "hidden_total": 2,
            "public_passed": 0,
            "public_total": 0,
            "cases": [
                {"id": f"hc{i}", "kind": "hidden", "passed": label != "naive-all" or i == 2}
                for i in (1, 2)
            ],
        }
        for label in ("d1", "d2", "naive-all")
    }
    outcome = BuildOutcome(
        template_ref="backend/java-spring-boot3-jpa@v4",
        tree_sha256="a" * 64,
        grader_sha256="b" * 64,
        contract=_contract_with_list(),
        hidden_plan=plan,
        verification=verification,
    )
    return BuildRecord(
        build_id=task.task_id + "-b1",
        common_id=task.task_id,
        seq=1,
        status="review",
        origin="request",
        ontology_version="onto-test",
        created_at=datetime.now(UTC),
        outcome=outcome,
    )


def test_source_criteria_and_real_results_are_connected_without_changing_case_schema():
    incident, record, task, output = fixture()
    original = incident.model_dump(mode="json")
    validate_links(output, success_units(incident), task, record)
    view = projection(incident, record, task, cache(incident, record, task, output), build(task))
    assert view["linked"] and [c["status"] for c in view["conditions"]] == ["pass", "pass"]
    assert view["conditions"][0]["evidence"] == record.sources
    assert view["conditions"][0]["tests"][0]["runs"][-1]["status"] == "fail"
    assert view["conditions"][1]["tests"][0]["runs"][-1]["status"] == "pass"
    assert incident.model_dump(mode="json") == original
    assert set(original["known_incident_cases"][0]) == {
        "case_id",
        "interview_text",
        "answer_text",
        "is_trap",
    }
    assert len(original["known_incident_cases"]) == 1


@pytest.mark.parametrize(
    "update",
    [
        {"origin": "eval"},
        {"common_id": "ct-bbbbbbbbbbbb"},
        {"status": "failed"},
        {"status": "verifying"},
    ],
)
def test_other_cases_failed_or_incomplete_builds_are_not_execution_evidence(update):
    incident, record, task, output = fixture()
    view = projection(
        incident,
        record,
        task,
        cache(incident, record, task, output),
        build(task).model_copy(update=update),
    )
    assert all(c["status"] == "not_run" and not c["tests"] for c in view["conditions"])


def test_changed_spec_and_changed_source_invalidate_previous_links():
    incident, record, task, output = fixture()
    saved = cache(incident, record, task, output)
    changed = task.model_copy(update={"title": "다른 명세"})
    assert not projection(incident, record, changed, saved, build(changed))["linked"]
    stale = projection(
        incident.model_copy(update={"title": "답안 변경"}), record, task, saved, build(task)
    )
    assert not stale["source_current"] and not stale["linked"]
    assert all(not c["evidence"] and not c["tests"] for c in stale["conditions"])


def test_aggregate_pass_counts_do_not_imply_a_missing_case_passed():
    incident, record, task, output = fixture()
    b = build(task)
    verification = dict(b.outcome.verification)
    verification["d2"] = verification["d2"].model_copy(update={"cases": []})
    b = b.model_copy(
        update={"outcome": b.outcome.model_copy(update={"verification": verification})}
    )
    view = projection(incident, record, task, cache(incident, record, task, output), b)
    assert all(c["status"] == "incomplete" for c in view["conditions"])


def test_a_missing_accepted_implementation_does_not_make_everyone_pass():
    incident, record, task, output = fixture()
    b = build(task)
    v = dict(b.outcome.verification)
    del v["d2"]
    b = b.model_copy(update={"outcome": b.outcome.model_copy(update={"verification": v})})
    assert all(
        c["status"] == "incomplete"
        for c in projection(incident, record, task, cache(incident, record, task, output), b)[
            "conditions"
        ]
    )


def test_all_duplicate_public_test_results_must_pass():
    incident, record, task, output = fixture()
    b = build(task)
    output = output.model_copy(
        update={
            "conditions": [
                output.conditions[0].model_copy(update={"acceptance_ids": ["p1"]}),
                output.conditions[1],
            ]
        }
    )
    v = dict(b.outcome.verification)
    for label in v:
        rows = [
            *v[label].cases,
            {"id": "pt1", "kind": "public", "passed": True},
            {"id": "pt1", "kind": "public", "passed": label != "d2"},
        ]
        from task_spec.schemas.package import VerifySummary

        v[label] = VerifySummary.model_validate(
            {**v[label].model_dump(), "public_passed": 1, "public_total": 2, "cases": rows}
        )
    b = b.model_copy(update={"outcome": b.outcome.model_copy(update={"verification": v})})
    assert (
        projection(incident, record, task, cache(incident, record, task, output), b)["conditions"][
            0
        ]["status"]
        == "fail"
    )


@pytest.mark.parametrize("change", ["omitted", "invented", "foreign_ac", "no_target"])
def test_model_cannot_omit_or_invent_conditions_or_connect_other_acceptances(change):
    incident, record, task, output = fixture()
    if change == "omitted":
        output = output.model_copy(update={"conditions": output.conditions[:1]})
    else:
        edit = {
            "invented": {"text": "인터뷰에 없는 기준"},
            "foreign_ac": {"acceptance_ids": ["h99"]},
            "no_target": {"acceptance_ids": []},
        }[change]
        output = output.model_copy(
            update={
                "conditions": [output.conditions[0].model_copy(update=edit), output.conditions[1]]
            }
        )
    with pytest.raises(ValueError):
        validate_links(output, success_units(incident), task, record)


def test_partial_mapping_is_not_reported_as_success_even_when_its_tests_pass():
    incident, record, task, output = fixture()
    output = output.model_copy(
        update={
            "conditions": [
                output.conditions[0].model_copy(update={"coverage": "partial"}),
                output.conditions[1],
            ]
        }
    )
    assert (
        projection(incident, record, task, cache(incident, record, task, output), build(task))[
            "conditions"
        ][0]["status"]
        == "partial"
    )
