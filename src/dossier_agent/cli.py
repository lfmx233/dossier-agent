"""Command line entry point.

W0 surface: fetch the pinned corpus, parse it, chunk it, index it, and run
the retrieval baseline. Later milestones add ask/serve on top of the same
pieces.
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
    print(f"[index] docs={info['docs']:,} chars={info['chars']:,}")
    return 0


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

    ev = sub.add_parser("eval", help="offline evaluation")
    ev_sub = ev.add_subparsers(dest="eval_command", required=True)
    baseline = ev_sub.add_parser("baseline", help="BM25 retrieval baseline")
    baseline.add_argument("--k", type=int, default=8)
    baseline.set_defaults(func=cmd_eval_baseline)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
