from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from pipeline.scripts.backfill_full_form import MAX_SAFE_FIRESTORE_DOC_BYTES, run_backfill_full_form
from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, _build_runner_preview_fact_card
from pipeline.src.engine.scorer_23pt import extract_pre_jump_top_fluc
from pipeline.src.sources.ladbrokes import LadbrokesSource
from pipeline.src.sources.news_rss import archive_pre_race_intel, load_archived_ra_form
from pipeline.src.sources.weather import (
    WeatherSource,
    _extract_open_meteo_slot,
    compute_median_local_jump_hour,
    resolve_venue_timezone,
)


def test_ladbrokes_excludes_unpromoted_emergencies_and_keeps_promoted():
    fake_http = MagicMock()
    fake_http.get_json.return_value = {
        "data": {
            "race": {
                "race_number": 1,
                "description": "Maiden",
                "distance": 1200,
                "track_condition": "Good4",
                "status": "Open",
            },
            "runners": [
                {"runner_number": 1, "name": "Starter One", "barrier": 2, "is_scratched": False, "odds": {"fixed_win": 3.0}},
                {"runner_number": 2, "name": "Promoted Em (EM)", "barrier": 5, "is_scratched": False, "is_emergency": True, "odds": {"fixed_win": 6.0}},
                {"runner_number": 15, "name": "Reserve Horse (EM)", "barrier": 0, "is_scratched": False, "is_emergency": True, "odds": {"fixed_win": 15.0}},
            ],
            "results": [],
            "dividends": [],
        }
    }
    lb = LadbrokesSource(fake_http)
    ev = lb.fetch_race_event("race-em-1", use_cache=False)
    active_nums = [r["runner_number"] for r in ev["runners"]]
    em_nums = [r["runner_number"] for r in ev["emergency_runners"]]
    assert active_nums == [1, 2]
    assert em_nums == [15]
    assert ev["runners"][1]["is_emergency"] is True
    assert ev["emergency_runners"][0]["is_unpromoted_emergency"] is True


def test_extract_pre_jump_top_fluc_rule4_tattersalls_deduction():
    runner = {"opening_win": 10.0, "live_win": 6.0, "flucs": [10.0, 8.0, 6.0]}
    # 0c / pre_market deductions preserve existing raw max ($10.00)
    assert extract_pre_jump_top_fluc(runner) == 10.0
    assert extract_pre_jump_top_fluc(runner, scratched_runners=[{"win_deduction_cents": 0}]) == 10.0
    assert extract_pre_jump_top_fluc(runner, scratched_runners=[{"win_deduction_cents": 20, "deduction_status": "pre_market"}]) == 10.0
    # 20c deduction -> Tattersalls profit-only: 1 + (10 - 1) * 0.80 = $8.20
    assert extract_pre_jump_top_fluc(runner, scratched_runners=[{"win_deduction_cents": 20, "deduction_status": "applied"}]) == 8.20
    # 40c + 10c = 50c -> 1 + 9 * 0.50 = $5.50
    assert (
        extract_pre_jump_top_fluc(
            runner,
            scratched_runners=[{"win_deduction_cents": 40}, {"deduction_win_cents": 10}],
        )
        == 5.50
    )


def test_weather_local_timezone_median_jump_hour_and_wind_gusts():
    assert resolve_venue_timezone(state="WA") == "Australia/Perth"
    assert resolve_venue_timezone(state="QLD") == "Australia/Brisbane"
    assert resolve_venue_timezone(state="SA") == "Australia/Adelaide"
    assert resolve_venue_timezone(state="NT") == "Australia/Darwin"

    # Night meeting in Sydney (08:30Z, 09:00Z, 09:30Z in AEDT (+11) = 19:30, 20:00, 20:30 -> median 20)
    med_hr = compute_median_local_jump_hour(
        ["2027-01-01T08:30:00Z", "2027-01-01T09:00:00Z", "2027-01-01T09:30:00Z"],
        "Australia/Sydney",
    )
    assert med_hr == 20

    hourly = {
        "time": ["2027-01-01T14:00", "2027-01-01T20:00"],
        "temperature_2m": [28.0, 22.5],
        "precipitation": [0.0, 0.2],
        "precipitation_probability": [10, 25],
        "wind_speed_10m": [12.0, 18.0],
        "wind_direction_10m": [180.0, 90.0],
        "wind_gusts_10m": [22.0, 34.6],
    }
    slot = _extract_open_meteo_slot(hourly, bearing=0.0, source_label="Open-Meteo", target_date="2027-01-01", preferred_hour=20)
    assert slot is not None
    assert slot["temperature_c"] == 22.5
    assert slot["wind_gusts_kmh"] == 34.6
    assert slot["wind_gusts_10m"] == 34.6
    assert "gusts 35 km/h" in slot["summary"]

    fake_http = MagicMock()
    fake_http.get_json.return_value = {"hourly": hourly}
    ws = WeatherSource(fake_http)
    res = ws.fetch_track_weather(
        {"lat": -31.95, "lon": 115.86, "home_straight_bearing": 0},
        target_date="2099-01-01",
        state="WA",
        race_start_times=["2099-01-01T06:00:00Z", "2099-01-01T08:00:00Z"],
    )
    assert res["timezone"] == "Australia/Perth"
    assert res["wind_gusts_kmh"] is not None
    called_params = fake_http.get_json.call_args.kwargs["params"]
    assert called_params["timezone"] == "Australia/Perth"


