"""Tests for the OpenAI-compatible provider and related config / factory wiring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from condenseit.config import AppConfig, LlmConfig, load_config
from condenseit.providers.base import (
    CHAT_SYSTEM_PROMPT,
    SummarizerProvider,
    build_chat_user_prompt,
)
from condenseit.providers.openai_provider import OpenAISummarizer

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_httpx_response(body: dict[str, Any], status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body
    resp.headers = {}
    resp.raise_for_status = MagicMock()
    return resp


def _chat_response(content: str) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": content}}],
    }


# ---------------------------------------------------------------------------
# Shared helpers in base.py
# ---------------------------------------------------------------------------


class TestSharedPromptHelpers:
    def test_chat_system_prompt_is_exported(self) -> None:
        assert isinstance(CHAT_SYSTEM_PROMPT, str)
        assert "JSON" in CHAT_SYSTEM_PROMPT
        assert len(CHAT_SYSTEM_PROMPT) > 20

    def test_build_chat_user_prompt_contains_title_and_content(self) -> None:
        prompt = build_chat_user_prompt("My Title", "Some content here")
        assert "My Title" in prompt
        assert "Some content here" in prompt

    def test_build_chat_user_prompt_default_takeaways(self) -> None:
        prompt = build_chat_user_prompt("T", "C")
        for i in range(1, 6):
            assert f"<takeaway {i}>" in prompt

    def test_build_chat_user_prompt_custom_takeaways(self) -> None:
        prompt = build_chat_user_prompt("T", "C", max_key_takeaways=3)
        assert "<takeaway 3>" in prompt
        assert "<takeaway 4>" not in prompt

    def test_build_chat_user_prompt_paragraph_singular(self) -> None:
        prompt = build_chat_user_prompt("T", "C", max_summary_paragraphs=1)
        assert "1 paragraph" in prompt
        assert "paragraphs" not in prompt

    def test_build_chat_user_prompt_paragraph_plural(self) -> None:
        prompt = build_chat_user_prompt("T", "C", max_summary_paragraphs=3)
        assert "3 paragraphs" in prompt

    def test_openrouter_provider_uses_shared_helpers(self) -> None:
        """OpenRouterSummarizer must import from base, not define locally."""
        import inspect

        import condenseit.providers.openrouter_provider as orp

        source = inspect.getsource(orp)
        # The old local definitions should be gone (check for assignment, not substring)
        assert "_SYSTEM_PROMPT =" not in source
        assert "def _build_user_prompt" not in source
        # And the shared helpers should be imported and used (build_chat_system_prompt
        # replaced the static CHAT_SYSTEM_PROMPT constant to support dynamic language).
        assert "build_chat_system_prompt" in source
        assert "build_chat_user_prompt" in source


# ---------------------------------------------------------------------------
# OpenAISummarizer unit tests
# ---------------------------------------------------------------------------


class TestOpenAISummarizerInit:
    def test_model_name_property(self) -> None:
        s = OpenAISummarizer("gpt-4o", "http://localhost:1234/v1")
        assert s.model_name == "gpt-4o"

    def test_trailing_slash_stripped_from_base_url(self) -> None:
        s = OpenAISummarizer("m", "http://localhost:8000/v1/")
        assert s.base_url == "http://localhost:8000/v1"

    def test_empty_api_key_allowed(self) -> None:
        s = OpenAISummarizer("m", "http://localhost:8000/v1", api_key="")
        assert s.api_key == ""

    def test_is_summarizer_provider(self) -> None:
        s = OpenAISummarizer("m", "http://localhost:8000/v1")
        assert isinstance(s, SummarizerProvider)


_HTTPX_CLIENT = "condenseit.providers.openai_provider.httpx.Client"


class TestOpenAISummarizerChat:
    def _make_summarizer(self) -> OpenAISummarizer:
        return OpenAISummarizer(
            model="test-model",
            base_url="http://localhost:1234/v1",
            api_key="sk-test",
        )

    def test_posts_to_chat_completions_endpoint(self) -> None:
        summarizer = self._make_summarizer()
        fake_resp = _make_httpx_response(_chat_response("hello"))
        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = fake_resp
            mock_client_cls.return_value = mock_client

            result = summarizer._chat([{"role": "user", "content": "hi"}])

        call_args = mock_client.post.call_args
        assert call_args[0][0] == "http://localhost:1234/v1/chat/completions"
        assert result == "hello"

    def test_sends_bearer_auth_header(self) -> None:
        summarizer = self._make_summarizer()
        fake_resp = _make_httpx_response(_chat_response("ok"))
        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = fake_resp
            mock_client_cls.return_value = mock_client

            summarizer._chat([{"role": "user", "content": "hi"}])

        _, kwargs = mock_client.post.call_args
        assert kwargs["headers"]["Authorization"] == "Bearer sk-test"

    def test_no_auth_header_when_api_key_empty(self) -> None:
        summarizer = OpenAISummarizer("m", "http://localhost:1234/v1", api_key="")
        fake_resp = _make_httpx_response(_chat_response("ok"))
        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = fake_resp
            mock_client_cls.return_value = mock_client

            summarizer._chat([{"role": "user", "content": "hi"}])

        _, kwargs = mock_client.post.call_args
        assert "Authorization" not in kwargs["headers"]

    def test_sends_model_in_payload(self) -> None:
        summarizer = self._make_summarizer()
        fake_resp = _make_httpx_response(_chat_response("ok"))
        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = fake_resp
            mock_client_cls.return_value = mock_client

            summarizer._chat([{"role": "user", "content": "hi"}])

        _, kwargs = mock_client.post.call_args
        assert kwargs["json"]["model"] == "test-model"

    def _post_payload(self, summarizer: OpenAISummarizer) -> dict[str, Any]:
        fake_resp = _make_httpx_response(_chat_response("ok"))
        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = fake_resp
            mock_client_cls.return_value = mock_client
            summarizer._chat([{"role": "user", "content": "hi"}])
        return mock_client.post.call_args[1]["json"]

    def test_default_payload_unchanged(self) -> None:
        payload = self._post_payload(self._make_summarizer())
        assert payload["max_tokens"] == 1400
        assert payload["temperature"] == 0.3
        assert set(payload) == {"model", "messages", "temperature", "max_tokens"}

    def test_custom_max_tokens_temperature_extra_body(self) -> None:
        summarizer = OpenAISummarizer(
            "m",
            "http://localhost:1234/v1",
            max_tokens=4096,
            temperature=0.1,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        payload = self._post_payload(summarizer)
        assert payload["max_tokens"] == 4096
        assert payload["temperature"] == 0.1
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}

    def test_extra_body_cannot_override_core_fields(self) -> None:
        summarizer = OpenAISummarizer(
            "real-model",
            "http://localhost:1234/v1",
            extra_body={"model": "evil", "messages": [], "max_tokens": 1},
        )
        payload = self._post_payload(summarizer)
        assert payload["model"] == "real-model"
        assert payload["messages"]
        assert payload["max_tokens"] == 1400

    def test_empty_choices_returns_empty_string(self) -> None:
        summarizer = self._make_summarizer()
        fake_resp = _make_httpx_response({"choices": []})
        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = fake_resp
            mock_client_cls.return_value = mock_client

            result = summarizer._chat([{"role": "user", "content": "hi"}])

        assert result == ""

    def test_retries_on_429(self) -> None:
        summarizer = self._make_summarizer()
        rate_limited = _make_httpx_response({}, status_code=429)
        rate_limited.raise_for_status = MagicMock(side_effect=Exception("429"))
        rate_limited.headers = {"Retry-After": "0"}
        ok_resp = _make_httpx_response(_chat_response("done"))

        with patch(_HTTPX_CLIENT) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.side_effect = [rate_limited, ok_resp]
            mock_client_cls.return_value = mock_client
            with patch("condenseit.providers.openai_provider.time.sleep"):
                result = summarizer._chat([{"role": "user", "content": "hi"}])

        assert result == "done"
        assert mock_client.post.call_count == 2


class TestOpenAISummarizerSummarize:
    _GOOD_JSON = json.dumps(
        {
            "tldr": "Quick summary.",
            "key_takeaways": ["Point A", "Point B"],
            "summary": "Detailed text here.",
            "topics": ["ai", "news"],
            "entities": ["OpenAI"],
            "novelty": 3,
        }
    )

    def _make_summarizer(self) -> OpenAISummarizer:
        return OpenAISummarizer(
            model="test-model",
            base_url="http://localhost:1234/v1",
            api_key="sk-test",
        )

    def _patch_chat(self, summarizer: OpenAISummarizer, content: str) -> Any:
        return patch.object(summarizer, "_chat", return_value=content)

    def test_summarize_article_returns_article_summary(self) -> None:
        summarizer = self._make_summarizer()
        with self._patch_chat(summarizer, self._GOOD_JSON):
            result = summarizer.summarize_article(
                {"title": "Test Article", "content": "Some content."}
            )
        assert result["tldr"] == "Quick summary."
        assert result["key_takeaways"] == ["Point A", "Point B"]
        assert result["summary"] == "Detailed text here."
        assert result["topics"] == ["ai", "news"]
        assert result["novelty"] == 3

    def test_summarize_article_sends_system_prompt(self) -> None:
        summarizer = self._make_summarizer()
        captured: list[Any] = []

        def capture(messages: list[Any], **kw: Any) -> str:
            captured.extend(messages)
            return self._GOOD_JSON

        with patch.object(summarizer, "_chat", side_effect=capture):
            summarizer.summarize_article({"title": "T", "content": "C"})
        assert captured[0]["role"] == "system"
        assert captured[0]["content"] == CHAT_SYSTEM_PROMPT

    def test_summarize_article_truncates_content_to_4000_chars(self) -> None:
        summarizer = self._make_summarizer()
        long_content = "x" * 10_000
        sent_content: list[str] = []

        def capture(messages: list[Any], **kw: Any) -> str:
            sent_content.append(messages[1]["content"])
            return self._GOOD_JSON

        with patch.object(summarizer, "_chat", side_effect=capture):
            summarizer.summarize_article({"title": "T", "content": long_content})
        assert "x" * 4001 not in sent_content[0]
        assert "x" * 4000 in sent_content[0]

    def test_summarize_article_handles_empty_llm_response(self) -> None:
        summarizer = self._make_summarizer()
        with self._patch_chat(summarizer, ""):
            result = summarizer.summarize_article({"title": "T", "content": "C"})
        assert result["tldr"] == ""
        assert result["summary"] == ""
        assert result["key_takeaways"] == []

    def test_summarize_article_uses_untitled_fallback(self) -> None:
        summarizer = self._make_summarizer()
        sent: list[Any] = []

        def capture(messages: list[Any], **kw: Any) -> str:
            sent.extend(messages)
            return self._GOOD_JSON

        with patch.object(summarizer, "_chat", side_effect=capture):
            summarizer.summarize_article({"content": "C"})
        assert "Untitled" in sent[1]["content"]

    def test_generate_digest_returns_string(self) -> None:
        summarizer = self._make_summarizer()
        result = summarizer.generate_digest(
            {
                "General": [
                    {
                        "title": "X",
                        "url": "https://x.com",
                        "summary": "s",
                        "tldr": "t",
                        "key_takeaways": [],
                        "source": "src",
                        "published_at": None,
                        "novelty": 0,
                        "relevance_to_you": "",
                        "topics": [],
                        "entities": [],
                    }
                ]
            }
        )
        assert isinstance(result, str)
        assert len(result) > 0


# ---------------------------------------------------------------------------
# Config: new LlmConfig fields
# ---------------------------------------------------------------------------


class TestLlmConfigDefaults:
    def test_openai_fields_default_empty(self) -> None:
        cfg = LlmConfig()
        assert cfg.openai_base_url == ""
        assert cfg.openai_api_key == ""
        assert cfg.openai_model == ""

    def test_openai_fields_set_from_yaml(self) -> None:
        cfg = LlmConfig(
            openai_base_url="http://localhost:8080/v1",
            openai_model="llama4",
            openai_api_key="sk-x",
        )
        assert cfg.openai_base_url == "http://localhost:8080/v1"
        assert cfg.openai_model == "llama4"
        assert cfg.openai_api_key == "sk-x"


class TestLoadConfigOpenAIEnvOverrides:
    def test_openai_base_url_from_env(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text("llm:\n  provider: openai\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_BASE_URL", "http://remote:9000/v1")
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_base_url == "http://remote:9000/v1"

    def test_openai_api_key_from_env(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text("llm:\n  provider: openai\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_api_key == "sk-from-env"

    def test_openai_model_from_env(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text("llm:\n  provider: openai\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_model == "gpt-4o-mini"

    def test_env_overrides_yaml_value(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text(
            "llm:\n  provider: openai\n  openai_base_url: http://yaml:1111/v1\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("OPENAI_API_BASE_URL", "http://env:2222/v1")
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_base_url == "http://env:2222/v1"

    def test_missing_openai_env_vars_leave_defaults(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text("llm:\n  provider: openai\n", encoding="utf-8")
        monkeypatch.delenv("OPENAI_API_BASE_URL", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_MODEL", raising=False)
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_base_url == ""
        assert cfg.llm.openai_api_key == ""
        assert cfg.llm.openai_model == ""


class TestOpenAITuningConfig:
    def test_defaults(self) -> None:
        cfg = LlmConfig()
        assert cfg.openai_max_tokens == 1400
        assert cfg.openai_temperature == 0.3
        assert cfg.openai_extra_body == {}

    def test_from_yaml(self, tmp_path: Path) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text(
            "llm:\n  openai_max_tokens: 3000\n  openai_temperature: 0.7\n"
            "  openai_extra_body:\n    top_k: 20\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_max_tokens == 3000
        assert cfg.llm.openai_temperature == 0.7
        assert cfg.llm.openai_extra_body == {"top_k": 20}

    def test_from_env(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text("llm:\n  provider: openai\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_MAX_TOKENS", "2500")
        monkeypatch.setenv("OPENAI_TEMPERATURE", "0.0")
        monkeypatch.setenv("OPENAI_EXTRA_BODY", '{"top_k": 5}')
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_max_tokens == 2500
        assert cfg.llm.openai_temperature == 0.0
        assert cfg.llm.openai_extra_body == {"top_k": 5}

    def test_invalid_env_ignored(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text("llm:\n  provider: openai\n", encoding="utf-8")
        monkeypatch.setenv("OPENAI_MAX_TOKENS", "lots")
        monkeypatch.setenv("OPENAI_EXTRA_BODY", "[1, 2]")
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_max_tokens == 1400
        assert cfg.llm.openai_extra_body == {}

    def test_factory_passes_tuning(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = AppConfig()
        cfg.llm.provider = "openai"
        cfg.llm.openai_base_url = "http://localhost:1234/v1"
        cfg.llm.openai_model = "m"
        cfg.llm.openai_max_tokens = 999
        cfg.llm.openai_temperature = 0.9
        cfg.llm.openai_extra_body = {"top_k": 1}
        store = MagicMock()
        store.get_setting.return_value = ""
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            s = build_summarizer(cfg, store)
        assert isinstance(s, OpenAISummarizer)
        assert (s.max_tokens, s.temperature, s.extra_body) == (999, 0.9, {"top_k": 1})


# ---------------------------------------------------------------------------
# Factory: build_summarizer returns correct provider
# ---------------------------------------------------------------------------


class TestBuildSummarizerOpenAI:
    def _make_store(self) -> MagicMock:
        store = MagicMock()
        store.get_setting.return_value = ""
        return store

    def _make_config(self, **llm_kwargs: Any) -> AppConfig:
        cfg = AppConfig()
        for k, v in llm_kwargs.items():
            setattr(cfg.llm, k, v)
        return cfg

    def test_returns_openai_summarizer(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="openai",
            openai_base_url="http://localhost:1234/v1",
            openai_api_key="sk-x",
            openai_model="my-model",
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(cfg, self._make_store())

        assert isinstance(summarizer, OpenAISummarizer)

    def test_openai_summarizer_model_set(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="openai",
            openai_base_url="http://localhost:1234/v1",
            openai_api_key="sk-x",
            openai_model="custom-llm",
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(cfg, self._make_store())

        assert summarizer.model_name == "custom-llm"

    def test_openai_summarizer_falls_back_to_top_level_model(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="openai",
            openai_base_url="http://localhost:1234/v1",
            openai_api_key="sk-x",
            openai_model="",  # not set
        )
        cfg.model = "fallback-model"
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(cfg, self._make_store())

        assert summarizer.model_name == "fallback-model"

    def test_missing_base_url_raises(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="openai",
            openai_base_url="",  # missing
            openai_api_key="sk-x",
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            with pytest.raises(ValueError, match="base URL required"):
                build_summarizer(cfg, self._make_store())

    def test_api_key_from_secure_store_takes_precedence(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="openai",
            openai_base_url="http://localhost:1234/v1",
            openai_api_key="sk-from-config",
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = "sk-from-store"
            summarizer = build_summarizer(cfg, self._make_store())

        assert isinstance(summarizer, OpenAISummarizer)
        assert summarizer.api_key == "sk-from-store"

    def test_unknown_provider_still_raises(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(provider="nonexistent")
        # Provide a fake OR key so the factory gets past the key check and reaches
        # the "Unknown llm.provider" raise at the end of the function.
        cfg.llm.openrouter_api_key = "fake-or-key"
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            with patch("condenseit.providers.factory.BudgetTracker"):
                with pytest.raises(ValueError, match="Unknown llm.provider"):
                    build_summarizer(cfg, self._make_store())


class TestBuildSummarizerFallback:
    def _make_store(self) -> MagicMock:
        store = MagicMock()
        store.get_setting.return_value = ""
        return store

    def _make_config(self, **llm_kwargs: Any) -> AppConfig:
        cfg = AppConfig()
        for k, v in llm_kwargs.items():
            setattr(cfg.llm, k, v)
        return cfg

    def test_default_fallback_provider_is_openrouter(self) -> None:
        from condenseit.providers.factory import build_summarizer
        from condenseit.providers.fallback_chain import FallbackChainProvider
        from condenseit.providers.ollama_provider import OllamaSummarizer
        from condenseit.providers.openrouter_provider import OpenRouterSummarizer

        cfg = self._make_config(
            provider="fallback",
            openrouter_api_key="or-key",
            openrouter_model="qwen/qwen3.5-flash-02-23",
        )
        assert cfg.llm.fallback_provider == "openrouter"
        with (
            patch("condenseit.providers.factory.SecureKeyStore") as mock_ks,
            patch("condenseit.providers.factory.BudgetTracker"),
        ):
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(cfg, self._make_store())

        assert isinstance(summarizer, FallbackChainProvider)
        assert isinstance(summarizer.primary, OllamaSummarizer)
        assert isinstance(summarizer.fallback, OpenRouterSummarizer)
        assert summarizer.fallback.model_name == "qwen/qwen3.5-flash-02-23"

    def test_fallback_to_openrouter_explicit_requires_key(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="fallback",
            fallback_provider="openrouter",
            openrouter_api_key="",
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            with pytest.raises(ValueError, match="OpenRouter API key required"):
                build_summarizer(cfg, self._make_store())

    def test_fallback_to_openai_builds_chain_without_openrouter_key(self) -> None:
        from condenseit.providers.factory import build_summarizer
        from condenseit.providers.fallback_chain import FallbackChainProvider
        from condenseit.providers.ollama_provider import OllamaSummarizer

        cfg = self._make_config(
            provider="fallback",
            fallback_provider="openai",
            openrouter_api_key="",
            openai_base_url="https://api.example.com/v1",
            openai_api_key="sk-cloud",
            openai_model="cloud-model",
            openai_max_tokens=2048,
            openai_temperature=0.5,
            openai_extra_body={"top_k": 40},
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(cfg, self._make_store())

        assert isinstance(summarizer, FallbackChainProvider)
        assert isinstance(summarizer.primary, OllamaSummarizer)
        assert isinstance(summarizer.fallback, OpenAISummarizer)
        assert summarizer.fallback.base_url == "https://api.example.com/v1"
        assert summarizer.fallback.api_key == "sk-cloud"
        assert summarizer.fallback.model_name == "cloud-model"
        assert summarizer.fallback.max_tokens == 2048
        assert summarizer.fallback.temperature == 0.5
        assert summarizer.fallback.extra_body == {"top_k": 40}
        mock_ks.return_value.get_key.assert_called_once_with("openai")

    def test_fallback_to_openai_uses_top_level_model_and_secure_store_key(self) -> None:
        from condenseit.providers.factory import build_summarizer
        from condenseit.providers.fallback_chain import FallbackChainProvider

        cfg = self._make_config(
            provider="fallback",
            fallback_provider="openai",
            openai_base_url="http://localhost:1234/v1",
            openai_api_key="sk-from-config",
            openai_model="",
        )
        cfg.model = "shared-model"
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = "sk-from-store"
            summarizer = build_summarizer(cfg, self._make_store())

        assert isinstance(summarizer, FallbackChainProvider)
        assert isinstance(summarizer.fallback, OpenAISummarizer)
        assert summarizer.fallback.model_name == "shared-model"
        assert summarizer.fallback.api_key == "sk-from-store"

    def test_fallback_to_openai_missing_base_url_raises(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(
            provider="fallback",
            fallback_provider="openai",
            openai_base_url="",
            openai_api_key="sk-cloud",
        )
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            with pytest.raises(ValueError, match="base URL required"):
                build_summarizer(cfg, self._make_store())

    def test_fallback_provider_from_yaml(self, tmp_path: Path) -> None:
        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text(
            "llm:\n  provider: fallback\n  fallback_provider: openai\n"
            "  openai_base_url: http://localhost:8000/v1\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_yaml)
        assert cfg.llm.provider == "fallback"
        assert cfg.llm.fallback_provider == "openai"

    def test_invalid_fallback_provider_rejected_by_config(self, tmp_path: Path) -> None:
        from pydantic import ValidationError

        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text(
            "llm:\n  provider: fallback\n  fallback_provider: bogus\n",
            encoding="utf-8",
        )
        with pytest.raises(ValidationError):
            load_config(cfg_yaml)

    def test_unknown_fallback_provider_in_factory_raises(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = self._make_config(provider="fallback")
        cfg.llm.fallback_provider = "bogus"  # type: ignore[assignment]
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            with pytest.raises(ValueError, match="Unknown llm.fallback_provider"):
                build_summarizer(cfg, self._make_store())


# ---------------------------------------------------------------------------
# Settings overlay: DB overrides
# ---------------------------------------------------------------------------


class TestSettingsOverlayOpenAI:
    def _make_store(self, settings: dict[str, str]) -> MagicMock:
        store = MagicMock()
        store.get_setting.side_effect = lambda key, default="": settings.get(
            key, default
        )
        return store

    def test_openai_base_url_applied_from_db(self) -> None:
        from condenseit.settings_overlay import apply_db_settings

        cfg = AppConfig()
        store = self._make_store({"openai_base_url": "http://db:5000/v1"})
        result = apply_db_settings(cfg, store)
        assert result.llm.openai_base_url == "http://db:5000/v1"

    def test_openai_model_applied_from_db(self) -> None:
        from condenseit.settings_overlay import apply_db_settings

        cfg = AppConfig()
        store = self._make_store({"openai_model": "db-model"})
        result = apply_db_settings(cfg, store)
        assert result.llm.openai_model == "db-model"

    def test_empty_db_value_does_not_override(self) -> None:
        from condenseit.settings_overlay import apply_db_settings

        cfg = AppConfig()
        cfg.llm.openai_base_url = "http://yaml:1234/v1"
        store = self._make_store({})  # no DB value
        result = apply_db_settings(cfg, store)
        assert result.llm.openai_base_url == "http://yaml:1234/v1"


# ---------------------------------------------------------------------------
# Opt-in OpenAI-compatible budget tracking & provider-tagged spending
# ---------------------------------------------------------------------------


class TestBudgetTrackerProviderIsolation:
    def test_provider_rows_are_tagged_and_isolated(self, tmp_path: Path) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        store = ContentStore(db_path=tmp_path / "spend.db")
        try:
            or_budget = BudgetTracker(
                store,
                daily_limit=1.0,
                monthly_limit=10.0,
                digest_run_id="run-1",
                provider="openrouter",
            )
            oa_budget = BudgetTracker(
                store,
                daily_limit=0.5,
                monthly_limit=5.0,
                digest_run_id="run-1",
                provider="openai",
            )

            or_budget.record_spend(0.8, model="or/model", tokens=1000)
            oa_budget.record_spend(0.2, model="oa/model", tokens=500)

            assert or_budget.today_spend == pytest.approx(0.8)
            assert or_budget.month_spend == pytest.approx(0.8)
            assert or_budget.can_spend() is True

            assert oa_budget.today_spend == pytest.approx(0.2)
            assert oa_budget.month_spend == pytest.approx(0.2)
            assert oa_budget.can_spend() is True

            # Exhaust OpenRouter daily cap; OpenAI budget must remain unaffected.
            or_budget.record_spend(0.25, model="or/model", tokens=300)
            assert or_budget.can_spend() is False
            assert oa_budget.can_spend() is True

            # Exhaust OpenAI daily cap; total digest spend still links both.
            oa_budget.record_spend(0.35, model="oa/model", tokens=400)
            assert oa_budget.can_spend() is False

            rows = list(store.db["spending"].rows)
            providers = {r["model"]: r["provider"] for r in rows}
            assert providers == {"or/model": "openrouter", "oa/model": "openai"}
        finally:
            store.close()

    def test_legacy_untagged_rows_migrate_and_count_only_for_openrouter(
        self, tmp_path: Path
    ) -> None:
        import sqlite3
        from datetime import UTC, datetime

        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE spending ("
            "id INTEGER PRIMARY KEY, amount_usd REAL, model TEXT, "
            "tokens INTEGER, recorded_at TEXT)"
        )
        conn.execute(
            "INSERT INTO spending (amount_usd, model, tokens, recorded_at) "
            "VALUES (?, ?, ?, ?)",
            (0.42, "legacy/model", 250, datetime.now(UTC).isoformat()),
        )
        conn.commit()
        conn.close()

        store = ContentStore(db_path=db_path)
        try:
            cols = {
                row[1]
                for row in store.db.execute("PRAGMA table_info(spending)").fetchall()
            }
            assert "provider" in cols

            or_budget = BudgetTracker(store, daily_limit=1.0, monthly_limit=10.0)
            oa_budget = BudgetTracker(
                store, daily_limit=1.0, monthly_limit=10.0, provider="openai"
            )

            assert or_budget.today_spend == pytest.approx(0.42)
            assert oa_budget.today_spend == pytest.approx(0.0)
        finally:
            store.close()

    def test_single_limit_daily_or_monthly_only(self, tmp_path: Path) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        store = ContentStore(db_path=tmp_path / "single.db")
        try:
            daily_only = BudgetTracker(
                store, daily_limit=0.5, monthly_limit=None, provider="openai"
            )
            monthly_only = BudgetTracker(
                store, daily_limit=None, monthly_limit=1.0, provider="openai"
            )

            assert daily_only.can_spend() is True
            assert monthly_only.can_spend() is True

            daily_only.record_spend(0.6, model="m", tokens=100)
            assert daily_only.can_spend() is False
            assert monthly_only.can_spend() is True

            monthly_only.record_spend(0.5, model="m", tokens=100)
            assert monthly_only.can_spend() is False
        finally:
            store.close()


class TestOpenAISummarizerBudget:
    def _mock_post(self, payload: dict[str, Any]) -> MagicMock:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = payload
        mock_resp.raise_for_status = MagicMock()
        return mock_resp

    def test_no_budget_tracker_is_noop_even_with_usage_cost(self) -> None:
        summarizer = OpenAISummarizer("m", "http://localhost:8000/v1")
        assert summarizer.budget is None
        mock_resp = self._mock_post(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 50, "cost": 0.005},
            }
        )
        with patch("httpx.Client") as mock_cls:
            mock_cls.return_value.__enter__.return_value.post.return_value = mock_resp
            assert summarizer._chat([{"role": "user", "content": "hi"}]) == "ok"

    def test_records_usage_cost_when_present(self, tmp_path: Path) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        store = ContentStore(db_path=tmp_path / "oa.db")
        try:
            budget = BudgetTracker(
                store, daily_limit=1.0, monthly_limit=None, provider="openai"
            )
            summarizer = OpenAISummarizer(
                "cloud-model", "https://api.example.com/v1", api_key="k", budget=budget
            )
            mock_resp = self._mock_post(
                {
                    "choices": [
                        {"message": {"content": "ok"}, "finish_reason": "stop"}
                    ],
                    "usage": {"total_tokens": 321, "cost": 0.0042},
                }
            )
            with patch("httpx.Client") as mock_cls:
                mock_cls.return_value.__enter__.return_value.post.return_value = (
                    mock_resp
                )
                assert summarizer._chat([{"role": "user", "content": "hi"}]) == "ok"

            assert budget.today_spend == pytest.approx(0.0042)
            rows = list(store.db["spending"].rows)
            assert len(rows) == 1
            assert rows[0]["provider"] == "openai"
            assert rows[0]["model"] == "cloud-model"
            assert rows[0]["tokens"] == 321
        finally:
            store.close()

    @pytest.mark.parametrize(
        "usage",
        [
            None,
            {},
            {"total_tokens": 100},
            {"total_tokens": 100, "cost": 0},
            {"total_tokens": 100, "cost": -0.1},
            {"total_tokens": 100, "cost": "not-a-number"},
            {"total_tokens": 100, "cost": float("nan")},
            {"total_tokens": 100, "cost": True},
        ],
    )
    def test_skips_recording_when_usage_cost_absent_or_invalid(
        self, tmp_path: Path, usage: Any
    ) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        store = ContentStore(db_path=tmp_path / "oa_missing.db")
        try:
            budget = BudgetTracker(
                store, daily_limit=1.0, monthly_limit=None, provider="openai"
            )
            summarizer = OpenAISummarizer(
                "cloud-model", "https://api.example.com/v1", budget=budget
            )
            payload: dict[str, Any] = {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]
            }
            if usage is not None:
                payload["usage"] = usage
            mock_resp = self._mock_post(payload)
            with patch("httpx.Client") as mock_cls:
                mock_cls.return_value.__enter__.return_value.post.return_value = (
                    mock_resp
                )
                assert summarizer._chat([{"role": "user", "content": "hi"}]) == "ok"

            assert budget.today_spend == 0.0
            assert list(store.db["spending"].rows) == []
        finally:
            store.close()

    def test_warns_once_when_budget_set_and_usage_cost_missing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        store = ContentStore(db_path=tmp_path / "oa_warn.db")
        try:
            budget = BudgetTracker(
                store, daily_limit=1.0, monthly_limit=None, provider="openai"
            )
            summarizer = OpenAISummarizer(
                "cloud-model", "https://api.example.com/v1", budget=budget
            )
            mock_resp = self._mock_post(
                {
                    "choices": [
                        {"message": {"content": "ok"}, "finish_reason": "stop"}
                    ],
                    "usage": {"total_tokens": 100},
                }
            )
            with (
                caplog.at_level(
                    logging.WARNING, logger="condenseit.providers.openai_provider"
                ),
                patch("httpx.Client") as mock_cls,
            ):
                mock_cls.return_value.__enter__.return_value.post.return_value = (
                    mock_resp
                )
                assert summarizer._chat([{"role": "user", "content": "first"}]) == "ok"
                assert summarizer._chat([{"role": "user", "content": "second"}]) == "ok"

            warnings = [
                r.message
                for r in caplog.records
                if r.levelno == logging.WARNING and "usage.cost" in r.message
            ]
            assert len(warnings) == 1
            assert list(store.db["spending"].rows) == []
        finally:
            store.close()

    def test_no_warning_without_budget_when_usage_cost_missing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        summarizer = OpenAISummarizer("local-model", "http://localhost:8000/v1")
        mock_resp = self._mock_post(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 100},
            }
        )
        with (
            caplog.at_level(
                logging.WARNING, logger="condenseit.providers.openai_provider"
            ),
            patch("httpx.Client") as mock_cls,
        ):
            mock_cls.return_value.__enter__.return_value.post.return_value = mock_resp
            assert summarizer._chat([{"role": "user", "content": "hi"}]) == "ok"

        assert [r for r in caplog.records if "usage.cost" in r.message] == []

    def test_blocks_request_when_budget_exceeded(self, tmp_path: Path) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.store.database import ContentStore

        store = ContentStore(db_path=tmp_path / "oa_cap.db")
        try:
            budget = BudgetTracker(
                store, daily_limit=0.10, monthly_limit=None, provider="openai"
            )
            budget.record_spend(0.10, model="cloud-model", tokens=100)
            summarizer = OpenAISummarizer(
                "cloud-model", "https://api.example.com/v1", budget=budget
            )
            with patch("httpx.Client") as mock_cls:
                with pytest.raises(RuntimeError, match="budget exceeded"):
                    summarizer._chat([{"role": "user", "content": "hi"}])
                mock_cls.assert_not_called()
        finally:
            store.close()


class TestOpenAIBudgetFactoryAndConfig:
    def _make_store(self) -> MagicMock:
        store = MagicMock()
        store.get_setting.return_value = ""
        return store

    def test_openai_factory_has_no_budget_by_default(self) -> None:
        from condenseit.providers.factory import build_summarizer

        cfg = AppConfig()
        cfg.llm.provider = "openai"
        cfg.llm.openai_base_url = "http://localhost:11434/v1"
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(cfg, self._make_store())

        assert isinstance(summarizer, OpenAISummarizer)
        assert summarizer.budget is None

    def test_openai_factory_attaches_budget_when_daily_or_monthly_set(self) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.providers.factory import build_summarizer

        cfg = AppConfig()
        cfg.llm.provider = "openai"
        cfg.llm.openai_base_url = "https://api.example.com/v1"
        cfg.llm.openai_daily_budget_usd = 1.5
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(
                cfg, self._make_store(), digest_run_id="run-42"
            )

        assert isinstance(summarizer, OpenAISummarizer)
        assert isinstance(summarizer.budget, BudgetTracker)
        assert summarizer.budget.daily_limit == 1.5
        assert summarizer.budget.monthly_limit is None
        assert summarizer.budget.provider == "openai"
        assert summarizer.budget.digest_run_id == "run-42"

    def test_fallback_openai_attaches_budget_when_monthly_set(self) -> None:
        from condenseit.providers.budget import BudgetTracker
        from condenseit.providers.factory import build_summarizer
        from condenseit.providers.fallback_chain import FallbackChainProvider

        cfg = AppConfig()
        cfg.llm.provider = "fallback"
        cfg.llm.fallback_provider = "openai"
        cfg.llm.openai_base_url = "https://api.example.com/v1"
        cfg.llm.openai_monthly_budget_usd = 12.0
        with patch("condenseit.providers.factory.SecureKeyStore") as mock_ks:
            mock_ks.return_value.get_key.return_value = ""
            summarizer = build_summarizer(
                cfg, self._make_store(), digest_run_id="run-99"
            )

        assert isinstance(summarizer, FallbackChainProvider)
        assert isinstance(summarizer.fallback, OpenAISummarizer)
        assert isinstance(summarizer.fallback.budget, BudgetTracker)
        assert summarizer.fallback.budget.daily_limit is None
        assert summarizer.fallback.budget.monthly_limit == 12.0
        assert summarizer.fallback.budget.provider == "openai"
        assert summarizer.fallback.budget.digest_run_id == "run-99"

    def test_openai_budget_yaml_loading_and_validation(self, tmp_path: Path) -> None:
        from pydantic import ValidationError

        cfg_yaml = tmp_path / "cfg.yaml"
        cfg_yaml.write_text(
            "llm:\n"
            "  provider: openai\n"
            "  openai_base_url: https://api.example.com/v1\n"
            "  openai_daily_budget_usd: 2.5\n"
            "  openai_monthly_budget_usd: 25.0\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_yaml)
        assert cfg.llm.openai_daily_budget_usd == 2.5
        assert cfg.llm.openai_monthly_budget_usd == 25.0

        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text(
            "llm:\n  openai_daily_budget_usd: -1.0\n",
            encoding="utf-8",
        )
        with pytest.raises(ValidationError):
            load_config(bad_yaml)
