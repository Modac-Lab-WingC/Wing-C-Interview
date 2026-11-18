"""대화 스트림은 질문만 노출하며 검증·저장 후 canonical 상태로 끝난다."""

from __future__ import annotations

import asyncio
import copy
import json
from uuid import uuid4

from starlette.requests import Request

from task_spec.api.routers import interviews
from task_spec.interview_stream import QuestionStream
from task_spec.llm.backend import Completion
from tests.api.test_interview_incident import FACTS, PROJECT
from tests.api.test_interview_incident import session as session


def events(response):
    result = []
    for frame in response.text.replace("\r\n", "\n").split("\n\n"):
        lines = frame.splitlines()
        name = next((line[6:].strip() for line in lines if line.startswith("event:")), None)
        data = "\n".join(line[5:].strip() for line in lines if line.startswith("data:"))
        if name and data:
            result.append((name, json.loads(data)))
    return result


async def test_question_chunks_handle_escapes_retry_and_never_send_incident_json():
    received = []

    async def emit(name, data):
        received.append((name, data["text"]))

    stream = QuestionStream(emit)
    source = json.dumps(
        {
            "question": '문서 "완료" 표시와\n색인 기록은 어떻게 달랐나요?',
            "incident": {"private": "not a question"},
        },
        ensure_ascii=True,
    )
    await stream(None)
    for offset in range(0, len(source), 3):
        await stream(source[offset : offset + 3])
    assert len(received) > 3
    assert received[-1][1] == '문서 "완료" 표시와\n색인 기록은 어떻게 달랐나요?'
    assert not any("private" in text or "not a question" in text for _, text in received)
    await stream(None)
    await stream('{"question":"다른 질문인가요?"}')
    assert received[-2][1] == "" and received[-1][1] == "다른 질문인가요?"


async def test_stream_orders_receipt_partial_question_and_validated_state(session):
    client, backend, store, _, _ = session
    store.row["state"]["stage"] = "incident_interview"
    question = "재시도 기록에서 같은 요청의 응답과 저장 결과를 어떻게 비교하셨나요?"
    backend.push(
        Completion(
            json.dumps(
                {
                    "question": question,
                    "incident": None,
                    "conditions": FACTS["conditions"],
                    "evidence": {
                        "symptom": [FACTS["symptom"]],
                        "conditions": [FACTS["conditions"]],
                    },
                },
                ensure_ascii=False,
            )
        )
    )
    body = {"text": PROJECT, "revision": store.row["revision"], "message_id": str(uuid4())}
    response = await client.post("/interviews/int-fake/messages/stream", json=body)
    assert response.status_code == 200 and "text/event-stream" in response.headers["content-type"]
    result = events(response)
    assert result[0][0] == "accepted" and result[-1][0] == "done"
    partial = [data["text"] for name, data in result if name == "assistant" and data["text"]]
    assert len(partial) > 2 and partial[0] != question and partial[-1] == question
    final = result[-1][1]
    assert final["revision"] == body["revision"] + 1
    assert final["incident_messages"][-2]["message_id"] == body["message_id"]
    assert final["incident_messages"][-1]["text"] == question
    replay = await client.post("/interviews/int-fake/messages/stream", json=body)
    assert events(replay)[-1] == ("done", final)
    assert len(backend.calls) == 1
    conflict = await client.post(
        "/interviews/int-fake/messages/stream", json={**body, "text": "다른 내용"}
    )
    assert conflict.status_code == 409


async def test_stream_failure_does_not_save_partial_turn_and_stale_requests_fail_before_stream(
    session,
):
    client, backend, store, _, _ = session
    store.row["state"]["stage"] = "incident_interview"
    before = copy.deepcopy(store.row)
    backend.push(Completion('{"question":"임시 질문", broken'), Completion("bad JSON"))
    response = await client.post(
        "/interviews/int-fake/messages/stream",
        json={"text": "가상 증상", "revision": store.row["revision"]},
    )
    result = events(response)
    assert result[-1][0] == "error" and not any(name == "done" for name, _ in result)
    assert store.row == before
    stale = await client.post(
        "/interviews/int-fake/messages/stream", json={"text": "가상 증상", "revision": 99}
    )
    assert stale.status_code == 409 and "text/event-stream" not in stale.headers["content-type"]


async def test_disconnecting_stops_the_model_task_without_saving(session, monkeypatch):
    _, _, store, app, _ = session
    store.row["state"]["stage"] = "incident_interview"
    before = copy.deepcopy(store.row)
    cancelled = asyncio.Event()

    async def waiting(*args, on_delta, **kwargs):
        try:
            await on_delta(None)
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(interviews, "_message_turn", waiting)
    request = Request({"type": "http", "app": app})
    body = interviews.MessageRequest(text="가상 답변", revision=store.row["revision"])
    stream = interviews.stream_message("int-fake", body, request, (store.row, body.text))
    assert (await anext(stream)).event == "accepted"
    assert (await anext(stream)).event == "assistant"
    await asyncio.wait_for(stream.aclose(), timeout=1)
    assert cancelled.is_set() and store.row == before
