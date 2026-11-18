"""인터뷰 사례 작성·근거 검사. 공개 사례를 복제하지 않는다."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from task_spec.interviews import sanitize_interview_text
from task_spec.llm.quotes import SECTION_MARKER, compact_for_quote, quote_in
from task_spec.schemas import PublicIncident
from task_spec.schemas.interview_case import KnownIncidentCase
from task_spec.schemas.interview_incident import IncidentInterviewOutput
from task_spec.starter.templates import TEMPLATE_FOR_SUB

FACT_LABELS = {
    "symptom": "관찰된 증상",
    "root_cause": "확인된 원인과 근거",
    "accepted_fixes": "실제 조치와 결과",
    "conditions": "발생 조건 (정확한 규모는 몰라도 됩니다)",
    "naive_fix": "흔한 대응",
    "why_naive_fails": "흔한 대응이 실패하는 이유",
}
FOLLOW_UP_QUESTIONS = {
    "symptom": "문제가 생긴 화면이나 요청에서 기대한 결과와 실제 결과가 어떻게 달랐나요? 오류 문구나 구체적인 예가 있으면 알려주세요.",
    "root_cause": "원인을 좁힐 때 확인한 로그·코드나 비교 결과는 무엇이었나요? 그 근거로 어떤 가능성을 제외했나요?",
    "accepted_fixes": "어떤 부분을 바꿨고, 같은 조건에서 다시 확인했을 때 결과가 어떻게 달라졌나요?",
    "naive_fix": "처음 시도한 대응은 무엇이었고, 시도한 뒤 어떤 결과를 보셨나요?",
    "why_naive_fails": "처음 시도한 대응이 문제를 해결하지 못했다고 판단한 근거는 무엇인가요?",
    "conditions": "문제가 생긴 경우와 정상인 경우를 비교하면 어떤 조건이 달랐나요? 동시에 처리한 작업이나 재시도 여부처럼 확인한 범위를 알려주세요.",
}
CONTENT_FIELDS = (
    "title",
    "symptom",
    "naive_fix",
    "root_cause",
    "why_naive_fails",
    "key_insight",
    "deep_structure",
    "surface",
    "tech",
    "notes",
    "hypotheses",
    "avoid_terms",
    "hidden_terms",
    "accepted_fixes",
    "source_literals",
)
_QUOTATION_MARKS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_UNCERTAIN = re.compile(r"모르|모름|미정|미상|불명|추정|가설|확인 전|확인되지")


def align_incident_evidence(
    evidence: dict[str, list[str]], source: str
) -> tuple[dict[str, list[str]], set[str]]:
    """따옴표 모양만 달라진 인용은 실제 원문 구간으로 되돌린다."""
    masked = SECTION_MARKER.sub(lambda match: " " * len(match.group()), source)
    positions = [index for index, char in enumerate(masked) if not char.isspace()]
    folded = "".join(masked[index] for index in positions).translate(_QUOTATION_MARKS)
    aligned, repaired = {}, set()
    for field, quotes in evidence.items():
        aligned[field] = []
        for quote in quotes:
            original = quote
            if not quote_in(quote, source):
                needle = compact_for_quote(quote).translate(_QUOTATION_MARKS)
                offset = folded.find(needle) if needle else -1
                if offset >= 0:
                    original = source[positions[offset] : positions[offset + len(needle) - 1] + 1]
                    repaired.add(field)
            aligned[field].append(original)
    return aligned, repaired


def _evidence_missing(field: str, quotes: list[str], source: str) -> bool:
    return (
        not quotes
        or any(
            quote.strip() in ("미정", "아직 미정") or not quote_in(quote, source)
            for quote in quotes
        )
        or field in ("root_cause", "accepted_fixes")
        and any(_UNCERTAIN.search(quote) for quote in quotes)
    )


def recover_trap_step(state: dict[str, Any], source: str) -> bool:
    """따옴표 인용 오류로 막힌 작업본만 다시 대조해 실패 시도 단계로 복구한다."""
    if (
        state.get("stage") != "incident_interview"
        or state.get("incident_source") != "known_problem"
        or state.get("trap_answers") is not None
    ):
        return False
    evidence, repaired = align_incident_evidence(state.get("incident_evidence", {}), source)
    if not repaired:
        return False
    missing = set(state.get("incident_missing", []))
    missing -= {
        field for field in repaired if not _evidence_missing(field, evidence[field], source)
    }
    core = {"symptom", "root_cause", "accepted_fixes", "conditions"}
    if missing - {"naive_fix", "why_naive_fails"} or any(
        _evidence_missing(field, evidence.get(field, []), source) for field in core
    ):
        return False
    state.update(
        incident_evidence=evidence,
        incident_missing=[field for field in FACT_LABELS if field in missing],
        stage="trap_interview",
    )
    return True


def reset_incident(state: dict[str, Any]) -> None:
    state.update(
        incident_draft=None,
        incident_confirmed=None,
        incident_confirmation=None,
        incident_source="known_problem",
        incident_messages=[],
        incident_provenance=[],
        incident_evidence={},
        trap_answers=None,
        success_answers=None,
        answer_provenance=[],
        answer_evidence=[],
        answer_missing=[],
        answer_question="",
        answer_questions=[],
        answer_clarifications=[],
        answer_validation=None,
        answer_validation_provenance=[],
        incident_missing=[],
        spec=None,
        competency_ids=[],
    )


def validate_incident(incident: PublicIncident, *, company: str = "") -> PublicIncident:
    data = incident.model_dump(mode="json")
    for field in CONTENT_FIELDS:
        value = data[field]
        if isinstance(value, str):
            data[field] = sanitize_interview_text(value, company=company)
        elif isinstance(value, list):
            data[field] = [sanitize_interview_text(v, company=company) for v in value]
    if any(
        not data[k]
        for k in (
            "title",
            "symptom",
            "root_cause",
            "naive_fix",
            "why_naive_fails",
            "key_insight",
            "deep_structure",
            "accepted_fixes",
        )
    ) or any(not v for v in data["accepted_fixes"]):
        raise ValueError("증상·원인·조치·함정과 원리를 모두 확인해 주세요")
    for case in data["known_incident_cases"]:
        case["interview_text"] = sanitize_interview_text(case["interview_text"], company=company)
        case["answer_text"] = sanitize_interview_text(case["answer_text"], company=company)

    def safe(value):
        if isinstance(value, str):
            return sanitize_interview_text(value, company=company)
        if isinstance(value, list):
            return [safe(v) for v in value]
        if isinstance(value, dict):
            return {k: safe(v) for k, v in value.items()}
        return value

    data["feature"] = safe(data.get("feature"))
    return PublicIncident.model_validate(data)


def prepare_incident(
    output: IncidentInterviewOutput,
    *,
    interview_id: str,
    sub: str,
    source: str,
    company: str,
) -> tuple[PublicIncident | None, list[str], str]:
    evidence, _ = align_incident_evidence(output.evidence, source)
    missing = set(output.missing_fields)
    for field in FACT_LABELS:
        quotes = evidence.get(field, [])
        if _evidence_missing(field, quotes, source):
            missing.add(field)
    if not output.conditions.strip():
        missing.add("conditions")
    if missing or output.incident is None:
        fields = [f for f in FACT_LABELS if f in missing] or list(FACT_LABELS)
        question = sanitize_interview_text(output.question, company=company)
        return (
            None,
            fields,
            question or FOLLOW_UP_QUESTIONS[fields[0]],
        )
    # 출처·조직·검증 상태는 모델이 추측하거나 공개 사례에서 가져올 수 없다.
    data = output.incident.model_dump(mode="json")
    data.update(
        incident_id=f"pub:{sub}:interview-{interview_id.removeprefix('int-')}",
        sub=sub,
        org="[ORG_1]",
        url="",
        published="",
        source_lang="ko",
        verified=False,
        known_incident_cases=[],
    )
    data["symptom"] += f"\n발생 조건: {output.conditions}"
    if data.get("feature"):
        data["feature"]["reviewed"] = False
        data["templates"] = [TEMPLATE_FOR_SUB[sub]] if sub in TEMPLATE_FOR_SUB else []
    candidate = validate_incident(PublicIncident.model_validate(data), company=company)
    content = json.dumps({k: getattr(candidate, k) for k in CONTENT_FIELDS}, ensure_ascii=False)

    def numbers(text: str) -> set[str]:
        return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\[(?:ORG|PERSON)_\d+\]", "", text)))

    if numbers(content) - numbers(source):
        raise ValueError(
            "인터뷰에 근거가 없는 수치가 생성되었습니다. 답변을 보완해 다시 시도해 주세요"
        )
    return candidate, [], ""


def attach_interview_cases(incident: PublicIncident, state: dict[str, Any]) -> PublicIncident:
    """여러 사건이 아니라 한 사건의 정상 진술과 실패한 시도 한 건이다."""
    state.setdefault("incident_case_id", str(uuid.uuid4()))
    text = (
        f"관찰된 증상: {incident.symptom}\n확인한 원인과 근거: {incident.root_cause}\n조치와 결과: "
        + " / ".join(incident.accepted_fixes)
    )
    cases = [
        KnownIncidentCase(case_id=state["incident_case_id"], interview_text=text, is_trap=False)
    ]
    trap = state.get("trap_answers")
    if trap and not trap.get("unknown"):
        state.setdefault("trap_case_id", str(uuid.uuid4()))
        failed = f"처음 시도한 대응: {trap['attempted_fix']}\n관찰한 결과: {trap['observed_result']}\n실패한 이유: {trap['why_failed']}"
        cases.append(
            KnownIncidentCase(case_id=state["trap_case_id"], interview_text=failed, is_trap=True)
        )
    return incident.model_copy(update={"known_incident_cases": cases})
