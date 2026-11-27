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

        report: dict[str, Any] = {
            "k": k,
            "model": embedder.name,
            "dim": embedder.dim,
            "indexed": stats,
            "configs": {
                name: score(questions, gold, per_question, k)
                for name, per_question in rankings.items()
            },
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
    print(f"retrieval comparison @k={report['k']} model={report['model']}")
    print(f"{'config':<16}{'hit@k':>8}{'recall@k':>10}{'mrr@k':>8}{'n':>5}")
    for name, metrics in report["configs"].items():
        print(
            f"{name:<16}{metrics['hit@k']:>8.3f}{metrics['recall@k']:>10.3f}"
            f"{metrics['mrr@k']:>8.3f}{metrics['questions']:>5}"
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=8)
    parser.add_argument("--out", type=Path, default=RESULTS_PATH)
    args = parser.parse_args()
    report = run(args.k, out_path=args.out)
    print_report(report)
