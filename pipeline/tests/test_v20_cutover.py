from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from pipeline.scripts.rescore_20270101_v20 import rescore_race_doc_v20, validate_rescore_date
from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, _build_runner_preview_fact_card
from pipeline.src.engine.pricing import (
    DEFAULT_CONVEX_LAMBDA,
    build_meeting_early_quaddie,
    build_meeting_quaddie,
    build_meeting_running_doubles,
    compute_convex_log_pool_probs,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import (
    BAYESIAN_PR_PRIOR,
    BAYESIAN_SR_PRIOR,
    NEUTRAL_SCORE,
    load_bet_visibility,
    load_factor_weights,
    load_factor_weights_v1_2,
    resolve_model_version_for_date,
    score_race_23pt,
)
from pipeline.src.engine.settlement import (
    compute_bsp_profit_net,
    compute_clv_pct,
    settle_meeting_multis,
    settle_race,
)
from pipeline.src.jobs.post_race_settle import (
    _needs_full_field_tail_refresh,
    _needs_protest_recheck,
    renormalize_late_scratched_probabilities,
    run_settlement_for_date,
)
from pipeline.src.sources.ladbrokes import LadbrokesSource
from pipeline.src.sources.racing_australia import parse_ra_class_fields, parse_ra_form_stats

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_FIXTURE_PATH = REPO_ROOT / "pipeline" / "tests" / "fixtures" / "pricing_parity_golden.json"


def _make_base_race(field_size: int = 8, date: str = "2027-01-01") -> Dict[str, Any]:
    runners = []
    for i in range(1, field_size + 1):
        runners.append(
            {
                "runner_number": i,
                "name": f"Horse {i}",
                "barrier": i,
                "is_scratched": False,
                "jockey": f"Jockey {i}",
                "trainer": f"Trainer {i}",
                "weight_carried": 57.0,
                "opening_win": 2.5 + i,
                "live_win": 2.5 + i,
                "live_place": 1.3 + i * 0.25,
                "composite_score": 66.0 - i * 3.0,
                "market_fluc": {"direction": "Steady", "fluc_pct": 0.0},
                "locked_audit_23pt": [
                    {"key": "adjusted_sectionals", "score": 6.5 - i * 0.3, "has_data": True, "populated": True},
                    {"key": "market_fluc", "score": 5.5, "has_data": True, "populated": True},
                ],
            }
        )
    return {
        "race_id": f"{date}_flem_r1",
        "date": date,
        "model_version": "v2.0",
        "meeting_slug": "flemington",
        "meeting_name": "Flemington",
        "state": "VIC",
        "tier": "Metro",
        "race_number": 1,
        "name": "Flemington Sprint",
        "distance": 1200,
        "distance_band": "Sprint",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "positions_paid": 3 if field_size >= 8 else (2 if field_size >= 5 else 1),
        "minutes_to_jump": 12.5,
        "scored_runners": runners,
    }


def test_v20_weights_proportional_ratios_visibility_and_router():
    v2 = load_factor_weights()
    v12 = load_factor_weights_v1_2()
    vis = load_bet_visibility()

    assert v2["model_version"] == "v2.0"
    assert v2["pricing_mode"] == "convex_log_pool"
    assert v2["convex_lambda"] == DEFAULT_CONVEX_LAMBDA
    assert v2["selection_rule"] == "no_vig_edge"
    assert v12["model_version"] == "v1.2"

    w2 = {f["key"]: float(f["weight"]) for f in v2["factors"]}
    w12 = {f["key"]: float(f["weight"]) for f in v12["factors"]}
    assert len(w2) == 25
    assert round(sum(w2.values()), 6) == 100.0
    assert w2["jockey_course_record"] == 0.0
    assert w12["jockey_course_record"] == 2.5

    # Every remaining active healthy factor preserves exact v1.2 relative ratio (100 / 97.5 = 1.02564, <=0.01 rounding)
    expected_scale = 100.0 / 97.5
    for k, old_w in w12.items():
        if k == "jockey_course_record" or old_w == 0.0:
            assert w2[k] == 0.0
        else:
            assert abs(w2[k] - round(old_w * expected_scale, 2)) <= 0.01

    assert vis["prominent"] == ["win", "trifecta", "first4"]
    assert set(vis["silent"]) == {"place", "each_way", "quinella", "exacta", "quaddie", "early_quaddie", "running_double"}
    assert set(vis["removed"]) == {"srm", "duet"}

    # Router preserves 2026-12-23..2026-12-31 as archived v1.2
    assert resolve_model_version_for_date("2026-11-25") == "v1.0"
    assert resolve_model_version_for_date("2026-12-22") == "v1.0"
    assert resolve_model_version_for_date("2026-12-23") == "v1.2"
    assert resolve_model_version_for_date("2026-12-31") == "v1.2"
    assert resolve_model_version_for_date("2027-01-01") == "v2.0"


def test_v20_scorer_fixes_stewards_win_guard_and_jockey_trainer_priors():
    track_meta = {"name": "Flemington", "home_straight_m": 450, "turning": "Anti-clockwise"}
    weather = {"source": "BOM", "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race = {
        "race_id": "2027-01-01_flem_r2",
        "date": "2027-01-01",
        "meeting_slug": "flemington",
        "meeting_name": "Flemington",
        "distance": 1400,
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "runners": [
            {
                "runner_number": 1,
                "name": "Shelstein Clone",
                "barrier": 3,
                "jockey": "Unknown",
                "trainer": "Chris Waller",
                "weight_carried": 57.0,
                "opening_win": 4.0,
                "live_win": 4.0,
                "last_twenty_starts": "21",
                "past_performances": [
                    {
                        "date": "2026-12-18",
                        "position": 1,
                        "finish_pos": 1,
                        "stewards_comment": "Bumped near the 400m before sprinting clear to win.",
                    }
                ],
                "jockey_stats": {},
            },
            {
                "runner_number": 2,
                "name": "Unlucky Loser",
                "barrier": 4,
                "jockey": "Average Hoop",
                "trainer": "Average Yard",
                "weight_carried": 57.0,
                "opening_win": 5.0,
                "live_win": 5.0,
                "last_twenty_starts": "54",
                "past_performances": [
                    {
                        "date": "2026-12-18",
                        "position": 5,
                        "finish_pos": 5,
                        "stewards_comment": "Badly held up and checked near the 300m.",
                    }
                ],
                # Exact prior strike rates (12% SR / 34% PR) -> MUST center cleanly at 5.0!
                "jockey_stats": {
                    "last_50_starts": {"number_of_starts": 50, "number_of_wins": 6, "number_of_seconds": 6, "number_of_thirds": 5},
                    "trainer": {"number_of_starts": 25, "number_of_wins": 3, "number_of_seconds": 2, "number_of_thirds": 3},
                },
            },
        ],
    }
    scored = score_race_23pt(race, track_meta, weather)
    by_rn = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in scored}

    # #21: Winning run with "bumped" must NOT receive excuse bump (> 5.0)
    assert by_rn[1]["stewards_comments"]["score"] == NEUTRAL_SCORE
    assert "no excuse bump" in by_rn[1]["stewards_comments"]["reason"].lower()
    # Non-winning run with "held up and checked" DOES receive excuse bump
    assert by_rn[2]["stewards_comments"]["score"] >= 7.2

    # #16: Unknown jockey + elite trainer must NOT get 7.6/10!
    assert by_rn[1]["jockey_form"]["score"] == NEUTRAL_SCORE
    assert by_rn[1]["trainer_form"]["score"] == NEUTRAL_SCORE
    assert by_rn[1]["trainer_form"]["has_data"] is False

    # #13 & #16: Exact 12% win / 34% place prior centers right at 5.0 (not 7.59 / 6.42!)
    assert abs(by_rn[2]["jockey_form"]["score"] - NEUTRAL_SCORE) <= 0.1
    assert abs(by_rn[2]["trainer_form"]["score"] - NEUTRAL_SCORE) <= 0.1


