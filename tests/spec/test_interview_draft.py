"""담당자 확인 답안은 인터뷰 전용 생성 프롬프트에 전달한다."""

from pathlib import Path
from uuid import uuid4

import pytest

from task_spec.llm import Completion, FakeBackend, LLMClient
from task_spec.prompting import PromptRegistry
from task_spec.schemas.interview_case import KnownIncidentCase
from task_spec.spec.draft import draft_task
from tests.api.test_interview_incident import answer_output, case
from tests.spec.test_artifacts import _v3
from tests.spec.test_draft import _ctx


async def test_interview_generation_selects_prompt_and_receives_confirmed_answer(monkeypatch):
    ctx = _ctx()
    record = KnownIncidentCase(
        case_id=str(uuid4()),
        interview_text="인터뷰 근거",
        answer_text=answer_output().answer_text,
        is_trap=False,
    )
    ctx.incident = case().model_copy(update={"known_incident_cases": [record]})
    backend = FakeBackend().push(Completion(_v3().model_dump_json()))
    messages = []
    original = backend.complete

    async def capture(model, prompt_messages, params):
        messages.extend(prompt_messages)
        return await original(model, prompt_messages, params)

    monkeypatch.setattr(backend, "complete", capture)
    result = await draft_task(
        ctx,
        llm=LLMClient({"opencode": backend}),
        prompts=PromptRegistry(Path("prompts")),
        checker=lambda *_: [],
    )
    assert result.output is not None
    assert result.provenance[0].prompt == "draft_interview_task@1"
    assert record.answer_text in messages[-1].content
    ctx.incident = ctx.incident.model_copy(
        update={"known_incident_cases": [record.model_copy(update={"answer_text": ""})]}
    )
    with pytest.raises(ValueError, match="기준 답안"):
        await draft_task(
            ctx, llm=LLMClient({"opencode": backend}), prompts=PromptRegistry(Path("prompts"))
        )
    assert len(backend.calls) == 1
