import pytest

from dossier_agent.eval.answer_baseline import B0_SYSTEM, run
from dossier_agent.index import store
from dossier_agent.llm.client import LLMError, LLMResponse

TEXT = "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint."


def _db(tmp_path):
    path = tmp_path / "baseline.sqlite"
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


class FakeClient:
    available = True

    def __init__(self, quote=TEXT):
        self.quote = quote
        self.messages = []

    def chat_json(self, messages, **kwargs):
        self.messages = messages
        return {
            "answer": "LangGraph 使用 SQLite 保存检查点。",
            "claims": [
                {
                    "text": "LangGraph 用 SQLite 保存检查点。",
                    "citations": [{"chunk_id": "c-000", "quote": self.quote}],
                }
            ],
            "missing": [],
        }, LLMResponse(text="{}", model="fake", prompt_tokens=100, completion_tokens=20)


class NoKey:
    available = False


def test_b0_has_no_context(tmp_path):
    fake = FakeClient()
    result = run(
        "b0",
        {"id": "q1", "question": "LangGraph 如何保存状态？"},
        client=fake,
        db_path=_db(tmp_path),
    )
    assert result["context_chunk_ids"] == []
    assert fake.messages[0]["content"] == B0_SYSTEM
    assert result["claims"][0]["citations"][0]["status"] == "unsupported"
    assert result["cost"]["calls"] == 1


def test_b1_retrieves_and_marks_bad_quote(tmp_path):
    fake = FakeClient(quote="LangGraph stores checkpoints in PostgreSQL forever.")
    result = run(
        "b1",
        {"id": "q1", "question": "LangGraph 如何保存状态？", "en_query": "checkpoint persistence"},
        client=fake,
        db_path=_db(tmp_path),
    )
    assert result["context_chunk_ids"] == ["c-000"]
    assert "chunk id=\"c-000\"" in fake.messages[1]["content"]
    assert TEXT in fake.messages[1]["content"]
    assert result["claims"][0]["citations"][0]["status"] == "unsupported"


def test_baseline_without_key_raises(tmp_path):
    with pytest.raises(LLMError):
        run("b0", {"id": "q1", "question": "x"}, client=NoKey(), db_path=_db(tmp_path))
