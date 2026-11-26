"""Three-step claim verification.

1. The cited chunk must be in the evidence pool.
2. The quote must be a normalised substring of that chunk.
3. The model must say the quote supports the claim (yes / partial / no).

Without an API key the third step is skipped; claims stay "weak" and the
answer is explicitly labelled as literal-only. The no-answer path is then
guarded by the lexical pre-check in retriever.assess_answerability.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from ..citations import check_claim, normalize_text
from ..llm.client import LLMError

VERIFY_SYSTEM = """You are a strict citation verifier.
For each item, decide whether at least one of its supplied quotes alone supports the claim.
Return one JSON object: {"verdicts": [{"id": 0, "verdict": "yes|partial|no", "reason": "one short Chinese sentence"}]}.
- yes: one quote (using its table mapping only for column/row alignment) alone entails the claim.
- partial: the quotes are related but none alone establishes the whole claim.
- no: none of the quotes supports the claim, or they state something different.
A "table mapping" line, when present, is derived from the same chunk and only maps row values to column headers. Use it to read the quote; never treat it as a second quote or as evidence for a fact the quote does not state.
Do not use outside knowledge. Judge only the supplied quotes and their table mappings."""


def verify(
    claims: Sequence[dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
    sub_questions: Sequence[str],
    *,
    llm: Any = None,
    semantic: bool = True,
) -> dict[str, Any]:
    checked = []
    literal_ok: list[bool] = []
    normalized: list[dict[str, Any]] = []
    for claim in claims:
        result = check_claim(claim, evidence)
        literal_ok.append(result.status == "supported")
        checked.append(result)
        covers = [
            int(value)
            for value in (claim.get("covers") or [])
            if isinstance(value, int) and 0 <= value < max(1, len(sub_questions))
        ]
        normalized.append(
            {
                "text": claim.get("text") or "",
                "covers": covers,
                "citations": claim.get("citations") or [],
            }
        )
    if normalized and all(not item["covers"] for item in normalized):
        all_indexes = list(range(len(sub_questions) or 1))
        for item in normalized:
            item["covers"] = all_indexes

    verdicts: dict[int, dict[str, str]] = {}
    semantic_checked = False
    warnings: list[str] = []
    eligible = [index for index, ok in enumerate(literal_ok) if ok]
    if eligible and not semantic:
        warnings.append("消融：关闭语义核验，结论仅保留字面证据")
    elif eligible and llm is not None and getattr(llm, "available", False):
        try:
            data, _ = llm.chat_json(
                [
                    {"role": "system", "content": VERIFY_SYSTEM},
                    {"role": "user", "content": _user_prompt(normalized, eligible, evidence)},
                ],
                max_tokens=900,
            )
            verdicts = _parse_verdicts(data)
            semantic_checked = bool(verdicts)
            if not verdicts:
                warnings.append("语义核验未返回可解析的判断，结论降级为仅字面核验")
        except LLMError as exc:
            warnings.append(f"语义核验调用失败，结论降级为仅字面核验：{exc}")
    elif eligible:
        warnings.append("未配置 DEEPSEEK_API_KEY，结论只做了字面核验，未判断语义蕴含")

    output_claims: list[dict[str, Any]] = []
    supported = 0
    weak = 0
    unsupported = 0
    for index, claim in enumerate(normalized):
        base = checked[index]
        citations = [
            {
                "chunk_id": item.chunk_id,
                "quote": item.quote,
                "status": item.status,
                "reason": item.reason,
            }
            for item in base.citations
        ]
        if not literal_ok[index]:
            status = "unsupported"
            reason = base.reason or "引用未通过字面核验"
        elif not semantic_checked:
            status = "weak"
            reason = "仅通过字面核验，未做语义判断"
        else:
            verdict = verdicts.get(index, {})
            label = verdict.get("verdict", "no")
            reason = verdict.get("reason", "模型未返回该条判断")
            if label == "yes":
                status = "supported"
            elif label == "partial":
                status = "weak"
            else:
                status = "unsupported"
        if status == "supported":
            supported += 1
        elif status == "weak":
            weak += 1
        else:
            unsupported += 1
        output_claims.append(
            {
                "text": claim["text"],
                "covers": claim["covers"],
                "citations": citations,
                "status": status,
                "reason": reason,
            }
        )

    total = len(output_claims) or 1
    total_sub = len(sub_questions) or 1
    covered: set[int] = set()
    for claim in output_claims:
        if claim["status"] == "supported" or (not semantic_checked and claim["status"] == "weak"):
            covered.update(claim["covers"])
    coverage = len(covered) / total_sub
    supported_ratio = supported / total
    if semantic_checked:
        passed = supported > 0 and supported_ratio >= 0.7 and coverage >= 0.6
    else:
        passed = (supported + weak) > 0 and coverage >= 0.4
    missing = [
        sub_questions[index]
        for index in range(total_sub)
        if index not in covered
    ]
    return {
        "claims": output_claims,
        "supported": supported,
        "weak": weak,
        "unsupported": unsupported,
        "supported_ratio": round(supported_ratio, 3),
        "coverage": round(coverage, 3),
        "passed": passed,
        "semantic_checked": semantic_checked,
        "missing": missing,
        "warnings": warnings,
    }


def _user_prompt(
    claims: Sequence[dict[str, Any]],
    eligible: Sequence[int],
    evidence: dict[str, dict[str, Any]] | None = None,
) -> str:
    lines = []
    for index in eligible:
        claim = claims[index]
        rendered_quotes = []
        for number, citation in enumerate(claim["citations"], start=1):
            if not isinstance(citation, dict):
                continue
            quote = str(citation.get("quote") or "")
            rendered_quotes.append(f"quote {number}: {quote}")
            mapping = _table_mapping(citation, evidence or {})
            if mapping:
                rendered_quotes.append(f"quote {number} table mapping: {mapping}")
        lines.append(f"[{index}] claim: {claim['text']}\n" + "\n".join(rendered_quotes) + "\n")
    return "\n".join(lines)


_MODEL_HEADER_RE = re.compile(r"^\d+(?:\.\d+)?[BM]$", re.IGNORECASE)
_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 /_-]*$")


def _parse_table(text: str) -> tuple[list[str], list[tuple[str, list[str]]]] | None:
    """Find a flattened table with a short model-size header.

    PDF extraction often emits a table as one cell per line, losing the grid:
    '8B / 70B / 405B / Layers / 32 / 80 / 126 ...'. We only need the
    header and the row values to restore the column mapping for the verifier.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for width in range(4, 1, -1):
        for start in range(len(lines) - width + 1):
            header = lines[start : start + width]
            if not all(_MODEL_HEADER_RE.match(item) for item in header):
                continue
            rows = _parse_table_rows(lines[start + width :], width)
            if len(rows) >= 2:
                return header, rows
    return None


