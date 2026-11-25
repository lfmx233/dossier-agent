import pytest

from dossier_agent.agent.llm import BudgetedLLM, request_hash
from dossier_agent.agent.state import (
    Budget,
    BudgetExceeded,
    RunContext,
    cost_usd,
    step_key,
)
from dossier_agent.index import store
from dossier_agent.llm.client import LLMResponse


class FakeLLM:
    available = True

    class Config:
        model = "fake-model"

    config = Config()

    def __init__(self):
        self.calls = 0

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        self.calls += 1
        return LLMResponse(
            text='{"ok": true}',
            model="fake-model",
            prompt_tokens=100,
            completion_tokens=20,
            latency_ms=7,
        )


def _ctx(tmp_path):
    conn = store.connect(tmp_path / "state.sqlite")
    return conn, RunContext.create(conn, "test question")


def test_step_key_is_deterministic():
    first = step_key("run-1", "plan", {"b": 2, "a": 1})
    second = step_key("run-1", "plan", {"a": 1, "b": 2})
    assert first == second
    assert first != step_key("run-2", "plan", {"a": 1, "b": 2})
    assert len(first) == 16


def test_budget_hard_stops_before_second_call():
    budget = Budget(max_calls=1, max_usd=1.0)
    budget.check_call(10)
    budget.record(prompt_tokens=10, completion_tokens=2, cost_usd=0.0001)
    with pytest.raises(BudgetExceeded) as exc:
        budget.check_call(10)
    assert "调用数" in str(exc.value)
    assert budget.exhausted is True


def test_step_result_is_cached_after_reload(tmp_path):
    conn, ctx = _ctx(tmp_path)
    calls = []

    def work():
        calls.append(1)
        return {"value": 42}

    assert ctx.step("plan", {"q": "x"}, work).cached is False
    ctx.save()
    conn.close()

    conn = store.connect(tmp_path / "state.sqlite")
    ctx2 = RunContext.load(conn, ctx.state.run_id)
    result = ctx2.step("plan", {"q": "x"}, work)
    assert result.cached is True
    assert result.output == {"value": 42}
    assert calls == [1]
    conn.close()


def test_budgeted_llm_caches_identical_request(tmp_path):
    conn, ctx = _ctx(tmp_path)
    fake = FakeLLM()
    llm = BudgetedLLM(ctx, fake)
    messages = [{"role": "user", "content": "hello"}]
    first = llm.chat(messages)
    second = llm.chat(messages)
    assert first.cached is False
    assert second.cached is True
    assert fake.calls == 1
    assert ctx.budget.calls == 1
    row = conn.execute("SELECT COUNT(*) AS n FROM llm_calls").fetchone()
    assert row["n"] == 1
    assert ctx.budget.cost_usd == cost_usd(100, 20)
    reloaded = RunContext.load(conn, ctx.state.run_id)
    assert reloaded.budget.calls == 1
    assert reloaded.budget.cost_usd == cost_usd(100, 20)
    conn.close()


def test_request_hash_changes_with_json_mode():
    messages = [{"role": "user", "content": "hello"}]
    plain = request_hash("m", messages, temperature=0.0, max_tokens=10, json_mode=False)
    json_mode = request_hash("m", messages, temperature=0.0, max_tokens=10, json_mode=True)
    assert plain != json_mode