def test_convex_log_pool_no_vig_edge_selector_skip_fallback_and_flexi_guard():
    # Case 1: Runner #2 has positive no-vig edge in $1.50-$15.00 while #1 is a short favourite with negative edge
    race = _make_base_race(field_size=8)
    race["scored_runners"][0]["live_win"] = 1.80
    race["scored_runners"][0]["composite_score"] = 55.0
    race["scored_runners"][1]["live_win"] = 6.50
    race["scored_runners"][1]["composite_score"] = 78.0
    for i in range(2, 8):
        race["scored_runners"][i]["live_win"] = 12.0 + i * 2
        race["scored_runners"][i]["composite_score"] = 48.0

    priced = price_and_generate_bets(race)
    ws = priced["win_selection"]
    assert "srm_combos" not in priced
    assert ws["skipped"] is False
    assert ws["runner_number"] == 2
    assert ws["no_vig_edge_pct"] > 0.0
    assert ws["selection_rule"] == "no_vig_edge"
    # Exotic anchor order leads with No-Vig Edge #1 (#2)
    assert priced["exotics"]["exacta"]["legs"][0][0] == 2
    assert priced["exotics"]["quinella"]["flexi_pct"] >= 1.0

    # Case 2: Zero runners qualify in $1.50-$15.00 with no_vig_edge > 0 -> MUST skip cleanly (no forced bet)
    no_edge_race = _make_base_race(field_size=6)
    # Dominant $1.20 favourite (<$1.50) carries high composite so every $1.50-$15 runner has negative no-vig edge
    no_edge_race["scored_runners"][0]["live_win"] = 1.20  # below $1.50
    no_edge_race["scored_runners"][0]["composite_score"] = 96.0
    for i in range(1, 6):
        no_edge_race["scored_runners"][i]["live_win"] = 8.0 + i
        no_edge_race["scored_runners"][i]["composite_score"] = 38.0
    p_skip = price_and_generate_bets(no_edge_race)
    assert p_skip["win_selection"]["skipped"] is True
    assert p_skip["win_selection"]["skip_reason"] == "no_qualifying_overlay"
    assert p_skip["win_selection"]["unit_stake"] == 0.0

    # Flexi >= 1.0% guard via _build_single_exotic directly (1,200 combos -> 0.83% < 1.0% -> skipped)
    from pipeline.src.engine.pricing import _build_single_exotic

    wide = _build_single_exotic(
        ex_key="first4",
        label="First 4",
        legs=[[1, 2, 3, 4], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6, 7, 8]],
        combos_count=1200,
        anchor_order=[1, 2, 3, 4],
        n_active=12,
        is_short_fav=False,
        mkt_probs={i: 1.0 / 12 for i in range(1, 13)},
    )
    assert wide["skipped"] is True
    assert wide["skip_badge"] == "SKIP · MIN FLEXI"