def _parse_table_rows(lines: Sequence[str], width: int) -> list[tuple[str, list[str]]]:
    rows: list[tuple[str, list[str]]] = []
    index = 0
    while index < len(lines):
        label = lines[index]
        if not _LABEL_RE.match(label) or len(label) > 40:
            break
        values: list[str] = []
        cursor = index + 1
        while cursor < len(lines) and len(values) < width:
            value = lines[cursor]
            if values and _looks_like_label(value):
                break
            if len(value) > 40:
                break
            values.append(value)
            cursor += 1
        if not values:
            break
        rows.append((label, values))
        index = cursor
    return rows


def _looks_like_label(value: str) -> bool:
    return bool(_LABEL_RE.match(value)) and (" " in value or "/" in value)


def _table_mapping(citation: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> str:
    chunk = evidence.get(str(citation.get("chunk_id") or ""))
    quote = str(citation.get("quote") or "")
    if not chunk or not quote:
        return ""
    table = _parse_table(str(chunk.get("text") or ""))
    if table is None:
        return ""
    header, rows = table
    normalized_quote = normalize_text(quote)
    matched = [
        (label, values)
        for label, values in rows
        if normalize_text(label) in normalized_quote
    ]
    if not matched:
        return ""
    parts = [f"columns: {' | '.join(header)}"]
    for label, values in matched:
        cells = [f"{value} ({column})" for value, column in zip(values, header)]
        parts.append(f"{label}: {', '.join(cells)}")
    return "; ".join(parts)


def _parse_verdicts(data: Any) -> dict[int, dict[str, str]]:
    items = data.get("verdicts") if isinstance(data, dict) else data
    result: dict[int, dict[str, str]] = {}
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        label = str(item.get("verdict") or "").lower()
        if label not in {"yes", "partial", "no"}:
            label = "no"
        result[index] = {
            "verdict": label,
            "reason": str(item.get("reason") or "").strip(),
        }
    return result
