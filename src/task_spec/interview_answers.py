"""기준 답안의 근거·해법·함정 판별 기록. 사례 JSON의 네 필드와 분리한다."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, get_args

from task_spec.interviews import sanitize_interview_text
from task_spec.llm.quotes import compact_for_quote, quote_in
from task_spec.prompting import assemble
from task_spec.schemas import PublicIncident
from task_spec.schemas.interview_answer import (
    AnswerCheckTopic,
    AnswerValidationRecord,
    InterviewAnswerCheckInput,
    InterviewAnswerCheckOutput,
)


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def answer_sources(state: dict[str, Any]) -> list[dict[str, str]]:
    """편집·생성된 사례를 원문 근거로 재사용하지 않는다. 질문 문장도 근거에서 제외한다."""
    project = state.get("project") or {}
    success = state.get("success_answers") or {}
    trap = state.get("trap_answers") or {}
    texts = [
        *state.get("brief", []),
        *(project[k] for k in sorted(project)),
        *(m["text"] for m in state.get("incident_messages", []) if m["role"] == "user"),
        *(success[k] for k in sorted(success)),
        *(trap[k] for k in sorted(trap) if isinstance(trap[k], str)),
        *(q["answer"] for q in state.get("answer_clarifications", [])),
    ]
    return [
        {"source_id": f"source-{i}", "text": sanitize_interview_text(t, company=state["company"])}
        for i, t in enumerate(texts, 1)
        if isinstance(t, str) and t.strip()
    ]


def answer_probes(state: dict[str, Any]) -> list[dict[str, str]]:
    # 기대 판정은 인터뷰에서 확인한 성공 조치·실패 시도에서 고정한다. 검증 모델에는 숨긴다.
    fixes = state.get("incident_evidence", {}).get("accepted_fixes", [])
    probes = [{"probe_id": "p1", "proposal": "\n".join(fixes), "expected": "accept"}]
    trap = state.get("trap_answers") or {}
    if trap and not trap.get("unknown"):
        probes.append({"probe_id": "p2", "proposal": trap["attempted_fix"], "expected": "reject"})
    return probes


def validation_current(incident: PublicIncident, state: dict[str, Any]) -> bool:
    record = state.get("answer_validation")
    return bool(
        record
        and record.get("passed")
        and not state.get("answer_questions")
        and record.get("incident_sha256") == digest(incident.model_dump(mode="json"))
        and record.get("sources_sha256") == digest(answer_sources(state))
    )


def set_answer_questions(state: dict[str, Any], questions: list[str]) -> None:
    state["answer_questions"] = [
        {"question_id": "aq-" + hashlib.sha256(q.encode()).hexdigest()[:16], "question": q}
        for q in dict.fromkeys(questions)
    ]
    state["answer_question"] = questions[0] if questions else ""


def collect_clarifications(state: dict[str, Any], replies: dict[str, str]) -> None:
    known = {
        q["question_id"]: q
        for q in [*state.get("answer_clarifications", []), *state.get("answer_questions", [])]
    }
    if set(replies) - known.keys():
        raise ValueError("추가 질문이 변경됐습니다. 화면을 새로고침해 주세요")
    previous = {q["question_id"]: q for q in state.get("answer_clarifications", [])}
    for key, text in replies.items():
        text = sanitize_interview_text(text, company=state["company"])
        if not text:
            raise ValueError("추가 질문에 답해 주세요. 모르면 미확인이라고 입력해 주세요")
        previous[key] = {"question_id": key, "question": known[key]["question"], "answer": text}
    state["answer_clarifications"] = list(previous.values())
    if len(previous) > 30:
        raise ValueError("추가 질문이 많습니다. 확인한 내용을 원래 성공 조건에 정리해 주세요")


async def check_answer(
    incident: PublicIncident, state: dict[str, Any], ctx: Any
) -> AnswerValidationRecord:
    sources = answer_sources(state)
    source = "\n".join(s["text"] for s in sources)
    probes = answer_probes(state)
    if not probes[0]["proposal"] or not all(
        quote_in(q, source) for q in state.get("incident_evidence", {}).get("accepted_fixes", [])
    ):
        raise ValueError("확인된 성공·실패의 근거가 없습니다. 사례 인터뷰를 보완해 주세요")
    result = await ctx.llm.call(
        assemble(
            ctx.prompts.get("interview_answer_check"),
            InterviewAnswerCheckInput(
                sources_json=json.dumps(
                    {"sources": sources, "clarifications": state.get("answer_clarifications", [])},
                    ensure_ascii=False,
                ),
                incident_json=incident.model_dump_json(),
                probes_json=json.dumps(
                    [{k: v for k, v in p.items() if k != "expected"} for p in probes],
                    ensure_ascii=False,
                ),
            ),
            ontology_version=ctx.lists.version,
        ),
        InterviewAnswerCheckOutput,
    )
    output = result.parsed

    # 표시할 검증 결과도 저장 전에 입력 경계를 적용한다.
    def clean(value: Any) -> Any:
        if isinstance(value, str):
            return sanitize_interview_text(value, company=state["company"])
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        return value

    output = InterviewAnswerCheckOutput.model_validate(clean(output.model_dump()))
    source_by_id = {s["source_id"]: s["text"] for s in sources}
    for claim in output.claims:
        if claim.source_ids:
            if any(key not in source_by_id for key in claim.source_ids):
                raise ValueError("검증 근거의 원문 ID가 없습니다")
            claim.evidence[:] = [source_by_id[key] for key in dict.fromkeys(claim.source_ids)]
    if len({c.topic for c in output.checks}) != 6 or {c.topic for c in output.checks} != set(
        get_args(AnswerCheckTopic)
    ):
        raise ValueError("검증 항목이 부족합니다")
    expected = {p["probe_id"]: p["expected"] for p in probes}
    if (
        len(output.probes) != len(expected)
        or {p.probe_id for p in output.probes} != expected.keys()
    ):
        raise ValueError("올바른 해법과 실패한 대응의 판별 결과가 부족합니다")
    answers = {c.is_trap: c.answer_text for c in incident.known_incident_cases}
    issues = []

    def numbers(text: str) -> set[str]:
        return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\[(?:ORG|PERSON)_\d+\]", "", text)))

    if numbers("\n".join(answers.values())) - numbers(source):
        issues.append("인터뷰에서 확인하지 않은 수치가 기준 답안에 있습니다")
    if any(not q.strip() for q in output.questions):
        raise ValueError("추가 질문이 비어 있습니다")
    for claim in output.claims:
        if claim.is_trap not in answers or not quote_in(claim.text, answers[claim.is_trap]):
            raise ValueError("검증 대상 주장이 기준 답안에 없습니다")
        if claim.evidence and not all(quote_in(q, source) for q in claim.evidence):
            raise ValueError("검증 근거 인용이 인터뷰에 없습니다")
        if claim.status == "pass" and not claim.evidence:
            raise ValueError("근거 없는 주장은 통과시킬 수 없습니다")
    if {c.is_trap for c in output.claims} != answers.keys():
        raise ValueError("일부 기준 답안이 검증되지 않았습니다")

    def body(text: str) -> str:
        return compact_for_quote(re.sub(r"(?m)^\s*\[(?!ORG_|PERSON_)[^\]]+\]\s*", "", text))

    for is_trap, answer in answers.items():
        text = body(answer)
        covered = [False] * len(text)
        for claim in output.claims:
            if claim.is_trap != is_trap:
                continue
            fragment = body(claim.text)
            if not fragment:
                continue
            start = text.find(fragment)
            while start >= 0:
                covered[start : start + len(fragment)] = [True] * len(fragment)
                start = text.find(fragment, start + 1)
        if re.search(
            r"\w", "".join(char for char, found in zip(text, covered, strict=True) if not found)
        ):
            issues.append("주장별 검증에서 빠진 답안 문장이 있습니다")
    needs_info = any(
        c.status == "needs_information" for c in [*output.claims, *output.checks]
    ) or any(p.verdict == "needs_information" for p in output.probes)
    if needs_info and not output.questions:
        raise ValueError("부족한 정보를 확인할 추가 질문이 없습니다")
    issues.extend(c.reason for c in [*output.claims, *output.checks] if c.status != "pass")
    issues.extend(p.reason for p in output.probes if p.verdict != expected[p.probe_id])
    return AnswerValidationRecord(
        **output.model_dump(),
        incident_sha256=digest(incident.model_dump(mode="json")),
        sources_sha256=digest(sources),
        passed=not issues and not output.questions,
        issues=issues,
        provenance=result.provenance.model_dump(mode="json"),
        sources=sources,
    )
