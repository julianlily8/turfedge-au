from __future__ import annotations

import logging
from typing import Any, Dict, List

from pipeline.src.jobs.morning_ingest import build_morning_channel_yield_summary
from pipeline.src.jobs.post_race_settle import (
    _log_coverage_audit,
    compute_final_sp_coverage,
    run_settlement_for_date,
)
from pipeline.src.jobs.pre_jump_analyze import build_pre_jump_channel_yield_summary


class _CountingMockStore:
    """In-memory FirestoreStore stand-in that tracks exact read/write counts."""

    def __init__(self, races: List[Dict[str, Any]], meetings: List[Dict[str, Any]] | None = None, settlements: List[Dict[str, Any]] | None = None) -> None:
        self._collections: Dict[str, List[Dict[str, Any]]] = {
            "races": list(races),
            "meetings": list(meetings or []),
            "settlements": list(settlements or []),
        }
        self.reads: List[str] = []
        self.writes: List[str] = []

    def query_by_field(self, collection: str, field: str, value: Any) -> List[Dict[str, Any]]:
        self.reads.append(f"query:{collection}:{field}={value}")
        return [dict(d) for d in self._collections.get(collection, []) if d.get(field) == value]

    def list_collection(self, collection: str) -> List[Dict[str, Any]]:
        self.reads.append(f"list:{collection}")
        return [dict(d) for d in self._collections.get(collection, [])]

    def get_doc(self, collection: str, doc_id: str) -> Dict[str, Any] | None:
        self.reads.append(f"get:{collection}:{doc_id}")
        return None

    def set_doc(self, collection: str, doc_id: str, payload: Dict[str, Any], merge: bool = True) -> None:
        self.writes.append(f"set:{collection}:{doc_id}")

    def delete_doc(self, collection: str, doc_id: str) -> None:
        self.writes.append(f"delete:{collection}:{doc_id}")


class _StubBetfair:
    cdn_blocked = True
    skipped_after_403 = 3

    def fetch_daily_bsp(self, date_str: str) -> Dict[str, Any]:
        return {}


def test_morning_channel_yield_summary_counts_and_zero_yield(caplog) -> None:
    summary = build_morning_channel_yield_summary(
        meetings_total=3,
        meetings_ingested=2,
        meetings_abandoned=1,
        ladbrokes_events_fetched=15,
        ladbrokes_events_failed=1,
        weather_valid_meetings=2,
        weather_unavailable_meetings=0,
        yt_configured_channels=["Racing.com", "Sky Racing", "SENTrack", "Racenet"],
        yt_fetched_videos=[
            {"channel": "Racenet", "video_id": "abc123"},
            {"channel": "Racing.com", "video_id": "def456"},
        ],
        yt_matched_videos=1,
        yt_meetings_matched=1,
        yt_sentiments_extracted=3,
        podcast_feed_stats={
            "racing_hq": {"name": "Racing HQ", "enabled": True, "http_status": 200, "episodes": 4},
            "out_the_gate": {"name": "Out The Gate", "enabled": True, "http_status": 200, "episodes": 0},
            "broken_feed": {"name": "Broken Feed", "enabled": True, "http_status": 503, "episodes": 0},
            "front_runner": {"name": "Front Runner", "enabled": False, "http_status": None, "episodes": 0},
        },
        podcast_fetched_episodes=[{"cache_key": "podcast:racing_hq:1"}] * 4,
        podcast_matched_episodes=1,
        podcast_meetings_matched=1,
        podcast_sentiments_extracted=2,
        podcast_transcript_calls=0,
        podcast_audio_calls=1,
        news_daily_fetched=95,
        news_matched_articles=17,
        news_meetings_matched=2,
        news_zero_match_meetings=0,
        nsw_trials_indexed=568,
        nsw_trials_runners_matched=14,
        nsw_meetings_total=1,
        nsw_pre_stewards_checked=1,
        nsw_pre_stewards_horses_matched=46,
        blog_html_bytes=0,
        blog_runners_matched=0,
    )

    with caplog.at_level(logging.INFO, logger="morning_ingest"):
        logging.getLogger("morning_ingest").info("Channel yield summary (2027-01-01): %s", summary)

    assert summary["meetings"] == {"total": 3, "ingested": 2, "abandoned": 1}
    assert summary["ladbrokes"] == {"events_fetched": 15, "events_failed": 1}
    assert summary["youtube"]["fetched_videos"] == 2
    assert summary["youtube"]["zero_yield_channels"] == ["Sky Racing", "SENTrack"]
    assert summary["podcasts"]["fetched_episodes"] == 4
    assert summary["podcasts"]["http_errors"] == 1
    assert summary["podcasts"]["zero_yield_feeds"] == ["Out The Gate", "Broken Feed"]
    assert summary["nsw_trials"] == {"horses_indexed": 568, "runners_matched": 14}
    assert summary["nsw_pre_stewards"] == {"nsw_meetings": 1, "meetings_checked": 1, "horses_matched": 46}
    assert "Channel yield summary (2027-01-01):" in caplog.text


