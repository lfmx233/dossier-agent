"""Retrieval baselines over the pinned 30-question set.

W0 only measures retrieval: a question counts as a hit when at least one
gold chunk is in the top k. Gold evidence is written as a quote, not as a
chunk id, so the dataset survives re-chunking; the quote is resolved
against the current index at evaluation time.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT, get_settings
from ..index import store

QUESTIONS_PATH = PROJECT_ROOT / "eval" / "questions.jsonl"
RESULTS_PATH = PROJECT_ROOT / "eval" / "results" / "baseline.json"
WHITESPACE_RE = re.compile(r"\s+")


def load_questions(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or QUESTIONS_PATH
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def normalize(text: str) -> str:
    return WHITESPACE_RE.sub(" ", text).strip().lower()


def resolve_gold(questions: list[dict[str, Any]], conn) -> dict[str, list[str]]:
    """Map each question to chunk ids by locating its evidence quotes."""
    chunks = conn.execute("SELECT chunk_id, text FROM chunks").fetchall()
    haystack = [(row["chunk_id"], normalize(row["text"])) for row in chunks]
    resolved: dict[str, list[str]] = {}
    for question in questions:
        ids: list[str] = []
        for item in question.get("gold_evidence") or question.get("evidence", []):
            quote = normalize(item["quote"])
            for chunk_id, text in haystack:
                if quote and quote in text and chunk_id not in ids:
                    ids.append(chunk_id)
        resolved[question["id"]] = ids
    return resolved


def score(
    questions: list[dict[str, Any]],
    gold: dict[str, list[str]],
    rankings: dict[str, list[str]],
    k: int,
) -> dict[str, float]:
    hits = 0
    recall_sum = 0.0
    mrr_sum = 0.0
    scored = [q for q in questions if q.get("answerable", True) and gold.get(q["id"])]
    for question in scored:
        expected = set(gold.get(question["id"], []))
        if not expected:
            continue
        top = rankings.get(question["id"], [])[:k]
        found = expected.intersection(top)
        if found:
            hits += 1
            recall_sum += len(found) / len(expected)
            first = min(top.index(chunk_id) for chunk_id in found)
            mrr_sum += 1.0 / (first + 1)
    n = len(scored) or 1
    return {"questions": len(scored), "hit@k": hits / n, "recall@k": recall_sum / n, "mrr@k": mrr_sum / n}


def run(k: int = 8, configs: list[str] | None = None) -> dict[str, Any]:
    settings = get_settings()
    questions = load_questions()
    conn = store.connect(settings.db_path)
    try:
        gold = resolve_gold(questions, conn)
        configs = configs or ["bm25_body", "bm25_heading", "bm25_hybrid"]
        unresolved = [
        q["id"] for q in questions if q.get("answerable", True) and not gold.get(q["id"])
    ]
        report: dict[str, Any] = {"k": k, "configs": {}, "unresolved": unresolved, "per_question": []}
        rankings_by_config: dict[str, dict[str, list[str]]] = {}
        for config in configs:
            rankings: dict[str, list[str]] = {}
            for question in questions:
                if not question.get("answerable", True):
                    continue
                query = question.get("en_query") or question["question"]
                if config == "bm25_body":
                    rows = store.search(conn, query, "chunks_fts", k=k)
                elif config == "bm25_heading":
                    rows = store.search(conn, query, "headings_fts", k=k)
                else:
                    rows = store.hybrid_search(conn, query, k=k)
                rankings[question["id"]] = [row["chunk_id"] for row in rows]
            rankings_by_config[config] = rankings
            report["configs"][config] = score(questions, gold, rankings, k)

        for question in questions:
            entry = {
                "id": question["id"],
                "type": question.get("type"),
                "answerable": question.get("answerable", True),
                "gold_chunks": gold.get(question["id"], []),
                "rankings": {c: rankings_by_config[c].get(question["id"], []) for c in configs},
            }
            report["per_question"].append(entry)

        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULTS_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        conn.close()


def print_report(report: dict[str, Any]) -> None:
    print(f"retrieval baseline @k={report['k']}")
    print(f"{'config':<16}{'hit@k':>8}{'recall@k':>10}{'mrr@k':>8}{'n':>5}")
    for name, metrics in report["configs"].items():
        print(
            f"{name:<16}{metrics['hit@k']:>8.3f}{metrics['recall@k']:>10.3f}"
            f"{metrics['mrr@k']:>8.3f}{metrics['questions']:>5}"
        )