def test_dead_heat_win_and_place_divisors_and_small_field_each_way():
    # 2-way & 3-way DH for 1st: Fixed SP / BSP / Top Fluc divide by n_tied; Tote Win stays as operator-declared!
    race = _make_base_race(field_size=8)
    race.update(price_and_generate_bets(race))
    pick_rn = race["win_selection"]["runner_number"]
    pick_name = race["win_selection"]["name"].lower().replace(" ", "")
    other_rns = [r["runner_number"] for r in race["scored_runners"] if r["runner_number"] != pick_rn]

    # 2-way DH for 1st (no Tote Win div -> settles on Fixed SP $6.00 -> $10 * 6.00 / 2 = $30.00!)
    results_dh2 = [
        {"position": 1, "runner_number": pick_rn, "name": f"Horse {pick_rn}", "barrier": 1, "margin_length": 0.0},
        {"position": 1, "runner_number": other_rns[0], "name": f"Horse {other_rns[0]}", "barrier": 2, "margin_length": 0.0},
        {"position": 3, "runner_number": other_rns[1], "name": f"Horse {other_rns[1]}", "barrier": 3, "margin_length": 1.0},
        {"position": 4, "runner_number": other_rns[2], "name": f"Horse {other_rns[2]}", "barrier": 4, "margin_length": 1.5},
    ]
    settled_fixed = settle_race(
        race,
        results=results_dh2,
        dividends={"best_tote_win": {}, "best_tote_place": {}},
        bsp_lookup={pick_name: {"win_bsp": 6.4, "place_bsp": 2.2}},
        final_sp_by_runner={str(pick_rn): 6.0},
        final_place_sp_by_runner={str(pick_rn): 2.0},
    )
    wa = settled_fixed["win_all"]
    assert wa["won"] is True and wa["is_dead_heat"] is True and wa["dead_heat_count"] == 2
    assert wa["return"] == 30.0  # $10 * $6.00 / 2
    assert wa["profit"] == 20.0
    assert wa["bsp_return"] == 32.0  # $10 * $6.40 / 2
    assert wa["minutes_to_jump"] == 12.5
    assert wa["clv_sp_pct"] == compute_clv_pct(wa["live_price"], 6.0)

    # When Fixed SP is absent and Tote Win div ($3.10 already divided by tote) is declared,
    # Tote return is NOT divided a second time, while BSP IS still divided by 2!
    settled_tote = settle_race(
        race,
        results=results_dh2,
        dividends={"best_tote_win": {str(pick_rn): 3.10}, "best_tote_place": {str(pick_rn): 1.60}},
        bsp_lookup={pick_name: {"win_bsp": 6.4, "place_bsp": 2.2}},
        final_sp_by_runner={},
    )
    assert settled_tote["win_all"]["return"] == 31.0  # $10 * $3.10 as declared
    assert settled_tote["win_all"]["bsp_return"] == 32.0  # BSP still divided by 2
    # Each-Way ($5W + $5P = $10): $5*3.10 + $5*1.60 = $23.50 (+13.50)
    ew = settled_tote["each_way"]
    assert ew["stake"] == 10.0 and ew["win_stake"] == 5.0 and ew["place_stake"] == 5.0
    assert ew["return"] == 23.5 and ew["profit"] == 13.5

    # Place DH for final slot (2-way DH for 3rd in 8-runner race -> 1 remaining slot / 2 tied = 0.5x on fixed place SP $2.40)
    results_dh3 = [
        {"position": 1, "runner_number": other_rns[0], "name": "W", "barrier": 1, "margin_length": 0.0},
        {"position": 2, "runner_number": other_rns[1], "name": "S", "barrier": 2, "margin_length": 0.5},
        {"position": 3, "runner_number": pick_rn, "name": f"Horse {pick_rn}", "barrier": 3, "margin_length": 1.0},
        {"position": 3, "runner_number": other_rns[2], "name": "T2", "barrier": 4, "margin_length": 1.0},
    ]
    settled_pl_dh = settle_race(
        race,
        results=results_dh3,
        dividends={"best_tote_win": {}, "best_tote_place": {}},
        bsp_lookup={pick_name: {"win_bsp": 5.0, "place_bsp": 2.6}},
        final_place_sp_by_runner={str(pick_rn): 2.4},
    )
    pl = settled_pl_dh["place_all"]
    assert pl["won"] is True and pl["is_dead_heat"] is True and pl["dead_heat_multiplier"] == 0.5
    assert pl["return"] == 12.0  # $10 * $2.40 * 0.5
    assert pl["bsp_return"] == 13.0  # $10 * $2.60 * 0.5

    # Small-field rules: <= 4 active runners -> NO Place / Each-Way; 5-7 runners -> 2 places paid
    small4 = _make_base_race(field_size=4)
    small4.update(price_and_generate_bets(small4))
    s4 = settle_race(
        small4,
        results=[{"position": i, "runner_number": i, "name": f"Horse {i}", "barrier": i, "margin_length": i * 0.5} for i in range(1, 5)],
        dividends={"best_tote_win": {"1": 3.0}, "best_tote_place": {"1": 1.5, "2": 2.0}},
    )
    assert s4["place_all"] is None and s4["each_way"] is None

    small6 = _make_base_race(field_size=6)
    small6.update(price_and_generate_bets(small6))
    p6_rn = small6["win_selection"]["runner_number"]
    rem6 = [r["runner_number"] for r in small6["scored_runners"] if r["runner_number"] != p6_rn]
    # Finish 3rd in a 6-runner field -> MUST NOT place (only 2 places paid!)
    s6 = settle_race(
        small6,
        results=[
            {"position": 1, "runner_number": rem6[0], "name": "A", "barrier": 1, "margin_length": 0.0},
            {"position": 2, "runner_number": rem6[1], "name": "B", "barrier": 2, "margin_length": 0.5},
            {"position": 3, "runner_number": p6_rn, "name": "C", "barrier": 3, "margin_length": 1.0},
        ],
        dividends={"best_tote_win": {str(rem6[0]): 3.0}, "best_tote_place": {str(p6_rn): 1.9}},
    )
    assert s6["place_all"]["places_paid"] == 2
    assert s6["place_all"]["won"] is False and s6["place_all"]["return"] == 0.0


