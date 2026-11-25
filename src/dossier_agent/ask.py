"""W1 ask pipeline: retrieve -> rerank -> read -> cite.

The agent loop, planning, budgets and retries arrive in W2. This module is
the single-shot path that proves the retrieval and citation plumbing
works end to end, and it is the only place CLI ask calls.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .citations import extractive_answer
from .config import get_settings
from .index import store
from .llm.client import LLMClient
from .retrieval.rerank import rerank

CANDIDATE_K = 30
DEFAULT_TOP_K = 8
MAX_CONTEXT_CHUNKS = 12


def ask(
    query: str,
    *,
    top_k: int = DEFAULT_TOP_K,
    search_query: str | None = None,
    use_rerank: bool = True,
    client: LLMClient | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    settings = get_settings()
    db_path = db_path or settings.db_path
    if not Path(db_path).exists():
        raise FileNotFoundError(f"index not found at {db_path}; run: dossier index build")
    query = query.strip()
    if not query:
        raise ValueError("question is empty")
    search_query = (search_query or query).strip()
    if not store.query_terms(search_query):
        raise ValueError(
            "查询里没有可检索的英文词。配置 DEEPSEEK_API_KEY 让规划步骤改写，"
            "或加 --en-query \"english query\" 手动指定。"
        )

    conn = store.connect(Path(db_path))
    try:
        retrieve_started = time.perf_counter()
        candidates = store.retrieve(conn, search_query, k=CANDIDATE_K)
        retrieve_ms = int((time.perf_counter() - retrieve_started) * 1000)
        if not candidates:
            return {
                "mode": "no_evidence",
                "question": query,
                "search_query": search_query,
                "answer": "没有检索到相关原文。",
                "citations": [],
                "dropped": [],
                "warnings": [],
                "trace": {
                    "candidates": 0,
                    "timings_ms": {"retrieve": retrieve_ms, "rerank": 0, "total": int((time.perf_counter() - started) * 1000)},
                },
            }

        candidate_ids = [item["chunk_id"] for item in candidates]
        pool_map = store.get_chunks(conn, candidate_ids)
        pool = [pool_map[cid] for cid in candidate_ids if cid in pool_map]

        rerank_started = time.perf_counter()
        if use_rerank:
            ranked = rerank(query, pool, top_k=top_k, client=client)
            top_ids = [cid for cid in ranked.chunk_ids if cid in pool_map]
            rerank_warning = ranked.warning
            rerank_used = ranked.used_llm
            rerank_reasons = ranked.reasons
            rerank_tokens = ranked.response.total_tokens if ranked.response else 0
        else:
            top_ids = candidate_ids[:top_k]
            rerank_warning = None
            rerank_used = False
            rerank_reasons = {}
            rerank_tokens = 0
        rerank_ms = int((time.perf_counter() - rerank_started) * 1000)
        # Defensive: rerank must never invent ids, but keep the invariant explicit.
        top_ids = [cid for cid in dict.fromkeys(top_ids) if cid in pool_map][:top_k]

        evidence = [pool_map[cid] for cid in top_ids]
        context = store.reading_context(conn, top_ids, max_chunks=MAX_CONTEXT_CHUNKS)
        # Top-k hits first, then neighbour chunks. Input order is the rerank
        # order; extractive_answer only caps how many become citations.
        top_id_set = {chunk["chunk_id"] for chunk in evidence}
        answer_chunks = list(evidence)
        answer_chunks.extend(chunk for chunk in context if chunk["chunk_id"] not in top_id_set)
        warnings = [rerank_warning] if rerank_warning else []
        result = extractive_answer(
            search_query, answer_chunks, warnings=warnings, limit=MAX_CONTEXT_CHUNKS
        )
        result.update(
            {
                "question": query,
                "search_query": search_query,
                "trace": {
                    "candidates": len(candidates),
                    "headed_candidates": sum(1 for item in candidates if item.get("heading_rank")),
                    "top_k": len(top_ids),
                    "context_chunks": len(context),
                    "context_chunk_ids": [chunk["chunk_id"] for chunk in context],
                    "rerank": {
                        "used_llm": rerank_used,
                        "reasons": rerank_reasons,
                        "tokens": rerank_tokens,
                    },
                    "timings_ms": {
                        "retrieve": retrieve_ms,
                        "rerank": rerank_ms,
                        "total": int((time.perf_counter() - started) * 1000),
                    },
                },
            }
        )
        return result
    finally:
        conn.close()
