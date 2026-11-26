import json

import httpx
import pytest

from dossier_agent.llm.client import LLMClient, LLMConfig, LLMError, extract_json


def test_extract_json_plain_and_fenced():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Here you go:\n```json\n{"a": 2}\n```') == {"a": 2}
    assert extract_json('prefix [1, 2] suffix') == [1, 2]


def test_extract_json_rejects_garbage():
    with pytest.raises(ValueError):
        extract_json("not json at all")


def _client(handler):
    config = LLMConfig(api_key="test-key", base_url="https://example.test/v1", model="test-model")
    return LLMClient(config=config, http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_chat_parses_content_and_usage():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer test-key"
        payload = json.loads(request.content)
        assert payload["model"] == "test-model"
        assert payload["response_format"] == {"type": "json_object"}
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        )

    client = _client(handler)
    value, response = client.chat_json([{"role": "user", "content": "hi"}])
    assert value == {"ok": True}
    assert response.prompt_tokens == 12
    assert response.total_tokens == 15


def test_chat_json_rejects_truncated_output():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "message": {"content": '{"answer": "cut off", "claims": ['},
                        "finish_reason": "length",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 16},
            },
        )

    client = _client(handler)
    with pytest.raises(LLMError) as excinfo:
        client.chat_json([{"role": "user", "content": "hi"}])
    assert "截断" in str(excinfo.value)


def test_chat_records_finish_reason():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {"message": {"content": "ok"}, "finish_reason": "stop"}
                ],
            },
        )

    response = _client(handler).chat([{"role": "user", "content": "hi"}])
    assert response.finish_reason == "stop"


def test_chat_http_error_raises_llm_error():
    def handler(request):
        return httpx.Response(500, text="boom")

    client = _client(handler)
    with pytest.raises(LLMError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert "500" in str(excinfo.value)


def test_chat_without_key_raises():
    client = LLMClient(LLMConfig(api_key=None))
    with pytest.raises(LLMError):
        client.chat([{"role": "user", "content": "hi"}])
