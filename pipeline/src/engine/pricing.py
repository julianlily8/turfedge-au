from __future__ import annotations

import itertools
import math
import statistics
from typing import Any, Dict, List, Optional

from pipeline.src.engine.scorer_23pt import extract_pre_jump_top_fluc, load_factor_weights

SRM_CORRELATION_HAIRCUT = 0.75
SRM_HAIRCUT_BY_LEGS = {
    2: 0.75,
    3: 0.68,
    4: 0.62,
}
SRM_MIN_ODDS_BY_LEGS = {
    2: 2.20,
    3: 3.20,
    4: 5.50,
}
MIN_SRM_FIELD_SIZE = 5
MIN_SRM_TOP4_FIELD_SIZE = 6
MIN_SRM_ODDS = SRM_MIN_ODDS_BY_LEGS[2]
MIN_WIN_ODDS = 1.50
MAX_WIN_ODDS_V1_2 = 15.00
DEFAULT_BENTER_A = 1.03
DEFAULT_BENTER_B = 0.24
DEFAULT_BENTER_COMPOSITE_CENTER = 50.0
DEFAULT_BENTER_COMPOSITE_SCALE = 10.0
MIN_EXOTIC_ANCHOR_ODDS = 1.40
UNIT_STAKE = 10.0
SHORT_FAV_ODDS_THRESHOLD = 2.30
TAB_EXOTIC_POOL_FACTOR = 0.79

# Minimum estimated $1 official dividend gates by exotic type (field-size mins remain 6 / 7 / 8)
MIN_EXOTIC_DIVIDEND = {
    "exacta": 10.00,
    "trifecta": 35.00,
    "first4": 80.00,
}
# Legacy alias retained for backward compatibility
MIN_EXOTIC_RETURN = MIN_EXOTIC_DIVIDEND
MIN_EXOTIC_PROJECTED_RETURN = MIN_EXOTIC_DIVIDEND["exacta"]


def get_srm_haircut(leg_count: int, weights_cfg: Optional[Dict[str, Any]] = None) -> float:
    """Return progressive correlation haircut (2-Leg: 0.75x, 3-Leg: 0.68x, 4-Leg: 0.62x)."""
    if isinstance(weights_cfg, dict):
        cfg_map = weights_cfg.get("srm_haircuts")
        if isinstance(cfg_map, dict) and str(leg_count) in cfg_map:
            return float(cfg_map[str(leg_count)])
    return float(SRM_HAIRCUT_BY_LEGS.get(int(leg_count), 0.62 if int(leg_count) >= 4 else SRM_CORRELATION_HAIRCUT))


def get_srm_min_odds(leg_count: int, weights_cfg: Optional[Dict[str, Any]] = None) -> float:
    """Return tiered post-haircut minimum SRM odds (2-Leg: $2.20, 3-Leg: $3.20, 4-Leg: $5.50)."""
    if isinstance(weights_cfg, dict):
        cfg_map = weights_cfg.get("srm_min_odds")
        if isinstance(cfg_map, dict) and str(leg_count) in cfg_map:
            return float(cfg_map[str(leg_count)])
    return float(SRM_MIN_ODDS_BY_LEGS.get(int(leg_count), 5.50 if int(leg_count) >= 4 else MIN_SRM_ODDS))

# Two-tier market ceiling for $31+ outsiders (relative-to-field threshold for compressed maidens)
OUTSIDER_ODDS_THRESHOLD = 31.0
OUTSIDER_TIER1_MAX_MULT = 2.5
OUTSIDER_TIER2_MAX_MULT = 8.5
OUTSIDER_TIER1_FLUC_CUTOFF = 25.0
OUTSIDER_TIER2_MIN_FLUC_PCT = 30.0
OUTSIDER_MIN_COMPOSITE_FLOOR = 53.5
OUTSIDER_FIELD_MEDIAN_OFFSET = 1.0
OUTSIDER_TIER2_MIN_RATED_PRICE = 10.00

MIN_EXOTIC_RUNNERS = {
    "exacta": 6,
    "trifecta": 7,
    "first4": 8,
}


