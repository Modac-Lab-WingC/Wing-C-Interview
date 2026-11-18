"""인터뷰 사례 작성·근거 검사. 공개 사례를 복제하지 않는다."""

from __future__ import annotations

import json
import re
from typing import Any

from task_spec.interviews import sanitize_interview_text
from task_spec.llm.quotes import quote_in
from task_spec.schemas import PublicIncident
from task_spec.schemas.interview_incident import IncidentInterviewOutput

FACT_LABELS = {
    "symptom": "관찰된 증상",
    "root_cause": "확인된 원인과 근거",
    "accepted_fixes": "실제 조치와 결과",
    "naive_fix": "흔한 대응",
    "why_naive_fails": "흔한 대응이 실패하는 이유",
    "conditions": "발생 조건 (정확한 규모는 몰라도 됩니다)",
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


def reset_incident(state: dict[str, Any]) -> None:
    state.update(
        incident_draft=None,
        incident_confirmed=None,
        incident_confirmation=None,
        incident_source="known_problem",
        incident_messages=[],
        incident_provenance=[],
        incident_evidence={},
        incident_missing=[],
        spec=None,
        result_rubrics_confirmed=False,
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
    return PublicIncident.model_validate(data)


def prepare_incident(
    output: IncidentInterviewOutput,
    *,
    interview_id: str,
    sub: str,
    source: str,
    company: str,
) -> tuple[PublicIncident | None, list[str], str]:
    missing = set(output.missing_fields)
    for field in FACT_LABELS:
        quotes = output.evidence.get(field, [])
        if not quotes or any(
            q.strip() in ("미정", "아직 미정") or not quote_in(q, source) for q in quotes
        ):
            missing.add(field)
        if field in ("root_cause", "accepted_fixes") and any(
            re.search(r"모르|모름|미정|미상|불명|추정|가설|확인 전|확인되지", q) for q in quotes
        ):
            missing.add(field)
    if not output.conditions.strip():
        missing.add("conditions")
    if missing or output.incident is None:
        fields = [f for f in FACT_LABELS if f in missing] or list(FACT_LABELS)
        question = sanitize_interview_text(output.question, company=company)
        return (
            None,
            fields,
            question or f"{FACT_LABELS[fields[0]]}을 알려주세요. 모르면 모른다고 답해 주세요.",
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
    )
    data["symptom"] += f"\n발생 조건: {output.conditions}"
    candidate = validate_incident(PublicIncident.model_validate(data), company=company)
    content = json.dumps({k: getattr(candidate, k) for k in CONTENT_FIELDS}, ensure_ascii=False)

    def numbers(text: str) -> set[str]:
        return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\[(?:ORG|PERSON)_\d+\]", "", text)))

    if numbers(content) - numbers(source):
        raise ValueError(
            "인터뷰에 근거가 없는 수치가 생성되었습니다. 답변을 보완해 다시 시도해 주세요"
        )
    return candidate, [], ""
