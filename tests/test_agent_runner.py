import json

from dossier_agent.agent import planner, verifier
from dossier_agent.agent import runner as runner_module
from dossier_agent.agent.runner import AgentRunner
from dossier_agent.agent.state import get_run
from dossier_agent.index import store
from dossier_agent.llm.client import LLMResponse

CHUNK_TEXT = (
    "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint. "
    "Temporal replays event history instead."
)


def _db(tmp_path, text=CHUNK_TEXT):
    path = tmp_path / "agent.sqlite"
    conn = store.connect(path)
    store.build_index(
        [
            {
                "chunk_id": "c-000",
                "doc_id": "d1",
                "source_id": "langgraph",
                "path": "checkpointers.mdx",
                "title": "Checkpointers",
                "page": None,
                "heading": "Persistence",
                "text": text,
                "chars": len(text),
                "tokens_est": len(text) // 4,
                "ordinal": 0,
            }
        ],
        conn,
    )
    conn.close()
    return path


class FakeAgentLLM:
    available = True

    class Config:
        model = "fake-model"

    config = Config()

    def __init__(self, *, clarify_on_first=False):
        self.calls = 0
        self.clarify_on_first = clarify_on_first

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        self.calls += 1
        system = messages[0]["content"]
        user = messages[1]["content"] if len(messages) > 1 else ""
        if system == planner.PLANNER_SYSTEM:
            if self.clarify_on_first and "Already clarified: False" in user:
                payload = {
                    "sub_questions": ["LangGraph 的检查点存在哪里？"],
                    "search_queries": [],
                    "clarification_needed": True,
                    "clarification_question": "你问的是 LangGraph 还是 Temporal？",
                }
            else:
                payload = {
                    "sub_questions": ["LangGraph 如何保存和恢复状态？"],
                    "search_queries": ["LangGraph checkpoint persistence"],
                    "clarification_needed": False,
                    "clarification_question": "",
                }
        elif system == verifier.VERIFY_SYSTEM:
            payload = {
                "verdicts": [
                    {"id": index, "verdict": "yes", "reason": "引用直接支持结论"}
                    for index in range(10)
                ]
            }
        else:
            payload = {
                "answer": "LangGraph 把检查点写入 SQLite，并从最近的检查点恢复运行。",
                "claims": [
                    {
                        "text": "LangGraph 用 SQLite 保存检查点并从中恢复。",
                        "covers": [0],
                        "citations": [{"chunk_id": "c-000", "quote": CHUNK_TEXT}],
                    }
                ],
                "missing": [],
            }
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake-model",
            prompt_tokens=100,
            completion_tokens=20,
            latency_ms=3,
        )


class NoKeyLLM:
    available = False


class PlanOnlyLLM:
    available = True

    def __init__(self):
        self.calls = 0

    def chat_json(self, messages, **kwargs):
        self.calls += 1
        return (
            {
                "sub_questions": ["LangGraph 的检查点存在哪里？"],
                "search_queries": ["model generated query"],
                "clarification_needed": True,
                "clarification_question": "你问的是 LangGraph 还是 Temporal？",
            },
            None,
        )


def test_force_plan_keeps_fixed_query_and_can_clarify():
    llm = PlanOnlyLLM()
    result = planner.plan(
        "checkpoint 存在哪里？",
        llm=llm,
        search_query="checkpoint persistence",
        force_plan=True,
    )
    assert llm.calls == 1
    assert result["search_queries"] == ["checkpoint persistence"]
    assert result["clarification_needed"] is True


def test_named_product_is_not_clarified():
    llm = PlanOnlyLLM()
    result = planner.plan(
        "LangGraph 的 RetryPolicy 默认 max_attempts 是多少？",
        llm=llm,
        search_query="max_attempts default",
        force_plan=True,
    )
    assert llm.calls == 1
    assert result["clarification_needed"] is False
    assert result["clarification_question"] == ""


def test_both_sides_is_not_clarified():
    llm = PlanOnlyLLM()
    result = planner.plan(
        "两边对节点失败的默认重试次数差多少？",
        llm=llm,
        search_query="LangGraph RetryPolicy default attempts vs Temporal RetryPolicy",
        force_plan=True,
    )
    assert llm.calls == 1
    assert result["clarification_needed"] is False
    assert result["clarification_question"] == ""


