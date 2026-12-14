"""A second same-day run must not repeat items already published that day."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from condenseit.cli import cli
from condenseit.pipeline.orchestrator import DigestPipeline
from condenseit.services.digest_runner import execute_digest

_TITLES = [
    "Mesa driver gains ray tracing speedup",
    "Linux kernel scheduler regression fixed",
    "Home Assistant adds Matter thermostat support",
    "Snapmaker firmware enables input shaping",
]


def _article(n: int) -> dict[str, str]:
    now = datetime.now(UTC).isoformat()
    return {
        "url": f"https://example.com/{n}",
        "title": _TITLES[n],
        "content": f"Body text {n}",
        "source": "Example",
        "category": "Tech",
        "published_at": now,
        "collected_at": now,
        "content_hash": f"hash{n}",
    }


def _run_with_earlier_digest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    same_day_runs: str | None,
    published: list[int],
) -> tuple[dict, int]:
    """Run a dry pipeline after a digest listing `published`; return stats, count."""
    monkeypatch.setenv("CONDENSEIT_DATA_DIR", str(tmp_path / "data"))
    cfg = tmp_path / "config.yaml"
    mode = f"same_day_runs: {same_day_runs}\n" if same_day_runs else ""
    cfg.write_text(
        mode + "llm:\n  provider: openai\n  openai_base_url: http://localhost:1/v1\n"
        "  openai_model: m\n",
        encoding="utf-8",
    )
    with DigestPipeline(str(cfg)) as pipeline:
        for n in range(4):
            pipeline.store.save_article(_article(n))
        pipeline.store.save_digest(
            "md",
            "html",
            json.dumps(
                {
                    "dry_run": False,
                    "digest_items": [
                        {"url": f"https://example.com/{n}"} for n in published
                    ],
                }
            ),
        )
        stats = pipeline.run(dry_run=True)
        digests = len(pipeline.store.list_digests(limit=50))
    return stats, digests


def test_incremental_second_run_skips_items_in_earlier_digest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stats, _ = _run_with_earlier_digest(monkeypatch, tmp_path, "incremental", [0, 1])
    urls = {item["url"] for item in stats["digest_items"]}
    assert urls == {"https://example.com/2", "https://example.com/3"}


def test_cumulative_is_the_default_and_keeps_earlier_items(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stats, _ = _run_with_earlier_digest(monkeypatch, tmp_path, None, [0, 1])
    urls = {item["url"] for item in stats["digest_items"]}
    assert urls == {f"https://example.com/{n}" for n in range(4)}


def test_incremental_saves_no_digest_when_nothing_is_new(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stats, digests = _run_with_earlier_digest(
        monkeypatch, tmp_path, "incremental", [0, 1, 2, 3]
    )
    assert stats["digest_items"] == []
    assert stats["skipped"] == "nothing new since last digest"
    assert digests == 1  # only the seeded digest


def _seed_nothing_new(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Config plus a store whose earlier digest already lists every article."""
    _run_with_earlier_digest(monkeypatch, tmp_path, "incremental", [0, 1, 2, 3])
    return tmp_path / "config.yaml"


def test_execute_digest_reports_skipped_run_without_stale_digest_or_deploy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_path = _seed_nothing_new(monkeypatch, tmp_path)
    result = execute_digest(str(config_path))
    assert result["digest_id"] is None
    assert result["post"]["deploy"] == {
        "status": "skipped",
        "reason": "nothing new since last digest",
    }
    assert result["stats"]["skipped"] == "nothing new since last digest"


def test_run_command_survives_skipped_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_path = _seed_nothing_new(monkeypatch, tmp_path)
    result = CliRunner().invoke(cli, ["run", "--config", str(config_path)])
    assert result.exit_code == 0, result.output
    assert "Digest complete" in result.output
