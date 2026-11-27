"""SQLite storage, schema migrations and lexical retrieval.

Two FTS5 tables are kept: one over title+heading+body, one over
title+heading only. W0 showed that treating the heading index as an
independent RRF channel loses cross-document recall, so W1 uses it only
as a small bonus on chunks that already came back from the body index.

Neighbour expansion exists for reading context, not for citations: an
expanded chunk never gets a citation number unless the answer explicitly
quotes it.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import sys
from array import array
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..config import Settings, get_settings

SCHEMA_V1 = """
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

# The index is rebuilt from chunks.jsonl, so migrations only need to be
# additive and idempotent. A fresh database walks every entry in order.
SCHEMA_V2 = """
CREATE INDEX IF NOT EXISTS idx_chunks_doc_ordinal ON chunks(doc_id, ordinal);
"""

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    state_json TEXT NOT NULL DEFAULT '{}',
    budget_usd REAL NOT NULL DEFAULT 0.03,
    spent_usd REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    answer_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at);
CREATE TABLE IF NOT EXISTS steps (
    run_id TEXT NOT NULL REFERENCES runs(id),
    step_key TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    input_json TEXT,
    output_json TEXT,
    started_at TEXT,
    finished_at TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, step_key)
);
CREATE INDEX IF NOT EXISTS idx_steps_run ON steps(run_id, started_at);
CREATE TABLE IF NOT EXISTS llm_calls (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    step_key TEXT,
    model TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    response_json TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_llm_request ON llm_calls(run_id, request_hash);
CREATE INDEX IF NOT EXISTS idx_llm_run ON llm_calls(run_id, created_at);
"""

SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    chunk_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    norm REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_embeddings_model ON chunk_embeddings(model);
"""

SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    source_run_id TEXT,
    uses INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind, created_at);
CREATE INDEX IF NOT EXISTS idx_memories_run ON memories(source_run_id);
CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    claim_id TEXT,
    verdict TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_run ON feedback(run_id, created_at);
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, SCHEMA_V1),
    (2, SCHEMA_V2),
    (3, SCHEMA_V3),
    (4, SCHEMA_V4),
    (5, SCHEMA_V5),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]
SCHEMA = SCHEMA_V1

TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*|\d[\d,.]*")
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "what",
    "when", "where", "which", "who", "why", "with", "does", "do", "can",
}
RRF_K = 60


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations, then return the resulting version."""
    current = schema_version(conn)
    if current > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema {current} is newer than supported {SCHEMA_VERSION}"
        )
    for version, script in MIGRATIONS:
        if version <= current:
            continue
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
        current = version
    return current


def connect(path: Path | None = None) -> sqlite3.Connection:
    settings = get_settings()
    path = path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    migrate(conn)
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def build_index(chunks: Iterable[dict[str, Any]], conn: sqlite3.Connection | None = None) -> int:
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute("DELETE FROM chunks")
        conn.execute("DELETE FROM chunks_fts")
        conn.execute("DELETE FROM headings_fts")
        # W0-era tests create only SCHEMA_V1 before calling build_index, so
        # do not assume the optional embedding table exists.
        if _table_exists(conn, "chunk_embeddings"):
            conn.execute("DELETE FROM chunk_embeddings")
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
        term = match.group(0).rstrip(".,")
        if not term or term in STOPWORDS or len(term) < 2:
            continue
        if term not in seen:
            seen.append(term)
    return seen


def _fts_variants(term: str) -> list[str]:
    """Turn one query term into FTS5 phrases, including number variants.

    unicode61 splits "10,007" into 10 and 007 and "1.1.4" into 1, 1 and 4,
    so a plain quoted "10007" never matches a comma-formatted number. Emit
    both the compact and the tokenised form to cover how the corpus writes
    numbers.
    """
    if term[0].isdigit():
        digits = term.replace(",", "").replace(".", "")
        variants = [f'"{digits}"']
        parts = [part for part in re.split(r"[,.]", term) if part]
        if len(parts) > 1:
            variants.append(f'"{" ".join(parts)}"')
        if term.isdigit() and len(term) >= 4:
            grouped = f"{int(term):,}".replace(",", " ")
            variants.append(f'"{grouped}"')
        return variants
    return [f'"{term}"']


def fts_match(query: str) -> str:
    variants: list[str] = []
    for term in query_terms(query):
        for variant in _fts_variants(term):
            if variant not in variants:
                variants.append(variant)
    return " OR ".join(variants) if variants else '""'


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


def rrf(
    lists: list[list[dict[str, Any]]],
    k: int = RRF_K,
    weights: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """Weighted reciprocal rank fusion. Ties keep first-seen order."""
    if weights is not None and len(weights) != len(lists):
        raise ValueError("weights must match the number of rankings")
    scores: dict[str, float] = {}
    for index, ranking in enumerate(lists):
        weight = float(weights[index]) if weights is not None else 1.0
        for rank, row in enumerate(ranking, start=1):
            chunk_id = row["chunk_id"]
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + rank)
    return [
        {"chunk_id": chunk_id, "score": score}
        for chunk_id, score in sorted(scores.items(), key=lambda item: -item[1])
    ]


def pack_vector(values: Sequence[float]) -> bytes:
    """Pack a float32 vector without a NumPy runtime dependency."""
    data = array("f", (float(value) for value in values))
    if sys.byteorder != "little":
        data.byteswap()
    return data.tobytes()


def unpack_vector(blob: bytes, dim: int | None = None) -> list[float]:
    data = array("f")
    data.frombytes(blob)
    if sys.byteorder != "little":
        data.byteswap()
    values = data.tolist()
    if dim is not None and len(values) != dim:
        raise ValueError(f"embedding dim {len(values)} does not match stored dim {dim}")
    return values


def vector_norm(values: Sequence[float]) -> float:
    return math.sqrt(sum(float(value) * float(value) for value in values))


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("vectors must have the same dimension")
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    norm = vector_norm(a) * vector_norm(b)
    return dot / norm if norm else 0.0


def put_embeddings(
    conn: sqlite3.Connection,
    records: Iterable[dict[str, Any]],
    *,
    model: str,
    created_at: str,
) -> int:
    """Insert or replace normalized chunk embeddings for one model."""
    rows = []
    for record in records:
        values = [float(value) for value in record["vector"]]
        norm = vector_norm(values)
        if not values or norm == 0.0:
            raise ValueError(f"empty or zero embedding for {record.get('chunk_id')}")
        unit = [value / norm for value in values]
        rows.append(
            (
                str(record["chunk_id"]),
                model,
                len(unit),
                pack_vector(unit),
                1.0,
                created_at,
            )
        )
    if not rows:
        return 0
    conn.executemany(
        "INSERT INTO chunk_embeddings (chunk_id, model, dim, vector, norm, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(chunk_id) DO UPDATE SET model = excluded.model,"
        " dim = excluded.dim, vector = excluded.vector, norm = excluded.norm,"
        " created_at = excluded.created_at",
        rows,
    )
    conn.commit()
    return len(rows)


def vector_search(
    conn: sqlite3.Connection,
    query_vector: Sequence[float],
    *,
    k: int = 30,
    model: str | None = None,
) -> list[dict[str, Any]]:
    """Brute-force cosine search over the optional chunk_embeddings table.

    The corpus is 2.7k chunks, so a scan is cheaper and simpler than an ANN
    index. Vectors are stored L2-normalized; the dot product is the cosine.
    """
    if not _table_exists(conn, "chunk_embeddings"):
        return []
    selected = model
    if not selected:
        row = conn.execute(
            "SELECT model, COUNT(*) AS n FROM chunk_embeddings"
            " GROUP BY model ORDER BY n DESC, model LIMIT 1"
        ).fetchone()
        selected = str(row["model"]) if row else None
    if not selected:
        return []
    query = [float(value) for value in query_vector]
    qnorm = vector_norm(query)
    if not query or qnorm == 0.0:
        return []
    query = [value / qnorm for value in query]
    rows = conn.execute(
        "SELECT chunk_id, dim, vector FROM chunk_embeddings WHERE model = ?",
        (selected,),
    ).fetchall()
    scored: list[dict[str, Any]] = []
    for row in rows:
        dim = int(row["dim"])
        if dim != len(query):
            continue
        values = unpack_vector(row["vector"], dim)
        score = sum(a * b for a, b in zip(query, values))
        scored.append(
            {
                "chunk_id": row["chunk_id"],
                "score": score,
                "vector_score": score,
                "vector_model": selected,
            }
        )
    scored.sort(key=lambda item: (-item["score"], str(item["chunk_id"])))
    return scored[:k]


def embedding_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    if not _table_exists(conn, "chunk_embeddings"):
        return {"table": False, "models": [], "total": 0}
    rows = conn.execute(
        "SELECT model, COUNT(*) AS n, MIN(dim) AS dim, MAX(dim) AS max_dim"
        " FROM chunk_embeddings GROUP BY model ORDER BY model"
    ).fetchall()
    return {
        "table": True,
        "models": [dict(row) for row in rows],
        "total": sum(int(row["n"]) for row in rows),
    }


def retrieve(
    conn: sqlite3.Connection,
    queries: str | Sequence[str],
    k: int = 30,
    pool: int = 40,
    heading_weight: float = 0.15,
    query_vectors: Sequence[Sequence[float]] | None = None,
    vector_weight: float = 0.5,
    vector_model: str | None = None,
) -> list[dict[str, Any]]:
    """Retrieve candidates from BM25 and, optionally, a dense channel.

    Heading matches only reorder chunks that body search already found, so
    a heading never adds a candidate on its own. Each planner query keeps
    its lexical ranking; a query vector adds a parallel dense ranking and
    the two are merged with weighted RRF. Without query_vectors this is the
    W1/W8 lexical path, unchanged.
    """
    if isinstance(queries, str):
        queries = [queries]
    vectors = list(query_vectors or [])
    rankings: list[list[dict[str, Any]]] = []
    weights: list[float] = []
    for index, query in enumerate(queries):
        body = search(conn, query, "chunks_fts", k=pool)
        headings = search(conn, query, "headings_fts", k=pool)
        heading_rank = {row["chunk_id"]: rank for rank, row in enumerate(headings, start=1)}
        ranking = []
        for rank, row in enumerate(body, start=1):
            chunk_id = row["chunk_id"]
            score = 1.0 / (RRF_K + rank)
            h_rank = heading_rank.get(chunk_id)
            if h_rank is not None:
                score += heading_weight / (RRF_K + h_rank)
            ranking.append(
                {
                    "chunk_id": chunk_id,
                    "score": score,
                    "bm25": row["score"],
                    "heading_rank": h_rank,
                }
            )
        # RRF only sees rank, so the heading bonus must reorder the list
        # before fusion; otherwise the bonus would be computed and discarded.
        ranking.sort(key=lambda item: -item["score"])
        rankings.append(ranking)
        weights.append(1.0)
        if index < len(vectors):
            dense = vector_search(
                conn, vectors[index], k=pool, model=vector_model
            )
            for item in dense:
                item.setdefault("bm25", 0.0)
            if dense:
                rankings.append(dense)
                weights.append(float(vector_weight))
    fused = rrf(rankings, weights=weights)
    details: dict[str, dict[str, Any]] = {}
    for ranking in rankings:
        for item in ranking:
            detail = details.setdefault(item["chunk_id"], {})
            for key in ("bm25", "heading_rank", "vector_score", "vector_model"):
                if key in item and key not in detail:
                    detail[key] = item[key]
    merged: list[dict[str, Any]] = []
    for item in fused[:k]:
        row = {"chunk_id": item["chunk_id"], "score": item["score"]}
        row.update(details.get(item["chunk_id"], {}))
        merged.append(row)
    return merged


def hybrid_search(conn: sqlite3.Connection, query: str, k: int = 8) -> list[dict[str, Any]]:
    """W0 baseline fusion (body + heading as separate channels).

    Kept so `dossier eval baseline` still reproduces the numbers in
    docs/W0.md. New code should call retrieve() instead.
    """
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


def expand_neighbors(
    conn: sqlite3.Connection,
    chunk_ids: list[str],
    window: int = 1,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Return adjacent chunks from the same document, capped and deduped."""
    if not chunk_ids or limit <= 0:
        return []
    base = get_chunks(conn, chunk_ids)
    seen: set[str] = set(base)
    extras: dict[str, dict[str, Any]] = {}
    for chunk_id in chunk_ids:
        chunk = base.get(chunk_id)
        if chunk is None:
            continue
        rows = conn.execute(
            "SELECT * FROM chunks WHERE doc_id = ? AND ordinal BETWEEN ? AND ?"
            " ORDER BY ordinal",
            (chunk["doc_id"], chunk["ordinal"] - window, chunk["ordinal"] + window),
        ).fetchall()
        for row in rows:
            if row["chunk_id"] in seen:
                continue
            seen.add(row["chunk_id"])
            item = dict(row)
            item["expanded"] = True
            extras[row["chunk_id"]] = item
            if len(extras) >= limit:
                break
        if len(extras) >= limit:
            break
    return list(extras.values())


