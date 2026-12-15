from pathlib import Path

from click.testing import CliRunner

from condenseit.cli import cli
from condenseit.store.database import ContentStore


def test_migrate_applies_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    path = ContentStore.migrate(db_path=db_path)
    assert path == db_path
    assert db_path.is_file()
    store = ContentStore(db_path=db_path)
    assert "articles" in store.db.table_names()
    store.close()


def test_migrate_cli(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CONDENSEIT_DATA_DIR", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(cli, ["migrate"])
    assert result.exit_code == 0, result.output
    assert "Migrations applied" in result.output
    assert (tmp_path / "condenseit.db").is_file()


def test_deduplicate_new_article(tmp_path: Path) -> None:
    store = ContentStore(db_path=tmp_path / "test.db")
    article = {
        "url": "https://example.com/a",
        "title": "Test",
        "content": "Hello world",
        "source": "Example",
        "category": "General",
        "content_hash": ContentStore.content_hash("Hello world"),
        "published_at": "2026-01-01T00:00:00+00:00",
        "collected_at": "2026-01-01T00:00:00+00:00",
    }
    fresh = store.deduplicate([article])
    assert len(fresh) == 1
    expected_hash = article["content_hash"]

    same_hash_again = {
        **article,
        "collected_at": "2026-06-01T12:00:00+00:00",
        "title": "Test renamed",
    }
    fresh_again = store.deduplicate([same_hash_again])
    assert len(fresh_again) == 0
    row = store.db["articles"].get(article["url"])
    # collected_at stays at first-seen time so same-day pooling is stable.
    assert row["collected_at"] == "2026-01-01T00:00:00+00:00"
    assert row["title"] == "Test renamed"
    assert row["content_hash"] == expected_hash


def test_digest_item_urls_since_skips_dry_runs_and_old_digests(tmp_path: Path) -> None:
    import json
    from datetime import UTC, datetime, timedelta

    store = ContentStore(db_path=tmp_path / "test.db")
    items = lambda *urls: {"digest_items": [{"url": u} for u in urls]}  # noqa: E731
    store.save_digest("m", "h", json.dumps({**items("https://a/1", "https://a/2")}))
    store.save_digest("m", "h", json.dumps({**items("https://a/dry"), "dry_run": True}))
    store.save_digest("m", "h", "not json")
    old = store.save_digest("m", "h", json.dumps(items("https://a/old")))
    store.db.execute(
        "UPDATE digests SET created_at = ? WHERE id = ?",
        [(datetime.now(UTC) - timedelta(days=2)).isoformat(), old],
    )

    midnight = datetime.now(UTC) - timedelta(hours=1)
    assert store.digest_item_urls_since(midnight) == {"https://a/1", "https://a/2"}
    store.close()


def test_get_read_later_urls_returns_active_urls_only(tmp_path: Path) -> None:
    store = ContentStore(db_path=tmp_path / "test.db")
    assert store.get_read_later_urls() == set()

    store.save_read_later({"url": "https://a/1", "title": "One"})
    store.save_read_later({"url": "https://a/2", "title": "Two"})
    store.remove_read_later("https://a/2")

    # Soft-deleted rows stay in the table but are not part of the active queue.
    assert store.get_read_later_urls() == {"https://a/1"}
