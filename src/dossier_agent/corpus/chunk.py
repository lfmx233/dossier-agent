"""Section-aware chunking with stable ids.

Chunks never cross a section boundary (a heading path is part of the
metadata and of the FTS row), and long sections are split on paragraph
boundaries with a small overlap so a claim near the seam stays retrievable.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterator

from ..config import Settings, get_settings
from .parse import load_docs

MAX_CHARS = 2400
MIN_CHARS = 360
OVERLAP_CHARS = 240
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def _doc_tag(doc_id: str) -> str:
    return hashlib.sha1(doc_id.encode("utf-8")).hexdigest()[:6]


def _readable(doc: dict[str, Any]) -> str:
    stem = doc["path"].replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    stem = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:24] or "doc"
    return f"{stem}-{_doc_tag(doc['doc_id'])}"


def _split_long(paragraph: str, limit: int) -> list[str]:
    if len(paragraph) <= limit:
        return [paragraph]
    pieces: list[str] = []
    current = ""
    for sentence in SENTENCE_RE.split(paragraph):
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= limit:
            current += " " + sentence
        else:
            pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    out: list[str] = []
    for piece in pieces:
        while len(piece) > limit:
            out.append(piece[:limit])
            piece = piece[limit:]
        if piece:
            out.append(piece)
    return out


def _pack(paragraphs: list[str], max_chars: int, min_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        for piece in _split_long(para, max_chars):
            if not current:
                current = piece
            elif len(current) + 2 + len(piece) <= max_chars:
                current += "\n\n" + piece
            else:
                chunks.append(current)
                tail = current[-OVERLAP_CHARS:] if len(current) >= min_chars else ""
                current = (tail + "\n\n" + piece).strip() if tail else piece
    if current:
        chunks.append(current)
    return chunks


def chunk_doc(doc: dict[str, Any]) -> Iterator[dict[str, Any]]:
    tag = _readable(doc)
    ordinal = 0
    for section in doc["sections"]:
        paragraphs = section["text"].split("\n\n")
        for text in _pack(paragraphs, MAX_CHARS, MIN_CHARS):
            text = text.strip()
            if len(text) < 40:
                continue
            chunk_id = f"{tag}-{ordinal:03d}"
            yield {
                "chunk_id": chunk_id,
                "doc_id": doc["doc_id"],
                "source_id": doc["source_id"],
                "path": doc["path"],
                "title": doc["title"],
                "page": section.get("page"),
                "heading": section["heading"],
                "text": text,
                "chars": len(text),
                "tokens_est": max(1, len(text) // 4),
                "ordinal": ordinal,
            }
            ordinal += 1


def chunk_all(force: bool = False) -> list[dict[str, Any]]:
    settings = get_settings()
    chunks: list[dict[str, Any]] = []
    for doc in load_docs(settings):
        chunks.extend(chunk_doc(doc))
    with settings.chunks_path.open("w", encoding="utf-8", newline="\n") as fh:
        for chunk in chunks:
            fh.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    total = sum(c["chars"] for c in chunks)
    print(f"[chunk] {len(chunks)} chunks, {total:,} chars, avg {total // max(1, len(chunks))} chars")
    return chunks


def load_chunks(settings: Settings | None = None) -> Iterator[dict[str, Any]]:
    settings = settings or get_settings()
    with settings.chunks_path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)
