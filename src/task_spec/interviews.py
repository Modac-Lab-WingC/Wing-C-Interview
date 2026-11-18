"""채용담당자 인터뷰 계약과 입력 경계 검사."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_validator

from task_spec.schemas.base import Schema
from task_spec.schemas.domain import TaskItem
from task_spec.schemas.incident import PublicIncident
from task_spec.schemas.provenance import Provenance


class JDDraftInput(Schema):
    company: str
    title: str
    hiring_purpose: str
    responsibilities: str
    requirements: str


class JDDraftOutput(Schema):
    team_intro: str = Field(min_length=1)
    duties: list[str] = Field(min_length=1)
    required: list[str] = Field(min_length=1)
    preferred: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


def render_jd(draft: JDDraftOutput) -> str:
    sections = [
        ("팀 소개", [draft.team_intro]),
        ("담당업무", draft.duties),
        ("자격요건", draft.required),
        ("우대사항", draft.preferred or ["미정"]),
    ]
    return "\n\n".join(
        f"## {title}\n" + "\n".join(f"- {line}" for line in lines) for title, lines in sections
    )


def jd_warnings(text: str, facts: list[str]) -> list[str]:
    warnings = []
    if not all(header in text for header in ("담당업무", "자격요건", "우대사항")):
        warnings.append("담당업무·자격요건·우대사항 절을 확인해 주세요")
    if re.search(r"(?:RoleScorecard|Rubric|ESCO|NCS|O[1-9]\d*)\b", text):
        warnings.append("내부 평가·분류 ID가 공고에 들어 있습니다")
    source_numbers = set(re.findall(r"\d+(?:\.\d+)?\s*(?:년|명|%|개|억|만)", " ".join(facts)))
    invented = set(re.findall(r"\d+(?:\.\d+)?\s*(?:년|명|%|개|억|만)", text)) - source_numbers
    if invented:
        warnings.append("인터뷰에 근거가 없는 수치·경력 조건이 있습니다")
    source = " ".join(facts)
    technical_terms = set(
        re.findall(
            r"(?<![A-Za-z0-9])(?:Python|Java|JavaScript|TypeScript|SQL|Spring|FastAPI|Next\.js|PostgreSQL|MySQL|Spark)(?![A-Za-z0-9])",
            source,
            re.I,
        )
    )
    if any(
        not re.search(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", text, re.I)
        for term in technical_terms
    ):
        warnings.append("인터뷰에서 확인한 기술 조건이 공고에서 빠졌습니다")
    requirements = facts[-1] if facts else ""
    preferred_unset = re.search(
        r"우대\s*(?:조건|사항|역량)?\s*(?:은|는|[:：])?\s*(?:미정|없음)", requirements
    )
    if "우대" in requirements and not preferred_unset and re.search(r"## 우대사항\n- 미정", text):
        warnings.append("확인한 우대 조건이 공고에서 빠졌습니다")
    if re.search(r"[\u2026\u22ef]|(?:[.\uff0e][ \t]*){3,}", text):
        warnings.append("공고 문장을 말줄임표 없이 끝까지 작성해 주세요")
    return warnings


_TAGS = {
    "개요": "overview",
    "기능 명세": "functional_spec",
    "데이터 모델": "data_model",
    "알려진 문제": "known_problem",
}
_SECRET = re.compile(
    r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api[_-]?key|password|secret|token)\s*[:=]\s*\S+|sk-[A-Za-z0-9_-]{16,})"
)
_PII = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|(?:01[016789])[- ]?\d{3,4}[- ]?\d{4}"
)
_NAMED = re.compile(r"(?m)^(회사명|고객사|담당자|실명)\s*[:：]\s*(.+)$")


def _tokenize_names(text: str) -> str:
    counts = {
        kind: max((int(n) for n in re.findall(rf"\[{kind}_(\d+)\]", text)), default=0)
        for kind in ("ORG", "PERSON")
    }
    names: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        kind = "PERSON" if match.group(1) in {"담당자", "실명"} else "ORG"
        original = match.group(2).strip()
        if re.fullmatch(r"\[(?:ORG|PERSON)_\d+\]", original):
            return match.group()
        if original not in names:
            counts[kind] += 1
            names[original] = f"[{kind}_{counts[kind]}]"
        return f"{match.group(1)}: {names[original]}"

    tokenized = _NAMED.sub(replace, text)
    for original in sorted(names, key=len, reverse=True):
        tokenized = tokenized.replace(original, names[original])
    return tokenized


def sanitize_interview_text(text: str, *, company: str = "") -> str:
    if len(text) > 60_000 or _SECRET.search(text) or _PII.search(text):
        raise ValueError("입력에 비밀 값·연락처가 있거나 길이가 초과했습니다")
    if company:
        text = text.replace(company, "[ORG_1]")
    return _tokenize_names(text).strip()


class ProjectTags(Schema):
    overview: str = ""
    functional_spec: str = ""
    data_model: str = ""
    known_problem: str = ""


class KnownProblem(Schema):
    symptom: str = Field(min_length=1)
    cause: str = Field(min_length=1)
    fix: str = Field(min_length=1)
    naive_answer: str = Field(min_length=1)


def parse_known_problem(text: str) -> KnownProblem:
    labels = {
        "증상": "symptom",
        "원인": "cause",
        "조치": "fix",
        "해결": "fix",
        "흔한 오답": "naive_answer",
    }
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\s*(?:-\s*)?(증상|원인|조치|해결|흔한 오답)\s*[:：]\s*(.+)$", line)
        if match:
            key = labels[match.group(1)]
            if key in values:
                raise ValueError("한 번에 사례 한 건만 입력해 주세요")
            values[key] = match.group(2).strip()
    if set(values) != set(labels.values()):
        raise ValueError("[알려진 문제]에는 증상:, 원인:, 해결:, 흔한 오답: 네 줄이 필요합니다")
    return KnownProblem.model_validate(values)


def parse_project(text: str) -> ProjectTags:
    if not text.strip():
        return ProjectTags()
    if len(text) > 20_000:
        raise ValueError("프로젝트 설명의 길이가 초과했습니다")
    parts = re.split(r"(?m)^\s*\[([^\]\n]+)\]\s*$", sanitize_interview_text(text))
    if len(parts) < 3:
        return ProjectTags(overview=parts[0].strip())
    if parts[0].strip():
        raise ValueError("태그 앞의 설명은 [개요] 안에 넣어 주세요")
    values: dict[str, str] = {}
    for tag, content in zip(parts[1::2], parts[2::2], strict=True):
        key = _TAGS.get(tag.strip())
        if key is None or key in values:
            raise ValueError("허용되지 않거나 중복된 프로젝트 태그가 있습니다")
        values[key] = content.strip()
    return ProjectTags.model_validate(values)


class GeneralQuestion(Schema):
    question: str
    artifact_ids: list[str] = Field(min_length=1)
    response_rule: str = (
        "관련 자료를 요청해 직접 판단하도록 안내합니다. 원인이나 정답은 알려주지 않습니다."
    )


class TargetedQuestion(Schema):
    question_id: str
    question: str
    hidden_condition: str
    answer: str | None = None


class ResultCriterion(Schema):
    criterion_id: str = Field(min_length=1)
    expected_result: str = Field(min_length=1)
    evidence: list[str] = Field(min_length=1)
    partial_credit: str = Field(min_length=1)
    full_credit: str = Field(min_length=1)
    max_points: int = Field(ge=1, le=100)


class ResultRubric(Schema):
    task_id: str = Field(min_length=1)
    criteria: list[ResultCriterion] = Field(min_length=1)

    @model_validator(mode="after")
    def valid_scores(self) -> ResultRubric:
        if sum(c.max_points for c in self.criteria) != 100:
            raise ValueError("결과 평가 항목의 배점 합계는 과제별로 100점이어야 합니다")
        if len({c.criterion_id for c in self.criteria}) != len(self.criteria):
            raise ValueError("결과 평가 항목 ID가 중복되었습니다")
        return self


class ResultRubricDraftInput(Schema):
    tasks_json: str = Field(min_length=1)


class ResultRubricDraftOutput(Schema):
    result_rubrics: list[ResultRubric] = Field(min_length=1)


class TeamContext(Schema):
    expected_outcome_90_days: str | None = None
    decision_situation: str | None = None


_POSTING_TEAM_LABELS = {
    "expected_outcome_90_days": re.compile(
        r"(?:입사\s*후\s*)?(?:첫\s*)?(?:90\s*일|3\s*개월)\s*(?:이?내\s*)?"
        r"(?:기대\s*)?(?:성과|목표|산출물)"
    ),
    "decision_situation": re.compile(
        r"(?:실제\s*)?(?:판단(?:이\s*갈린)?\s*상황|의사결정\s*사례)\s*(?:과|및|·)\s*(?:판단\s*)?기준"
    ),
}
_POSTING_OUTCOME = re.compile(
    r"^입사\s*후\s*(?:첫\s*)?(?:90\s*일|3\s*개월)\s*(?:안에|이?내(?:에)?|동안)\s+(\S.*)$"
)
_EMPLOYMENT_CONDITION = re.compile(r"^(?:수습|시용|급여|처우|계약\s*기간|평가\s*후|미정|없음)")


def posting_team_context(jd_text: str) -> TeamContext:
    """공고에 명시된 성과와 판단 기준을 팀 맥락으로 사용한다."""
    values = {}
    for line in jd_text.splitlines():
        line = line.lstrip("-•# ")
        label, separator, answer = line.replace("：", ":", 1).partition(":")
        answer = answer.strip()
        if separator and answer and answer not in {"미정", "아직 미정", "없음"}:
            for field, pattern in _POSTING_TEAM_LABELS.items():
                if pattern.fullmatch(label.strip()):
                    values.setdefault(field, answer)
        outcome = _POSTING_OUTCOME.fullmatch(line) if not separator else None
        if outcome and not _EMPLOYMENT_CONDITION.match(outcome[1]):
            values.setdefault("expected_outcome_90_days", outcome[1])
    return TeamContext(**values)


def validate_result_rubrics(tasks: list[TaskItem], rubrics: list[ResultRubric]) -> None:
    ids = [task.task_id for task in tasks]
    if len(rubrics) != len(ids) or {r.task_id for r in rubrics} != set(ids):
        raise ValueError("공통 과제와 모든 확장 슬롯의 결과 루브릭이 각각 필요합니다")
    for task in tasks:
        rubric = next(r for r in rubrics if r.task_id == task.task_id)
        artifact_ids = {a.artifact_id for a in task.artifacts}
        cited_ids = {
            artifact_id
            for criterion in rubric.criteria
            for evidence in criterion.evidence
            for artifact_id in re.findall(r"(?<![A-Za-z0-9_])a\d{1,2}(?![A-Za-z0-9_])", evidence)
        }
        if not cited_ids <= artifact_ids:
            raise ValueError(f"{task.task_id} 결과 루브릭에 없는 자료 ID가 인용되었습니다")


class InterviewSpec(Schema):
    posting_id: str
    ontology_version: str
    competency_ids: list[str] = Field(min_length=2, max_length=3)
    project: ProjectTags
    incident_source: Literal["public_fixed", "known_problem"]
    incident: PublicIncident | None = None  # 기존 승인 판본도 읽을 수 있게 선택 필드
    incident_confirmation: dict[str, str | int] | None = None
    incident_provenance: list[dict] = Field(default_factory=list)
    team_context: TeamContext | None = None
    common_task: TaskItem
    common_task_provenance: list[Provenance] = Field(default_factory=list)
    extension_slots: list[TaskItem] = Field(default_factory=list)
    general_questions: list[GeneralQuestion]
    targeted_questions: list[TargetedQuestion]
    hidden_requirements: list[str] = Field(default_factory=list)
    evaluation_intent: list[str]
    evaluation_criteria: list[str] = Field(default_factory=list)
    result_rubrics: list[ResultRubric] = Field(default_factory=list)
    result_rubric_provenance: Provenance | None = None
    review_flags: list[str] = Field(default_factory=list)


def questions_for(task: TaskItem) -> tuple[list[GeneralQuestion], list[TargetedQuestion]]:
    artifacts = task.artifacts
    if not artifacts:
        return [], []
    keys = [a for a in artifacts if a.role == "key"]
    others = [a for a in artifacts if a.role != "key"]
    groups = [[*(keys[i : i + 1] or keys[:1]), *others[i * 2 : i * 2 + 2]] for i in range(2)]
    general = [
        GeneralQuestion(question=q, artifact_ids=[a.artifact_id for a in group])
        for q, group in zip(
            ("원인을 어떻게 찾나요?", "어떤 자료를 먼저 봐야 하나요?"), groups, strict=True
        )
        if group
    ]
    hidden = [o.value for o in task.observables if o.kind == "first_mention_of"]
    if not hidden:
        hidden = [t.description for t in task.traps[:1]]
    targeted = [
        TargetedQuestion(
            question_id=f"q{i}",
            question=f"{condition}에 대해 지원자가 직접 묻는다면 어떤 범위까지 알려주어야 하나요?",
            hidden_condition=condition,
        )
        for i, condition in enumerate(hidden, 1)
    ]
    return general, targeted