def test_quinella_dh_summing_and_meeting_multis_single_doc():
    # 1) Quinella DH for 2nd (Pinjarra R3 style: 1st #4, 2nd= #2 & #6 -> 2-4 $4.80 + 4-6 $7.90 summed!)
    divs = LadbrokesSource._parse_dividends(
        [
            {"product_name": "Quinella", "dividend": 4.80, "positions": [{"position": 1, "runner_number": 4}, {"position": 2, "runner_number": 2}]},
            {"product_name": "Quinella", "dividend": 7.90, "positions": [{"position": 1, "runner_number": 4}, {"position": 2, "runner_number": 6}]},
            {"product_name": "Early Quaddie", "dividend": 250.0, "positions": [1, 2, 3, 4]},
            {"product_name": "Quaddie", "dividend": 400.0, "positions": [2, 1, 3, 5]},
            {"product_name": "Running Double", "dividend": 22.5, "positions": [1, 2]},
        ]
    )
    assert divs["quinella_by_combo"] == {"2-4": 4.8, "4-6": 7.9}
    assert divs["early_quaddie"] == 250.0 and divs["early_quaddie_by_combo"] == {"1-2-3-4": 250.0}
    assert divs["quaddie"] == 400.0 and divs["quaddie_by_combo"] == {"2-1-3-5": 400.0}
    assert divs["running_double"] == 22.5 and divs["running_double_by_combo"] == {"1-2": 22.5}

    race = _make_base_race(field_size=8)
    race["exotics"] = {
        "quinella": {
            "type": "Quinella",
            "legs": [[2, 4, 6]],  # 3 unordered pairs -> $10/3 flexi
            "combinations": 3,
            "flexi_pct": 333.33,
            "unit_stake": 10.0,
            "display": "Box 2,4,6",
            "structure": "Boxed",
            "skipped": False,
        }
    }
    res_pinj = [
        {"position": 1, "runner_number": 4, "name": "H4", "barrier": 4, "margin_length": 0.0},
        {"position": 2, "runner_number": 2, "name": "H2", "barrier": 2, "margin_length": 0.4},
        {"position": 2, "runner_number": 6, "name": "H6", "barrier": 6, "margin_length": 0.4},
        {"position": 4, "runner_number": 1, "name": "H1", "barrier": 1, "margin_length": 1.2},
    ]
    settled = settle_race(race, res_pinj, divs)
    q = settled["quinella"]
    assert q["won"] is True
    assert len(q["matched_combos"]) == 2
    assert q["return"] == round((4.80 + 7.90) * (10.0 / 3.0), 2)  # $42.33

    # 2) Meeting Multis packed into ONE single doc (Quaddie + Early Quaddie + Running Doubles)
    meeting_races = []
    for rnum in range(1, 9):
        mr = _make_base_race(field_size=7)
        mr["race_id"] = f"2027-01-01_flem_r{rnum}"
        mr["race_number"] = rnum
        mr["name"] = f"Race {rnum}"
        mr.update(price_and_generate_bets(mr))
        top_rn = mr["top_10"][0]["runner_number"]
        mr["results"] = [{"position": 1, "runner_number": top_rn, "name": f"H{top_rn}", "barrier": 1, "margin_length": 0.0}]
        mr["dividends"] = {
            "early_quaddie": 120.0 if rnum == 4 else None,
            "quaddie": 360.0 if rnum == 8 else None,
            "running_double": 18.0 if rnum >= 2 else None,
        }
        mr["pre_jump_analyzed"] = True
        meeting_races.append(mr)

    meeting = {
        "date": "2027-01-01",
        "meeting_slug": "flemington",
        "display_name": "Flemington",
        "state": "VIC",
        "tier": "Metro",
        "model_version": "v2.0",
        "quaddie_races": [5, 6, 7, 8],
        "early_quaddie_races": [1, 2, 3, 4],
    }
    meeting["quaddie_ticket"] = build_meeting_quaddie(meeting, meeting_races)
    meeting["early_quaddie_ticket"] = build_meeting_early_quaddie(meeting, meeting_races)
    meeting["running_double_tickets"] = build_meeting_running_doubles(meeting, meeting_races)

    # Without official early_quaddie_races, build_meeting_early_quaddie MUST return None (never guess R1-R4!)
    assert build_meeting_early_quaddie({**meeting, "early_quaddie_races": []}, meeting_races) is None

    multis_doc = settle_meeting_multis(meeting, meeting_races)
    assert multis_doc is not None
    assert multis_doc["kind"] == "meeting_multis"
    assert multis_doc["settlement_id"] == "quaddie_2027-01-01_flemington"
    assert multis_doc["quaddie"]["won"] is True
    assert multis_doc["early_quaddie"]["won"] is True
    assert len(multis_doc["running_doubles"]) == 7
    assert all(rd["won"] is True for rd in multis_doc["running_doubles"])


