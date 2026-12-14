"""Tests for RSS collection fallbacks."""

from __future__ import annotations

import httpx

from condenseit.collectors.rss import RSSCollector
from condenseit.config import FeedConfig


def test_collect_feed_falls_back_to_urllib_on_403(
    monkeypatch,
) -> None:
    feed_url = "https://blocked.example/feed"
    article_url = "https://blocked.example/post"

    class FakeClient:
        def get(self, url: str) -> httpx.Response:
            request = httpx.Request("GET", url)
            return httpx.Response(403, request=request, text="challenge")

    class FakeHeaders:
        def get_content_charset(self) -> str:
            return "utf-8"

    class FakeUrlopenResponse:
        headers = FakeHeaders()

        def __enter__(self) -> FakeUrlopenResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return f"""
                <?xml version="1.0" encoding="UTF-8"?>
                <rss version="2.0">
                  <channel>
                    <title>Blocked Feed</title>
                    <item>
                      <title>Recovered article</title>
                      <link>{article_url}</link>
                      <description>Recovered summary</description>
                      <pubDate>Sat, 16 May 2026 12:00:00 GMT</pubDate>
                    </item>
                  </channel>
                </rss>
            """.encode()

    def fake_urlopen(request: object, timeout: float) -> FakeUrlopenResponse:
        assert timeout == 30.0
        assert getattr(request, "full_url") == feed_url
        return FakeUrlopenResponse()

    def fake_extract_content(
        self: RSSCollector,
        url: str,
        entry: object,
    ) -> tuple[str, str | None]:
        assert url == article_url
        return "Recovered summary", None

    collector = RSSCollector([FeedConfig(url=feed_url, category="Test")])
    collector.client = FakeClient()

    monkeypatch.setattr("condenseit.collectors.rss.urlopen", fake_urlopen)
    monkeypatch.setattr(RSSCollector, "_extract_content", fake_extract_content)

    articles = collector._collect_feed(FeedConfig(url=feed_url, category="Test"))

    assert len(articles) == 1
    assert articles[0].title == "Recovered article"
    assert articles[0].url == article_url
    assert articles[0].category == "Test"


def _many_entries_feed(count: int) -> str:
    items = "".join(
        f"<item><title>T{i}</title><link>https://x.example/{i}</link>"
        f"<description>d{i}</description></item>"
        for i in range(count)
    )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>F</title>'
        f"{items}</channel></rss>"
    )


def _collect_with_cap(monkeypatch, feed: FeedConfig, **kwargs: int) -> int:
    collector = RSSCollector([feed], **kwargs)
    monkeypatch.setattr(
        RSSCollector, "_fetch_feed_text", lambda self, url: _many_entries_feed(40)
    )
    monkeypatch.setattr(
        RSSCollector, "_extract_content", lambda self, url, entry: ("body", None)
    )
    return len(collector._collect_feed(feed))


def test_entry_cap_defaults_to_15(monkeypatch) -> None:
    feed = FeedConfig(url="https://x.example/feed")
    assert _collect_with_cap(monkeypatch, feed) == 15


def test_entry_cap_from_collector_argument(monkeypatch) -> None:
    feed = FeedConfig(url="https://x.example/feed")
    assert _collect_with_cap(monkeypatch, feed, max_entries_per_feed=30) == 30


def test_per_feed_entry_cap_overrides_global(monkeypatch) -> None:
    feed = FeedConfig(url="https://x.example/feed", max_entries=7)
    assert _collect_with_cap(monkeypatch, feed, max_entries_per_feed=30) == 7


def _collector_with_page(page: httpx.Response) -> RSSCollector:
    class FakeClient:
        def get(self, url: str) -> httpx.Response:
            return page

    collector = RSSCollector([])
    collector.client = FakeClient()  # type: ignore[assignment]
    return collector


def test_deep_link_redirected_to_front_page_uses_feed_summary() -> None:
    """Phoronix answers a removed story URL with a 302 to the front page."""
    requested = "https://news.example/news/Some-Story"
    front = httpx.Request("GET", "https://news.example/")
    html = "<html><body><article><p>" + "Unrelated headline. " * 200 + "</p></article>"
    page = httpx.Response(200, request=front, text=html + "</body></html>")
    collector = _collector_with_page(page)

    content, image = collector._extract_content(
        requested,
        {"summary": "Feed teaser text"},  # type: ignore[arg-type]
    )

    assert content == "Feed teaser text"
    assert image is None


def test_same_path_page_is_still_extracted(monkeypatch) -> None:
    requested = "https://news.example/news/Some-Story"
    request = httpx.Request("GET", requested)
    page = httpx.Response(200, request=request, text="<html>page</html>")
    collector = _collector_with_page(page)
    monkeypatch.setattr(
        "condenseit.collectors.rss.trafilatura.extract",
        lambda text, include_comments=False: "Extracted article body",
    )

    content, _ = collector._extract_content(requested, {"summary": "teaser"})  # type: ignore[arg-type]

    assert content == "Extracted article body"


def test_redirect_to_site_root_detection() -> None:
    from condenseit.collectors.rss import _redirected_to_site_root

    assert _redirected_to_site_root("https://a.example/news/x", "https://a.example/")
    assert not _redirected_to_site_root("https://a.example/", "https://a.example/")
    assert not _redirected_to_site_root(
        "https://a.example/news/x", "https://a.example/news/y"
    )
