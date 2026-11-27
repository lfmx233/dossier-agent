"""Run state, step ledger, LLM cache and budget accounting.

The agent loop is deliberately a small explicit state machine. Every
transition is persisted before the next step starts, so a killed process
can resume from the last completed step. This module owns the database
side of that contract; it never makes HTTP calls.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar

from ..index import store

T = TypeVar("T")

DEFAULT_MAX_CALLS = 14
DEFAULT_MAX_INPUT_TOKENS = 150_000
DEFAULT_MAX_USD = 0.03
DEFAULT_MAX_WALL_S = 150.0
STALE_STEP_S = 600


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{uuid.uuid4().hex[:6]}"


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def step_key(run_id: str, name: str, payload: Any) -> str:
    raw = f"{run_id}|{name}|{canonical(payload)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class BudgetExceeded(RuntimeError):
    """Raised before a model call that would cross a hard budget."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Budget:
    max_calls: int = DEFAULT_MAX_CALLS
    max_input_tokens: int = DEFAULT_MAX_INPUT_TOKENS
    max_usd: float = DEFAULT_MAX_USD
    max_wall_s: float = DEFAULT_MAX_WALL_S
    calls: int = 0
    input_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    wall_ms: int = 0
    exhausted: bool = False
    reason: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Budget":
        data = data or {}
        known = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def check_call(self, prompt_tokens_est: int = 0) -> None:
        if self.exhausted:
            raise BudgetExceeded(self.reason or "预算已耗尽")
        if self.calls + 1 > self.max_calls:
            self._stop(f"LLM 调用数达到上限 {self.max_calls}")
        if self.input_tokens + max(0, prompt_tokens_est) > self.max_input_tokens:
            self._stop(f"输入 token 达到上限 {self.max_input_tokens:,}")
        if self.cost_usd >= self.max_usd:
            self._stop(f"费用达到上限 ${self.max_usd:.2f}")
        if self.wall_ms / 1000.0 >= self.max_wall_s:
            self._stop(f"墙钟时间达到上限 {self.max_wall_s:.0f}s")

    def _stop(self, reason: str) -> None:
        self.exhausted = True
        self.reason = reason
        raise BudgetExceeded(reason)

    def record(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
    ) -> None:
        self.calls += 1
        self.input_tokens += max(0, int(prompt_tokens))
        self.completion_tokens += max(0, int(completion_tokens))
        self.cost_usd = round(self.cost_usd + max(0.0, float(cost_usd)), 8)
        if self.calls > self.max_calls:
            self.exhausted = True
            self.reason = self.reason or f"LLM 调用数超过上限 {self.max_calls}"
        if self.input_tokens > self.max_input_tokens:
            self.exhausted = True
            self.reason = self.reason or f"输入 token 超过上限 {self.max_input_tokens:,}"
        if self.cost_usd > self.max_usd:
            self.exhausted = True
            self.reason = self.reason or f"费用超过上限 ${self.max_usd:.2f}"