def test_protest_gate_full_field_refresh_and_top10_late_scratch_sync():
    now_utc = datetime.now(timezone.utc)
    recent_iso = (now_utc - timedelta(minutes=25)).isoformat()

    # 1) Full-field refresh triggers when len(results) < active_runners_count (< 2 attempts, within 2h)
    r_pinj = _make_base_race(field_size=8)
    r_pinj["settled_at"] = recent_iso
    r_pinj["results"] = [{"position": i, "runner_number": i, "name": f"H{i}", "barrier": i, "margin_length": i * 0.5} for i in range(1, 5)]
    assert _needs_full_field_tail_refresh(r_pinj, now_utc) is True
    r_pinj["full_field_refresh_attempts"] = 2
    assert _needs_full_field_tail_refresh(r_pinj, now_utc) is False

    # 2) Protest re-check triggers within 2h while protest_lodged=True and protest_upheld=False
    r_prot = _make_base_race(field_size=8)
    r_prot["settled_at"] = recent_iso
    r_prot["protest_lodged"] = True
    r_prot["protest_upheld"] = False
    assert _needs_protest_recheck(r_prot, now_utc) is True

    # 3) Protest gate blocks settling on "Closed" status AND preserves pre-jump fields on settlement
    race = _make_base_race(field_size=6)
    race["pre_jump_analyzed"] = True
    race["advertised_start"] = (now_utc - timedelta(minutes=15)).isoformat()
    race.update(price_and_generate_bets(race))
    orig_live_win = race["scored_runners"][0]["live_win"]
    orig_locked_audit = copy.deepcopy(race["scored_runners"][0]["locked_audit_23pt"])

    mock_store = MagicMock()
    mock_store.query_by_field.return_value = [race]
    mock_store.get_doc.return_value = None
    mock_http = MagicMock()
    mock_http.get_json.return_value = {
        "data": {
            "race": {
                "race_number": 1,
                "status": "Closed",  # MUST NOT settle yet!
                "protest_lodged": True,
                "protest_summary": "2nd v 1st lodged",
            },
            "runners": [],
            "results": [{"position": 1, "runner_number": 1, "name": "Horse 1", "barrier": 1, "margin_length": 0.0}],
            "dividends": [],
        }
    }
    mock_bf = MagicMock()
    mock_bf.fetch_daily_bsp.return_value = {}
    mock_bf.cdn_blocked = False
    mock_bf.skipped_after_403 = 0

    summary = run_settlement_for_date("2027-01-01", store=mock_store, http=mock_http, betfair=mock_bf)
    assert summary["settled_updates"] == 0
    # Verify frozen pre-jump fields untouched
    assert race["scored_runners"][0]["live_win"] == orig_live_win
    assert race["scored_runners"][0]["locked_audit_23pt"] == orig_locked_audit


