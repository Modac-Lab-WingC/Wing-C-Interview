"""성공 조건 인터뷰 → 담당자가 확인할 기준 답안."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from task_spec.schemas.base import Schema

SuccessField = Literal[
    "reproduction", "expected_result", "invariants", "verification", "alternatives"
]


class InterviewAnswerInput(Schema):
    incident_json: str
    success_json: str
    trap_json: str


class InterviewAnswerGroundedInput(InterviewAnswerInput):
    sources_json: str


class InterviewAnswerOutput(Schema):
    answer_text: str = Field(default="", max_length=12000)
    trap_answer_text: str = Field(default="", max_length=12000)
    evidence: list[str] = Field(default_factory=list)
    missing_fields: list[SuccessField] = Field(default_factory=list)
    question: str = Field(default="", max_length=1000)
    questions: list[str] = Field(default_factory=list, max_length=4)


AnswerCheckStatus = Literal["pass", "fail", "needs_information"]
AnswerCheckTopic = Literal[
    "grounding",
    "causality",
    "correct_solution",
    "alternatives",
    "trap_discrimination",
    "verification",
]


class AnswerClaimCheck(Schema):
    text: str = Field(min_length=1, max_length=3000)
    is_trap: bool
    status: AnswerCheckStatus
    evidence: list[str] = Field(default_factory=list, max_length=6)
    reason: str = Field(min_length=1, max_length=1500)
    source_ids: list[str] = Field(default_factory=list, max_length=6)


class AnswerRuleCheck(Schema):
    topic: AnswerCheckTopic
    status: AnswerCheckStatus
    reason: str = Field(min_length=1, max_length=1500)


class AnswerProbeResult(Schema):
    probe_id: str
    verdict: Literal["accept", "reject", "needs_information"]
    reason: str = Field(min_length=1, max_length=1500)


class InterviewAnswerCheckInput(Schema):
    sources_json: str
    incident_json: str
    probes_json: str


class InterviewAnswerCheckOutput(Schema):
    claims: list[AnswerClaimCheck] = Field(min_length=1, max_length=24)
    checks: list[AnswerRuleCheck] = Field(min_length=6, max_length=6)
    probes: list[AnswerProbeResult] = Field(min_length=1, max_length=2)
    questions: list[str] = Field(default_factory=list, max_length=4)


class AnswerValidationRecord(InterviewAnswerCheckOutput):
    incident_sha256: str
    sources_sha256: str
    passed: bool
    issues: list[str] = Field(default_factory=list)
    provenance: dict
    sources: list[dict[str, str]]


class InterviewAnswerGroundedOutput(InterviewAnswerOutput):
    source_ids: list[str] = Field(default_factory=list, max_length=12)


class TargetedAnswerDraftInput(Schema):
    question: str
    hidden_condition: str
    task_json: str


class TargetedAnswerDraftOutput(Schema):
    answer: str = Field(min_length=1, max_length=4000)
