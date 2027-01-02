"""Fast mocked unit tests for pipeline/scripts/audit_v20_e2e.py (Cycle 23 v2)."""

from __future__ import annotations

from typing import Any, Dict, List

from pipeline.scripts.audit_v20_e2e import (
    HARVILLE_GAMMA_GRID,
    MULTIDAY_LAMBDA_GRID,
    classify_historical_era,
    compare_harville_vs_discounted,
    compute_factor_distributions,
    compute_harville_dividend_calibration,
    compute_multiday_devig_ev_matrix,
    compute_multiday_lambda_sweep,
    compute_power_stats,
    compute_residual_alpha_and_clv_diagnostics,
    compute_v21_shadow_comparison,
    devig_additive,
    devig_power,
    devig_proportional,
    devig_shin,
    fit_logistic_offset_irls,
    is_runner_mentioned_in_preview,
    paired_bootstrap_ci,
    run_e2e_audit_from_docs,
    score_v21_damped_pace,
    score_v21_prob_delta_fluc,
)


def test_four_way_devig_sum_to_one_and_flb_ordering() -> None:
    # Realistic AU overround (~125%): fav $2.00, $3.60, $5.50, $9.00, $15.00, $26.00, $51.00
    odds = [2.0, 3.6, 5.5, 9.0, 15.0, 26.0, 51.0]
    p_prop = devig_proportional(odds)
    p_add = devig_additive(odds)
    p_pow, k = devig_power(odds)
    p_shin, z = devig_shin(odds)

    for probs in (p_prop, p_add, p_pow, p_shin):
        assert abs(sum(probs) - 1.0) < 1e-6
        assert all(p > 0.0 for p in probs)

    assert k > 1.0
    assert 0.0 < z < 0.25
    # Shin and Power assign HIGHER prob to the favourite and LOWER prob to the $51 roughie than Proportional (FLB)
    assert p_shin[0] > p_prop[0]
    assert p_pow[0] > p_prop[0]
    assert p_shin[-1] < p_prop[-1]
    assert p_pow[-1] < p_prop[-1]


def test_harville_vs_discounted_and_power_n400() -> None:
    active = [
        {"runner_number": 1, "live_win": 2.0},
        {"runner_number": 2, "live_win": 4.0},
        {"runner_number": 3, "live_win": 6.0},
        {"runner_number": 4, "live_win": 10.0},
        {"runner_number": 5, "live_win": 15.0},
        {"runner_number": 6, "live_win": 26.0},
    ]
    cmp = compare_harville_vs_discounted(active, [1, 2, 3, 4], gamma=0.80)
    assert cmp["available"] is True
    # Discounted Harville (gamma=0.80) raises chalk Trifecta dividend vs pure Harville (favs less likely to place)
    assert cmp["tri_discounted_div_079"] > cmp["tri_harville_div_079"]
    assert cmp["f4_discounted_div_076"] > cmp["f4_harville_div_079"]

    pw = compute_power_stats(n_target=400, avg_win_odds=6.10, strike_rate=0.167)
    assert 11.0 < pw["constant_odds_se_pot_pct"] < 12.0
    assert 21.5 < pw["constant_odds_ci95_half_pct"] < 23.0
    assert 31.0 < pw["constant_odds_mde80_two_sided_pot_pct"] < 33.0


def test_classify_historical_era_boundaries() -> None:
    assert classify_historical_era("2026-12-05") == "<2026-12-06 (v1.0_only)"
    assert classify_historical_era("2026-12-06") == "2026-12-06..2026-12-21 (v1.1_era)"
    assert classify_historical_era("2026-12-22") == "2026-12-22..2026-12-31 (v1.2_archived)"
    assert classify_historical_era("2027-01-01") == ">=2027-01-01 (v2.0_live)"


