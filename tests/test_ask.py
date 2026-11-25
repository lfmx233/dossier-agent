import pytest

from dossier_agent.ask import ask
from dossier_agent.index import store
from dossier_agent.llm.client import LLMResponse


def _db(tmp_path):
    path = tmp_path / "index.sqlite"
    conn = store.connect(path)
    chunks = [
        {
            "chunk_id": "c-000", "doc_id": "d1", "source_id": "langgraph",
            "path": "checkpointers.mdx", "title": "Checkpointers", "page": None,
            "heading": "Durability modes",
            "text": "LangGraph supports three durability modes: exit, async, and sync. Each mode writes checkpoints differently.",
            "chars": 110, "tokens_est": 28, "ordinal": 0,
        },
        {
            "chunk_id": "c-001", "doc_id": "d1", "source_id": "langgraph",
            "path": "checkpointers.mdx", "title": "Checkpointers", "page": None,
            "heading": "Durability modes",
            "text": "The exit mode writes a checkpoint only when the graph exits.",
            "chars": 61, "tokens_est": 16, "ordinal": 1,
        },
    ]
    store.build_index(chunks, conn)
    conn.close()
    return path


class FakeRerankClient:
    available = True

    def chat_json(self, messages, **kwargs):
        return {"ranking": [{"id": "c-001", "reason": "more specific"}]}, LLMResponse(
            text="{}", model="fake", prompt_tokens=5, completion_tokens=2
        )


def test_ask_returns_traceable_citations(tmp_path):
    result = ask("How many durability modes?", search_query="durability modes", use_rerank=False, db_path=_db(tmp_path))
    assert result["mode"] == "extractive"
    assert result["citations"]
    chunks = {chunk["chunk_id"]: chunk for chunk in [
        {"chunk_id": "c-000", "text": "LangGraph supports three durability modes: exit, async, and sync. Each mode writes checkpoints differently."},
        {"chunk_id": "c-001", "text": "The exit mode writes a checkpoint only when the graph exits."},
    ]}
    for citation in result["citations"]:
        assert citation["quote"] in chunks[citation["chunk_id"]]["text"]
    assert result["trace"]["timings_ms"]["total"] >= 0


def test_ask_uses_rerank_order(tmp_path):
    result = ask(
        "How many durability modes?",
        search_query="durability modes",
        top_k=2,
        client=FakeRerankClient(),
        db_path=_db(tmp_path),
    )
    assert result["trace"]["rerank"]["used_llm"] is True
    assert result["citations"][0]["chunk_id"] == "c-001"


def test_ask_rejects_query_without_english_terms(tmp_path):
    with pytest.raises(ValueError):
        ask("耐久性有几种模式", db_path=_db(tmp_path))


def test_ask_handles_empty_index(tmp_path):
    path = tmp_path / "empty.sqlite"
    conn = store.connect(path)
    store.build_index([], conn)
    conn.close()
    result = ask("durability", search_query="durability", use_rerank=False, db_path=path)
    assert result["mode"] == "no_evidence"
    assert result["citations"] == []
