"""Long-term memory: preferences, glossary, corrections, lessons, summaries.

Memory is deliberately small and inspectable. Recall is lexical (English
words plus Chinese bigrams), with every preference always eligible and
other kinds requiring an overlap. Nothing here calls a model; the agent
loop may ask for an extraction after an answer, but the stored rows and
their provenance are always explicit.
"""

from __future__ import annotations

import difflib
import re
import sqlite3
import uuid
from typing import Any, Iterable, Sequence

from .state import utc_now

KINDS = ("preference", "glossary", "correction", "lesson", "session_summary")
_LATIN_RE = re.compile(r"[a-z][a-z0-9_./-]*", re.IGNORECASE)
_CJK_RE = re.compile(r"[一-鿿]+")


def _keywords(text: str) -> list[str]:
    words: list[str] = []
    for match in _LATIN_RE.finditer(text.lower()):
        word = match.group(0).strip("._/-")
        if len(word) >= 2 and word not in words:
            words.append(word)
    for match in _CJK_RE.finditer(text):
        run = match.group(0)
        if run not in words:
            words.append(run)
        for index in range(len(run) - 1):
            bigram = run[index : index + 2]
            if bigram not in words:
                words.append(bigram)
    return words


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def add_memory(
    conn: sqlite3.Connection,
    kind: str,
    text: str,
    *,
    tags: str = "",
    source_run_id: str | None = None,
    dedupe: bool = True,
) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown memory kind: {kind}")
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        raise ValueError("memory text is empty")
    tags = " ".join(str(tags or "").split())
    if dedupe:
        for row in conn.execute(
            "SELECT * FROM memories WHERE kind = ? ORDER BY created_at DESC", (kind,)
        ).fetchall():
            existing = _normalized(row["text"])
            if existing == _normalized(text) or (
                len(existing) > 12
                and difflib.SequenceMatcher(None, existing, _normalized(text)).ratio() > 0.9
            ):
                if tags and tags not in str(row["tags"] or ""):
                    conn.execute(
                        "UPDATE memories SET tags = ? WHERE id = ?",
                        (" ".join((str(row["tags"] or ""), tags)).strip(), row["id"]),
                    )
                    conn.commit()
                result = _row(row)
                result["duplicate"] = True
                return result
    memory_id = "mem-" + uuid.uuid4().hex[:12]
    now = utc_now()
    conn.execute(
        "INSERT INTO memories (id, kind, text, tags, source_run_id, uses, created_at,"
        " last_used_at) VALUES (?, ?, ?, ?, ?, 0, ?, NULL)",
        (memory_id, kind, text, tags, source_run_id, now),
    )
    conn.commit()
    return {
        "id": memory_id,
        "kind": kind,
        "text": text,
        "tags": tags,
        "source_run_id": source_run_id,
        "uses": 0,
        "created_at": now,
        "last_used_at": None,
        "duplicate": False,
    }


def recall(
    conn: sqlite3.Connection,
    query: str,
    *,
    limit: int = 5,
    kinds: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    allowed = set(kinds or KINDS)
    terms = _keywords(query)
    rows = conn.execute(
        "SELECT * FROM memories WHERE kind IN (%s) ORDER BY created_at DESC"
        % ",".join("?" for _ in allowed),
        tuple(allowed),
    ).fetchall()
    scored: list[tuple[float, sqlite3.Row]] = []
    for row in rows:
        kind = str(row["kind"])
        haystack = str(row["text"]).lower()
        overlap = sum(2.0 for term in terms if term and term in haystack)
        if kind == "session_summary" and overlap <= 0:
            continue
        if kind != "preference" and terms and overlap <= 0:
            continue
        score = overlap
        if kind == "preference":
            score += 1.0
        if kind == "correction":
            score += 0.3
        if row["last_used_at"]:
            score += 0.1
        scored.append((score, row))
    scored.sort(key=lambda item: (item[0], str(item[1]["created_at"])), reverse=True)
    chosen = [row for _, row in scored[: max(0, limit)]]
    now = utc_now()
    for row in chosen:
        conn.execute(
            "UPDATE memories SET uses = uses + 1, last_used_at = ? WHERE id = ?",
            (now, row["id"]),
        )
    if chosen:
        conn.commit()
    result: list[dict[str, Any]] = []
    for row in chosen:
        item = _row(row)
        item["uses"] = int(item["uses"]) + 1
        item["last_used_at"] = now
        result.append(item)
    return result


def format_context(items: Iterable[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in items:
        text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        if text:
            lines.append(f"- [{item.get('kind')}] {text}")
    if not lines:
        return ""
    return "<memory>\n" + "\n".join(lines) + "\n</memory>"


def write_session_summary(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    question: str,
    answer: dict[str, Any],
) -> dict[str, Any] | None:
    existing = conn.execute(
        "SELECT * FROM memories WHERE kind = 'session_summary' AND source_run_id = ?",
        (run_id,),
    ).fetchone()
    if existing is not None:
        return _row(existing)
    text = str(answer.get("answer") or "").strip()
    if len(text) > 320:
        text = text[:320].rstrip() + "..."
    summary = (
        f"问题：{question}\n"
        f"模式：{answer.get('mode')}；引用：{len(answer.get('citations') or [])} 条\n"
        f"结论：{text}"
    )
    return add_memory(
        conn,
        "session_summary",
        summary,
        tags="run",
        source_run_id=run_id,
        dedupe=False,
    )


def record_feedback(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    claim_id: str | None,
    verdict: str,
    note: str | None = None,
) -> dict[str, Any]:
    if not verdict:
        raise ValueError("verdict is empty")
    feedback_id = "fb-" + uuid.uuid4().hex[:12]
    now = utc_now()
    conn.execute(
        "INSERT INTO feedback (id, run_id, claim_id, verdict, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (feedback_id, run_id, claim_id, verdict, note, now),
    )
    correction = None
    if verdict in {"incorrect", "partial", "wrong"} and note and note.strip():
        correction = add_memory(
            conn,
            "correction",
            "用户纠正：" + note.strip(),
            tags=f"feedback {run_id}",
            source_run_id=run_id,
        )
    conn.commit()
    return {
        "id": feedback_id,
        "run_id": run_id,
        "claim_id": claim_id,
        "verdict": verdict,
        "note": note,
        "created_at": now,
        "correction": correction,
    }


def list_memories(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    query: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if query:
        clauses.append("(text LIKE ? OR tags LIKE ?)")
        like = f"%{query}%"
        params.extend([like, like])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(int(limit), 200)))
    rows = conn.execute(
        "SELECT * FROM memories" + where + " ORDER BY created_at DESC LIMIT ?",
        tuple(params),
    ).fetchall()
    return [_row(row) for row in rows]


def delete_memory(conn: sqlite3.Connection, memory_id: str) -> bool:
    cursor = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
    conn.commit()
    return bool(cursor.rowcount)


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT kind, COUNT(*) AS n FROM memories GROUP BY kind").fetchall()
    return {str(row["kind"]): int(row["n"]) for row in rows}
