import json
import threading
import time
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from dossier_agent.agent import planner
from dossier_agent.api.server import RunSession, create_app
from dossier_agent.index import store
from dossier_agent.llm.client import LLMError, LLMResponse

CHUNK_TEXT = (
    "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint. "
    "Temporal replays event history instead."
)


class NoKeyLLM:
    available = False

    class Config:
        model = "fake-model"

    config = Config()

    def chat(self, messages, **kwargs):
        raise AssertionError("no LLM call expected without a key")


class BlockingLLM(NoKeyLLM):
    """Wait inside chat until close() is called, like a slow HTTP read."""

    available = True

    def __init__(self):
        self.started = threading.Event()
        self.closed = threading.Event()

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        self.started.set()
        if not self.closed.wait(10):
            raise AssertionError("test client was not closed")
        raise LLMError("client closed during request")

    def close(self):
        self.closed.set()


class SlowPlannerLLM(NoKeyLLM):
    available = True

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        time.sleep(1.5)
        payload = {
            "sub_questions": ["LangGraph 如何保存状态？"],
            "search_queries": ["LangGraph checkpoint persistence"],
            "clarification_needed": False,
            "clarification_question": "",
        }
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake-model",
            prompt_tokens=10,
            completion_tokens=5,
            latency_ms=1500,
        )


def _make_app(tmp_path, factory=NoKeyLLM):
    path = tmp_path / "api.sqlite"
    conn = store.connect(path)
    store.build_index(
        [
            {
                "chunk_id": "c-000",
                "doc_id": "d1",
                "source_id": "langgraph",
                "path": "checkpointers.mdx",
                "title": "Checkpointers",
                "page": None,
                "heading": "Persistence",
                "text": CHUNK_TEXT,
                "chars": len(CHUNK_TEXT),
                "tokens_est": len(CHUNK_TEXT) // 4,
                "ordinal": 0,
            }
        ],
        conn,
    )
    conn.close()
    return TestClient(create_app(db_path=path, client_factory=factory)), path


def _wait(client, run_id, timeout=10.0):
    deadline = time.time() + timeout
    row = None
    while time.time() < deadline:
        row = client.get("/api/runs/" + run_id).json()
        if row["status"] not in ("running", "pending"):
            return row
        time.sleep(0.05)
    raise AssertionError("run did not finish: " + json.dumps(row, ensure_ascii=False))


