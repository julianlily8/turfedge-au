from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from pipeline.src.engine.scorer_23pt import STAYING_SIRES, WET_SIRES
from pipeline.src.engine.settlement import (
    _compute_place_dead_heat_multiplier,
    _settle_multi_leg_ticket,
    is_abandoned_status,
    settle_single_exotic,
)
from pipeline.src.sources.podcast_feed import PodcastFeedDiscovery
from pipeline.src.sources.youtube_feed import (
    is_major_au_racing_holiday,
    is_video_date_compatible,
    match_videos_to_meeting,
)


def test_place_dead_heat_multiplier_dedups_duplicate_runner_number():
    # Malformed duplicate runner_number=2 at pos=3 must NOT trigger a bogus dead heat
    results = [
        {"runner_number": 1, "position": 1},
        {"runner_number": 4, "position": 2},
        {"runner_number": 2, "position": 3},
        {"runner_number": 2, "position": 3},
        {"runner_number": 5, "position": 4},
    ]
    placed, mult, n_tied = _compute_place_dead_heat_multiplier(results, finish_pos=3, places_paid=3)
    assert placed is True
    assert n_tied == 1
    assert mult == 1.0

    # Genuine 2-way dead heat for 3rd still splits 0.5
    results_dh = [
        {"runner_number": 1, "position": 1},
        {"runner_number": 4, "position": 2},
        {"runner_number": 2, "position": 3},
        {"runner_number": 3, "position": 3},
        {"runner_number": 5, "position": 5},
    ]
    placed2, mult2, n_tied2 = _compute_place_dead_heat_multiplier(results_dh, finish_pos=3, places_paid=3)
    assert placed2 is True
    assert n_tied2 == 2
    assert mult2 == 0.5


def test_dead_heat_exotic_fallback_avoids_overcrediting_unrelated_combos():
    ticket = {
        "display": "Exacta: 2 / 1",
        "legs": [[2], [1]],
        "unit_stake": 10.0,
        "skipped": False,
    }
    dh_results = [
        {"runner_number": 1, "position": 1},
        {"runner_number": 2, "position": 1},
        {"runner_number": 3, "position": 3},
    ]
    # Case A: exacta_by_combo has ONLY 1-2 = $24.00; ticket matched 2-1 -> must NOT blindly credit $24.00
    settled_partial = settle_single_exotic(
        ex_key="exacta",
        ticket=ticket,
        top4_order=[1, 2, 3],
        dividends={"exacta": 24.0, "exacta_by_combo": {"1-2": 24.0}},
        scratched_set=set(),
        required_order_len=2,
        results=dh_results,
    )
    assert settled_partial is not None
    assert settled_partial["won"] is True
    assert settled_partial["matched_combos"] == []
    assert settled_partial["return"] == 0.0

    # Case B: no exacta_by_combo at all; scalar fallback $20.00 across 2 winning DH combos -> split to $10.00
    settled_scalar = settle_single_exotic(
        ex_key="exacta",
        ticket=ticket,
        top4_order=[1, 2, 3],
        dividends={"exacta": 20.0},
        scratched_set=set(),
        required_order_len=2,
        results=dh_results,
    )
    assert settled_scalar is not None
    assert settled_scalar["won"] is True
    assert settled_scalar["matched_combos"] == [{"combo": "2-1", "dividend": 10.0}]
    assert settled_scalar["return"] == 100.0


def test_unresolved_multi_leg_substitute_voids_instead_of_loss():
    # Leg 1 runner #1 is scratched, and no live runners carry odds so substitute cannot be resolved
    race1 = {
        "race_id": "r1",
        "race_number": 1,
        "status": "Final",
        "results": [{"runner_number": 2, "position": 1}],
        "scratched_numbers": [1],
        "scratched_runners": [{"runner_number": 1}],
        "scored_runners": [{"runner_number": 2, "is_scratched": False}],
        "dividends": {},
    }
    race2 = {
        "race_id": "r2",
        "race_number": 2,
        "status": "Final",
        "results": [{"runner_number": 3, "position": 1}],
        "scratched_runners": [],
        "scored_runners": [{"runner_number": 3, "live_win": 3.0, "is_scratched": False}],
        "dividends": {"running_double": 15.0},
    }
    ticket = {
        "display": "RD R1-R2: 1 / 3",
        "pair_key": "R1-R2",
        "combinations": 1,
        "legs": [
            {"race_id": "r1", "race_number": 1, "runner_numbers": [1], "runner_names": ["Scratched One"]},
            {"race_id": "r2", "race_number": 2, "runner_numbers": [3], "runner_names": ["Winner Three"]},
        ],
    }
    out = _settle_multi_leg_ticket(
        ticket,
        {"r1": race1, "r2": race2},
        category="running_double",
        div_key="running_double",
    )
    assert out is not None
    assert out["status"] == "VOID"
    assert out["void"] is True
    assert out["unresolved_substitutions"] is True
    assert out["stake"] == 0.0
    assert out["refund"] == 10.0
    assert out["profit"] == 0.0


