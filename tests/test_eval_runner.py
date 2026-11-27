import json

from dossier_agent.eval.report import aggregate, render_markdown
from dossier_agent.eval.runner import run_eval
from dossier_agent.index import store
from dossier_agent.llm.client import LLMResponse

TEXT = "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint."
OK_Q = {
    "id": "q-ok",
    "type": "single_doc",
    "question": "LangGraph 把检查点存在哪里？",
    "en_query": "checkpoints sqlite",
    "gold_answer": "SQLite。",
    "gold_evidence": [{"quote": TEXT}],
    "answerable": True,
    "needs_clarification": False,
    "notes": "要点：SQLite",
}
NA_Q = {
    "id": "q-na",
    "type": "no_answer",
    "question": "LangGraph 的 PostgresSaver 默认连接池多大？",
    "en_query": "PostgresSaver default pool size",
    "gold_answer": "文档没有这个值。",
    "gold_evidence": [],
    "answerable": False,
    "needs_clarification": False,
    "notes": "应拒答",
}
AM_Q = {
    "id": "q-am",
    "type": "ambiguous",
    "question": "checkpoint 指什么？",
    "en_query": "checkpoint meaning",
    "gold_answer": "要说清 LangGraph 还是 Temporal。",
    "gold_evidence": [{"quote": TEXT}],
    "answerable": True,
    "needs_clarification": True,
    "notes": "应先反问",
}


class FakeClient:
    available = True

    def __init__(self):
        self.calls = []

    def _payload(self, messages):
        system = messages[0]["content"]
        user = messages[-1]["content"]
        if "You plan evidence-first research" in system:
            return {
                "sub_questions": ["LangGraph 把检查点存在哪里？"],
                "search_queries": ["checkpoints sqlite"],
                "clarification_needed": "checkpoint 指什么" in user,
                "clarification_question": "你问的是 LangGraph 还是 Temporal？",
            }
        if "strict grader" in system:
            qtype = user.split("Question type: ", 1)[1].split(chr(10), 1)[0].strip()
            return {
                "score": 2,
                "reason": "ok",
                "missing": [],
                "refused": qtype == "no_answer",
                "clarified": qtype == "ambiguous",
            }
        if "strict citation verifier" in system:
            return {"verdicts": [{"id": 0, "verdict": "yes", "reason": "quote supports"}]}
        if "rank search results" in system:
            ids = [part.split()[0] for part in user.split("id=")[1:]]
            return {"ranking": [{"id": item, "reason": "only candidate"} for item in ids]}
        return {
            "answer": "LangGraph 使用 SQLite 保存检查点。",
            "claims": [
                {
                    "text": "LangGraph 使用 SQLite 保存检查点。",
                    "covers": [0],
                    "citations": [{"chunk_id": "c-000", "quote": TEXT}],
                }
            ],
            "missing": [],
        }

    def chat(self, messages, **kwargs):
        payload = self._payload(messages)
        self.calls.append(payload)
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake",
            prompt_tokens=100,
            completion_tokens=20,
        )

    def chat_json(self, messages, **kwargs):
        payload = self._payload(messages)
        self.calls.append(payload)
        return payload, LLMResponse(
            text="{}", model="fake", prompt_tokens=100, completion_tokens=20
        )


def _db(tmp_path):
    path = tmp_path / "eval.sqlite"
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
    return path


def test_run_eval_writes_rows_for_three_configs(tmp_path):
    fake = FakeClient()
    rows_file = tmp_path / "rows.jsonl"
    rows = run_eval(
        ["b0", "b1", "b2"],
        questions=[OK_Q, NA_Q, AM_Q],
        client=fake,
        db_path=_db(tmp_path),
        rows_path=rows_file,
    )
    assert len(rows) == 9
    assert all(row["score"] == 2 for row in rows)
    assert rows_file.read_text(encoding="utf-8").count(chr(10)) == 9
    b2 = [row for row in rows if row["config"] == "b2"]
    assert all(row["run_id"] for row in b2)
    b2_ok = [row for row in b2 if row["question_id"] == "q-ok"]
    assert b2_ok and b2_ok[0]["cost"]["calls"] >= 1
    # The planner runs before retrieval; the no-answer question pays for that
    # one call, then refuses without drafting.
    b2_no_answer = [row for row in b2 if row["question_id"] == "q-na"][0]
    assert b2_no_answer["cost"]["calls"] == 1

    report = aggregate(rows, [OK_Q, NA_Q, AM_Q], ["b0", "b1", "b2"])
    assert report["configs"]["b2"]["score_mean"] == 2.0
    assert report["configs"]["b2"]["refusal"]["correct"] == 1
    assert report["configs"]["b2"]["clarification"]["correct"] == 1
    markdown = render_markdown(report, rows)
    assert "## 总表" in markdown
    assert "B2 正确率" in markdown
    assert "## 失败案例" in markdown


def test_run_eval_resumes_without_paying_again(tmp_path):
    fake = FakeClient()
    rows_file = tmp_path / "rows.jsonl"
    db = _db(tmp_path)
    first = run_eval(["b0"], questions=[OK_Q], client=fake, db_path=db, rows_path=rows_file)
    calls = len(fake.calls)
    second = run_eval(["b0"], questions=[OK_Q], client=fake, db_path=db, rows_path=rows_file)
    assert len(first) == 1
    assert len(second) == 1
    assert len(fake.calls) == calls


def test_a1_turns_off_semantic_verification(tmp_path):
    rows = run_eval(
        ["a1"],
        questions=[OK_Q],
        client=FakeClient(),
        judge=False,
        db_path=_db(tmp_path),
    )
    assert rows[0]["score"] is None
    assert any("消融" in warning for warning in rows[0]["warnings"])


class FakeEmbedder:
    name = "fake-embed"

    def embed_query(self, text):
        return [1.0, 0.0]

    def embed_passages(self, texts):
        return [[1.0, 0.0] for _ in texts]


def test_a4_uses_the_embedding_channel(tmp_path):
    db = _db(tmp_path)
    conn = store.connect(db)
    try:
        store.put_embeddings(
            conn,
            [{"chunk_id": "c-000", "vector": [1.0, 0.0]}],
            model="fake-embed",
            created_at="2026-01-01T00:00:00+00:00",
        )
    finally:
        conn.close()

    rows = run_eval(
        ["a4"],
        questions=[OK_Q],
        client=FakeClient(),
        db_path=db,
        embedder=FakeEmbedder(),
    )

    assert len(rows) == 1
    assert rows[0]["config"] == "a4"
    assert rows[0]["error"] is None
    assert rows[0]["score"] == 2
