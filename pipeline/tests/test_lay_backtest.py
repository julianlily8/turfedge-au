import math
import pytest

from pipeline.src.engine.pricing import compute_benter_log_pool_probs
from pipeline.src.jobs.research_lay_backtest import (
    commission_for_state,
    compute_benter_probs_exact,
    compute_lay_ev,
    settle_lay_bet,
    summarize_lay_bets,
)


def test_commission_by_state():
    assert commission_for_state("NSW") == 0.10
    assert commission_for_state("ACT") == 0.10
    for st in ("VIC", "QLD", "SA", "WA", "TAS", "NT"):
        assert commission_for_state(st) == 0.08


def test_lay_ev_formula_exact():
    # O = 3.0, p = 0.25, c = 0.08 -> ((0.75 * 0.92) - (0.25 * 2.0)) / 2.0 = (0.69 - 0.50) / 2 = +0.095
    ev = compute_lay_ev(0.25, 3.0, 0.08)
    assert math.isclose(ev, 0.095, rel_tol=1e-9)

    # Fair no-vig odds O = 1/p with positive commission must have negative EV
    assert compute_lay_ev(0.25, 4.0, 0.08) < 0.0


def test_settle_lay_bet_normal_and_dead_heat():
    # Normal winning lay (runner loses): O = 5.0, L = 10 -> backer_stake = 2.50, net = 2.50 * 0.92 = 2.30
    net, won = settle_lay_bet(lay_odds=5.0, commission=0.08, is_winner=False, n_winners=1, liability=10.0)
    assert won is True
    assert math.isclose(net, 2.30, rel_tol=1e-9)

    # Normal losing lay (runner wins alone): net = -10.00 (zero commission)
    net, won = settle_lay_bet(lay_odds=5.0, commission=0.10, is_winner=True, n_winners=1, liability=10.0)
    assert won is False
    assert math.isclose(net, -10.0, rel_tol=1e-9)

    # 2-way dead heat at O = 4.0 (losing DH for layer): backer_stake = 10/3, raw = (10/3)*(1 - 2) = -10/3 (no comm)
    net, won = settle_lay_bet(lay_odds=4.0, commission=0.10, is_winner=True, n_winners=2, liability=10.0)
    assert won is False
    assert math.isclose(net, -10.0 / 3.0, rel_tol=1e-9)

    # 2-way dead heat at O = 1.80 (winning DH for layer!): backer_stake = 12.5, raw = 12.5*(1 - 0.9) = +1.25 -> * 0.90 = +1.125
    net, won = settle_lay_bet(lay_odds=1.80, commission=0.10, is_winner=True, n_winners=2, liability=10.0)
    assert won is True
    assert math.isclose(net, 1.25 * 0.90, rel_tol=1e-9)


def test_benter_parity_with_pricing_module():
    runners = [
        {"live_win": 2.40, "composite_score": 61.5},
        {"live_win": 4.20, "composite_score": 52.0},
        {"live_win": 8.50, "composite_score": 47.0},
        {"live_win": 15.0, "composite_score": 55.2},
    ]
    p_pricing = compute_benter_log_pool_probs(runners, benter_a=1.03, benter_b=0.24)
    s_lv = sum(1.0 / r["live_win"] for r in runners)
    p_nv = [(1.0 / r["live_win"]) / s_lv for r in runners]
    comps = [r["composite_score"] for r in runners]
    p_backtest = compute_benter_probs_exact(p_nv, comps, a=1.03, b=0.24)
    assert p_pricing is not None
    for a, b in zip(p_pricing, p_backtest):
        assert math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


def test_summarize_lay_bets_pot_drop1_and_se():
    bets = [
        # Short fav losing -> biggest lay win (+9.20 at O=2.0, c=0.08)
        {"nv_lv": 2.0, "commission": 0.08, "is_winner": False, "n_winners": 1},
        # Mid horse losing -> smaller lay win (+2.30 at O=5.0, c=0.08)
        {"nv_lv": 5.0, "commission": 0.08, "is_winner": False, "n_winners": 1},
        # Winner -> -10.00
        {"nv_lv": 6.0, "commission": 0.08, "is_winner": True, "n_winners": 1},
    ]
    s = summarize_lay_bets(bets, "nv_lv")
    assert s["bets"] == 3
    assert s["lay_wins"] == 2
    assert math.isclose(s["liability"], 30.0)
    assert math.isclose(s["net"], 9.20 + 2.30 - 10.0, rel_tol=1e-9)
    assert math.isclose(s["pot_pct"], (1.50 / 30.0) * 100.0, rel_tol=1e-9)
    # Dropping +9.20 leaves (+2.30 - 10.0) / 20.0 = -38.50%
    assert math.isclose(s["pot_drop1"], (-7.70 / 20.0) * 100.0, rel_tol=1e-9)
    assert s["se_pct"] > 0.0