def _start(client, **overrides):
    payload = {
        "question": "LangGraph 如何保存和恢复状态？",
        "en_query": "LangGraph checkpoint persistence",
        "no_rerank": True,
    }
    payload.update(overrides)
    response = client.post("/api/runs", json=payload)
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def test_health_and_frontend(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    client, _ = _make_app(tmp_path)
    health = client.get("/health").json()
    assert health["status"] == "ok"
    assert health["schema"] == 5
    assert health["docs"] == 1
    assert health["chunks"] == 1
    assert health["llm_configured"] is False
    page = client.get("/")
    assert page.status_code == 200
    assert "Dossier Agent" in page.text
    assert client.get("/favicon.ico").status_code == 204


def test_run_lifecycle_has_steps_and_sse(tmp_path):
    client, _ = _make_app(tmp_path)
    run_id = _start(client)
    row = _wait(client, run_id)
    assert row["status"] == "done"
    assert row["answer"]["mode"] == "extractive"
    assert row["answer"]["answer"]
    assert row["answer"]["citations"]
    assert [step["name"] for step in row["steps"]] == [
        "plan",
        "retrieve_r1",
        "read_r1",
        "draft_r1",
        "verify_r1",
    ]
    assert row["llm_calls"] == []
    assert row["spent_usd"] == 0
    assert client.get("/api/runs").json()[0]["id"] == run_id

    with client.stream("GET", "/api/runs/" + run_id + "/events") as stream:
        body = ""
        for chunk in stream.iter_text():
            body += chunk
            if "event: final" in body:
                break
    assert "event: snapshot" in body
    assert "event: final" in body
    assert '"steps": [' in body


def test_failed_run_without_english_query(tmp_path):
    client, _ = _make_app(tmp_path)
    response = client.post("/api/runs", json={"question": "LangGraph 如何保存状态？"})
    assert response.status_code == 202
    row = _wait(client, response.json()["run_id"])
    assert row["status"] == "failed"
    assert "DEEPSEEK_API_KEY" in (row["state"].get("error") or "")


def test_memory_crud_and_feedback(tmp_path):
    client, _ = _make_app(tmp_path)
    created = client.post(
        "/api/memory",
        json={"kind": "preference", "text": "回答先给结论，引用带页码", "tags": "style"},
    )
    assert created.status_code == 201
    memory_id = created.json()["id"]
    items = client.get("/api/memory").json()
    assert items["counts"]["preference"] == 1
    assert items["items"][0]["text"] == "回答先给结论，引用带页码"

    assert client.post("/api/memory", json={"kind": "bogus", "text": "x"}).status_code == 400
    assert client.delete("/api/memory/" + memory_id).json()["deleted"] is True
    assert client.delete("/api/memory/" + memory_id).status_code == 404

    run_id = _start(client)
    _wait(client, run_id)
    feedback = client.post(
        "/api/runs/" + run_id + "/feedback",
        json={"claim_id": "0", "verdict": "incorrect", "note": "要说明 checkpoint 由谁写入"},
    )
    assert feedback.status_code == 200
    corrections = client.get("/api/memory?kind=correction").json()["items"]
    assert corrections and "checkpoint" in corrections[0]["text"]
    assert client.post("/api/runs/missing/feedback", json={"verdict": "partial"}).status_code == 404


def test_missing_run_and_costs(tmp_path):
    client, path = _make_app(tmp_path)
    assert client.get("/api/runs/missing").status_code == 404
    assert client.post("/api/runs/missing/resume", json={}).status_code == 404
    assert client.post("/api/runs/missing/cancel").status_code == 404

    conn = store.connect(path)
    try:
        conn.execute(
            "INSERT INTO llm_calls (run_id, step_key, model, request_hash, prompt_tokens,"
            " completion_tokens, cost_usd, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "run-x",
                "step-x",
                "fake-model",
                "hash-x",
                1000,
                100,
                0.00021,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    costs = client.get("/api/costs?days=7").json()
    assert costs["totals"]["calls"] == 1
    assert abs(costs["totals"]["cost_usd"] - 0.00021) < 1e-9
    assert costs["by_model"][0]["model"] == "fake-model"


def test_active_run_rejects_concurrent_resume(tmp_path):
    client, _ = _make_app(tmp_path, factory=SlowPlannerLLM)
    run_id = _start(client, en_query=None)
    try:
        response = client.post("/api/runs/" + run_id + "/resume", json={})
        assert response.status_code == 409
        assert client.post("/api/runs/" + run_id + "/cancel").json()["cancelled"] is True
        row = _wait(client, run_id, timeout=15.0)
        assert row["status"] == "cancelled"
    finally:
        client.post("/api/runs/" + run_id + "/cancel")

def test_run_session_replays_events_after_last_id():
    session = RunSession("run-replay")
    session.publish({"type": "one"})
    session.publish({"type": "two"})
    session.publish({"type": "three"})

    replay, sink, closed, truncated = session.subscribe(1)
    assert [item["seq"] for item in replay] == [2, 3]
    assert sink is not None
    assert closed is False
    assert truncated is False

    session.publish({"type": "four"})
    assert sink.get(timeout=1)["type"] == "four"
    session.close()
    assert sink.get(timeout=1) is None


def test_run_session_sequence_stays_unique_under_concurrent_publish():
    session = RunSession("run-concurrent")

    def worker(worker_id: int) -> None:
        for index in range(100):
            session.publish({"type": "tick", "worker": worker_id, "index": index})

    threads = [threading.Thread(target=worker, args=(worker_id,)) for worker_id in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    seqs = [item["seq"] for item in session.events]
    assert len(seqs) == 400
    assert sorted(seqs) == list(range(1, 401))


def test_run_session_truncated_replay_asks_for_snapshot():
    session = RunSession("run-truncated")
    for index in range(2001):
        session.publish({"type": "tick", "index": index})

    replay, sink, closed, truncated = session.subscribe(1)
    assert truncated is True
    assert replay == []
    assert sink is not None
    assert closed is False
    session.close()


def test_sse_replays_events_after_last_event_id(tmp_path):
    client, _ = _make_app(tmp_path)
    run_id = _start(client)
    assert _wait(client, run_id)["status"] == "done"

    response = client.get(
        "/api/runs/" + run_id + "/events",
        headers={"Last-Event-ID": "1"},
    )
    assert response.status_code == 200
    assert "event: snapshot" not in response.text
    assert "id: 2" in response.text
    assert "event: final" in response.text


def test_sse_invalid_last_event_id_falls_back_to_snapshot(tmp_path):
    client, _ = _make_app(tmp_path)
    run_id = _start(client)
    _wait(client, run_id)

    response = client.get(
        "/api/runs/" + run_id + "/events",
        headers={"Last-Event-ID": "not-a-number"},
    )
    assert response.status_code == 200
    assert "event: snapshot" in response.text
    assert "event: final" in response.text


def test_cancel_interrupts_blocking_llm_call(tmp_path):
    llm = BlockingLLM()
    client, _ = _make_app(tmp_path, factory=lambda: llm)
    run_id = _start(client)
    assert llm.started.wait(5), "the run never reached the blocking call"

    started = time.monotonic()
    assert client.post("/api/runs/" + run_id + "/cancel").json()["cancelled"] is True
    row = _wait(client, run_id, timeout=5.0)
    elapsed = time.monotonic() - started

    assert row["status"] == "cancelled"
    assert elapsed < 2.0, f"cancel waited for the 10s client call: {elapsed:.2f}s"
