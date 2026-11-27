"""Explicit PLAN → RETRIEVE → READ → VERIFY → ANSWER state machine.

Every phase writes a step row before it returns. The loop can therefore
be killed at any point and resumed; completed steps are read from SQLite,
and model calls are keyed by request hash so they are not paid twice.
"""

from __future__ import annotations

import copy
import contextlib
import sqlite3
from pathlib import Path
from typing import Any, Callable

from ..citations import extractive_answer, source_label
from ..config import get_settings
from ..index import store
from ..llm.client import LLMClient
from ..retrieval.embed import get_embedder
from . import answerer, memory, planner, retriever, verifier
from .llm import BudgetedLLM
from .state import (
    AgentState,
    BudgetExceeded,
    RunContext,
    get_run,
)

MAX_ROUNDS = 2


class RunCancelled(RuntimeError):
    pass


class AgentRunner:
    def __init__(
        self,
        *,
        db_path: Path | None = None,
        client: Any = None,
        search_query: str | None = None,
        use_rerank: bool = True,
        budget_usd: float | None = None,
        max_calls: int = 14,
        max_input_tokens: int = 150_000,
        max_wall_s: float = 150.0,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        verify_semantics: bool = True,
        write_memory: bool = True,
        use_memory: bool = True,
        plan_with_query: bool = False,
        use_vector: bool = False,
        embedder: Any = None,
        vector_weight: float = 0.5,
    ) -> None:
        self.db_path = db_path or get_settings().db_path
        self.client = client if client is not None else LLMClient()
        self.search_query = search_query
        self.plan_with_query = plan_with_query
        self.use_rerank = use_rerank
        self.budget_usd = budget_usd
        self.max_calls = max_calls
        self.max_input_tokens = max_input_tokens
        self.max_wall_s = max_wall_s
        self.on_event = on_event
        self.should_cancel = should_cancel
        self.verify_semantics = verify_semantics
        self.write_memory = write_memory
        self.use_memory = use_memory
        self.use_vector = use_vector
        self.vector_weight = vector_weight
        if embedder is None and use_vector:
            embedder = get_embedder(required=True)
        elif embedder is not None and not use_vector:
            use_vector = True
        self.embedder = embedder
        self.use_vector = use_vector

    def cancel(self) -> None:
        """Interrupt an in-flight HTTP request, not just the next phase.

        The loop checks should_cancel between phases. That is too late when a
        model call is already waiting on the network, so closing the
        underlying HTTP client makes the blocked read fail immediately. The
        runner then turns that failure into a cancelled result.
        """
        close = getattr(self.client, "close", None)
        if callable(close):
            # Cancellation is best-effort; the phase check still applies.
            with contextlib.suppress(Exception):
                close()

    def start(self, question: str, *, run_id: str | None = None) -> dict[str, Any]:
        conn = store.connect(self.db_path)
        try:
            ctx = RunContext.create(
                conn,
                question,
                budget_usd=self.budget_usd if self.budget_usd is not None else 0.03,
                run_id=run_id,
                max_calls=self.max_calls,
                max_input_tokens=self.max_input_tokens,
                max_wall_s=self.max_wall_s,
            )
            ctx.state.use_vector = bool(self.use_vector)
            return self._run(ctx)
        finally:
            conn.close()

    def resume(self, run_id: str, *, answer: str | None = None) -> dict[str, Any]:
        conn = store.connect(self.db_path)
        try:
            row = get_run(conn, run_id)
            if row is None:
                raise KeyError(f"run not found: {run_id}")
            if row["status"] == "done":
                return row["answer"] or {}
            if row["status"] == "awaiting_input":
                if not answer:
                    return row["answer"] or {"mode": "clarify"}
            ctx = RunContext.load(conn, run_id)
            # A clarification pause used to lose the vector channel: the
            # resume API only carries the answer, so the retry silently fell
            # back to lexical search. Restore the flag from the saved state.
            if ctx.state.use_vector and not self.use_vector:
                if self.embedder is None:
                    self.embedder = get_embedder(required=True)
                self.use_vector = True
            if self.use_vector and not ctx.state.use_vector:
                ctx.state.use_vector = True
                ctx.save()
            if answer:
                ctx.state.clarification_answer = answer
                ctx.state.clarification_needed = False
                ctx.state.phase = "PLAN"
                ctx.save(status="running")
            return self._run(ctx)
        finally:
            conn.close()

    def _run(self, ctx: RunContext) -> dict[str, Any]:
        state = ctx.state
        self._load_memory(ctx)
        self._emit("run", run_id=state.run_id, question=state.question, status="running")
        try:
            while True:
                self._check_cancel()
                if state.phase == "PLAN":
                    self._plan(ctx)
                elif state.phase == "RETRIEVE":
                    self._retrieve(ctx)
                elif state.phase == "READ":
                    self._read(ctx)
                elif state.phase == "VERIFY":
                    self._verify(ctx)
                elif state.phase == "ANSWER":
                    return self._answer(ctx)
                elif state.phase == "REFUSE":
                    return self._refuse(ctx, state.refusal_reason or "证据不足，无法确认答案")
                elif state.phase == "CLARIFY":
                    ctx.save(status="awaiting_input")
                    return state.answer or {}
                elif state.phase == "DONE":
                    return state.answer or {}
                else:
                    raise RuntimeError(f"unknown phase: {state.phase}")
        except RunCancelled:
            return self._cancelled(ctx)
        except BudgetExceeded as exc:
            return self._budget_stop(ctx, exc.reason)
        except Exception as exc:
            if self.should_cancel is not None and self.should_cancel():
                return self._cancelled(ctx)
            state.error = str(exc)
            ctx.save(status="failed")
            self._emit("error", run_id=state.run_id, message=str(exc))
            raise

    def _cancelled(self, ctx: RunContext) -> dict[str, Any]:
        state = ctx.state
        state.error = "cancelled"
        ctx.save(status="cancelled")
        result = {
            "run_id": state.run_id,
            "mode": "cancelled",
            "answer": "运行已取消。",
            "citations": [],
            "claims": [],
            "warnings": _union(state.warnings, ["运行已取消"]),
            "cost": ctx.usage(),
        }
        self._emit("cancelled", run_id=state.run_id, message=result["answer"])
        return result

    def _load_memory(self, ctx: RunContext) -> None:
        state = ctx.state
        if state.memory_loaded:
            return
        if not self.use_memory:
            state.memory_loaded = True
            ctx.save()
            return
        items = memory.recall(ctx.conn, state.question, limit=5)
        state.memory_ids = [str(item["id"]) for item in items]
        state.memory_context = memory.format_context(items)
        state.memory_loaded = True
        ctx.save(status="running")
        self._emit("memory", run_id=state.run_id, count=len(items), ids=state.memory_ids)

    def _check_cancel(self) -> None:
        if self.should_cancel is not None and self.should_cancel():
            raise RunCancelled("cancelled by client")

    def _emit(self, event_type: str, **payload: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"type": event_type, **payload})
        except Exception:
            # A broken SSE subscriber must not fail a paid run.
            pass

    def _emit_step(self, ctx: RunContext, name: str) -> None:
        item = next((row for row in reversed(ctx.trace) if row.get("name") == name), None)
        if item is None:
            return
        self._emit(
            "step",
            name=item.get("name"),
            status=item.get("status"),
            duration_ms=item.get("duration_ms", 0),
            cached=bool(item.get("cached")),
        )

    def _llm(self, ctx: RunContext) -> BudgetedLLM:
        return BudgetedLLM(
            ctx,
            self.client,
            on_call=lambda payload: self._emit("llm", **payload),
        )

    def _plan(self, ctx: RunContext) -> None:
        state = ctx.state
        llm = self._llm(ctx)
        result = ctx.step(
            "plan",
            {
                "question": state.question,
                "search_query": self.search_query,
                "plan_with_query": self.plan_with_query,
                "clarification_answer": state.clarification_answer,
                "memory_ids": state.memory_ids,
            },
            lambda: planner.plan(
                state.question,
                llm=llm,
                search_query=self.search_query,
                clarification_answer=state.clarification_answer or None,
                memory_context=state.memory_context,
                force_plan=self.plan_with_query,
            ),
        ).output
        self._emit_step(ctx, "plan")
        state.sub_questions = result.get("sub_questions") or [state.question]
        state.search_queries = result.get("search_queries") or []
        state.clarification_needed = bool(result.get("clarification_needed"))
        state.clarification_question = result.get("clarification_question") or ""
        self._emit(
            "plan",
            run_id=state.run_id,
            sub_questions=state.sub_questions,
            search_queries=state.search_queries,
            clarification_needed=state.clarification_needed,
        )
        if state.clarification_needed:
            state.phase = "CLARIFY"
            state.answer = {
                "run_id": state.run_id,
                "mode": "clarify",
                "answer": state.clarification_question,
                "question": state.question,
                "citations": [],
                "claims": [],
                "warnings": [],
                "cost": ctx.usage(),
                "budget": ctx.budget.as_dict(),
                "trace": ctx.step_rows(),
            }
            ctx.set_answer(state.answer)
            ctx.save(status="awaiting_input")
            return
        state.phase = "RETRIEVE"
        ctx.save(status="running")

    def _retrieve(self, ctx: RunContext) -> None:
        state = ctx.state
        queries = state.pending_queries or state.search_queries
        llm = self._llm(ctx)
        result = ctx.step(
            f"retrieve_r{state.round_no}",
            {
                "queries": queries,
                "round": state.round_no,
                "vector": self.use_vector,
            },
            lambda: retriever.gather(
                ctx.conn,
                queries,
                question=state.question,
                round_no=state.round_no,
                top_k=8,
                use_rerank=self.use_rerank,
                llm=llm,
                embedder=self.embedder if self.use_vector else None,
                vector_weight=self.vector_weight,
            ),
        ).output
        self._emit_step(ctx, f"retrieve_r{state.round_no}")
        state.search_queries = _union(state.search_queries, result.get("queries") or [])
        state.pending_queries = []
        candidates = result.get("candidates") or []
        state.candidate_ids = _union(
            state.candidate_ids, [row["chunk_id"] for row in candidates]
        )
        state.selected_ids = list(result.get("selected_ids") or [])
        state.warnings = _union(state.warnings, result.get("warnings") or [])
        self._emit(
            "retrieved",
            run_id=state.run_id,
            round=state.round_no,
            queries=list(queries),
            candidates=len(candidates),
            selected=len(state.selected_ids),
            vector=result.get("vector") or {},
            warnings=list(result.get("warnings") or []),
        )
        if not candidates:
            state.phase = "REFUSE"
            state.missing = state.sub_questions or [state.question]
        elif (
            not llm.available
            and state.round_no == 1
            and queries
            and (assessment := retriever.assess_answerability(ctx.conn, " ".join(queries), candidates))["low"]
        ):
            state.phase = "REFUSE"
            state.missing = state.sub_questions or [state.question]
            state.refusal_reason = assessment["reason"]
            state.context_ids = _union(state.context_ids, state.selected_ids)
            state.warnings = _union(state.warnings, [assessment["reason"]])
        else:
            state.phase = "READ"
        ctx.save(status="running")

    def _read(self, ctx: RunContext) -> None:
        state = ctx.state
        context = ctx.step(
            f"read_r{state.round_no}",
            {"selected_ids": state.selected_ids},
            lambda: retriever.read_context(ctx.conn, state.selected_ids),
        ).output
        self._emit_step(ctx, f"read_r{state.round_no}")
        self._emit(
            "read",
            run_id=state.run_id,
            round=state.round_no,
            chunks=len(context or []),
        )
        if not context:
            state.phase = "REFUSE"
            state.missing = state.sub_questions or [state.question]
        else:
            state.context_ids = _union(
                state.context_ids, [row["chunk_id"] for row in context]
            )
            state.phase = "VERIFY"
        ctx.save(status="running")

    def _verify(self, ctx: RunContext) -> None:
        state = ctx.state
        evidence = _evidence(ctx.conn, state.context_ids)
        if not state.claims:
            draft = ctx.step(
                f"draft_r{state.round_no}",
                {
                    "question": state.question,
                    "sub_questions": state.sub_questions,
                    "context_ids": state.context_ids,
                },
                lambda: answerer.draft(
                    state.question,
                    state.sub_questions,
                    list(evidence.values()),
                    llm=self._llm(ctx),
                    warnings=state.warnings,
                    memory_context=state.memory_context,
                ),
            ).output
            self._emit_step(ctx, f"draft_r{state.round_no}")
            state.claims = draft.get("claims") or []
            state.draft = draft
            state.missing = _union(state.missing, draft.get("missing") or [])
            state.warnings = _union(state.warnings, draft.get("warnings") or [])
            self._emit(
                "claims",
                run_id=state.run_id,
                round=state.round_no,
                claims=len(state.claims),
                mode=draft.get("mode") or "extractive",
            )
        verification = ctx.step(
            f"verify_r{state.round_no}",
            {"claims": state.claims, "context_ids": state.context_ids},
            lambda: verifier.verify(
                state.claims,
                evidence,
                state.sub_questions,
                llm=self._llm(ctx),
                semantic=self.verify_semantics,
            ),
        ).output
        self._emit_step(ctx, f"verify_r{state.round_no}")
        state.verification = verification
        state.warnings = _union(state.warnings, verification.get("warnings") or [])
        state.missing = _union(state.missing, verification.get("missing") or [])
        self._emit(
            "verification",
            run_id=state.run_id,
            round=state.round_no,
            supported=int(verification.get("supported") or 0),
            weak=int(verification.get("weak") or 0),
            unsupported=int(verification.get("unsupported") or 0),
            coverage=verification.get("coverage", 0),
            passed=bool(verification.get("passed")),
            semantic_checked=bool(verification.get("semantic_checked")),
        )
        _remember_best(state)
        if verification.get("passed"):
            state.phase = "ANSWER"
        elif state.round_no < MAX_ROUNDS:
            follow = ctx.step(
                f"followup_r{state.round_no}",
                {
                    "missing": state.missing,
                    "previous_queries": state.search_queries,
                },
                lambda: planner.plan_followup(
                    state.question,
                    state.missing,
                    state.search_queries,
                    llm=self._llm(ctx),
                    memory_context=state.memory_context,
                ),
            ).output
            self._emit_step(ctx, f"followup_r{state.round_no}")
            state.pending_queries = list(follow or [])
            state.round_no += 1
            state.claims = []
            state.draft = {}
            state.phase = "RETRIEVE"
        elif state.best_round:
            fallback = state.best_round < state.round_no
            _restore_best(state)
            if fallback:
                state.warnings = _union(
                    state.warnings,
                    [
                        (
                            f"第 {state.round_no} 轮没有产出比第 {state.best_round} 轮更好的结论，"
                            f"下面改用第 {state.best_round} 轮已支持的结论并标注存疑项"
                        )
                    ],
                )
            else:
                state.warnings = _union(
                    state.warnings,
                    ["第二轮后仍有结论未通过核验，下面只展示已支持的结论并标注存疑项"],
                )
            state.phase = "ANSWER"
        else:
            state.phase = "REFUSE"
        ctx.save(status="running")

    def _answer(self, ctx: RunContext) -> dict[str, Any]:
        state = ctx.state
        verification = state.verification or {}
        claims = [
            item
            for item in (verification.get("claims") or [])
            if item.get("status") in {"supported", "weak"}
        ]
        if not claims:
            return self._refuse(ctx, "没有一条结论通过引用核验")
        evidence = _evidence(ctx.conn, state.context_ids)
        citations = _citations(claims, evidence)
        answer_text = str((state.draft or {}).get("answer") or "").strip()
        if not answer_text:
            answer_text = "\n".join(f"- {claim['text']}" for claim in claims)
        weak = sum(1 for claim in claims if claim.get("status") == "weak")
        if weak:
            answer_text += f"\n\n其中 {weak} 条结论只有字面证据，未通过语义核验，标为存疑。"
        result = {
            "run_id": state.run_id,
            "mode": "agent" if (state.draft or {}).get("used_llm") else "extractive",
            "answer": answer_text,
            "citations": citations,
            "claims": claims,
            "verification": verification,
            "missing": state.missing,
            "warnings": state.warnings,
            "budget": ctx.budget.as_dict(),
            "cost": ctx.usage(),
            "trace": ctx.step_rows(),
            "budget_exhausted": state.budget_exhausted,
        }
        state.answer = result
        state.phase = "DONE"
        ctx.set_answer(result)
        ctx.save(status="done")
        self._write_memory(ctx)
        self._emit(
            "answer",
            run_id=state.run_id,
            mode=result.get("mode"),
            answer=answer_text,
            citations=len(citations),
            claims=len(claims),
            cost=result.get("cost"),
            warnings=result.get("warnings"),
        )
        return result

    def _write_memory(self, ctx: RunContext) -> None:
        state = ctx.state
        if not self.write_memory or not state.answer:
            return
        try:
            item = memory.write_session_summary(
                ctx.conn,
                run_id=state.run_id,
                question=state.question,
                answer=state.answer,
            )
        except Exception as exc:
            # A memory write is useful, not load-bearing. Never fail a paid run here.
            state.warnings = _union(state.warnings, [f"写入会话摘要失败：{exc}"])
            self._emit("warning", run_id=state.run_id, message=f"写入会话摘要失败：{exc}")
            return
        if item:
            self._emit("memory_written", run_id=state.run_id, memory_id=item.get("id"))

    def _refuse(self, ctx: RunContext, reason: str) -> dict[str, Any]:
        state = ctx.state
        evidence = _evidence(ctx.conn, state.context_ids)
        result = _refusal(
            state,
            ctx,
            reason=reason or state.refusal_reason,
            evidence=evidence,
            mode="refused",
            budget_reason="",
        )
        state.answer = result
        state.phase = "DONE"
        ctx.set_answer(result)
        ctx.save(status="done")
        self._emit(
            "answer",
            run_id=state.run_id,
            mode=result.get("mode"),
            answer=result.get("answer"),
            citations=0,
            claims=0,
            cost=result.get("cost"),
            warnings=result.get("warnings"),
        )
        return result

    def _budget_stop(self, ctx: RunContext, reason: str) -> dict[str, Any]:
        state = ctx.state
        state.budget_exhausted = True
        state.budget_reason = reason
        evidence = _evidence(ctx.conn, state.context_ids)
        if evidence:
            extractive = extractive_answer(
                self.search_query or state.question,
                list(evidence.values()),
                warnings=[f"预算耗尽：{reason}"],
            )
            result = {
                "run_id": state.run_id,
                "mode": "budget_stop",
                "answer": f"预算耗尽（{reason}）。以下是停止前已经核验或检索到的原文：\n\n"
                + extractive.get("answer", ""),
                "citations": extractive.get("citations", []),
                "claims": [],
                "verification": state.verification,
                "missing": state.missing,
                "warnings": _union(state.warnings, [f"预算耗尽：{reason}"]),
                "budget": ctx.budget.as_dict(),
                "cost": ctx.usage(),
                "trace": ctx.step_rows(),
                "budget_exhausted": True,
                "budget_reason": reason,
            }
        else:
            result = _refusal(
                state,
                ctx,
                reason=f"预算耗尽：{reason}",
                evidence={},
                mode="budget_stop",
                budget_reason=reason,
            )
        state.answer = result
        state.phase = "DONE"
        ctx.set_answer(result)
        ctx.save(status="done")
        self._write_memory(ctx)
        self._emit(
            "budget",
            run_id=state.run_id,
            reason=reason,
            budget=result.get("budget"),
        )
        self._emit(
            "answer",
            run_id=state.run_id,
            mode=result.get("mode"),
            answer=result.get("answer"),
            citations=len(result.get("citations") or []),
            claims=0,
            cost=result.get("cost"),
            warnings=result.get("warnings"),
        )
        return result