def test_agent_returns_supported_claim(tmp_path):
    fake = FakeAgentLLM()
    result = AgentRunner(
        db_path=_db(tmp_path),
        client=fake,
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
    ).start("LangGraph 如何保存和恢复状态？")
    assert result["mode"] == "agent"
    assert result["claims"][0]["status"] == "supported"
    assert result["citations"][0]["status"] == "supported"
    assert len(result["citations"]) == 1
    assert result["budget"]["calls"] == 2
    assert result["cost"]["calls"] == 2
    assert fake.calls == 2


def test_agent_refuses_when_no_candidate(tmp_path):
    result = AgentRunner(
        db_path=_db(tmp_path),
        client=FakeAgentLLM(),
        search_query="zzzznotfound",
        use_rerank=False,
    ).start("完全不相关的问题")
    assert result["mode"] == "refused"
    assert result["budget"]["calls"] == 0
    assert result["citations"] == []


def test_agent_refuses_without_key_on_low_coverage(tmp_path):
    text = "The default value is documented here."
    result = AgentRunner(
        db_path=_db(tmp_path, text),
        client=NoKeyLLM(),
        search_query="Kubernetes Helm chart replica default value",
        use_rerank=False,
    ).start("Kubernetes Helm chart 的 replica 默认值是多少？")
    assert result["mode"] == "refused"
    assert "覆盖率" in result["refusal_reason"]
    assert result["budget"]["calls"] == 0
    assert result["near_miss"]
    assert "已检查 1 篇文档" in result["answer"]


def test_high_coverage_is_not_refused(tmp_path):
    text = "LangGraph checkpoint persistence covers graph state across runs."
    result = AgentRunner(
        db_path=_db(tmp_path, text),
        client=NoKeyLLM(),
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
    ).start("LangGraph 如何保存和恢复状态？")
    assert result["mode"] != "refused"
    assert "覆盖率" not in result.get("refusal_reason", "")


def test_clarification_then_resume(tmp_path):
    fake = FakeAgentLLM(clarify_on_first=True)
    runner = AgentRunner(
        db_path=_db(tmp_path),
        client=fake,
        search_query=None,
        use_rerank=False,
    )
    first = runner.start("状态怎么保存？")
    assert first["mode"] == "clarify"
    assert "LangGraph" in first["answer"]
    assert first["cost"]["calls"] == 1
    run_id = first["run_id"]
    conn = store.connect(runner.db_path)
    assert get_run(conn, run_id)["status"] == "awaiting_input"
    conn.close()

    second = runner.resume(run_id, answer="LangGraph")
    assert second["mode"] == "agent"
    assert second["claims"][0]["status"] == "supported"


class FakeEmbedder:
    name = "fake-embed"
    dim = 2

    def embed_query(self, text):
        return [1.0, 0.0]

    def embed_passages(self, texts):
        return [[1.0, 0.0] for _ in texts]


def test_clarification_resume_restores_vector_flag(tmp_path, monkeypatch):
    fake = FakeAgentLLM(clarify_on_first=True)
    runner = AgentRunner(
        db_path=_db(tmp_path),
        client=fake,
        use_rerank=False,
        use_vector=True,
        embedder=FakeEmbedder(),
    )
    first = runner.start("状态怎么保存？")
    assert first["mode"] == "clarify"

    conn = store.connect(runner.db_path)
    saved = get_run(conn, first["run_id"])
    conn.close()
    assert saved["state"]["use_vector"] is True

    loaded = []

    def fake_get_embedder(*, required=False):
        loaded.append(required)
        return FakeEmbedder()

    monkeypatch.setattr(runner_module, "get_embedder", fake_get_embedder)
    resumed = AgentRunner(
        db_path=runner.db_path,
        client=FakeAgentLLM(),
        search_query=None,
        use_rerank=False,
    )
    second = resumed.resume(first["run_id"], answer="LangGraph")
    assert second["mode"] == "agent"
    assert loaded == [True]
    assert resumed.use_vector is True


def test_budget_stop_returns_partial_evidence(tmp_path):
    result = AgentRunner(
        db_path=_db(tmp_path),
        client=FakeAgentLLM(),
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
        max_calls=0,
    ).start("LangGraph 如何保存和恢复状态？")
    assert result["mode"] == "budget_stop"
    assert result["budget_exhausted"] is True
    assert result["citations"]