def test_run_e2e_audit_from_docs_covers_all_six_blocks_with_zero_writes() -> None:
    meetings: List[Dict[str, Any]] = [
        {
            "date": "2027-01-01",
            "meeting_slug": "canterbury-park",
            "rail_position": "True (Pent: 4.90)",
            "track_condition": "Good 4",
            "meeting_bias": {"summary": "Track shift (Wet -> Dry) reset at R6; From 3 race(s): Even pace"},
        },
        {
            "date": "2027-01-01",
            "meeting_slug": "murray-bridge",
            "rail_position": "True 900m to WP",
            "track_condition": "Good 4",
            "meeting_bias": {"summary": "From 8 race(s): Even pace"},
        },
    ]

    races: List[Dict[str, Any]] = [
        {
            "race_id": "2027-01-01_murray-bridge_r2",
            "date": "2027-01-01",
            "meeting_slug": "murray-bridge",
            "race_number": 2,
            "model_version": "v2.0",
            "pre_jump_analyzed": True,
            "settled": True,
            "rail_position": "True 900m -W/P",
            "scratched_numbers": [9],
            "scratched_runners": [{"runner_number": 9, "deduction_status": "pre_market", "win_deduction_cents": 0}],
            "final_sp_by_runner": {"1": 2.4, "2": 4.2, "3": 6.5, "4": 9.0, "5": 12.0, "6": 14.0},
            "results": [{"position": 1, "runner_number": 6}],
            "win_selection": {"runner_number": 6, "name": "Outside Top4 Pick", "skipped": False},
            "race_preview": "#1 Fav leads #2 Second, #3 Crashedachevy and #4 Fourth.",
            "exotics": {
                "trifecta": {"skipped": True, "skip_reason": "low_div", "estimated_dividend": 28.5},
                "first4": {"skipped": False, "legs": [[6, 1], [6, 1, 2, 3], [6, 1, 2, 3, 4], [6, 1, 2, 3, 4]], "estimated_dividend": 112.0},
            },
            "scored_runners": [
                {
                    "runner_number": 1,
                    "name": "Fav",
                    "live_win": 2.3,
                    "composite_score": 61.0,
                    "probabilities": {"win": 0.36},
                    "colour": "Bay",
                    "form_stats": {"career": "5: 2-1-0"},
                    "recent_history": [{"date": "2026-12-15"}],
                    "locked_audit_23pt": [
                        {"key": "jockey_form", "weight": 2.05, "score": 8.1, "reason": "test"},
                        {"key": "trainer_form", "weight": 5.28, "score": 6.2, "reason": "combo"},
                    ],
                },
                {"runner_number": 2, "name": "Second", "live_win": 4.0, "composite_score": 57.0, "probabilities": {"win": 0.22}, "locked_audit_23pt": []},
                {
                    "runner_number": 3,
                    "name": "Crashedachevy",
                    "live_win": 6.5,
                    "composite_score": 60.0,
                    "probabilities": {"win": 0.14},
                    "locked_audit_23pt": [{"key": "recent_trials", "weight": 4.69, "score": 8.4, "reason": "Won trial"}],
                },
                {"runner_number": 4, "name": "Fourth", "live_win": 9.0, "composite_score": 54.0, "probabilities": {"win": 0.10}, "locked_audit_23pt": []},
                {"runner_number": 5, "name": "Fifth", "live_win": 12.0, "composite_score": 53.0, "probabilities": {"win": 0.09}, "locked_audit_23pt": []},
                {"runner_number": 6, "name": "Outside Top4 Pick", "live_win": 14.0, "composite_score": 65.0, "probabilities": {"win": 0.09}, "locked_audit_23pt": []},
            ],
        },
        {
            "race_id": "2027-01-01_canterbury-park_r8",
            "date": "2027-01-01",
            "meeting_slug": "canterbury-park",
            "race_number": 8,
            "model_version": "v2.0",
            "baseline_analyzed": True,
            "pre_jump_analyzed": False,
            "settled": True,
            "rail_position": "True (Pent: 5.32)",
            "meeting_bias": {"summary": "Track shift (Wet -> Dry) reset at R6; From 1 race(s): Even pace"},
            "final_sp_by_runner": {"1": 1.35, "2": 5.0},
            "results": [{"position": 1, "runner_number": 2}],
            "win_selection": {"runner_number": 2, "name": "Value Runner", "skipped": False},
            "exotics": {"trifecta": {"skipped": False}, "first4": {"skipped": False}},
            "scored_runners": [
                {"runner_number": 1, "name": "OddsOn", "live_win": 1.35, "composite_score": 68.0, "probabilities": {"win": 0.65}, "locked_audit_23pt": []},
                {"runner_number": 2, "name": "Value Runner", "live_win": 5.0, "composite_score": 62.0, "probabilities": {"win": 0.22}, "locked_audit_23pt": []},
            ],
        },
    ]

    settlements: List[Dict[str, Any]] = [
        {
            "settlement_id": "2027-01-01_murray-bridge_r2",
            "race_id": "2027-01-01_murray-bridge_r2",
            "kind": "race",
            "date": "2027-01-01",
            "meeting_slug": "murray-bridge",
            "race_number": 2,
            "model_version": "v2.0",
            "top_runner_factor_populated": {"adjusted_sectionals": False, "speedmap_pace": True},
            "win_all": {"runner_number": 6, "stake": 10.0, "won": True, "profit": 130.0},
            "place": {"stake": 10.0, "won": True, "return": 32.0},
            "shadow_v1_0": {"win_all": {"runner_number": 1, "stake": 10.0, "won": False, "profit": -10.0}},
        },
        {
            "settlement_id": "2027-01-01_canterbury-park_r8",
            "race_id": "2027-01-01_canterbury-park_r8",
            "kind": "race",
            "date": "2027-01-01",
            "meeting_slug": "canterbury-park",
            "race_number": 8,
            "model_version": "v2.0",
            "win_all": {"runner_number": 2, "stake": 10.0, "won": True, "profit": 40.0},
            # Shadow v1.0 skipped (<$1.50) -> triggers A/B dropped race detection!
            "shadow_v1_0": {"win_all": None, "win_skipped_reason": "odds_on_below_1_50"},
        },
        {
            "settlement_id": "quaddie_2027-01-01_murray-bridge",
            "kind": "meeting_multis",
            "date": "2027-01-01",
            "meeting_slug": "murray-bridge",
            "quaddie": {"stake": 10.0, "won": False, "return": 0.0},
            "running_doubles": [{"stake": 10.0, "won": True, "return": 42.0}],
        },
    ]

    rep = run_e2e_audit_from_docs(meetings, races, settlements, v20_date="2027-01-01")
    assert rep["meta"]["firestore_writes"] == 0
    assert rep["meta"]["read_only"] is True
    assert rep["1_favourite_counts"]["v20_selections1_is_live_fav"] == 2
    assert rep["2_devig_and_ev_comparison"]["avg_shin_z"] is not None
    assert len(rep["3_lambda_sweep_exploratory_in_sample"]) == 5
    assert all(row["in_sample"] is True for row in rep["3_lambda_sweep_exploratory_in_sample"])
    assert rep["4_exotics_and_ordering"]["trifecta_status_counts"]["low_div"] == 1
    assert rep["4_exotics_and_ordering"]["first4_status_counts"]["ACTIVE"] == 2
    assert len(rep["5_root_cause_dumps"]["ab_dropped_races_23_vs_24"]) == 1
    assert rep["5_root_cause_dumps"]["ab_dropped_races_23_vs_24"][0]["race_id"] == "2027-01-01_canterbury-park_r8"
    assert len(rep["5_root_cause_dumps"]["debutant_top1_missing_form_23_vs_24"]) == 1
    assert rep["5_root_cause_dumps"]["race_pricing_mode_keys"]["MISSING"] == 2
    assert rep["5_root_cause_dumps"]["canterbury_pent_and_bias"]["meeting"]["rail_position"] == "True (Pent: 4.90)"
    assert rep["5_root_cause_dumps"]["top_pick_outside_top4"][0]["top_pick_rn"] == 6
    assert rep["5_root_cause_dumps"]["top_pick_outside_top4"][0]["mentioned_in_preview"] is False
    assert rep["5_root_cause_dumps"]["mb_r2_3_debutant_vector"]["name"] == "Crashedachevy"
    assert rep["5_root_cause_dumps"]["silent_bet_types"]["place"]["net_profit"] == 22.0
    assert rep["5_root_cause_dumps"]["silent_bet_types"]["running_double"]["net_profit"] == 32.0
    assert rep["6_leakage_power_and_eras"]["baseline_only_settled_races"] == 1
    assert ">=2027-01-01 (v2.0_live)" in rep["6_leakage_power_and_eras"]["historical_era_routing"]