def run(
    question: str,
    *,
    db_path: Path | None = None,
    client: Any = None,
    search_query: str | None = None,
    use_rerank: bool = True,
    budget_usd: float | None = None,
    max_calls: int = 14,
) -> dict[str, Any]:
    return AgentRunner(
        db_path=db_path,
        client=client,
        search_query=search_query,
        use_rerank=use_rerank,
        budget_usd=budget_usd,
        max_calls=max_calls,
    ).start(question)


def resume(
    run_id: str,
    *,
    answer: str | None = None,
    db_path: Path | None = None,
    client: Any = None,
    search_query: str | None = None,
    use_rerank: bool = True,
) -> dict[str, Any]:
    return AgentRunner(
        db_path=db_path,
        client=client,
        search_query=search_query,
        use_rerank=use_rerank,
    ).resume(run_id, answer=answer)


def _verification_rank(verification: dict[str, Any]) -> tuple[int, float, float]:
    return (
        int(verification.get("supported") or 0),
        float(verification.get("coverage") or 0),
        float(verification.get("supported_ratio") or 0),
    )


def _remember_best(state: AgentState) -> None:
    """Keep the strongest verified round across follow-up rounds."""
    current = state.verification or {}
    if int(current.get("supported") or 0) <= 0:
        return
    if state.best_round and _verification_rank(current) <= _verification_rank(
        state.best_verification
    ):
        return
    state.best_claims = copy.deepcopy(state.claims)
    state.best_draft = copy.deepcopy(state.draft)
    state.best_verification = copy.deepcopy(current)
    state.best_round = state.round_no