class FallbackLLM:
    """Round 1: one supported and one unsupported claim. Round 2: empty draft."""

    available = True

    class Config:
        model = "fake-model"

    config = Config()

    def __init__(self):
        self.calls = 0
        self.answer_calls = 0

    def chat(self, messages, *, temperature=0.0, max_tokens=1024, json_mode=False):
        self.calls += 1
        system = messages[0]["content"]
        if system == planner.PLANNER_SYSTEM:
            payload = {
                "sub_questions": ["LangGraph 如何保存和恢复状态？"],
                "search_queries": ["LangGraph checkpoint persistence"],
                "clarification_needed": False,
                "clarification_question": "",
            }
        elif system == planner.FOLLOWUP_SYSTEM:
            payload = {"search_queries": ["LangGraph checkpoint persistence"]}
        elif system == verifier.VERIFY_SYSTEM:
            payload = {
                "verdicts": [
                    {"id": 0, "verdict": "yes", "reason": "引用直接支持结论"},
                    {"id": 1, "verdict": "no", "reason": "引用没有覆盖这条细节"},
                ]
            }
        else:
            self.answer_calls += 1
            if self.answer_calls == 1:
                payload = {
                    "answer": "第一轮已经给出可核验的结论。",
                    "claims": [
                        {
                            "text": "LangGraph 用 SQLite 保存检查点。",
                            "covers": [0],
                            "citations": [{"chunk_id": "c-000", "quote": CHUNK_TEXT}],
                        },
                        {
                            "text": "LangGraph 还会把检查点写入一个未被引文覆盖的位置。",
                            "covers": [0],
                            "citations": [{"chunk_id": "c-000", "quote": CHUNK_TEXT}],
                        },
                    ],
                    "missing": ["未覆盖的细节"],
                }
            else:
                payload = {"answer": "", "claims": [], "missing": []}
        return LLMResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model="fake-model",
            prompt_tokens=100,
            completion_tokens=20,
            latency_ms=3,
        )


def test_empty_followup_round_falls_back_to_supported_claims(tmp_path, monkeypatch):
    fake = FallbackLLM()
    drafts = 0

    def fake_draft(*args, **kwargs):
        nonlocal drafts
        drafts += 1
        if drafts == 1:
            return {
                "answer": "第一轮已经给出可核验的结论。",
                "claims": [
                    {
                        "text": "LangGraph 用 SQLite 保存检查点。",
                        "covers": [0],
                        "citations": [{"chunk_id": "c-000", "quote": CHUNK_TEXT}],
                    },
                    {
                        "text": "LangGraph 还会把检查点写入一个未被引文覆盖的位置。",
                        "covers": [0],
                        "citations": [{"chunk_id": "c-000", "quote": CHUNK_TEXT}],
                    },
                ],
                "missing": ["未覆盖的细节"],
                "mode": "agent",
                "warnings": [],
                "used_llm": True,
            }
        return {
            "answer": "",
            "claims": [],
            "missing": [],
            "mode": "agent",
            "warnings": [],
            "used_llm": True,
        }

    monkeypatch.setattr(runner_module.answerer, "draft", fake_draft)
    result = AgentRunner(
        db_path=_db(tmp_path),
        client=fake,
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
    ).start("LangGraph 如何保存和恢复状态？")
    assert drafts == 2
    assert result["mode"] == "agent"
    assert [claim["text"] for claim in result["claims"]] == [
        "LangGraph 用 SQLite 保存检查点。"
    ]
    assert result["claims"][0]["status"] == "supported"
    assert any("改用第 1 轮" in warning for warning in result["warnings"])


def test_resume_finished_run_is_idempotent(tmp_path):
    fake = FakeAgentLLM()
    runner = AgentRunner(
        db_path=_db(tmp_path),
        client=fake,
        search_query="LangGraph checkpoint persistence",
        use_rerank=False,
    )
    first = runner.start("LangGraph 如何保存和恢复状态？")
    calls = first["budget"]["calls"]
    again = runner.resume(first["run_id"])
    assert again["answer"] == first["answer"]
    assert again["budget"]["calls"] == calls
    assert fake.calls == calls
