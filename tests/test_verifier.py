"""Verifier prompt construction and multi-quote handling."""

from dossier_agent.agent import verifier

TEXT = (
    "LangGraph persists changes only when graph execution exits. "
    "The async mode writes while the next step executes."
)
FIRST = "LangGraph persists changes only when graph execution exits."
SECOND = "The async mode writes while the next step executes."


class RecordingLLM:
    available = True

    def __init__(self) -> None:
        self.messages = []

    def chat_json(self, messages, **kwargs):
        self.messages = messages
        return (
            {"verdicts": [{"id": 0, "verdict": "yes", "reason": "第二条引用支持"}]},
            {},
        )


def test_verifier_sends_all_quotes_and_accepts_a_supporting_one():
    llm = RecordingLLM()
    claim = {
        "text": "exit 模式只在图退出时持久化。",
        "citations": [
            {"chunk_id": "c1", "quote": FIRST},
            {"chunk_id": "c1", "quote": SECOND},
        ],
    }
    result = verifier.verify(
        [claim],
        {"c1": {"chunk_id": "c1", "text": TEXT}},
        ["exit 模式何时持久化？"],
        llm=llm,
    )

    user_prompt = llm.messages[1]["content"]
    assert "quote 1:" in user_prompt
    assert "quote 2:" in user_prompt
    assert SECOND in user_prompt
    assert result["claims"][0]["status"] == "supported"
