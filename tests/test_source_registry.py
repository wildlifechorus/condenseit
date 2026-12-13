"""Tests for SourceRegistry feed config round-trips."""

from pathlib import Path

from condenseit.config import AppConfig, FeedConfig
from condenseit.store.database import ContentStore
from condenseit.store.sources import SourceRegistry


def test_feed_max_entries_seeded_and_loaded(tmp_path: Path) -> None:
    store = ContentStore(db_path=tmp_path / "t.db")
    registry = SourceRegistry(store)
    config = AppConfig(
        feeds=[
            FeedConfig(url="https://a.example/feed", max_entries=40),
            FeedConfig(url="https://b.example/feed"),
        ]
    )
    registry.seed_from_config(config)
    feeds = {f.url: f for f in registry.feeds_for_config()}
    assert feeds["https://a.example/feed"].max_entries == 40
    assert feeds["https://b.example/feed"].max_entries is None
    store.close()


def test_out_of_range_max_entries_is_clamped(tmp_path: Path, caplog) -> None:
    store = ContentStore(db_path=tmp_path / "t.db")
    registry = SourceRegistry(store)
    registry.add(
        "rss",
        "Big",
        "General",
        2,
        "https://big.example/feed",
        extra={"max_entries": 9999},
    )
    feeds = registry.feeds_for_config()
    assert feeds[0].max_entries == 500
    assert "clamped" in caplog.text
    store.close()
