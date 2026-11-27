"""HTTP API and server-sent events for the agent.

The API is a thin shell around AgentRunner. Each run gets one background
thread, one lock, and one event stream; the database remains the source of
truth, so a browser can reconnect, refresh, or open a finished run and still
see the same steps and answer.
"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from ..agent import memory
from ..agent.runner import AgentRunner, show_run
from ..agent.state import RunContext, get_run, list_runs, new_run_id
from ..index import store
from ..llm.client import LLMConfig, LLMClient
from ..retrieval.embed import EmbeddingError

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML = STATIC_DIR / "index.html"


class RunRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    en_query: str | None = Field(default=None, max_length=500)
    no_rerank: bool = False
    use_vector: bool = False
    budget_usd: float | None = Field(default=None, gt=0, le=10)
    max_calls: int = Field(default=14, ge=1, le=50)


class ResumeRequest(BaseModel):
    answer: str | None = Field(default=None, max_length=2000)
    en_query: str | None = Field(default=None, max_length=500)
    no_rerank: bool = False
    use_vector: bool = False


class FeedbackRequest(BaseModel):
    claim_id: str | None = Field(default=None, max_length=100)
    verdict: str = Field(min_length=1, max_length=30)
    note: str | None = Field(default=None, max_length=2000)


class MemoryRequest(BaseModel):
    kind: str
    text: str = Field(min_length=1, max_length=4000)
    tags: str = ""


class RunSession:
    """One in-flight run and its fan-out queue for SSE subscribers."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.events: list[dict[str, Any]] = []
        self.next_seq = 1
        self.subscribers: list[queue.Queue[dict[str, Any] | None]] = []
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None
        self.runner: AgentRunner | None = None
        self.finished = threading.Event()
        self.error = ""

    def publish(self, event: dict[str, Any]) -> None:
        with self.lock:
            payload = {
                **event,
                "run_id": self.run_id,
                "seq": self.next_seq,
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self.next_seq += 1
            self.events.append(payload)
            if len(self.events) > 2000:
                del self.events[:1000]
            subscribers = list(self.subscribers)
        for sink in subscribers:
            try:
                sink.put_nowait(payload)
            except queue.Full:
                pass

    def subscribe(
        self, last_seq: int | None = None
    ) -> tuple[list[dict[str, Any]], queue.Queue[dict[str, Any] | None] | None, bool, bool]:
        """Attach a subscriber and return events after last_seq.

        The replay list and the queue are captured under one lock, so an event
        cannot fall between the replay and the live stream. Truncated says the
        requested id predates the retained buffer; the caller must then send a
        fresh snapshot instead of a partial replay.
        """
        sink: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=500)
        with self.lock:
            replay: list[dict[str, Any]] = []
            truncated = False
            if last_seq is not None:
                first = self.events[0]["seq"] if self.events else None
                if first is not None:
                    truncated = last_seq < first - 1
                elif self.next_seq > 1:
                    truncated = last_seq < self.next_seq - 1
                if not truncated:
                    replay = [item for item in self.events if int(item.get("seq") or 0) > last_seq]
            if self.finished.is_set():
                return replay, None, True, truncated
            self.subscribers.append(sink)
            return replay, sink, False, truncated

    def unsubscribe(self, sink: queue.Queue[dict[str, Any] | None]) -> None:
        with self.lock:
            if sink in self.subscribers:
                self.subscribers.remove(sink)

    def close(self) -> None:
        self.finished.set()
        with self.lock:
            subscribers = list(self.subscribers)
        for sink in subscribers:
            try:
                sink.put_nowait(None)
            except queue.Full:
                pass


