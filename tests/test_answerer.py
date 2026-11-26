from dossier_agent.agent import answerer

CHUNK = {
    "chunk_id": "c-000",
    "doc_id": "d1",
    "source_id": "langgraph",
    "path": "checkpointers.mdx",
    "title": "Checkpointers",
    "heading": "Persistence",
    "page": None,
    "text": (
        "LangGraph stores checkpoints in SQLite and resumes a run from the latest checkpoint. "
        "Temporal replays event history instead."
    ),
}


class _Config:
    model = "fake-model"


class _NoJSON:
    available = True
    config = _Config()

    def chat_json(self, messages, **kwargs):
        raise ValueError("no parseable JSON object")


class _ListJSON:
    available = True
    config = _Config()

    def chat_json(self, messages, **kwargs):
        return [{"answer": "not an object"}], {}


class _EmptyJSON:
    available = True
    config = _Config()

    def chat_json(self, messages, **kwargs):
        return {"answer": "", "claims": [], "missing": []}, {}


QUOTE_CHUNK = {
    **CHUNK,
    "text": (
        "The Python default is 25 super-steps.\n\n"
        ":::js\nThe JavaScript default is 25 super-steps.\n:::"
    ),
}


class _QuoteJSON:
    available = True
    config = _Config()

    def chat_json(self, messages, **kwargs):
        return {
            "answer": "JavaScript 的默认值是 25 个 super-step。",
            "claims": [
                {
                    "text": "JavaScript 的默认值是 25 个 super-step。",
                    "covers": [0],
                    "citations": [
                        {
                            "chunk_id": "c-000",
                            "quote": "The JavaScript default is 25 super-steps.",
                        }
                    ],
                }
            ],
            "missing": [],
        }, {}


def test_answer_prompt_requires_atomic_claims():
    prompt = answerer.ANSWER_SYSTEM.lower()
    assert "one claim states exactly one fact" in prompt
    assert "support the whole claim by itself" in prompt
    assert "full sentence" in prompt
    assert "numeric total" in prompt
    assert "own documentation" in prompt
    assert "integration" in prompt


def test_normalize_expands_quote_to_include_platform_marker():
    result = answerer.draft("What is the default?", ["default?"], [QUOTE_CHUNK], llm=_QuoteJSON())

    assert result["mode"] == "agent"
    quote = result["claims"][0]["citations"][0]["quote"]
    assert ":::js" in quote
    assert "The JavaScript default is 25 super-steps." in quote
    assert quote in QUOTE_CHUNK["text"]


def test_unparseable_answer_json_falls_back_to_extractive():
    result = answerer.draft("How is state saved?", ["How?"], [CHUNK], llm=_NoJSON())

    assert result["mode"] == "extractive"
    assert result["used_llm"] is False
    assert result["claims"]
    assert any("回答模型调用失败" in item for item in result["warnings"])


def test_non_object_answer_json_falls_back_to_extractive():
    result = answerer.draft("How is state saved?", ["How?"], [CHUNK], llm=_ListJSON())

    assert result["mode"] == "extractive"
    assert result["claims"]


def test_empty_answer_json_falls_back_to_extractive():
    result = answerer.draft("How is state saved?", ["How?"], [CHUNK], llm=_EmptyJSON())

    assert result["mode"] == "extractive"
    assert result["used_llm"] is False
    assert result["claims"]
    assert any("空结果" in item for item in result["warnings"])
