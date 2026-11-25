import json
import os
import subprocess
import sys
import time
from pathlib import Path

from dossier_agent.agent.runner import AgentRunner
from dossier_agent.index import store
from dossier_agent.llm.client import LLMResponse

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / "tests" / "_resume_child.py"
TEXT = (
    "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint. "
    "Temporal replays event history instead."
)


def _db(path):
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
                "text": TEXT,
                "chars": len(TEXT),
                "tokens_est": len(TEXT) // 4,
                "ordinal": 0,
            }
        ],
        conn,
    )
    conn.close()


class FastClient:
    available = True

    class Config:
        model = "fake-model"

    config = Config()

    def __init__(self):
        self.calls = 0

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        self.calls += 1
        payload = {
            "answer": "LangGraph 把检查点写入 SQLite，并从最近的检查点恢复运行。",
            "claims": [
                {
                    "text": "LangGraph 用 SQLite 保存检查点并从中恢复。",
                    "covers": [0],
                    "citations": [{"chunk_id": "c-000", "quote": TEXT}],
                }
            ],
            "missing": [],
        }
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake-model",
            prompt_tokens=100,
            completion_tokens=20,
        )


def _baseline(db_path):
    client = FastClient()
    result = AgentRunner(
        db_path=db_path,
        client=client,
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
    ).start("LangGraph 如何保存和恢复状态？")
    return result, client.calls


def test_kill_then_resume_does_not_repeat_finished_work(tmp_path):
    baseline_db = tmp_path / "baseline.sqlite"
    _db(baseline_db)
    baseline, baseline_calls = _baseline(baseline_db)
    assert baseline_calls == 2

    killed_db = tmp_path / "killed.sqlite"
    marker = tmp_path / "draft.marker"
    _db(killed_db)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["DOSSIER_TEST_DB"] = str(killed_db)
    env["DOSSIER_TEST_MARKER"] = str(marker)
    proc = subprocess.Popen(
        [sys.executable, str(CHILD)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.time() + 25
        while not marker.exists():
            if proc.poll() is not None:
                out, err = proc.communicate(timeout=5)
                raise AssertionError(f"child exited before marker: {out}\n{err}")
            if time.time() > deadline:
                raise AssertionError("child did not reach the first model call")
            time.sleep(0.1)
        subprocess.run(
            ["taskkill", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)

    conn = store.connect(killed_db)
    row = conn.execute("SELECT id, status FROM runs ORDER BY created_at DESC LIMIT 1").fetchone()
    assert row is not None
    run_id = row["id"]
    assert row["status"] == "running"
    conn.close()

    resumed = AgentRunner(
        db_path=killed_db,
        client=FastClient(),
        search_query=None,
        use_rerank=False,
    ).resume(run_id)
    assert resumed["answer"] == baseline["answer"]
    assert [claim["text"] for claim in resumed["claims"]] == [
        claim["text"] for claim in baseline["claims"]
    ]
    assert resumed["budget"]["calls"] == baseline_calls

    conn = store.connect(killed_db)
    calls = conn.execute(
        "SELECT COUNT(*) AS n FROM llm_calls WHERE run_id = ?", (run_id,)
    ).fetchone()["n"]
    done = conn.execute(
        "SELECT name, COUNT(*) AS n FROM steps WHERE run_id = ? AND status = 'done'"
        " GROUP BY name",
        (run_id,),
    ).fetchall()
    conn.close()
    assert calls == baseline_calls
    assert done
    assert all(item["n"] == 1 for item in done)
