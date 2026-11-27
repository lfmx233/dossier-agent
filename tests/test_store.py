import sqlite3

import pytest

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


def _conn(tmp_path, chunks=None):
    conn = sqlite3.connect(tmp_path / "t.sqlite")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    store.build_index(chunks or _chunks(), conn)
    return conn


def test_bm25_prefers_matching_chunk(tmp_path):
    conn = _conn(tmp_path)
    rows = store.search(conn, "checkpoint durability", "chunks_fts", k=2)
    assert rows[0]["chunk_id"] == "a-000"


def test_query_sanitizes_quotes():
    assert store.fts_match('checkpoint "sync"') == '"checkpoint" OR "sync"'
    assert store.fts_match("the and") == '""'


def test_query_terms_keep_numbers_and_versions():
    terms = store.query_terms("default is 10,007 in version 1.1.4")
    assert "10,007" in terms
    assert "1.1.4" in terms


def test_fts_match_expands_grouped_numbers_and_versions():
    grouped = store.fts_match("10007")
    assert '"10007"' in grouped
    assert '"10 007"' in grouped
    version = store.fts_match("1.1.4")
    assert '"1 1 4"' in version


def test_search_matches_comma_formatted_number(tmp_path):
    chunks = [
        {
            "chunk_id": "limit", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Recursion", "page": None, "heading": "Limits",
            "text": "Starting in version 1.1.4, the default is 10,007 super-steps.",
            "chars": 62, "tokens_est": 15, "ordinal": 0,
        },
        {
            "chunk_id": "other", "doc_id": "d2", "source_id": "s", "path": "b.mdx",
            "title": "Other", "page": None, "heading": "None",
            "text": "This page has no numbers in it.",
            "chars": 32, "tokens_est": 8, "ordinal": 0,
        },
    ]
    conn = _conn(tmp_path, chunks)
    assert [row["chunk_id"] for row in store.search(conn, "10007", "chunks_fts", k=2)] == ["limit"]
    assert [row["chunk_id"] for row in store.search(conn, "1.1.4", "chunks_fts", k=2)] == ["limit"]


def test_rrf_merges_rankings():
    merged = store.rrf([[{"chunk_id": "a"}, {"chunk_id": "b"}], [{"chunk_id": "b"}]])
    assert merged[0]["chunk_id"] == "b"


def test_migrate_sets_schema_version(tmp_path):
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)
    old.executescript(store.SCHEMA_V1)
    old.close()
    conn = store.connect(path)
    try:
        assert store.schema_version(conn) == store.SCHEMA_VERSION
        indexes = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        assert "idx_chunks_doc_ordinal" in indexes
    finally:
        conn.close()


def test_migrate_adds_agent_tables(tmp_path):
    path = tmp_path / "v1.sqlite"
    old = sqlite3.connect(path)
    old.executescript(store.SCHEMA_V1)
    old.close()
    conn = store.connect(path)
    try:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"runs", "steps", "llm_calls"} <= tables
        indexes = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        assert "idx_llm_request" in indexes
    finally:
        conn.close()


def test_migrate_refuses_future_schema(tmp_path):
    path = tmp_path / "future.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError):
        store.connect(path)


def test_retrieve_never_adds_candidates_beyond_body_search(tmp_path):
    """The heading index only boosts already-retrieved chunks.

    chunks_fts itself indexes title/heading/text, so a chunk whose heading
    matches is a legitimate body candidate; the invariant is that retrieve()
    cannot return an id that body search did not return.
    """
    chunks = [
        {
            "chunk_id": "body", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Doc", "page": None, "heading": "Other",
            "text": "Durability controls checkpoint writes in the runtime.",
            "chars": 50, "tokens_est": 12, "ordinal": 0,
        },
        {
            "chunk_id": "heading", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Doc", "page": None, "heading": "Durability modes",
            "text": "Nothing about the query appears in this body.",
            "chars": 43, "tokens_est": 10, "ordinal": 1,
        },
    ]
    conn = _conn(tmp_path, chunks)
    body_ids = {
        row["chunk_id"] for row in store.search(conn, "durability", "chunks_fts", k=8)
    }
    rows = store.retrieve(conn, "durability", k=8)
    assert {row["chunk_id"] for row in rows} <= body_ids
    # The heading match earns a bounded bonus, so the heading-only chunk
    # outranks the body match even though both came from body search.
    assert [row["chunk_id"] for row in rows][0] == "heading"


