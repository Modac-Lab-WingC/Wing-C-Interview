"""확인된 사례·기준 답안을 기존 코딩 과제 생성기의 재료로 옮긴다."""

from __future__ import annotations

import json

from task_spec.llm import LLMClient
from task_spec.prompting import PromptRegistry, assemble
from task_spec.schemas import FeatureSeed, Provenance, PublicIncident
from task_spec.schemas.interview_incident import InterviewFeatureSeedInput
from task_spec.spec.incidents import incident_block
from task_spec.starter.templates import TEMPLATE_FOR_SUB, Template, load_template

CODING_TEMPLATES = [
    {"template_id": "backend/java-spring-boot3-jpa", "label": "Java · Spring Boot API"},
    {"template_id": "frontend/react-vite-ts", "label": "TypeScript · React 화면"},
    {"template_id": "data/python-duckdb", "label": "Python · 데이터 처리"},
]


def coding_template(sub: str, selected: str | None) -> Template:
    template_id = selected or TEMPLATE_FOR_SUB.get(sub)
    if template_id is None or template_id not in {item["template_id"] for item in CODING_TEMPLATES}:
        raise ValueError("이 공고의 코딩 환경을 먼저 선택해 주세요")
    return load_template(template_id)


async def prepare_coding_incident(
    incident: PublicIncident,
    template: Template,
    *,
    llm: LLMClient,
    prompts: PromptRegistry,
    ontology_version: str,
) -> tuple[PublicIncident, list[Provenance]]:
    if not incident.known_incident_cases and incident.feature is not None:
        supported = incident.templates or [TEMPLATE_FOR_SUB.get(incident.sub, "")]
        if template.manifest.template_id not in supported:
            raise ValueError("준비된 사례의 코딩 환경과 선택한 환경이 다릅니다")
        return incident, []
    if incident.known_incident_cases and any(
        not case.answer_text.strip() for case in incident.known_incident_cases
    ):
        raise ValueError("인터뷰 사례와 확인된 기준 답안이 필요합니다")
    manifest = template.manifest
    result = await llm.call(
        assemble(
            prompts.get("interview_feature_seed"),
            InterviewFeatureSeedInput(
                interview=incident_block(incident),
                template_json=json.dumps(
                    {
                        "template_id": manifest.template_id,
                        "interfaces": manifest.interfaces,
                        "contract_guide": manifest.contract_guide,
                        "stack": manifest.stack.model_dump() if manifest.stack else None,
                        "failure_reasons": [r.model_dump() for r in manifest.failure_reasons],
                        "harness_params": [p.model_dump() for p in manifest.harness_params],
                    },
                    ensure_ascii=False,
                ),
            ),
            ontology_version=ontology_version,
        ),
        FeatureSeed,
    )
    seed = result.parsed
    if not set(seed.reasons) <= {r.code for r in manifest.failure_reasons}:
        raise ValueError("선택한 코딩 환경에서 검증할 수 없는 실패 조건입니다")
    if seed.harness is None or not set(seed.harness) <= {p.name for p in manifest.harness_params}:
        raise ValueError("검증에 필요한 실행 조건을 코딩 환경과 맞춰 주세요")
    seed = seed.model_copy(update={"reviewed": False, "starter": None, "task_shape": "code"})
    return incident.model_copy(update={"feature": seed, "templates": [manifest.template_id]}), [
        result.provenance
    ]
