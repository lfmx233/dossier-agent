import sqlite3

from dossier_agent.index import store


def _chunks():
    return [
        {
            "chunk_id": "a-000", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Durability", "page": None, "heading": "Durability modes",
            "text": "The sync mode writes the checkpoint before the next step starts.",
            "chars": 62, "tokens_est": 15, "ordinal": 0,
        },
        {
            "chunk_id": "b-000", "doc_id": "d2", "source_id": "s", "path": "b.mdx",
            "title": "Retries", "page": None, "heading": "Retry policy",
            "text": "Activities retry with exponential backoff and a maximum attempt count.",
            "chars": 72, "tokens_est": 18, "ordinal": 0,
        },
    ]


def test_bm25_prefers_matching_chunk(tmp_path):
    conn = sqlite3.connect(tmp_path / "t.sqlite")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    store.build_index(_chunks(), conn)
    rows = store.search(conn, "checkpoint durability", "chunks_fts", k=2)
    assert rows[0]["chunk_id"] == "a-000"


def test_query_sanitizes_quotes():
    assert store.fts_match('checkpoint "sync"') == '"checkpoint" OR "sync"'
    assert store.fts_match("the and") == '""'


def test_rrf_merges_rankings():
    merged = store.rrf([[{"chunk_id": "a"}, {"chunk_id": "b"}], [{"chunk_id": "b"}]])
    assert merged[0]["chunk_id"] == "b"
