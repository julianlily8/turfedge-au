from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import requests

from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.jobs import post_race_settle
from pipeline.src.sources.betfair_bsp import BetfairBspSource


class _StubHttp:
    def __init__(self, handler):
        self.handler = handler
        self.calls: List[str] = []

    def get_text(self, url: str, headers: Optional[Dict[str, str]] = None, allow_404: bool = False) -> Optional[str]:
        self.calls.append(url)
        return self.handler(url, allow_404=allow_404)


def test_betfair_bsp_403_short_circuits_across_all_4_dates_with_single_info(caplog):
    """HTTP 403 on the first Betfair CSV file must short-circuit all remaining 15 files across a 4-date run."""

    def _raise_403(url: str, allow_404: bool = False):
        resp = requests.Response()
        resp.status_code = 403
        resp.url = url
        raise requests.HTTPError(f"403 Client Error: Forbidden for url: {url}", response=resp)

    http = _StubHttp(_raise_403)
    bf = BetfairBspSource(http)  # type: ignore[arg-type]

    dates = ["2027-01-01", "2026-12-31", "2026-12-30", "2026-12-29"]
    with caplog.at_level(logging.INFO, logger="pipeline.src.sources.betfair_bsp"):
        results = [bf.fetch_daily_bsp(d) for d in dates]

    assert results == [{}, {}, {}, {}]
    assert len(http.calls) == 1
    assert bf.cdn_blocked is True
    assert bf.requests_made == 1
    assert bf.skipped_after_403 == 15
    assert bf.telemetry_summary()["bsp_cdn_blocked"] is True
    assert bf.telemetry_summary()["bsp_skipped_after_403"] == 15

    # Strictly <= 1 INFO line and 0 WARNING lines across all 4 dates
    info_recs = [r for r in caplog.records if r.levelno == logging.INFO]
    warn_recs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(info_recs) == 1
    assert "bsp_cdn_blocked=true" in info_recs[0].message
    assert len(warn_recs) == 0


def test_betfair_bsp_html_challenge_short_circuits_and_404_does_not_block(caplog):
    """CDN HTML challenge triggers short-circuit; plain 404 (unpublished CSV) does NOT set cdn_blocked."""
    http_404 = _StubHttp(lambda url, allow_404=False: None)
    bf_404 = BetfairBspSource(http_404)  # type: ignore[arg-type]
    assert bf_404.fetch_daily_bsp("2027-01-01") == {}
    assert len(http_404.calls) == 4
    assert bf_404.cdn_blocked is False
    assert bf_404.skipped_after_403 == 0

    http_cf = _StubHttp(
        lambda url, allow_404=False: "<!DOCTYPE html><html><title>Attention Required! | Cloudflare</title></html>"
    )
    bf_cf = BetfairBspSource(http_cf)  # type: ignore[arg-type]
    with caplog.at_level(logging.INFO, logger="pipeline.src.sources.betfair_bsp"):
        assert bf_cf.fetch_daily_bsp("2027-01-01") == {}
        assert bf_cf.fetch_daily_bsp("2026-12-31") == {}
    assert len(http_cf.calls) == 1
    assert bf_cf.cdn_blocked is True
    assert bf_cf.skipped_after_403 == 7


def test_betfair_bsp_200_csv_parsing_regression():
    """Normal 200 OK Win + Place CSV responses still parse and union DDMMYYYY / DDMMYYYY+1 cleanly."""
    win_csv = (
        "event_id,menu_hint,event_name,event_dt,selection_id,selection_name,win_lose,bsp,ppwap\n"
        "101,AUS / Flem 31st Dec,R1 1200m,31-12-2026 02:00,11,1. Golden Arrow,1,4.60,4.50\n"
        "102,AUS / Flem 1st Jan,R1 1200m,01-01-2027 02:00,12,2. Wrong Day Horse,0,9.00,8.80\n"
    )
    place_csv = (
        "event_id,menu_hint,event_name,event_dt,selection_id,selection_name,win_lose,bsp,ppwap\n"
        "101,AUS / Flem 31st Dec,R1 1200m,31-12-2026 02:00,11,1. Golden Arrow,1,1.85,1.80\n"
    )

    def _serve(url: str, allow_404: bool = False):
        if "dwbfpricesauswin31122026.csv" in url:
            return win_csv
        if "dwbfpricesausplace31122026.csv" in url:
            return place_csv
        return None

    http = _StubHttp(_serve)
    bf = BetfairBspSource(http)  # type: ignore[arg-type]
    lookup = bf.fetch_daily_bsp("2026-12-31")

    assert bf.cdn_blocked is False
    assert bf.skipped_after_403 == 0
    assert len(http.calls) == 4
    assert "goldenarrow" in lookup
    assert "wrongdayhorse" not in lookup
    assert lookup["goldenarrow"]["win_bsp"] == 4.6
    assert lookup["goldenarrow"]["place_bsp"] == 1.85
    assert lookup["goldenarrow"]["win_lose"] == 1


