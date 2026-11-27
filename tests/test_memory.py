import sqlite3

import pytest

from dossier_agent.agent import memory
from dossier_agent.index import store


def _conn(tmp_path):
    return store.connect(tmp_path / "memory.sqlite")


def test_schema_v5_has_memory_feedback_and_embeddings(tmp_path):
    conn = _conn(tmp_path)
    try:
        assert store.schema_version(conn) == 5
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"memories", "feedback", "chunk_embeddings"} <= tables
    finally:
        conn.close()


def test_preferences_are_recalled_even_without_query_overlap(tmp_path):
    conn = _conn(tmp_path)
    try:
        memory.add_memory(conn, "preference", "回答用中文，引用必须带页码")
        rows = memory.recall(conn, "LangGraph checkpoint")
        assert len(rows) == 1
        assert rows[0]["kind"] == "preference"
        assert rows[0]["uses"] == 1
        context = memory.format_context(rows)
        assert "<memory>" in context
        assert "preference" in context
    finally:
        conn.close()


def test_glossary_recall_matches_english_term(tmp_path):
    conn = _conn(tmp_path)
    try:
        memory.add_memory(conn, "glossary", "durability=持久化模式")
        memory.add_memory(conn, "glossary", "event history=事件历史")
        rows = memory.recall(conn, "What does durability mean?")
        assert [row["text"] for row in rows] == ["durability=持久化模式"]
    finally:
        conn.close()


def test_chinese_bigram_recall(tmp_path):
    conn = _conn(tmp_path)
    try:
        memory.add_memory(conn, "correction", "async 不是异步落盘，是异步写 checkpoint")
        rows = memory.recall(conn, "async 落盘是什么意思")
        assert rows and rows[0]["kind"] == "correction"
    finally:
        conn.close()


def test_duplicate_memory_is_merged(tmp_path):
    conn = _conn(tmp_path)
    try:
        first = memory.add_memory(conn, "lesson", "跨文档比较先分别检索再合并")
        second = memory.add_memory(conn, "lesson", "跨文档比较先分别检索再合并。")
        assert first["duplicate"] is False
        assert second["duplicate"] is True
        assert len(memory.list_memories(conn)) == 1
    finally:
        conn.close()


def test_session_summary_is_idempotent_per_run(tmp_path):
    conn = _conn(tmp_path)
    try:
        answer = {"mode": "agent", "answer": "结论", "citations": [{"n": 1}]}
        first = memory.write_session_summary(
            conn, run_id="run-1", question="问题", answer=answer
        )
        second = memory.write_session_summary(
            conn, run_id="run-1", question="问题", answer=answer
        )
        assert first is not None and second is not None
        assert first["id"] == second["id"]
        assert len(memory.list_memories(conn, kind="session_summary")) == 1
    finally:
        conn.close()


def test_feedback_creates_correction(tmp_path):
    conn = _conn(tmp_path)
    try:
        result = memory.record_feedback(
            conn,
            run_id="run-1",
            claim_id="c1",
            verdict="incorrect",
            note="async 不是异步落盘",
        )
        assert result["correction"]["kind"] == "correction"
        rows = memory.list_memories(conn, kind="correction")
        assert rows and "async" in rows[0]["text"]
    finally:
        conn.close()


def test_delete_memory_immediately_disappears(tmp_path):
    conn = _conn(tmp_path)
    try:
        row = memory.add_memory(conn, "lesson", "先检索再回答")
        assert memory.delete_memory(conn, row["id"]) is True
        assert memory.list_memories(conn) == []
        assert memory.delete_memory(conn, row["id"]) is False
    finally:
        conn.close()


def test_unknown_kind_rejected(tmp_path):
    conn = _conn(tmp_path)
    try:
        with pytest.raises(ValueError):
            memory.add_memory(conn, "random", "x")
    finally:
        conn.close()
