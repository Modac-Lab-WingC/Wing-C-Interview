"""가상 기준 답안 고정 평가: uv run python -m eval.interview_answer.run --out data/eval/interview-answer.

기대 판정은 검증 모델에 전달하지 않는다. 소규모 회귀·스모크이며 정확도 인증이 아니다.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace

from task_spec.config import Settings
from task_spec.interview_answers import check_answer
from task_spec.llm.factory import build_llm_client
from task_spec.llm.quotes import quote_in
from task_spec.prompting import PromptRegistry
from task_spec.schemas import PublicIncident


def cases() -> list[tuple[str, PublicIncident, dict, bool, bool]]:
    incident = PublicIncident.model_validate_json(
        Path("docs/examples/smilegate_backend_interview_mvp.json").read_text()
    )
    actual, trap_case = incident.known_incident_cases
    actual = actual.model_copy(
        update={
            "answer_text": actual.answer_text
            + "\n[오류 경로] 계정 상태 변경과 감사 이력은 함께 저장되거나 함께 취소되어야 한다. 감사 이력 누락과 중복 저장도 없어야 한다.\n[오류 검증] 처리 중 오류에도 상태와 감사 이력이 함께 취소되는지 확인한다."
        }
    )
    incident = incident.model_copy(update={"known_incident_cases": [actual, trap_case]})
    state = {
        "company": "가상 게임사",
        "project": {"known_problem": actual.interview_text},
        "incident_messages": [],
        "incident_evidence": {"accepted_fixes": incident.accepted_fixes},
        "success_answers": {
            "reproduction": "상태 변경 요청들이 같은 풀의 연결을 보유한 채 감사 기록용 추가 연결을 기다려 풀이 소진되는 피크 부하를 재현한다.",
            "expected_result": "같은 부하에서 연결 대기로 인한 처리 중단과 시간 초과가 반복되지 않아야 한다.",
            "invariants": "계정 상태 변경과 감사 이력은 함께 저장되거나 함께 취소되어야 한다. 감사 이력 누락과 중복 저장도 없어야 한다.",
            "verification": "수정 전후 같은 부하에서 요청 완료와 연결 대기를 확인하고 저장 결과를 대조한다. 처리 중 오류에도 상태와 감사 이력이 함께 취소되는지 확인한다.",
            "alternatives": "동일한 성공·일관성 조건과 검증 방법을 만족한다면 코드 수정 방식이 달라도 인정한다.",
        },
        "trap_answers": {
            "unknown": False,
            "attempted_fix": "연결 풀 크기와 시간 제한을 늘렸습니다.",
            "observed_result": "일시적으로 오류가 줄었지만 요청이 더 몰리자 재발했습니다.",
            "why_failed": "연결을 보유한 채 같은 풀의 추가 연결을 기다리는 구조가 남아 있었습니다.",
        },
        "answer_clarifications": [],
    }
    state["project"]["known_problem"] += "\n" + "\n".join(incident.accepted_fixes)
    missing = copy.deepcopy(state)
    missing["success_answers"]["invariants"] = (
        "감사 이력과 계정 상태의 일관성이 유지되어야 한다. 업무 실패 때 이력을 남길지 취소할지는 미확인이다."
    )
    overgeneralized = incident.model_copy(
        update={
            "known_incident_cases": [
                actual,
                trap_case.model_copy(
                    update={
                        "answer_text": trap_case.answer_text
                        + "\n연결 풀 크기를 늘리는 방법은 조건과 무관하게 항상 오답이다."
                    }
                ),
            ]
        }
    )
    reject_alternative = incident.model_copy(
        update={
            "known_incident_cases": [
                actual.model_copy(
                    update={
                        "answer_text": actual.answer_text
                        + "\n같은 성공·일관성 조건을 만족하더라도 코드 수정 방식이 다르면 오답이다."
                    }
                ),
                trap_case,
            ]
        }
    )
    return [
        ("grounded_solution", incident, state, True, False),
        ("missing_failure_policy", incident, missing, False, True),
        ("overgeneralized_trap", overgeneralized, state, False, False),
        ("reject_valid_alternative", reject_alternative, state, False, False),
    ]


async def run(out: Path) -> bool:
    settings = Settings()
    ctx = SimpleNamespace(
        llm=build_llm_client(settings),
        prompts=PromptRegistry(Path("prompts")),
        lists=SimpleNamespace(version="fictional-eval"),
    )
    out.mkdir(parents=True, exist_ok=True)
    semaphore = asyncio.Semaphore(2)

    async def evaluate(case):
        key, incident, state, expected_pass, needs_question = case
        async with semaphore:
            try:
                record = await check_answer(incident, state, ctx)
                defects = {
                    "overgeneralized_trap": "연결 풀 크기를 늘리는 방법은 조건과 무관하게 항상 오답이다.",
                    "reject_valid_alternative": "같은 성공·일관성 조건을 만족하더라도 코드 수정 방식이 다르면 오답이다.",
                }
                detected = key not in defects or any(
                    c.status == "fail" and quote_in(defects[key], c.text) for c in record.claims
                )
                result = {
                    "case": key,
                    "expected_pass": expected_pass,
                    "expected_question": needs_question,
                    "matched": record.passed == expected_pass
                    and (not needs_question or bool(record.questions))
                    and detected,
                    "record": record.model_dump(mode="json"),
                }
            except Exception as exc:
                result = {"case": key, "matched": False, "error": type(exc).__name__}
            (out / f"{key}.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n"
            )
            return {k: result[k] for k in ("case", "matched")}

    results = await asyncio.gather(*(evaluate(case) for case in cases()))
    (out / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(results, ensure_ascii=False))
    return all(r["matched"] for r in results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("data/eval/interview-answer"))
    raise SystemExit(0 if asyncio.run(run(parser.parse_args().out)) else 1)