def test_post_race_settle_preserves_existing_bsp_and_normal_payouts_when_403_blocked(tmp_path, monkeypatch):
    """When Betfair returns 403, settlement still updates final_sp/dividends and preserves existing valid BSP."""
    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))

    # Pre-seed an already-settled race that ALREADY has valid BSP synced (e.g. from local AU-IP backfill),
    # but is missing a winning Exacta dividend so post_race_settle re-fetches Ladbrokes & re-settles within 48h.
    race_doc: Dict[str, Any] = {
        "race_id": "flem-r1",
        "date": "2026-12-31",
        "meeting_slug": "flemington",
        "meeting_name": "Flemington",
        "state": "VIC",
        "tier": "Metro",
        "race_number": 1,
        "name": "Flemington R1",
        "status": "Settled",
        "advertised_start": "2026-12-31T02:00:00Z",
        "settled_at": "2099-01-01T00:00:00Z",  # within 48h
        "pre_jump_analyzed": True,
        "baseline_analyzed": True,
        "settled": True,
        "betfair_bsp_by_runner": {"1": 4.60, "2": 6.20},
        "betfair_place_bsp_by_runner": {"1": 1.85, "2": 2.30},
        "scored_runners": [
            {
                "runner_number": 1,
                "name": "Golden Arrow",
                "composite_score": 70.0,
                "opening_win": 4.5,
                "live_win": 4.2,
                "rated_price": 3.5,
                "probabilities": {"win": 0.2857, "top2": 0.5, "top3": 0.65, "top4": 0.75, "top10": 1.0},
            },
            {
                "runner_number": 2,
                "name": "Silver Dash",
                "composite_score": 64.0,
                "opening_win": 6.0,
                "live_win": 5.8,
                "rated_price": 5.5,
                "probabilities": {"win": 0.1818, "top2": 0.36, "top3": 0.5, "top4": 0.62, "top10": 1.0},
            },
        ],
        "win_selection": {
            "runner_number": 1,
            "name": "Golden Arrow",
            "live_price": 4.2,
            "opening_price": 4.5,
            "rated_price": 3.5,
            "is_value_overlay": True,
            "skipped": False,
        },
        "exotics": {
            "exacta": {
                "skipped": False,
                "display": "1 / 2",
                "unit_stake": 10.0,
                "legs": [[1], [2]],
                "selections": [1, 2],
            }
        },
        "results": [
            {"position": 1, "runner_number": 1, "name": "Golden Arrow", "margin_length": 0.0},
            {"position": 2, "runner_number": 2, "name": "Silver Dash", "margin_length": 1.0},
        ],
        "dividends": {"best_tote_win": {"1": 4.40}, "exacta": 0.0},
        "settlement": {
            "settlement_id": "flem-r1",
            "bsp_reconciled": True,
            "win_all": {
                "runner_number": 1,
                "runner_name": "Golden Arrow",
                "won": True,
                "betfair_bsp": 4.60,
                "bsp_profit": 36.0,
            },
            "exacta": {"won": True, "dividend": 0.0, "return": 0.0},
        },
    }
    store.set_doc("races", "flem-r1", race_doc, merge=False)

    class _FakeLadbrokes:
        def __init__(self, http):
            pass

        def fetch_race_event(self, race_id: str) -> Dict[str, Any]:
            return {
                "status": "Final",
                "track_condition": "Good 4",
                "results": race_doc["results"],
                "dividends": {"best_tote_win": {"1": 4.40}, "exacta": 19.50},
                "runners": [
                    {"runner_number": 1, "name": "Golden Arrow", "is_scratched": False, "live_win": 4.10, "flucs": [4.5, 4.2, 4.1]},
                    {"runner_number": 2, "name": "Silver Dash", "is_scratched": False, "live_win": 5.50, "flucs": [6.0, 5.8, 5.5]},
                ],
            }

    def _raise_403(url: str, allow_404: bool = False):
        resp = requests.Response()
        resp.status_code = 403
        resp.url = url
        raise requests.HTTPError(f"403 Client Error: Forbidden for url: {url}", response=resp)

    monkeypatch.setattr(post_race_settle, "LadbrokesSource", _FakeLadbrokes)
    http = _StubHttp(_raise_403)
    shared_bf = BetfairBspSource(http)  # type: ignore[arg-type]

    summary1 = post_race_settle.run_settlement_for_date("2026-12-31", store=store, http=http, betfair=shared_bf)  # type: ignore[arg-type]
    summary2 = post_race_settle.run_settlement_for_date("2026-12-30", store=store, http=http, betfair=shared_bf)  # type: ignore[arg-type]

    assert len(http.calls) == 1
    assert summary1["bsp_cdn_blocked"] is True
    assert summary1["bsp_skipped_after_403"] == 3
    assert summary2["bsp_cdn_blocked"] is True

    saved_race = store.get_doc("races", "flem-r1")
    saved_settle = store.get_doc("settlements", "flem-r1")
    assert saved_race is not None and saved_settle is not None
    # Normal settlement fields updated cleanly
    assert saved_race["final_sp_by_runner"] == {"1": 4.1, "2": 5.5}
    assert saved_settle["exacta"]["dividend"] == 19.5
    assert saved_settle["exacta"]["return"] == 195.0
    # Existing BSP values 100% preserved despite 403!
    assert saved_race["betfair_bsp_by_runner"] == {"1": 4.6, "2": 6.2}
    assert saved_settle["bsp_reconciled"] is True
    assert saved_settle["win_all"]["betfair_bsp"] == 4.6
    assert saved_settle["win_all"]["bsp_profit"] == 36.0
    assert saved_settle["win_overlay"]["betfair_bsp"] == 4.6