def _softmax_probabilities(scores: List[float], temperature: float = 0.95) -> List[float]:
    if not scores:
        return []
    mean_s = sum(scores) / len(scores)
    std_s = math.sqrt(sum((s - mean_s) ** 2 for s in scores) / max(len(scores), 1))
    scale = max(std_s, 4.0) * max(temperature, 0.25)
    exps = [math.exp((s - mean_s) / scale) for s in scores]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def compute_benter_log_pool_probs(
    runners: List[Dict[str, Any]],
    *,
    benter_a: float = DEFAULT_BENTER_A,
    benter_b: float = DEFAULT_BENTER_B,
    composite_center: float = DEFAULT_BENTER_COMPOSITE_CENTER,
    composite_scale: float = DEFAULT_BENTER_COMPOSITE_SCALE,
) -> Optional[List[float]]:
    """
    Compute Benter conditional-logit log-pool win probabilities strictly from pre-jump
    no-vig `live_win` implied probabilities and scaled composite score:
        eta_i = a * ln(max(p_mkt_i, 1e-12)) + b * ((composite_i - 50.0) / 10.0)
        p_i   = softmax(eta)_i
    Returns None if insufficient valid `live_win` prices exist in the field.
    """
    if not runners:
        return []
    raw_mkt = [1.0 / float(r["live_win"]) if float(r.get("live_win") or 0) > 1.0 else 0.0 for r in runners]
    mkt_sum = sum(raw_mkt)
    if mkt_sum <= 0.5:
        return None
    pos_mkt = [p / mkt_sum for p in raw_mkt if p > 0.0]
    fallback_p = max(1e-6, min(pos_mkt) * 0.5) if pos_mkt else 1e-4
    scale = composite_scale if abs(composite_scale) > 1e-9 else 10.0

    etas: List[float] = []
    for r, rm in zip(runners, raw_mkt):
        p_mkt = (rm / mkt_sum) if rm > 0.0 else fallback_p
        comp = float(r.get("composite_score") or composite_center)
        eta = benter_a * math.log(max(p_mkt, 1e-12)) + benter_b * ((comp - composite_center) / scale)
        etas.append(eta)

    max_eta = max(etas)
    exps = [math.exp(max(-500.0, min(500.0, e - max_eta))) for e in etas]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def _harville_top_k_probs(win_probs: List[float]) -> List[Dict[str, float]]:
    """
    Compute Plackett-Luce / Harville Top 2, Top 3, Top 4, and Top 10 probabilities for each runner.
    Uses exact Harville for Top 2 and fast exact/approximate Harville for Top 3, Top 4, Top 10.
    """
    n = len(win_probs)
    if n == 0:
        return []

    out: List[Dict[str, float]] = []
    for i, pi in enumerate(win_probs):
        # Exact P(2nd) under Harville
        p_2nd = sum(
            pj * (pi / max(1.0 - pj, 1e-9))
            for j, pj in enumerate(win_probs)
            if j != i
        )
        p_top2 = min(0.995, pi + p_2nd)

        # Exact P(3rd) for fields <= 18, otherwise fast Stern/Harville approximation
        if n <= 2:
            p_top3 = 1.0
            p_top4 = 1.0
        else:
            p_3rd = 0.0
            for j, pj in enumerate(win_probs):
                if j == i:
                    continue
                rem1 = max(1.0 - pj, 1e-9)
                for k, pk in enumerate(win_probs):
                    if k == i or k == j:
                        continue
                    rem2 = max(1.0 - pj - pk, 1e-9)
                    p_3rd += pj * (pk / rem1) * (pi / rem2)
            p_top3 = min(0.995, max(p_top2, p_top2 + p_3rd))

            # Smooth monotonic Harville extension for Top 4 and Top 10
            if n <= 3:
                p_top4 = 1.0
            elif n == 4:
                p_top4 = 1.0
            else:
                # Calibrated complement power law anchored to p_top3
                ratio_3_to_2 = (1.0 - p_top3) / max(1.0 - p_top2, 1e-6)
                ratio_3_to_2 = max(0.35, min(0.96, ratio_3_to_2))
                p_top4 = min(0.995, max(p_top3, 1.0 - (1.0 - p_top3) * ratio_3_to_2))

        if n <= 10:
            p_top10 = 1.0
        else:
            # Smooth extension from Top 4 to Top 10
            rem4 = max(1.0 - p_top4, 1e-6)
            p_top10 = min(0.999, max(p_top4, 1.0 - rem4 * ((n - 10) / max(n - 4, 1)) ** 1.15))

        out.append(
            {
                "win": round(pi, 4),
                "top2": round(p_top2, 4),
                "top3": round(p_top3, 4),
                "top4": round(p_top4, 4),
                "top10": round(p_top10, 4),
            }
        )
    return out


