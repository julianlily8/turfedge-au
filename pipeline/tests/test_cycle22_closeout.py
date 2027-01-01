"""Focused Cycle 22 close-out tests covering the 5 micro-patches and v2.0 hygiene fixes."""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from pipeline.src.engine.gemini_batch import normalize_runner_gender_pronouns
from pipeline.src.jobs.morning_ingest import build_morning_channel_yield_summary
from pipeline.src.jobs.post_race_settle import (
    _log_coverage_audit,
    _needs_tote_sp_backfill,
    _safe_int,
    compute_final_sp_coverage,
)
from pipeline.src.sources.racing_australia import parse_ra_class_fields


def test_normalize_runner_gender_pronouns_entire_parity() -> None:
    out_e = normalize_runner_gender_pronouns(
        "She is a smart mare who has her best form fresh and is a debutante.",
        "Entire",
    )
    assert out_e == "He is a smart entire who has his best form fresh and is a debutant."
    out_code = normalize_runner_gender_pronouns("She won well as a filly.", "E")
    assert out_code == "He won well as a entire."


def test_ra_class_parser_championships_and_2mdn_sw() -> None:
    # 2MDN-SW preserves both 2YO age restriction and MDN-SW class_code
    p_2mdn = parse_ra_class_fields("2MDN-SW")
    assert p_2mdn["age_restriction"] == "2YO"
    assert p_2mdn["class_code"] == "MDN-SW"
    assert p_2mdn["class_label"] == "2YO MDN-SW"

    # CHAMPIONSHIPS adds CHAMP qualifier without fabricating a grade on named features
    p_champ = parse_ra_class_fields("COUNTRY CHAMPIONSHIPS")
    assert "CHAMP" in p_champ["qualifiers"]
    assert p_champ["class_code"] == ""
    assert p_champ["class_label"] == ""

    # CHAMPIONSHIPS paired with a real class keeps both
    p_champ_cl5 = parse_ra_class_fields("PROVMID CHAMPIONSHIPS CL5")
    assert "PROVMID" in p_champ_cl5["qualifiers"]
    assert "CHAMP" in p_champ_cl5["qualifiers"]
    assert p_champ_cl5["class_code"] == "CL5"


def test_post_race_settle_safe_int_one_pool_retry_and_same_tick_audit(caplog: Any) -> None:
    assert _safe_int("7") == 7
    assert _safe_int("bad", -1) == -1
    assert _safe_int(None, 0) == 0

    # Malformed results in compute_final_sp_coverage must not raise ValueError/TypeError
    cov = compute_final_sp_coverage(
        [
            {
                "race_id": "r-bad-int",
                "settled": True,
                "status": "settled",
                "final_sp_by_runner": {"4": 3.2},
                "results": [
                    {"position": "1st", "runner_number": "bad"},
                    {"position": 1, "runner_number": "4"},
                ],
                "settlement": {"win_all": {"tote_sp_source": "fixed_sp", "top_fluc": 3.5}},
            }
        ]
    )
    assert cov["settled_races"] == 1
    assert cov["winner_sp_present"] == 1

    # _needs_tote_sp_backfill retries when tote_sp_source == "one_pool_win_div" (primary or shadow)
    assert _needs_tote_sp_backfill(
        {"win_all": {"tote_sp": 2.4, "tote_sp_source": "one_pool_win_div", "void": False}}
    ) is True
    assert _needs_tote_sp_backfill(
        {
            "win_all": {"tote_sp": 2.4, "tote_sp_source": "fixed_sp", "void": False},
            "shadow_v1_0": {"win_all": {"tote_sp": 3.1, "tote_sp_source": "one_pool_win_div", "void": False}},
        }
    ) is True
    assert _needs_tote_sp_backfill(
        {
            "win_all": {"tote_sp": 2.4, "tote_sp_source": "fixed_sp", "void": False},
            "shadow_v1_0": {"win_all": {"tote_sp": 3.1, "tote_sp_source": "fixed_sp", "void": False}},
        }
    ) is False

    # Same-tick settled docs overlay cleanly in _log_coverage_audit with zero extra Firestore reads
    class _MockStore:
        def __init__(self) -> None:
            self.calls: List[str] = []

        def list_collection(self, name: str) -> List[Dict[str, Any]]:
            self.calls.append(name)
            if name == "races":
                return [
                    {
                        "race_id": "2027-01-01_randwick_r1",
                        "date": "2027-01-01",
                        "meeting_name": "Randwick",
                        "race_number": 1,
                        "pre_jump_analyzed": True,
                        "status": "final",
                        "settled": False,
                    }
                ]
            if name == "meetings":
                return []
            if name == "settlements":
                return []
            return []

    store = _MockStore()
    with caplog.at_level(logging.INFO):
        _log_coverage_audit(
            store,  # type: ignore[arg-type]
            extra_races=[
                {
                    "race_id": "2027-01-01_randwick_r1",
                    "settled": True,
                    "status": "settled",
                    "final_sp_by_runner": {"1": 2.5},
                    "results": [{"position": 1, "runner_number": 1}],
                    "settlement": {"win_all": {"tote_sp_source": "fixed_sp"}},
                }
            ],
            extra_settlements=[
                {
                    "settlement_id": "2027-01-01_randwick_r1",
                    "race_id": "2027-01-01_randwick_r1",
                    "kind": "race",
                }
            ],
        )

    assert store.calls == ["races", "meetings", "settlements"]
    assert "Tracked Races Settled: 1/1" in caplog.text
    assert "Missing: 0" in caplog.text


def test_morning_ingest_pod_http_errors_none_safe() -> None:
    summary = build_morning_channel_yield_summary(
        meetings_total=2,
        meetings_ingested=2,
        meetings_abandoned=0,
        ladbrokes_events_fetched=14,
        ladbrokes_events_failed=0,
        weather_valid_meetings=2,
        weather_unavailable_meetings=0,
        yt_configured_channels=[],
        yt_fetched_videos=[],
        yt_matched_videos=0,
        yt_meetings_matched=0,
        yt_sentiments_extracted=0,
        podcast_feed_stats={
            "feed_ok": {"enabled": True, "http_status": 200, "episodes": 2, "name": "Feed OK"},
            "feed_skipped": {"enabled": True, "http_status": None, "episodes": 1, "name": "Feed Skipped"},
            "feed_err_none": {"enabled": True, "http_status": None, "error": "timeout", "episodes": 0, "name": "Feed Timeout"},
            "feed_503": {"enabled": True, "http_status": "503", "episodes": 0, "name": "Feed 503"},
            "feed_disabled": {"enabled": False, "http_status": 500, "episodes": 0, "name": "Feed Off"},
        },
        podcast_fetched_episodes=[],
        podcast_matched_episodes=0,
        podcast_meetings_matched=0,
        podcast_sentiments_extracted=0,
        podcast_transcript_calls=0,
        podcast_audio_calls=0,
        news_daily_fetched=0,
        news_matched_articles=0,
        news_meetings_matched=0,
        news_zero_match_meetings=0,
        nsw_trials_indexed=0,
        nsw_trials_runners_matched=0,
        nsw_meetings_total=0,
        nsw_pre_stewards_checked=0,
        nsw_pre_stewards_horses_matched=0,
        blog_html_bytes=0,
        blog_runners_matched=0,
    )
    # feed_skipped (None, no error) is NOT counted; feed_err_none + feed_503 = 2 errors
    assert summary["podcasts"]["http_errors"] == 2