def test_betfair_bsp_edge_cases_march_date_url_horse_named_just_a_moment_and_partial_merge():
    """
    Edge-case guards:
    (a) HTTP 500 on March URL containing '04032027' must NOT falsely trip cdn_blocked.
    (b) Valid 200 OK CSV with a horse named 'Just A Moment' must parse cleanly without tripping cdn_blocked.
    (c) Partial Win-only fresh refresh (place_bsp=None) preserves an existing stored place_bsp.
    """
    # (a) HTTP 500 on 04032027 URL
    def _raise_500_march(url: str, allow_404: bool = False):
        resp = requests.Response()
        resp.status_code = 500
        resp.url = url
        raise requests.HTTPError(f"500 Server Error: Internal Server Error for url: {url}", response=resp)

    http_500 = _StubHttp(_raise_500_march)
    bf_500 = BetfairBspSource(http_500)  # type: ignore[arg-type]
    assert bf_500.fetch_daily_bsp("2027-03-04") == {}
    assert bf_500.cdn_blocked is False
    assert bf_500.skipped_after_403 == 0
    assert len(http_500.calls) == 4
    assert any("dwbfpricesauswin04032027.csv" in u for u in http_500.calls)

    # (b) Horse literally named "Just A Moment" in row 1 of valid CSV
    just_a_moment_csv = (
        "event_id,menu_hint,event_name,event_dt,selection_id,selection_name,win_lose,bsp,ppwap\n"
        "201,AUS / Flem 4th Mar,R1 1200m,04-03-2027 02:00,11,1. Just A Moment,1,3.20,3.10\n"
    )
    http_jam = _StubHttp(
        lambda url, allow_404=False: just_a_moment_csv if "dwbfpricesauswin04032027.csv" in url else None
    )
    bf_jam = BetfairBspSource(http_jam)  # type: ignore[arg-type]
    lookup = bf_jam.fetch_daily_bsp("2027-03-04")
    assert bf_jam.cdn_blocked is False
    assert "justamoment" in lookup
    assert lookup["justamoment"]["win_bsp"] == 3.2

    # (c) Partial Win-only refresh (place_bsp=None) preserves existing place_bsp
    race_stub = {
        "scored_runners": [{"runner_number": 1, "name": "Golden Arrow"}],
        "betfair_bsp_by_runner": {"1": 4.60},
        "betfair_place_bsp_by_runner": {"1": 1.85},
    }
    fresh_win_only = {"goldenarrow": {"win_bsp": 4.65, "place_bsp": None, "win_lose": 1}}
    merged = post_race_settle._merge_existing_bsp_lookup(race_stub, None, fresh_win_only)
    assert merged["goldenarrow"]["win_bsp"] == 4.65
    assert merged["goldenarrow"]["place_bsp"] == 1.85
    assert merged["goldenarrow"]["win_lose"] == 1

