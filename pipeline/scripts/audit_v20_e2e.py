"""
Strictly READ-ONLY end-to-end live Firestore diagnostic for Formline v2.0 (Cycle 23 v2).

Zero Firestore writes, zero Drive calls, zero external HTTP requests, zero public artifacts.
Prints compact structured JSON + markdown summary to stdout.

Usage:
    PYTHONPATH=. python pipeline/scripts/audit_v20_e2e.py \
        --start-date 2026-12-22 --end-date 2027-01-01 --v20-date 2027-01-01
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pipeline.src.engine.pricing import (
    MIN_WIN_ODDS,
    MAX_WIN_ODDS_V2_0,
    compute_convex_log_pool_probs,
    _softmax_probabilities,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.utils.venues import is_known_track_code

FIRESTORE_MAX_DOC_BYTES = 1_048_576
LAMBDA_GRID: Tuple[float, ...] = (0.50, 0.65, 0.75, 0.85, 1.00)
MULTIDAY_LAMBDA_GRID: Tuple[float, ...] = (0.50, 0.60, 0.70, 0.75, 0.80, 0.85, 0.90, 1.00)
HARVILLE_GAMMA_GRID: Tuple[float, ...] = (1.00, 0.95, 0.90, 0.85, 0.80, 0.75)
EV_THRESHOLDS: Tuple[float, ...] = (0.0, 0.03, 0.05)
TRI_GATE4_THRESHOLDS: Tuple[float, ...] = (20.0, 25.0, 30.0, 35.0)
F4_GATE4_THRESHOLDS: Tuple[float, ...] = (60.0, 80.0, 100.0, 120.0)
KELLY_BANKROLL = 1000.0
KELLY_FRACTION = 0.25
KELLY_MAX_STAKE = 50.0
EQUAL_PAYOUT_TARGET = 50.0


# ---------------------------------------------------------------------------
# 1. Exact 4-Way Devigging Helpers (Proportional, Shin, Power, Additive)
# ---------------------------------------------------------------------------


def devig_proportional(odds: Sequence[float]) -> List[float]:
    raw = [1.0 / o if o and o > 1.0 else 0.0 for o in odds]
    s = sum(raw)
    if s <= 0.0:
        return [0.0 for _ in odds]
    return [r / s for r in raw]


def devig_additive(odds: Sequence[float]) -> List[float]:
    raw = [1.0 / o if o and o > 1.0 else 0.0 for o in odds]
    pos_idx = [i for i, r in enumerate(raw) if r > 0.0]
    n = len(pos_idx)
    if n == 0:
        return [0.0 for _ in odds]
    overround = sum(raw) - 1.0
    adj = [0.0] * len(odds)
    for i in pos_idx:
        adj[i] = max(1e-6, raw[i] - overround / n)
    s = sum(adj) or 1.0
    return [a / s for a in adj]


def devig_power(odds: Sequence[float]) -> Tuple[List[float], float]:
    """Solve sum_i (1/O_i)^k = 1 for k >= 1 via bisection; returns (probs, k)."""
    raw = [1.0 / o if o and o > 1.0 else 0.0 for o in odds]
    pos = [r for r in raw if r > 0.0]
    if not pos:
        return [0.0 for _ in odds], 1.0
    if sum(pos) <= 1.0 + 1e-9:
        s = sum(pos) or 1.0
        return [r / s for r in raw], 1.0

    lo, hi = 1.0, 10.0
    while sum(r ** hi for r in pos) > 1.0 and hi < 100.0:
        hi *= 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if sum(r ** mid for r in pos) > 1.0:
            lo = mid
        else:
            hi = mid
    k = 0.5 * (lo + hi)
    powered = [r ** k if r > 0.0 else 0.0 for r in raw]
    s = sum(powered) or 1.0
    return [p / s for p in powered], round(k, 4)


def devig_shin(odds: Sequence[float]) -> Tuple[List[float], float]:
    """Solve Shin (1993) insider-trading parameter z in [0, 1) via bisection; returns (probs, z)."""
    raw = [1.0 / o if o and o > 1.0 else 0.0 for o in odds]
    pos = [r for r in raw if r > 0.0]
    m = sum(pos)
    if not pos or m <= 1.0 + 1e-9:
        s = m or 1.0
        return [r / s for r in raw], 0.0

    def _shin_prob(r: float, z: float) -> float:
        disc = max(0.0, z * z + 4.0 * (1.0 - z) * (r * r / m))
        return (math.sqrt(disc) - z) / max(2.0 * (1.0 - z), 1e-9)

    lo, hi = 0.0, 0.999
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        total = sum(_shin_prob(r, mid) for r in pos)
        if total > 1.0:
            lo = mid
        else:
            hi = mid
    z = 0.5 * (lo + hi)
    probs = [_shin_prob(r, z) if r > 0.0 else 0.0 for r in raw]
    s = sum(probs) or 1.0
    return [p / s for p in probs], round(z, 4)


def compute_convex_probs_from_mkt(
    composites: Sequence[float],
    p_mkt: Sequence[float],
    lam: float,
    temperature: float = 0.95,
) -> List[float]:
    """Compute convex log-pool p_i proportional to p_mkt_i^lam * p_fund_i^(1-lam)."""
    n = len(composites)
    if n == 0:
        return []
    p_fund = _softmax_probabilities([float(c) for c in composites], temperature=temperature)
    pos_mkt = [p for p in p_mkt if p > 0.0]
    if not pos_mkt:
        return p_fund
    fallback = max(1e-6, min(pos_mkt) * 0.5)
    lam_c = max(0.0, min(1.0, float(lam)))
    etas = [
        lam_c * math.log(max(pm if pm > 0.0 else fallback, 1e-12))
        + (1.0 - lam_c) * math.log(max(pf, 1e-12))
        for pm, pf in zip(p_mkt, p_fund)
    ]
    mx = max(etas)
    exps = [math.exp(max(-500.0, min(500.0, e - mx))) for e in etas]
    s = sum(exps) or 1.0
    return [e / s for e in exps]


# ---------------------------------------------------------------------------
# 2. Harville vs Henery/Stern Discounted Ordering Check
# ---------------------------------------------------------------------------


def _ordered_combo_prob(probs: Dict[int, float], combo: Tuple[int, ...], gamma: float = 1.0) -> float:
    """Exact Harville (gamma=1.0) or discounted Harville / Henery-Stern proxy (gamma < 1.0)."""
    remaining = dict(probs)
    p = 1.0
    for step_idx, rn in enumerate(combo):
        if rn not in remaining:
            return 0.0
        exp_g = 1.0 if step_idx == 0 else gamma
        weights = {k: max(v, 1e-9) ** exp_g for k, v in remaining.items()}
        denom = sum(weights.values()) or 1.0
        p *= weights[rn] / denom
        remaining.pop(rn, None)
    return p


def compare_harville_vs_discounted(
    active_runners: List[Dict[str, Any]],
    top_order: List[int],
    gamma: float = 0.80,
) -> Dict[str, Any]:
    odds = [float(r.get("live_win") or 0.0) for r in active_runners]
    p_list = devig_proportional(odds)
    probs = {
        int(r["runner_number"]): max(0.004, min(0.95, p))
        for r, p in zip(active_runners, p_list)
        if int(r.get("runner_number") or 0) > 0 and p > 0.0
    }
    if len(top_order) < 4 or not all(rn in probs for rn in top_order[:4]):
        return {"available": False}
    tri_combo = tuple(top_order[:3])
    f4_combo = tuple(top_order[:4])
    p_tri_h = _ordered_combo_prob(probs, tri_combo, gamma=1.0)
    p_tri_d = _ordered_combo_prob(probs, tri_combo, gamma=gamma)
    p_f4_h = _ordered_combo_prob(probs, f4_combo, gamma=1.0)
    p_f4_d = _ordered_combo_prob(probs, f4_combo, gamma=gamma)
    return {
        "available": True,
        "gamma": gamma,
        "tri_harville_div_079": round(0.79 / max(p_tri_h, 1e-9), 2),
        "tri_discounted_div_079": round(0.79 / max(p_tri_d, 1e-9), 2),
        "f4_harville_div_079": round(0.79 / max(p_f4_h, 1e-9), 2),
        "f4_discounted_div_076": round(0.76 / max(p_f4_d, 1e-9), 2),
    }


# ---------------------------------------------------------------------------
# 3. Statistical Power & Historical Era Helpers
# ---------------------------------------------------------------------------


def compute_power_stats(
    n_target: int = 400,
    avg_win_odds: float = 6.10,
    strike_rate: float = 0.167,
    odds_dispersion_mult: float = 1.25,
) -> Dict[str, Any]:
    """Compute flat-stake POT SE, 95% CI half-width, and 80% power MDE at n_target."""
    p = max(1e-4, min(0.9999, strike_rate))
    o = max(1.01, avg_win_odds)
    sigma_const = o * math.sqrt(p * (1.0 - p))
    se_const = sigma_const / math.sqrt(max(1, n_target))
    se_disp = se_const * odds_dispersion_mult
    return {
        "n_target": n_target,
        "avg_win_odds": round(o, 2),
        "strike_rate_pct": round(p * 100.0, 2),
        "per_bet_sd_pct": round(sigma_const * 100.0, 1),
        "constant_odds_se_pot_pct": round(se_const * 100.0, 2),
        "constant_odds_ci95_half_pct": round(1.96 * se_const * 100.0, 2),
        "constant_odds_mde80_two_sided_pot_pct": round(2.8016 * se_const * 100.0, 2),
        "constant_odds_mde80_one_sided_pot_pct": round(2.4865 * se_const * 100.0, 2),
        "dispersed_odds_se_pot_pct": round(se_disp * 100.0, 2),
        "dispersed_odds_ci95_half_pct": round(1.96 * se_disp * 100.0, 2),
        "dispersed_odds_mde80_two_sided_pot_pct": round(2.8016 * se_disp * 100.0, 2),
    }


def classify_historical_era(date_str: str) -> str:
    d = (date_str or "")[:10]
    if not d:
        return "unknown"
    if d < "2026-12-06":
        return "<2026-12-06 (v1.0_only)"
    if d <= "2026-12-21":
        return "2026-12-06..2026-12-21 (v1.1_era)"
    if d <= "2026-12-31":
        return "2026-12-22..2026-12-31 (v1.2_archived)"
    return ">=2027-01-01 (v2.0_live)"


# ---------------------------------------------------------------------------
# 3b. Multi-Day Calibration Diagnostics (Cycle 27 — Strictly Read-Only)
# ---------------------------------------------------------------------------


def paired_bootstrap_ci(
    deltas: Sequence[float],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Deterministic paired bootstrap 95% CI on per-race metric deltas (e.g. LL(lam) - LL(0.85)).
    Negative mean / upper bound < 0 indicates improvement (lower log-loss) vs baseline.
    """
    vals = [float(x) for x in deltas if x is not None and math.isfinite(float(x))]
    n = len(vals)
    if n == 0:
        return {
            "n": 0,
            "mean": None,
            "ci95_low": None,
            "ci95_high": None,
            "significant_95": False,
        }
    mean_v = sum(vals) / n
    if n == 1:
        r_m = round(mean_v, 6)
        return {
            "n": 1,
            "mean": r_m,
            "ci95_low": r_m,
            "ci95_high": r_m,
            "significant_95": False,
        }
    rng = random.Random(seed)
    boot_means: List[float] = []
    iters = max(200, int(n_boot))
    for _ in range(iters):
        s_val = 0.0
        for _ in range(n):
            s_val += vals[rng.randrange(n)]
        boot_means.append(s_val / n)
    boot_means.sort()
    lo = boot_means[int(0.025 * (iters - 1))]
    hi = boot_means[int(0.975 * (iters - 1))]
    return {
        "n": n,
        "mean": round(mean_v, 6),
        "ci95_low": round(lo, 6),
        "ci95_high": round(hi, 6),
        "significant_95": bool(hi < 0.0 or lo > 0.0),
    }


def _extract_one_pool_win_div(
    race: Dict[str, Any],
    settlement: Optional[Dict[str, Any]],
    winner_rn: int,
    fallback_sp: float,
) -> Tuple[float, bool]:
    """Return (one_pool_win_odds, is_true_tote_source) for a winning runner."""
    divs = race.get("dividends") or {}
    for k in ("one_pool_win_div", "best_tote_win", "win"):
        raw_div = divs.get(k)
        if isinstance(raw_div, (int, float, str)):
            val = float(raw_div or 0.0)
        else:
            val = 0.0
        if val > 1.0:
            return val, True
    if isinstance(settlement, dict):
        wa = settlement.get("win_all")
        if isinstance(wa, dict) and int(wa.get("runner_number") or 0) == winner_rn:
            for k in ("one_pool_win_div", "best_tote_win"):
                val = float(wa.get(k) or 0.0)
                if val > 1.0:
                    return val, True
    return fallback_sp, False


def _extract_runner_bsp(
    sr: Dict[str, Any],
    settlement: Optional[Dict[str, Any]],
    rn: int,
) -> float:
    val = float(sr.get("betfair_bsp") or 0.0)
    if val > 1.0:
        return val
    if isinstance(settlement, dict):
        wa = settlement.get("win_all")
        if isinstance(wa, dict) and int(wa.get("runner_number") or 0) == rn:
            w_bsp = float(wa.get("betfair_bsp") or 0.0)
            if w_bsp > 1.0:
                return w_bsp
    return 0.0


def _race_in_range(date_str: str, start_date: Optional[str], end_date: Optional[str]) -> bool:
    d = (date_str or "")[:10]
    if not d:
        return False
    if start_date and d < start_date:
        return False
    if end_date and d > end_date:
        return False
    return True


def _summarize_staking_profits(staked: float, profits: List[float]) -> Dict[str, Any]:
    if not profits or staked <= 0.0:
        return {
            "bets": len(profits),
            "staked": round(staked, 2),
            "net_profit": 0.0,
            "pot_pct": None,
            "profit_sd": None,
            "sharpe_per_bet": None,
        }
    net = sum(profits)
    sd = statistics.pstdev(profits) if len(profits) > 1 else 0.0
    mean_p = net / len(profits)
    return {
        "bets": len(profits),
        "staked": round(staked, 2),
        "net_profit": round(net, 2),
        "pot_pct": round((net / staked) * 100.0, 2),
        "profit_sd": round(sd, 2),
        "sharpe_per_bet": round(mean_p / sd, 4) if sd > 1e-9 else None,
    }