class RunManager:
    def __init__(
        self,
        db_path: Path | None = None,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.db_path = db_path
        self.client_factory = client_factory or LLMClient
        self.sessions: dict[str, RunSession] = {}
        self.guard = threading.Lock()

    def _runner(
        self,
        session: RunSession,
        *,
        en_query: str | None,
        no_rerank: bool,
        use_vector: bool = False,
    ) -> AgentRunner:
        return AgentRunner(
            db_path=self.db_path,
            client=self.client_factory(),
            search_query=en_query,
            use_rerank=not no_rerank,
            use_vector=use_vector,
            on_event=session.publish,
            should_cancel=session.cancel.is_set,
        )

    def create(self, request: RunRequest) -> RunSession:
        run_id = new_run_id()
        conn = store.connect(self.db_path)
        try:
            RunContext.create(
                conn,
                request.question,
                budget_usd=request.budget_usd if request.budget_usd is not None else 0.03,
                run_id=run_id,
                max_calls=request.max_calls,
            )
        finally:
            conn.close()
        session = RunSession(run_id)
        with self.guard:
            self.sessions[run_id] = session
        runner = self._runner(
            session,
            en_query=request.en_query,
            no_rerank=request.no_rerank,
            use_vector=request.use_vector,
        )
        self._launch(session, runner, mode="start")
        return session

    def resume(self, run_id: str, request: ResumeRequest) -> RunSession:
        conn = store.connect(self.db_path)
        try:
            row = get_run(conn, run_id)
        finally:
            conn.close()
        if row is None:
            raise KeyError(run_id)
        with self.guard:
            existing = self.sessions.get(run_id)
            if existing is not None and not existing.finished.is_set():
                raise RuntimeError("run is already active")
            session = RunSession(run_id)
            self.sessions[run_id] = session
        runner = self._runner(
            session,
            en_query=request.en_query,
            no_rerank=request.no_rerank,
            use_vector=request.use_vector,
        )
        self._launch(session, runner, mode="resume", answer=request.answer)
        return session

    def _launch(self, session: RunSession, runner: AgentRunner, *, mode: str, answer: str | None = None) -> None:
        def work() -> None:
            try:
                if mode == "start":
                    # The row was created before the thread started, so resume
                    # is the right entry point: it loads the same state and runs.
                    result = runner.resume(session.run_id)
                else:
                    result = runner.resume(session.run_id, answer=answer)
                session.publish({"type": "final", "result": result})
            except Exception as exc:
                session.error = str(exc)
                session.publish({"type": "error", "message": str(exc)})
            finally:
                session.close()

        session.runner = runner
        thread = threading.Thread(target=work, name=f"dossier-{session.run_id}", daemon=True)
        session.thread = thread
        thread.start()

    def get(self, run_id: str) -> RunSession | None:
        with self.guard:
            return self.sessions.get(run_id)

    def cancel(self, run_id: str) -> bool:
        session = self.get(run_id)
        if session is None or session.finished.is_set():
            return False
        session.cancel.set()
        session.publish({"type": "cancelling", "run_id": run_id})
        if session.runner is not None:
            session.runner.cancel()
        return True


def _json_event(event: dict[str, Any]) -> str:
    seq = event.get("seq")
    prefix = f"id: {seq}\n" if isinstance(seq, int) else ""
    return prefix + "event: " + str(event.get("type") or "message") + "\n" + "data: " + json.dumps(
        event, ensure_ascii=False
    ) + "\n\n"


def create_app(
    db_path: Path | None = None,
    client_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    app = FastAPI(title="Dossier Agent", version="0.1.5")
    manager = RunManager(db_path=db_path, client_factory=client_factory)
    app.state.manager = manager
    app.state.db_path = db_path

    def conn():
        return store.connect(db_path)

    @app.get("/health")
    def health() -> dict[str, Any]:
        database = conn()
        try:
            info = store.stats(database)
        finally:
            database.close()
        return {
            "status": "ok",
            "schema": info.get("schema_version"),
            "docs": info.get("docs"),
            "chunks": info.get("chunks"),
            "llm_configured": LLMConfig.from_env().configured,
        }

    @app.get("/api/runs")
    def runs(limit: int = 20) -> list[dict[str, Any]]:
        database = conn()
        try:
            return list_runs(database, limit=max(1, min(limit, 100)))
        finally:
            database.close()

    @app.post("/api/runs", status_code=202)
    def start_run(request: RunRequest) -> dict[str, Any]:
        try:
            session = manager.create(request)
        except EmbeddingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"run_id": session.run_id, "status": "running"}

    @app.get("/api/runs/{run_id}")
    def read_run(run_id: str) -> dict[str, Any]:
        row = show_run(run_id, db_path=db_path)
        if row is None:
            raise HTTPException(status_code=404, detail="run not found")
        session = manager.get(run_id)
        row["active"] = bool(session is not None and not session.finished.is_set())
        row["events"] = len(session.events) if session else 0
        return row

    @app.post("/api/runs/{run_id}/resume", status_code=202)
    def resume_run(run_id: str, request: ResumeRequest) -> dict[str, Any]:
        try:
            session = manager.resume(run_id, request)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        except EmbeddingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"run_id": session.run_id, "status": "running"}

    @app.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: str) -> dict[str, Any]:
        database = conn()
        try:
            row = get_run(database, run_id)
        finally:
            database.close()
        if row is None:
            raise HTTPException(status_code=404, detail="run not found")
        if not manager.cancel(run_id):
            return {"run_id": run_id, "cancelled": False, "reason": "run is not active"}
        return {"run_id": run_id, "cancelled": True}

    @app.post("/api/runs/{run_id}/feedback")
    def feedback(run_id: str, request: FeedbackRequest) -> dict[str, Any]:
        database = conn()
        try:
            if get_run(database, run_id) is None:
                raise HTTPException(status_code=404, detail="run not found")
            return memory.record_feedback(
                database,
                run_id=run_id,
                claim_id=request.claim_id,
                verdict=request.verdict,
                note=request.note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            database.close()

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, request: Request) -> StreamingResponse:
        row = show_run(run_id, db_path=db_path)
        if row is None:
            raise HTTPException(status_code=404, detail="run not found")

        header = request.headers.get("last-event-id")
        last_seq: int | None = None
        if header is not None:
            try:
                last_seq = int(header)
            except ValueError:
                last_seq = None
            if last_seq is not None and last_seq < 0:
                last_seq = None

        session = manager.get(run_id)
        replay: list[dict[str, Any]] = []
        sink: queue.Queue[dict[str, Any] | None] | None = None
        closed = True
        truncated = False
        if session is not None:
            replay, sink, closed, truncated = session.subscribe(last_seq)
        send_snapshot = session is None or last_seq is None or truncated or (closed and not replay)

        async def stream():
            if send_snapshot:
                snapshot = {
                    "type": "snapshot",
                    "run_id": run_id,
                    "status": row.get("status"),
                    "run": row,
                    "steps": row.get("steps") or [],
                }
                if truncated:
                    snapshot["reset"] = True
                yield _json_event(snapshot)
            if session is None:
                yield _json_event({"type": "final", "run_id": run_id, "result": row.get("answer") or {}})
                return
            for item in replay:
                yield _json_event(item)
                if item.get("type") == "final":
                    return
            if closed:
                fallback = {"type": "final", "run_id": run_id, "result": row.get("answer") or {}}
                yield _json_event(fallback)
                return
            if sink is None:
                return
            try:
                while True:
                    if await request.is_disconnected():
                        return
                    try:
                        item = await asyncio.to_thread(sink.get, True, 15)
                    except queue.Empty:
                        yield ": ping\n\n"
                        continue
                    if item is None:
                        return
                    yield _json_event(item)
                    if item.get("type") == "final":
                        return
            finally:
                session.unsubscribe(sink)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/memory")
    def memories(kind: str | None = None, q: str | None = None, limit: int = 50) -> dict[str, Any]:
        database = conn()
        try:
            items = memory.list_memories(database, kind=kind, query=q, limit=limit)
            return {"items": items, "counts": memory.counts(database)}
        finally:
            database.close()

    @app.post("/api/memory", status_code=201)
    def add_memory(request: MemoryRequest) -> dict[str, Any]:
        database = conn()
        try:
            return memory.add_memory(
                database,
                request.kind,
                request.text,
                tags=request.tags,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            database.close()

    @app.delete("/api/memory/{memory_id}")
    def remove_memory(memory_id: str) -> dict[str, Any]:
        database = conn()
        try:
            deleted = memory.delete_memory(database, memory_id)
        finally:
            database.close()
        if not deleted:
            raise HTTPException(status_code=404, detail="memory not found")
        return {"deleted": True, "id": memory_id}

    @app.get("/api/costs")
    def costs(days: int = 7) -> dict[str, Any]:
        days = max(1, min(int(days), 90))
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        database = conn()
        try:
            rows = database.execute(
                "SELECT substr(created_at, 1, 10) AS day, model, COUNT(*) AS calls,"
                " COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,"
                " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
                " COALESCE(SUM(cost_usd), 0) AS cost_usd"
                " FROM llm_calls WHERE created_at >= ? GROUP BY day, model ORDER BY day",
                (since,),
            ).fetchall()
        finally:
            database.close()
        by_day: dict[str, dict[str, Any]] = {}
        by_model: dict[str, dict[str, Any]] = {}
        for row in rows:
            day = str(row["day"])
            model = str(row["model"])
            item = by_day.setdefault(day, {"day": day, "calls": 0, "cost_usd": 0.0})
            item["calls"] += int(row["calls"])
            item["cost_usd"] = round(item["cost_usd"] + float(row["cost_usd"]), 8)
            model_item = by_model.setdefault(model, {"model": model, "calls": 0, "cost_usd": 0.0})
            model_item["calls"] += int(row["calls"])
            model_item["cost_usd"] = round(model_item["cost_usd"] + float(row["cost_usd"]), 8)
        totals = {
            "calls": sum(item["calls"] for item in by_day.values()),
            "cost_usd": round(sum(item["cost_usd"] for item in by_day.values()), 8),
        }
        return {"days": days, "totals": totals, "by_day": list(by_day.values()), "by_model": list(by_model.values())}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        if not INDEX_HTML.exists():
            raise HTTPException(status_code=500, detail="frontend is missing")
        return INDEX_HTML.read_text(encoding="utf-8")

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return Response(status_code=204)

    return app


app = create_app()
