"""Retrieval-only comparison for the A4 dense channel.

This measures whether bge-small-en-v1.5 adds evidence that BM25 misses,
independent of answer generation. The output is a JSON artifact under
eval/results/ (gitignored), so a run can be reproduced without shipping
a 2.7k-row trace.

Usage:
    python -m dossier_agent.eval.vector_retrieval --k 8
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT, get_settings
from ..index import store
from ..retrieval.embed import FastEmbedder, get_embedder
from .baseline import load_questions, resolve_gold, score

RESULTS_PATH = PROJECT_ROOT / "eval" / "results" / "vector_retrieval.json"


def run(
    k: int = 8,
    *,
    pool_k: int = 30,
    out_path: Path | None = None,
    embedder: FastEmbedder | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    questions = load_questions()
    conn = store.connect(settings.db_path)
    try:
        gold = resolve_gold(questions, conn)
        embedder = embedder or get_embedder(required=True)
        stats = store.embedding_stats(conn)
        indexed = {model["model"] for model in stats.get("models", [])}
        if embedder.name not in indexed:
            raise RuntimeError(
                f"model {embedder.name!r} is not in the index; "
                f"run 'dossier index embed' first (indexed: {sorted(indexed)})"
            )

        rankings: dict[str, dict[str, list[str]]] = {
            "bm25_body": {},
            "bm25_retrieve": {},
            "vector": {},
            "hybrid": {},
            "bm25_body_30": {},
            "union30": {},
        }
        for question in questions:
            if not question.get("answerable", True):
                continue
            query = question.get("en_query") or question["question"]
            qid = question["id"]
            rankings["bm25_body"][qid] = [
                row["chunk_id"] for row in store.search(conn, query, "chunks_fts", k=k)
            ]
            rankings["bm25_retrieve"][qid] = [
                row["chunk_id"] for row in store.retrieve(conn, query, k=k)
            ]
            vector = embedder.embed_query(query)
            rankings["vector"][qid] = [
                row["chunk_id"]
                for row in store.vector_search(conn, vector, k=k, model=embedder.name)
            ]
            rankings["hybrid"][qid] = [
                row["chunk_id"]
                for row in store.retrieve(
                    conn,
                    query,
                    k=k,
                    query_vectors=[vector],
                    vector_model=embedder.name,
                )
            ]
            # union30 is a candidate pool, not a top-8 ranker: keep the BM25
            # order first, then append dense-only hits. It must be scored at
            # pool_k, otherwise the added candidates are invisible.
            lexical_pool = [
                row["chunk_id"]
                for row in store.search(conn, query, "chunks_fts", k=pool_k)
            ]
            dense_pool = [
                row["chunk_id"]
                for row in store.vector_search(
                    conn, vector, k=pool_k, model=embedder.name
                )
            ]
            rankings["bm25_body_30"][qid] = lexical_pool
            rankings["union30"][qid] = lexical_pool + [
                chunk_id for chunk_id in dense_pool if chunk_id not in lexical_pool
            ]

        configs = {
            name: score(questions, gold, per_question, k)
            for name, per_question in rankings.items()
            if name not in {"bm25_body_30", "union30"}
        }
        for name in ("bm25_body_30", "union30"):
            configs[name] = {
                **score(questions, gold, rankings[name], pool_k),
                "k": pool_k,
            }
        report: dict[str, Any] = {
            "k": k,
            "pool_k": pool_k,
            "model": embedder.name,
            "dim": embedder.dim,
            "indexed": stats,
            "configs": configs,
            "per_question": [
                {
                    "id": question["id"],
                    "type": question.get("type"),
                    "gold_chunks": gold.get(question["id"], []),
                    "rankings": {
                        name: per_question.get(question["id"], [])
                        for name, per_question in rankings.items()
                    },
                }
                for question in questions
                if question.get("answerable", True)
            ],
        }
        out_path = out_path or RESULTS_PATH
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return report
    finally:
        conn.close()


def print_report(report: dict[str, Any]) -> None:
    print(
        f"retrieval comparison top-{report['k']} / pool-{report['pool_k']}"
        f" model={report['model']}"
    )
    print(f"{'config':<18}{'k':>4}{'hit':>8}{'recall':>9}{'mrr':>8}{'n':>5}")
    for name, metrics in report["configs"].items():
        metric_k = metrics.get("k", report["k"])
        print(
            f"{name:<18}{metric_k:>4}{metrics['hit@k']:>8.3f}"
            f"{metrics['recall@k']:>9.3f}{metrics['mrr@k']:>8.3f}"
            f"{metrics['questions']:>5}"
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=8)
    parser.add_argument("--pool-k", dest="pool_k", type=int, default=30)
    parser.add_argument("--out", type=Path, default=RESULTS_PATH)
    args = parser.parse_args()
    report = run(args.k, pool_k=args.pool_k, out_path=args.out)
    print_report(report)
