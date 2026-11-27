"""Run the 30-question evaluation set across B0/B1/B2 and ablations.

Rows are appended to a JSONL file after every question, so an interrupted
(or budget-stopped) run can be resumed without paying for the same answer
twice. The report is generated from the rows, never from hard-coded values.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from ..agent.runner import AgentRunner
from ..index import store
from ..llm.client import LLMClient, LLMError
from .answer_baseline import run as run_baseline
from .baseline import load_questions
from .judge import judge_answer

CONFIGS = ("b0", "b1", "b2", "a1", "a2", "a3", "a4")
AGENT_CONFIGS = {"b2", "a1", "a2", "a3", "a4"}
AGENT_OPTIONS = {
    "b2": {},
    "a1": {"verify_semantics": False},
    "a2": {"use_rerank": False},
    "a3": {"use_memory": False},
    "a4": {"use_vector": True},
}


def run_eval(
    configs: Sequence[str] = CONFIGS[:3],
    *,
    questions: Sequence[dict[str, Any]] | None = None,
    client: Any = None,
    judge_client: Any = None,
    judge: bool = True,
    db_path: Path | str | None = None,
    rows_path: Path | str | None = None,
    fresh: bool = False,
    progress: Callable[[str, int, int, dict[str, Any]], None] | None = None,
    embedder: Any = None,
) -> list[dict[str, Any]]:
    """Run the selected configs sequentially and return one row per question."""
    configs = list(configs)
    unknown = [item for item in configs if item not in CONFIGS]
    if unknown:
        raise ValueError(f"unknown config(s): {', '.join(unknown)}")
    if "a4" in configs and embedder is None:
        from ..retrieval.embed import get_embedder

        embedder = get_embedder(required=True)
    questions = list(questions or load_questions())
    if not questions:
        raise ValueError("no questions selected")
    client = client or LLMClient()
    if not getattr(client, "available", False):
        raise LLMError("DEEPSEEK_API_KEY is not set; evaluation needs a live model")
    judge_client = judge_client or client
    if judge and not getattr(judge_client, "available", False):
        raise LLMError("DEEPSEEK_API_KEY is not set; the judge needs a live model")

    rows_file = Path(rows_path) if rows_path else None
    if rows_file is not None:
        rows_file.parent.mkdir(parents=True, exist_ok=True)
        if fresh:
            rows_file.write_text("", encoding="utf-8")
    existing = _load_rows(rows_file) if rows_file is not None and not fresh else []
    existing_by_key = {(row.get("config"), row.get("question_id")): row for row in existing}

    conn = store.connect(db_path)
    results: list[dict[str, Any]] = []
    try:
        for config in configs:
            for index, question in enumerate(questions, start=1):
                key = (config, question["id"])
                if key in existing_by_key and not existing_by_key[key].get("error"):
                    row = existing_by_key[key]
                    results.append(row)
                    if progress:
                        progress(config, index, len(questions), row)
                    continue
                row = _run_one(
                    config,
                    question,
                    client=client,
                    judge_client=judge_client,
                    judge=judge,
                    conn=conn,
                    db_path=db_path,
                    embedder=embedder,
                )
                results.append(row)
                if rows_file is not None:
                    with rows_file.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                        handle.flush()
                if progress:
                    progress(config, index, len(questions), row)
    finally:
        conn.close()
    return results


def _run_one(
    config: str,
    question: dict[str, Any],
    *,
    client: Any,
    judge_client: Any,
    judge: bool,
    conn: Any,
    db_path: Path | str | None,
    embedder: Any = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    prediction: dict[str, Any] | None = None
    error: str | None = None
    try:
        if config in {"b0", "b1"}:
            prediction = run_baseline(
                config,
                question,
                client=client,
                conn=conn,
                db_path=db_path,
            )
        else:
            options = dict(AGENT_OPTIONS[config])
            use_vector = bool(options.pop("use_vector", False))
            runner = AgentRunner(
                db_path=db_path,
                client=client,
                search_query=question.get("en_query") or None,
                plan_with_query=True,
                use_rerank=options.pop("use_rerank", True),
                verify_semantics=options.pop("verify_semantics", True),
                write_memory=False,
                use_vector=use_vector,
                embedder=embedder if use_vector else None,
                **options,
            )
            prediction = runner.start(question["question"])
    except Exception as exc:  # one bad question must not kill a 30-question run
        error = str(exc)
    latency_ms = int((time.perf_counter() - started) * 1000)

    answer = str((prediction or {}).get("answer") or "")
    claims = (prediction or {}).get("claims") or []
    citations = (prediction or {}).get("citations") or []
    mode = str((prediction or {}).get("mode") or config)
    system_refused = mode == "refused"
    system_clarified = mode == "clarify"
    cost = _normalise_cost((prediction or {}).get("cost"))
    judge_result: dict[str, Any] | None = None
    judge_error: str | None = None
    if judge and error is None:
        try:
            judge_result = judge_answer(
                question,
                {
                    "answer": answer,
                    "claims": claims,
                    "citations": citations,
                    "mode": mode,
                },
                client=judge_client,
            )
        except Exception as exc:
            judge_error = str(exc)

    refused: bool | None
    clarified: bool | None
    if judge_result is not None:
        refused = bool(judge_result.get("refused"))
        clarified = bool(judge_result.get("clarified"))
    elif config in AGENT_CONFIGS:
        refused = system_refused
        clarified = system_clarified
    else:
        refused = None
        clarified = None

    return {
        "config": config,
        "question_id": question["id"],
        "type": question.get("type"),
        "question": question.get("question"),
        "answerable": bool(question.get("answerable", True)),
        "needs_clarification": bool(question.get("needs_clarification")),
        "answer": answer,
        "mode": mode,
        "run_id": (prediction or {}).get("run_id"),
        "claims": len(claims),
        "citations": [
            {
                "chunk_id": str(item.get("chunk_id") or ""),
                "status": str(item.get("status") or "unknown"),
            }
            for item in citations
            if isinstance(item, dict)
        ],
        "system_refused": system_refused,
        "system_clarified": system_clarified,
        "refused": refused,
        "clarified": clarified,
        "score": judge_result.get("score") if judge_result else None,
        "score_reason": judge_result.get("reason") if judge_result else None,
        "score_missing": judge_result.get("missing") if judge_result else None,
        "judge": judge_result,
        "judge_error": judge_error,
        "error": error,
        "cost": cost,
        "judge_cost": _normalise_cost((judge_result or {}).get("cost")),
        "latency_ms": latency_ms,
        "warnings": (prediction or {}).get("warnings") or [],
    }


def _normalise_cost(value: Any) -> dict[str, Any]:
    value = value or {}
    return {
        "calls": int(value.get("calls") or 0),
        "prompt_tokens": int(value.get("prompt_tokens") or 0),
        "completion_tokens": int(value.get("completion_tokens") or 0),
        "cost_usd": float(value.get("cost_usd") or 0.0),
    }


def _load_rows(path: Path | None) -> list[dict[str, Any]]:
    if path is None or not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows
