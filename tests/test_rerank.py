from dossier_agent.llm.client import LLMClient, LLMConfig, LLMResponse
from dossier_agent.retrieval.rerank import build_prompt, rerank


CANDIDATES = [
    {"chunk_id": "a", "title": "A", "heading": "Alpha", "text": "first candidate"},
    {"chunk_id": "b", "title": "B", "heading": "Beta", "text": "second candidate"},
    {"chunk_id": "c", "title": "C", "heading": "Gamma", "text": "third candidate"},
]


class FakeClient:
    available = True

    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error

    def chat_json(self, messages, **kwargs):
        if self.error:
            raise self.error
        return self.payload, LLMResponse(text="{}", model="fake", prompt_tokens=10, completion_tokens=5)


def test_build_prompt_lists_ids_and_truncates_text():
    prompt = build_prompt("question", CANDIDATES, top_k=2)
    assert "id=a" in prompt
    assert "Question: question" in prompt


def test_rerank_reorders_and_keeps_reasons():
    client = FakeClient(
        {
            "ranking": [
                {"id": "c", "reason": "most relevant"},
                {"id": "a", "reason": "partly relevant"},
            ]
        }
    )
    result = rerank("question", CANDIDATES, top_k=2, client=client)
    assert result.chunk_ids == ["c", "a"]
    assert result.used_llm is True
    assert result.reasons["c"] == "most relevant"
    assert result.response is not None


def test_rerank_drops_unknown_ids_and_fills_missing():
    client = FakeClient({"ranking": [{"id": "ghost"}, {"id": "b"}]})
    result = rerank("question", CANDIDATES, top_k=3, client=client)
    assert result.chunk_ids == ["b", "a", "c"]
    assert "ghost" not in result.chunk_ids


def test_rerank_all_invalid_falls_back():
    client = FakeClient({"ranking": [{"id": "ghost"}]})
    result = rerank("question", CANDIDATES, top_k=2, client=client)
    assert result.chunk_ids == ["a", "b"]
    assert result.used_llm is False
    assert "回退" in result.warning


def test_rerank_without_key_falls_back():
    client = LLMClient(LLMConfig(api_key=None))
    result = rerank("question", CANDIDATES, top_k=2, client=client)
    assert result.chunk_ids == ["a", "b"]
    assert result.used_llm is False
    assert "DEEPSEEK_API_KEY" in result.warning


def test_rerank_protocol_error_falls_back():
    client = FakeClient(error=ValueError("bad json"))
    result = rerank("question", CANDIDATES, top_k=2, client=client)
    assert result.chunk_ids == ["a", "b"]
    assert "回退" in result.warning


def test_rerank_empty_candidates():
    result = rerank("question", [], top_k=2, client=FakeClient({}))
    assert result.chunk_ids == []
    assert result.warning == "no candidates"
