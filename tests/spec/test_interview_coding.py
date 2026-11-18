from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from task_spec.builder.steps import RealSteps
from task_spec.interview_coding import coding_template, prepare_coding_incident
from task_spec.llm import Completion, FakeBackend, LLMClient
from task_spec.prompting import PromptRegistry
from task_spec.schemas.interview_case import KnownIncidentCase
from task_spec.spec.feature import seed_block
from task_spec.spec.incidents import load_incidents
from tests.spec.test_feature import _skeleton


async def test_confirmed_interview_answers_reach_seed_and_feature_prompt(monkeypatch):
    incident = load_incidents(Path("incidents/public_v1"))["sw.backend"]
    record = KnownIncidentCase(
        case_id=str(uuid4()),
        interview_text="확인한 인터뷰 근거",
        answer_text="실패한 요청은 완료로 표시하지 않고 재시도해 복구한다",
        is_trap=False,
    )
    incident = incident.model_copy(update={"known_incident_cases": [record]})
    seed = incident.feature.model_copy(update={"harness": [], "reviewed": True})
    backend = FakeBackend().push(Completion(seed.model_dump_json()))
    messages = []
    original = backend.complete

    async def capture(model, prompt_messages, params):
        messages.extend(prompt_messages)
        return await original(model, prompt_messages, params)

    monkeypatch.setattr(backend, "complete", capture)
    result, provenance = await prepare_coding_incident(
        incident,
        coding_template("sw.backend", None),
        llm=LLMClient({"opencode": backend}),
        prompts=PromptRegistry(Path("prompts")),
        ontology_version="fake",
    )
    assert record.interview_text in messages[-1].content
    assert record.answer_text in messages[-1].content
    assert '"interfaces": ["http"]' in messages[-1].content
    assert '"contract_guide":' in messages[-1].content
    assert record.answer_text in seed_block(result)
    assert result.known_incident_cases == incident.known_incident_cases
    assert not result.feature.reviewed and result.feature.starter is None
    assert provenance[0].prompt == "interview_feature_seed@1"


def test_unknown_role_requires_an_explicit_supported_coding_environment():
    with pytest.raises(ValueError, match="코딩 환경"):
        coding_template("ai.llm", None)
    assert (
        coding_template("ai.llm", "backend/java-spring-boot3-jpa").manifest.template_id
        == "backend/java-spring-boot3-jpa"
    )
    with pytest.raises(ValueError):
        coding_template("ai.llm", "../../secrets")


async def test_prepared_case_keeps_its_supported_coding_environment():
    incident = load_incidents(Path("incidents/public_v1"))["sw.backend"]
    kwargs = dict(
        llm=LLMClient({}), prompts=PromptRegistry(Path("prompts")), ontology_version="fake"
    )
    result, provenance = await prepare_coding_incident(
        incident, coding_template("sw.backend", None), **kwargs
    )
    assert result == incident and not provenance
    with pytest.raises(ValueError, match="코딩 환경"):
        await prepare_coding_incident(incident, coding_template("sw.frontend", None), **kwargs)


async def test_builder_uses_embedded_interview_seed_without_public_incident(tmp_path, monkeypatch):
    from task_spec.builder import steps

    incident = load_incidents(Path("incidents/public_v1"))["sw.backend"]
    template = coding_template("ai.llm", "backend/java-spring-boot3-jpa")
    task = _skeleton().model_copy(
        update={
            "source_incident": "pub:ai.llm:interview-only",
            "template_id": template.manifest.template_id,
            "feature_seed": incident.feature,
        }
    )
    seen = {}

    async def plan(task, template, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(
            ok=True, contract=object(), hidden_plan=object(), provenance=[], flags=[]
        )

    monkeypatch.setattr(steps, "plan_contract", plan)
    real = RealSteps(LLMClient({}), PromptRegistry(Path("prompts")), tmp_path, tmp_path)
    result = await real.contract(
        SimpleNamespace(
            task=task,
            label=SimpleNamespace(posting_id="fake"),
            build=SimpleNamespace(ontology_version="fake"),
        )
    )
    assert seen["seed"] == task.feature_seed
    assert result.seed == task.feature_seed
    assert result.template == template
