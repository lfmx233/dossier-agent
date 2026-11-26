from dossier_agent.agent import retriever
from dossier_agent.index import store
from dossier_agent.retrieval.rerank import RerankResult


class AvailableLLM:
    available = True


def test_gather_hydrates_snippets_for_rerank(monkeypatch):
    candidates = [
        {"chunk_id": "c-001", "score": 1.0, "bm25": -1.0},
        {"chunk_id": "c-002", "score": 0.5, "bm25": -2.0},
    ]
    chunks = {
        "c-001": {
            "chunk_id": "c-001",
            "title": "Checkpointers",
            "heading": "Persistence",
            "text": "LangGraph stores checkpoints in SQLite.",
        },
        "c-002": {
            "chunk_id": "c-002",
            "title": "Child Workflows",
            "heading": "",
            "text": "Temporal child workflows have their own event history.",
        },
    }
    captured = {}

    monkeypatch.setattr(store, "retrieve", lambda conn, queries, k=30: candidates)
    monkeypatch.setattr(store, "get_chunks", lambda conn, ids: chunks)

    def fake_rerank(query, items, *, top_k=8, client=None):
        captured["items"] = items
        return RerankResult(chunk_ids=["c-002"], used_llm=True)

    monkeypatch.setattr(retriever, "rerank", fake_rerank)

    result = retriever.gather(object(), ["checkpoint or child workflow"], llm=AvailableLLM())

    ranked = captured["items"]
    assert ranked[0]["text"] == "LangGraph stores checkpoints in SQLite."
    assert ranked[1]["title"] == "Child Workflows"
    assert ranked[1]["heading"] == ""
    # The hydrated copy is only for the prompt; persisted candidates stay slim.
    assert "text" not in result["candidates"][0]
    assert result["selected_ids"] == ["c-002"]


def test_gather_skips_rerank_when_disabled(monkeypatch):
    candidates = [{"chunk_id": "c-001", "score": 1.0, "bm25": -1.0}]
    monkeypatch.setattr(store, "retrieve", lambda conn, queries, k=30: candidates)

    def fail_rerank(*args, **kwargs):
        raise AssertionError("rerank should not run")

    monkeypatch.setattr(retriever, "rerank", fail_rerank)

    result = retriever.gather(object(), ["q"], use_rerank=False, llm=AvailableLLM())

    assert result["selected_ids"] == ["c-001"]
    assert result["rerank"]["used_llm"] is False
    assert result["expanded_queries"] == []


def test_comparison_adds_heading_only_section_candidates(monkeypatch):
    candidates = [{"chunk_id": "c-001", "score": 1.0, "bm25": -1.0}]
    chunks = {
        "c-001": {
            "chunk_id": "c-001",
            "title": "Interrupts",
            "heading": "Resuming interrupts",
            "text": "LangGraph resumes with Command.",
        },
        "c-003": {
            "chunk_id": "c-003",
            "title": "Workflow message passing",
            "heading": "Signal handlers",
            "text": "A Signal is an asynchronous message sent to a running Workflow.",
        },
        "c-004": {
            "chunk_id": "c-004",
            "title": "Workflow message passing",
            "heading": "Update handlers",
            "text": "An Update is a synchronous request sent to a running Workflow.",
        },
    }
    captured = {}

    monkeypatch.setattr(store, "retrieve", lambda conn, queries, k=30: list(candidates))
    monkeypatch.setattr(store, "get_chunks", lambda conn, ids: chunks)

    def fake_search(conn, query, table="chunks_fts", k=8):
        captured.setdefault("searches", []).append((query, table, k))
        if query == "Signal handlers":
            return [{"chunk_id": "c-003", "score": -2.0}]
        if query == "Update handlers":
            return [{"chunk_id": "c-004", "score": -1.5}]
        return []

    monkeypatch.setattr(store, "search", fake_search)

    def fake_rerank(query, items, *, top_k=8, client=None):
        captured["query"] = query
        captured["items"] = items
        return RerankResult(chunk_ids=["c-003"], used_llm=True)

    monkeypatch.setattr(retriever, "rerank", fake_rerank)

    result = retriever.gather(
        object(),
        ["LangGraph interrupt vs Temporal Signal Update"],
        question="需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？",
        llm=AvailableLLM(),
    )

    assert captured["searches"] == [
        ("Signal handlers", "headings_fts", 15),
        ("Update handlers", "headings_fts", 15),
    ]
    assert result["expanded_queries"] == ["Signal handlers", "Update handlers"]
    assert [row["chunk_id"] for row in result["candidates"]] == ["c-001", "c-003", "c-004"]
    assert result["candidates"][1]["expanded"] is True
    assert captured["items"][1]["heading"] == "Signal handlers"
    assert result["selected_ids"] == ["c-003"]
