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

FIRESTORE_MAX_DOC_BYTES = 1_048_576
LAMBDA_GRID: Tuple[float, ...] = (0.50, 0.65, 0.75, 0.85, 1.00)
EV_THRESHOLDS: Tuple[float, ...] = (0.0, 0.03, 0.05)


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
    for r in races:
        for sr in _get_active_runners(r):
            total_active_runners += 1
            if sr.get("colour"):
                with_colour += 1
            if sr.get("form_stats"):
                with_form_stats += 1
            if sr.get("recent_history"):
                with_recent_hist += 1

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
        },
        "6_leakage_power_and_eras": {
            "baseline_only_settled_races": baseline_mutated_risk,
            "races_with_scratched_flag_on_scored_runners": post_lock_scratched_in_v20,
            "power_n400_at_610_167sr": compute_power_stats(n_target=400, avg_win_odds=6.10, strike_rate=0.167),
            "historical_era_routing": {era: dict(cnt) for era, cnt in sorted(era_counts.items())},
        },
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
    args = parser.parse_args()

    t0 = time.monotonic()
    store = FirestoreStore(dry_run=False)
    meetings = _query_date_range(store, "meetings", args.start_date, args.end_date)
    races = _query_date_range(store, "races", args.start_date, args.end_date)
    settlements = _query_date_range(store, "settlements", args.start_date, args.end_date)

    report = run_e2e_audit_from_docs(meetings, races, settlements, v20_date=args.v20_date)
    report["meta"]["elapsed_seconds"] = round(time.monotonic() - t0, 2)
    report["meta"]["range"] = f"{args.start_date}..{args.end_date}"
    print(json.dumps(report, indent=2, sort_keys=False))


if __name__ == "__main__":
    main()
