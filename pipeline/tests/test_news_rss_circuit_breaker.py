from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock
from urllib.parse import urlparse

import pytest
import requests

from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.news_rss import NewsRssSource

CUTOFF_UTC = datetime(2027, 1, 1, 2, 0, 0, tzinfo=timezone.utc)

DIRECT_JHR_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>JustHorseRacing</title>
  <item>
    <title>Murray Bridge tips and best bets for New Years Day</title>
    <link>https://www.justhorseracing.com.au/news/murray-bridge-tips</link>
    <pubDate>Thu, 31 Dec 2026 22:00:00 GMT</pubDate>
    <description>Strong preview for Murray Bridge card.</description>
  </item>
</channel></rss>
"""

GOOGLE_NEWS_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Google News</title>
  <item>
    <title>Mornington race preview and trackwork pointers</title>
    <link>https://news.google.com/rss/articles/abc123</link>
    <source url="https://www.racenet.com.au">Racenet</source>
    <pubDate>Thu, 31 Dec 2026 23:00:00 GMT</pubDate>
    <description>Key runners to watch at Mornington.</description>
  </item>
</channel></rss>
"""


def _make_http_error(status_code: int, url: str) -> requests.HTTPError:
    resp = requests.Response()
    resp.status_code = status_code
    resp.url = url
    reason = "Too Many Requests" if status_code == 429 else "Service Unavailable"
    return requests.HTTPError(f"{status_code} {reason} for url: {url}", response=resp)


class _MockRssHttp:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: List[Dict[str, Any]] = []

    def get_text(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        allow_404: bool = False,
        max_retries: Optional[int] = None,
    ) -> Optional[str]:
        self.calls.append({"url": url, "max_retries": max_retries})
        return self._handler(url)


def test_429_trips_google_news_breaker_immediately_and_preserves_direct_and_archived(caplog) -> None:
    def handler(url: str) -> Optional[str]:
        host = urlparse(url).netloc.lower()
        if "news.google.com" in host:
            raise _make_http_error(429, url)
        if "justhorseracing.com.au" in host:
            return DIRECT_JHR_RSS_XML
        return ""

    http = _MockRssHttp(handler)
    src = NewsRssSource(http)  # type: ignore[arg-type]

    archived_mornington = [
        {
            "source": "Racing.com",
            "source_url": "https://www.racing.com",
            "url": "https://www.racing.com/news/mornington-archived",
            "title": "Mornington speed maps and best bets",
            "description": "Archived pre-cutoff Mornington preview.",
            "published_at": "2026-12-31T21:00:00+00:00",
        }
    ]

    with caplog.at_level(logging.INFO, logger="pipeline.src.sources.news_rss"):
        daily = src.fetch_daily_articles(cutoff_utc=CUTOFF_UTC, lookback_hours=72.0)
        urls_mb, text_mb = src.fetch_meeting_news(
            daily_articles=daily,
            meeting_name="Murray Bridge",
            cutoff_utc=CUTOFF_UTC,
        )
        urls_morn, text_morn = src.fetch_meeting_news(
            daily_articles=daily,
            meeting_name="Mornington",
            cutoff_utc=CUTOFF_UTC,
            archived_articles=archived_mornington,
        )

    gn_calls = [c for c in http.calls if "news.google.com" in c["url"]]
    direct_calls = [c for c in http.calls if "news.google.com" not in c["url"]]

    # Direct RSS feeds all ran unaffected; Google News stopped after 1st 429 with max_retries=0
    assert len(direct_calls) == 3
    assert len(gn_calls) == 1
    assert gn_calls[0]["max_retries"] == 0

    # Breaker tripped and skipped all 4 per-venue Google News queries (2 venues x 2 queries)
    assert src.google_news_blocked is True
    assert src.google_news_requests_made == 1
    assert src.google_news_skipped_after_block == 4
    assert src.telemetry_summary()["google_news_blocked"] is True
    assert src.telemetry_summary()["google_news_skipped_after_block"] == 4

    # Direct RSS & archived articles still surfaced cleanly
    assert len(daily) == 1
    assert urls_mb == ["https://www.justhorseracing.com.au/news/murray-bridge-tips"]
    assert "Murray Bridge tips" in text_mb
    assert urls_morn == ["https://www.racing.com/news/mornington-archived"]
    assert "Mornington speed maps" in text_morn

    # Exactly 1 INFO trip log and 0 WARNING spam for Google News
    trip_infos = [r for r in caplog.records if r.levelno == logging.INFO and "google_news_blocked=true" in r.message]
    gn_warnings = [r for r in caplog.records if r.levelno >= logging.WARNING and "Google News" in r.message]
    assert len(trip_infos) == 1
    assert len(gn_warnings) == 0


