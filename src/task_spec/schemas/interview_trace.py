"""사례 원문을 바꾸지 않고 보관하는 성공 조건·검사 연결 초안."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from task_spec.schemas.base import Schema


class SuccessTraceInput(Schema):
    success_units_json: str
    acceptance_json: str


class SuccessConditionLink(Schema):
    unit_id: str
    text: str = Field(min_length=1, max_length=3000)
    acceptance_ids: list[str] = Field(default_factory=list, max_length=12)
    coverage: Literal["full", "partial", "unmapped"]
    reason: str = Field(min_length=1, max_length=1500)


class SuccessTraceOutput(Schema):
    conditions: list[SuccessConditionLink] = Field(min_length=1, max_length=64)
