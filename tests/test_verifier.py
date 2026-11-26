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

TABLE_TEXT = """8B
70B
405B
Layers
32
80
126
Model Dimension
4,096
8192
16,384
FFN Dimension
14,336
28,672
53,248
Attention Heads
32
64
128
Key/Value Heads
8
8
8
Peak Learning Rate
3 x 10-4
1.5 x 10-4
8 x 10-5
Activation Function
SwiGLU
Vocabulary Size
128,000
Positional Embeddings
RoPE (theta = 500, 000)
Table 3 Overview of the key hyperparameters of Llama 3.
"""


def test_table_quote_gets_column_mapping():
    llm = RecordingLLM()
    claim = {
        "text": "Llama 3 405B 使用 128 个 attention heads。",
        "citations": [
            {"chunk_id": "c1", "quote": "Attention Heads\n32\n64\n128"},
        ],
    }
    result = verifier.verify(
        [claim],
        {"c1": {"chunk_id": "c1", "text": TABLE_TEXT}},
        ["405B 的 attention heads 是多少？"],
        llm=llm,
    )

    user_prompt = llm.messages[1]["content"]
    assert "quote 1 table mapping: columns: 8B | 70B | 405B" in user_prompt
    assert "Attention Heads: 32 (8B), 64 (70B), 128 (405B)" in user_prompt
    assert result["claims"][0]["status"] == "supported"


def test_table_mapping_not_added_for_plain_quote():
    prompt = verifier._user_prompt(
        [{"text": "x", "citations": [{"chunk_id": "c1", "quote": FIRST}]}],
        [0],
        {"c1": {"chunk_id": "c1", "text": TABLE_TEXT}},
    )

    assert FIRST in prompt
    assert "table mapping" not in prompt
