"""Claim/citation binding.

W1 implements the two programmatic checks from PLAN §11.2:
existence in the evidence pool and literal containment after
normalisation. The model-judged entailment check is W2, so a claim that
passes here is "literal" but not yet "supported" in the full sense.

Bad citations are dropped before an answer is rendered: an answer never
points at a chunk that was not retrieved, and never quotes text that is
not in that chunk.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

MIN_QUOTE_CHARS = 20
_WS_RE = re.compile(r"\s+")
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*|\d[\d,.]*")


def normalize_text(text: str) -> str:
    """Lowercase, NFKC, strip punctuation, collapse whitespace."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = _NON_WORD_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def is_literal(quote: str, text: str, min_chars: int = MIN_QUOTE_CHARS) -> bool:
    normalized = normalize_text(quote)
    if len(normalized) < min_chars:
        return False
    return normalized in normalize_text(text)


@dataclass
class CitationCheck:
    chunk_id: str
    quote: str
    status: str
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "supported"


@dataclass
class ClaimCheck:
    text: str
    citations: list[CitationCheck] = field(default_factory=list)
    status: str = "unsupported"
    reason: str = ""


def check_citation(
    chunk_id: str,
    quote: str,
    evidence: dict[str, dict[str, Any]],
) -> CitationCheck:
    chunk = evidence.get(chunk_id)
    if chunk is None:
        return CitationCheck(chunk_id, quote, "unsupported", "chunk 不在证据池")
    if not quote or not quote.strip():
        return CitationCheck(chunk_id, quote, "unsupported", "quote 为空")
    if not is_literal(quote, str(chunk.get("text", ""))):
        return CitationCheck(
            chunk_id, quote, "unsupported", "quote 不是 chunk 原文的子串"
        )
    return CitationCheck(chunk_id, quote, "supported")


