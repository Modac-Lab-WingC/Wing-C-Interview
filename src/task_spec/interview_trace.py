"""성공 조건의 원문 근거와 같은 공통 명세의 실제 채점 결과를 연결한다."""

from __future__ import annotations

import re
from typing import Any

from task_spec.interview_answers import digest
from task_spec.llm.quotes import quote_in
from task_spec.schemas import PublicIncident, TaskItem
from task_spec.schemas.build_record import BuildRecord
from task_spec.schemas.interview_answer import AnswerValidationRecord
from task_spec.schemas.interview_trace import SuccessTraceOutput


def success_units(incident: PublicIncident) -> list[dict[str, str]]:
    case = next((c for c in incident.known_incident_cases if not c.is_trap), None)
    if case is None:
        return []
    units: list[dict[str, str]] = []
    selected = False
    for line in case.answer_text.splitlines():
        header = re.match(r"\s*\[([^\]]+)\]\s*(.*)", line)
        if header:
            selected = re.sub(r"\s", "", header[1]) in {"성공기준", "지켜야할조건"}
            line = header[2]
        if selected and line.strip():
            units.append({"unit_id": f"u{len(units) + 1}", "text": line.strip()})
    return units


def acceptances(task: TaskItem | None) -> list[dict[str, str]]:
    if task is None or task.task_kind != "feature":
        return []
    return [
        {"id": a.ac_id, "text": a.text, "kind": kind}
        for kind, items in (("public", task.acceptance_public), ("hidden", task.acceptance_hidden))
        for a in items
    ]


def source_evidence(text: str, record: AnswerValidationRecord) -> list[dict[str, str]]:
    originals = {s["source_id"]: s["text"] for s in record.sources}
    quotes: dict[str, str] = {}
    for claim in record.claims:
        if claim.is_trap or claim.status != "pass" or not quote_in(text, claim.text):
            continue
        for key in claim.source_ids:
            if key in originals:
                quotes[key] = originals[key]
        # 이전 검토 기록은 source_ids 없이 원문 인용만 저장했다.
        for evidence in claim.evidence:
            for key, source in originals.items():
                if quote_in(evidence, source):
                    quotes[key] = source
    return [{"source_id": key, "text": quote} for key, quote in quotes.items()]


def source_current(incident: PublicIncident, record: AnswerValidationRecord | None) -> bool:
    return bool(
        record
        and record.passed
        and record.incident_sha256 == digest(incident.model_dump(mode="json"))
        and record.sources_sha256 == digest(record.sources)
    )


def trace_key(incident: PublicIncident, record: AnswerValidationRecord, task: TaskItem) -> str:
    return digest(
        {
            "incident": incident.model_dump(mode="json"),
            "validation": record.model_dump(mode="json"),
            "task": task.model_dump(mode="json"),
        }
    )


def validate_links(
    output: SuccessTraceOutput,
    units: list[dict[str, str]],
    task: TaskItem,
    record: AnswerValidationRecord,
) -> None:
    known = {u["unit_id"]: u["text"] for u in units}
    targets = {a["id"] for a in acceptances(task)}
    covered = {key: [False] * len(text) for key, text in known.items()}
    seen = set()
    for link in output.conditions:
        original = known.get(link.unit_id, "")
        if not link.text.strip() or link.text not in original:
            raise ValueError("성공 조건의 원문이 일치하지 않습니다")
        link_key = (link.unit_id, link.text)
        if link_key in seen:
            raise ValueError("같은 성공 조건이 중복 연결되었습니다")
        seen.add(link_key)
        if not set(link.acceptance_ids) <= targets or len(set(link.acceptance_ids)) != len(
            link.acceptance_ids
        ):
            raise ValueError("현재 과제에 없는 수용 기준입니다")
        if bool(link.acceptance_ids) != (link.coverage != "unmapped"):
            raise ValueError("검사 연결 범위와 선택한 수용 기준이 다릅니다")
        if not source_evidence(link.text, record):
            raise ValueError("성공 조건에 연결할 검토된 인터뷰 근거가 없습니다")
        start = original.find(link.text)
        while start >= 0:
            covered[link.unit_id][start : start + len(link.text)] = [True] * len(link.text)
            start = original.find(link.text, start + 1)
    for key, original in known.items():
        if any(char.isalnum() and not covered[key][i] for i, char in enumerate(original)):
            raise ValueError("연결에서 빠진 성공 조건이 있습니다")


