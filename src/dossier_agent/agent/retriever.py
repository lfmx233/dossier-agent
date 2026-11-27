"""Retrieval orchestration for one agent round.

Round 1 reranks 30 BM25 candidates down to 8 and expands neighbours.
Round 2 deliberately skips reranking and takes the top 6, per PLAN §9.6:
the second pass is for coverage, not for re-scoring the same evidence.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Sequence

from ..index import store
from ..retrieval.rerank import rerank

LEXICAL_REFUSAL_BM25 = -14.0
LEXICAL_REFUSAL_COVERAGE = 0.8

_COMPARISON_MARKERS = (
    " vs ",
    " versus ",
    "compare",
    "difference",
    "区别",
    "对比",
    "差别",
    "差多少",
    "两边",
)
_CONCEPT_RE = re.compile(r"\b[A-Z][A-Za-z0-9]{2,}\b")
_RESERVED_CONCEPTS = {
    "langgraph",
    "temporal",
    "llama",
    "python",
    "sdk",
    "api",
    "json",
    "sqlite",
    "http",
    "command",
}


def _is_comparison(question: str | None, queries: Sequence[str]) -> bool:
    text = " ".join([question or "", *queries]).lower()
    return any(marker in text for marker in _COMPARISON_MARKERS)


def _concept_terms(queries: Sequence[str]) -> list[str]:
    """Capitalised mechanism names worth a heading-only section lookup.

    Product names and common API verbs are skipped: the body query already
    covers them, while a compared mechanism such as Signal or Update may only
    appear in a Temporal section heading outside the body top 30.
    """
    seen: list[str] = []
    for query in queries:
        for term in _CONCEPT_RE.findall(query):
            key = term.lower()
            if key in _RESERVED_CONCEPTS or key in {item.lower() for item in seen}:
                continue
            seen.append(term)
    return seen[:3]


def _section_candidates(
    conn: sqlite3.Connection,
    queries: Sequence[str],
    question: str | None,
    *,
    k: int = 15,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Add heading-only candidates for compared mechanisms.

    Body BM25 is dominated by LangGraph when a query mixes products, so a
    Temporal section such as "Signal handlers" can fall outside the top 30
    even though its heading is an exact match. These rows are only candidates;
    the normal reranker still decides what enters the context.
    """
    if not _is_comparison(question, queries):
        return [], []
    terms = _concept_terms(queries)
    rows: list[dict[str, Any]] = []
    section_queries: list[str] = []
    for term in terms:
        query = f"{term} handlers"
        section_queries.append(query)
        for rank, row in enumerate(store.search(conn, query, "headings_fts", k=k), start=1):
            rows.append(
                {
                    "chunk_id": row["chunk_id"],
                    "score": 0.0,
                    "bm25": float(row["score"]),
                    "heading_rank": rank,
                    "expanded": True,
                }
            )
    return rows, section_queries


