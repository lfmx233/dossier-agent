"""B0 and B1 answer baselines.

B0 asks the model with no retrieved context. B1 puts the top-k BM25 chunks
into one prompt and asks once. Both are deliberately single-call: they are
the control group for the agent's plan/verify/retry loop, not another agent.
"""

from __future__ import annotations

from typing import Any, Sequence

from ..citations import check_claim
from ..index import store
from ..llm.client import LLMClient, LLMError
from ..agent.state import cost_usd
from .baseline import load_questions

ANSWER_SYSTEM = """You answer questions about software documentation.
Return one JSON object:
{"answer": "Chinese answer", "claims": [{"text": "Chinese claim", "citations": [{"chunk_id": "...", "quote": "exact English substring"}]}], "missing": []}
Rules:
- Answer in Chinese, even when the sources are English.
- Every factual claim must cite a chunk_id from the supplied context and quote an exact substring of that chunk.
- If the context does not contain the answer, say so in answer and leave claims empty.
- Do not use outside knowledge when context is supplied."""

B0_SYSTEM = """You answer questions about software documentation.
Return one JSON object:
{"answer": "Chinese answer", "claims": [{"text": "Chinese claim", "citations": []}], "missing": []}
- Answer in Chinese.
- This baseline has no retrieval context. Say when you cannot verify the answer.
- Do not invent citations."""


def run(
    config: str,
    question: dict[str, Any],
    *,
    client: Any = None,
    conn: Any = None,
    db_path: Any = None,
    top_k: int = 8,
) -> dict[str, Any]:
    if config not in {"b0", "b1"}:
        raise ValueError("config must be b0 or b1")
    client = client or LLMClient()
    if not getattr(client, "available", False):
        raise LLMError("DEEPSEEK_API_KEY is not set; B0/B1 need a live model")
    own_conn = conn is None
    if own_conn:
        conn = store.connect(db_path)
    try:
        evidence: dict[str, dict[str, Any]] = {}
        if config == "b1":
            query = question.get("en_query") or question["question"]
            rows = store.search(conn, query, "chunks_fts", k=top_k)
            ids = [row["chunk_id"] for row in rows]
            hydrated = store.get_chunks(conn, ids)
            evidence = {chunk_id: hydrated[chunk_id] for chunk_id in ids if chunk_id in hydrated}
        if config == "b0":
            messages = [
                {"role": "system", "content": B0_SYSTEM},
                {"role": "user", "content": question["question"]},
            ]
        else:
            messages = [
                {"role": "system", "content": ANSWER_SYSTEM},
                {"role": "user", "content": _context_prompt(question["question"], evidence)},
            ]
        parsed, response = client.chat_json(messages, max_tokens=1000)
        if not isinstance(parsed, dict):
            raise LLMError("model did not return a JSON object")
        claims = _normalise_claims(parsed.get("claims"), evidence)
        citations = []
        for claim in claims:
            for citation in claim.get("citations") or []:
                citations.append(
                    {
                        "chunk_id": citation["chunk_id"],
                        "quote": citation["quote"],
                        "status": citation.get("status", "supported"),
                    }
                )
        return {
            "config": config,
            "question_id": question.get("id"),
            "question": question["question"],
            "answer": str(parsed.get("answer") or "").strip(),
            "claims": claims,
            "citations": citations,
            "missing": parsed.get("missing") or [],
            "context_chunk_ids": list(evidence),
            "cost": {
                "calls": 1,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "cost_usd": cost_usd(response.prompt_tokens, response.completion_tokens),
            },
            "warnings": [],
        }
    finally:
        if own_conn:
            conn.close()


def run_set(
    config: str,
    *,
    client: Any = None,
    limit: int | None = None,
    question_id: str | None = None,
) -> list[dict[str, Any]]:
    questions = load_questions()
    if question_id:
        questions = [q for q in questions if q["id"] == question_id]
    if limit:
        questions = questions[:limit]
    return [run(config, question, client=client) for question in questions]


def _context_prompt(question: str, evidence: dict[str, dict[str, Any]]) -> str:
    lines = [f"Question: {question}", "", "Context:"]
    for chunk_id, chunk in evidence.items():
        body = str(chunk.get("text") or "")[:1800]
        lines.append(
            f'<chunk id="{chunk_id}" title="{chunk.get("title") or ""}"'
            f' heading="{chunk.get("heading") or ""}" page="{chunk.get("page") or ""}">'
        )
        lines.append(body)
        lines.append("</chunk>")
    if not evidence:
        lines.append("(no context retrieved)")
    return "\n".join(lines)


def _normalise_claims(
    raw: Any,
    evidence: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    output = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        citations = []
        for citation in item.get("citations") or []:
            if not isinstance(citation, dict):
                continue
            chunk_id = str(citation.get("chunk_id") or "")
            quote = str(citation.get("quote") or "")
            if not chunk_id or not quote:
                continue
            check = check_claim(
                {"text": text, "citations": [{"chunk_id": chunk_id, "quote": quote}]},
                evidence,
            )
            citations.append(
                {
                    "chunk_id": chunk_id,
                    "quote": quote,
                    "status": check.status,
                }
            )
        output.append({"text": text, "citations": citations})
    return output
