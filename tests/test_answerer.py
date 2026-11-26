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


def test_answer_prompt_requires_atomic_claims():
    prompt = answerer.ANSWER_SYSTEM.lower()
    assert "one claim states exactly one fact" in prompt
    assert "support the whole claim by itself" in prompt
    assert "own documentation" in prompt
    assert "integration" in prompt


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