def test_gemini_zero_margin_unknown_jockey_and_ra_stpl_jumps_record():
    # 1) Gemini fact card replaces raw margin_l < 0.05 with "nose"/"won by a nose" and rejects literal "0.0L"
    card_win = _build_runner_preview_fact_card(
        {
            "runner_number": 2,
            "name": "Nose Winner",
            "sex": "G",
            "recent_history": [{"type": "race", "finish_pos": 1, "margin_l": 0.02, "track": "Pinjarra"}],
        },
        pick_rank=1,
    )
    assert "margin_l" not in card_win["last_start"]
    assert card_win["last_start"]["margin_text"] == "won by a nose"

    reasons = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(
        "#1 Alpha ran within 0.0L last time out and shapes well. #2 Beta improves sharply.",
        [{"runner_number": 1, "name": "Alpha", "sex": "G"}, {"runner_number": 2, "name": "Beta", "sex": "M"}],
    )
    assert "zero_margin_l_literal" in reasons

    # Unknown jockey sanitized to "TBC" in meeting prompt
    analyzer = GeminiBatchAnalyzer(api_key="dummy")
    prompt = analyzer._build_meeting_prompt(
        "Flemington",
        {},
        {},
        [
            {
                "race_id": "r1",
                "race_number": 1,
                "name": "R1",
                "distance": 1200,
                "track_condition": "Good4",
                "rail_position": "True",
                "scored_runners": [
                    {
                        "runner_number": 3,
                        "name": "Shelstein",
                        "barrier": 2,
                        "jockey": "Unknown",
                        "trainer": "Chris Waller",
                        "weight_carried": 57.0,
                        "audit_23pt": [],
                    }
                ],
            }
        ],
    )
    assert '"jockey": "TBC"' in prompt
    assert '"jockey": "Unknown"' not in prompt

    # 2) RA STPL class token & jumps_record extraction (never fabricated when absent)
    stpl_info = parse_ra_class_fields("3200m STEEPLECHASE")
    assert stpl_info["class_code"] == "STPL"
    stats_with_jumps = parse_ra_form_stats("Record: 18: 4-3-2 Track: 3: 1-0-1 Jumps: 5: 2-1-0 1st Up: 4: 1-1-0")
    assert stats_with_jumps["jumps_record"] == "5:2-1-0"
    stats_flat_only = parse_ra_form_stats("Record: 10: 2-1-1 Good: 6: 1-1-0 1st Up: 3: 1-0-0")
    assert "jumps_record" not in stats_flat_only


