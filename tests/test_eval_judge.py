import json

import pytest

from dossier_agent.eval.judge import JUDGE_SYSTEM, judge_answer
from dossier_agent.llm.client import LLMClient, LLMConfig, LLMError, LLMResponse


class FakeJudge:
    available = True

    def __init__(self, payload):
        self.payload = payload
        self.messages = None

    def chat_json(self, messages, **kwargs):
        self.messages = messages
        return self.payload, LLMResponse(
            text="{}", model="fake-judge", prompt_tokens=120, completion_tokens=30
        )


def test_judge_returns_score_and_cost():
    fake = FakeJudge(
        {
            "score": 2,
            "reason": "覆盖了退出时机和崩溃后果",
            "missing": [],
            "refused": False,
            "clarified": False,
        }
    )
    result = judge_answer(
        {
            "question": "exit 模式崩溃会怎样？",
            "type": "single_doc",
            "answerable": True,
            "needs_clarification": False,
            "gold_answer": "只在退出时持久化，崩溃丢中间状态。",
            "gold_evidence": [{"quote": "persists changes only when graph execution exits"}],
            "notes": "要点：退出时写",
        },
        {"answer": "崩溃会丢失中间状态。", "claims": []},
        client=fake,
    )
    assert result["score"] == 2
    assert result["refused"] is False
    assert result["cost"]["calls"] == 1
    assert result["cost"]["cost_usd"] > 0
    assert fake.messages[0]["content"] == JUDGE_SYSTEM
    assert "Gold answer" in fake.messages[1]["content"]
    assert "persists changes only" in fake.messages[1]["content"]


def test_judge_clamps_score_and_keeps_flags():
    fake = FakeJudge({"score": 7, "reason": "too high", "refused": True, "clarified": True})
    result = judge_answer(
        {"question": "q", "type": "no_answer", "gold_answer": "没有", "answerable": False},
        {"answer": "没有相关信息。"},
        client=fake,
    )
    assert result["score"] == 2
    assert result["refused"] is True
    assert result["clarified"] is True


def test_judge_requires_key():
    client = LLMClient(LLMConfig(api_key=None))
    with pytest.raises(LLMError):
        judge_answer({"question": "q"}, {"answer": "a"}, client=client)
