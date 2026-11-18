"""실제 모델 비교. uv run python -m eval.interview_dialogue.run --split dev --out data/eval/dialogue.

고정된 가상 입력만 사용한다. 결과는 소규모 회귀 근거이며 정확도 인증이 아니다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
from pathlib import Path

from task_spec.config import Settings
from task_spec.interview_incidents import prepare_incident
from task_spec.interview_stream import QuestionStream
from task_spec.interviews import sanitize_interview_text
from task_spec.llm.factory import build_llm_client
from task_spec.prompting import PromptRegistry, assemble
from task_spec.schemas.interview_incident import IncidentInterviewInput, IncidentInterviewOutput


def cases(split: str) -> list[dict]:
    if split == "test_v3":
        return [
            {
                "id": "new_document_batch",
                "answers": [
                    "도면 문서를 여러 개 올린 다음 완료라고 표시돼도 문서 안의 문구로 검색하면 아무 결과가 없었습니다. 이전에 올린 문서는 정상 검색됐고 업로드가 몰린 날에만 확인했습니다. 원인은 아직 조사 중이며 문서별 작업 기록은 남아 있습니다."
                ],
                "known": ["symptom", "conditions"],
                "anchor": "문서|검색|완료|작업|기록",
                "unknown": True,
            },
            {
                "id": "new_notification",
                "answers": [
                    "배송 알림 발송을 다시 시도하면 같은 수신자에게 같은 알림이 두 번 도착했습니다. 응답을 받지 못해 다시 보낸 경우에만 확인했습니다.",
                    "발송 기록에서 동일한 발송 식별자를 다시 처리하는 것을 코드와 함께 확인했습니다. 아직 조치를 적용하지는 않았습니다.",
                ],
                "known": ["symptom", "conditions", "root_cause"],
                "anchor": "알림|발송|식별|다시|처리",
            },
        ]
    if split == "dev":
        return [
            {
                "id": "rag_symptom",
                "answers": [
                    "PDF 업로드는 완료로 표시되는데 문서의 고유 문장은 검색되지 않았습니다. 여러 문서를 동시에 올리면 자주 생겼고 기존 문서는 정상 검색됐습니다. 정확한 비율은 확인하지 못했습니다."
                ],
                "known": ["symptom", "conditions"],
                "anchor": "문서|검색|완료|업로드",
            },
            {
                "id": "rag_followup",
                "answers": [
                    "PDF 업로드 뒤 완료로 표시돼도 검색되지 않았습니다. 여러 문서를 동시에 올릴 때 생깁니다.",
                    "문서 ID로 작업 기록을 연결했습니다. 텍스트 추출 직후 완료로 바꾸고 검색 색인 저장은 그 뒤에 실행하는 코드를 확인했습니다. 색인 저장이 실패해도 완료 상태가 유지됐습니다.",
                ],
                "known": ["symptom", "conditions", "root_cause"],
                "anchor": "문서|검색|완료|색인",
            },
            {
                "id": "unknown_cause",
                "answers": [
                    "같은 결제 요청을 응답 유실 뒤 재시도하면 주문 두 건이 저장됐습니다. 정확한 원인과 조치는 아직 모릅니다. 요청 기록은 확인할 수 있습니다."
                ],
                "known": ["symptom", "conditions"],
                "anchor": "결제|주문|요청|재시도",
                "unknown": True,
            },
        ]
    return [
        {
            "id": "index_partial",
            "answers": [
                "문서를 묶어서 올릴 때 처리 완료로 나와도 그 문장으로 검색하면 결과가 비어 있었습니다. 일부는 나중에 검색됐고 일부는 다음 날까지 없었습니다.",
                "한 개씩 올릴 때도 생기는지는 모릅니다. 동시에 여러 문서를 올릴 때 생긴 것은 확인했습니다. 완료 표시와 색인 저장 시각을 비교한 작업 기록이 있습니다.",
            ],
            "known": ["symptom", "conditions"],
            "anchor": "문서|검색|완료|색인|기록",
        },
        {
            "id": "price_cache",
            "answers": [
                "상품 할인 가격을 바꾼 직후 일부 화면에는 예전 가격이 남았습니다. 같은 시간에 다른 화면에서는 변경 가격이 보였습니다. 캐시를 쓰는 조회 경로에서만 발생하는 것을 요청 기록으로 확인했고, 원인은 아직 확인 중입니다."
            ],
            "known": ["symptom", "conditions"],
            "anchor": "가격|할인|캐시|조회|화면",
            "unknown": True,
        },
        {
            "id": "confirmed_duplicate",
            "answers": [
                "응답이 유실돼 같은 주문 요청을 다시 보낼 때 중복 주문이 저장됐습니다. 서버 코드에서 같은 요청 식별자를 다시 처리하는 것을 확인했습니다. 식별자에 고유 제약을 두고 이미 처리한 요청에는 기존 결과를 돌려주자 재시도해도 주문이 하나만 저장됐습니다. 처음에는 재시도를 금지했지만 일시적 통신 실패 때 주문을 복구할 수 없었습니다."
            ],
            "known": [
                "symptom",
                "conditions",
                "root_cause",
                "accepted_fixes",
                "naive_fix",
                "why_naive_fails",
            ],
            "complete": True,
        },
    ]


async def run(args) -> bool:
    settings = Settings(_env_file=args.env_file)
    llm, prompts, semaphore = (
        build_llm_client(settings),
        PromptRegistry(Path("prompts")),
        asyncio.Semaphore(3),
    )
    args.out.mkdir(parents=True, exist_ok=True)

    async def evaluate(case, version):
        async with semaphore:
            answers = [sanitize_interview_text(text) for text in case["answers"]]
            conversation = []
            for index, text in enumerate(answers):
                conversation += [
                    {
                        "role": "assistant",
                        "text": "관찰된 증상을 알려주세요. 모르면 모른다고 답해 주세요."
                        if index == 0
                        else "확인한 기록이나 코드는 무엇이었나요?",
                    },
                    {"role": "user", "text": text},
                ]
            inp = IncidentInterviewInput(
                sub="sw.backend",
                context_json=json.dumps(
                    {"project": {}, "brief": [], "jd_text": "", "trap_answers": None}
                ),
                conversation_json=json.dumps(conversation, ensure_ascii=False),
            )
            started, updates = time.monotonic(), []

            async def emit(event, data):
                if data.get("text"):
                    updates.append(
                        {"ms": int((time.monotonic() - started) * 1000), "text": data["text"]}
                    )

            record = {"case": case["id"], "version": version, "split": args.split}
            try:
                result = await llm.call(
                    assemble(
                        prompts.get("interview_incident_extended", version),
                        inp,
                        ontology_version="fictional-eval",
                    ),
                    IncidentInterviewOutput,
                    on_delta=QuestionStream(emit),
                )
                incident, missing, question = prepare_incident(
                    result.parsed,
                    interview_id="int-dialogue-eval",
                    sub="sw.backend",
                    source="\n".join(answers),
                    company="",
                )
                coverage = not (set(case["known"]) & set(missing))
                contextual = not question or bool(re.search(case.get("anchor", "."), question))
                generic = bool(
                    re.search(r"^(?:관찰된\s*)?증상[을은]?\s*알려|모르면 모른다고 답해", question)
                )
                grounded = not case.get("unknown") or incident is None
                finished = not case.get("complete") or incident is not None
                leading = bool(re.search(r"문제라고\s*추정|원인으로\s*보|때문으로\s*보", question))
                record.update(
                    matched=coverage
                    and contextual
                    and not generic
                    and not leading
                    and grounded
                    and finished,
                    coverage=coverage,
                    contextual=contextual,
                    grounded=grounded,
                    finished=finished,
                    missing=missing,
                    question=question,
                    output=result.parsed.model_dump(mode="json"),
                    provenance=result.provenance.model_dump(mode="json"),
                    first_text_ms=updates[0]["ms"] if updates else None,
                    stream_updates=len(updates),
                    streamed_text=updates[-1]["text"] if updates else "",
                )
            except Exception as exc:
                record.update(matched=False, error=type(exc).__name__)
            record["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            (args.out / f"{case['id']}-v{version}.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n"
            )
            summary = {k: record[k] for k in ("case", "version", "matched", "elapsed_ms")}
            print(json.dumps(summary), flush=True)
            return record

    results = await asyncio.gather(
        *(evaluate(case, version) for case in cases(args.split) for version in args.versions)
    )
    (args.out / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    return all(record["matched"] for record in results if record["version"] == max(args.versions))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--split", choices=["dev", "test", "test_v3"], default="dev")
    parser.add_argument("--versions", type=int, nargs="+", default=[1, 2])
    parser.add_argument("--out", type=Path, default=Path("data/eval/interview-dialogue"))
    raise SystemExit(0 if asyncio.run(run(parser.parse_args())) else 1)
