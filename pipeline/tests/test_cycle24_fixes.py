from __future__ import annotations

from pipeline.scripts.rescore_20270101_v20 import rescore_race_doc_v20
from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.engine.pricing import (
    TAB_EXOTIC_POOL_FACTORS,
    _build_exotics,
    _build_multi_leg_ticket,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import _parse_rail_meters, load_factor_weights
from pipeline.src.engine.settlement import _compute_places_paid, settle_race
from pipeline.src.jobs.post_race_settle import (
    _merge_post_lock_scratched_runners,
    renormalize_late_scratched_probabilities,
)


def test_parse_rail_meters_true_short_circuit_and_cap():
    assert _parse_rail_meters("True") == 0.0
    assert _parse_rail_meters("True Entire") == 0.0
    assert _parse_rail_meters("True 900m to WP") == 0.0
    assert _parse_rail_meters("true 1000m-WP, +3m Remainder") == 0.0
    assert _parse_rail_meters("900m to WP") == 0.0
    assert _parse_rail_meters("+900m") == 0.0
    assert _parse_rail_meters("+6m") == 6.0
    assert _parse_rail_meters("Out 7.5m 1000m to WP") == 7.5
    assert _parse_rail_meters("Out +12m Entire") == 12.0


def test_tab_late_scratch_three_places_paid_preserved():
    # AU TAB pays 3 places when 8+ starters declared and late scratchings reduce field to 5..7
    assert _compute_places_paid({"positions_paid": 3}, active_runners_count=6) == 3
    assert _compute_places_paid({"positions_paid": 3}, active_runners_count=5) == 3
    assert _compute_places_paid({"positions_paid": 2}, active_runners_count=6) == 2
    assert _compute_places_paid({}, active_runners_count=6) == 2
    assert _compute_places_paid({"positions_paid": 3}, active_runners_count=4) == 0


def test_fixed_sp_primary_settlement_and_tote_fallback_with_pricing_mode():
    runners = [
        {"runner_number": i, "name": f"Horse {i}", "barrier": i, "jockey": "J", "trainer": "T", "composite_score": 60 - i, "live_win": 3.0 + i, "opening_win": 3.2 + i, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}}
        for i in range(1, 9)
    ]
    race = {
        "race_id": "2027-01-01_mb_r5",
        "date": "2027-01-01",
        "model_version": "v2.0",
        "meeting_slug": "murray-bridge",
        "meeting_name": "Murray Bridge",
        "state": "SA",
        "tier": "Provincial",
        "race_number": 5,
        "name": "BM64",
        "distance": 1200,
        "positions_paid": 3,
        "scored_runners": runners,
    }
    pricing = price_and_generate_bets(race)
    assert pricing["pricing_mode"] == "convex_log_pool"
    race.update(pricing)
    pick_rn = race["win_selection"]["runner_number"]
    other_rns = [r["runner_number"] for r in race["scored_runners"] if r["runner_number"] != pick_rn]

    # Fixed SP present -> primary win_all settles on Fixed SP ($4.40), preserving one_pool_win_div ($3.30)
    s_fixed = settle_race(
        race,
        results=[
            {"runner_number": pick_rn, "position": 1},
            {"runner_number": other_rns[0], "position": 2},
            {"runner_number": other_rns[1], "position": 3},
        ],
        dividends={"best_tote_win": {str(pick_rn): 3.30}},
        final_sp_by_runner={str(pick_rn): 4.40},
    )
    assert s_fixed["pricing_mode"] == "convex_log_pool"
    assert s_fixed["win_all"]["settled_odds"] == 4.40
    assert s_fixed["win_all"]["return"] == 44.0
    assert s_fixed["win_all"]["profit"] == 34.0
    assert s_fixed["win_all"]["one_pool_win_div"] == 3.30
    assert s_fixed["win_all"]["tote_sp_source"] == "fixed_sp"

    # Fixed SP absent -> cleanly falls back to One-Pool Tote ($3.30)
    s_tote = settle_race(
        race,
        results=[
            {"runner_number": pick_rn, "position": 1},
            {"runner_number": other_rns[0], "position": 2},
            {"runner_number": other_rns[1], "position": 3},
        ],
        dividends={"best_tote_win": {str(pick_rn): 3.30}},
        final_sp_by_runner={},
    )
    assert s_tote["win_all"]["settled_odds"] == 3.30
    assert s_tote["win_all"]["return"] == 33.0
    assert s_tote["win_all"]["tote_sp_source"] == "one_pool_win_div"


def test_leakage_guards_pre_jump_snapshot_and_rescore_preserves_post_lock_scratch():
    scored = [
        {"runner_number": 1, "name": "Alpha", "is_scratched": False, "probabilities": {"win": 0.40, "top2": 0.65, "top3": 0.80, "top4": 0.90, "top10": 1.0}},
        {"runner_number": 2, "name": "Beta", "is_scratched": False, "probabilities": {"win": 0.35, "top2": 0.60, "top3": 0.75, "top4": 0.88, "top10": 1.0}},
        {"runner_number": 3, "name": "Gamma", "is_scratched": False, "probabilities": {"win": 0.25, "top2": 0.50, "top3": 0.65, "top4": 0.80, "top10": 1.0}},
    ]
    renorm, did = renormalize_late_scratched_probabilities(scored, {2})
    assert did is True
    by_rn = {r["runner_number"]: r for r in renorm}
    assert by_rn[2]["pre_jump_probabilities"]["win"] == 0.35
    assert by_rn[2]["probabilities"]["win"] == 0.0
    assert by_rn[1]["pre_jump_probabilities"]["win"] == 0.40
    assert by_rn[1]["probabilities"]["win"] > 0.40

    merged_scr = _merge_post_lock_scratched_runners(
        [{"runner_number": 4, "name": "Early", "deduction_status": "unknown", "deduction_win_cents": 0}],
        [
            {"runner_number": 4, "name": "Early", "deduction_status": "applied", "deduction_win_cents": 12},
            {"runner_number": 2, "name": "Beta", "deduction_status": "applied", "deduction_win_cents": 24},
        ],
    )
    assert [x["runner_number"] for x in merged_scr] == [2, 4]
    assert merged_scr[0]["deduction_win_cents"] == 24
    assert merged_scr[1]["deduction_win_cents"] == 12

    # Rescore preserves post-lock scratched runner with locked_audit_23pt during pricing
    wcfg = load_factor_weights()
    sample_audit = [{"key": f["key"], "score": 6.0, "weight": f["weight"], "has_data": True} for f in wcfg["factors"]]
    race_doc = {
        "race_id": "2027-01-01_can_r1",
        "date": "2027-01-01",
        "model_version": "v1.2",
        "pre_jump_analyzed": True,
        "pre_jump_analyzed_at": "2027-01-01T02:00:00+00:00",
        "scratched_numbers": [2],
        "scratched_runners": [{"runner_number": 2, "name": "Beta", "scratch_time_utc": "2027-01-01T02:05:00+00:00"}],
        "scored_runners": [
            {"runner_number": 1, "name": "Alpha", "barrier": 1, "jockey": "J", "trainer": "T", "live_win": 2.2, "opening_win": 2.2, "is_scratched": False, "composite_score": 55.0, "locked_audit_23pt": sample_audit, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 2, "name": "Beta", "barrier": 2, "jockey": "J", "trainer": "T", "live_win": 4.5, "opening_win": 4.5, "is_scratched": True, "composite_score": 62.0, "locked_audit_23pt": sample_audit, "pre_jump_probabilities": {"win": 0.25, "top2": 0.5, "top3": 0.7, "top4": 0.85, "top10": 1.0}, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 3, "name": "Gamma", "barrier": 3, "jockey": "J", "trainer": "T", "live_win": 6.0, "opening_win": 6.0, "is_scratched": False, "composite_score": 52.0, "locked_audit_23pt": sample_audit, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
        ],
    }
    race_patch, _settle_doc, _diff = rescore_race_doc_v20(race_doc, weights_cfg=wcfg)
    assert race_patch["pricing_mode"] == "convex_log_pool"
    # Post-lock runner #2 was kept in pre-lock pricing and then marked scratched afterward with pre_jump_probabilities intact
    r2_out = next(r for r in race_patch["scored_runners"] if r["runner_number"] == 2)
    assert r2_out["is_scratched"] is True
    assert r2_out["pre_jump_probabilities"]["win"] > 0.0


def test_exotics_pool_factors_short_fav_and_multileg_win_selection():
    assert TAB_EXOTIC_POOL_FACTORS == {"quinella": 0.84, "exacta": 0.82, "trifecta": 0.79, "first4": 0.76}

    # Short fav sits at nums[1] ($1.80) while value pick is nums[0] ($9.00) -> is_short_fav triggers banker legs
    ex_runners = [
        {"runner_number": 6, "name": "Value", "live_win": 9.0},
        {"runner_number": 1, "name": "ShortFav", "live_win": 1.8},
        {"runner_number": 2, "name": "Third", "live_win": 6.5},
        {"runner_number": 3, "name": "Fourth", "live_win": 10.0},
        {"runner_number": 4, "name": "Fifth", "live_win": 14.0},
        {"runner_number": 5, "name": "Sixth", "live_win": 18.0},
        {"runner_number": 7, "name": "Seventh", "live_win": 21.0},
        {"runner_number": 8, "name": "Eighth", "live_win": 31.0},
    ]
    exotics = _build_exotics(ex_runners)
    assert exotics["exacta"]["legs"][0] == [6]  # Short fav banker structure triggered

    # Multi-leg anchors win_selection ranked 5th in top_10 BEFORE slicing [:3]
    top10 = [
        {"runner_number": i, "name": f"H{i}", "probabilities": {"win": 0.25 - i * 0.02}}
        for i in range(1, 7)
    ]
    meeting = {"meeting_slug": "canterbury", "display_name": "Canterbury", "date": "2027-01-01"}
    races = [
        {"race_id": f"r{rn}", "race_number": rn, "name": f"Race {rn}", "top_10": top10, "win_selection": {"runner_number": 5, "skipped": False}}
        for rn in (1, 2)
    ]
    rd = _build_multi_leg_ticket(meeting, races, [1, 2], ticket_type="Running Double", max_picks_per_leg=3)
    assert rd is not None
    assert rd["legs"][0]["runner_numbers"][0] == 5


def test_gemini_preview_allows_value_top_pick_outside_top4():
    top4 = [
        {"runner_number": 2, "name": "Fav", "sex": "G", "last_twenty_starts": "112"},
        {"runner_number": 4, "name": "Second", "sex": "M", "last_twenty_starts": "213"},
        {"runner_number": 6, "name": "Third", "sex": "G", "last_twenty_starts": "321"},
        {"runner_number": 8, "name": "Fourth", "sex": "F", "last_twenty_starts": "432"},
    ]
    val_pick = {"runner_number": 12, "name": "ValuePlay", "sex": "G", "last_twenty_starts": "421"}
    good_preview = (
        "#2 Fav arrives off consecutive wins and maps cleanly behind the speed. "
        "#4 Second brings sharp sectional figures from a cosy gate. "
        "#6 Third draws well and strips fitter second-up. "
        "#8 Fourth completes the quartet off a solid trial. "
        "At wider odds, #12 ValuePlay appeals as a lively chance on his fresh rating."
    )
    reasons = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(
        good_preview,
        top4,
        extra_allowed_runner=val_pick,
    )
    assert reasons == []
    # Without extra_allowed_runner, #12 is still rejected
    reasons_strict = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(good_preview, top4)
    assert any("extra_non_top4_numbers" in r for r in reasons_strict)