def test_channel_yield_summaries_handle_empty_payloads() -> None:
    morning = build_morning_channel_yield_summary(
        meetings_total=0,
        meetings_ingested=0,
        meetings_abandoned=0,
        ladbrokes_events_fetched=0,
        ladbrokes_events_failed=0,
        weather_valid_meetings=0,
        weather_unavailable_meetings=0,
        yt_configured_channels=None,
        yt_fetched_videos=None,
        podcast_feed_stats=None,
        podcast_fetched_episodes=None,
    )
    assert morning["youtube"]["fetched_videos"] == 0
    assert morning["youtube"]["zero_yield_channels"] == []
    assert morning["podcasts"]["http_errors"] == 0
    assert morning["podcasts"]["zero_yield_feeds"] == []

    pre_jump = build_pre_jump_channel_yield_summary(
        meetings_processed=2,
        races_refreshed=3,
        ladbrokes_fetch_errors=1,
        weather_valid_meetings=2,
        weather_repaired_meetings=1,
        weather_unavailable_meetings=0,
        news_daily_fetched=12,
        news_matched_articles=9,
        news_meetings_matched=1,
        news_zero_match_meetings=1,
        yt_meetings_with_urls=0,
        yt_meetings_with_sentiments=0,
        yt_total_cached_sentiments=0,
        ra_cache_hits=2,
        ra_cache_misses=0,
    )
    assert pre_jump["ladbrokes_fetch_errors"] == 1
    assert pre_jump["weather"]["repaired_meetings"] == 1
    assert pre_jump["news_rss"]["zero_match_meetings"] == 1
    assert pre_jump["ra_cache"] == {"meetings_with_cache": 2, "meetings_missing_cache": 0}


def test_compute_final_sp_coverage_handles_full_partial_deadheat_missing_and_unsettled() -> None:
    races = [
        # 1) Full SP + winner SP + top_fluc + BSP + fixed_sp source
        {
            "race_id": "r1_full",
            "status": "Settled",
            "settled": True,
            "final_sp_by_runner": {"1": 3.4, "2": 5.5},
            "results": [{"position": 1, "runner_number": 1}, {"position": 2, "runner_number": 2}],
            "settlement": {
                "win_all": {"top_fluc": 4.2, "betfair_bsp": 3.85, "tote_sp_source": "fixed_sp"},
            },
        },
        # 2) Partial final_sp_by_runner: runner #2 present, but winner #4 missing
        {
            "race_id": "r2_missing_winner_sp",
            "status": "Settled",
            "settled": True,
            "final_sp_by_runner": {"2": 6.0},
            "results": [{"position": 1, "runner_number": 4}, {"position": 2, "runner_number": 2}],
            "settlement": {
                "win_all": {"top_fluc": 5.0, "betfair_bsp": None, "tote_sp_source": "fixed_sp"},
            },
        },
        # 3) Dead-heat 1st: both winners present in final_sp_by_runner, BSP on race map only
        {
            "race_id": "r3_deadheat_ok",
            "status": "Settled",
            "settled": True,
            "final_sp_by_runner": {"3": 2.9, "7": 8.5},
            "betfair_bsp_by_runner": {"3": 3.1},
            "results": [{"position": 1, "runner_number": 3}, {"position": 1, "runner_number": 7}],
            "settlement": {
                "win_all": {"top_fluc": 3.2, "betfair_bsp": None, "tote_sp_source": "fixed_sp"},
            },
        },
        # 4) Settled race missing final_sp_by_runner completely (one_pool fallback)
        {
            "race_id": "r4_no_fsp",
            "status": "Settled",
            "settled": True,
            "final_sp_by_runner": {"1": 0.0, "2": "bad"},
            "results": [{"position": 1, "runner_number": 1}],
            "settlement": {
                "win_all": {"top_fluc": None, "betfair_bsp": None, "tote_sp_source": "one_pool_win_div"},
            },
        },
        # 5) Unsettled open race -> must be excluded
        {
            "race_id": "r5_open",
            "status": "Open",
            "settled": False,
            "final_sp_by_runner": {},
            "results": [],
        },
        # 6) Abandoned race -> must be excluded even if settled flag were noisy
        {
            "race_id": "r6_abandoned",
            "status": "Abandoned",
            "settled": True,
            "final_sp_by_runner": {},
            "results": [],
        },
    ]

    cov = compute_final_sp_coverage(races)
    assert cov["settled_races"] == 4
    assert cov["races_with_final_sp"] == 3
    assert cov["races_missing_final_sp"] == 1
    assert cov["winner_sp_present"] == 2
    assert cov["winner_sp_missing"] == 2
    assert cov["top_fluc_present"] == 3
    assert cov["bsp_present"] == 2
    assert cov["tote_sp_fixed_source"] == 3
    assert cov["tote_sp_one_pool_fallback"] == 1
    assert cov["missing_final_sp_race_ids"] == ["r4_no_fsp"]