def test_retrieve_merges_multiple_queries(tmp_path):
    chunks = [
        {
            "chunk_id": "a", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Doc", "page": None, "heading": "A",
            "text": "checkpoint durability is configurable", "chars": 38,
            "tokens_est": 9, "ordinal": 0,
        },
        {
            "chunk_id": "b", "doc_id": "d2", "source_id": "s", "path": "b.mdx",
            "title": "Doc", "page": None, "heading": "B",
            "text": "retry backoff policy for activities", "chars": 37,
            "tokens_est": 9, "ordinal": 0,
        },
    ]
    conn = _conn(tmp_path, chunks)
    rows = store.retrieve(conn, ["durability", "retry backoff"], k=8)
    ids = [row["chunk_id"] for row in rows]
    assert set(ids) == {"a", "b"}
    assert rows[0]["score"] > 0


def test_expand_neighbors_only_same_document(tmp_path):
    chunks = [
        {
            "chunk_id": f"c-{i:03d}", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Doc", "page": None, "heading": "H",
            "text": f"paragraph {i}", "chars": 20, "tokens_est": 5, "ordinal": i,
        }
        for i in range(4)
    ] + [
        {
            "chunk_id": "other", "doc_id": "d2", "source_id": "s", "path": "b.mdx",
            "title": "Other", "page": None, "heading": "H",
            "text": "other doc", "chars": 9, "tokens_est": 3, "ordinal": 1,
        }
    ]
    conn = _conn(tmp_path, chunks)
    extras = store.expand_neighbors(conn, ["c-001"], window=1, limit=12)
    assert [row["chunk_id"] for row in extras] == ["c-000", "c-002"]
    assert all(row["expanded"] for row in extras)


def test_reading_context_is_ordered_and_capped(tmp_path):
    chunks = [
        {
            "chunk_id": f"c-{i:03d}", "doc_id": "d1", "source_id": "s", "path": "a.mdx",
            "title": "Doc", "page": None, "heading": "H",
            "text": f"paragraph {i}", "chars": 20, "tokens_est": 5, "ordinal": i,
        }
        for i in range(5)
    ]
    conn = _conn(tmp_path, chunks)
    context = store.reading_context(conn, ["c-002"], max_chunks=4)
    assert [row["chunk_id"] for row in context] == ["c-001", "c-002", "c-003"]
    assert context[1]["expanded"] is False


def test_embedding_roundtrip_and_cosine_search(tmp_path):
    conn = store.connect(tmp_path / "vectors.sqlite")
    try:
        store.build_index(_chunks(), conn)
        store.put_embeddings(
            conn,
            [
                {"chunk_id": "a-000", "vector": [1.0, 0.0, 0.0]},
                {"chunk_id": "b-000", "vector": [0.0, 1.0, 0.0]},
            ],
            model="fake-3d",
            created_at="2026-01-01T00:00:00+00:00",
        )
        rows = store.vector_search(conn, [0.9, 0.1, 0.0], k=2, model="fake-3d")
        assert [row["chunk_id"] for row in rows] == ["a-000", "b-000"]
        assert rows[0]["vector_score"] > rows[1]["vector_score"]
        assert store.embedding_stats(conn)["total"] == 2
        assert store.unpack_vector(store.pack_vector([1.5, -2.0]), 2) == [1.5, -2.0]
    finally:
        conn.close()


def test_retrieve_dense_channel_adds_candidates_beyond_bm25(tmp_path):
    conn = store.connect(tmp_path / "dense.sqlite")
    try:
        store.build_index(_chunks(), conn)
        store.put_embeddings(
            conn,
            [
                {"chunk_id": "a-000", "vector": [1.0, 0.0]},
                {"chunk_id": "b-000", "vector": [0.0, 1.0]},
            ],
            model="fake-2d",
            created_at="2026-01-01T00:00:00+00:00",
        )
        # "persistence" has no lexical match in either chunk; only the dense
        # ranking can return b-000, and retrieve must not drop it.
        rows = store.retrieve(
            conn,
            "persistence",
            k=5,
            query_vectors=[[0.0, 1.0]],
            vector_model="fake-2d",
        )
        assert rows and rows[0]["chunk_id"] == "b-000"
        assert rows[0]["vector_score"] == 1.0
        assert rows[0]["bm25"] == 0
    finally:
        conn.close()


def test_rrf_weights_can_prioritise_one_channel():
    merged = store.rrf(
        [[{"chunk_id": "lexical"}], [{"chunk_id": "dense"}]],
        weights=[1.0, 4.0],
    )
    assert [row["chunk_id"] for row in merged] == ["dense", "lexical"]