def price_and_generate_bets(race: Dict[str, Any], weights_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Convert 23-point scores into calibrated Win / Top 2 / Top 3 / Top 4 / Top 10 probabilities,
    Model Rated Prices, Value Overlay flags, #1 Win Selection, SRM combos (0.75x haircut),
    and suggested Exacta / Trifecta / First 4 combinations.
    """
    weights_cfg = weights_cfg or load_factor_weights()
    temp = float(weights_cfg.get("softmax_temperature", 0.95))
    pricing_mode = str(weights_cfg.get("pricing_mode") or "legacy_72_28").strip().lower()
    min_win_odds = float(weights_cfg.get("min_win_odds", MIN_WIN_ODDS))
    max_win_odds_raw = weights_cfg.get("max_win_odds")
    max_win_odds = float(max_win_odds_raw) if max_win_odds_raw is not None else None
    retire_srms = bool(weights_cfg.get("retire_srms", False))
    passive_exotics = bool(weights_cfg.get("passive_exotics", False))

    runners = race.get("scored_runners") or []
    if not runners:
        return {
            "win_selection": None,
            "top_10": [],
            "srm_combos": [],
            "exotics": {"exacta": None, "trifecta": None, "first4": None},
        }

    composites = [float(r["composite_score"]) for r in runners]
    field_median_composite = statistics.median(composites)
    tier2_comp_threshold = max(OUTSIDER_MIN_COMPOSITE_FLOOR, field_median_composite + OUTSIDER_FIELD_MEDIAN_OFFSET)

    model_probs = _softmax_probabilities(composites, temperature=temp)
    raw_mkt = [1.0 / float(r["live_win"]) if float(r.get("live_win") or 0) > 1.0 else 0.0 for r in runners]
    mkt_sum = sum(raw_mkt)

    use_benter = pricing_mode == "benter_log_pool" and mkt_sum > 0.5
    if use_benter:
        benter_probs = compute_benter_log_pool_probs(
            runners,
            benter_a=float(weights_cfg.get("benter_a", DEFAULT_BENTER_A)),
            benter_b=float(weights_cfg.get("benter_b", DEFAULT_BENTER_B)),
            composite_center=float(weights_cfg.get("benter_composite_center", DEFAULT_BENTER_COMPOSITE_CENTER)),
            composite_scale=float(weights_cfg.get("benter_composite_scale", DEFAULT_BENTER_COMPOSITE_SCALE)),
        )
        win_probs = benter_probs if benter_probs is not None else [p / (sum(model_probs) or 1.0) for p in model_probs]
    elif mkt_sum > 0.5:
        mkt_probs = [p / mkt_sum for p in raw_mkt]
        blended = [0.72 * mp + 0.28 * kp for mp, kp in zip(model_probs, mkt_probs)]

        # Two-tier market ceiling for $31+ outsiders (relative-to-field threshold):
        # - Tier 2 (fluc >= +30% AND composite >= max(53.5, field_median + 1.0)): up to 8.5x mkt prob + $10.00 floor
        # - Tier 1 (fluc < +25% OR composite < threshold): cap at 2.5x market-implied probability
        # - Transition (+25% <= fluc < +30% AND composite >= threshold): cap at 4.0x market-implied probability
        caps: List[Optional[float]] = []
        for r, kp in zip(runners, mkt_probs):
            lv = float(r.get("live_win") or 0.0)
            fluc_pct = float((r.get("market_fluc") or {}).get("fluc_pct") or 0.0)
            comp = float(r.get("composite_score") or 0.0)
            if lv >= OUTSIDER_ODDS_THRESHOLD and kp > 0.0:
                if fluc_pct >= OUTSIDER_TIER2_MIN_FLUC_PCT and comp >= tier2_comp_threshold:
                    caps.append(min(OUTSIDER_TIER2_MAX_MULT * kp, 1.0 / OUTSIDER_TIER2_MIN_RATED_PRICE))
                elif fluc_pct < OUTSIDER_TIER1_FLUC_CUTOFF or comp < tier2_comp_threshold:
                    caps.append(OUTSIDER_TIER1_MAX_MULT * kp)
                else:
                    caps.append(min(4.0 * kp, 1.0 / OUTSIDER_TIER2_MIN_RATED_PRICE))
            else:
                caps.append(None)

        # Iterative water-filling normalization so capped $31+ runners never exceed their cap
        # after renormalization while total win probabilities still sum cleanly to 1.0.
        win_probs = list(blended)
        locked = [False] * len(win_probs)
        for _ in range(4):
            locked_mass = sum(win_probs[i] for i in range(len(win_probs)) if locked[i])
            free_mass = sum(win_probs[i] for i in range(len(win_probs)) if not locked[i])
            remaining_mass = max(1e-6, 1.0 - locked_mass)
            if free_mass <= 0:
                break
            scale = remaining_mass / free_mass
            any_newly_locked = False
            for i in range(len(win_probs)):
                if not locked[i]:
                    scaled_p = win_probs[i] * scale
                    if caps[i] is not None and scaled_p > caps[i] + 1e-9:
                        win_probs[i] = caps[i]
                        locked[i] = True
                        any_newly_locked = True
                    else:
                        win_probs[i] = scaled_p
            if not any_newly_locked:
                break
    else:
        b_sum = sum(model_probs) or 1.0
        win_probs = [p / b_sum for p in model_probs]

    harville = _harville_top_k_probs(win_probs)

    for idx, (r, h, pi_raw) in enumerate(zip(runners, harville, win_probs)):
        p_for_price = pi_raw if use_benter else h["win"]
        # Keep min(151.0, ...) strictly for display formatting of rated_price
        rated_price = round(min(151.0, max(1.05, 1.0 / max(p_for_price, 1e-4))), 2)
        effective_min_price = 0.0
        if not use_benter:
            lv_check = float(r.get("live_win") or 0.0)
            fluc_check = float((r.get("market_fluc") or {}).get("fluc_pct") or 0.0)
            comp_check = float(r.get("composite_score") or 0.0)
            if (
                lv_check >= OUTSIDER_ODDS_THRESHOLD
                and fluc_check >= OUTSIDER_TIER2_MIN_FLUC_PCT
                and comp_check >= tier2_comp_threshold
            ):
                rated_price = max(OUTSIDER_TIER2_MIN_RATED_PRICE, rated_price)
                effective_min_price = OUTSIDER_TIER2_MIN_RATED_PRICE
        live_win = round(float(r.get("live_win") or 0.0), 2)
        opening_win = round(float(r.get("opening_win") or 0.0), 2)
        # Strict Value Overlay condition computed from UNCLIPPED probability (never fooled by $151.00 display cap!)
        # and respecting the $1.50 minimum odds floor.
        unclipped_fair = (1.0 / p_for_price) if p_for_price > 1e-9 else float("inf")
        if effective_min_price > 0.0:
            unclipped_fair = max(effective_min_price, unclipped_fair)
        is_overlay = bool(
            live_win >= min_win_odds
            and p_for_price > 0.0
            and p_for_price > (1.0 / live_win) + 1e-9
            and live_win > unclipped_fair
        )
        edge_pct = (
            round(((p_for_price * live_win) - 1.0) * 100.0, 1)
            if (live_win > 1.0 and p_for_price > 0.0)
            else 0.0
        )

        r["rank"] = idx + 1
        r["rated_price"] = rated_price
        r["is_value_overlay"] = is_overlay
        r["edge_pct"] = edge_pct
        r["probabilities"] = h
        r["opening_win"] = opening_win
        r["live_win"] = live_win

    # Re-sort strictly by model win probability descending so #1 Win Selection is highest rated
    runners.sort(key=lambda x: x["probabilities"]["win"], reverse=True)
    for idx, r in enumerate(runners):
        r["rank"] = idx + 1

    top1 = runners[0]
    top1_live = float(top1.get("live_win") or 0.0)
    win_skipped = False
    win_skip_badge: Optional[str] = None
    win_skip_reason: Optional[str] = None
    if 1.0 < top1_live < min_win_odds:
        win_skipped = True
        win_skip_badge = f"SKIP · ODDS-ON < ${min_win_odds:.2f}"
        win_skip_reason = f"Skipped: Live odds ${top1_live:.2f} < ${min_win_odds:.2f} min (heavy odds-on)"
    elif max_win_odds is not None and top1_live > max_win_odds:
        win_skipped = True
        cap_lbl = f"${int(max_win_odds)}" if max_win_odds == int(max_win_odds) else f"${max_win_odds:.2f}"
        win_skip_badge = f"SKIP · MAX ODDS > {cap_lbl}"
        win_skip_reason = f"Skipped: Live odds ${top1_live:.2f} > ${max_win_odds:.2f} max cap (longshot excluded)"

    win_selection = {
        "runner_number": top1["runner_number"],
        "name": top1["name"],
        "barrier": top1["barrier"],
        "jockey": top1["jockey"],
        "trainer": top1["trainer"],
        "silk_url": top1.get("silk_url") or "",
        "composite_score": top1["composite_score"],
        "win_prob_pct": round(top1["probabilities"]["win"] * 100.0, 1),
        "rated_price": top1["rated_price"],
        "opening_price": top1["opening_win"],
        "live_price": top1["live_win"],
        "top_fluc": top1.get("top_fluc") or extract_pre_jump_top_fluc(top1),
        "is_value_overlay": top1["is_value_overlay"],
        "edge_pct": top1["edge_pct"],
        "market_fluc": top1["market_fluc"],
        "ai_note": top1.get("ai_note") or "",
        "unit_stake": 0.0 if win_skipped else UNIT_STAKE,
        "skipped": win_skipped,
        "skip_badge": win_skip_badge,
        "skip_reason": win_skip_reason,
    }

    top_10 = [
        {
            "rank": r["rank"],
            "runner_number": r["runner_number"],
            "name": r["name"],
            "barrier": r["barrier"],
            "jockey": r["jockey"],
            "composite_score": r["composite_score"],
            "rated_price": r["rated_price"],
            "live_price": r["live_win"],
            "is_value_overlay": r["is_value_overlay"],
            "fluc_direction": r["market_fluc"]["direction"],
            "fluc_pct": r["market_fluc"]["fluc_pct"],
            "probabilities": r["probabilities"],
        }
        for r in runners[:10]
    ]

    # Suggested Same Race Multi combinations (retired on v1.2; preserved on legacy v1.0/v1.1)
    srm_combos = [] if retire_srms else _build_srm_combos(runners, weights_cfg=weights_cfg)

    # Suggested Exacta, Trifecta, First 4 combinations sized to $10 unit flexi stake (passive shadow on v1.2)
    exotics = _build_exotics(runners)
    if passive_exotics and isinstance(exotics, dict):
        for ek in ("exacta", "trifecta", "first4"):
            if isinstance(exotics.get(ek), dict):
                exotics[ek]["passive_shadow"] = True

    return {
        "win_selection": win_selection,
        "top_10": top_10,
        "srm_combos": srm_combos,
        "exotics": exotics,
    }


def _make_srm_combo(
    leg_count: int,
    label: str,
    legs: List[Dict[str, Any]],
    fair_mult: float,
    discounted_odds: float,
    haircut: float,
    active_runners: int,
    min_odds: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Apply Sportsbet SRM field-size & place-cap rules strictly BEFORE tiered minimum odds gates:
      Step 1 (active_runners < 5): skip all SRMs -> SKIP · MIN FIELD 5
      Step 2 (active_runners == 5 and leg_count >= 3): skip 3-Leg/4-Leg -> SKIP · MIN FIELD 6
      Step 3 (discounted_odds < tiered min_odds: 2L=$2.20, 3L=$3.20, 4L=$5.50): skip -> SKIP · LOW ODDS
    """
    is_skipped = False
    skip_reason: Optional[str] = None
    skip_badge: Optional[str] = None
    eff_min_odds = float(min_odds if min_odds is not None else get_srm_min_odds(leg_count))

    if active_runners < MIN_SRM_FIELD_SIZE:
        is_skipped = True
        skip_reason = "Skipped: Field size < 5 min for SRM"
        skip_badge = "SKIP · MIN FIELD 5"
    elif active_runners < MIN_SRM_TOP4_FIELD_SIZE and leg_count >= 3:
        is_skipped = True
        skip_reason = "Skipped: Top 4 SRM requires 6+ runners"
        skip_badge = "SKIP · MIN FIELD 6"
    elif discounted_odds < eff_min_odds:
        is_skipped = True
        skip_reason = f"Skipped: Est. odds ${discounted_odds:.2f} < ${eff_min_odds:.2f} min (low payout)"
        skip_badge = "SKIP · LOW ODDS"

    return {
        "leg_count": leg_count,
        "label": label,
        "legs": legs,
        "raw_harville_odds": round(fair_mult, 2),
        "haircut_factor": haircut,
        "min_odds_gate": eff_min_odds,
        "estimated_odds": discounted_odds,
        "unit_stake": 0.0 if is_skipped else UNIT_STAKE,
        "skipped": is_skipped,
        "skip_reason": skip_reason,
        "skip_badge": skip_badge,
    }


def _build_srm_combos(
    runners: List[Dict[str, Any]],
    haircut: Optional[float] = None,
    weights_cfg: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    combos: List[Dict[str, Any]] = []
    n = len(runners)

    # 2-leg SRM: #1 Top 2 + #2 Top 3 (0.75x haircut, >= $2.20 min)
    if n >= 2:
        r1, r2 = runners[0], runners[1]
        h2 = get_srm_haircut(2, weights_cfg)
        min2 = get_srm_min_odds(2, weights_cfg)
        raw_prob = max(0.01, r1["probabilities"]["top2"] * r2["probabilities"]["top3"])
        fair_mult = 1.0 / raw_prob
        discounted_odds = round(max(1.25, fair_mult * h2), 2)
        combos.append(
            _make_srm_combo(
                leg_count=2,
                label="2-Leg SRM",
                legs=[
                    {"runner_number": r1["runner_number"], "name": r1["name"], "market": "Top 2", "prob": r1["probabilities"]["top2"]},
                    {"runner_number": r2["runner_number"], "name": r2["name"], "market": "Top 3", "prob": r2["probabilities"]["top3"]},
                ],
                fair_mult=fair_mult,
                discounted_odds=discounted_odds,
                haircut=h2,
                active_runners=n,
                min_odds=min2,
            )
        )

    # 3-leg SRM: #1 Top 2 + #2 Top 3 + #3 Top 4 (0.68x haircut, >= $3.20 min)
    if n >= 3:
        r1, r2, r3 = runners[0], runners[1], runners[2]
        h3 = get_srm_haircut(3, weights_cfg)
        min3 = get_srm_min_odds(3, weights_cfg)
        raw_prob = max(0.005, r1["probabilities"]["top2"] * r2["probabilities"]["top3"] * r3["probabilities"]["top4"])
        fair_mult = 1.0 / raw_prob
        discounted_odds = round(max(1.50, fair_mult * h3), 2)
        combos.append(
            _make_srm_combo(
                leg_count=3,
                label="3-Leg SRM",
                legs=[
                    {"runner_number": r1["runner_number"], "name": r1["name"], "market": "Top 2", "prob": r1["probabilities"]["top2"]},
                    {"runner_number": r2["runner_number"], "name": r2["name"], "market": "Top 3", "prob": r2["probabilities"]["top3"]},
                    {"runner_number": r3["runner_number"], "name": r3["name"], "market": "Top 4", "prob": r3["probabilities"]["top4"]},
                ],
                fair_mult=fair_mult,
                discounted_odds=discounted_odds,
                haircut=h3,
                active_runners=n,
                min_odds=min3,
            )
        )

    # 4-leg SRM: #1 Top 2 + #2 Top 3 + #3 Top 4 + #4 Top 4 (0.62x haircut, >= $5.50 min)
    if n >= 4:
        r1, r2, r3, r4 = runners[0], runners[1], runners[2], runners[3]
        h4 = get_srm_haircut(4, weights_cfg)
        min4 = get_srm_min_odds(4, weights_cfg)
        raw_prob = max(
            0.002,
            r1["probabilities"]["top2"]
            * r2["probabilities"]["top3"]
            * r3["probabilities"]["top4"]
            * r4["probabilities"]["top4"],
        )
        fair_mult = 1.0 / raw_prob
        discounted_odds = round(max(1.50, fair_mult * h4), 2)
        combos.append(
            _make_srm_combo(
                leg_count=4,
                label="4-Leg SRM",
                legs=[
                    {"runner_number": r1["runner_number"], "name": r1["name"], "market": "Top 2", "prob": r1["probabilities"]["top2"]},
                    {"runner_number": r2["runner_number"], "name": r2["name"], "market": "Top 3", "prob": r2["probabilities"]["top3"]},
                    {"runner_number": r3["runner_number"], "name": r3["name"], "market": "Top 4", "prob": r3["probabilities"]["top4"]},
                    {"runner_number": r4["runner_number"], "name": r4["name"], "market": "Top 4", "prob": r4["probabilities"]["top4"]},
                ],
                fair_mult=fair_mult,
                discounted_odds=discounted_odds,
                haircut=h4,
                active_runners=n,
                min_odds=min4,
            )
        )

    return combos


def _normalized_market_probs(runners: List[Dict[str, Any]]) -> Dict[int, float]:
    """
    Return normalized win probabilities derived strictly from LIVE MARKET PRICES (`live_win`),
    never model `rated_price`. Falls back to uniform field probability only if live odds are absent.
    """
    n = max(len(runners), 1)
    live_entries = {
        int(r["runner_number"]): 1.0 / float(r.get("live_win") or 0.0)
        for r in runners
        if float(r.get("live_win") or 0.0) > 1.0
    }
    raw: Dict[int, float] = {}
    fallback_p = min(live_entries.values()) * 0.5 if live_entries else (1.0 / n)
    for r in runners:
        rn = int(r["runner_number"])
        raw[rn] = live_entries.get(rn, max(0.005, fallback_p))
    total = sum(raw.values()) or 1.0
    return {rn: p / total for rn, p in raw.items()}


def _harville_ordered_prob(order: List[int], probs: Dict[int, float]) -> float:
    """Harville conditional probability of an exact finishing order (e.g. [1st, 2nd, 3rd])."""
    p_total = 1.0
    remaining = 1.0
    for rn in order:
        pr = max(1e-5, probs.get(rn, 0.01))
        p_total *= pr / max(remaining, 1e-5)
        remaining -= pr
        if remaining <= 1e-4:
            remaining = 1e-4
    return max(1e-6, min(0.99, p_total))


def _build_single_exotic(
    ex_key: str,
    label: str,
    legs: List[List[int]],
    combos_count: int,
    anchor_order: List[int],
    n_active: int,
    is_short_fav: bool,
    mkt_probs: Dict[int, float],
    anchor_live_win: Optional[float] = None,
    covered_combos: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    min_req = MIN_EXOTIC_RUNNERS[ex_key]
    display = " / ".join(",".join(map(str, leg)) for leg in legs)
    structure = "Banker (Short Fav)" if is_short_fav else "Standard"

    if n_active < min_req:
        return {
            "type": label,
            "legs": legs,
            "combinations": combos_count,
            "flexi_pct": 0.0,
            "unit_stake": 0.0,
            "display": display,
            "structure": structure,
            "est_anchor_div": None,
            "est_anchor_return": None,
            "skipped": True,
            "skip_badge": f"SKIP · MIN FIELD {min_req}",
            "skip_reason": f"Skipped: Only {n_active} active runners (min {min_req} required for {label})",
        }

    # Strictly live-market-priced Harville $1 dividend across anchor AND all covered ticket combinations
    anchor_prob = _harville_ordered_prob(anchor_order, mkt_probs)
    est_anchor_div = round(TAB_EXOTIC_POOL_FACTOR / anchor_prob, 2)
    effective_est_div = est_anchor_div
    if covered_combos:
        combo_divs = [
            round(TAB_EXOTIC_POOL_FACTOR / _harville_ordered_prob(list(combo), mkt_probs), 2)
            for combo in covered_combos
        ]
        if combo_divs:
            effective_est_div = min(effective_est_div, min(combo_divs))

    est_anchor_return = round(effective_est_div * (UNIT_STAKE / max(combos_count, 1)), 2)
    flexi_pct = round((UNIT_STAKE / max(combos_count, 1)) * 100.0, 2)
    min_div = MIN_EXOTIC_DIVIDEND[ex_key]

    # Gate 1: Anchor live odds floor (>= $1.40) so $1.10-$1.35 odds-on anchors never produce $2.00 Exactas
    if anchor_live_win is not None and 1.0 < float(anchor_live_win) < MIN_EXOTIC_ANCHOR_ODDS:
        return {
            "type": label,
            "legs": legs,
            "combinations": combos_count,
            "flexi_pct": flexi_pct,
            "unit_stake": 0.0,
            "display": display,
            "structure": structure,
            "est_anchor_div": effective_est_div,
            "est_anchor_return": est_anchor_return,
            "min_official_div": min_div,
            "skipped": True,
            "skip_badge": "SKIP · ODDS-ON ANCHOR",
            "skip_reason": (
                f"Skipped: Anchor odds ${float(anchor_live_win):.2f} < ${MIN_EXOTIC_ANCHOR_ODDS:.2f} min "
                f"(Est. $1 div ${effective_est_div:.2f})"
            ),
        }

    # Gate 2: Market-priced estimated $1 official dividend floor ($10 Exacta / $35 Trifecta / $80 First 4)
    if effective_est_div < min_div:
        fav_tag = "short fav / " if is_short_fav else ""
        return {
            "type": label,
            "legs": legs,
            "combinations": combos_count,
            "flexi_pct": flexi_pct,
            "unit_stake": 0.0,
            "display": display,
            "structure": structure,
            "est_anchor_div": effective_est_div,
            "est_anchor_return": est_anchor_return,
            "min_official_div": min_div,
            "skipped": True,
            "skip_badge": "SKIP · LOW DIV",
            "skip_reason": (
                f"Skipped: Est. $1 div ${effective_est_div:.2f} < ${min_div:.2f} min "
                f"({fav_tag}{combos_count} combos)"
            ),
        }

    return {
        "type": label,
        "legs": legs,
        "combinations": combos_count,
        "flexi_pct": flexi_pct,
        "unit_stake": UNIT_STAKE,
        "display": display,
        "structure": structure,
        "est_anchor_div": effective_est_div,
        "est_anchor_return": est_anchor_return,
        "min_official_div": min_div,
        "skipped": False,
        "skip_badge": None,
        "skip_reason": None,
    }


def _build_exotics(runners: List[Dict[str, Any]]) -> Dict[str, Any]:
    nums = [int(r["runner_number"]) for r in runners]
    n = len(nums)
    if n < 2:
        return {"exacta": None, "trifecta": None, "first4": None}

    mkt_probs = _normalized_market_probs(runners)
    live_win_map = {int(r["runner_number"]): float(r.get("live_win") or 0.0) for r in runners}

    # Short-priced favourite anchored on top (< $2.30) triggers tight banker standout combos
    top1_live = live_win_map.get(nums[0], 0.0)
    is_short_fav = bool(1.0 < top1_live < SHORT_FAV_ODDS_THRESHOLD)

    def _leg1_min_live(leg1_nums: List[int]) -> Optional[float]:
        valid = [live_win_map.get(rn, 0.0) for rn in leg1_nums if live_win_map.get(rn, 0.0) > 1.0]
        return min(valid) if valid else None

    # Exacta: Standard 1,2 / 1,2,3 (4 combos · 250%) | Short Fav 1 / 2,3 (2 combos · 500%)
    if is_short_fav:
        ex_legs = [nums[:1], nums[1:3]]
    else:
        ex_legs = [nums[:2], nums[:3]]
    ex_combos = [(a, b) for a in ex_legs[0] for b in ex_legs[1] if a != b]
    exacta = _build_single_exotic(
        ex_key="exacta",
        label="Exacta",
        legs=ex_legs,
        combos_count=len(ex_combos),
        anchor_order=nums[:2],
        n_active=n,
        is_short_fav=is_short_fav,
        mkt_probs=mkt_probs,
        anchor_live_win=_leg1_min_live(ex_legs[0]),
        covered_combos=ex_combos,
    )

    # Trifecta: Standard 1,2 / 1,2,3,4 / 1,2,3,4,5 (18 combos · 55.6%) | Short Fav 1 / 2,3,4 / 2,3,4 (6 combos · 166.7%)
    if is_short_fav:
        tri_legs = [nums[:1], nums[1:4], nums[1:4]]
    else:
        tri_legs = [nums[:2], nums[:4], nums[:5]]
    tri_combos = [(a, b, c) for a in tri_legs[0] for b in tri_legs[1] for c in tri_legs[2] if len({a, b, c}) == 3]
    trifecta = _build_single_exotic(
        ex_key="trifecta",
        label="Trifecta",
        legs=tri_legs,
        combos_count=len(tri_combos),
        anchor_order=nums[:3],
        n_active=n,
        is_short_fav=is_short_fav,
        mkt_probs=mkt_probs,
        anchor_live_win=_leg1_min_live(tri_legs[0]),
        covered_combos=tri_combos,
    )

    # First 4: Standard 1,2 / 1,2,3,4 / 1,2,3,4 / 1,2,3,4,5 (24 combos · 41.7%)
    #          Short Fav 1 / 2,3 / 2,3,4 / 2,3,4,5 (8 combos · 125%)
    if is_short_fav:
        f4_legs = [nums[:1], nums[1:3], nums[1:4], nums[1:5]]
    else:
        f4_legs = [nums[:2], nums[:4], nums[:4], nums[:5]]
    f4_combos = [
        (a, b, c, d)
        for a in f4_legs[0]
        for b in f4_legs[1]
        for c in f4_legs[2]
        for d in f4_legs[3]
        if len({a, b, c, d}) == 4
    ]
    first4 = _build_single_exotic(
        ex_key="first4",
        label="First 4",
        legs=f4_legs,
        combos_count=len(f4_combos),
        anchor_order=nums[:4],
        n_active=n,
        is_short_fav=is_short_fav,
        mkt_probs=mkt_probs,
        anchor_live_win=_leg1_min_live(f4_legs[0]),
        covered_combos=f4_combos,
    )

    return {"exacta": exacta, "trifecta": trifecta, "first4": first4}


def build_meeting_quaddie(meeting: Dict[str, Any], meeting_races: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Generate a $10 flexi Quaddie ticket across the official 4 quaddie races."""
    q_nums = meeting.get("quaddie_races") or []
    if len(q_nums) != 4:
        # Default to last 4 races of the meeting if official quaddie list absent
        sorted_r = sorted(meeting_races, key=lambda r: int(r.get("race_number") or 0))
        if len(sorted_r) < 4:
            return None
        q_nums = [int(r["race_number"]) for r in sorted_r[-4:]]

    race_by_num = {int(r.get("race_number") or 0): r for r in meeting_races}
    legs = []
    total_combos = 1
    for rnum in q_nums:
        r = race_by_num.get(int(rnum))
        if not r:
            return None
        top_runners = (r.get("top_10") or [])[:3]
        if not top_runners:
            return None
        # Take top 2 if clear standout (win prob >= 30%), else top 3
        pick_count = 2 if float(top_runners[0]["probabilities"]["win"]) >= 0.30 else min(3, len(top_runners))
        selected = [int(x["runner_number"]) for x in top_runners[:pick_count]]
        total_combos *= len(selected)
        legs.append(
            {
                "race_id": r["race_id"],
                "race_number": int(rnum),
                "race_name": r.get("name") or f"Race {rnum}",
                "runner_numbers": selected,
                "runner_names": [x["name"] for x in top_runners[:pick_count]],
            }
        )

    return {
        "meeting_slug": meeting.get("meeting_slug"),
        "meeting_name": meeting.get("display_name") or meeting.get("name"),
        "date": meeting.get("date"),
        "quaddie_races": q_nums,
        "legs": legs,
        "combinations": total_combos,
        "flexi_pct": round((UNIT_STAKE / max(total_combos, 1)) * 100.0, 2),
        "unit_stake": UNIT_STAKE,
        "display": " / ".join(",".join(map(str, leg["runner_numbers"])) for leg in legs),
    }