def test_settlement_and_global_audit_emit_sp_coverage_with_zero_extra_reads(caplog) -> None:
    settled_race = {
        "race_id": "2027-01-01_canterbury_r1",
        "date": "2027-01-01",
        "meeting_slug": "canterbury",
        "meeting_name": "Canterbury Park",
        "race_number": 1,
        "status": "Settled",
        "pre_jump_analyzed": True,
        "settled": True,
        "settled_at": "2026-12-01T00:00:00Z",  # >48h old so run_settlement_for_date makes 0 fetches/writes
        "final_sp_by_runner": {"2": 3.5, "5": 7.0},
        "results": [{"position": 1, "runner_number": 2}],
        "settlement": {
            "bsp_reconciled": True,
            "win_all": {
                "runner_number": 2,
                "tote_sp": 3.5,
                "tote_sp_source": "fixed_sp",
                "top_fluc": 4.0,
                "betfair_bsp": 3.8,
            },
        },
    }
    store = _CountingMockStore(
        races=[settled_race],
        meetings=[],
        settlements=[{"kind": "race", "race_id": "2027-01-01_canterbury_r1"}],
    )

    with caplog.at_level(logging.INFO, logger="post_race_settle"):
        res = run_settlement_for_date("2027-01-01", store=store, http=None, betfair=_StubBetfair())  # type: ignore[arg-type]

    # Exactly 1 query for date races + 1 meeting lookup (no extra reads for SP coverage!) and 0 writes
    assert store.reads == [
        "query:races:date=2027-01-01",
        "get:meetings:2027-01-01_canterbury",
    ]
    assert store.writes == []
    assert res["sp_coverage"]["settled_races"] == 1
    assert res["sp_coverage"]["races_with_final_sp"] == 1
    assert res["sp_coverage"]["winner_sp_present"] == 1
    assert "SETTLE_SP_COVERAGE (2027-01-01) | settled=1 | final_sp=1 (missing=0) | winner_sp=1 (missing=0)" in caplog.text

    caplog.clear()
    store.reads.clear()
    with caplog.at_level(logging.INFO, logger="post_race_settle"):
        _log_coverage_audit(store)  # type: ignore[arg-type]

    # Exactly 3 collection reads (unchanged from baseline) and 0 writes
    assert store.reads == ["list:races", "list:meetings", "list:settlements"]
    assert store.writes == []
    assert "SETTLE_AUDIT_SUMMARY |" in caplog.text
    assert "SETTLE_SP_COVERAGE (global) | settled=1 | final_sp=1 (missing=0) | winner_sp=1 (missing=0)" in caplog.text