def test_rescore_20270101_date_guard_and_flipped_pick_sp_bsp_rematch():
    # 1) Hard date guard rejects 2026-12-31 (and any non-2027-01-01 date)
    with pytest.raises(AssertionError, match="2027-01-01"):
        validate_rescore_date("2026-12-31")
    with pytest.raises(AssertionError, match="2027-01-01"):
        validate_rescore_date("2026-12-23")
    assert validate_rescore_date("2027-01-01") == "2027-01-01"

    # 2) Flipped-pick SP & BSP re-match strictly from per-runner maps (never inherits old v1.2 runner's SP/BSP!)
    race = _make_base_race(field_size=7, date="2027-01-01")
    race["model_version"] = "v1.2"
    race["settled"] = True
    race["status"] = "Settled"
    # Setup: #1 was old v1.2 favourite pick ($1.90, SP $2.00, BSP $2.10), while #2 is v2.0 No-Vig Edge #1 ($8.00, SP $5.50, BSP $6.80)
    race["scored_runners"][0]["live_win"] = 1.90
    race["scored_runners"][0]["composite_score"] = 54.0
    race["scored_runners"][0]["locked_audit_23pt"] = [{"key": "adjusted_sectionals", "score": 5.4, "has_data": True, "populated": True}]
    race["scored_runners"][1]["live_win"] = 8.00
    race["scored_runners"][1]["composite_score"] = 88.0
    race["scored_runners"][1]["locked_audit_23pt"] = [{"key": "adjusted_sectionals", "score": 9.5, "has_data": True, "populated": True}]
    for i in range(2, 7):
        race["scored_runners"][i]["live_win"] = 9.0 + i
        race["scored_runners"][i]["composite_score"] = 35.0
        race["scored_runners"][i]["locked_audit_23pt"] = [{"key": "adjusted_sectionals", "score": 2.5, "has_data": True, "populated": True}]
    race["win_selection"] = {"runner_number": 1, "name": "Horse 1", "live_price": 1.90, "skipped": False}
    race["settlement"] = {
        "win_all": {"runner_number": 1, "runner_name": "Horse 1", "tote_sp": 2.00, "betfair_bsp": 2.10, "actual_odds_override": 2.25}
    }
    race["final_sp_by_runner"] = {"1": 2.00, "2": 5.50}
    race["betfair_bsp_by_runner"] = {"1": 2.10, "2": 6.80}
    race["final_place_sp_by_runner"] = {"1": 1.25, "2": 2.15}
    race["betfair_place_bsp_by_runner"] = {"1": 1.30, "2": 2.35}
    race["results"] = [
        {"position": 1, "runner_number": 2, "name": "Horse 2", "barrier": 2, "margin_length": 0.0},
        {"position": 2, "runner_number": 1, "name": "Horse 1", "barrier": 1, "margin_length": 0.8},
    ]
    race["dividends"] = {"best_tote_win": {"2": 5.80}, "best_tote_place": {"2": 2.10, "1": 1.20}}
    race["race_preview"] = "#1 Horse 1 is sharp. #3 Horse 3 runs on. #4 Horse 4 next. #5 Horse 5 last."

    patch_doc, sett_doc, diff = rescore_race_doc_v20(race)
    assert diff["pick_flipped"] is True
    assert diff["old_pick"] == 1 and diff["new_pick"] == 2
    assert patch_doc["model_version"] == "v2.0"
    assert patch_doc["race_preview"] is None  # stale v1.2 preview cleared cleanly!
    assert sett_doc is not None
    assert sett_doc["win_all"]["runner_number"] == 2
    assert sett_doc["win_all"]["tote_sp"] == 5.50       # Horse 2 SP (NOT Horse 1's $2.00!)
    assert sett_doc["win_all"]["betfair_bsp"] == 6.80   # Horse 2 BSP (NOT Horse 1's $2.10!)
    assert sett_doc["win_all"]["actual_odds_override"] is None
    assert sett_doc["place_all"]["sp_place"] == 2.15
    assert sett_doc["place_all"]["betfair_place_bsp"] == 2.35


