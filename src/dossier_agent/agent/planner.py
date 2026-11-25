"""Turn a Chinese question into sub-questions and English search queries.

The planner is the only place that decides whether a question needs a
clarification. When an English query is supplied (CLI --en-query, tests),
the deterministic path skips the model entirely so W2 can be exercised
without an API key.
"""

from __future__ import annotations

from typing import Any

from ..llm.client import LLMError

PLANNER_SYSTEM = """You plan evidence-first research over English technical documentation.
Return one JSON object and nothing else.
Keys:
- sub_questions: 1-5 short Chinese questions that together answer the user.
- search_queries: 1-5 English keyword queries for BM25. Keep product names exact.
- clarification_needed: true only when the question has an unresolved pronoun, an
  ambiguous product, or a scope too broad to search. Do not ask for permission.
- clarification_question: one concrete Chinese question when clarification_needed.
If the user already supplied a clarification, set clarification_needed to false.
Never invent facts. Never answer the question here."""

FOLLOWUP_SYSTEM = """You write follow-up search queries for a research agent.
Return one JSON object: {"search_queries": ["..."]}.
The previous retrieval did not cover these missing points. Write 1-3 English
keyword queries that target exactly those gaps. Do not repeat previous queries."""


class PlannerError(RuntimeError):
    pass


def plan(
    question: str,
    *,
    llm: Any = None,
    search_query: str | None = None,
    clarification_answer: str | None = None,
    memory_context: str = "",
) -> dict[str, Any]:
    effective = question
    if clarification_answer:
        effective = f"{question}\n用户补充说明：{clarification_answer}"
    if search_query:
        return {
            "sub_questions": [effective],
            "search_queries": [search_query],
            "clarification_needed": False,
            "clarification_question": "",
            "used_llm": False,
        }
    if llm is None or not getattr(llm, "available", False):
        raise PlannerError("需要 DEEPSEEK_API_KEY，或给 --en-query 指定英文检索词")
    system = PLANNER_SYSTEM
    if memory_context.strip():
        system += "\n\nRelevant long-term memory (follow preferences and corrections):\n" + memory_context
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"Question:\n{effective}\n\n"
                f"Already clarified: {bool(clarification_answer)}"
            ),
        },
    ]
    try:
        data, _ = llm.chat_json(messages, max_tokens=700)
    except LLMError as exc:
        raise PlannerError(f"规划失败：{exc}") from exc
    if not isinstance(data, dict):
        raise PlannerError("规划失败：模型没有返回 JSON 对象")
    sub_questions = _strings(data.get("sub_questions"))[:5]
    search_queries = _strings(data.get("search_queries"))[:5]
    if not sub_questions:
        sub_questions = [effective]
    if not search_queries:
        search_queries = [search_query or question]
    needed = bool(data.get("clarification_needed")) and not clarification_answer
    clarify = str(data.get("clarification_question") or "").strip()
    if needed and not clarify:
        needed = False
    return {
        "sub_questions": sub_questions,
        "search_queries": search_queries,
        "clarification_needed": needed,
        "clarification_question": clarify if needed else "",
        "used_llm": True,
    }


def plan_followup(
    question: str,
    missing: list[str],
    previous_queries: list[str],
    *,
    llm: Any = None,
    memory_context: str = "",
) -> list[str]:
    if not missing:
        return []
    if llm is None or not getattr(llm, "available", False):
        # Deterministic fallback: reuse the missing points as queries. They may
        # be Chinese, in which case retrieval will simply return few candidates.
        return missing[:2]
    system = FOLLOWUP_SYSTEM
    if memory_context.strip():
        system += "\n\nRelevant long-term memory:\n" + memory_context
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"Original question:\n{question}\n\n"
                f"Missing points:\n" + "\n".join(f"- {item}" for item in missing) + "\n\n"
                f"Previous queries: {', '.join(previous_queries)}"
            ),
        },
    ]
    try:
        data, _ = llm.chat_json(messages, max_tokens=400)
    except LLMError:
        return missing[:2]
    queries = _strings(data.get("search_queries") if isinstance(data, dict) else None)[:3]
    return queries or missing[:2]


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result