@dataclass
class AgentState:
    run_id: str
    question: str
    phase: str = "PLAN"
    round_no: int = 1
    sub_questions: list[str] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)
    pending_queries: list[str] = field(default_factory=list)
    candidate_ids: list[str] = field(default_factory=list)
    selected_ids: list[str] = field(default_factory=list)
    context_ids: list[str] = field(default_factory=list)
    claims: list[dict[str, Any]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    draft: dict[str, Any] = field(default_factory=dict)
    verification: dict[str, Any] = field(default_factory=dict)
    # The best verified round survives follow-up rounds. A later round that
    # retrieves nothing must not erase an earlier round that had support.
    best_claims: list[dict[str, Any]] = field(default_factory=list)
    best_draft: dict[str, Any] = field(default_factory=dict)
    best_verification: dict[str, Any] = field(default_factory=dict)
    best_round: int = 0
    answer: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    clarification_needed: bool = False
    clarification_question: str = ""
    clarification_answer: str = ""
    memory_context: str = ""
    use_vector: bool = False
    memory_ids: list[str] = field(default_factory=list)
    memory_loaded: bool = False
    budget_exhausted: bool = False
    budget_reason: str = ""
    refusal_reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentState":
        known = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass
class StepResult:
    output: Any
    cached: bool


class RunContext:
    """One open run plus its connection, budget and current step key."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        state: AgentState,
        budget: Budget,
        *,
        answer_json: str | None = None,
    ) -> None:
        self.conn = conn
        self.state = state
        self.budget = budget
        self.answer_json = answer_json
        self.current_step = ""
        self.trace: list[dict[str, Any]] = []

    @classmethod
    def create(
        cls,
        conn: sqlite3.Connection,
        question: str,
        *,
        budget_usd: float = DEFAULT_MAX_USD,
        run_id: str | None = None,
        max_calls: int = DEFAULT_MAX_CALLS,
        max_input_tokens: int = DEFAULT_MAX_INPUT_TOKENS,
        max_wall_s: float = DEFAULT_MAX_WALL_S,
    ) -> "RunContext":
        run_id = run_id or new_run_id()
        state = AgentState(run_id=run_id, question=question)
        budget = Budget(
            max_calls=max_calls,
            max_input_tokens=max_input_tokens,
            max_usd=budget_usd,
            max_wall_s=max_wall_s,
        )
        now = utc_now()
        conn.execute(
            "INSERT INTO runs (id, question, status, state_json, budget_usd, spent_usd,"
            " created_at, updated_at) VALUES (?, ?, 'running', ?, ?, 0, ?, ?)",
            (run_id, question, canonical(state.to_dict()), budget_usd, now, now),
        )
        conn.commit()
        return cls(conn, state, budget)

    @classmethod
    def load(cls, conn: sqlite3.Connection, run_id: str) -> "RunContext":
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"run not found: {run_id}")
        raw = json.loads(row["state_json"] or "{}")
        state = AgentState.from_dict(raw)
        state.run_id = row["id"]
        budget = Budget.from_dict(raw.get("budget"))
        # llm_calls is the ledger of record. state_json may lag if the process
        # died between recording a call and saving the run snapshot.
        usage = conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(prompt_tokens), 0) AS input_tokens,"
            " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
            " COALESCE(SUM(cost_usd), 0) AS cost_usd"
            " FROM llm_calls WHERE run_id = ?",
            (row["id"],),
        ).fetchone()
        budget.calls = int(usage["calls"])
        budget.input_tokens = int(usage["input_tokens"])
        budget.completion_tokens = int(usage["completion_tokens"])
        budget.cost_usd = round(float(usage["cost_usd"]), 8)
        return cls(conn, state, budget, answer_json=row["answer_json"])

    def save(self, *, status: str | None = None) -> None:
        payload = self.state.to_dict()
        payload["budget"] = self.budget.as_dict()
        now = utc_now()
        if status is None:
            row = self.conn.execute("SELECT status FROM runs WHERE id = ?", (self.state.run_id,)).fetchone()
            status = row["status"] if row else "running"
        self.conn.execute(
            "UPDATE runs SET status = ?, state_json = ?, spent_usd = ?, updated_at = ?,"
            " answer_json = ? WHERE id = ?",
            (
                status,
                canonical(payload),
                self.budget.cost_usd,
                now,
                self.answer_json,
                self.state.run_id,
            ),
        )
        self.conn.commit()

    def set_answer(self, answer: dict[str, Any]) -> None:
        self.state.answer = answer
        self.answer_json = json.dumps(answer, ensure_ascii=False)

    def step(self, name: str, payload: Any, fn: Callable[[], T]) -> StepResult:
        key = step_key(self.state.run_id, name, payload)
        row = self.conn.execute(
            "SELECT * FROM steps WHERE run_id = ? AND step_key = ?",
            (self.state.run_id, key),
        ).fetchone()
        if row is not None and row["status"] == "done" and row["output_json"]:
            output = json.loads(row["output_json"])
            self.trace.append(
                {
                    "step_key": key,
                    "name": name,
                    "status": "done",
                    "cached": True,
                    "duration_ms": int(row["duration_ms"] or 0),
                }
            )
            self.current_step = ""
            return StepResult(output=output, cached=True)

        now = utc_now()
        self.conn.execute(
            "INSERT INTO steps (run_id, step_key, name, status, input_json, started_at)"
            " VALUES (?, ?, ?, 'running', ?, ?)"
            " ON CONFLICT(run_id, step_key) DO UPDATE SET"
            " status='running', name=excluded.name, input_json=excluded.input_json,"
            " started_at=excluded.started_at, finished_at=NULL, output_json=NULL",
            (self.state.run_id, key, name, canonical(payload), now),
        )
        self.conn.commit()
        self.current_step = key
        started = time.monotonic()
        try:
            output = fn()
        except Exception as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            self.budget.wall_ms += elapsed
            self.conn.execute(
                "UPDATE steps SET status='failed', finished_at=?, duration_ms=?,"
                " output_json=? WHERE run_id=? AND step_key=?",
                (utc_now(), elapsed, canonical({"error": str(exc)}), self.state.run_id, key),
            )
            self.conn.commit()
            self.trace.append(
                {
                    "step_key": key,
                    "name": name,
                    "status": "failed",
                    "cached": False,
                    "duration_ms": elapsed,
                    "error": str(exc),
                }
            )
            self.current_step = ""
            raise
        elapsed = int((time.monotonic() - started) * 1000)
        self.budget.wall_ms += elapsed
        self.conn.execute(
            "UPDATE steps SET status='done', finished_at=?, duration_ms=?, output_json=?"
            " WHERE run_id=? AND step_key=?",
            (utc_now(), elapsed, canonical(output), self.state.run_id, key),
        )
        self.conn.commit()
        self.trace.append(
            {
                "step_key": key,
                "name": name,
                "status": "done",
                "cached": False,
                "duration_ms": elapsed,
            }
        )
        self.current_step = ""
        return StepResult(output=output, cached=False)

    def cached_llm(self, request_hash: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT response_json, prompt_tokens, completion_tokens, latency_ms, model"
            " FROM llm_calls WHERE run_id = ? AND request_hash = ?",
            (self.state.run_id, request_hash),
        ).fetchone()
        if row is None or not row["response_json"]:
            return None
        return {
            "response": json.loads(row["response_json"]),
            "prompt_tokens": row["prompt_tokens"],
            "completion_tokens": row["completion_tokens"],
            "latency_ms": row["latency_ms"],
            "model": row["model"],
        }

    def record_llm(
        self,
        *,
        request_hash: str,
        model: str,
        response: dict[str, Any],
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: int,
    ) -> None:
        cursor = self.conn.execute(
            "INSERT OR IGNORE INTO llm_calls (id, run_id, step_key, model, request_hash,"
            " prompt_tokens, cached_tokens, completion_tokens, cost_usd, latency_ms,"
            " response_json, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
            (
                uuid.uuid4().hex,
                self.state.run_id,
                self.current_step,
                model,
                request_hash,
                prompt_tokens,
                completion_tokens,
                cost_usd,
                latency_ms,
                canonical(response),
                utc_now(),
            ),
        )
        self.conn.commit()
        if cursor.rowcount:
            self.budget.record(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
            )

    def usage(self) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,"
            " COALESCE(SUM(completion_tokens),0) AS completion_tokens,"
            " COALESCE(SUM(cost_usd),0) AS cost_usd"
            " FROM llm_calls WHERE run_id = ?",
            (self.state.run_id,),
        ).fetchone()
        return {
            "calls": int(row["calls"]),
            "prompt_tokens": int(row["prompt_tokens"]),
            "completion_tokens": int(row["completion_tokens"]),
            "cost_usd": round(float(row["cost_usd"]), 8),
        }

    def step_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT step_key, name, status, duration_ms, started_at, finished_at"
            " FROM steps WHERE run_id = ? ORDER BY started_at, rowid",
            (self.state.run_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    # Conservative list prices; the bill is the source of truth.
    return round(
        prompt_tokens / 1_000_000 * 0.15 + completion_tokens / 1_000_000 * 0.60,
        8,
    )


def get_run(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["state"] = json.loads(row["state_json"] or "{}")
    result["answer"] = json.loads(row["answer_json"]) if row["answer_json"] else None
    result.pop("state_json", None)
    result.pop("answer_json", None)
    return result


def list_runs(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, question, status, budget_usd, spent_usd, created_at, updated_at"
        " FROM runs ORDER BY created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]