def check_claim(claim: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> ClaimCheck:
    text = str(claim.get("text") or "")
    citations = claim.get("citations") or []
    result = ClaimCheck(text=text)
    if not citations:
        result.reason = "claim 没有引用"
        return result
    for citation in citations:
        chunk_id = str(citation.get("chunk_id") or "")
        quote = str(citation.get("quote") or "")
        result.citations.append(check_citation(chunk_id, quote, evidence))
    if all(item.ok for item in result.citations):
        result.status = "supported"
    else:
        failed = [item for item in result.citations if not item.ok]
        result.reason = failed[0].reason if failed else "unsupported"
    return result


def bind_claims(
    claims: Iterable[dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
) -> tuple[list[ClaimCheck], list[ClaimCheck]]:
    """Return (kept, dropped). Kept claims have every citation verified."""
    kept: list[ClaimCheck] = []
    dropped: list[ClaimCheck] = []
    for claim in claims:
        checked = check_claim(claim, evidence)
        (kept if checked.status == "supported" else dropped).append(checked)
    return kept, dropped


def _terms(query: str) -> list[str]:
    seen: list[str] = []
    for match in _TERM_RE.finditer(query.lower()):
        term = match.group(0).rstrip(".,")
        if term and term not in seen:
            seen.append(term)
    return seen


def _trim_window(text: str, start: int, limit: int) -> str:
    end = min(len(text), start + limit)
    if end < len(text):
        space = text.rfind(" ", start, end)
        if space > start + limit // 2:
            end = space
    return text[start:end].strip()


def best_quote(text: str, query: str, max_chars: int = 260) -> str:
    """Pick an exact substring of text that best covers the query terms.

    The returned string is sliced from the original chunk, so the literal
    check later does not depend on any reconstruction.
    """
    terms = _terms(query)
    parts = [part for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
    best = ""
    best_score = -1
    for index, part in enumerate(parts):
        lowered = part.lower()
        score = sum(1 for term in terms if term in lowered)
        if score > best_score:
            best_score = score
            best = part
    if not best:
        best = text
    quote = best.strip()
    if len(quote) < MIN_QUOTE_CHARS and parts:
        quote = " ".join(part.strip() for part in parts[:2]).strip()
    if len(quote) > max_chars:
        start = 0
        for term in terms:
            found = quote.lower().find(term)
            if found >= 0:
                start = max(0, found - max_chars // 3)
                break
        quote = _trim_window(quote, start, max_chars)
    return quote


_MAX_QUOTE_CONTEXT = 900
_BLOCK_SEP_RE = re.compile(r"\n[ \t]*\n")


def _blocks(text: str) -> list[tuple[int, int]]:
    """Return non-empty paragraph offsets, excluding separators."""
    blocks: list[tuple[int, int]] = []
    position = 0
    for match in _BLOCK_SEP_RE.finditer(text):
        if match.start() > position:
            blocks.append((position, match.start()))
        position = match.end()
    if position < len(text):
        blocks.append((position, len(text)))
    return blocks


def _block_at(blocks: Sequence[tuple[int, int]], offset: int) -> int:
    for index, (start, end) in enumerate(blocks):
        if start <= offset < end:
            return index
    return max(0, len(blocks) - 1)


def _is_code_block(text: str, bounds: tuple[int, int]) -> bool:
    block = text[bounds[0] : bounds[1]].lstrip()
    return block.startswith((chr(96) * 3, "~~~"))


def _window_around(
    text: str,
    quote_start: int,
    quote_end: int,
    *,
    left_bound: int,
    right_bound: int,
    max_chars: int,
) -> str:
    """Take up to max_chars around the quote, preferring complete words."""
    if quote_end - quote_start >= max_chars:
        return text[quote_start:quote_end][:max_chars].strip()
    budget = max_chars - (quote_end - quote_start)
    left = min(quote_start - left_bound, budget // 2)
    right = min(right_bound - quote_end, budget - left)
    if left + right < budget:
        left = min(quote_start - left_bound, budget - right)
    start = quote_start - left
    end = quote_end + right
    if start > left_bound:
        space = text.rfind(" ", start, quote_start)
        if space >= left_bound:
            start = space + 1
    if end < right_bound:
        space = text.find(" ", end, right_bound)
        if space != -1:
            end = space
    return text[start:end].strip()


def expand_quote(text: str, quote: str, *, max_chars: int = _MAX_QUOTE_CONTEXT) -> str:
    """Grow a quote to the paragraph that contains it, plus adjacent prose.

    A model often quotes the one sentence that contains a number, leaving out
    the subject, the list lead-in, or the consequence in the next paragraph.
    The verifier then correctly marks the claim weak. This function returns a
    longer exact substring of the same chunk: the containing paragraph, with
    one neighbouring non-code paragraph on each side when it fits. It never
    reconstructs text, so the literal check still applies unchanged.
    """
    if not quote:
        return quote
    quote_start = text.find(quote)
    if quote_start < 0:
        return quote
    quote_end = quote_start + len(quote)
    blocks = _blocks(text)
    if not blocks:
        return quote
    first = _block_at(blocks, quote_start)
    last = _block_at(blocks, max(quote_start, quote_end - 1))
    left = blocks[first][0]
    right = blocks[last][1]

    previous = first - 1
    while previous >= 0 and _is_code_block(text, blocks[previous]):
        previous -= 1
    if previous >= 0 and right - blocks[previous][0] <= max_chars:
        left = blocks[previous][0]

    following = last + 1
    while following < len(blocks) and _is_code_block(text, blocks[following]):
        following += 1
    if following < len(blocks) and blocks[following][1] - left <= max_chars:
        right = blocks[following][1]

    if right - left <= max_chars:
        return text[left:right].strip()
    return _window_around(
        text,
        quote_start,
        quote_end,
        left_bound=left,
        right_bound=right,
        max_chars=max_chars,
    )


def source_label(chunk: dict[str, Any]) -> str:
    title = chunk.get("title") or ""
    heading = chunk.get("heading") or ""
    path = chunk.get("path") or ""
    label = f"{title} > {heading}" if heading and heading != title else title
    if chunk.get("page"):
        return f"{label}（{path}, p.{chunk['page']}）"
    return f"{label}（{path}）" if path else label


def extractive_answer(
    query: str,
    chunks: Sequence[dict[str, Any]],
    *,
    warnings: Sequence[str] = (),
    limit: int | None = None,
) -> dict[str, Any]:
    """Build a cited answer from retrieved chunks without an LLM.

    This is the W1 acceptance path: every quote is an exact chunk
    substring, and every citation points at a chunk in the evidence pool.
    Input order is preserved (it carries the rerank order); `limit` keeps
    the citation list bounded when the caller also supplies neighbours.
    """
    evidence = {str(chunk["chunk_id"]): chunk for chunk in chunks}
    candidates: list[tuple[dict[str, Any], str]] = []
    for chunk in chunks:
        quote = best_quote(str(chunk.get("text", "")), query)
        if not quote:
            continue
        candidates.append((chunk, quote))
    if limit is not None and limit > 0:
        candidates = candidates[:limit]
    claims = [
        {
            "text": quote,
            "citations": [{"chunk_id": chunk["chunk_id"], "quote": quote}],
        }
        for chunk, quote in candidates
    ]
    kept, dropped = bind_claims(claims, evidence)
    citations: list[dict[str, Any]] = []
    lines: list[str] = []
    for index, claim in enumerate(kept, start=1):
        citation = claim.citations[0]
        chunk = evidence[citation.chunk_id]
        citations.append(
            {
                "n": index,
                "chunk_id": citation.chunk_id,
                "quote": citation.quote,
                "title": chunk.get("title"),
                "heading": chunk.get("heading"),
                "path": chunk.get("path"),
                "page": chunk.get("page"),
                "source_id": chunk.get("source_id"),
                "expanded": bool(chunk.get("expanded")),
                "source": source_label(chunk),
            }
        )
        lines.append(f"[{index}] {citation.quote}\n    — {source_label(chunk)}")
    if lines:
        answer = "以下为检索到的原文片段，未做归纳：\n\n" + "\n\n".join(lines)
    else:
        answer = "没有找到可引用的原文。"
    return {
        "mode": "extractive",
        "answer": answer,
        "citations": citations,
        "dropped": [
            {
                "text": claim.text,
                "reason": claim.reason,
                "citations": [
                    {"chunk_id": c.chunk_id, "status": c.status, "reason": c.reason}
                    for c in claim.citations
                ],
            }
            for claim in dropped
        ],
        "warnings": list(warnings),
    }
