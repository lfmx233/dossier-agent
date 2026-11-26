"""Draft an answer whose claims carry exact quotes, or fall back to extractive.

The model never gets to write a citation number. It returns chunk ids and
quotes; the verifier checks both against the evidence pool before the
answer is rendered.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..citations import expand_quote, extractive_answer, source_label
from ..llm.client import LLMError

ANSWER_SYSTEM = """You answer questions about English technical documentation in Chinese.
Use only the supplied evidence. Return one JSON object:
{
  "answer": "中文答案，2-5 段，不要写引用编号",
  "claims": [
    {
      "text": "一条可核验的中文结论",
      "covers": [0, 1],
      "citations": [{"chunk_id": "exact id", "quote": "exact English substring"}]
    }
  ],
  "missing": ["证据不足、无法确认的点"]
}
Rules:
- Every claim needs at least one citation.
- One claim states exactly one fact. Do not combine two products, two mechanisms, or two numbers in one claim; split it instead.
- quote must be copied character-for-character from that chunk, at least 20 chars.
- A quote must support the whole claim by itself. If a claim needs two separate passages, split the claim into two; never use two quotes that only support different halves of one claim.
- Quote the full sentence or list lead-in needed to read the claim, not just the number or clause. If the fact depends on a platform section, include its marker; if it depends on a consequence, include the sentence that states the consequence.
- Do not add qualifiers the quote does not contain: "default", "terminated", "same as Python/JS", "the page says", or "side effects must be idempotent". Quote a longer span that contains the qualifier, or drop the qualifier.
- Do not make the claim about what a page, section, or another SDK says. State the fact itself.
- State a numeric total exactly as the source composes it; do not drop an additive part (for example, 100K plus 28K must not become 100K alone).
- The answer may synthesise, but claims must stay atomic. Prefer more small claims over one compound claim.
- covers lists the sub-question indexes the claim answers (0-based).
- If the question compares two products, answer each product from that product's own documentation. A page whose title or heading names an "integration" describes the bridge between products, not either product's native mechanism; use it only as a supplement.
- If the evidence defines several mechanisms for the same product, cover each one and state how they differ. Do not stop at the first mechanism that seems relevant.
- When the evidence distinguishes an asynchronous message that changes state from a synchronous request that returns a result, state both and their difference; do not collapse them into one mechanism.
- If one system does not actually pause, say so explicitly instead of forcing it into the other system's pause/resume model.
- If evidence is insufficient, return fewer claims and list the gap in missing.
- Do not invent chunk ids, numbers, or quotes."""


def draft(
    question: str,
    sub_questions: Sequence[str],
    context_chunks: Sequence[dict[str, Any]],
    *,
    llm: Any = None,
    warnings: Sequence[str] = (),
    memory_context: str = "",
) -> dict[str, Any]:
    if llm is not None and getattr(llm, "available", False):
        system = ANSWER_SYSTEM
        if memory_context.strip():
            system += "\n\nRelevant long-term memory (follow preferences and corrections):\n" + memory_context
        try:
            data, _ = llm.chat_json(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": _user_prompt(question, sub_questions, context_chunks)},
                ],
                max_tokens=3200,
            )
            return _normalize(data, sub_questions, context_chunks, warnings)
        except (LLMError, ValueError) as exc:
            # A truncated or empty drafting response must not turn a retrieval
            # run into a confident empty answer; fall back to extractive text.
            warnings = list(warnings) + [f"回答模型调用失败，降级为原文摘录：{exc}"]
    result = extractive_answer(question, context_chunks, warnings=warnings)
    claims = [
        {
            "text": citation["quote"],
            "covers": list(range(len(sub_questions) or 1)),
            "citations": [
                {"chunk_id": citation["chunk_id"], "quote": citation["quote"]}
            ],
        }
        for citation in result.get("citations", [])
    ]
    return {
        "answer": result.get("answer", ""),
        "claims": claims,
        "missing": [],
        "mode": "extractive",
        "warnings": list(result.get("warnings") or warnings),
        "used_llm": False,
    }


def _user_prompt(
    question: str,
    sub_questions: Sequence[str],
    context_chunks: Sequence[dict[str, Any]],
) -> str:
    lines = [f"Question: {question}", "", "Sub-questions:"]
    for index, item in enumerate(sub_questions):
        lines.append(f"[{index}] {item}")
    lines.extend(["", "Evidence:"])
    for chunk in context_chunks:
        text = str(chunk.get("text") or "")
        if len(text) > 1800:
            text = text[:1800] + "..."
        lines.append(
            f"<chunk id=\"{chunk.get('chunk_id')}\" title=\"{chunk.get('title')}\""
            f" heading=\"{chunk.get('heading')}\" page=\"{chunk.get('page')}\">\n"
            f"{text}\n</chunk>"
        )
    lines.append("")
    lines.append(f"Source labels: {', '.join(source_label(c) for c in context_chunks[:3])}")
    return "\n".join(lines)


def _normalize(
    data: Any,
    sub_questions: Sequence[str],
    context_chunks: Sequence[dict[str, Any]],
    warnings: Sequence[str],
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise LLMError("回答模型没有返回 JSON 对象")
    answer = str(data.get("answer") or "").strip()
    evidence = {
        str(chunk.get("chunk_id") or ""): str(chunk.get("text") or "")
        for chunk in context_chunks
    }
    claims: list[dict[str, Any]] = []
    raw_claims = data.get("claims")
    if isinstance(raw_claims, list):
        for item in raw_claims:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            citations: list[dict[str, str]] = []
            for citation in item.get("citations") or []:
                if not isinstance(citation, dict):
                    continue
                chunk_id = str(citation.get("chunk_id") or "").strip()
                quote = str(citation.get("quote") or "").strip()
                if chunk_id and quote:
                    # Read the claim against the paragraph, not the fragment the
                    # model happened to copy: a bare number or bullet often
                    # loses its subject, platform marker or consequence.
                    quote = expand_quote(evidence.get(chunk_id, ""), quote).strip()
                    citations.append({"chunk_id": chunk_id, "quote": quote})
            if not text or not citations:
                continue
            covers: list[int] = []
            for value in item.get("covers") or []:
                if isinstance(value, int) and 0 <= value < max(1, len(sub_questions)):
                    covers.append(value)
            claims.append({"text": text, "covers": covers, "citations": citations})
    missing = [
        str(item).strip()
        for item in (data.get("missing") or [])
        if str(item).strip()
    ] if isinstance(data.get("missing"), list) else []
    if not answer and not claims and not missing:
        # A truncated response can leave a syntactically valid object with no
        # usable content. Treat it as a failed draft instead of "I don't know".
        raise ValueError("回答模型返回空结果")
    if not answer and claims:
        answer = "\n".join(f"- {claim['text']}" for claim in claims)
    return {
        "answer": answer,
        "claims": claims,
        "missing": missing,
        "mode": "agent",
        "warnings": list(warnings),
        "used_llm": True,
    }
