"""Opt-in dropping of items the model reports as having no article content."""

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from condenseit.digest.format import build_digest_markdown
from condenseit.pipeline.orchestrator import DigestPipeline, is_contentless_summary
from condenseit.providers.base import (
    CONTENT_AVAILABLE_SCHEMA_LINE,
    SummarizerProvider,
    build_chat_user_prompt,
    parse_summary_response,
)
from condenseit.providers.ollama_provider import _build_summary_prompt


def test_prompts_are_unchanged_unless_flag_is_on() -> None:
    for build in (build_chat_user_prompt, _build_summary_prompt):
        off = build("T", "body")
        assert "content_available" not in off
        assert build("T", "body", ask_content_available=False) == off
        on = build("T", "body", ask_content_available=True)
        assert CONTENT_AVAILABLE_SCHEMA_LINE in on
        # Flag on only adds the schema line after the novelty field.
        assert on.replace(",\n" + CONTENT_AVAILABLE_SCHEMA_LINE, "\n") == off


def test_parse_content_available_is_fail_open() -> None:
    assert parse_summary_response('{"tldr": "x"}')["content_available"] is True
    assert (
        parse_summary_response('{"tldr": "x", "content_available": false}')[
            "content_available"
        ]
        is False
    )
    assert (
        parse_summary_response('{"tldr": "x", "content_available": "garbage"}')[
            "content_available"
        ]
        is True
    )
    assert parse_summary_response("")["content_available"] is True


def test_parse_content_available_survives_truncated_json() -> None:
    raw = '{"tldr": "Login page.", "content_available": false, "summary": "cut off'
    assert parse_summary_response(raw)["content_available"] is False


def test_is_contentless_summary_rules() -> None:
    ok = {"tldr": "Real news", "summary": "Body"}
    assert not is_contentless_summary(ok, [])
    assert is_contentless_summary({**ok, "content_available": False}, [])
    assert is_contentless_summary({"tldr": "Please log in to continue"}, ["log in"])
    assert not is_contentless_summary(ok, ["log in"])
    # Empty output is a model failure, never "no content".
    assert not is_contentless_summary(
        {"tldr": "", "summary": "", "content_available": False}, ["x"]
    )


class _FakeSummarizer(SummarizerProvider):
    model_name = "fake"

    def __init__(self, results: dict[str, dict[str, Any]]) -> None:
        self.results = results
        self.calls: list[str] = []

    def summarize_article(self, article: dict[str, Any]) -> dict[str, Any]:  # type: ignore[override]
        self.calls.append(article["url"])
        return self.results[article["url"]]

    def generate_digest(self, categorized, changes=None, videos=None) -> str:  # type: ignore[override]
        return build_digest_markdown(categorized, changes, videos)


_TITLES = [
    "Mesa driver gains ray tracing speedup",
    "Home Assistant adds Matter thermostat support",
    "Snapmaker firmware enables input shaping",
]


def _good() -> dict[str, Any]:
    return {
        "tldr": "Real news",
        "key_takeaways": [],
        "summary": "Body",
        "topics": [],
        "entities": [],
        "novelty": 3,
        "relevance_to_you": "",
    }


def _run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extra_cfg: str,
    results: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], _FakeSummarizer]:
    monkeypatch.setenv("CONDENSEIT_DATA_DIR", str(tmp_path / "data"))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        extra_cfg
        + "llm:\n  provider: openai\n  openai_base_url: http://localhost:1/v1\n"
        "  openai_model: m\n",
        encoding="utf-8",
    )
    now = datetime.now(UTC).isoformat()
    fake = _FakeSummarizer(results)
    with DigestPipeline(str(cfg)) as pipeline:
        pipeline.summarizer = fake
        for n, url in enumerate(results):
            pipeline.store.save_article(
                {
                    "url": url,
                    "title": _TITLES[n],
                    "content": "x" * 400,
                    "source": "S",
                    "category": "Tech",
                    "published_at": now,
                    "collected_at": now,
                    "content_hash": f"h{n}",
                }
            )
        stats = pipeline.run(dry_run=False)
    return stats, fake


def _urls(stats: dict[str, Any]) -> set[str]:
    return {i["url"] for i in stats["digest_items"]}


def test_flag_off_keeps_items_the_model_marks_contentless(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    results = {"https://e/1": {**_good(), "content_available": False}}
    stats, _ = _run(monkeypatch, tmp_path, "", results)
    assert _urls(stats) == {"https://e/1"}
    assert stats["dropped_contentless"] == 0


def test_flag_on_drops_only_reported_contentless(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    results = {
        "https://e/1": {**_good(), "content_available": False},
        "https://e/2": _good(),
    }
    stats, _ = _run(monkeypatch, tmp_path, "drop_contentless: true\n", results)
    assert _urls(stats) == {"https://e/2"}
    assert stats["dropped_contentless"] == 1


def test_empty_output_is_kept_and_warned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    empty = {**_good(), "tldr": "", "summary": "", "content_available": False}
    results = {"https://e/1": empty, "https://e/2": dict(empty)}
    with caplog.at_level(logging.WARNING):
        stats, _ = _run(monkeypatch, tmp_path, "drop_contentless: true\n", results)
    assert _urls(stats) == {"https://e/1", "https://e/2"}
    assert stats["dropped_contentless"] == 0
    assert stats["empty_summaries"] == 2
    assert any("came back empty" in r.message for r in caplog.records)
