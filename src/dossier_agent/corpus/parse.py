"""Turn fetched MDX/PDF sources into normalized documents.

The parser keeps structure that retrieval needs: page numbers for PDFs,
heading paths for MDX, and enough surrounding text that a quoted claim can
be checked against the chunk it came from.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator

from ..config import Settings, get_settings

HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
IMPORT_RE = re.compile(r"^\s*(import|export)\s")
JSX_TAG_RE = re.compile(r"</?[A-Z][A-Za-z0-9.]*(?:\s[^>]*)?/?>")
HTML_TAG_RE = re.compile(
    r"</?(?:div|span|br|hr|img|p|a|strong|em|table|tr|td|th|thead|tbody|ul|ol|li|code|pre)(?:\s[^>]*)?/?>",
    re.I,
)
MDX_COMMENT_RE = re.compile(r"\{/\*.*?\*/\}", re.S)
LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]+\)")
FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
FENCE = chr(96) * 3


def _clean_text(text: str) -> str:
    """Strip MDX syntax while leaving code blocks untouched."""
    text = text.replace("\r\n", "\n")
    out: list[str] = []
    in_fence = False
    in_comment = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith(FENCE) or stripped.startswith("~~~"):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        if in_comment:
            if "*/}" in line:
                in_comment = False
                line = line.split("*/}", 1)[1]
            else:
                continue
        line = MDX_COMMENT_RE.sub("", line)
        if "{/*" in line:
            before, _, after = line.partition("{/*")
            if "*/}" in after:
                line = before + after.split("*/}", 1)[1]
            else:
                line = before
                in_comment = True
        if IMPORT_RE.match(line):
            continue
        line = JSX_TAG_RE.sub("", line)
        line = HTML_TAG_RE.sub("", line)
        line = LINK_RE.sub(lambda m: m.group(1), line)
        out.append(line)
    cleaned = "\n".join(out)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip() + "\n"


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group(1).split("\n"):
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, text[match.end():]


def split_sections(text: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append(
                {
                    "heading": " > ".join(title for _, title in stack),
                    "level": stack[-1][0] if stack else 0,
                    "text": body,
                }
            )
        buf.clear()

    for line in text.split("\n"):
        match = HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, match.group(2).strip()))
        else:
            buf.append(line)
    flush()
    if not sections:
        sections.append({"heading": "", "level": 0, "text": text.strip()})
    return sections


def parse_mdx(path: Path, source: dict[str, Any], relpath: str) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta, body = _frontmatter(raw)
    cleaned = _clean_text(body)
    title = meta.get("title") or ""
    if not title:
        for line in cleaned.split("\n"):
            if line.startswith("# "):
                title = line[2:].strip()
                break
    title = title or Path(relpath).stem.replace("-", " ").title()
    doc_id = f"{source['id']}:{relpath}"
    return {
        "doc_id": doc_id,
        "source_id": source["id"],
        "path": relpath,
        "title": title,
        "kind": "mdx",
        "text": cleaned,
        "sections": split_sections(cleaned),
        "meta": {"description": meta.get("description", "")},
    }


def parse_pdf(path: Path, source: dict[str, Any]) -> dict[str, Any]:
    import pymupdf as fitz

    doc_id = f"{source['id']}:{path.name}"
    sections: list[dict[str, Any]] = []
    toc_by_page: dict[int, str] = {}
    with fitz.open(path) as doc:
        toc = doc.get_toc(simple=True) or []
        for level, title, page in toc:
            if level <= 3:
                toc_by_page[page] = title.strip()
        for index, page in enumerate(doc, start=1):
            text = page.get_text("text").replace("\r\n", "\n")
            text = re.sub(r"[ \t]+\n", "\n", text)
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            if not text:
                continue
            sections.append(
                {
                    "heading": toc_by_page.get(index, f"page {index}"),
                    "level": 1,
                    "page": index,
                    "text": text,
                }
            )
    return {
        "doc_id": doc_id,
        "source_id": source["id"],
        "path": path.name,
        "title": source.get("title", path.stem),
        "kind": "pdf",
        "text": "\n\n".join(s["text"] for s in sections),
        "sections": sections,
        "meta": {"pages": len(sections)},
    }


def parse_all(force: bool = False) -> list[dict[str, Any]]:
    settings = get_settings()
    manifest = json.loads(settings.manifest_path.read_text(encoding="utf-8"))
    sources = {s["id"]: s for s in manifest["sources"]}
    files = [
        json.loads(line)
        for line in settings.files_path.read_text(encoding="utf-8").splitlines()
        if line
    ]

    docs: list[dict[str, Any]] = []
    for row in files:
        source = sources[row["source_id"]]
        if source["kind"] == "github":
            path = settings.raw_dir / row["source_id"] / row["path"]
            doc = parse_mdx(path, source, row["path"])
        else:
            path = settings.pdf_dir / f"{row['source_id']}.pdf"
            doc = parse_pdf(path, source)
        doc["sha256"] = row["sha256"]
        docs.append(doc)

    with settings.docs_path.open("w", encoding="utf-8", newline="\n") as fh:
        for doc in docs:
            fh.write(json.dumps(doc, ensure_ascii=False) + "\n")
    chars = sum(len(d["text"]) for d in docs)
    print(f"[parse] {len(docs)} documents, {chars:,} chars")
    return docs


def load_docs(settings: Settings | None = None) -> Iterator[dict[str, Any]]:
    settings = settings or get_settings()
    with settings.docs_path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)