def test_ra_form_cache_deduplication_and_backfill_guards():
    stored: dict = {}

    class _MemStore:
        def set_doc(self, col, doc_id, data, merge=True):
            stored[(col, doc_id)] = data

        def get_doc(self, col, doc_id):
            return stored.get((col, doc_id))

    store = _MemStore()
    rec = {
        "last_run_date": "2026-12-18",
        "days_since_last_run": 14,
        "career_starts": 8,
        "is_debutant": False,
        "recent_history": [{"date": "2026-12-18", "track": "RAND"}],
        "form_stats": {"career": "8: 2-1-1"},
    }
    archive_pre_race_intel(
        store,
        "2027-01-01",
        "canterbury",
        "Canterbury",
        cutoff_utc=datetime(2027, 1, 1, 2, 0, tzinfo=ZoneInfo("UTC")),
        ra_form_cache={
            "http_ok": True,
            "key": "NSW_CAN",
            "runner_count": 1,
            "by_race_and_name": {(1, "alpha"): rec},
            "by_name": {"alpha": rec},
        },
    )
    raw_cache = stored[("pre_race_intel", "2027-01-01_canterbury")]["ra_form_cache"]
    assert "by_name_index" in raw_cache
    assert raw_cache["by_name_index"] == {"alpha": "1|alpha"}
    assert "by_name" not in raw_cache  # No duplicated full runner history!

    reloaded = load_archived_ra_form(store, "2027-01-01", "canterbury")
    assert reloaded is not None
    assert reloaded["by_race_and_name"][(1, "alpha")]["days_since_last_run"] == 14
    assert reloaded["by_name"]["alpha"]["days_since_last_run"] == 14

    assert MAX_SAFE_FIRESTORE_DOC_BYTES == 800_000
    today_syd = datetime.now(ZoneInfo("Australia/Sydney")).strftime("%Y-%m-%d")
    with pytest.raises(ValueError, match="Refusing to run backfill_full_form"):
        run_backfill_full_form(start=today_syd, end=today_syd, apply_mode=False, allow_today=False)


def test_gemini_fact_card_human_jockey_exemption_and_single_retry(monkeypatch):
    card = _build_runner_preview_fact_card(
        {
            "runner_number": 3,
            "name": "Brave Gelding",
            "sex": "E",
            "jockey": "Rachel King",
            "trainer": "Chris Waller",
            "barrier": 4,
            "weight_carried": 57.5,
        },
        1,
    )
    assert card["jockey"] == "Rachel King"
    assert card["trainer"] == "Chris Waller"

    top4 = [
        {"runner_number": 1, "name": "Alpha", "sex": "G", "jockey": "Rachel King", "trainer": "C. Waller", "last_twenty_starts": "112"},
        {"runner_number": 2, "name": "Beta", "sex": "E", "jockey": "J. McDonald", "trainer": "G. Waterhouse", "last_twenty_starts": "213"},
        {"runner_number": 3, "name": "Gamma", "sex": "M", "jockey": "T. Clark", "trainer": "B. Baker", "last_twenty_starts": "321"},
        {"runner_number": 4, "name": "Delta", "sex": "G", "jockey": "K. McEvoy", "trainer": "M. Freedman", "last_twenty_starts": "432"},
    ]
    # Female jockey "her" inside a gelding's segment with explicit jockey cue must NOT false-reject!
    jockey_preview = (
        "#1 Alpha brings strong fresh form, and Rachel King takes the ride after her winning trial aboard him. "
        "#2 Beta maps smoothly on speed from a tidy gate. "
        "#3 Gamma hits peak fitness third-up. "
        "#4 Delta fills out the quartet cleanly."
    )
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(jockey_preview, top4) == []

    # Without human cue, female pronoun on Entire ("E") IS caught
    bad_entire = (
        "#1 Alpha brings strong fresh form from gate two. "
        "#2 Beta maps smoothly on speed and she strips fitter second-up. "
        "#3 Gamma hits peak fitness third-up. "
        "#4 Delta fills out the quartet cleanly."
    )
    reasons_e = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(bad_entire, top4)
    assert any("gender_pronoun_mismatch:#2(E):she" in r for r in reasons_e)

    # Single retry recovers a rejected cliché preview
    analyzer = GeminiBatchAnalyzer(api_key="test-key", min_spacing_seconds=10.0)
    calls = {"n": 0}

    def _fake_call(client, types, prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "previews": [
                    {
                        "race_id": "r1",
                        "race_preview": "#1 Alpha is the one to beat here. #2 Beta threatens. #3 Gamma places. #4 Delta fills out the quartet.",
                    }
                ]
            }
        return {"previews": [{"race_id": "r1", "race_preview": jockey_preview}]}

    monkeypatch.setattr(analyzer, "_create_client", lambda genai, types, timeout_ms=None: object())
    monkeypatch.setattr(analyzer, "_call_gemini_with_retry", _fake_call)
    race = {"race_id": "r1", "race_number": 1, "name": "BM72", "distance": 1200, "track_condition": "Good4", "scored_runners": top4}
    meta = analyzer.generate_post_pricing_previews("Canterbury", [race])
    assert calls["n"] == 2
    assert meta["previews_valid"] == 1
    assert meta["previews_rejected"] == 0
    assert race["race_preview"] == jockey_preview