def gather(
    conn: sqlite3.Connection,
    queries: Sequence[str],
    *,
    question: str | None = None,
    round_no: int = 1,
    top_k: int = 8,
    use_rerank: bool = True,
    llm: Any = None,
    embedder: Any = None,
    vector_weight: float = 0.5,
) -> dict[str, Any]:
    warnings: list[str] = []
    vector_info: dict[str, Any] = {"enabled": embedder is not None, "indexed": False}
    query_vectors: list[Sequence[float]] | None = None
    if embedder is not None:
        stats = store.embedding_stats(conn)
        indexed = {str(item["model"]) for item in stats.get("models", [])}
        name = str(getattr(embedder, "name", "") or "")
        vector_info.update({"model": name, "weight": vector_weight})
        if name and name in indexed:
            try:
                query_vectors = [embedder.embed_query(query) for query in queries]
                vector_info["indexed"] = True
                vector_info["queries"] = len(query_vectors)
            except Exception as exc:  # a broken model must not kill the run
                warnings.append(f"向量查询失败，已回退 BM25：{exc}")
        else:
            available = ", ".join(sorted(indexed)) or "无"
            warnings.append(
                f"向量索引中没有模型 {name or '(未命名)'}（现有：{available}），已回退 BM25"
            )
    retrieve_kwargs: dict[str, Any] = {"k": 30}
    if query_vectors:
        retrieve_kwargs.update(
            {
                "query_vectors": query_vectors,
                "vector_weight": vector_weight,
                "vector_model": str(getattr(embedder, "name", "") or "") or None,
            }
        )
    candidates = store.retrieve(conn, list(queries), **retrieve_kwargs)
    expanded_queries: list[str] = []
    if round_no == 1:
        extra, expanded_queries = _section_candidates(conn, queries, question)
        seen = {row["chunk_id"] for row in candidates}
        for row in extra:
            if row["chunk_id"] not in seen:
                seen.add(row["chunk_id"])
                candidates.append(row)
    rerank_info: dict[str, Any] = {"used_llm": False, "reasons": []}
    selected_ids: list[str] = []
    if candidates and round_no == 1 and use_rerank and llm is not None and getattr(llm, "available", False):
        # store.retrieve returns rank and BM25 only. The reranker needs the
        # snippet text, so hydrate a throwaway copy; the stored candidate list
        # stays small enough for step_json.
        hydrated = store.get_chunks(conn, [str(row["chunk_id"]) for row in candidates])
        to_rank = [
            {
                **row,
                "title": hydrated.get(str(row["chunk_id"]), {}).get("title") or "",
                "heading": hydrated.get(str(row["chunk_id"]), {}).get("heading") or "",
                "text": hydrated.get(str(row["chunk_id"]), {}).get("text") or "",
            }
            for row in candidates
        ]
        result = rerank(" ".join(queries), to_rank, top_k=top_k, client=llm)
        selected_ids = [chunk_id for chunk_id in result.chunk_ids if chunk_id]
        rerank_info = {
            "used_llm": result.used_llm,
            "reasons": result.reasons,
        }
        if result.warning:
            warnings.append(result.warning)
    if not selected_ids:
        limit = top_k if round_no == 1 else 6
        selected_ids = [row["chunk_id"] for row in candidates[:limit]]
    return {
        "round": round_no,
        "queries": list(queries),
        "candidates": candidates,
        "selected_ids": selected_ids,
        "rerank": rerank_info,
        "expanded_queries": expanded_queries,
        "vector": vector_info,
        "warnings": warnings,
    }


def read_context(
    conn: sqlite3.Connection,
    selected_ids: Sequence[str],
    *,
    max_chunks: int = 12,
) -> list[dict[str, Any]]:
    return store.reading_context(conn, list(selected_ids), max_chunks=max_chunks)


def assess_answerability(
    conn: sqlite3.Connection,
    query: str,
    candidates: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Cheap pre-check used only on the no-LLM path.

    The W0 probe over 30 questions showed that the raw BM25 top score separates
    the five no-answer questions (-13.3 to -9.9) from the weakest answerable
    question (-14.4). Coverage alone does not: generic words such as
    "default" and "connection" inflate it for na-02. The threshold is
    corpus-specific and only a fallback; with an API key, semantic verification
    is the real gate.
    """
    terms = store.query_terms(query)
    if not terms or not candidates:
        return {"low": not candidates, "reason": "", "coverage": 0.0, "top_bm25": 0.0}
    best_coverage = 0.0
    chunks = store.get_chunks(conn, [row["chunk_id"] for row in candidates[:3]])
    for candidate in candidates[:3]:
        row = chunks.get(candidate["chunk_id"], {})
        haystack = " ".join(
            str(row.get(key) or "") for key in ("title", "heading", "text")
        ).lower()
        found = sum(1 for term in terms if term in haystack)
        best_coverage = max(best_coverage, found / len(terms))
    top_bm25 = float(candidates[0].get("bm25") or 0.0)
    # A high BM25 score alone is not enough to refuse: a short query made of
    # common terms can score above the threshold while every term is present
    # in the top chunk. Require low coverage as well.
    low = top_bm25 > LEXICAL_REFUSAL_BM25 and best_coverage < LEXICAL_REFUSAL_COVERAGE
    reason = ""
    if low:
        reason = (
            f"检索命中的最高词覆盖率为 {best_coverage:.0%}，低于 {LEXICAL_REFUSAL_COVERAGE:.0%}；"
            f"BM25 分数 {top_bm25:.1f} 高于无模型拒答阈值 {LEXICAL_REFUSAL_BM25:.1f}，"
            "没有足够接近的原文"
        )
    return {
        "low": low,
        "reason": reason,
        "coverage": round(best_coverage, 3),
        "top_bm25": round(top_bm25, 3),
    }
