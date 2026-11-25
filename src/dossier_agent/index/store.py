"""SQLite storage and BM25 retrieval.

Two FTS5 tables are kept: one over title+heading+body, one over
title+heading only. The heading index is a cheap way to catch questions
that name a section ("durability", "retry policy") but whose wording does
not appear in the body, and the two rankings are merged with reciprocal
rank fusion.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from ..config import Settings, get_settings

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    page INTEGER,
    heading TEXT NOT NULL,
    text TEXT NOT NULL,
    chars INTEGER NOT NULL,
    tokens_est INTEGER NOT NULL,
    ordinal INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    title,
    heading,
    text,
    tokenize='porter unicode61'
);
CREATE VIRTUAL TABLE IF NOT EXISTS headings_fts USING fts5(
    chunk_id UNINDEXED,
    title,
    heading,
    tokenize='porter unicode61'
);
"""

TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{1,}")
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "what",
    "when", "where", "which", "who", "why", "with", "does", "do", "can",
}


def connect(path: Path | None = None) -> sqlite3.Connection:
    settings = get_settings()
    path = path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def build_index(chunks: Iterable[dict[str, Any]], conn: sqlite3.Connection | None = None) -> int:
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute("DELETE FROM chunks")
        conn.execute("DELETE FROM chunks_fts")
        conn.execute("DELETE FROM headings_fts")
        rows = [
            (
                c["chunk_id"], c["doc_id"], c["source_id"], c["path"], c["title"],
                c.get("page"), c["heading"], c["text"], c["chars"], c["tokens_est"],
                c["ordinal"],
            )
            for c in chunks
        ]
        conn.executemany(
            "INSERT INTO chunks (chunk_id, doc_id, source_id, path, title, page, heading, text, chars, tokens_est, ordinal)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.executemany(
            "INSERT INTO chunks_fts (chunk_id, title, heading, text) VALUES (?, ?, ?, ?)",
            [(r[0], r[4], r[6], r[7]) for r in rows],
        )
        conn.executemany(
            "INSERT INTO headings_fts (chunk_id, title, heading) VALUES (?, ?, ?)",
            [(r[0], r[4], r[6]) for r in rows],
        )
        conn.commit()
        return len(rows)
    finally:
        if own:
            conn.close()


def build_from_file(settings: Settings | None = None) -> int:
    settings = settings or get_settings()
    chunks = [
        json.loads(line)
        for line in settings.chunks_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
    conn = connect(settings.db_path)
    try:
        return build_index(chunks, conn)
    finally:
        conn.close()


def query_terms(query: str) -> list[str]:
    seen: list[str] = []
    for match in TOKEN_RE.finditer(query.lower()):
        term = match.group(0)
        if term in STOPWORDS or len(term) < 2:
            continue
        if term not in seen:
            seen.append(term)
    return seen


def fts_match(query: str) -> str:
    terms = query_terms(query)
    if not terms:
        return '""'
    return " OR ".join(f'"{term}"' for term in terms)


def search(
    conn: sqlite3.Connection,
    query: str,
    table: str = "chunks_fts",
    k: int = 8,
) -> list[dict[str, Any]]:
    if table not in {"chunks_fts", "headings_fts"}:
        raise ValueError(f"unknown table: {table}")
    weights = "4.0, 2.0, 1.0" if table == "chunks_fts" else "4.0, 2.0"
    sql = (
        f"SELECT chunk_id, bm25({table}, {weights}) AS score FROM {table}"
        " WHERE {table} MATCH ? ORDER BY score LIMIT ?"
    ).format(table=table)
    try:
        rows = conn.execute(sql, (fts_match(query), k)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(row) for row in rows]


def rrf(lists: list[list[dict[str, Any]]], k: int = 60) -> list[dict[str, Any]]:
    scores: dict[str, float] = {}
    for ranking in lists:
        for rank, row in enumerate(ranking, start=1):
            scores[row["chunk_id"]] = scores.get(row["chunk_id"], 0.0) + 1.0 / (k + rank)
    return [
        {"chunk_id": chunk_id, "score": score}
        for chunk_id, score in sorted(scores.items(), key=lambda item: -item[1])
    ]


def hybrid_search(conn: sqlite3.Connection, query: str, k: int = 8) -> list[dict[str, Any]]:
    body = search(conn, query, "chunks_fts", k=k * 4)
    headings = search(conn, query, "headings_fts", k=k * 4)
    return rrf([body, headings])[:k]


def get_chunks(conn: sqlite3.Connection, chunk_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not chunk_ids:
        return {}
    placeholders = ",".join("?" for _ in chunk_ids)
    rows = conn.execute(
        f"SELECT * FROM chunks WHERE chunk_id IN ({placeholders})", chunk_ids
    ).fetchall()
    return {row["chunk_id"]: dict(row) for row in rows}


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) AS n, SUM(chars) AS chars FROM chunks").fetchone()
    by_source = conn.execute(
        "SELECT source_id, COUNT(*) AS n, SUM(chars) AS chars FROM chunks GROUP BY source_id ORDER BY source_id"
    ).fetchall()
    docs = conn.execute("SELECT COUNT(DISTINCT doc_id) AS n FROM chunks").fetchone()
    pdf = conn.execute("SELECT COUNT(*) AS n FROM chunks WHERE page IS NOT NULL").fetchone()
    return {
        "chunks": total["n"],
        "chars": total["chars"],
        "docs": docs["n"],
        "pdf_chunks": pdf["n"],
        "by_source": [dict(row) for row in by_source],
    }