def compute_multiday_devig_ev_matrix(
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    lam: float = 0.85,
) -> Dict[str, Any]:
    """
    Multi-day 4-way devig x (NVE>0%, EV>0%, EV>3%, EV>5%) matrix across start_date..end_date.
    Reports Fixed SP & One-Pool Tote returns, daily cadence, CLV vs SP/BSP, Log-Loss/Brier,
    and flat $10 vs equal-payout vs 0.25x fractional Kelly variance comparison.
    """
    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    scoped_settlements = sorted(
        [
            s
            for s in settlements
            if s.get("kind") == "race" and _race_in_range(str(s.get("date") or ""), start_date, end_date)
        ],
        key=lambda x: (str(x.get("date") or ""), str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    )
    unique_days = sorted({str(s.get("date") or "")[:10] for s in scoped_settlements if s.get("date")})
    n_days = max(1, len(unique_days))

    devig_methods = ("proportional", "shin", "power", "additive")
    rule_keys = ("nve_gt_0", "ev_gt_0pct", "ev_gt_3pct", "ev_gt_5pct")

    def _new_cell() -> Dict[str, Any]:
        return {
            "bets": 0,
            "skips": 0,
            "wins": 0,
            "sp_staked": 0.0,
            "sp_returned": 0.0,
            "tote_staked": 0.0,
            "tote_returned": 0.0,
            "tote_true_wins": 0,
            "clv_sp_vals": [],
            "clv_bsp_vals": [],
            "sel_ll_vals": [],
            "sel_br_vals": [],
            "flat_profits": [],
            "eq_staked": 0.0,
            "eq_profits": [],
            "kelly_staked": 0.0,
            "kelly_profits": [],
        }

    cells: Dict[str, Dict[str, Dict[str, Any]]] = {
        m: {rk: _new_cell() for rk in rule_keys} for m in devig_methods
    }
    method_all_ll: Dict[str, List[float]] = {m: [] for m in devig_methods}
    method_all_br: Dict[str, List[float]] = {m: [] for m in devig_methods}
    shin_zs: List[float] = []
    power_ks: List[float] = []
    n_eval_races = 0

    for s in scoped_settlements:
        r = race_by_id.get(str(s.get("race_id") or "")) or {}
        active = _get_active_runners(r)
        if not active:
            continue
        winners = _get_winner_numbers(r, s)
        if not winners:
            continue
        n_eval_races += 1

        odds = [float(sr.get("live_win") or 0.0) for sr in active]
        comps = [float(sr.get("locked_composite_score") if sr.get("locked_composite_score") is not None else (sr.get("composite_score") or 50.0)) for sr in active]
        fsp = r.get("final_sp_by_runner") or {}

        p_prop = devig_proportional(odds)
        p_shin, z_val = devig_shin(odds)
        p_pow, k_val = devig_power(odds)
        p_add = devig_additive(odds)
        shin_zs.append(z_val)
        power_ks.append(k_val)

        method_probs = {
            "proportional": p_prop,
            "shin": p_shin,
            "power": p_pow,
            "additive": p_add,
        }

        for method, p_mkt in method_probs.items():
            p_blend = compute_convex_probs_from_mkt(comps, p_mkt, lam=lam)
            for sr, pb in zip(active, p_blend):
                rn = int(sr.get("runner_number") or 0)
                y = 1.0 if rn in winners else 0.0
                pc = max(1e-3, min(1.0 - 1e-3, pb))
                method_all_ll[method].append(-(y * math.log(pc) + (1.0 - y) * math.log(1.0 - pc)))
                method_all_br[method].append((pb - y) ** 2)

            cands = []
            for sr, pm, pb, o in zip(active, p_mkt, p_blend, odds):
                if MIN_WIN_ODDS <= o <= MAX_WIN_ODDS_V2_0 and pm > 1e-9:
                    nve = pb / pm - 1.0
                    ev = pb * o - 1.0
                    cands.append((sr, o, pb, nve, ev))

            selections_by_rule: Dict[str, Optional[Tuple[Dict[str, Any], float, float, float, float]]] = {}
            nve_q = [c for c in cands if c[3] > 1e-9]
            selections_by_rule["nve_gt_0"] = (
                max(nve_q, key=lambda c: (c[3], float(c[0].get("composite_score") or 0.0))) if nve_q else None
            )
            for th in EV_THRESHOLDS:
                rk = f"ev_gt_{int(th * 100)}pct"
                ev_q = [c for c in cands if c[4] > th + 1e-9]
                selections_by_rule[rk] = (
                    max(ev_q, key=lambda c: (c[4], float(c[0].get("composite_score") or 0.0))) if ev_q else None
                )

            dh_div = max(1, len(winners))
            for rk, chosen in selections_by_rule.items():
                cell = cells[method][rk]
                if chosen is None:
                    cell["skips"] += 1
                    continue
                sr_c, live_o, pb_c, _nve_c, _ev_c = chosen
                rn = int(sr_c.get("runner_number") or 0)
                sp_o = float(fsp.get(str(rn)) or fsp.get(rn) or 0.0)
                settle_sp = sp_o if sp_o > 1.0 else live_o
                won = rn in winners
                y_sel = 1.0 if won else 0.0
                pc_sel = max(1e-3, min(1.0 - 1e-3, pb_c))

                cell["bets"] += 1
                cell["sp_staked"] += 10.0
                cell["tote_staked"] += 10.0
                cell["sel_ll_vals"].append(-(y_sel * math.log(pc_sel) + (1.0 - y_sel) * math.log(1.0 - pc_sel)))
                cell["sel_br_vals"].append((pb_c - y_sel) ** 2)

                if sp_o > 1.0 and live_o > 1.0:
                    cell["clv_sp_vals"].append((live_o / sp_o - 1.0) * 100.0)
                bsp_o = _extract_runner_bsp(sr_c, s, rn)
                if bsp_o > 1.0 and live_o > 1.0:
                    cell["clv_bsp_vals"].append((live_o / bsp_o - 1.0) * 100.0)

                sp_ret = round(10.0 * settle_sp / dh_div, 2) if won else 0.0
                cell["sp_returned"] += sp_ret
                cell["flat_profits"].append(round(sp_ret - 10.0, 2))

                if won:
                    cell["wins"] += 1
                    tote_o, is_true_tote = _extract_one_pool_win_div(r, s, rn, settle_sp)
                    if is_true_tote:
                        cell["tote_true_wins"] += 1
                    cell["tote_returned"] += round(10.0 * tote_o / dh_div, 2)

                # Equal-payout staking (target $50 gross payout, clamped $1..$40)
                eq_stake = round(max(1.0, min(40.0, EQUAL_PAYOUT_TARGET / max(live_o, 1.01))), 2)
                eq_ret = round(eq_stake * settle_sp / dh_div, 2) if won else 0.0
                cell["eq_staked"] += eq_stake
                cell["eq_profits"].append(round(eq_ret - eq_stake, 2))

                # 0.25x Fractional Kelly on $1,000 bankroll (capped $50; only staked when f* > 0)
                if live_o > 1.01:
                    f_star = (pb_c * live_o - 1.0) / (live_o - 1.0)
                    if f_star > 0.0:
                        k_stake = round(min(KELLY_MAX_STAKE, KELLY_BANKROLL * KELLY_FRACTION * f_star), 2)
                        if k_stake >= 0.5:
                            k_ret = round(k_stake * settle_sp / dh_div, 2) if won else 0.0
                            cell["kelly_staked"] += k_stake
                            cell["kelly_profits"].append(round(k_ret - k_stake, 2))

    formatted: Dict[str, Any] = {}
    for method in devig_methods:
        m_out: Dict[str, Any] = {
            "all_runner_log_loss": round(sum(method_all_ll[method]) / len(method_all_ll[method]), 5)
            if method_all_ll[method]
            else None,
            "all_runner_brier": round(sum(method_all_br[method]) / len(method_all_br[method]), 5)
            if method_all_br[method]
            else None,
            "rules": {},
        }
        for rk in rule_keys:
            c = cells[method][rk]
            sp_net = round(c["sp_returned"] - c["sp_staked"], 2)
            tote_net = round(c["tote_returned"] - c["tote_staked"], 2)
            m_out["rules"][rk] = {
                "bets": c["bets"],
                "skips": c["skips"],
                "wins": c["wins"],
                "strike_rate_pct": round((c["wins"] / c["bets"]) * 100.0, 2) if c["bets"] else None,
                "avg_daily_bets": round(c["bets"] / n_days, 2),
                "avg_daily_skips": round(c["skips"] / n_days, 2),
                "fixed_sp": {
                    "staked": round(c["sp_staked"], 2),
                    "returned": round(c["sp_returned"], 2),
                    "net_profit": sp_net,
                    "pot_pct": round((sp_net / c["sp_staked"]) * 100.0, 2) if c["sp_staked"] > 0 else None,
                },
                "one_pool_tote": {
                    "staked": round(c["tote_staked"], 2),
                    "returned": round(c["tote_returned"], 2),
                    "net_profit": tote_net,
                    "pot_pct": round((tote_net / c["tote_staked"]) * 100.0, 2) if c["tote_staked"] > 0 else None,
                    "true_tote_wins_used": c["tote_true_wins"],
                },
                "clv_sp_n": len(c["clv_sp_vals"]),
                "mean_clv_sp_pct": round(statistics.mean(c["clv_sp_vals"]), 2) if c["clv_sp_vals"] else None,
                "clv_bsp_n": len(c["clv_bsp_vals"]),
                "mean_clv_bsp_pct": round(statistics.mean(c["clv_bsp_vals"]), 2) if c["clv_bsp_vals"] else None,
                "selected_log_loss": round(statistics.mean(c["sel_ll_vals"]), 5) if c["sel_ll_vals"] else None,
                "selected_brier": round(statistics.mean(c["sel_br_vals"]), 5) if c["sel_br_vals"] else None,
                "staking_variance_sp": {
                    "flat_10": _summarize_staking_profits(c["sp_staked"], c["flat_profits"]),
                    "equal_payout": _summarize_staking_profits(c["eq_staked"], c["eq_profits"]),
                    "kelly_025x": _summarize_staking_profits(c["kelly_staked"], c["kelly_profits"]),
                },
            }
        formatted[method] = m_out

    return {
        "n_races": n_eval_races,
        "n_days": len(unique_days),
        "dates": unique_days,
        "lambda": lam,
        "avg_shin_z": round(statistics.mean(shin_zs), 4) if shin_zs else None,
        "avg_power_k": round(statistics.mean(power_ks), 4) if power_ks else None,
        "methods": formatted,
    }


def compute_multiday_lambda_sweep(
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    v20_date: str = "2027-01-01",
    lambdas: Sequence[float] = MULTIDAY_LAMBDA_GRID,
    baseline_lambda: float = 0.85,
    n_boot: int = 2000,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Multi-day lambda sensitivity sweep with paired per-race Log-Loss deltas and 95% bootstrap CI
    against lambda=0.85, plus explicit in-sample (< v20_date) vs out-of-sample (>= v20_date) tags.
    """
    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    scoped_settlements = sorted(
        [
            s
            for s in settlements
            if s.get("kind") == "race" and _race_in_range(str(s.get("date") or ""), start_date, end_date)
        ],
        key=lambda x: (str(x.get("date") or ""), str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    )

    eval_records: List[Dict[str, Any]] = []
    for s in scoped_settlements:
        r = race_by_id.get(str(s.get("race_id") or "")) or {}
        active = _get_active_runners(r)
        winners = _get_winner_numbers(r, s)
        if not active or not winners:
            continue
        odds = [float(sr.get("live_win") or 0.0) for sr in active]
        p_mkt = devig_proportional(odds)
        if sum(p_mkt) <= 0.0:
            continue
        comps = [float(sr.get("locked_composite_score") if sr.get("locked_composite_score") is not None else (sr.get("composite_score") or 50.0)) for sr in active]
        fsp = r.get("final_sp_by_runner") or {}
        d_str = str(s.get("date") or r.get("date") or "")[:10]
        eval_records.append(
            {
                "date": d_str,
                "is_oos": bool(d_str >= v20_date),
                "active": active,
                "odds": odds,
                "comps": comps,
                "p_mkt": p_mkt,
                "winners": winners,
                "live_favs": _get_fav_numbers(active, False, fsp),
                "fsp": fsp,
            }
        )

    in_sample_dates = sorted({rec["date"] for rec in eval_records if not rec["is_oos"]})
    oos_dates = sorted({rec["date"] for rec in eval_records if rec["is_oos"]})
    all_lambdas = list(dict.fromkeys(list(lambdas) + [baseline_lambda]))

    per_race_ll_by_lam: Dict[float, List[float]] = {float(l): [] for l in all_lambdas}
    rows_raw: Dict[float, Dict[str, Any]] = {}

    for lam in all_lambdas:
        lam_f = float(lam)
        all_ll: List[float] = []
        all_br: List[float] = []
        oos_ll: List[float] = []
        sel1_fav = 0
        ev_gt_0_bets = 0
        nve_gt_0_bets = 0
        nve_wins = 0
        nve_staked = 0.0
        nve_ret = 0.0

        for rec in eval_records:
            active = rec["active"]
            odds = rec["odds"]
            p_mkt = rec["p_mkt"]
            winners = rec["winners"]
            p_blend = compute_convex_probs_from_mkt(rec["comps"], p_mkt, lam=lam_f)

            race_lls: List[float] = []
            for sr, pb in zip(active, p_blend):
                rn = int(sr.get("runner_number") or 0)
                y = 1.0 if rn in winners else 0.0
                pc = max(1e-3, min(1.0 - 1e-3, pb))
                ll_i = -(y * math.log(pc) + (1.0 - y) * math.log(1.0 - pc))
                race_lls.append(ll_i)
                all_ll.append(ll_i)
                all_br.append((pb - y) ** 2)
                if rec["is_oos"]:
                    oos_ll.append(ll_i)
            per_race_ll_by_lam[lam_f].append(sum(race_lls) / len(race_lls))

            sel1_idx = max(range(len(active)), key=lambda i: p_blend[i])
            if int(active[sel1_idx]["runner_number"]) in rec["live_favs"]:
                sel1_fav += 1

            ev_cands = [
                i
                for i in range(len(active))
                if MIN_WIN_ODDS <= odds[i] <= MAX_WIN_ODDS_V2_0 and (p_blend[i] * odds[i] - 1.0) > 1e-9
            ]
            if ev_cands:
                ev_gt_0_bets += 1

            nve_cands = [
                (active[i], odds[i], p_blend[i] / p_mkt[i] - 1.0)
                for i in range(len(active))
                if MIN_WIN_ODDS <= odds[i] <= MAX_WIN_ODDS_V2_0 and p_mkt[i] > 1e-9 and (p_blend[i] / p_mkt[i] - 1.0) > 1e-9
            ]
            if nve_cands:
                chosen = max(nve_cands, key=lambda c: (c[2], float(c[0].get("composite_score") or 0.0)))
                rn = int(chosen[0]["runner_number"])
                settle_o = float(rec["fsp"].get(str(rn)) or rec["fsp"].get(rn) or chosen[1])
                nve_gt_0_bets += 1
                nve_staked += 10.0
                if rn in winners:
                    nve_wins += 1
                    nve_ret += round(10.0 * settle_o / max(1, len(winners)), 2)

        n_eval = len(eval_records)
        net = round(nve_ret - nve_staked, 2)
        rows_raw[lam_f] = {
            "lambda": lam_f,
            "n_races": n_eval,
            "selections1_live_fav_pct": round((sel1_fav / n_eval) * 100.0, 1) if n_eval else None,
            "ev_gt_0_bets": ev_gt_0_bets,
            "nve_gt_0_bets": nve_gt_0_bets,
            "nve_wins": nve_wins,
            "nve_pot_pct": round((net / nve_staked) * 100.0, 2) if nve_staked > 0 else None,
            "all_runner_log_loss": round(sum(all_ll) / len(all_ll), 5) if all_ll else None,
            "all_runner_brier": round(sum(all_br) / len(all_br), 5) if all_br else None,
            "oos_only_log_loss": round(sum(oos_ll) / len(oos_ll), 5) if oos_ll else None,
        }

    base_lls = per_race_ll_by_lam[float(baseline_lambda)]
    rows_out: List[Dict[str, Any]] = []
    for lam in lambdas:
        lam_f = float(lam)
        row = dict(rows_raw[lam_f])
        deltas = [a - b for a, b in zip(per_race_ll_by_lam[lam_f], base_lls)]
        ci = paired_bootstrap_ci(deltas, n_boot=n_boot, seed=seed)
        row["delta_ll_vs_085"] = ci["mean"]
        row["delta_ll_ci95_low"] = ci["ci95_low"]
        row["delta_ll_ci95_high"] = ci["ci95_high"]
        row["significant_vs_085"] = ci["significant_95"]
        rows_out.append(row)

    return {
        "n_races": len(eval_records),
        "baseline_lambda": float(baseline_lambda),
        "v20_oos_cutoff_date": v20_date,
        "in_sample_races": sum(1 for r in eval_records if not r["is_oos"]),
        "in_sample_dates": in_sample_dates,
        "out_of_sample_races": sum(1 for r in eval_records if r["is_oos"]),
        "out_of_sample_dates": oos_dates,
        "rows": rows_out,
    }


def compute_harville_dividend_calibration(
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    gammas: Sequence[float] = HARVILLE_GAMMA_GRID,
) -> Dict[str, Any]:
    """
    Compare standard Harville (gamma=1.00) vs discounted Harville (0.75..0.95) against actual
    realized Trifecta and First 4 dividends, plus Gate 4 threshold sweeps ($20..$35 Tri, $60..$120 F4).
    """
    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    scoped_settlements = sorted(
        [
            s
            for s in settlements
            if s.get("kind") == "race" and _race_in_range(str(s.get("date") or ""), start_date, end_date)
        ],
        key=lambda x: (str(x.get("date") or ""), str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    )

    ex_cfg = {
        "trifecta": {"order_len": 3, "takeout": 0.79, "thresholds": TRI_GATE4_THRESHOLDS},
        "first4": {"order_len": 4, "takeout": 0.76, "thresholds": F4_GATE4_THRESHOLDS},
    }

    gamma_buckets: Dict[str, Dict[float, Dict[str, List[float]]]] = {
        ek: {
            float(g): {"log_err": [], "sq_dollar_err": [], "fav_log_err": [], "longshot_log_err": []}
            for g in gammas
        }
        for ek in ("trifecta", "first4")
    }
    gate4_sweep: Dict[str, Dict[float, Dict[str, Any]]] = {
        ek: {
            float(th): {"threshold": float(th), "bets": 0, "hits": 0, "staked": 0.0, "returned": 0.0}
            for th in ex_cfg[ek]["thresholds"]
        }
        for ek in ("trifecta", "first4")
    }

    for s in scoped_settlements:
        r = race_by_id.get(str(s.get("race_id") or "")) or {}
        active = _get_active_runners(r)
        if len(active) < 3:
            continue
        odds = [float(sr.get("live_win") or 0.0) for sr in active]
        p_list = devig_proportional(odds)
        probs = {
            int(sr["runner_number"]): max(0.004, min(0.95, p))
            for sr, p in zip(active, p_list)
            if int(sr.get("runner_number") or 0) > 0 and p > 0.0
        }
        fsp = r.get("final_sp_by_runner") or {}
        live_favs = _get_fav_numbers(active, False, fsp)
        live_by_rn = {int(sr["runner_number"]): float(sr.get("live_win") or 0.0) for sr in active if int(sr.get("runner_number") or 0) > 0}

        top4_order = [int(x) for x in (s.get("top4_order") or []) if int(x or 0) > 0]
        if len(top4_order) < 3:
            res_sorted = sorted(
                [res for res in (r.get("results") or []) if isinstance(res, dict) and int(res.get("position") or 0) > 0],
                key=lambda x: int(x.get("position") or 99),
            )
            top4_order = [int(res["runner_number"]) for res in res_sorted[:4] if int(res.get("runner_number") or 0) > 0]
        if len(top4_order) < 3:
            continue

        winner_rn = top4_order[0]
        winner_is_fav = (winner_rn in live_favs) or (0.0 < live_by_rn.get(winner_rn, 99.0) <= 4.0)
        divs = r.get("dividends") or {}
        exotics = r.get("exotics") or {}

        for ek in ("trifecta", "first4"):
            cfg = ex_cfg[ek]
            olen = int(cfg["order_len"])
            takeout = float(cfg["takeout"])
            if len(top4_order) < olen:
                continue
            combo = tuple(top4_order[:olen])
            if not all(rn in probs for rn in combo):
                continue

            s_ex = s.get(ek) if isinstance(s.get(ek), dict) else None
            actual_div = float(divs.get(ek) or (s_ex.get("dividend") if s_ex else 0.0) or 0.0)
            if actual_div <= 1.0:
                continue

            for g in gammas:
                gf = float(g)
                p_c = _ordered_combo_prob(probs, combo, gamma=gf)
                if p_c <= 1e-12:
                    continue
                est_div = takeout / p_c
                le = math.log(est_div / actual_div)
                gb = gamma_buckets[ek][gf]
                gb["log_err"].append(le)
                gb["sq_dollar_err"].append((est_div - actual_div) ** 2)
                if winner_is_fav:
                    gb["fav_log_err"].append(le)
                else:
                    gb["longshot_log_err"].append(le)

            # Gate 4 threshold sweep using stored ticket (or settlement)
            tkt = exotics.get(ek) if isinstance(exotics.get(ek), dict) else None
            est_anchor_div = None
            if tkt:
                for dk in ("est_anchor_div", "estimated_dividend"):
                    if tkt.get(dk) is not None and float(tkt.get(dk) or 0.0) > 0.0:
                        est_anchor_div = float(tkt[dk])
                        break
            if est_anchor_div is None and tkt and isinstance(tkt.get("legs"), list) and len(tkt["legs"]) == olen:
                # Reconstruct anchor Harville est_div from leg 1st choices
                anchor_combo = tuple(int(leg[0]) for leg in tkt["legs"] if leg)
                if len(anchor_combo) == olen and len(set(anchor_combo)) == olen and all(rn in probs for rn in anchor_combo):
                    p_anc = _ordered_combo_prob(probs, anchor_combo, gamma=1.0)
                    if p_anc > 1e-12:
                        est_anchor_div = round(takeout / p_anc, 2)

            if est_anchor_div is None:
                continue

            # Determine realized ticket outcome (use settled bet if active; else evaluate ticket legs against actual_div)
            ticket_stake = 10.0
            ticket_won = False
            ticket_ret = 0.0
            if s_ex and not s_ex.get("void") and not s_ex.get("skipped") and float(s_ex.get("effective_stake", s_ex.get("stake", 0.0)) or 0.0) > 0.0:
                ticket_stake = float(s_ex.get("effective_stake", s_ex.get("stake", 10.0)) or 10.0)
                ticket_won = bool(s_ex.get("won"))
                ticket_ret = float(s_ex.get("return") or 0.0)
            elif tkt and isinstance(tkt.get("legs"), list) and len(tkt["legs"]) == olen:
                # Only evaluate skipped tickets if skipped specifically due to low_div / Gate 4 (not field-size/flexi)
                skip_r = str(tkt.get("skip_reason") or "").lower()
                if tkt.get("skipped") and not any(tok in skip_r for tok in ("div", "gate", "low_div", "min")):
                    continue
                legs_sets = [{int(x) for x in leg} for leg in tkt["legs"]]
                combos_n = int(tkt.get("combinations") or 0)
                if combos_n <= 0:
                    continue
                ticket_won = all(combo[idx] in legs_sets[idx] for idx in range(olen))
                ticket_ret = round(actual_div * (10.0 / combos_n), 2) if ticket_won else 0.0
            else:
                continue

            for th in cfg["thresholds"]:
                if est_anchor_div >= float(th):
                    gs = gate4_sweep[ek][float(th)]
                    gs["bets"] += 1
                    gs["staked"] = round(gs["staked"] + ticket_stake, 2)
                    if ticket_won:
                        gs["hits"] += 1
                        gs["returned"] = round(gs["returned"] + ticket_ret, 2)

    def _fmt_gamma_stats(gb: Dict[str, List[float]]) -> Dict[str, Any]:
        les = gb["log_err"]
        if not les:
            return {"n": 0}
        fav_les = gb["fav_log_err"]
        ls_les = gb["longshot_log_err"]
        return {
            "n": len(les),
            "median_log_error": round(statistics.median(les), 4),
            "median_abs_log_error": round(statistics.median(abs(x) for x in les), 4),
            "rmse_log_error": round(math.sqrt(sum(x * x for x in les) / len(les)), 4),
            "rmse_dollars": round(math.sqrt(sum(gb["sq_dollar_err"]) / len(les)), 2),
            "overall_bias_pct": round((math.exp(statistics.median(les)) - 1.0) * 100.0, 2),
            "fav_winner_n": len(fav_les),
            "fav_winner_bias_pct": round((math.exp(statistics.median(fav_les)) - 1.0) * 100.0, 2) if fav_les else None,
            "longshot_winner_n": len(ls_les),
            "longshot_winner_bias_pct": round((math.exp(statistics.median(ls_les)) - 1.0) * 100.0, 2) if ls_les else None,
        }

    out: Dict[str, Any] = {}
    for ek in ("trifecta", "first4"):
        sweep_rows = []
        for th in ex_cfg[ek]["thresholds"]:
            gs = dict(gate4_sweep[ek][float(th)])
            net = round(gs["returned"] - gs["staked"], 2)
            gs["net_profit"] = net
            gs["hit_rate_pct"] = round((gs["hits"] / gs["bets"]) * 100.0, 2) if gs["bets"] else None
            gs["pot_pct"] = round((net / gs["staked"]) * 100.0, 2) if gs["staked"] > 0 else None
            sweep_rows.append(gs)
        out[ek] = {
            "by_gamma": [
                {"gamma": float(g), **_fmt_gamma_stats(gamma_buckets[ek][float(g)])}
                for g in gammas
            ],
            "gate4_threshold_sweep": sweep_rows,
        }
    return out


def compute_factor_distributions(
    races: List[Dict[str, Any]],
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aggregate full #1..#25 factor distributions (mean, std, min, max, % == 5.0, populated %)
    across all active locked runners in start_date..end_date, plus debutant vs raced composites.
    """
    scores_by_key: Dict[str, List[float]] = {}
    populated_by_key: Dict[str, List[bool]] = {}
    debutant_comps: List[float] = []
    raced_comps: List[float] = []
    total_runners = 0

    for r in races:
        if not _race_in_range(str(r.get("date") or ""), start_date, end_date):
            continue
        for sr in _get_active_runners(r):
            total_runners += 1
            comp = sr.get("locked_composite_score")
            if comp is None:
                comp = sr.get("composite_score")
            if comp is not None:
                cf = float(comp)
                cs = sr.get("career_starts")
                is_deb = bool(sr.get("is_debutant")) or (cs is not None and int(cs) == 0)
                if not is_deb and cs is None:
                    hist = sr.get("recent_history") or []
                    l20 = str(sr.get("last_twenty_starts") or "")
                    if not hist and not re.search(r"[0-9]", l20):
                        is_deb = True
                if is_deb:
                    debutant_comps.append(cf)
                else:
                    raced_comps.append(cf)

            aud = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
            for a in aud:
                if not isinstance(a, dict):
                    continue
                k = str(a.get("key") or "").strip()
                if not k or a.get("score") is None:
                    continue
                scores_by_key.setdefault(k, []).append(float(a["score"]))
                populated_by_key.setdefault(k, []).append(bool(a.get("has_data", True)))

    factors_out: Dict[str, Any] = {}
    for k in sorted(scores_by_key.keys()):
        vals = scores_by_key[k]
        pops = populated_by_key.get(k, [])
        eq5 = sum(1 for v in vals if abs(v - 5.0) <= 1e-6)
        factors_out[k] = {
            "n": len(vals),
            "mean": round(statistics.mean(vals), 3),
            "std": round(statistics.pstdev(vals), 3) if len(vals) > 1 else 0.0,
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
            "pct_eq_5_0": round((eq5 / len(vals)) * 100.0, 2) if vals else 0.0,
            "populated_pct": round((sum(1 for p in pops if p) / len(pops)) * 100.0, 2) if pops else 0.0,
        }

    deb_mean = round(statistics.mean(debutant_comps), 3) if debutant_comps else None
    raced_mean = round(statistics.mean(raced_comps), 3) if raced_comps else None
    return {
        "total_active_runners": total_runners,
        "factors": factors_out,
        "debutant_vs_raced_composite": {
            "debutant_n": len(debutant_comps),
            "debutant_mean": deb_mean,
            "debutant_std": round(statistics.pstdev(debutant_comps), 3) if len(debutant_comps) > 1 else (0.0 if debutant_comps else None),
            "raced_n": len(raced_comps),
            "raced_mean": raced_mean,
            "raced_std": round(statistics.pstdev(raced_comps), 3) if len(raced_comps) > 1 else (0.0 if raced_comps else None),
            "delta_debutant_minus_raced": round(deb_mean - raced_mean, 3)
            if (deb_mean is not None and raced_mean is not None)
            else None,
        },
    }


# ---------------------------------------------------------------------------
# 3B. Cycle 29: Residual-Alpha IC, CLV, IRLS ΔLL, Drift Buckets & Z-Score Sim
# ---------------------------------------------------------------------------


def _pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx <= 1e-12 or dy <= 1e-12:
        return None
    return num / (dx * dy)


def _average_ranks(vals: Sequence[float]) -> List[float]:
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg_r = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_r
        i = j + 1
    return ranks


def _spearman_corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    return _pearson_corr(_average_ranks(xs), _average_ranks(ys))


def _sigmoid(z: float) -> float:
    if z >= 0.0:
        ez = math.exp(-min(z, 500.0))
        return 1.0 / (1.0 + ez)
    ez = math.exp(max(z, -500.0))
    return ez / (1.0 + ez)


def _binary_log_loss(ys: Sequence[float], ps: Sequence[float]) -> float:
    if not ys:
        return 0.0
    tot = 0.0
    for y, p in zip(ys, ps):
        pc = max(1e-6, min(1.0 - 1e-6, p))
        tot += -(y * math.log(pc) + (1.0 - y) * math.log(1.0 - pc))
    return tot / len(ys)


def fit_logistic_offset_irls(
    ys: Sequence[float],
    offsets: Sequence[float],
    zs: Sequence[float],
    *,
    ridge: float = 1e-6,
    max_iter: int = 25,
) -> Dict[str, Any]:
    """
    Pure-Python Newton-Raphson / IRLS conditional logistic regression comparing:
      - Baseline: logit(P(y=1)) = alpha_0 + offset_i
      - Model:    logit(P(y=1)) = alpha + offset_i + beta * z_i
    Returns beta, se_beta, z_stat, ll_baseline, ll_with_factor, and delta_ll (<= 0 when helpful).
    """
    n = len(ys)
    if n < 5 or n != len(offsets) or n != len(zs):
        return {
            "n": n,
            "beta": None,
            "se_beta": None,
            "z_stat": None,
            "ll_baseline": None,
            "ll_with_factor": None,
            "delta_ll": None,
        }

    # 1) Fit 1-parameter intercept-only offset baseline: logit(p) = a0 + offset
    a0 = 0.0
    for _ in range(max_iter):
        g = 0.0
        h = ridge
        for y, off in zip(ys, offsets):
            p = _sigmoid(a0 + off)
            g += y - p
            h += p * (1.0 - p)
        step = g / h
        a0 += step
        if abs(step) < 1e-8:
            break
    ll_base = _binary_log_loss(ys, [_sigmoid(a0 + off) for off in offsets])

    # Guard constant z vector
    z_std = statistics.pstdev(zs) if n > 1 else 0.0
    if z_std <= 1e-12:
        return {
            "n": n,
            "beta": 0.0,
            "se_beta": None,
            "z_stat": 0.0,
            "ll_baseline": round(ll_base, 6),
            "ll_with_factor": round(ll_base, 6),
            "delta_ll": 0.0,
        }

    # 2) Fit 2-parameter (alpha, beta) via 2x2 Newton-Raphson / IRLS
    a, b = a0, 0.0
    h00 = h01 = h11 = 0.0
    for _ in range(max_iter):
        g0 = 0.0
        g1 = 0.0
        h00 = ridge
        h01 = 0.0
        h11 = ridge
        for y, off, z in zip(ys, offsets, zs):
            p = _sigmoid(a + off + b * z)
            w = p * (1.0 - p)
            diff = y - p
            g0 += diff
            g1 += diff * z
            h00 += w
            h01 += w * z
            h11 += w * z * z
        det = h00 * h11 - h01 * h01
        if abs(det) <= 1e-15:
            break
        da = (h11 * g0 - h01 * g1) / det
        db = (-h01 * g0 + h00 * g1) / det
        # Damping guard for extreme steps
        max_step = max(abs(da), abs(db))
        if max_step > 3.0:
            scale = 3.0 / max_step
            da *= scale
            db *= scale
        a += da
        b += db
        if max(abs(da), abs(db)) < 1e-8:
            break

    ll_full = _binary_log_loss(ys, [_sigmoid(a + off + b * z) for off, z in zip(offsets, zs)])
    det = h00 * h11 - h01 * h01
    se_b = math.sqrt(max(h00 / det, 0.0)) if det > 1e-15 else None
    z_stat = (b / se_b) if (se_b is not None and se_b > 1e-12) else None
    return {
        "n": n,
        "beta": round(b, 5),
        "se_beta": round(se_b, 5) if se_b is not None else None,
        "z_stat": round(z_stat, 3) if z_stat is not None else None,
        "ll_baseline": round(ll_base, 6),
        "ll_with_factor": round(ll_full, 6),
        "delta_ll": round(ll_full - ll_base, 6),
    }


def _extract_runner_fluc_pct(sr: Dict[str, Any]) -> Optional[float]:
    open_w = float(sr.get("opening_win") or 0.0)
    live_w = float(sr.get("live_win") or 0.0)
    if open_w > 1.0 and live_w > 1.0:
        return round(((open_w / live_w) - 1.0) * 100.0, 2)
    mf = sr.get("market_fluc")
    if isinstance(mf, dict) and mf.get("fluc_pct") is not None:
        return round(float(mf["fluc_pct"]), 2)
    return None


def _is_runner_debutant(sr: Dict[str, Any]) -> bool:
    cs = sr.get("career_starts")
    if bool(sr.get("is_debutant")) or (cs is not None and int(cs) == 0):
        return True
    if cs is None:
        hist = sr.get("recent_history") or []
        l20 = str(sr.get("last_twenty_starts") or "")
        if not hist and not re.search(r"[0-9]", l20):
            return True
    return False


def compute_residual_alpha_and_clv_diagnostics(
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Cycle 29 strictly read-only Residual-Alpha, CLV, IRLS ΔLL, Drift-Bucket, and
    Debutant-Centered / Within-Race Z-Scored Composite diagnostic across locked settled races.
    """
    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    settle_by_id = {
        str(s.get("race_id") or s.get("settlement_id") or ""): s
        for s in settlements
        if s.get("kind") == "race"
    }

    # Build clean list of settled races in range
    race_records: List[Dict[str, Any]] = []
    all_factor_keys: set[str] = set()
    pop_factor_vals: Dict[str, List[float]] = {}
    pop_populated_vals: Dict[str, List[float]] = {}

    for rid, r in sorted(race_by_id.items()):
        rdate = str(r.get("date") or "")[:10]
        if not _race_in_range(rdate, start_date, end_date):
            continue
        s = settle_by_id.get(rid)
        active = _get_active_runners(r)
        winners = _get_winner_numbers(r, s)
        if not active or not winners:
            continue
        odds = [float(sr.get("live_win") or 0.0) for sr in active]
        if sum(1 for o in odds if o > 1.0) < 2:
            continue
        p_nv = devig_proportional(odds)
        fsp = r.get("final_sp_by_runner") or {}

        runner_rows: List[Dict[str, Any]] = []
        raw_comps: List[float] = []
        for sr, o, pnv in zip(active, odds, p_nv):
            rn = int(sr.get("runner_number") or 0)
            y = 1.0 if rn in winners else 0.0
            sp_raw = fsp.get(str(rn)) if str(rn) in fsp else fsp.get(rn)
            sp_val = float(sp_raw) if sp_raw is not None and float(sp_raw) > 1.0 else None
            clv_sp = ((o / sp_val) - 1.0) if (sp_val is not None and o > 1.0) else None
            comp = sr.get("locked_composite_score")
            if comp is None:
                comp = sr.get("composite_score")
            comp_f = float(comp) if comp is not None else 50.0
            raw_comps.append(comp_f)

            aud = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
            f_scores: Dict[str, float] = {}
            f_weights: Dict[str, float] = {}
            f_pop: Dict[str, bool] = {}
            for a in aud:
                if not isinstance(a, dict):
                    continue
                k = str(a.get("key") or "").strip()
                if not k or a.get("score") is None:
                    continue
                sc = float(a["score"])
                wt = float(a.get("weight") or 0.0)
                has_d = bool(a.get("has_data", True))
                f_scores[k] = sc
                f_weights[k] = wt
                f_pop[k] = has_d
                all_factor_keys.add(k)
                pop_factor_vals.setdefault(k, []).append(sc)
                if has_d:
                    pop_populated_vals.setdefault(k, []).append(sc)

            unweighted = statistics.mean(f_scores.values()) if f_scores else comp_f / 10.0
            runner_rows.append(
                {
                    "sr": sr,
                    "rn": rn,
                    "live_win": o,
                    "opening_win": float(sr.get("opening_win") or 0.0),
                    "final_sp": sp_val,
                    "clv_sp": clv_sp,
                    "fluc_pct": _extract_runner_fluc_pct(sr),
                    "p_nv": pnv,
                    "y": y,
                    "resid": y - pnv,
                    "comp_raw": comp_f,
                    "comp_unweighted": unweighted,
                    "is_debutant": _is_runner_debutant(sr),
                    "f_scores": f_scores,
                    "f_weights": f_weights,
                    "f_pop": f_pop,
                }
            )

        # Within-race z-score of raw composite
        c_mean = statistics.mean(raw_comps)
        c_std = statistics.pstdev(raw_comps) if len(raw_comps) > 1 else 0.0
        for row in runner_rows:
            row["comp_z"] = ((row["comp_raw"] - c_mean) / c_std) if c_std > 1e-9 else 0.0

        race_records.append(
            {
                "race_id": rid,
                "date": rdate,
                "winners": set(winners),
                "runners": runner_rows,
            }
        )

    # Population means per factor over POPULATED runners (fallback to all values) so missing/debutant = 0.0 neutral
    pop_means = {
        k: statistics.mean(pop_populated_vals[k]) if pop_populated_vals.get(k) else statistics.mean(v)
        for k, v in pop_factor_vals.items()
        if v
    }

    # --- 1) Per-factor + Composite Residual-Alpha IC, CLV corr, & IRLS ΔLL ---
    metric_keys = sorted(all_factor_keys) + ["_composite_raw", "_composite_unweighted", "_composite_within_race_z"]
    per_factor_out: Dict[str, Any] = {}

    def _get_val(row: Dict[str, Any], key: str) -> Optional[float]:
        if key == "_composite_raw":
            return row["comp_raw"]
        if key == "_composite_unweighted":
            return row["comp_unweighted"]
        if key == "_composite_within_race_z":
            return row["comp_z"]
        return row["f_scores"].get(key)

    for mk in metric_keys:
        race_ic_y: List[float] = []
        race_ic_resid: List[float] = []
        race_rank_ic_y: List[float] = []
        race_rank_ic_resid: List[float] = []
        race_clv_corr: List[float] = []
        pooled_x_clv: List[float] = []
        pooled_clv: List[float] = []

        irls_ys: List[float] = []
        irls_offs: List[float] = []
        irls_raw_xs: List[float] = []

        for rr in race_records:
            xs: List[float] = []
            ys: List[float] = []
            resids: List[float] = []
            clv_xs: List[float] = []
            clv_ys: List[float] = []
            for row in rr["runners"]:
                val = _get_val(row, mk)
                if val is None:
                    continue
                xs.append(val)
                ys.append(row["y"])
                resids.append(row["resid"])
                pc = max(1e-4, min(1.0 - 1e-4, row["p_nv"]))
                irls_ys.append(row["y"])
                irls_offs.append(math.log(pc / (1.0 - pc)))
                irls_raw_xs.append(val)
                if row["clv_sp"] is not None:
                    clv_xs.append(val)
                    clv_ys.append(row["clv_sp"])
                    pooled_x_clv.append(val)
                    pooled_clv.append(row["clv_sp"])

            if len(xs) >= 3:
                cy = _pearson_corr(xs, ys)
                cr = _pearson_corr(xs, resids)
                ry = _spearman_corr(xs, ys)
                rr_ic = _spearman_corr(xs, resids)
                if cy is not None:
                    race_ic_y.append(cy)
                if cr is not None:
                    race_ic_resid.append(cr)
                if ry is not None:
                    race_rank_ic_y.append(ry)
                if rr_ic is not None:
                    race_rank_ic_resid.append(rr_ic)
            if len(clv_xs) >= 3:
                cc = _pearson_corr(clv_xs, clv_ys)
                if cc is not None:
                    race_clv_corr.append(cc)

        # Standardize x globally for interpretable IRLS beta (per +1 SD)
        if irls_raw_xs:
            mx = statistics.mean(irls_raw_xs)
            sx = statistics.pstdev(irls_raw_xs) if len(irls_raw_xs) > 1 else 0.0
            irls_zs = [((x - mx) / sx) if sx > 1e-12 else 0.0 for x in irls_raw_xs]
        else:
            irls_zs = []
        irls_res = fit_logistic_offset_irls(irls_ys, irls_offs, irls_zs)

        def _mean_and_t(vals: List[float]) -> Tuple[Optional[float], Optional[float]]:
            if not vals:
                return None, None
            m = statistics.mean(vals)
            if len(vals) < 2:
                return round(m, 4), None
            sd = statistics.stdev(vals)
            t = (m / (sd / math.sqrt(len(vals)))) if sd > 1e-12 else None
            return round(m, 4), (round(t, 3) if t is not None else None)

        m_ic_y, _ = _mean_and_t(race_ic_y)
        m_ic_r, t_ic_r = _mean_and_t(race_ic_resid)
        m_ric_y, _ = _mean_and_t(race_rank_ic_y)
        m_ric_r, t_ric_r = _mean_and_t(race_rank_ic_resid)
        m_clv_wr, _ = _mean_and_t(race_clv_corr)
        p_clv = _pearson_corr(pooled_x_clv, pooled_clv)
        r_clv = _spearman_corr(pooled_x_clv, pooled_clv)

        per_factor_out[mk] = {
            "n_runners": len(irls_ys),
            "races_with_variance": len(race_ic_resid),
            "within_race_ic_y": m_ic_y,
            "within_race_ic_residual": m_ic_r,
            "within_race_ic_residual_t": t_ic_r,
            "within_race_rank_ic_y": m_ric_y,
            "within_race_rank_ic_residual": m_ric_r,
            "within_race_rank_ic_residual_t": t_ric_r,
            "within_race_corr_clv_sp": m_clv_wr,
            "pooled_corr_clv_sp": round(p_clv, 4) if p_clv is not None else None,
            "pooled_rank_ic_clv_sp": round(r_clv, 4) if r_clv is not None else None,
            "irls_beta": irls_res["beta"],
            "irls_se": irls_res["se_beta"],
            "irls_z": irls_res["z_stat"],
            "irls_delta_ll": irls_res["delta_ll"],
        }

    # --- 2) market_fluc longshot %-ratio inflation & SP mean-reversion audit ---
    mf_bands: Dict[str, Dict[str, Any]] = {
        "lt_5": {"n": 0, "ge_9_5": 0, "clv_vals": []},
        "5_to_15": {"n": 0, "ge_9_5": 0, "clv_vals": []},
        "15_to_50": {"n": 0, "ge_9_5": 0, "clv_vals": []},
        "ge_50": {"n": 0, "ge_9_5": 0, "clv_vals": []},
    }
    mf_high_clv: List[float] = []
    mf_low_clv: List[float] = []
    for rr in race_records:
        for row in rr["runners"]:
            mf_sc = row["f_scores"].get("market_fluc")
            if mf_sc is None:
                continue
            ow = row["opening_win"] if row["opening_win"] > 1.0 else row["live_win"]
            bkey = "lt_5" if ow < 5.0 else ("5_to_15" if ow < 15.0 else ("15_to_50" if ow < 50.0 else "ge_50"))
            mf_bands[bkey]["n"] += 1
            if mf_sc >= 9.5:
                mf_bands[bkey]["ge_9_5"] += 1
                if row["clv_sp"] is not None:
                    mf_bands[bkey]["clv_vals"].append(row["clv_sp"] * 100.0)
            if row["clv_sp"] is not None:
                if mf_sc >= 8.0:
                    mf_high_clv.append(row["clv_sp"] * 100.0)
                elif mf_sc <= 3.0:
                    mf_low_clv.append(row["clv_sp"] * 100.0)

    market_fluc_audit = {
        "by_opening_odds_band": {
            bk: {
                "n": bv["n"],
                "score_ge_9_5_count": bv["ge_9_5"],
                "score_ge_9_5_pct": round((bv["ge_9_5"] / bv["n"]) * 100.0, 2) if bv["n"] else 0.0,
                "ge_9_5_mean_clv_sp_pct": round(statistics.mean(bv["clv_vals"]), 2) if bv["clv_vals"] else None,
            }
            for bk, bv in mf_bands.items()
        },
        "score_ge_8_mean_clv_sp_pct": round(statistics.mean(mf_high_clv), 2) if mf_high_clv else None,
        "score_ge_8_n": len(mf_high_clv),
        "score_le_3_mean_clv_sp_pct": round(statistics.mean(mf_low_clv), 2) if mf_low_clv else None,
        "score_le_3_n": len(mf_low_clv),
    }

    # --- 3) Anti-drift / market-fluc bucket split on nve_gt_0 selections (λ=0.85) ---
    drift_buckets: Dict[str, Dict[str, Any]] = {
        k: {"bets": 0, "wins": 0, "staked": 0.0, "returned": 0.0, "clv_sp_pcts": []}
        for k in ("drifting_le_neg15pct", "flat_neg15_to_pos15pct", "firming_ge_pos15pct", "unknown_open")
    }
    for rr in race_records:
        runners = rr["runners"]
        p_mkt = [row["p_nv"] for row in runners]
        comps = [row["comp_raw"] for row in runners]
        p_blend = compute_convex_probs_from_mkt(comps, p_mkt, lam=0.85)
        cands = []
        for row, pm, pb in zip(runners, p_mkt, p_blend):
            o = row["live_win"]
            if MIN_WIN_ODDS <= o <= MAX_WIN_ODDS_V2_0 and pm > 1e-9:
                nve = pb / pm - 1.0
                if nve > 1e-9:
                    cands.append((row, nve))
        if not cands:
            continue
        chosen_row, _ = max(cands, key=lambda c: (c[1], c[0]["comp_raw"]))
        fp = chosen_row["fluc_pct"]
        if fp is None:
            bkey = "unknown_open"
        elif fp <= -15.0:
            bkey = "drifting_le_neg15pct"
        elif fp >= 15.0:
            bkey = "firming_ge_pos15pct"
        else:
            bkey = "flat_neg15_to_pos15pct"
        b = drift_buckets[bkey]
        b["bets"] += 1
        b["staked"] += 10.0
        settle_o = chosen_row["final_sp"] or chosen_row["live_win"]
        if chosen_row["rn"] in rr["winners"]:
            b["wins"] += 1
            b["returned"] += round(10.0 * settle_o / max(1, len(rr["winners"])), 2)
        if chosen_row["clv_sp"] is not None:
            b["clv_sp_pcts"].append(chosen_row["clv_sp"] * 100.0)

    drift_buckets_out: Dict[str, Any] = {}
    for bk, bv in drift_buckets.items():
        net = round(bv["returned"] - bv["staked"], 2)
        clvs = bv["clv_sp_pcts"]
        drift_buckets_out[bk] = {
            "bets": bv["bets"],
            "wins": bv["wins"],
            "strike_rate_pct": round((bv["wins"] / bv["bets"]) * 100.0, 2) if bv["bets"] else None,
            "staked": round(bv["staked"], 2),
            "returned": round(bv["returned"], 2),
            "net_profit": net,
            "pot_pct": round((net / bv["staked"]) * 100.0, 2) if bv["staked"] > 0 else None,
            "avg_clv_sp_pct": round(statistics.mean(clvs), 2) if clvs else None,
            "median_clv_sp_pct": round(statistics.median(clvs), 2) if clvs else None,
            "clv_n": len(clvs),
        }

    # --- 4) Debutant-centered & within-race z-scored composite simulation at λ = 0.85 and 0.90 ---
    deb_raw_vals: List[float] = []
    raced_raw_vals: List[float] = []
    deb_pop_vals: List[float] = []
    raced_pop_vals: List[float] = []
    deb_z_vals: List[float] = []
    raced_z_vals: List[float] = []

    sim_by_lambda: Dict[str, Dict[str, List[float]]] = {
        "0.85": {"curr": [], "pop": [], "wr_z": [], "mkt": []},
        "0.90": {"curr": [], "pop": [], "wr_z": [], "mkt": []},
    }

    for rr in race_records:
        runners = rr["runners"]
        p_mkt = [row["p_nv"] for row in runners]
        ys = [row["y"] for row in runners]
        curr_comps = [row["comp_raw"] for row in runners]

        # Population-mean centered composite:
        # For each factor k on a runner: if has_data is False (missing/debutant neutral), centered contribution = 0.0;
        # else (score - pop_mean[k]). Re-weighted with the runner's exact factor weights, scaled around 50.0.
        pop_comps: List[float] = []
        for row in runners:
            w_sum = 0.0
            delta_sum = 0.0
            for k, sc in row["f_scores"].items():
                w = row["f_weights"].get(k, 0.0)
                if w <= 0.0:
                    continue
                w_sum += w
                if row["f_pop"].get(k, True):
                    delta_sum += w * (sc - pop_means.get(k, 5.0))
            pop_c = 50.0 + (10.0 * (delta_sum / w_sum)) if w_sum > 0.0 else 50.0
            pop_comps.append(pop_c)

        # Within-race z-scored version of pop-centered composite (scaled to mean 50, std 10 per race)
        pm = statistics.mean(pop_comps)
        ps = statistics.pstdev(pop_comps) if len(pop_comps) > 1 else 0.0
        wr_z_comps = [(50.0 + 10.0 * (c - pm) / ps) if ps > 1e-9 else 50.0 for c in pop_comps]

        for row, rc, pc_val, zc_val in zip(runners, curr_comps, pop_comps, wr_z_comps):
            if row["is_debutant"]:
                deb_raw_vals.append(rc)
                deb_pop_vals.append(pc_val)
                deb_z_vals.append(zc_val)
            else:
                raced_raw_vals.append(rc)
                raced_pop_vals.append(pc_val)
                raced_z_vals.append(zc_val)

        for lam_str, lam_val in (("0.85", 0.85), ("0.90", 0.90)):
            p_curr = compute_convex_probs_from_mkt(curr_comps, p_mkt, lam=lam_val)
            p_pop = compute_convex_probs_from_mkt(pop_comps, p_mkt, lam=lam_val)
            p_wrz = compute_convex_probs_from_mkt(wr_z_comps, p_mkt, lam=lam_val)
            for y, pc0, pp0, pz0, pm0 in zip(ys, p_curr, p_pop, p_wrz, p_mkt):
                for bucket_key, prob in (("curr", pc0), ("pop", pp0), ("wr_z", pz0), ("mkt", pm0)):
                    clipped = max(1e-3, min(1.0 - 1e-3, prob))
                    sim_by_lambda[lam_str][bucket_key].append(
                        -(y * math.log(clipped) + (1.0 - y) * math.log(1.0 - clipped))
                    )

    centered_sim_out: Dict[str, Any] = {
        "n_races": len(race_records),
        "debutant_gap_before_after": {
            "debutant_n": len(deb_raw_vals),
            "raced_n": len(raced_raw_vals),
            "raw_delta_deb_minus_raced": round(statistics.mean(deb_raw_vals) - statistics.mean(raced_raw_vals), 3)
            if (deb_raw_vals and raced_raw_vals)
            else None,
            "pop_centered_delta_deb_minus_raced": round(statistics.mean(deb_pop_vals) - statistics.mean(raced_pop_vals), 3)
            if (deb_pop_vals and raced_pop_vals)
            else None,
            "within_race_z_delta_deb_minus_raced": round(statistics.mean(deb_z_vals) - statistics.mean(raced_z_vals), 3)
            if (deb_z_vals and raced_z_vals)
            else None,
        },
        "by_lambda": {},
    }
    for lam_str, bdict in sim_by_lambda.items():
        if not bdict["curr"]:
            centered_sim_out["by_lambda"][lam_str] = {"n_runners": 0}
            continue
        ll_c = statistics.mean(bdict["curr"])
        ll_p = statistics.mean(bdict["pop"])
        ll_z = statistics.mean(bdict["wr_z"])
        ll_m = statistics.mean(bdict["mkt"])
        centered_sim_out["by_lambda"][lam_str] = {
            "n_runners": len(bdict["curr"]),
            "ll_current_uncentered": round(ll_c, 6),
            "ll_pop_mean_centered": round(ll_p, 6),
            "delta_ll_pop_centered_vs_current": round(ll_p - ll_c, 6),
            "ll_within_race_zscored": round(ll_z, 6),
            "delta_ll_within_race_z_vs_current": round(ll_z - ll_c, 6),
            "ll_market_only": round(ll_m, 6),
        }

    return {
        "n_races": len(race_records),
        "n_runners": sum(len(rr["runners"]) for rr in race_records),
        "per_factor_residual_alpha_and_clv": per_factor_out,
        "market_fluc_inflation_audit": market_fluc_audit,
        "nve_gt_0_drift_bucket_split": drift_buckets_out,
        "debutant_centered_composite_sim": centered_sim_out,
    }


# ---------------------------------------------------------------------------
# 3b. Cycle 30 Read-Only v2.1-Shadow Side-by-Side Evaluator (0 Live Impact)
# ---------------------------------------------------------------------------


def _sum_tattersalls_deduction(scratched_runners: Optional[Sequence[Dict[str, Any]]]) -> float:
    total_ded = 0.0
    for sr in scratched_runners or []:
        if not isinstance(sr, dict):
            continue
        raw = sr.get("win_deduction")
        if raw is None:
            raw = sr.get("win_deduction_cents")
        if raw is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if val <= 0.0:
            continue
        if val > 1.0:
            val = val / 100.0
        total_ded += val
    return min(0.75, max(0.0, total_ded))


def score_v21_prob_delta_fluc(
    opening_win: float,
    live_win: float,
    scratched_runners: Optional[Sequence[Dict[str, Any]]] = None,
) -> float:
    """
    Bounded implied-probability delta score for market_fluc centered at 5.0.
    Eliminates longshot %-ratio inflation ($61 -> $26 = +2.2pp -> 5.88 instead of 10.0)
    while preserving Tattersalls profit-only deduction adjustment on opening_win.
    """
    if opening_win <= 1.0 or live_win <= 1.0:
        return 5.0
    ded = _sum_tattersalls_deduction(scratched_runners)
    adj_open = max(1.01, 1.0 + (opening_win - 1.0) * (1.0 - ded)) if ded > 0.0 else opening_win
    dp = (1.0 / live_win) - (1.0 / adj_open)
    return round(max(2.0, min(8.5, 5.0 + dp * 40.0)), 3)


def _shadow_classify_pace(runner: Dict[str, Any]) -> str:
    raw_label = str(runner.get("speedmap_label") or runner.get("running_style") or "").strip().lower()
    norm = re.sub(r"\s+", " ", raw_label)
    sp_raw = runner.get("settling_position")
    sp: Optional[float] = None
    if sp_raw is not None:
        try:
            sp = float(sp_raw)
        except (TypeError, ValueError):
            sp = None

    if norm:
        if any(k in norm for k in ("lead", "front")):
            return "leader"
        if any(k in norm for k in ("backmarker", "off midfield", "off-midfield", "closer", "rear", "tail", "back")):
            return "closer"
        if any(k in norm for k in ("pace", "handy")):
            return "on_pace"
        if "mid" in norm:
            return "midfield"

    if sp is not None:
        if sp <= 1.5:
            return "leader"
        if sp <= 3.0:
            return "on_pace"
        if sp >= 6.0:
            return "closer"
        return "midfield"

    return "none"


def score_v21_damped_pace(runner: Dict[str, Any], active_runners: Sequence[Dict[str, Any]]) -> float:
    """
    Damped speedmap_pace shadow score: counts On-Pace/Pace early speed pressure alongside
    Leader/Front runners and compresses sole-leader 8.2 -> 6.0 while neutralizing contested pace.
    """
    r_cls = _shadow_classify_pace(runner)
    if r_cls == "none":
        return 5.0
    classes = [_shadow_classify_pace(sr) for sr in active_runners]
    leader_cnt = sum(1 for c in classes if c == "leader")
    on_pace_cnt = sum(1 for c in classes if c == "on_pace")
    eff_speed = leader_cnt + 0.5 * on_pace_cnt

    try:
        barrier = int(runner.get("barrier") or 0)
    except (TypeError, ValueError):
        barrier = 0
    field_size = len(active_runners)

    if r_cls == "leader" and eff_speed <= 1.5:
        return 6.0
    if eff_speed >= 3.0:
        if r_cls == "leader":
            return 4.6
        if r_cls == "on_pace":
            return 4.9
        if r_cls == "closer":
            return 5.8
        return 5.3
    if r_cls == "leader":
        return 5.5
    if r_cls == "on_pace":
        return 5.2 if (barrier >= 10 and field_size >= 10) else 5.4
    return 5.0


def _recompose_shadow_composite(
    row: Dict[str, Any],
    *,
    score_overrides: Optional[Dict[str, float]] = None,
    zero_weight_keys: Optional[Sequence[str]] = None,
) -> float:
    f_scores: Dict[str, float] = row["f_scores"]
    f_weights: Dict[str, float] = row["f_weights"]
    base_comp = float(row["comp_raw"])
    if not f_scores or not f_weights:
        return base_comp
    zero_set = set(zero_weight_keys or ())
    overrides = score_overrides or {}

    base_w = 0.0
    base_ws = 0.0
    shad_w = 0.0
    shad_ws = 0.0
    for k, sc in f_scores.items():
        w = float(f_weights.get(k) or 0.0)
        if w <= 0.0:
            continue
        base_w += w
        base_ws += w * sc
        if k in zero_set:
            continue
        shad_w += w
        shad_ws += w * float(overrides.get(k, sc))

    if base_w <= 0.0 or shad_w <= 0.0:
        return base_comp
    base_rec = 10.0 * (base_ws / base_w)
    shad_rec = 10.0 * (shad_ws / shad_w)
    return max(0.0, min(100.0, base_comp + (shad_rec - base_rec)))


def _eval_v21_shadow_variant(
    race_records: List[Dict[str, Any]],
    *,
    comp_key: str,
    devig_mode: str,
    lam: float,
    baseline_per_race_ll: Optional[List[float]] = None,
    n_boot: int = 1000,
    seed: int = 20270102,
) -> Tuple[Dict[str, Any], List[float]]:
    all_ll: List[float] = []
    all_br: List[float] = []
    per_race_ll: List[float] = []

    nve_bets = 0
    nve_wins = 0
    nve_staked = 0.0
    nve_ret = 0.0
    nve_clvs: List[float] = []

    drift_buckets: Dict[str, Dict[str, Any]] = {
        "firming_ge_pos15pct": {"bets": 0, "wins": 0, "staked": 0.0, "returned": 0.0, "clvs": []},
        "flat_neg15_to_pos15pct": {"bets": 0, "wins": 0, "staked": 0.0, "returned": 0.0, "clvs": []},
        "drifting_le_neg15pct": {"bets": 0, "wins": 0, "staked": 0.0, "returned": 0.0, "clvs": []},
    }

    for rr in race_records:
        runners = rr["runners"]
        comps = [float(row[comp_key]) for row in runners]
        p_mkt = rr["p_mkt_by_devig"][devig_mode]
        p_blend = compute_convex_probs_from_mkt(comps, p_mkt, lam=lam)

        race_lls: List[float] = []
        for row, pb in zip(runners, p_blend):
            pc = max(1e-3, min(1.0 - 1e-3, pb))
            y = row["y"]
            ll_i = -(y * math.log(pc) + (1.0 - y) * math.log(1.0 - pc))
            race_lls.append(ll_i)
            all_ll.append(ll_i)
            all_br.append((pb - y) ** 2)
        per_race_ll.append(sum(race_lls) / len(race_lls))

        cands: List[Tuple[Dict[str, Any], float, float]] = []
        for row, pb, pm in zip(runners, p_blend, p_mkt):
            o = row["live_win"]
            if MIN_WIN_ODDS <= o <= MAX_WIN_ODDS_V2_0 and pm > 1e-9:
                nve = (pb / pm) - 1.0
                if nve > 1e-9:
                    cands.append((row, nve, float(row[comp_key])))
        if cands:
            chosen_row, _, _ = max(cands, key=lambda c: (c[1], c[2]))
            settle_o = chosen_row["final_sp"] if chosen_row["final_sp"] is not None else chosen_row["live_win"]
            stake = 10.0
            nve_bets += 1
            nve_staked += stake
            won = chosen_row["rn"] in rr["winners"]
            ret = round(stake * settle_o / max(1, len(rr["winners"])), 2) if won else 0.0
            if won:
                nve_wins += 1
                nve_ret += ret
            if chosen_row["clv_sp"] is not None:
                nve_clvs.append(chosen_row["clv_sp"] * 100.0)

            fp = chosen_row["fluc_pct"]
            if fp is not None:
                if fp >= 15.0:
                    bk = "firming_ge_pos15pct"
                elif fp <= -15.0:
                    bk = "drifting_le_neg15pct"
                else:
                    bk = "flat_neg15_to_pos15pct"
                b = drift_buckets[bk]
                b["bets"] += 1
                b["staked"] += stake
                if won:
                    b["wins"] += 1
                    b["returned"] += ret
                if chosen_row["clv_sp"] is not None:
                    b["clvs"].append(chosen_row["clv_sp"] * 100.0)

    net = round(nve_ret - nve_staked, 2)
    drift_out: Dict[str, Any] = {}
    for bk, bv in drift_buckets.items():
        b_net = round(bv["returned"] - bv["staked"], 2)
        drift_out[bk] = {
            "bets": bv["bets"],
            "wins": bv["wins"],
            "pot_pct": round((b_net / bv["staked"]) * 100.0, 2) if bv["staked"] > 0 else None,
            "avg_clv_sp_pct": round(statistics.mean(bv["clvs"]), 2) if bv["clvs"] else None,
        }

    if baseline_per_race_ll is not None and len(baseline_per_race_ll) == len(per_race_ll):
        deltas = [a - b for a, b in zip(per_race_ll, baseline_per_race_ll)]
        ci = paired_bootstrap_ci(deltas, n_boot=n_boot, seed=seed)
    else:
        ci = {"mean": 0.0, "ci95_low": 0.0, "ci95_high": 0.0, "significant_95": False}

    summary = {
        "devig": devig_mode,
        "lambda": lam,
        "n_races": len(race_records),
        "n_runners": len(all_ll),
        "all_runner_log_loss": round(sum(all_ll) / len(all_ll), 5) if all_ll else None,
        "all_runner_brier": round(sum(all_br) / len(all_br), 5) if all_br else None,
        "delta_ll_vs_v20": ci["mean"],
        "delta_ll_ci95_low": ci["ci95_low"],
        "delta_ll_ci95_high": ci["ci95_high"],
        "significant_vs_v20": ci["significant_95"],
        "nve_gt_0": {
            "bets": nve_bets,
            "wins": nve_wins,
            "strike_rate_pct": round((nve_wins / nve_bets) * 100.0, 2) if nve_bets else None,
            "staked": round(nve_staked, 2),
            "returned": round(nve_ret, 2),
            "net_profit": net,
            "pot_pct": round((net / nve_staked) * 100.0, 2) if nve_staked > 0 else None,
            "avg_clv_sp_pct": round(statistics.mean(nve_clvs), 2) if nve_clvs else None,
            "clv_n": len(nve_clvs),
        },
        "drift_bucket_split": drift_out,
    }
    return summary, per_race_ll


def compute_v21_shadow_comparison(
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    exotic_gammas: Sequence[float] = (1.00, 0.85, 0.80),
    n_boot: int = 1000,
    seed: int = 20270102,
) -> Dict[str, Any]:
    """
    Cycle 30 strictly read-only v2.1-shadow side-by-side comparison vs live v2.0 (λ=0.85, proportional devig).
    Evaluates:
      1) v21_prob_delta_fluc & v21_no_fluc
      2) v21_damped_pace (+ combined prob_delta_fluc + damped_pace)
      3) v21_devig_lambda (Power & Shin devig at λ=0.85 and 0.90, baseline & combined)
      4) exotics_shadow (Exacta & Trifecta Harville γ=1.00 vs 0.85, 0.80 log-loss, div calibration & ROI)
    """
    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    settle_by_id = {
        str(s.get("race_id") or s.get("settlement_id") or ""): s
        for s in settlements
        if s.get("kind") == "race"
    }

    race_records: List[Dict[str, Any]] = []
    for rid, r in sorted(race_by_id.items()):
        rdate = str(r.get("date") or "")[:10]
        if not _race_in_range(rdate, start_date, end_date):
            continue
        s = settle_by_id.get(rid)
        active = _get_active_runners(r)
        winners = _get_winner_numbers(r, s)
        if not active or not winners:
            continue
        odds = [float(sr.get("live_win") or 0.0) for sr in active]
        if sum(1 for o in odds if o > 1.0) < 2:
            continue

        p_prop = devig_proportional(odds)
        p_pow, _ = devig_power(odds)
        p_shin, _ = devig_shin(odds)
        fsp = r.get("final_sp_by_runner") or {}
        scratched = r.get("scratched_runners") or []

        runner_rows: List[Dict[str, Any]] = []
        for sr, o in zip(active, odds):
            rn = int(sr.get("runner_number") or 0)
            y = 1.0 if rn in winners else 0.0
            sp_raw = fsp.get(str(rn)) if str(rn) in fsp else fsp.get(rn)
            sp_val = float(sp_raw) if sp_raw is not None and float(sp_raw) > 1.0 else None
            clv_sp = ((o / sp_val) - 1.0) if (sp_val is not None and o > 1.0) else None
            comp = sr.get("locked_composite_score")
            if comp is None:
                comp = sr.get("composite_score")
            comp_raw = float(comp) if comp is not None else 50.0

            aud = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
            f_scores: Dict[str, float] = {}
            f_weights: Dict[str, float] = {}
            for a in aud:
                if not isinstance(a, dict):
                    continue
                k = str(a.get("key") or "").strip()
                if not k or a.get("score") is None:
                    continue
                f_scores[k] = float(a["score"])
                f_weights[k] = float(a.get("weight") or 0.0)

            open_w = float(sr.get("opening_win") or 0.0)
            fluc_v21 = score_v21_prob_delta_fluc(open_w, o, scratched)
            pace_v21 = score_v21_damped_pace(sr, active)

            row: Dict[str, Any] = {
                "rn": rn,
                "live_win": o,
                "opening_win": open_w,
                "final_sp": sp_val,
                "clv_sp": clv_sp,
                "fluc_pct": _extract_runner_fluc_pct(sr),
                "y": y,
                "comp_raw": comp_raw,
                "f_scores": f_scores,
                "f_weights": f_weights,
            }
            row["comp_prob_delta_fluc"] = _recompose_shadow_composite(row, score_overrides={"market_fluc": fluc_v21})
            row["comp_no_fluc"] = _recompose_shadow_composite(row, zero_weight_keys=("market_fluc",))
            row["comp_damped_pace"] = _recompose_shadow_composite(row, score_overrides={"speedmap_pace": pace_v21})
            row["comp_combined"] = _recompose_shadow_composite(
                row,
                score_overrides={"market_fluc": fluc_v21, "speedmap_pace": pace_v21},
            )
            runner_rows.append(row)

        race_records.append(
            {
                "race_id": rid,
                "date": rdate,
                "race": r,
                "settlement": s,
                "winners": set(winners),
                "runners": runner_rows,
                "p_mkt_by_devig": {
                    "proportional": p_prop,
                    "power": p_pow,
                    "shin": p_shin,
                },
            }
        )

    if not race_records:
        return {
            "n_races": 0,
            "n_runners": 0,
            "variants": {},
            "v21_devig_lambda": {},
            "exotics_shadow": {"exacta": [], "trifecta": []},
        }

    base_summary, base_ll = _eval_v21_shadow_variant(
        race_records,
        comp_key="comp_raw",
        devig_mode="proportional",
        lam=0.85,
        baseline_per_race_ll=None,
        n_boot=n_boot,
        seed=seed,
    )
    variants: Dict[str, Any] = {"v20_live_baseline": base_summary}
    for name, ckey in (
        ("v21_prob_delta_fluc", "comp_prob_delta_fluc"),
        ("v21_no_fluc", "comp_no_fluc"),
        ("v21_damped_pace", "comp_damped_pace"),
        ("v21_prob_delta_plus_damped_pace", "comp_combined"),
    ):
        variants[name], _ = _eval_v21_shadow_variant(
            race_records,
            comp_key=ckey,
            devig_mode="proportional",
            lam=0.85,
            baseline_per_race_ll=base_ll,
            n_boot=n_boot,
            seed=seed,
        )

    devig_lambda_out: Dict[str, Any] = {}
    for name, ckey, dmode, lam_v in (
        ("power_lam085", "comp_raw", "power", 0.85),
        ("power_lam090", "comp_raw", "power", 0.90),
        ("shin_lam085", "comp_raw", "shin", 0.85),
        ("shin_lam090", "comp_raw", "shin", 0.90),
        ("combined_power_lam090", "comp_combined", "power", 0.90),
        ("combined_shin_lam090", "comp_combined", "shin", 0.90),
    ):
        devig_lambda_out[name], _ = _eval_v21_shadow_variant(
            race_records,
            comp_key=ckey,
            devig_mode=dmode,
            lam=lam_v,
            baseline_per_race_ll=base_ll,
            n_boot=n_boot,
            seed=seed,
        )

    # --- Exotics Shadow: Exacta (top-2, takeout=0.82) & Trifecta (top-3, takeout=0.79) across γ ∈ (1.00, 0.85, 0.80) ---
    ex_specs = {
        "exacta": {"order_len": 2, "takeout": 0.82, "gate4_min_div": 8.0, "default_box_n": 2},
        "trifecta": {"order_len": 3, "takeout": 0.79, "gate4_min_div": 25.0, "default_box_n": 4},
    }
    ex_acc: Dict[str, Dict[float, Dict[str, Any]]] = {
        ek: {
            float(g): {
                "ll": [],
                "log_err": [],
                "bets": 0,
                "hits": 0,
                "staked": 0.0,
                "returned": 0.0,
            }
            for g in exotic_gammas
        }
        for ek in ("exacta", "trifecta")
    }

    for rr in race_records:
        r = rr["race"]
        s = rr["settlement"] or {}
        runners = rr["runners"]
        if len(runners) < 2:
            continue
        p_v20 = compute_convex_probs_from_mkt(
            [row["comp_raw"] for row in runners],
            rr["p_mkt_by_devig"]["proportional"],
            lam=0.85,
        )
        probs = {
            int(row["rn"]): max(0.004, min(0.95, p))
            for row, p in zip(runners, p_v20)
            if int(row["rn"]) > 0 and p > 0.0
        }
        ranked_rns = [int(row["rn"]) for row, _ in sorted(zip(runners, p_v20), key=lambda x: x[1], reverse=True)]

        top4_order = [int(x) for x in (s.get("top4_order") or []) if int(x or 0) > 0]
        if len(top4_order) < 2:
            res_sorted = sorted(
                [res for res in (r.get("results") or []) if isinstance(res, dict) and int(res.get("position") or 0) > 0],
                key=lambda x: int(x.get("position") or 99),
            )
            top4_order = [int(res["runner_number"]) for res in res_sorted[:4] if int(res.get("runner_number") or 0) > 0]
        if len(top4_order) < 2:
            continue

        divs = r.get("dividends") or {}
        exotics = r.get("exotics") or {}
        for ek, spec in ex_specs.items():
            olen = int(spec["order_len"])
            takeout = float(spec["takeout"])
            if len(top4_order) < olen or len(probs) < olen:
                continue
            win_combo = tuple(top4_order[:olen])
            if not all(rn in probs for rn in win_combo):
                continue

            s_ex = s.get(ek) if isinstance(s.get(ek), dict) else None
            actual_div = float(divs.get(ek) or (s_ex.get("dividend") if s_ex else 0.0) or 0.0)
            if actual_div <= 1.0:
                continue

            # Determine ticket runners (stored ticket runners or top-N box fallback)
            tkt = exotics.get(ek) if isinstance(exotics.get(ek), dict) else None
            tkt_rns: List[int] = []
            if tkt and isinstance(tkt.get("runners"), list):
                tkt_rns = [int(x) for x in tkt["runners"] if int(x or 0) in probs]
            if len(tkt_rns) < olen:
                tkt_rns = ranked_rns[: int(spec["default_box_n"])]
            if len(tkt_rns) < olen:
                continue

            # Build ordered permutations covered by the box (or banker-free top-N box)
            covered_combos: List[Tuple[int, ...]] = []
            if olen == 2:
                for a in tkt_rns:
                    for b in tkt_rns:
                        if a != b:
                            covered_combos.append((a, b))
            else:
                for a in tkt_rns:
                    for b in tkt_rns:
                        if b == a:
                            continue
                        for c in tkt_rns:
                            if c != a and c != b:
                                covered_combos.append((a, b, c))
            if not covered_combos:
                continue

            stake = 10.0
            flexi = stake / len(covered_combos)
            top_combo = tuple(tkt_rns[:olen])
            hit = win_combo in covered_combos

            for g in exotic_gammas:
                gf = float(g)
                p_win = _ordered_combo_prob(probs, win_combo, gamma=gf)
                if p_win <= 1e-12:
                    continue
                acc = ex_acc[ek][gf]
                acc["ll"].append(-math.log(p_win))
                est_win_div = takeout / p_win
                acc["log_err"].append(math.log(est_win_div / actual_div))

                # Gate 4 filter using discounted Harville est_div on the ticket's primary combo
                p_top = _ordered_combo_prob(probs, top_combo, gamma=gf)
                est_top_div = (takeout / p_top) if p_top > 1e-12 else 0.0
                if est_top_div >= float(spec["gate4_min_div"]):
                    acc["bets"] += 1
                    acc["staked"] += stake
                    if hit:
                        acc["hits"] += 1
                        acc["returned"] += round(flexi * actual_div, 2)

    exotics_shadow_out: Dict[str, List[Dict[str, Any]]] = {}
    for ek in ("exacta", "trifecta"):
        base_ll_list = ex_acc[ek].get(1.0, {}).get("ll") or []
        base_ll_mean = statistics.mean(base_ll_list) if base_ll_list else None
        rows_ex: List[Dict[str, Any]] = []
        for g in exotic_gammas:
            gf = float(g)
            acc = ex_acc[ek][gf]
            n_div = len(acc["ll"])
            ll_m = statistics.mean(acc["ll"]) if n_div else None
            le_list = acc["log_err"]
            net_ex = round(acc["returned"] - acc["staked"], 2)
            rows_ex.append(
                {
                    "gamma": gf,
                    "n_dividends": n_div,
                    "winning_combo_log_loss": round(ll_m, 5) if ll_m is not None else None,
                    "delta_ll_vs_gamma100": round(ll_m - base_ll_mean, 5)
                    if (ll_m is not None and base_ll_mean is not None)
                    else None,
                    "mean_div_log_err": round(statistics.mean(le_list), 4) if le_list else None,
                    "rmse_div_log_err": round(math.sqrt(sum(e * e for e in le_list) / len(le_list)), 4)
                    if le_list
                    else None,
                    "shadow_bets": acc["bets"],
                    "shadow_hits": acc["hits"],
                    "shadow_staked": round(acc["staked"], 2),
                    "shadow_returned": round(acc["returned"], 2),
                    "shadow_net_profit": net_ex,
                    "shadow_pot_pct": round((net_ex / acc["staked"]) * 100.0, 2) if acc["staked"] > 0 else None,
                }
            )
        exotics_shadow_out[ek] = rows_ex

    return {
        "n_races": len(race_records),
        "n_runners": sum(len(rr["runners"]) for rr in race_records),
        "variants": variants,
        "v21_devig_lambda": devig_lambda_out,
        "exotics_shadow": exotics_shadow_out,
    }


# ---------------------------------------------------------------------------
# 4. Core Pure In-Memory Audit Engine (100% Mockable, 0 Firestore Writes)
# ---------------------------------------------------------------------------


def _doc_json_bytes(doc: Dict[str, Any]) -> int:
    return len(json.dumps(doc, default=str, separators=(",", ":")).encode("utf-8"))


def _get_winner_numbers(race: Dict[str, Any], settlement: Optional[Dict[str, Any]] = None) -> List[int]:
    winners: List[int] = []
    for res in race.get("results") or []:
        if isinstance(res, dict) and int(res.get("position") or 0) == 1:
            rn = int(res.get("runner_number") or 0)
            if rn > 0 and rn not in winners:
                winners.append(rn)
    if not winners and settlement:
        top4 = settlement.get("top4_order") or []
        if top4:
            winners = [int(top4[0])]
    return winners


def is_runner_mentioned_in_preview(
    preview_text: Any,
    runner_number: int,
    runner_name: Optional[str] = None,
) -> bool:
    """
    Return True iff the displayed preview explicitly mentions `#<runner_number>` as a full
    word-boundary token (preventing `#1` from falsely matching `#11`) or the runner's full name.
    """
    txt = str(preview_text or "").strip()
    if not txt:
        return False
    if runner_number > 0 and re.search(rf"(?<!\d)#{int(runner_number)}\b", txt):
        return True
    clean_name = re.sub(r"\s+", " ", str(runner_name or "")).strip()
    if clean_name and re.search(rf"\b{re.escape(clean_name)}\b", txt, re.IGNORECASE):
        return True
    return False


def _get_active_runners(race: Dict[str, Any]) -> List[Dict[str, Any]]:
    scr = {int(x) for x in (race.get("scratched_numbers") or []) if str(x).isdigit()}
    out = []
    for sr in race.get("scored_runners") or []:
        if not isinstance(sr, dict):
            continue
        rn = int(sr.get("runner_number") or 0)
        if sr.get("is_scratched") or rn in scr:
            continue
        out.append(sr)
    return out


def _get_fav_numbers(active: List[Dict[str, Any]], use_sp: bool, final_sp: Dict[str, Any]) -> List[int]:
    priced: List[Tuple[int, float]] = []
    for sr in active:
        rn = int(sr.get("runner_number") or 0)
        if use_sp:
            raw = final_sp.get(str(rn)) or final_sp.get(rn)
            val = float(raw or 0.0)
        else:
            val = float(sr.get("live_win") or 0.0)
        if val > 1.0:
            priced.append((rn, val))
    if not priced:
        return []
    min_o = min(v for _, v in priced)
    return [rn for rn, v in priced if abs(v - min_o) <= 1e-6]


def run_e2e_audit_from_docs(
    meetings: List[Dict[str, Any]],
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
    *,
    v20_date: str = "2027-01-01",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    show_unmapped_samples: bool = True,
) -> Dict[str, Any]:
    """Run all 6 Domain-9 diagnostic blocks purely in memory (0 Firestore writes)."""
    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    meeting_by_key = {f"{m.get('date')}_{m.get('meeting_slug') or m.get('slug')}": m for m in meetings}

    v20_races = [r for r in races if str(r.get("date") or "")[:10] == v20_date]
    v20_race_settlements = sorted(
        [s for s in settlements if str(s.get("date") or "")[:10] == v20_date and s.get("kind") == "race"],
        key=lambda x: (str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    )
    v20_multis = [
        s
        for s in settlements
        if str(s.get("date") or "")[:10] == v20_date and s.get("kind") in ("meeting_multis", "quaddie")
    ]
    v20_meetings = [m for m in meetings if str(m.get("date") or "")[:10] == v20_date]

    # --- Block 1: Favourite counts (Selections #1 & Top Pick, live & SP, v2.0 vs shadow_v1_0) ---
    fav_stats = {
        "n_races": len(v20_race_settlements),
        "v20_selections1_is_live_fav": 0,
        "v20_selections1_is_sp_fav": 0,
        "v20_top_pick_is_live_fav": 0,
        "v20_top_pick_is_sp_fav": 0,
        "v20_top_pick_staked": 0,
        "shadow_top_pick_is_live_fav": 0,
        "shadow_top_pick_is_sp_fav": 0,
        "shadow_top_pick_staked": 0,
        "by_meeting_selections1_live_fav": {},
    }
    by_m_fav: Dict[str, List[int]] = {}
    for s in v20_race_settlements:
        rid = str(s.get("race_id") or "")
        r = race_by_id.get(rid) or {}
        active = _get_active_runners(r)
        fsp = r.get("final_sp_by_runner") or {}
        live_favs = _get_fav_numbers(active, False, fsp)
        sp_favs = _get_fav_numbers(active, True, fsp)
        slug = str(s.get("meeting_slug") or r.get("meeting_slug") or "unknown")
        by_m_fav.setdefault(slug, [0, 0])
        by_m_fav[slug][1] += 1

        if active:
            sel1 = sorted(active, key=lambda x: -float((x.get("probabilities") or {}).get("win") or 0.0))[0]
            sel1_rn = int(sel1.get("runner_number") or 0)
            if sel1_rn in live_favs:
                fav_stats["v20_selections1_is_live_fav"] += 1
                by_m_fav[slug][0] += 1
            if sel1_rn in sp_favs:
                fav_stats["v20_selections1_is_sp_fav"] += 1

        wa = s.get("win_all")
        if isinstance(wa, dict) and not wa.get("void") and not wa.get("skipped") and float(wa.get("stake") or 0) > 0:
            fav_stats["v20_top_pick_staked"] += 1
            rn = int(wa.get("runner_number") or 0)
            if rn in live_favs:
                fav_stats["v20_top_pick_is_live_fav"] += 1
            if rn in sp_favs:
                fav_stats["v20_top_pick_is_sp_fav"] += 1

        sh_wa = (s.get("shadow_v1_0") or {}).get("win_all")
        if isinstance(sh_wa, dict) and not sh_wa.get("void") and not sh_wa.get("skipped") and float(sh_wa.get("stake") or 0) > 0:
            fav_stats["shadow_top_pick_staked"] += 1
            srn = int(sh_wa.get("runner_number") or 0)
            if srn in live_favs:
                fav_stats["shadow_top_pick_is_live_fav"] += 1
            if srn in sp_favs:
                fav_stats["shadow_top_pick_is_sp_fav"] += 1

    fav_stats["by_meeting_selections1_live_fav"] = {k: f"{v[0]}/{v[1]}" for k, v in by_m_fav.items()}

    # --- Block 2: 4-way devig + No-Vig Edge > 0% vs True EV (>0%, >3%, >5%) ---
    devig_methods = ("proportional", "shin", "power", "additive")
    shin_zs: List[float] = []
    power_ks: List[float] = []
    devig_comparison: Dict[str, Any] = {}
    for method in devig_methods:
        devig_comparison[method] = {
            "nve_gt_0": {"bets": 0, "skips": 0, "wins": 0, "staked": 0.0, "returned": 0.0},
            **{
                f"ev_gt_{int(th * 100)}pct": {"bets": 0, "skips": 0, "wins": 0, "staked": 0.0, "returned": 0.0}
                for th in EV_THRESHOLDS
            },
        }

    for s in v20_race_settlements:
        r = race_by_id.get(str(s.get("race_id") or "")) or {}
        active = _get_active_runners(r)
        if not active:
            continue
        odds = [float(sr.get("live_win") or 0.0) for sr in active]
        comps = [float(sr.get("composite_score") or 50.0) for sr in active]
        winners = _get_winner_numbers(r, s)
        fsp = r.get("final_sp_by_runner") or {}

        p_prop = devig_proportional(odds)
        p_shin, z_val = devig_shin(odds)
        p_pow, k_val = devig_power(odds)
        p_add = devig_additive(odds)
        shin_zs.append(z_val)
        power_ks.append(k_val)

        method_probs = {
            "proportional": p_prop,
            "shin": p_shin,
            "power": p_pow,
            "additive": p_add,
        }
        for method, p_mkt in method_probs.items():
            p_blend = compute_convex_probs_from_mkt(comps, p_mkt, lam=0.85)
            # In-band runners ($1.50..$15.00)
            cands = []
            for sr, pm, pb, o in zip(active, p_mkt, p_blend, odds):
                if MIN_WIN_ODDS <= o <= MAX_WIN_ODDS_V2_0 and pm > 1e-9:
                    nve = pb / pm - 1.0
                    ev = pb * o - 1.0
                    cands.append((sr, o, nve, ev))

            # 1) NVE > 0%
            nve_q = [c for c in cands if c[2] > 1e-9]
            bucket = devig_comparison[method]["nve_gt_0"]
            if nve_q:
                chosen = max(nve_q, key=lambda c: (c[2], float(c[0].get("composite_score") or 0.0)))
                rn = int(chosen[0]["runner_number"])
                settle_o = float(fsp.get(str(rn)) or fsp.get(rn) or chosen[1])
                bucket["bets"] += 1
                bucket["staked"] += 10.0
                if rn in winners:
                    bucket["wins"] += 1
                    bucket["returned"] += round(10.0 * settle_o / max(1, len(winners)), 2)
            else:
                bucket["skips"] += 1

            # 2) True EV > threshold
            for th in EV_THRESHOLDS:
                ev_q = [c for c in cands if c[3] > th + 1e-9]
                eb = devig_comparison[method][f"ev_gt_{int(th * 100)}pct"]
                if ev_q:
                    chosen = max(ev_q, key=lambda c: (c[3], float(c[0].get("composite_score") or 0.0)))
                    rn = int(chosen[0]["runner_number"])
                    settle_o = float(fsp.get(str(rn)) or fsp.get(rn) or chosen[1])
                    eb["bets"] += 1
                    eb["staked"] += 10.0
                    if rn in winners:
                        eb["wins"] += 1
                        eb["returned"] += round(10.0 * settle_o / max(1, len(winners)), 2)
                else:
                    eb["skips"] += 1

    for method in devig_methods:
        for rule_key, b in devig_comparison[method].items():
            net = round(b["returned"] - b["staked"], 2)
            b["net_profit"] = net
            b["pot_pct"] = round((net / b["staked"]) * 100.0, 2) if b["staked"] > 0 else None

    # --- Block 3: Exploratory Lambda Sensitivity Sweep (explicitly labelled in-sample) ---
    lambda_sweep: List[Dict[str, Any]] = []
    for lam in LAMBDA_GRID:
        sel1_fav = 0
        tp_bets = 0
        tp_wins = 0
        tp_staked = 0.0
        tp_ret = 0.0
        ll_vals: List[float] = []
        br_vals: List[float] = []
        n_eval = 0
        for s in v20_race_settlements:
            r = race_by_id.get(str(s.get("race_id") or "")) or {}
            active = _get_active_runners(r)
            if not active:
                continue
            n_eval += 1
            odds = [float(sr.get("live_win") or 0.0) for sr in active]
            comps = [float(sr.get("composite_score") or 50.0) for sr in active]
            fsp = r.get("final_sp_by_runner") or {}
            live_favs = _get_fav_numbers(active, False, fsp)
            winners = _get_winner_numbers(r, s)
            p_mkt = devig_proportional(odds)
            p_blend = compute_convex_probs_from_mkt(comps, p_mkt, lam=lam)

            # All-runner Log-Loss & Brier
            for sr, pb in zip(active, p_blend):
                rn = int(sr.get("runner_number") or 0)
                y = 1.0 if rn in winners else 0.0
                pc = max(1e-3, min(1.0 - 1e-3, pb))
                ll_vals.append(-(y * math.log(pc) + (1.0 - y) * math.log(1.0 - pc)))
                br_vals.append((pb - y) ** 2)

            sel1_idx = max(range(len(active)), key=lambda i: p_blend[i])
            if int(active[sel1_idx]["runner_number"]) in live_favs:
                sel1_fav += 1

            cands = [
                (active[i], odds[i], p_blend[i] / p_mkt[i] - 1.0)
                for i in range(len(active))
                if MIN_WIN_ODDS <= odds[i] <= MAX_WIN_ODDS_V2_0 and p_mkt[i] > 1e-9 and p_blend[i] / p_mkt[i] - 1.0 > 1e-9
            ]
            if cands:
                chosen = max(cands, key=lambda c: (c[2], float(c[0].get("composite_score") or 0.0)))
                rn = int(chosen[0]["runner_number"])
                settle_o = float(fsp.get(str(rn)) or fsp.get(rn) or chosen[1])
                tp_bets += 1
                tp_staked += 10.0
                if rn in winners:
                    tp_wins += 1
                    tp_ret += round(10.0 * settle_o / max(1, len(winners)), 2)

        net = round(tp_ret - tp_staked, 2)
        lambda_sweep.append(
            {
                "lambda": lam,
                "in_sample": True,
                "n_races": n_eval,
                "selections1_live_fav_pct": round((sel1_fav / n_eval) * 100.0, 1) if n_eval else None,
                "top_pick_bets": tp_bets,
                "top_pick_wins": tp_wins,
                "top_pick_net_profit": net,
                "top_pick_pot_pct": round((net / tp_staked) * 100.0, 2) if tp_staked > 0 else None,
                "all_runner_log_loss": round(sum(ll_vals) / len(ll_vals), 5) if ll_vals else None,
                "all_runner_brier": round(sum(br_vals) / len(br_vals), 5) if br_vals else None,
            }
        )

    # --- Block 4: Exotic skip-reason census + Harville vs Henery/Stern check ---
    exotic_skip_counts: Dict[str, Counter] = {"trifecta": Counter(), "first4": Counter()}
    exotic_race_details: List[Dict[str, Any]] = []
    harville_checks: List[Dict[str, Any]] = []
    for r in sorted(v20_races, key=lambda x: (str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0))):
        ex = r.get("exotics") or {}
        tri = ex.get("trifecta") or {}
        f4 = ex.get("first4") or {}
        tri_reason = str(tri.get("skip_reason") or ("SKIPPED" if tri.get("skipped") else "ACTIVE" if tri else "MISSING"))
        f4_reason = str(f4.get("skip_reason") or ("SKIPPED" if f4.get("skipped") else "ACTIVE" if f4 else "MISSING"))
        exotic_skip_counts["trifecta"][tri_reason] += 1
        exotic_skip_counts["first4"][f4_reason] += 1

        active = _get_active_runners(r)
        top4_rns = [
            int(sr["runner_number"])
            for sr in sorted(active, key=lambda x: -float((x.get("probabilities") or {}).get("win") or 0.0))[:4]
        ]
        f4_legs = f4.get("legs") or []
        roving_5th = [rn for rn in (f4_legs[-1] if f4_legs else []) if rn not in top4_rns]

        if "murray" in str(r.get("meeting_slug") or "").lower() or tri_reason != f4_reason:
            exotic_race_details.append(
                {
                    "race_id": r.get("race_id"),
                    "active_count": len(active),
                    "trifecta_status": tri_reason,
                    "trifecta_est_div": tri.get("estimated_dividend"),
                    "first4_status": f4_reason,
                    "first4_est_div": f4.get("estimated_dividend"),
                    "top4_p_model": top4_rns,
                    "roving_5th_candidates": roving_5th,
                }
            )
        if len(top4_rns) == 4:
            chk = compare_harville_vs_discounted(active, top4_rns, gamma=0.80)
            if chk.get("available"):
                chk["race_id"] = r.get("race_id")
                harville_checks.append(chk)

    # --- Block 5: Exact Root-Cause Dumps ---
    ab_dropped_races: List[Dict[str, Any]] = []
    debutant_top1_missing_form: List[Dict[str, Any]] = []
    top_pick_outside_top4: List[Dict[str, Any]] = []
    jockey_form_scores: List[float] = []
    trainer_form_scores: List[float] = []
    mb_r2_3_vector: Optional[Dict[str, Any]] = None
    silent_bet_summary: Dict[str, Dict[str, Any]] = {
        k: {"bets": 0, "wins": 0, "staked": 0.0, "returned": 0.0, "net_profit": 0.0}
        for k in ("place", "each_way", "quinella", "exacta", "quaddie", "early_quaddie", "running_double")
    }

    for s in v20_race_settlements:
        rid = str(s.get("race_id") or "")
        r = race_by_id.get(rid) or {}
        wa = s.get("win_all")
        sh = s.get("shadow_v1_0") or {}
        sh_wa = sh.get("win_all") if isinstance(sh, dict) else None
        wa_ok = isinstance(wa, dict) and not wa.get("void") and not wa.get("scratched") and not wa.get("skipped") and float(wa.get("stake") or 0) > 0
        sh_ok = isinstance(sh_wa, dict) and not sh_wa.get("void") and not sh_wa.get("scratched") and not sh_wa.get("skipped") and float(sh_wa.get("stake") or 0) > 0
        if not (wa_ok and sh_ok):
            ab_dropped_races.append(
                {
                    "race_id": rid,
                    "v20_staked": wa_ok,
                    "v20_skip_reason": s.get("win_skipped_reason") or (wa.get("skip_reason") if isinstance(wa, dict) else None),
                    "v20_profit": wa.get("profit") if isinstance(wa, dict) else None,
                    "shadow_staked": sh_ok,
                    "shadow_skip_reason": sh.get("win_skipped_reason") if isinstance(sh, dict) else None,
                }
            )

        pop_map = s.get("top_runner_factor_populated") or {}
        if any(pop_map.get(k) is False for k in ("adjusted_sectionals", "speedmap_pace", "target_race_prep", "class_track_distance")):
            debutant_top1_missing_form.append(
                {
                    "race_id": rid,
                    "top_runner": (r.get("scored_runners") or [{}])[0].get("name"),
                    "missing_keys": [k for k in ("adjusted_sectionals", "speedmap_pace", "target_race_prep", "class_track_distance") if pop_map.get(k) is False],
                }
            )

        # Silent single-race bet summaries
        for bk in ("place", "each_way", "quinella", "exacta"):
            bet = s.get(bk)
            if isinstance(bet, dict) and not bet.get("void") and not bet.get("skipped") and float(bet.get("effective_stake", bet.get("stake", 0)) or 0) > 0:
                st_amt = float(bet.get("effective_stake", bet.get("stake", 0)) or 0)
                ret_amt = float(bet.get("return") or 0)
                silent_bet_summary[bk]["bets"] += 1
                silent_bet_summary[bk]["staked"] = round(silent_bet_summary[bk]["staked"] + st_amt, 2)
                silent_bet_summary[bk]["returned"] = round(silent_bet_summary[bk]["returned"] + ret_amt, 2)
                if bet.get("won"):
                    silent_bet_summary[bk]["wins"] += 1

        # Top Pick outside Top 4 & factor distributions
        active = _get_active_runners(r)
        top4_rns = [
            int(sr["runner_number"])
            for sr in sorted(active, key=lambda x: -float((x.get("probabilities") or {}).get("win") or 0.0))[:4]
        ]
        ws = r.get("win_selection") or {}
        ws_rn = int(ws.get("runner_number") or 0) if isinstance(ws, dict) and not ws.get("skipped") else 0
        if ws_rn and ws_rn not in top4_rns:
            prev_txt = str(r.get("race_preview") or "")
            top_pick_outside_top4.append(
                {
                    "race_id": rid,
                    "top_pick_rn": ws_rn,
                    "top_pick_name": ws.get("name"),
                    "top4_rns": top4_rns,
                    "mentioned_in_preview": is_runner_mentioned_in_preview(
                        prev_txt, ws_rn, str(ws.get("name") or "")
                    ),
                }
            )

        for sr in active:
            aud = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
            for a in aud:
                if not isinstance(a, dict):
                    continue
                if a.get("key") == "jockey_form" and a.get("score") is not None:
                    jockey_form_scores.append(float(a["score"]))
                elif a.get("key") == "trainer_form" and a.get("score") is not None:
                    trainer_form_scores.append(float(a["score"]))
            if "murray" in str(r.get("meeting_slug") or "").lower() and int(r.get("race_number") or 0) == 2 and int(sr.get("runner_number") or 0) == 3:
                mb_r2_3_vector = {
                    "race_id": rid,
                    "name": sr.get("name"),
                    "composite_score": sr.get("composite_score"),
                    "live_win": sr.get("live_win"),
                    "factors": [
                        {"key": a.get("key"), "weight": a.get("weight"), "score": a.get("score"), "reason": a.get("reason")}
                        for a in aud
                        if isinstance(a, dict)
                    ],
                }

    for ms in v20_multis:
        for mk in ("quaddie", "early_quaddie"):
            bet = ms.get(mk)
            if isinstance(bet, dict) and not bet.get("void") and not bet.get("skipped") and float(bet.get("stake") or 0) > 0:
                silent_bet_summary[mk]["bets"] += 1
                silent_bet_summary[mk]["staked"] = round(silent_bet_summary[mk]["staked"] + float(bet.get("stake") or 0), 2)
                silent_bet_summary[mk]["returned"] = round(silent_bet_summary[mk]["returned"] + float(bet.get("return") or 0), 2)
                if bet.get("won"):
                    silent_bet_summary[mk]["wins"] += 1
        for rd in ms.get("running_doubles") or []:
            if isinstance(rd, dict) and not rd.get("void") and not rd.get("skipped") and float(rd.get("stake") or 0) > 0:
                silent_bet_summary["running_double"]["bets"] += 1
                silent_bet_summary["running_double"]["staked"] = round(silent_bet_summary["running_double"]["staked"] + float(rd.get("stake") or 0), 2)
                silent_bet_summary["running_double"]["returned"] = round(silent_bet_summary["running_double"]["returned"] + float(rd.get("return") or 0), 2)
                if rd.get("won"):
                    silent_bet_summary["running_double"]["wins"] += 1

    for bk, b in silent_bet_summary.items():
        b["net_profit"] = round(b["returned"] - b["staked"], 2)
        b["pot_pct"] = round((b["net_profit"] / b["staked"]) * 100.0, 2) if b["staked"] > 0 else None

    # Canterbury pent/bias dump & MB R1/R6/R7/R8 scratching deductions dump
    canterbury_dump: Dict[str, Any] = {"meeting": None, "races": []}
    for m in v20_meetings:
        if "canterbury" in str(m.get("meeting_slug") or m.get("slug") or "").lower():
            canterbury_dump["meeting"] = {
                "rail_position": m.get("rail_position"),
                "track_condition": m.get("track_condition"),
                "meeting_bias": (m.get("meeting_bias") or {}).get("summary"),
            }
    mb_scratchings_dump: List[Dict[str, Any]] = []
    race_pm_keys = Counter()
    for r in v20_races:
        race_pm_keys[str(r.get("pricing_mode") or "MISSING")] += 1
        slug = str(r.get("meeting_slug") or "").lower()
        rn_num = int(r.get("race_number") or 0)
        if "canterbury" in slug:
            canterbury_dump["races"].append(
                {
                    "race_number": rn_num,
                    "rail_position": r.get("rail_position"),
                    "track_condition": r.get("track_condition"),
                    "meeting_bias": (r.get("meeting_bias") or {}).get("summary"),
                }
            )
        if "murray" in slug and rn_num in (1, 6, 7, 8):
            mb_scratchings_dump.append(
                {
                    "race_number": rn_num,
                    "scratched_numbers": r.get("scratched_numbers") or [],
                    "scratched_runners": [
                        {
                            "rn": sc.get("runner_number"),
                            "deduction_status": sc.get("deduction_status"),
                            "win_ded_cents": sc.get("win_deduction_cents"),
                            "place_ded_cents": sc.get("place_deduction_cents"),
                            "scratch_time_utc": sc.get("scratch_time_utc"),
                        }
                        for sc in (r.get("scratched_runners") or [])
                        if isinstance(sc, dict)
                    ],
                }
            )

    # Doc byte sizes & backfill hydration coverage across full queried range
    race_sizes = sorted(_doc_json_bytes(r) for r in races)
    settle_sizes = sorted(_doc_json_bytes(s) for s in settlements)
    p95_idx = lambda arr: arr[min(len(arr) - 1, int(len(arr) * 0.95))] if arr else 0
    total_active_runners = 0
    with_colour = 0
    with_form_stats = 0
    with_recent_hist = 0
    unmapped_track_counter: Counter = Counter()
    unmapped_track_samples: Dict[str, Dict[str, Any]] = {}
    total_recent_starts_scanned = 0
    for r in races:
        for sr in _get_active_runners(r):
            total_active_runners += 1
            if sr.get("colour"):
                with_colour += 1
            if sr.get("form_stats"):
                with_form_stats += 1
            rh_list = sr.get("recent_history")
            if rh_list:
                with_recent_hist += 1
                if isinstance(rh_list, list):
                    for st in rh_list:
                        if not isinstance(st, dict):
                            continue
                        trk = str(st.get("track") or "").strip()
                        if not trk:
                            continue
                        total_recent_starts_scanned += 1
                        if not is_known_track_code(trk, st.get("country")):
                            unmapped_track_counter[trk] += 1
                            if trk not in unmapped_track_samples:
                                unmapped_track_samples[trk] = {
                                    "horse": str(sr.get("name") or sr.get("horse_name") or ""),
                                    "date": str(st.get("date") or ""),
                                    "dist": st.get("distance") if st.get("distance") is not None else st.get("dist"),
                                    "race_class": str(
                                        st.get("race_class") or st.get("class_raw") or st.get("class_label") or ""
                                    ),
                                    "country": str(st.get("country") or r.get("country") or ""),
                                }

    # --- Block 6: Leakage, A/B purity, Power @ n=400, Historical Era Routing ---
    baseline_mutated_risk = sum(
        1 for r in v20_races if r.get("baseline_analyzed") and not r.get("pre_jump_analyzed") and r.get("settled")
    )
    post_lock_scratched_in_v20 = sum(
        1
        for r in v20_races
        if any(sr.get("is_scratched") for sr in (r.get("scored_runners") or []) if isinstance(sr, dict))
    )
    era_counts: Dict[str, Counter] = {}
    for s in settlements:
        if s.get("kind") != "race":
            continue
        era = classify_historical_era(str(s.get("date") or ""))
        era_counts.setdefault(era, Counter())[str(s.get("model_version") or "MISSING")] += 1

    def _dist_summary(vals: List[float]) -> Dict[str, Any]:
        if not vals:
            return {"n": 0}
        return {
            "n": len(vals),
            "mean": round(statistics.mean(vals), 3),
            "std": round(statistics.pstdev(vals), 3) if len(vals) > 1 else 0.0,
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
        }

    return {
        "meta": {
            "v20_date": v20_date,
            "total_meetings": len(meetings),
            "total_races": len(races),
            "total_settlements": len(settlements),
            "v20_race_settlements": len(v20_race_settlements),
            "v20_meeting_multis": len(v20_multis),
            "read_only": True,
            "firestore_writes": 0,
        },
        "1_favourite_counts": fav_stats,
        "2_devig_and_ev_comparison": {
            "avg_shin_z": round(statistics.mean(shin_zs), 4) if shin_zs else None,
            "avg_power_k": round(statistics.mean(power_ks), 4) if power_ks else None,
            "methods": devig_comparison,
        },
        "3_lambda_sweep_exploratory_in_sample": lambda_sweep,
        "4_exotics_and_ordering": {
            "trifecta_status_counts": dict(exotic_skip_counts["trifecta"]),
            "first4_status_counts": dict(exotic_skip_counts["first4"]),
            "notable_race_details": exotic_race_details,
            "harville_vs_discounted_sample": harville_checks[:10],
        },
        "5_root_cause_dumps": {
            "ab_dropped_races_23_vs_24": ab_dropped_races,
            "debutant_top1_missing_form_23_vs_24": debutant_top1_missing_form,
            "race_pricing_mode_keys": dict(race_pm_keys),
            "canterbury_pent_and_bias": canterbury_dump,
            "murray_bridge_r1_r6_r7_r8_scratchings": mb_scratchings_dump,
            "top_pick_outside_top4": top_pick_outside_top4,
            "mb_r2_3_debutant_vector": mb_r2_3_vector,
            "jockey_form_13_dist": _dist_summary(jockey_form_scores),
            "trainer_form_16_dist": _dist_summary(trainer_form_scores),
            "silent_bet_types": silent_bet_summary,
            "doc_byte_sizes": {
                "races_max_bytes": max(race_sizes) if race_sizes else 0,
                "races_p95_bytes": p95_idx(race_sizes),
                "races_over_800kb": sum(1 for x in race_sizes if x >= 800_000),
                "settlements_max_bytes": max(settle_sizes) if settle_sizes else 0,
                "settlements_p95_bytes": p95_idx(settle_sizes),
                "firestore_limit_bytes": FIRESTORE_MAX_DOC_BYTES,
            },
            "backfill_hydration": {
                "active_runners_scanned": total_active_runners,
                "colour_pct": round(100.0 * with_colour / total_active_runners, 1) if total_active_runners else 0.0,
                "form_stats_pct": round(100.0 * with_form_stats / total_active_runners, 1) if total_active_runners else 0.0,
                "recent_history_pct": round(100.0 * with_recent_hist / total_active_runners, 1) if total_active_runners else 0.0,
            },
            "unmapped_track_codes": {
                "recent_starts_scanned": total_recent_starts_scanned,
                "distinct_unmapped_count": len(unmapped_track_counter),
                "total_unmapped_rows": sum(unmapped_track_counter.values()),
                "codes": dict(unmapped_track_counter.most_common(50)),
                **({"samples": {k: unmapped_track_samples[k] for k, _ in unmapped_track_counter.most_common(50) if k in unmapped_track_samples}} if show_unmapped_samples else {}),
            },
        },
        "6_leakage_power_and_eras": {
            "baseline_only_settled_races": baseline_mutated_risk,
            "races_with_scratched_flag_on_scored_runners": post_lock_scratched_in_v20,
            "power_n400_at_610_167sr": compute_power_stats(n_target=400, avg_win_odds=6.10, strike_rate=0.167),
            "historical_era_routing": {era: dict(cnt) for era, cnt in sorted(era_counts.items())},
        },
        "7_multiday_calibration": {
            "devig_ev_matrix": compute_multiday_devig_ev_matrix(
                races, settlements, start_date=start_date, end_date=end_date, lam=0.85
            ),
            "lambda_sweep": compute_multiday_lambda_sweep(
                races, settlements, start_date=start_date, end_date=end_date, v20_date=v20_date
            ),
            "harville_dividend_calibration": compute_harville_dividend_calibration(
                races, settlements, start_date=start_date, end_date=end_date
            ),
            "factor_distributions_all_25": compute_factor_distributions(
                races, start_date=start_date, end_date=end_date
            ),
        },
        "8_residual_alpha_and_clv": compute_residual_alpha_and_clv_diagnostics(
            races, settlements, start_date=start_date, end_date=end_date
        ),
        "9_v21_shadow_comparison": compute_v21_shadow_comparison(
            races, settlements, start_date=start_date, end_date=end_date
        ),
    }


def _query_date_range(store: FirestoreStore, collection: str, start_date: str, end_date: str) -> List[Dict[str, Any]]:
    """Read-only date-range fetch using single-field date queries (zero writes)."""
    docs = store.list_collection(collection, limit=5000)
    return [d for d in docs if start_date <= str(d.get("date") or "")[:10] <= end_date]


def main() -> None:
    parser = argparse.ArgumentParser(description="Strictly read-only Formline v2.0 E2E Firestore diagnostic.")
    parser.add_argument("--start-date", default="2026-12-22", help="Range start YYYY-MM-DD")
    parser.add_argument("--end-date", default="2027-01-01", help="Range end YYYY-MM-DD")
    parser.add_argument("--v20-date", default="2027-01-01", help="Primary v2.0 deep-dive date YYYY-MM-DD")
    parser.add_argument(
        "--show-unmapped-samples",
        action="store_true",
        default=True,
        help="Include 1 sample {horse, date, dist, race_class, country} per unmapped track code (default: enabled)",
    )
    args = parser.parse_args()

    t0 = time.monotonic()
    store = FirestoreStore(dry_run=False)
    meetings = _query_date_range(store, "meetings", args.start_date, args.end_date)
    races = _query_date_range(store, "races", args.start_date, args.end_date)
    settlements = _query_date_range(store, "settlements", args.start_date, args.end_date)

    report = run_e2e_audit_from_docs(
        meetings,
        races,
        settlements,
        v20_date=args.v20_date,
        start_date=args.start_date,
        end_date=args.end_date,
        show_unmapped_samples=args.show_unmapped_samples,
    )
    report["meta"]["elapsed_seconds"] = round(time.monotonic() - t0, 2)
    report["meta"]["range"] = f"{args.start_date}..{args.end_date}"
    print(json.dumps(report, indent=2, sort_keys=False))


if __name__ == "__main__":
    main()