def reading_context(
    conn: sqlite3.Connection,
    chunk_ids: list[str],
    max_chunks: int = 12,
) -> list[dict[str, Any]]:
    """Selected evidence chunks plus neighbours, in document reading order."""
    base = get_chunks(conn, chunk_ids)
    originals = [base[cid] for cid in chunk_ids if cid in base]
    for item in originals:
        item["expanded"] = False
    room = max(0, max_chunks - len(originals))
    extras = expand_neighbors(conn, chunk_ids, window=1, limit=room)
    combined = originals + extras
    combined.sort(key=lambda row: (str(row["doc_id"]), int(row["ordinal"])))
    return combined[:max_chunks]


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) AS n, SUM(chars) AS chars FROM chunks").fetchone()
    by_source = conn.execute(
        "SELECT source_id, COUNT(*) AS n, SUM(chars) AS chars FROM chunks GROUP BY source_id ORDER BY source_id"
    ).fetchall()
    docs = conn.execute("SELECT COUNT(DISTINCT doc_id) AS n FROM chunks").fetchone()
    pdf = conn.execute("SELECT COUNT(*) AS n FROM chunks WHERE page IS NOT NULL").fetchone()
    return {
        "schema_version": schema_version(conn),
        "chunks": total["n"],
        "chars": total["chars"],
        "docs": docs["n"],
        "pdf_chunks": pdf["n"],
        "by_source": [dict(row) for row in by_source],
    }