def _tests(task: TaskItem, build: BuildRecord | None, ids: list[str]) -> list[dict[str, Any]]:
    if build is None or build.outcome is None:
        return []
    out = build.outcome
    tests = [
        ("hidden", c.case_id, c.ac_id, c.expect) for c in out.hidden_plan.cases if c.ac_id in ids
    ] + [
        ("public", c.test_id, c.ac_id, c.checks)
        for c in out.contract.public_tests
        if c.ac_id in ids
    ]
    implementations = [
        (d.design_id, f"허용 해법 {i + 1}", d.summary, "accepted")
        for i, d in enumerate(task.accepted_designs)
    ] + [("naive-all", "잘못된 구현", "", "naive")]
    result = []
    for kind, case_id, ac_id, text in tests:
        runs = []
        for label, title, description, role in implementations:
            summary = out.verification.get(label)
            matches = (
                [c for c in summary.cases if c.id == case_id and c.kind == kind] if summary else []
            )
            status = "not_run"
            if summary and (summary.existing_failed or summary.selftest_failed):
                status = "error"
            elif matches:
                status = "pass" if all(c.passed for c in matches) else "fail"
            runs.append(
                {
                    "label": title,
                    "description": description,
                    "role": role,
                    "status": status,
                    "passed": sum(c.passed for c in matches),
                    "total": len(matches),
                }
            )
        result.append(
            {"test_id": case_id, "acceptance_id": ac_id, "kind": kind, "text": text, "runs": runs}
        )
    return result


def projection(
    incident: PublicIncident,
    record: AnswerValidationRecord | None,
    task: TaskItem | None,
    cached: dict[str, Any] | None = None,
    build: BuildRecord | None = None,
) -> dict[str, Any]:
    units = success_units(incident)
    current = source_current(incident, record)
    targets = acceptances(task)
    can_link = bool(current and units and targets and task and task.template_id)
    key = trace_key(incident, record, task) if can_link and record and task else None
    output = None
    if cached and can_link and key == cached.get("context_sha256") and record and task:
        output = SuccessTraceOutput.model_validate(cached["output"])
        validate_links(output, units, task, record)
    # 성공한 다른 판본·다른 사례·평가 적재 결과를 현재 실행 증거로 재사용하지 않는다.
    same_build = bool(
        task
        and build
        and build.origin == "request"
        and build.common_id == task.task_id
        and build.status in {"review", "approved", "published"}
        and build.outcome
        and build.outcome.template_ref.startswith(f"{task.template_id}@")
    )
    verified_build = build if current and same_build else None
    items: list[dict[str, Any]] = (
        [link.model_dump() for link in output.conditions]
        if output
        else [
            {
                "unit_id": u["unit_id"],
                "text": u["text"],
                "acceptance_ids": [],
                "coverage": "unmapped",
                "reason": "",
            }
            for u in units
        ]
    )
    conditions = []
    target_by_id = {a["id"]: a for a in targets}
    for item in items:
        evidence = source_evidence(item["text"], record) if current and record else []
        tests = _tests(task, verified_build, item["acceptance_ids"]) if task else []
        inspected = {t["acceptance_id"] for t in tests}
        positives = [r for t in tests for r in t["runs"] if r["role"] == "accepted"]
        if not current or not evidence:
            status = "needs_evidence"
        elif not targets:
            status = "awaiting_task"
        elif item["coverage"] != "full":
            status = "partial" if item["coverage"] == "partial" else "unmapped"
        elif not verified_build:
            status = "not_run"
        elif (
            set(item["acceptance_ids"]) != inspected
            or not positives
            or any(r["status"] in {"not_run", "error"} for r in positives)
        ):
            status = "incomplete"
        else:
            status = "pass" if all(r["status"] == "pass" for r in positives) else "fail"
        conditions.append(
            {
                "condition_id": "sc-" + digest([item["unit_id"], item["text"]])[:16],
                "text": item["text"],
                "evidence": evidence,
                "coverage": item["coverage"],
                "reason": item["reason"],
                "acceptances": [target_by_id[a] for a in item["acceptance_ids"]],
                "tests": tests,
                "status": status,
            }
        )
    return {
        "context_sha256": key,
        "can_link": can_link,
        "linked": output is not None,
        "source_current": current,
        "common_id": task.task_id if task else None,
        "build": {
            "build_id": build.build_id,
            "status": build.status,
            "url": f"/ui/builds.html#{build.build_id}",
        }
        if task and build and build.common_id == task.task_id and build.origin == "request"
        else None,
        "conditions": conditions,
    }