@pytest.mark.parametrize(
    "scenario",
    json.loads(GOLDEN_FIXTURE_PATH.read_text(encoding="utf-8"))["scenarios"],
    ids=lambda s: s["id"],
)
def test_v20_convex_log_pool_matches_golden_fixture(scenario: Dict[str, Any]):
    wcfg = load_factor_weights()
    active = [
        {
            "runner_number": r["runner_number"],
            "name": r["name"],
            "barrier": r["runner_number"],
            "jockey": f"J{r['runner_number']}",
            "trainer": f"T{r['runner_number']}",
            "composite_score": r["composite_score"],
            "live_win": r["live_win"],
            "opening_win": r["opening_win"],
            "is_scratched": False,
            "market_fluc": {"direction": "Steady", "fluc_pct": 0.0},
        }
        for r in scenario["input_runners"]
        if not r.get("is_scratched")
    ]
    race = {"race_id": scenario["id"], "scored_runners": active}
    priced = price_and_generate_bets(race, weights_cfg=wcfg)
    exp = scenario["v2_0_expected"]
    for act, er in zip(race["scored_runners"], exp["runners"]):
        assert act["rank"] == er["rank"]
        assert act["runner_number"] == er["runner_number"]
        assert act["rated_price"] == er["rated_price"]
        assert act["no_vig_edge_pct"] == er["no_vig_edge_pct"]
        for k in ("win", "top2", "top3", "top4", "top10"):
            assert abs(act["probabilities"][k] - er["probabilities"][k]) <= 1e-4
    ws = priced["win_selection"]
    assert ws["runner_number"] == exp["win_selection_runner_number"]
    assert bool(ws["skipped"]) is exp["win_selection_skipped"]
    assert ws["skip_badge"] == exp["win_selection_skip_badge"]
    assert ws["skip_reason"] == exp["win_selection_skip_reason"]
