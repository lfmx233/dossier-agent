"""Fixed-rubric judge for the 30-question evaluation set.

The judge sees the question, the gold answer, the gold evidence quotes, and
the prediction. It returns a 2/1/0 score plus two booleans that make the
refusal and clarification metrics less brittle than keyword matching.
"""

from __future__ import annotations

from typing import Any

from ..agent.state import cost_usd
from ..llm.client import LLMClient, LLMError

JUDGE_SYSTEM = """You are a strict grader for a documentation research agent.
Return one JSON object:
{"score": 2, "reason": "one short Chinese sentence", "missing": ["..."], "refused": false, "clarified": false}
Scoring:
- 2: the answer is correct, answers the actual question, and includes the key facts or numbers. For an unanswerable question, it explicitly says the corpus does not contain the answer. For an ambiguous question, it asks a necessary clarification before answering.
- 1: partially correct, incomplete, or it mixes a correct point with an unsupported claim. For an unanswerable question, it says something is missing but still speculates. For an ambiguous question, it answers one interpretation without flagging the ambiguity.
- 0: wrong, fabricated, or it misses the question. For an unanswerable question, it invents an answer. For an ambiguous question, it silently assumes a scope.
Set refused=true only when the prediction explicitly declines to answer for lack of evidence.
Set clarified=true only when the prediction asks the user to disambiguate.
Judge against the gold answer, not against style. Do not reward verbosity."""


def judge_answer(
    question: dict[str, Any],
    prediction: dict[str, Any],
    *,
    client: Any = None,
) -> dict[str, Any]:
    client = client or LLMClient()
    if not getattr(client, "available", False):
        raise LLMError("DEEPSEEK_API_KEY is not set; the judge needs a live model")
    messages = [
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": _prompt(question, prediction)},
    ]
    data, response = client.chat_json(messages, max_tokens=600)
    if not isinstance(data, dict):
        raise LLMError("judge did not return a JSON object")
    try:
        score = int(data.get("score", 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(2, score))
    missing = data.get("missing") if isinstance(data.get("missing"), list) else []
    return {
        "score": score,
        "reason": str(data.get("reason") or "").strip(),
        "missing": [str(item) for item in missing],
        "refused": bool(data.get("refused")),
        "clarified": bool(data.get("clarified")),
        "model": getattr(response, "model", ""),
        "cost": {
            "calls": 1,
            "prompt_tokens": response.prompt_tokens,
            "completion_tokens": response.completion_tokens,
            "cost_usd": cost_usd(response.prompt_tokens, response.completion_tokens),
        },
    }


def _prompt(question: dict[str, Any], prediction: dict[str, Any]) -> str:
    evidence = []
    for item in (question.get("gold_evidence") or [])[:3]:
        quote = str(item.get("quote") or "").strip()
        if quote:
            evidence.append("- " + quote[:700])
    answer = str(prediction.get("answer") or "").strip()[:4000]
    claims = prediction.get("claims") or []
    claim_lines = [
        "- " + str(item.get("text") or "").strip()
        for item in claims[:12]
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    lines = [
        "Question: " + str(question.get("question") or ""),
        "Question type: " + str(question.get("type") or ""),
        "Answerable from corpus: " + str(bool(question.get("answerable"))).lower(),
        "Needs clarification: " + str(bool(question.get("needs_clarification"))).lower(),
        "Gold answer: " + str(question.get("gold_answer") or ""),
        "Grading notes: " + str(question.get("notes") or ""),
    ]
    if evidence:
        lines += ["Gold evidence:", *evidence]
    lines += ["", "Prediction:", answer or "(empty)"]
    if claim_lines:
        lines += ["", "Prediction claims:", *claim_lines]
    return "\n".join(lines)
