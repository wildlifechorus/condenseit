"""Tests for pin_keywords selection."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from condenseit.config import RelevanceConfig, load_config
from condenseit.pipeline.orchestrator import DigestPipeline, _split_pinned_articles


def _art(title: str, score: float = 1.0, source: str = "S") -> dict[str, Any]:
    return {
        "title": title,
        "url": f"https://x.example/{title}",
        "content": "",
        "source": source,
        "preference_score": score,
    }


def test_pin_matches_title_case_insensitively_in_rank_order() -> None:
    ranked = [_art("Other news"), _art("RADV ray tracing"), _art("Mesa 27.0 out")]
    pinned, rest = _split_pinned_articles(ranked, ["mesa", "radv"], 5)
    assert [a["title"] for a in pinned] == ["RADV ray tracing", "Mesa 27.0 out"]
    assert [a["title"] for a in rest] == ["Other news"]
    assert all(a["pinned"] for a in pinned)


def test_pin_cap_leaves_overflow_in_rest() -> None:
    ranked = [_art(f"kernel {i}") for i in range(5)]
    pinned, rest = _split_pinned_articles(ranked, ["kernel"], 2)
    assert len(pinned) == 2
    assert [a["title"] for a in rest] == ["kernel 2", "kernel 3", "kernel 4"]


def test_pin_disabled_when_no_keywords_or_zero_cap() -> None:
    ranked = [_art("kernel 1")]
    assert _split_pinned_articles(ranked, [], 3) == ([], ranked)
    assert _split_pinned_articles(ranked, [" "], 3) == ([], ranked)
    assert _split_pinned_articles(ranked, ["kernel"], 0) == ([], ranked)


def test_pin_wildcard_keyword() -> None:
    pinned, _ = _split_pinned_articles([_art("CVE-2026-1234 in sudo")], ["CVE-*"], 3)
    assert len(pinned) == 1


def test_relevance_config_defaults_and_yaml(tmp_path) -> None:
    rel = RelevanceConfig()
    assert rel.pin_keywords == []
    assert rel.max_pinned_per_digest == 3
    cfg_yaml = tmp_path / "c.yaml"
    cfg_yaml.write_text(
        "relevance:\n  pin_keywords: [mesa, radv]\n  max_pinned_per_digest: 4\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_yaml)
    assert cfg.relevance.pin_keywords == ["mesa", "radv"]
    assert cfg.relevance.max_pinned_per_digest == 4


def test_pinned_article_survives_a_tight_digest_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A pin_keywords match is kept even when other items fill max_articles."""
    monkeypatch.setenv("CONDENSEIT_DATA_DIR", str(tmp_path / "data"))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "max_articles_per_digest: 1\n"
        "llm:\n  provider: openai\n  openai_base_url: http://localhost:1/v1\n"
        "  openai_model: m\n"
        "relevance:\n  pin_keywords: [snapmaker]\n",
        encoding="utf-8",
    )
    titles = [
        "Mesa driver gains ray tracing speedup",
        "Linux kernel scheduler regression fixed",
        "Snapmaker firmware enables input shaping",
    ]
    now = datetime.now(UTC).isoformat()
    with DigestPipeline(str(cfg)) as pipeline:
        for n, title in enumerate(titles):
            pipeline.store.save_article(
                {
                    "url": f"https://example.com/{n}",
                    "title": title,
                    "content": f"Body text {n}",
                    "source": "Example",
                    "category": "Tech",
                    "published_at": now,
                    "collected_at": now,
                    "content_hash": f"hash{n}",
                }
            )
        stats = pipeline.run(dry_run=True)

    urls = [item["url"] for item in stats["digest_items"]]
    assert "https://example.com/2" in urls
    assert json.dumps(stats)
