"""사례 인터뷰의 구조화 입출력. 내려받는 사례 자체는 PublicIncident 그대로다."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from task_spec.schemas.base import Schema
from task_spec.schemas.incident import PublicIncident

IncidentFact = Literal[
    "symptom", "root_cause", "accepted_fixes", "naive_fix", "why_naive_fails", "conditions"
]


class IncidentInterviewInput(Schema):
    sub: str
    context_json: str
    conversation_json: str


class InterviewFeatureSeedInput(Schema):
    interview: str
    template_json: str


class IncidentInterviewOutput(Schema):
    incident: PublicIncident | None = None
    conditions: str = ""
    evidence: dict[IncidentFact, list[str]] = Field(default_factory=dict)
    missing_fields: list[IncidentFact] = Field(default_factory=list)
    question: str = Field(default="", max_length=1000)
