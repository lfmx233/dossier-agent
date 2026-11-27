"""Command line entry point.

W3 surface: build the pinned corpus and index, run or resume the agent
state machine, inspect a run, manage long-term memory and feedback, serve
the HTTP API and single-page UI, and score offline baselines.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from .config import PROJECT_ROOT, get_settings


def cmd_corpus_fetch(args: argparse.Namespace) -> int:
    from .corpus.fetch import fetch_all

    fetch_all(force=args.force)
    return 0


def cmd_corpus_parse(args: argparse.Namespace) -> int:
    from .corpus.parse import parse_all

    parse_all(force=args.force)
    return 0


def cmd_corpus_chunk(args: argparse.Namespace) -> int:
    from .corpus.chunk import chunk_all

    chunk_all(force=args.force)
    return 0


def cmd_corpus_build(args: argparse.Namespace) -> int:
    from .corpus.chunk import chunk_all
    from .corpus.fetch import fetch_all
    from .corpus.parse import parse_all

    fetch_all(force=args.force)
    parse_all(force=args.force)
    chunk_all(force=args.force)
    return 0


def cmd_corpus_stats(args: argparse.Namespace) -> int:
    from datetime import datetime

    from .corpus.chunk import load_chunks

    settings = get_settings()
    if not settings.chunks_path.exists():
        print(f"no chunks at {settings.chunks_path}; run: dossier corpus build", file=sys.stderr)
        return 1
    chunks = list(load_chunks(settings))
    by_source = Counter(c["source_id"] for c in chunks)
    chars = sum(c["chars"] for c in chunks)
    pages = sum(1 for c in chunks if c.get("page"))
    docs = [json.loads(line) for line in settings.docs_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    files = [json.loads(line) for line in settings.files_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "files": len(files),
        "bytes": sum(int(item.get("bytes") or 0) for item in files),
        "documents": len(docs),
        "document_chars": sum(len(item.get("text") or "") for item in docs),
        "chunks": len(chunks),
        "chunk_chars": chars,
        "avg_chunk_chars": round(chars / len(chunks), 1) if chunks else 0,
        "tokens_est": sum(c["tokens_est"] for c in chunks),
        "pdf_chunks": pages,
        "by_source": dict(sorted(by_source.items())),
    }
    if args.write:
        out = PROJECT_ROOT / "eval" / "corpus_stats.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out}")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"chunks      {payload['chunks']:,}")
        print(f"chars       {payload['chunk_chars']:,}")
        print(f"tokens est  {payload['tokens_est']:,}")
        print(f"pdf chunks  {payload['pdf_chunks']:,}")
        for name, count in payload["by_source"].items():
            print(f"  {name:<18}{count:,}")
    return 0


def cmd_index_build(args: argparse.Namespace) -> int:
    from .index.store import build_from_file, connect, stats

    count = build_from_file()
    conn = connect()
    try:
        info = stats(conn)
    finally:
        conn.close()
    print(f"[index] {count:,} chunks indexed at {get_settings().db_path}")
    print(f"[index] schema=v{info['schema_version']} docs={info['docs']:,} chars={info['chars']:,}")
    return 0


def cmd_index_embed(args: argparse.Namespace) -> int:
    import os
    from datetime import datetime, timezone

    from .index import store
    from .retrieval.embed import EmbeddingError, batched, embedding_input, get_embedder

    if args.backend:
        os.environ["DOSSIER_EMBED_BACKEND"] = args.backend
    if args.model:
        os.environ["DOSSIER_EMBED_MODEL"] = args.model
    if args.model_path:
        os.environ["DOSSIER_EMBED_MODEL_PATH"] = args.model_path
    if args.cache_dir:
        os.environ["DOSSIER_EMBED_CACHE"] = args.cache_dir
    if args.threads:
        os.environ["DOSSIER_EMBED_THREADS"] = str(args.threads)
    try:
        embedder = get_embedder(required=True)
    except EmbeddingError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    assert embedder is not None
    conn = store.connect()
    try:
        chunks = [
            dict(row)
            for row in conn.execute(
                "SELECT chunk_id, title, heading, text FROM chunks ORDER BY doc_id, ordinal"
            ).fetchall()
        ]
        if args.limit:
            chunks = chunks[: args.limit]
        if args.force:
            conn.execute("DELETE FROM chunk_embeddings WHERE model = ?", (embedder.name,))
            conn.commit()
        existing = {
            str(row["chunk_id"])
            for row in conn.execute(
                "SELECT chunk_id FROM chunk_embeddings WHERE model = ?", (embedder.name,)
            ).fetchall()
        }
        todo = [chunk for chunk in chunks if chunk["chunk_id"] not in existing]
        print(
            f"[embed] model={embedder.name} dim={embedder.dim} chunks={len(chunks):,}"
            f" existing={len(chunks) - len(todo):,} todo={len(todo):,}"
        )
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        written = 0
        for batch in batched(todo, args.batch_size):
            texts = [embedding_input(chunk) for chunk in batch]
            vectors = embedder.embed_passages(texts)
            written += store.put_embeddings(
                conn,
                [
                    {"chunk_id": chunk["chunk_id"], "vector": vector}
                    for chunk, vector in zip(batch, vectors)
                ],
                model=embedder.name,
                created_at=created_at,
            )
            print(f"[embed] {written:,}/{len(todo):,}")
    except (EmbeddingError, ValueError, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        info = store.embedding_stats(conn)
        conn.close()
    print(
        f"[embed] done total={info['total']:,} models="
        + ", ".join(f"{item['model']}({item['n']:,})" for item in info["models"])
    )
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from .ask import ask

    try:
        result = ask(
            args.question,
            top_k=args.k,
            search_query=args.en_query,
            use_rerank=not args.no_rerank,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(result["answer"])
    for warning in result.get("warnings") or []:
        print(f"\n[warning] {warning}")
    trace = result.get("trace") or {}
    timings = trace.get("timings_ms") or {}
    print(
        f"\n[candidates {trace.get('candidates', 0)} | top {trace.get('top_k', 0)}"
        f" | citations {len(result.get('citations') or [])}"
        f" | rerank_llm {str((trace.get('rerank') or {}).get('used_llm', False)).lower()}"
        f" | {timings.get('total', 0)} ms]"
    )
    return 0


def cmd_cite_check(args: argparse.Namespace) -> int:
    from .citations import check_citation
    from .index.store import connect, get_chunks

    conn = connect()
    try:
        chunk = get_chunks(conn, [args.chunk_id]).get(args.chunk_id)
    finally:
        conn.close()
    evidence = {args.chunk_id: chunk} if chunk else {}
    check = check_citation(args.chunk_id, args.quote, evidence)
    payload = {
        "chunk_id": check.chunk_id,
        "status": check.status,
        "reason": check.reason,
        "quote": check.quote,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if check.ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    from .agent.planner import PlannerError
    from .agent.runner import AgentRunner
    from .llm.client import LLMError
    from .retrieval.embed import EmbeddingError

    try:
        result = AgentRunner(
            search_query=args.en_query,
            use_rerank=not args.no_rerank,
            budget_usd=args.budget_usd,
            max_calls=args.max_calls,
            use_vector=args.vector,
        ).start(args.question)
    except (FileNotFoundError, ValueError, PlannerError, LLMError, KeyError, EmbeddingError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return _print_run(result, as_json=args.json)


def cmd_resume(args: argparse.Namespace) -> int:
    from .agent.planner import PlannerError
    from .agent.runner import AgentRunner
    from .llm.client import LLMError
    from .retrieval.embed import EmbeddingError

    try:
        result = AgentRunner(
            search_query=args.en_query,
            use_rerank=not args.no_rerank,
            use_vector=args.vector,
        ).resume(args.run_id, answer=args.answer)
    except (FileNotFoundError, ValueError, PlannerError, LLMError, KeyError, EmbeddingError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return _print_run(result, as_json=args.json)


def cmd_show(args: argparse.Namespace) -> int:
    from .agent.runner import show_run

    try:
        payload = show_run(args.run_id)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if payload is None:
        print(f"run not found: {args.run_id}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"run      {payload['id']}")
    print(f"status   {payload['status']}")
    print(f"question {payload['question']}")
    print(f"spent    $" + f"{payload['spent_usd']:.6f}")
    answer = payload.get("answer") or {}
    if answer:
        print("\n" + str(answer.get("answer") or ""))
        print(f"\nmode={answer.get('mode')} citations={len(answer.get('citations') or [])}")
    print("\nsteps")
    for step in payload.get("steps") or []:
        print(f"  {step['name']:<16}{step['status']:<10}{step['duration_ms']:>6} ms")
    print("\nllm calls")
    for call in payload.get("llm_calls") or []:
        print(
            f"  {call['model']:<16}{call['prompt_tokens']:>7} in"
            f"{call['completion_tokens']:>7} out  $" + f"{call['cost_usd']:.6f}"
            + f"  {call['latency_ms']:>6} ms"
        )
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api.server import app

    print(f"[serve] http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


def cmd_memory_list(args: argparse.Namespace) -> int:
    from .agent import memory
    from .index.store import connect

    conn = connect()
    try:
        rows = memory.list_memories(conn, kind=args.kind, query=args.query, limit=args.limit)
        counts = memory.counts(conn)
    finally:
        conn.close()
    if args.json:
        print(json.dumps({"items": rows, "counts": counts}, ensure_ascii=False, indent=2))
        return 0
    print("counts " + " ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    for row in rows:
        print(f"{row['id']}  {row['kind']:<12} {row['text']}")
    return 0


def cmd_memory_add(args: argparse.Namespace) -> int:
    from .agent import memory
    from .index.store import connect

    conn = connect()
    try:
        row = memory.add_memory(conn, args.kind, args.text, tags=args.tags)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(json.dumps(row, ensure_ascii=False))
    return 0


def cmd_memory_delete(args: argparse.Namespace) -> int:
    from .agent import memory
    from .index.store import connect

    conn = connect()
    try:
        deleted = memory.delete_memory(conn, args.memory_id)
    finally:
        conn.close()
    if not deleted:
        print(f"memory not found: {args.memory_id}", file=sys.stderr)
        return 1
    print(f"deleted {args.memory_id}")
    return 0


def cmd_feedback(args: argparse.Namespace) -> int:
    from .agent import memory
    from .agent.state import get_run
    from .index.store import connect

    conn = connect()
    try:
        if get_run(conn, args.run_id) is None:
            print(f"run not found: {args.run_id}", file=sys.stderr)
            return 1
        row = memory.record_feedback(
            conn, run_id=args.run_id, claim_id=args.claim_id, verdict=args.verdict, note=args.note
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(json.dumps(row, ensure_ascii=False))
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    from .agent.state import list_runs
    from .index.store import connect

    conn = connect()
    try:
        rows = list_runs(conn, limit=args.limit)
    finally:
        conn.close()
    for row in rows:
        print(
            f"{row['id']}  {row['status']:<16} $" + f"{row['spent_usd']:.6f}"
            + f"  {row['question'][:60]}"
        )
    return 0


def _print_run(result: dict, *, as_json: bool) -> int:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(result.get("answer") or "")
    for warning in result.get("warnings") or []:
        print(f"\n[warning] {warning}")
    cost = result.get("cost") or {}
    print(
        f"\n[run {result.get('run_id')} | mode {result.get('mode')}"
        f" | calls {cost.get('calls', 0)} | $" + f"{float(cost.get('cost_usd') or 0):.6f}"
        + f" | citations {len(result.get('citations') or [])}]"
    )
    return 0


def cmd_eval_answer(args: argparse.Namespace) -> int:
    from .eval.answer_baseline import run_set

    try:
        rows = run_set(
            args.config,
            limit=args.limit,
            question_id=args.question_id,
        )
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        print(
            f"{row['question_id']}  {row['config']}  claims={len(row['claims'])}"
            f"  citations={len(row['citations'])}  $" + f"{row['cost']['cost_usd']:.6f}"
        )
        print(f"  {row['answer'][:160]}")
    return 0


def cmd_eval_report(args: argparse.Namespace) -> int:
    from hashlib import sha256
    from pathlib import Path

    from .eval.baseline import QUESTIONS_PATH, load_questions
    from .eval.report import aggregate, render_markdown
    from .eval.runner import CONFIGS, run_eval
    from .llm.client import LLMClient

    configs = [item.strip() for item in args.configs.split(",") if item.strip()]
    unknown = [item for item in configs if item not in CONFIGS]
    if unknown:
        print(f"unknown config(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    questions = load_questions()
    if args.question_id:
        questions = [item for item in questions if item["id"] == args.question_id]
    if args.limit:
        questions = questions[: args.limit]
    if not questions:
        print("no questions selected", file=sys.stderr)
        return 2
    client = LLMClient()
    if not client.available:
        print("DEEPSEEK_API_KEY is not set; refusing to write a fake report", file=sys.stderr)
        return 1
    out = Path(args.out) if args.out else PROJECT_ROOT / "eval" / "report.md"
    rows_path = Path(args.rows) if args.rows else PROJECT_ROOT / "eval" / "results" / "rows.jsonl"

    def progress(config: str, index: int, total: int, row: dict) -> None:
        if row.get("error"):
            status = "error"
        elif row.get("judge_error"):
            status = "judge-error"
        elif row.get("score") is not None:
            status = f"score={row['score']}"
        else:
            status = "unjudged"
        print(
            f"[{config}] {index}/{total} {row.get('question_id')} {status} {row.get('latency_ms')}ms",
            file=sys.stderr,
        )

    command = "dossier eval report --configs " + ",".join(configs)
    if args.limit:
        command += f" --limit {args.limit}"
    if args.question_id:
        command += f" --question-id {args.question_id}"
    if args.no_judge:
        command += " --no-judge"
    try:
        rows = run_eval(
            configs,
            questions=questions,
            client=client,
            judge=not args.no_judge,
            rows_path=rows_path,
            fresh=args.fresh,
            progress=progress,
        )
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    report = aggregate(rows, questions, configs)
    markdown = render_markdown(
        report,
        rows,
        command=command,
        rows_path=str(rows_path),
        dataset_sha256=sha256(QUESTIONS_PATH.read_bytes()).hexdigest(),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown, encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"wrote {out}")
        for config, item in report["configs"].items():
            score = item.get("score_pct")
            score_text = "n/a" if score is None else f"{score:.1f}%"
            cite = item["citations"]["rate"]
            cite_text = "n/a" if cite is None else f"{cite:.1%}"
            print(
                f"  {config:<3} rows={item['rows']:<3} score={score_text:<7}"
                f" citations={cite_text:<7} errors={item['errors']} judge_errors={item['judge_errors']}"
            )
    errors = sum(item["errors"] + item["judge_errors"] for item in report["configs"].values())
    return 1 if errors else 0


def cmd_eval_baseline(args: argparse.Namespace) -> int:
    from .eval.baseline import print_report, run

    report = run(k=args.k)
    print_report(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dossier", description="Evidence-first long-document research agent")
    sub = parser.add_subparsers(dest="command", required=True)

    corpus = sub.add_parser("corpus", help="fetch, parse and chunk the pinned corpus")
    corpus_sub = corpus.add_subparsers(dest="corpus_command", required=True)

    fetch = corpus_sub.add_parser("fetch", help="download sources and record sha256")
    fetch.add_argument("--force", action="store_true", help="redownload even if cached")
    fetch.set_defaults(func=cmd_corpus_fetch)

    parse = corpus_sub.add_parser("parse", help="parse fetched files into docs.jsonl")
    parse.add_argument("--force", action="store_true")
    parse.set_defaults(func=cmd_corpus_parse)

    chunk = corpus_sub.add_parser("chunk", help="split documents into chunks.jsonl")
    chunk.add_argument("--force", action="store_true")
    chunk.set_defaults(func=cmd_corpus_chunk)

    build = corpus_sub.add_parser("build", help="fetch + parse + chunk")
    build.add_argument("--force", action="store_true")
    build.set_defaults(func=cmd_corpus_build)

    stats = corpus_sub.add_parser("stats", help="show chunk counts")
    stats.add_argument("--json", action="store_true")
    stats.add_argument("--write", action="store_true", help="write eval/corpus_stats.json")
    stats.set_defaults(func=cmd_corpus_stats)

    index = sub.add_parser("index", help="SQLite FTS5 index")
    index_sub = index.add_subparsers(dest="index_command", required=True)
    index_build = index_sub.add_parser("build", help="build the index from chunks.jsonl")
    index_build.set_defaults(func=cmd_index_build)
    index_embed = index_sub.add_parser("embed", help="build optional A4 chunk embeddings")
    index_embed.add_argument("--backend", default=None, help="embedding backend (fastembed)")
    index_embed.add_argument("--model", default=None, help="embedding model name")
    index_embed.add_argument("--model-path", dest="model_path", default=None, help="local ONNX snapshot")
    index_embed.add_argument("--cache-dir", dest="cache_dir", default=None)
    index_embed.add_argument("--threads", type=int, default=None)
    index_embed.add_argument("--batch-size", dest="batch_size", type=int, default=32)
    index_embed.add_argument("--force", action="store_true", help="rebuild embeddings for this model")
    index_embed.add_argument("--limit", type=int, default=None)
    index_embed.set_defaults(func=cmd_index_embed)

    ask = sub.add_parser("ask", help="ask one question against the index")
    ask.add_argument("question")
    ask.add_argument("--k", type=int, default=8, help="number of evidence chunks (default 8)")
    ask.add_argument("--en-query", dest="en_query", help="manual English search query")
    ask.add_argument("--no-rerank", action="store_true", help="skip LLM reranking")
    ask.add_argument("--json", action="store_true")
    ask.set_defaults(func=cmd_ask)

    cite = sub.add_parser("cite", help="citation checks")
    cite_sub = cite.add_subparsers(dest="cite_command", required=True)
    cite_check = cite_sub.add_parser("check", help="check one chunk_id/quote pair")
    cite_check.add_argument("--chunk-id", required=True)
    cite_check.add_argument("--quote", required=True)
    cite_check.set_defaults(func=cmd_cite_check)

    ev = sub.add_parser("eval", help="offline evaluation")
    ev_sub = ev.add_subparsers(dest="eval_command", required=True)
    baseline = ev_sub.add_parser("baseline", help="BM25 retrieval baseline")
    baseline.add_argument("--k", type=int, default=8)
    baseline.set_defaults(func=cmd_eval_baseline)

    answer = ev_sub.add_parser("answer", help="B0/B1 answer baselines")
    answer.add_argument("--config", choices=["b0", "b1"], required=True)
    answer.add_argument("--limit", type=int, default=None)
    answer.add_argument("--question-id", dest="question_id", default=None)
    answer.add_argument("--json", action="store_true")
    answer.set_defaults(func=cmd_eval_answer)

    report = ev_sub.add_parser("report", help="run 30 questions and write eval/report.md")
    report.add_argument("--configs", default="b0,b1,b2", help="comma-separated b0,b1,b2,a1,a2,a3,a4")
    report.add_argument("--limit", type=int, default=None)
    report.add_argument("--question-id", dest="question_id", default=None)
    report.add_argument("--no-judge", action="store_true", help="skip the judge and score columns")
    report.add_argument("--fresh", action="store_true", help="ignore and truncate the rows cache")
    report.add_argument("--out", default=None, help="report path (default eval/report.md)")
    report.add_argument("--rows", default=None, help="raw JSONL path (default eval/results/rows.jsonl)")
    report.add_argument("--json", action="store_true")
    report.set_defaults(func=cmd_eval_report)

    run_parser = sub.add_parser("run", help="run the agent on one question")
    run_parser.add_argument("question")
    run_parser.add_argument("--en-query", dest="en_query", help="manual English search query")
    run_parser.add_argument("--no-rerank", action="store_true")
    run_parser.add_argument("--budget-usd", dest="budget_usd", type=float, default=None)
    run_parser.add_argument("--max-calls", dest="max_calls", type=int, default=14)
    run_parser.add_argument("--vector", action="store_true", help="enable the optional dense channel")
    run_parser.add_argument("--json", action="store_true")
    run_parser.set_defaults(func=cmd_run)

    resume_parser = sub.add_parser("resume", help="resume a run after a crash")
    resume_parser.add_argument("run_id")
    resume_parser.add_argument("--answer", help="answer to a clarification question")
    resume_parser.add_argument("--en-query", dest="en_query", default=None)
    resume_parser.add_argument("--no-rerank", action="store_true")
    resume_parser.add_argument("--vector", action="store_true", help="enable the optional dense channel")
    resume_parser.add_argument("--json", action="store_true")
    resume_parser.set_defaults(func=cmd_resume)

    show_parser = sub.add_parser("show", help="inspect one run and its steps")
    show_parser.add_argument("run_id")
    show_parser.add_argument("--json", action="store_true")
    show_parser.set_defaults(func=cmd_show)

    runs_parser = sub.add_parser("runs", help="list recent runs")
    runs_parser.add_argument("--limit", type=int, default=20)
    runs_parser.set_defaults(func=cmd_runs)

    serve_parser = sub.add_parser("serve", help="serve the HTTP API and single-page UI")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--log-level", dest="log_level", default="info")
    serve_parser.set_defaults(func=cmd_serve)

    memory_parser = sub.add_parser("memory", help="long-term memory")
    memory_sub = memory_parser.add_subparsers(dest="memory_command", required=True)
    memory_list = memory_sub.add_parser("list", help="list memories")
    memory_list.add_argument("--kind", default=None)
    memory_list.add_argument("--query", default=None)
    memory_list.add_argument("--limit", type=int, default=50)
    memory_list.add_argument("--json", action="store_true")
    memory_list.set_defaults(func=cmd_memory_list)
    memory_add = memory_sub.add_parser("add", help="write one memory")
    memory_add.add_argument("kind", choices=["preference", "glossary", "correction", "lesson"])
    memory_add.add_argument("text")
    memory_add.add_argument("--tags", default="")
    memory_add.set_defaults(func=cmd_memory_add)
    memory_delete = memory_sub.add_parser("delete", help="delete one memory")
    memory_delete.add_argument("memory_id")
    memory_delete.set_defaults(func=cmd_memory_delete)

    feedback_parser = sub.add_parser("feedback", help="record a correction on a run")
    feedback_parser.add_argument("run_id")
    feedback_parser.add_argument("--claim-id", dest="claim_id", default=None)
    feedback_parser.add_argument("--verdict", default="incorrect", choices=["incorrect", "partial", "correct"])
    feedback_parser.add_argument("--note", default=None)
    feedback_parser.set_defaults(func=cmd_feedback)

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            # Captured output (CI, pipes) is UTF-8; an interactive console
            # keeps its own encoding because the code page may be GBK.
            encoding = None if stream.isatty() else "utf-8"
            stream.reconfigure(encoding=encoding, errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