def test_is_runner_mentioned_in_preview_avoids_prefix_false_positive() -> None:
    """Regression: `#1` must NOT falsely match `#11` in MB R1 when `#1 By Hand` is absent."""
    mb_r1_preview = (
        "#6 Short Fav maps well up front. #11 Second Choice brings solid recent figures, "
        "#7 Third Horse stays in play and #4 Fourth Runner completes the quartet."
    )
    assert is_runner_mentioned_in_preview(mb_r1_preview, 1, "By Hand") is False
    assert is_runner_mentioned_in_preview(mb_r1_preview, 11, "Second Choice") is True
    assert is_runner_mentioned_in_preview("#1 By Hand leads the way over #6 Short Fav.", 1, "By Hand") is True
    assert is_runner_mentioned_in_preview("By Hand brings strong trial form against #6 Short Fav.", 1, "By Hand") is True
    assert is_runner_mentioned_in_preview("", 1, "By Hand") is False


def _build_multiday_fixture() -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Two-day fixture (2026-12-26 in-sample + 2027-01-01 OOS) covering SP, One-Pool Tote, BSP, Exotics, & Factors."""
    r1 = {
        "race_id": "2026-12-26_randwick_r1",
        "date": "2026-12-26",
        "meeting_slug": "randwick",
        "race_number": 1,
        "model_version": "v1.2",
        "final_sp_by_runner": {"1": 2.2, "2": 4.0, "3": 6.0, "4": 9.0, "5": 15.0},
        "dividends": {"one_pool_win_div": 2.5, "trifecta": 48.0, "first4": 180.0},
        "results": [
            {"position": 1, "runner_number": 1},
            {"position": 2, "runner_number": 2},
            {"position": 3, "runner_number": 3},
            {"position": 4, "runner_number": 4},
        ],
        "exotics": {
            "trifecta": {"legs": [[1, 2], [1, 2, 3], [1, 2, 3, 4]], "combinations": 12, "est_anchor_div": 28.0, "skipped": False},
            "first4": {"legs": [[1, 2], [1, 2, 3], [1, 2, 3, 4], [1, 2, 3, 4, 5]], "combinations": 24, "est_anchor_div": 95.0, "skipped": False},
        },
        "scored_runners": [
            {
                "runner_number": 1, "name": "Fav Winner", "live_win": 2.4, "betfair_bsp": 2.3, "composite_score": 70.0,
                "career_starts": 5, "is_debutant": False,
                "locked_audit_23pt": [
                    {"key": "adjusted_sectionals", "score": 8.0, "has_data": True},
                    {"key": "jockey_form", "score": 7.5, "has_data": True},
                    {"key": "wind_impact", "score": 5.0, "has_data": False},
                ],
            },
            {
                "runner_number": 2, "name": "Second Place", "live_win": 4.2, "composite_score": 55.0,
                "career_starts": 4, "is_debutant": False,
                "locked_audit_23pt": [
                    {"key": "adjusted_sectionals", "score": 6.0, "has_data": True},
                    {"key": "jockey_form", "score": 5.0, "has_data": False},
                    {"key": "wind_impact", "score": 5.0, "has_data": False},
                ],
            },
            {
                "runner_number": 3, "name": "Third Place", "live_win": 6.5, "composite_score": 52.0,
                "career_starts": 0, "is_debutant": True,
                "locked_audit_23pt": [
                    {"key": "adjusted_sectionals", "score": 5.0, "has_data": False},
                    {"key": "jockey_form", "score": 6.0, "has_data": True},
                    {"key": "wind_impact", "score": 5.0, "has_data": False},
                ],
            },
            {"runner_number": 4, "name": "Fourth Place", "live_win": 9.5, "composite_score": 48.0, "career_starts": 8, "locked_audit_23pt": []},
            {"runner_number": 5, "name": "Fifth Place", "live_win": 16.0, "composite_score": 45.0, "career_starts": 6, "locked_audit_23pt": []},
        ],
    }
    r2 = {
        "race_id": "2027-01-01_murray-bridge_r1",
        "date": "2027-01-01",
        "meeting_slug": "murray-bridge",
        "race_number": 1,
        "model_version": "v2.0",
        "final_sp_by_runner": {"1": 2.3, "2": 4.5, "3": 7.0, "4": 8.5, "5": 14.0},
        "dividends": {"best_tote_win": 9.2, "trifecta": 240.0, "first4": 980.0},
        "results": [
            {"position": 1, "runner_number": 4},
            {"position": 2, "runner_number": 1},
            {"position": 3, "runner_number": 2},
            {"position": 4, "runner_number": 3},
        ],
        "exotics": {
            "trifecta": {"legs": [[4, 1], [4, 1, 2], [4, 1, 2, 3]], "combinations": 12, "est_anchor_div": 36.0, "skipped": False},
            "first4": {"legs": [[4, 1], [4, 1, 2], [4, 1, 2, 3], [4, 1, 2, 3, 5]], "combinations": 24, "est_anchor_div": 130.0, "skipped": False},
        },
        "scored_runners": [
            {"runner_number": 1, "name": "Short Fav", "live_win": 2.4, "composite_score": 52.0, "career_starts": 7, "locked_audit_23pt": []},
            {"runner_number": 2, "name": "Mid Two", "live_win": 4.6, "composite_score": 54.0, "career_starts": 3, "locked_audit_23pt": []},
            {"runner_number": 3, "name": "Mid Three", "live_win": 7.2, "composite_score": 50.0, "career_starts": 0, "is_debutant": True, "locked_audit_23pt": []},
            {
                "runner_number": 4, "name": "Longshot Value", "live_win": 9.0, "betfair_bsp": 10.0, "composite_score": 76.0,
                "career_starts": 5, "is_debutant": False,
                "locked_audit_23pt": [
                    {"key": "adjusted_sectionals", "score": 9.0, "has_data": True},
                    {"key": "jockey_form", "score": 8.0, "has_data": True},
                ],
            },
            {"runner_number": 5, "name": "Outsider", "live_win": 15.0, "composite_score": 44.0, "career_starts": 10, "locked_audit_23pt": []},
        ],
    }
    settlements = [
        {
            "settlement_id": "2026-12-26_randwick_r1",
            "race_id": "2026-12-26_randwick_r1",
            "kind": "race",
            "date": "2026-12-26",
            "meeting_slug": "randwick",
            "race_number": 1,
            "top4_order": [1, 2, 3, 4],
            "win_all": {"runner_number": 1, "one_pool_win_div": 2.5, "betfair_bsp": 2.3},
            "trifecta": {"stake": 10.0, "won": True, "dividend": 48.0, "return": 40.0},
            "first4": {"stake": 10.0, "won": True, "dividend": 180.0, "return": 75.0},
        },
        {
            "settlement_id": "2027-01-01_murray-bridge_r1",
            "race_id": "2027-01-01_murray-bridge_r1",
            "kind": "race",
            "date": "2027-01-01",
            "meeting_slug": "murray-bridge",
            "race_number": 1,
            "top4_order": [4, 1, 2, 3],
            "win_all": {"runner_number": 4, "best_tote_win": 9.2, "betfair_bsp": 10.0},
            "trifecta": {"stake": 10.0, "won": True, "dividend": 240.0, "return": 200.0},
            "first4": {"stake": 10.0, "won": True, "dividend": 980.0, "return": 408.33},
        },
    ]
    return [r1, r2], settlements


def test_multiday_devig_ev_matrix_sp_tote_clv_and_staking_variance() -> None:
    races, settlements = _build_multiday_fixture()
    mat = compute_multiday_devig_ev_matrix(races, settlements, start_date="2026-12-22", end_date="2027-01-01")
    assert mat["n_races"] == 2
    assert mat["n_days"] == 2
    for method in ("proportional", "shin", "power", "additive"):
        m = mat["methods"][method]
        assert m["all_runner_log_loss"] is not None
        assert m["all_runner_brier"] is not None
        for rk in ("nve_gt_0", "ev_gt_0pct", "ev_gt_3pct", "ev_gt_5pct"):
            assert rk in m["rules"]

    # Under proportional NVE > 0%, both winners (#1 on 12-26 & #4 on 01-01) are picked with distinct SP vs Tote payouts
    prop_nve = mat["methods"]["proportional"]["rules"]["nve_gt_0"]
    assert prop_nve["bets"] == 2
    assert prop_nve["wins"] == 2
    assert prop_nve["avg_daily_bets"] == 1.0
    assert prop_nve["fixed_sp"]["returned"] == round(22.0 + 85.0, 2)
    assert prop_nve["one_pool_tote"]["returned"] == round(25.0 + 92.0, 2)
    assert prop_nve["one_pool_tote"]["true_tote_wins_used"] == 2
    assert prop_nve["clv_sp_n"] == 2
    assert prop_nve["clv_bsp_n"] == 2
    assert prop_nve["staking_variance_sp"]["flat_10"]["bets"] == 2
    assert prop_nve["staking_variance_sp"]["equal_payout"]["bets"] == 2
    assert prop_nve["staking_variance_sp"]["kelly_025x"]["staked"] >= 0.0


def test_paired_bootstrap_ci_and_multiday_lambda_sweep() -> None:
    ci_sig = paired_bootstrap_ci([-0.05, -0.04, -0.06, -0.03, -0.05], n_boot=500, seed=7)
    assert ci_sig["significant_95"] is True
    assert ci_sig["ci95_high"] < 0.0

    ci_ns = paired_bootstrap_ci([-0.05, 0.05, -0.04, 0.04, 0.0], n_boot=500, seed=7)
    assert ci_ns["significant_95"] is False

    races, settlements = _build_multiday_fixture()
    sw = compute_multiday_lambda_sweep(
        races,
        settlements,
        start_date="2026-12-22",
        end_date="2027-01-01",
        v20_date="2027-01-01",
        n_boot=400,
    )
    assert len(sw["rows"]) == len(MULTIDAY_LAMBDA_GRID) == 8
    assert sw["in_sample_races"] == 1 and sw["in_sample_dates"] == ["2026-12-26"]
    assert sw["out_of_sample_races"] == 1 and sw["out_of_sample_dates"] == ["2027-01-01"]
    row_085 = next(r for r in sw["rows"] if abs(r["lambda"] - 0.85) < 1e-9)
    assert row_085["delta_ll_vs_085"] == 0.0
    assert row_085["significant_vs_085"] is False


def test_harville_dividend_calibration_and_gate4_sweep() -> None:
    races, settlements = _build_multiday_fixture()
    cal = compute_harville_dividend_calibration(races, settlements, start_date="2026-12-22", end_date="2027-01-01")
    for ek in ("trifecta", "first4"):
        assert len(cal[ek]["by_gamma"]) == len(HARVILLE_GAMMA_GRID) == 6
        g1 = next(x for x in cal[ek]["by_gamma"] if abs(x["gamma"] - 1.0) < 1e-9)
        assert g1["n"] == 2
        assert g1["fav_winner_n"] == 1
        assert g1["longshot_winner_n"] == 1
        assert g1["rmse_log_error"] >= 0.0
        assert len(cal[ek]["gate4_threshold_sweep"]) == 4

    # Trifecta Gate 4: R1 est_anchor_div=28.0, R2 est_anchor_div=36.0 -> $25 includes both (2), $35 includes only R2 (1)
    tri_25 = next(x for x in cal["trifecta"]["gate4_threshold_sweep"] if x["threshold"] == 25.0)
    tri_35 = next(x for x in cal["trifecta"]["gate4_threshold_sweep"] if x["threshold"] == 35.0)
    assert tri_25["bets"] == 2 and tri_25["hits"] == 2
    assert tri_35["bets"] == 1 and tri_35["hits"] == 1


def test_factor_distributions_all_25_and_debutant_vs_raced() -> None:
    races, _ = _build_multiday_fixture()
    fd = compute_factor_distributions(races, start_date="2026-12-22", end_date="2027-01-01")
    assert fd["total_active_runners"] == 10
    assert fd["factors"]["wind_impact"]["pct_eq_5_0"] == 100.0
    assert fd["factors"]["adjusted_sectionals"]["n"] == 4
    assert fd["factors"]["adjusted_sectionals"]["mean"] == 7.0
    deb = fd["debutant_vs_raced_composite"]
    assert deb["debutant_n"] == 2
    assert deb["raced_n"] == 8
    assert deb["debutant_mean"] == 51.0
    assert deb["delta_debutant_minus_raced"] == round(deb["debutant_mean"] - deb["raced_mean"], 3)


def test_fit_logistic_offset_irls_detects_orthogonal_alpha_and_handles_constant() -> None:
    # Realistic non-separable dataset (n=24) where z adds clear orthogonal signal beyond equal market offset
    ys = [
        1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0,
        1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0,
    ]
    offsets = [-0.6931] * 24  # logit(1/3)
    zs_informative = [
        1.4, -0.7, -0.7, 1.4, -0.7, -0.7, 1.4, -0.7, -0.7, 1.4, -0.7, -0.7,
        1.4, -0.7, -0.7, 1.4, -0.7, -0.7, 1.4, -0.7, -0.7, 1.4, -0.7, -0.7,
    ]
    res = fit_logistic_offset_irls(ys, offsets, zs_informative)
    assert res["beta"] is not None and res["beta"] > 0.5
    assert res["delta_ll"] is not None and res["delta_ll"] < -0.1
    assert res["z_stat"] is not None and res["z_stat"] > 2.0

    # Constant factor produces exact 0 beta & 0 delta_ll
    res_const = fit_logistic_offset_irls(ys, offsets, [0.0] * 24)
    assert res_const["beta"] == 0.0
    assert res_const["delta_ll"] == 0.0


def test_residual_alpha_ic_drift_buckets_and_zscore_sim() -> None:
    def _make_race(
        rid: str,
        rdate: str,
        winner_rn: int,
        open_1: float,
        live_1: float,
        sp_1: float,
        open_2: float,
        live_2: float,
        sp_2: float,
        fluc_score_1: float,
        fluc_score_2: float,
    ) -> Dict[str, Any]:
        return {
            "race_id": rid,
            "date": rdate,
            "meeting_slug": "test",
            "race_number": 1,
            "results": [{"position": 1, "runner_number": winner_rn}],
            "final_sp_by_runner": {"1": sp_1, "2": sp_2, "3": 10.0, "4": 26.0},
            "scored_runners": [
                {
                    "runner_number": 1,
                    "name": "Runner One",
                    "opening_win": open_1,
                    "live_win": live_1,
                    "composite_score": 68.0,
                    "is_debutant": False,
                    "career_starts": 5,
                    "locked_audit_23pt": [
                        {"key": "jockey_form", "weight": 5.0, "score": 8.0, "has_data": True},
                        {"key": "market_fluc", "weight": 9.0, "score": fluc_score_1, "has_data": True},
                    ],
                },
                {
                    "runner_number": 2,
                    "name": "Runner Two",
                    "opening_win": open_2,
                    "live_win": live_2,
                    "composite_score": 62.0,
                    "is_debutant": False,
                    "career_starts": 4,
                    "locked_audit_23pt": [
                        {"key": "jockey_form", "weight": 5.0, "score": 7.5, "has_data": True},
                        {"key": "market_fluc", "weight": 9.0, "score": fluc_score_2, "has_data": True},
                    ],
                },
                {
                    "runner_number": 3,
                    "name": "Debutant Three",
                    "opening_win": 9.0,
                    "live_win": 9.5,
                    "composite_score": 50.0,
                    "is_debutant": True,
                    "career_starts": 0,
                    "locked_audit_23pt": [
                        {"key": "jockey_form", "weight": 9.0, "score": 5.0, "has_data": False},
                        {"key": "market_fluc", "weight": 5.0, "score": 5.0, "has_data": False},
                    ],
                },
                {
                    "runner_number": 4,
                    "name": "Longshot Four",
                    "opening_win": 61.0,
                    "live_win": 26.0,
                    "composite_score": 68.0,
                    "is_debutant": False,
                    "career_starts": 10,
                    "locked_audit_23pt": [
                        {"key": "jockey_form", "weight": 9.0, "score": 7.5, "has_data": True},
                        {"key": "market_fluc", "weight": 5.0, "score": 10.0, "has_data": True},
                    ],
                },
            ],
        }

    # R1: #1 firms ($5.0 -> $3.5, +42.9%) and wins at SP $3.2 (positive CLV +9.4%)
    r1 = _make_race("r1", "2026-12-26", 1, 5.0, 3.5, 3.2, 4.0, 4.2, 4.4, 8.5, 4.8)
    # R2: #1 drifts ($2.8 -> $4.0, -30.0%) and loses at SP $4.5 (negative CLV -11.1%)
    r2 = _make_race("r2", "2026-12-27", 2, 2.8, 4.0, 4.5, 3.5, 3.6, 3.4, 2.5, 5.0)
    # R3: #1 flat ($3.6 -> $3.5, +2.9%) and loses at SP $3.5 (CLV 0.0%)
    r3 = _make_race("r3", "2027-01-01", 3, 3.6, 3.5, 3.5, 4.2, 4.1, 4.0, 5.2, 5.1)

    diag = compute_residual_alpha_and_clv_diagnostics([r1, r2, r3], [], start_date="2026-12-26", end_date="2027-01-01")
    assert diag["n_races"] == 3
    assert diag["n_runners"] == 12

    pf = diag["per_factor_residual_alpha_and_clv"]
    for key in ("jockey_form", "market_fluc", "_composite_raw", "_composite_unweighted", "_composite_within_race_z"):
        assert key in pf
        assert pf[key]["within_race_ic_residual"] is not None
        assert pf[key]["within_race_rank_ic_residual"] is not None
        assert pf[key]["pooled_corr_clv_sp"] is not None
        assert pf[key]["irls_delta_ll"] is not None

    # Market fluc inflation audit catches 3/3 >=$50 openers hitting 10/10
    mf_ge50 = diag["market_fluc_inflation_audit"]["by_opening_odds_band"]["ge_50"]
    assert mf_ge50["n"] == 3
    assert mf_ge50["score_ge_9_5_count"] == 3
    assert mf_ge50["score_ge_9_5_pct"] == 100.0

    # Drift-bucket split places R1 in firming, R2 in drifting, R3 in flat
    db = diag["nve_gt_0_drift_bucket_split"]
    assert db["firming_ge_pos15pct"]["bets"] == 1
    assert db["firming_ge_pos15pct"]["wins"] == 1
    assert db["firming_ge_pos15pct"]["pot_pct"] == 220.0
    assert db["firming_ge_pos15pct"]["avg_clv_sp_pct"] > 0.0
    assert db["drifting_le_neg15pct"]["bets"] == 1
    assert db["drifting_le_neg15pct"]["wins"] == 0
    assert db["drifting_le_neg15pct"]["avg_clv_sp_pct"] < 0.0
    assert db["flat_neg15_to_pos15pct"]["bets"] == 1
    assert db["flat_neg15_to_pos15pct"]["avg_clv_sp_pct"] == 0.0

    # Debutant-centered & within-race z-score simulation closes debutant composite gap and computes ΔLL at λ=0.85 & 0.90
    sim = diag["debutant_centered_composite_sim"]
    assert sim["n_races"] == 3
    gap = sim["debutant_gap_before_after"]
    assert gap["raw_delta_deb_minus_raced"] < -10.0
    assert abs(gap["pop_centered_delta_deb_minus_raced"]) < abs(gap["raw_delta_deb_minus_raced"])
    for lam_key in ("0.85", "0.90"):
        row = sim["by_lambda"][lam_key]
        assert row["n_runners"] == 12
        assert row["ll_current_uncentered"] > 0.0
        assert row["delta_ll_pop_centered_vs_current"] is not None
        assert row["delta_ll_within_race_z_vs_current"] is not None


def test_v21_shadow_prob_delta_fluc_and_damped_pace_helpers() -> None:
    # Longshot $61 -> $26 (+2.2pp implied) stays damped near 5.88 instead of 10.0
    s_longshot = score_v21_prob_delta_fluc(61.0, 26.0)
    assert 5.5 < s_longshot < 6.2
    # Meaningful market firming $5.0 -> $3.5 (+8.6pp) scores strongly, bounded <= 8.5
    s_firm = score_v21_prob_delta_fluc(5.0, 3.5)
    assert 8.0 < s_firm <= 8.5
    # Drifter $2.5 -> $4.0 (-15pp) drops cleanly, floored at 2.0
    s_drift = score_v21_prob_delta_fluc(2.5, 4.0)
    assert s_drift == 2.0
    # Tattersalls profit-only 20c deduction on $6.0 -> adj open $5.0; live $5.0 -> neutral 5.0
    assert score_v21_prob_delta_fluc(6.0, 5.0, [{"win_deduction": 0.20}]) == 5.0
    assert score_v21_prob_delta_fluc(0.0, 3.0) == 5.0

    # Damped pace: sole leader compresses 8.2 -> 6.0; contested pace (1 leader + 4 on-pace = 3.0 eff) penalizes leader
    sole_field = [
        {"runner_number": 1, "speedmap_label": "Leader", "barrier": 2},
        {"runner_number": 2, "speedmap_label": "Midfield", "barrier": 5},
        {"runner_number": 3, "speedmap_label": "Backmarker", "barrier": 8},
    ]
    assert score_v21_damped_pace(sole_field[0], sole_field) == 6.0
    assert score_v21_damped_pace(sole_field[2], sole_field) == 5.0

    contested_field = [
        {"runner_number": 1, "speedmap_label": "Leader", "barrier": 1},
        {"runner_number": 2, "speedmap_label": "On-Pace", "barrier": 2},
        {"runner_number": 3, "speedmap_label": "On-Pace", "barrier": 3},
        {"runner_number": 4, "speedmap_label": "Pace", "barrier": 4},
        {"runner_number": 5, "speedmap_label": "Handy", "barrier": 5},
        {"runner_number": 6, "speedmap_label": "Backmarker", "barrier": 9},
    ]
    assert score_v21_damped_pace(contested_field[0], contested_field) == 4.6
    assert score_v21_damped_pace(contested_field[1], contested_field) == 4.9
    assert score_v21_damped_pace(contested_field[5], contested_field) == 5.8


def test_v21_shadow_comparison_block9_end_to_end() -> None:
    def _race(rid: str, rdate: str, winner_rn: int, exact_div: float, tri_div: float) -> Dict[str, Any]:
        return {
            "race_id": rid,
            "date": rdate,
            "meeting_slug": "flemington",
            "meeting_name": "Flemington",
            "race_number": 1,
            "final_sp_by_runner": {"1": 2.4, "2": 4.2, "3": 6.5, "4": 31.0},
            "results": [
                {"position": 1, "runner_number": winner_rn},
                {"position": 2, "runner_number": 2 if winner_rn == 1 else 1},
                {"position": 3, "runner_number": 3},
                {"position": 4, "runner_number": 4},
            ],
            "dividends": {"exacta": exact_div, "trifecta": tri_div},
            "exotics": {
                "exacta": {"runners": [1, 2]},
                "trifecta": {"runners": [1, 2, 3, 4]},
            },
            "scored_runners": [
                {
                    "runner_number": 1,
                    "name": "Fav Runner",
                    "opening_win": 3.0,
                    "live_win": 2.5,
                    "composite_score": 66.0,
                    "speedmap_label": "Leader",
                    "barrier": 2,
                    "is_scratched": False,
                    "audit_23pt": [
                        {"key": "market_fluc", "score": 7.2, "weight": 0.10, "has_data": True},
                        {"key": "speedmap_pace", "score": 8.2, "weight": 0.08, "has_data": True},
                        {"key": "jockey_form", "score": 6.5, "weight": 0.82, "has_data": True},
                    ],
                },
                {
                    "runner_number": 2,
                    "name": "Second Pick",
                    "opening_win": 4.0,
                    "live_win": 4.0,
                    "composite_score": 62.0,
                    "speedmap_label": "On-Pace",
                    "barrier": 4,
                    "is_scratched": False,
                    "audit_23pt": [
                        {"key": "market_fluc", "score": 5.0, "weight": 0.10, "has_data": True},
                        {"key": "speedmap_pace", "score": 6.8, "weight": 0.08, "has_data": True},
                        {"key": "jockey_form", "score": 6.2, "weight": 0.82, "has_data": True},
                    ],
                },
                {
                    "runner_number": 3,
                    "name": "Closer Three",
                    "opening_win": 5.0,
                    "live_win": 6.5,
                    "composite_score": 58.0,
                    "speedmap_label": "Backmarker",
                    "barrier": 7,
                    "is_scratched": False,
                    "audit_23pt": [
                        {"key": "market_fluc", "score": 3.0, "weight": 0.10, "has_data": True},
                        {"key": "speedmap_pace", "score": 5.4, "weight": 0.08, "has_data": True},
                        {"key": "jockey_form", "score": 6.0, "weight": 0.82, "has_data": True},
                    ],
                },
                {
                    "runner_number": 4,
                    "name": "Longshot Fluc",
                    "opening_win": 61.0,
                    "live_win": 26.0,
                    "composite_score": 56.0,
                    "speedmap_label": "Midfield",
                    "barrier": 9,
                    "is_scratched": False,
                    "audit_23pt": [
                        {"key": "market_fluc", "score": 10.0, "weight": 0.10, "has_data": True},
                        {"key": "speedmap_pace", "score": 5.4, "weight": 0.08, "has_data": True},
                        {"key": "jockey_form", "score": 5.0, "weight": 0.82, "has_data": True},
                    ],
                },
            ],
        }

    races = [
        _race("r1", "2026-12-26", 1, 9.5, 42.0),
        _race("r2", "2026-12-27", 2, 11.2, 55.0),
        _race("r3", "2027-01-01", 1, 8.8, 38.0),
    ]
    shadow = compute_v21_shadow_comparison(races, [], start_date="2026-12-26", end_date="2027-01-01", n_boot=200)
    assert shadow["n_races"] == 3
    assert shadow["n_runners"] == 12
    for vk in ("v20_live_baseline", "v21_prob_delta_fluc", "v21_no_fluc", "v21_damped_pace", "v21_prob_delta_plus_damped_pace"):
        assert vk in shadow["variants"]
        assert shadow["variants"][vk]["all_runner_log_loss"] > 0.0
        assert shadow["variants"][vk]["all_runner_brier"] > 0.0
        assert "nve_gt_0" in shadow["variants"][vk]
        assert "drift_bucket_split" in shadow["variants"][vk]

    for dk in ("power_lam085", "power_lam090", "shin_lam085", "shin_lam090", "combined_power_lam090", "combined_shin_lam090"):
        assert dk in shadow["v21_devig_lambda"]
        assert shadow["v21_devig_lambda"][dk]["delta_ll_vs_v20"] is not None

    for ek in ("exacta", "trifecta"):
        rows = shadow["exotics_shadow"][ek]
        assert [row["gamma"] for row in rows] == [1.0, 0.85, 0.8]
        assert all(row["n_dividends"] == 3 for row in rows)
        assert all(row["winning_combo_log_loss"] > 0.0 for row in rows)
        assert rows[0]["delta_ll_vs_gamma100"] == 0.0

    # Wired into run_e2e_audit_from_docs as Block 9
    full_report = run_e2e_audit_from_docs([], races, [], v20_date="2027-01-01", start_date="2026-12-26", end_date="2027-01-01")
    assert "9_v21_shadow_comparison" in full_report
    assert full_report["9_v21_shadow_comparison"]["n_races"] == 3