def test_abandoned_status_variants_postponed_and_cancelled():
    assert is_abandoned_status("Abandoned") is True
    assert is_abandoned_status("postponed") is True
    assert is_abandoned_status("CANCELLED") is True
    assert is_abandoned_status("Final") is False

    # Postponed leg with no run-pool div voids multi-leg ticket cleanly
    race1 = {"race_id": "r1", "race_number": 1, "status": "Final", "results": [{"runner_number": 1, "position": 1}], "dividends": {}}
    race2 = {"race_id": "r2", "race_number": 2, "status": "Postponed", "results": [], "dividends": {}}
    ticket = {
        "display": "RD R1-R2: 1 / 2",
        "combinations": 1,
        "legs": [
            {"race_id": "r1", "race_number": 1, "runner_numbers": [1]},
            {"race_id": "r2", "race_number": 2, "runner_numbers": [2]},
        ],
    }
    out = _settle_multi_leg_ticket(
        ticket,
        {"r1": race1, "r2": race2},
        category="running_double",
        div_key="running_double",
    )
    assert out is not None
    assert out["status"] == "VOID"
    assert out["abandoned_legs"] == [2]


def test_youtube_zoneinfo_dst_and_au_public_holidays():
    # Winter AEST (UTC+10): 2026-07-15T13:30:00Z is 2026-07-15 23:30 AEST (NOT 2026-07-16 as +11h gave)
    winter_video = {
        "title": "Sandown Preview (16/07/26)",
        "published_at": "2026-07-15T13:30:00+00:00",
    }
    # Target 2026-07-18 (Sat): recording date 15/07 is 3 days before (disallowed), and 16/07 is NOT local publish date under AEST
    assert is_video_date_compatible(winter_video, "2026-07-18") is False

    # Summer AEDT (UTC+11): 2026-12-17T13:30:00Z is 2026-12-18 00:30 AEDT -> 18/12 recording allowed for 19/12
    summer_video = {
        "title": "Randwick Preview (18/12/26)",
        "published_at": "2026-12-17T13:30:00+00:00",
    }
    assert is_video_date_compatible(summer_video, "2026-12-19") is True

    # Major AU public holiday racing calendar
    assert is_major_au_racing_holiday(date(2027, 1, 1)) is True   # New Year's Day
    assert is_major_au_racing_holiday(date(2026, 12, 26)) is True  # Boxing Day
    assert is_major_au_racing_holiday(date(2027, 4, 25)) is True   # Anzac Day
    assert is_major_au_racing_holiday(date(2027, 11, 2)) is True   # Melbourne Cup Day (1st Tue Nov)
    assert is_major_au_racing_holiday(date(2027, 10, 30)) is True  # Victoria Derby Day
    assert is_major_au_racing_holiday(date(2027, 11, 4)) is True   # VRC Oaks Day
    assert is_major_au_racing_holiday(date(2026, 4, 3)) is False   # Good Friday 2026 excluded
    assert is_major_au_racing_holiday(date(2027, 3, 26)) is False  # Good Friday 2027 excluded
    assert is_major_au_racing_holiday(date(2027, 1, 8)) is False   # Ordinary Friday excluded

    # National show matches Metro card on New Year's Day (Fri 2027-01-01) but NOT on ordinary Fri 2027-01-08
    national_vid = {
        "video_id": "nat001",
        "title": "Australia Wide Racing Preview!",
        "description": "Best bets across the country",
        "channel": "Punters",
        "duration_seconds": 1800,
        "published_at": "2026-12-31T02:00:00+00:00",
    }
    nyd_matches = match_videos_to_meeting(
        [national_vid],
        meeting_name="Flemington",
        state="VIC",
        tier="Metro",
        target_date_str="2027-01-01",
    )
    assert len(nyd_matches) == 1

    ord_fri_vid = {**national_vid, "published_at": "2027-01-07T02:00:00+00:00"}
    ord_matches = match_videos_to_meeting(
        [ord_fri_vid],
        meeting_name="Canterbury",
        state="NSW",
        tier="Metro",
        target_date_str="2027-01-08",
    )
    assert ord_matches == []


def test_podcast_feed_uses_polite_http_client(monkeypatch):
    calls = []

    class _FakeHttp:
        def get(self, url, headers=None, allow_404=False, **kwargs):
            calls.append((url, allow_404))
            return SimpleNamespace(status_code=200, text="<rss><channel></channel></rss>")

    def _forbidden_requests_get(*args, **kwargs):
        raise AssertionError("Bare requests.get must not be called in PodcastFeedDiscovery")

    monkeypatch.setattr("pipeline.src.sources.podcast_feed.requests.get", _forbidden_requests_get)

    disc = PodcastFeedDiscovery(http=_FakeHttp())
    disc.cfg = {
        "lookback_hours": 72,
        "feeds": [{"slug": "test-pod", "name": "Test Pod", "enabled": True, "rss_url": "https://example.test/rss.xml"}],
    }
    eps, stats = disc.fetch_recent_episodes(now_utc=datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc))
    assert eps == []
    assert stats["test-pod"]["http_status"] == 200
    assert calls == [("https://example.test/rss.xml", True)]


def test_sire_sets_typos_fixed():
    assert "d'argento" in WET_SIRES
    assert "dundeel" in WET_SIRES
    assert "tosen stardom" in STAYING_SIRES
    assert "d confiable" not in WET_SIRES
    assert "dunn" not in WET_SIRES
    assert "tosen stardon" not in STAYING_SIRES
