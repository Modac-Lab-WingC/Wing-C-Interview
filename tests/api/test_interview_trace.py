"""도출한 연결은 원문·승인 판본을 바꾸지 않고 실제 같은 명세의 실행만 조회한다."""

import copy
from types import SimpleNamespace

import pytest

from task_spec.interview_answers import answer_sources, digest
from task_spec.interviews import InterviewSpec, ProjectTags
from tests.api.test_interview_incident import push, session  # noqa: F401
from tests.spec.test_interview_trace import build, fixture


@pytest.fixture
async def trace_session(session, monkeypatch):  # noqa: F811
    client, backend, store, app, _ = session
    incident, record, task, output = fixture()
    state = store.row["state"]
    state.update(
        stage="task_review",
        incident_source="known_problem",
        incident_draft=incident.model_dump(mode="json"),
        incident_confirmed=incident.model_dump(mode="json"),
        trap_answers={"unknown": True},
        success_answers={"expected_result": "확인한 성공 기준"},
        brief=[record.sources[0]["text"]],
    )
    sources = answer_sources(state)
    record = record.model_copy(update={"sources": sources, "sources_sha256": digest(sources)})
    spec = InterviewSpec(
        posting_id="test-posting",
        ontology_version="onto-test",
        competency_ids=["c1", "c2"],
        project=ProjectTags(),
        incident_source="known_problem",
        incident=incident,
        answer_validation=record,
        common_task=task,
        general_questions=[],
        targeted_questions=[],
        evaluation_intent=["원문과 실행 연결 확인"],
    )
    state.update(
        spec=spec.model_dump(mode="json"), answer_validation=record.model_dump(mode="json")
    )
    traces = []

    async def get_trace(iid, key):
        return next(
            (copy.deepcopy(r) for r in reversed(traces) if r["context_sha256"] == key), None
        )

    async def save_trace(iid, revision, key, record):
        if store.row["revision"] != revision:
            return False
        traces.append(copy.deepcopy(record))
        return True

    async def builds(common_id):
        return [build(task)]

    monkeypatch.setattr(store, "success_trace", get_trace, raising=False)
    monkeypatch.setattr(store, "save_success_trace", save_trace, raising=False)
    app.state.builds = SimpleNamespace(builds=builds)
    yield client, backend, store, app, output, traces


async def test_cached_link_and_actual_results_preserve_workflow_and_case(trace_session):
    client, backend, store, _, output, traces = trace_session
    original = copy.deepcopy(store.row)
    before = await client.get("/interviews/int-fake/success-trace")
    assert not before.json()["linked"] and before.json()["can_link"]
    push(backend, output)
    linked = await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    assert linked.status_code == 200, linked.text
    assert linked.json()["linked"]
    assert [c["status"] for c in linked.json()["conditions"]] == ["pass", "pass"]
    assert linked.json()["conditions"][0]["tests"][0]["runs"][-1]["status"] == "fail"
    assert len(traces) == 1
    again = await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    assert again.status_code == 200 and len(backend.calls) == 1 and len(traces) == 1
    assert store.row == original
    fetched = await client.get("/interviews/int-fake/success-trace")
    assert fetched.json() == linked.json()


async def test_latest_failed_build_cannot_reuse_older_green_result(trace_session):
    client, backend, store, app, output, _ = trace_session
    push(backend, output)
    await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    task = InterviewSpec.model_validate(store.row["state"]["spec"]).common_task

    async def builds(_):
        good = build(task)
        return [
            good,
            good.model_copy(
                update={"seq": 2, "build_id": task.task_id + "-b2", "status": "failed"}
            ),
        ]

    app.state.builds = SimpleNamespace(builds=builds)
    response = await client.get("/interviews/int-fake/success-trace")
    assert response.json()["build"]["status"] == "failed"
    assert all(c["status"] == "not_run" and not c["tests"] for c in response.json()["conditions"])


async def test_invented_or_omitted_condition_is_not_saved(trace_session):
    client, backend, store, _, output, traces = trace_session
    original = copy.deepcopy(store.row)
    push(backend, output.model_copy(update={"conditions": output.conditions[:1]}))
    response = await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    assert response.status_code == 503 and not traces and store.row == original


async def test_source_change_during_model_call_is_rejected(trace_session, monkeypatch):
    client, backend, store, app, output, traces = trace_session
    original = app.state.postings.llm.call

    async def changed(*args, **kwargs):
        result = await original(*args, **kwargs)
        store.row["state"]["spec"]["common_task"]["title"] = "바뀐 명세"
        return result

    monkeypatch.setattr(app.state.postings.llm, "call", changed)
    push(backend, output)
    response = await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    assert response.status_code == 409 and not traces


async def test_approved_uses_frozen_source_and_does_not_change_snapshot(trace_session):
    client, backend, store, _, output, _ = trace_session
    spec = copy.deepcopy(store.row["state"]["spec"])
    snapshot = {
        **spec,
        "revision": 1,
        "image_ref": None,
        "job_posting": {},
        "interview_id": "int-fake",
    }
    store.snapshots[1] = {"payload": snapshot}
    store.row.update(revision=2)
    store.row["state"].update(stage="approved", incident_confirmed=None, answer_validation=None)
    push(backend, output)
    response = await client.post("/interviews/int-fake/success-trace", json={"revision": 2})
    assert response.status_code == 200, response.text
    assert response.json()["linked"] and response.json()["revision"] == 2
    assert store.snapshots[1]["payload"] == snapshot and store.row["revision"] == 2


async def test_invalid_cache_can_be_recreated_and_source_edits_hide_results(trace_session):
    client, backend, store, _, output, traces = trace_session
    push(backend, output)
    await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    traces[0]["output"]["conditions"] = []
    push(backend, output)
    response = await client.post("/interviews/int-fake/success-trace", json={"revision": 1})
    assert response.status_code == 200 and response.json()["linked"] and len(traces) == 2
    store.row["state"]["brief"] = ["수정한 인터뷰 근거"]
    response = await client.get("/interviews/int-fake/success-trace")
    assert not response.json()["can_link"] and not response.json()["source_current"]
    assert all(not c["tests"] and not c["evidence"] for c in response.json()["conditions"])
