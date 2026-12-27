"""Tests for the OpenRouter provider."""

import httpx
import pytest

from condenseit.providers import openrouter_provider
from condenseit.providers.openrouter_provider import OpenRouterSummarizer


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_chat_retries_transient_errors(monkeypatch, status):
    responses = [
        httpx.Response(status),
        httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}),
    ]

    def fake_post(self, url, **kwargs):
        response = responses.pop(0)
        response.request = httpx.Request("POST", url)
        return response

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    monkeypatch.setattr(openrouter_provider.time, "sleep", lambda _: None)

    summarizer = OpenRouterSummarizer(model="test", api_key="test")

    assert summarizer._chat([{"role": "user", "content": "hi"}]) == "ok"
    assert not responses
