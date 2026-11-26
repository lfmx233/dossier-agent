"""Retrieval orchestration for one agent round.

Round 1 reranks 30 BM25 candidates down to 8 and expands neighbours.
Round 2 deliberately skips reranking and takes the top 6, per PLAN §9.6:
the second pass is for coverage, not for re-scoring the same evidence.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Sequence

from ..index import store
from ..retrieval.rerank import rerank

LEXICAL_REFUSAL_BM25 = -14.0
LEXICAL_REFUSAL_COVERAGE = 0.8


def gather(
    conn: sqlite3.Connection,
    queries: Sequence[str],
    *,
    round_no: int = 1,
    top_k: int = 8,
    use_rerank: bool = True,
    llm: Any = None,
) -> dict[str, Any]:
    candidates = store.retrieve(conn, list(queries), k=30)
    warnings: list[str] = []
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