def test_consecutive_503_trips_breaker_while_direct_rss_503_does_not(caplog) -> None:
    gn_responses: List[Any] = [
        _make_http_error(503, "https://news.google.com/rss/search?q=broad"),
        _make_http_error(503, "https://news.google.com/rss/search?q=venue1"),
        GOOGLE_NEWS_RSS_XML,  # must never be called once breaker trips
    ]

    def handler(url: str) -> Optional[str]:
        host = urlparse(url).netloc.lower()
        if "news.google.com" in host:
            nxt = gn_responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        if "smh.com.au" in host:
            raise _make_http_error(503, url)
        if "justhorseracing.com.au" in host:
            return DIRECT_JHR_RSS_XML
        return ""

    http = _MockRssHttp(handler)
    src = NewsRssSource(http)  # type: ignore[arg-type]

    with caplog.at_level(logging.INFO, logger="pipeline.src.sources.news_rss"):
        # Direct SMH 503 happens first; broad Google News gets 1st 503 -> NOT tripped yet!
        daily = src.fetch_daily_articles(cutoff_utc=CUTOFF_UTC, lookback_hours=72.0)
        assert src.google_news_blocked is False
        assert src.google_news_requests_made == 1
        assert len(daily) == 1  # JustHorseRacing parsed cleanly despite SMH 503

        # Venue query 1 gets 2nd consecutive 503 -> trips breaker; query 2 & 2nd meeting skipped!
        src.fetch_meeting_news(daily_articles=daily, meeting_name="Mornington", cutoff_utc=CUTOFF_UTC)
        src.fetch_meeting_news(daily_articles=daily, meeting_name="Canterbury", cutoff_utc=CUTOFF_UTC)

    assert src.google_news_blocked is True
    assert src.google_news_requests_made == 2
    assert src.google_news_skipped_after_block == 3  # Mornington q2 + Canterbury q1 & q2
    assert len(gn_responses) == 1  # 3rd Google News response never touched
    trip_infos = [r for r in caplog.records if r.levelno == logging.INFO and "google_news_blocked=true" in r.message]
    assert len(trip_infos) == 1


def test_single_transient_503_resets_on_200_and_normal_ok_flow_works() -> None:
    gn_responses: List[Any] = [
        _make_http_error(503, "https://news.google.com/rss/search?q=broad"),
        GOOGLE_NEWS_RSS_XML,
        GOOGLE_NEWS_RSS_XML,
    ]

    def handler(url: str) -> Optional[str]:
        host = urlparse(url).netloc.lower()
        if "news.google.com" in host:
            nxt = gn_responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        if "justhorseracing.com.au" in host:
            return DIRECT_JHR_RSS_XML
        return ""

    http = _MockRssHttp(handler)
    src = NewsRssSource(http)  # type: ignore[arg-type]

    daily = src.fetch_daily_articles(cutoff_utc=CUTOFF_UTC, lookback_hours=72.0)
    urls, text = src.fetch_meeting_news(
        daily_articles=daily,
        meeting_name="Mornington",
        cutoff_utc=CUTOFF_UTC,
    )

    assert src.google_news_blocked is False
    assert src.google_news_skipped_after_block == 0
    assert src.google_news_requests_made == 3
    assert urls == ["https://news.google.com/rss/articles/abc123"]
    assert "Mornington race preview" in text


def test_polite_http_client_max_retries_zero_fast_fails_without_sleep(monkeypatch) -> None:
    client = PoliteHttpClient(min_delay_seconds=3.0, max_retries=4, base_backoff_seconds=4.0)
    sleeps: List[float] = []
    monkeypatch.setattr("pipeline.src.http_client.time.sleep", lambda s: sleeps.append(float(s)))

    resp_429 = requests.Response()
    resp_429.status_code = 429
    resp_429.headers["Retry-After"] = "3600"
    resp_429.url = "https://news.google.com/rss/search?q=test"

    client.session.get = MagicMock(return_value=resp_429)  # type: ignore[method-assign]

    with pytest.raises(requests.HTTPError):
        client.get_text("https://news.google.com/rss/search?q=test", allow_404=True, max_retries=0)

    assert client.session.get.call_count == 1
    assert sleeps == []