def _restore_best(state: AgentState) -> None:
    state.claims = copy.deepcopy(state.best_claims)
    state.draft = copy.deepcopy(state.best_draft)
    state.verification = copy.deepcopy(state.best_verification)


def _evidence(conn: sqlite3.Connection, context_ids: list[str]) -> dict[str, dict[str, Any]]:
    chunks = store.get_chunks(conn, context_ids)
    return {chunk_id: chunks[chunk_id] for chunk_id in context_ids if chunk_id in chunks}


def _citations(
    claims: list[dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    output: list[dict[str, Any]] = []
    for claim in claims:
        for citation in claim.get("citations") or []:
            chunk_id = str(citation.get("chunk_id") or "")
            quote = str(citation.get("quote") or "")
            key = (chunk_id, quote)
            if not quote or key in seen or chunk_id not in evidence:
                continue
            seen.add(key)
            chunk = evidence[chunk_id]
            output.append(
                {
                    "n": len(output) + 1,
                    "chunk_id": chunk_id,
                    "quote": quote,
                    "title": chunk.get("title"),
                    "heading": chunk.get("heading"),
                    "path": chunk.get("path"),
                    "page": chunk.get("page"),
                    "source_id": chunk.get("source_id"),
                    "expanded": bool(chunk.get("expanded")),
                    "source": source_label(chunk),
                    "status": claim.get("status") or citation.get("status"),
                }
            )
    return output


def _refusal(
    state: AgentState,
    ctx: RunContext,
    *,
    reason: str,
    evidence: dict[str, dict[str, Any]],
    mode: str,
    budget_reason: str,
) -> dict[str, Any]:
    docs = len({chunk.get("doc_id") for chunk in evidence.values()})
    scope = f"已检查 {docs} 篇文档、{len(evidence)} 个 chunk"
    missing = state.missing or state.sub_questions or [state.question]
    near = []
    for chunk in list(evidence.values())[:2]:
        text = str(chunk.get("text") or "")
        near.append(
            {
                "chunk_id": chunk.get("chunk_id"),
                "source": source_label(chunk),
                "excerpt": text[:220],
                "why_not": "主题相近，但没有包含问题所问的具体配置或结论",
            }
        )
    lines = [
        "无法确认。",
        "",
        reason + "。",
        scope + "。",
        "缺少的证据：" + "；".join(missing),
    ]
    if near:
        lines.append("相近但不足的证据：")
        for item in near:
            lines.append(f"- {item['source']}：{item['excerpt']}")
    result = {
        "run_id": state.run_id,
        "mode": mode,
        "answer": "\n".join(lines),
        "citations": [],
        "claims": [],
        "verification": state.verification,
        "missing": missing,
        "near_miss": near,
        "warnings": state.warnings,
        "budget": ctx.budget.as_dict(),
        "cost": ctx.usage(),
        "trace": ctx.step_rows(),
        "budget_exhausted": bool(budget_reason),
        "budget_reason": budget_reason,
        "refusal_reason": reason,
    }
    return result


def _union(left: list[str], right: list[str]) -> list[str]:
    result = list(left)
    for item in right:
        if item and item not in result:
            result.append(item)
    return result


def show_run(run_id: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = store.connect(db_path or get_settings().db_path)
    try:
        row = get_run(conn, run_id)
        if row is None:
            return None
        steps = [
            dict(item)
            for item in conn.execute(
                "SELECT step_key, name, status, duration_ms, started_at, finished_at"
                " FROM steps WHERE run_id = ? ORDER BY started_at, rowid",
                (run_id,),
            ).fetchall()
        ]
        calls = [
            dict(item)
            for item in conn.execute(
                "SELECT model, prompt_tokens, completion_tokens, cost_usd, latency_ms, created_at"
                " FROM llm_calls WHERE run_id = ? ORDER BY created_at",
                (run_id,),
            ).fetchall()
        ]
        row["steps"] = steps
        row["llm_calls"] = calls
        return row
    finally:
        conn.close()
