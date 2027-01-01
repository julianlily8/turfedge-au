from __future__ import annotations

import itertools
import math
import statistics
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.engine.scorer_23pt import extract_pre_jump_top_fluc, load_factor_weights

MIN_WIN_ODDS = 1.50
MAX_WIN_ODDS_V1_2 = 15.00
MAX_WIN_ODDS_V2_0 = 15.00
DEFAULT_BENTER_A = 1.03
DEFAULT_BENTER_B = 0.24
DEFAULT_BENTER_COMPOSITE_CENTER = 50.0
DEFAULT_BENTER_COMPOSITE_SCALE = 10.0
DEFAULT_CONVEX_LAMBDA = 0.85
MIN_EXOTIC_ANCHOR_ODDS = 1.40
MIN_FLEXI_PCT = 1.0
UNIT_STAKE = 10.0
SHORT_FAV_ODDS_THRESHOLD = 2.30
TAB_EXOTIC_POOL_FACTOR = 0.79
TAB_EXOTIC_POOL_FACTORS = {
    "quinella": 0.84,
    "exacta": 0.82,
    "trifecta": 0.79,
    "first4": 0.76,
}

# Minimum estimated $1 official dividend gates by exotic type
MIN_EXOTIC_DIVIDEND = {
    "quinella": 5.00,
    "exacta": 10.00,
    "trifecta": 35.00,
    "first4": 80.00,
}
# Legacy alias retained for backward compatibility
MIN_EXOTIC_RETURN = MIN_EXOTIC_DIVIDEND
MIN_EXOTIC_PROJECTED_RETURN = MIN_EXOTIC_DIVIDEND["exacta"]

# Two-tier market ceiling for $31+ outsiders (legacy_72_28 / shadow_v1_0 path)
OUTSIDER_ODDS_THRESHOLD = 31.0
OUTSIDER_TIER1_MAX_MULT = 2.5
OUTSIDER_TIER2_MAX_MULT = 8.5
OUTSIDER_TIER1_FLUC_CUTOFF = 25.0
OUTSIDER_TIER2_MIN_FLUC_PCT = 30.0
OUTSIDER_MIN_COMPOSITE_FLOOR = 53.5
OUTSIDER_FIELD_MEDIAN_OFFSET = 1.0
OUTSIDER_TIER2_MIN_RATED_PRICE = 10.00

MIN_EXOTIC_RUNNERS = {
    "quinella": 5,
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
    Archived v1.2 Benter conditional-logit log-pool win probabilities:
        eta_i = a * ln(max(p_mkt_i, 1e-12)) + b * ((composite_i - 50.0) / 10.0)
        p_i   = softmax(eta)_i
    Retained untouched for v1.2 archival/parity tests.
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


def compute_convex_log_pool_probs(
    runners: List[Dict[str, Any]],
    *,
    convex_lambda: float = DEFAULT_CONVEX_LAMBDA,
    temperature: float = 0.95,
) -> Optional[List[float]]:
    """
    v2.0 convex log-pool win probabilities (eliminates favourite double-counting):
        p_fund_i = softmax((composite_i - mean) / (max(std, 4.0) * temperature))
        eta_i    = lambda * ln(max(p_mkt_i, 1e-12)) + (1 - lambda) * ln(max(p_fund_i, 1e-12))
        p_i      = softmax(eta)_i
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

    lam = max(0.0, min(1.0, float(convex_lambda)))
    composites = [float(r.get("composite_score") or 50.0) for r in runners]
    p_funds = _softmax_probabilities(composites, temperature=temperature)

    etas: List[float] = []
    for rm, pf in zip(raw_mkt, p_funds):
        p_mkt = (rm / mkt_sum) if rm > 0.0 else fallback_p
        eta = lam * math.log(max(p_mkt, 1e-12)) + (1.0 - lam) * math.log(max(pf, 1e-12))
        etas.append(eta)

    max_eta = max(etas)
    exps = [math.exp(max(-500.0, min(500.0, e - max_eta))) for e in etas]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def _harville_top_k_probs(win_probs: List[float]) -> List[Dict[str, float]]:
    """
    Compute Plackett-Luce / Harville Top 2, Top 3, Top 4, and Top 10 probabilities for each runner.
    """
    n = len(win_probs)
    if n == 0:
        return []

    out: List[Dict[str, float]] = []
    for i, pi in enumerate(win_probs):
        p_2nd = sum(
            pj * (pi / max(1.0 - pj, 1e-9))
            for j, pj in enumerate(win_probs)
            if j != i
        )
        p_top2 = min(0.995, pi + p_2nd)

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

            if n <= 3:
                p_top4 = 1.0
            elif n == 4:
                p_top4 = 1.0
            else:
                ratio_3_to_2 = (1.0 - p_top3) / max(1.0 - p_top2, 1e-6)
                ratio_3_to_2 = max(0.35, min(0.96, ratio_3_to_2))
                p_top4 = min(0.995, max(p_top3, 1.0 - (1.0 - p_top3) * ratio_3_to_2))

        if n <= 10:
            p_top10 = 1.0
        else:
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


def _select_v2_win_and_exotic_order(
    runners: List[Dict[str, Any]],
    *,
    min_win_odds: float,
    max_win_odds: Optional[float],
) -> Tuple[Dict[str, Any], bool, Optional[str], Optional[str], List[Dict[str, Any]]]:
    """
    v2.0 Selection Rule (`no_vig_edge`):
      - Among active runners with `min_win_odds <= live_win <= max_win_odds` and `no_vig_edge_raw > 0`,
        select the runner with highest `no_vig_edge_raw`
        (tie-break: higher `composite_score` -> higher `p_model` -> lower `runner_number`).
      - If zero runners qualify, mark `win_selection` skipped (`no_qualifying_overlay`) — never force a bet.
      - Exotic anchor order: lead with `No-Vig Edge #1` (or `Rating #1` if no overlay qualifies),
        followed by remaining runners ordered by calibrated `p_model` descending.
    """
    in_band = [
        r
        for r in runners
        if float(r.get("live_win") or 0.0) >= min_win_odds
        and (max_win_odds is None or float(r.get("live_win") or 0.0) <= max_win_odds)
    ]
    qualifying = [
        r
        for r in in_band
        if float(r.get("_no_vig_edge_raw") or 0.0) > 1e-9
    ]

    if qualifying:
        chosen = max(
            qualifying,
            key=lambda r: (
                float(r.get("_no_vig_edge_raw") or 0.0),
                float(r.get("composite_score") or 0.0),
                float((r.get("probabilities") or {}).get("win") or 0.0),
                -int(r.get("runner_number") or 0),
            ),
        )
        exotic_order = [chosen] + [r for r in runners if int(r["runner_number"]) != int(chosen["runner_number"])]
        return chosen, False, None, None, exotic_order

    # Zero qualifying overlays -> skip Win cleanly; anchor exotics with Rating #1 (preferring in-band)
    rating_pool = in_band if in_band else runners
    rating_anchor = max(
        rating_pool,
        key=lambda r: (
            float(r.get("composite_score") or 0.0),
            float((r.get("probabilities") or {}).get("win") or 0.0),
            -int(r.get("runner_number") or 0),
        ),
    )
    exotic_order = [rating_anchor] + [
        r for r in runners if int(r["runner_number"]) != int(rating_anchor["runner_number"])
    ]
    return (
        runners[0],
        True,
        "SKIP · NO EDGE",
        "no_qualifying_overlay",
        exotic_order,
    )


def price_and_generate_bets(race: Dict[str, Any], weights_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Convert 25-point scores into calibrated Win / Top 2 / Top 3 / Top 4 / Top 10 probabilities,
    Model Rated Prices, Value Overlay & No-Vig Edge flags, Win Selection, and suggested
    Quinella / Exacta / Trifecta / First 4 combinations (SRM completely removed).
    Supports:
      - `convex_log_pool` (v2.0 live default, lambda=0.85, No-Vig Edge > 0% selector)
      - `benter_log_pool` (archived v1.2 parity path)
      - `legacy_72_28` (frozen shadow_v1_0 control path)
    """
    weights_cfg = weights_cfg or load_factor_weights()
    temp = float(weights_cfg.get("softmax_temperature", 0.95))
    pricing_mode = str(weights_cfg.get("pricing_mode") or "legacy_72_28").strip().lower()
    selection_rule = str(
        weights_cfg.get("selection_rule")
        or ("no_vig_edge" if pricing_mode == "convex_log_pool" else "p_model")
    ).strip().lower()
    min_win_odds = float(weights_cfg.get("min_win_odds", MIN_WIN_ODDS))
    max_win_odds_raw = weights_cfg.get("max_win_odds")
    max_win_odds = float(max_win_odds_raw) if max_win_odds_raw is not None else None
    passive_exotics = bool(weights_cfg.get("passive_exotics", False))

    runners = race.get("scored_runners") or []
    if not runners:
        return {
            "pricing_mode": pricing_mode,
            "win_selection": None,
            "top_10": [],
            "exotics": {"quinella": None, "exacta": None, "trifecta": None, "first4": None},
        }

    composites = [float(r["composite_score"]) for r in runners]
    field_median_composite = statistics.median(composites)
    tier2_comp_threshold = max(OUTSIDER_MIN_COMPOSITE_FLOOR, field_median_composite + OUTSIDER_FIELD_MEDIAN_OFFSET)

    model_probs = _softmax_probabilities(composites, temperature=temp)
    raw_mkt = [1.0 / float(r["live_win"]) if float(r.get("live_win") or 0) > 1.0 else 0.0 for r in runners]
    mkt_sum = sum(raw_mkt)

    use_convex = pricing_mode == "convex_log_pool" and mkt_sum > 0.5
    use_benter = pricing_mode == "benter_log_pool" and mkt_sum > 0.5
    use_log_pool = use_convex or use_benter

    if use_convex:
        convex_probs = compute_convex_log_pool_probs(
            runners,
            convex_lambda=float(weights_cfg.get("convex_lambda", DEFAULT_CONVEX_LAMBDA)),
            temperature=temp,
        )
        win_probs = convex_probs if convex_probs is not None else [p / (sum(model_probs) or 1.0) for p in model_probs]
    elif use_benter:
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
    nv_mkt_probs = [rm / mkt_sum if (mkt_sum > 0.5 and rm > 0.0) else 0.0 for rm in raw_mkt]

    for idx, (r, h, pi_raw, p_nv) in enumerate(zip(runners, harville, win_probs, nv_mkt_probs)):
        p_for_price = pi_raw if use_log_pool else h["win"]
        rated_price = round(min(151.0, max(1.05, 1.0 / max(p_for_price, 1e-4))), 2)
        effective_min_price = 0.0
        if not use_log_pool:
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
        no_vig_edge_raw = ((p_for_price / p_nv) - 1.0) if (p_nv > 1e-9 and p_for_price > 0.0) else 0.0
        no_vig_edge_pct = round(no_vig_edge_raw * 100.0, 1) if (p_nv > 1e-9 and p_for_price > 0.0) else 0.0

        r["rank"] = idx + 1
        r["rated_price"] = rated_price
        r["is_value_overlay"] = is_overlay
        r["edge_pct"] = edge_pct
        r["no_vig_edge_pct"] = no_vig_edge_pct
        r["_no_vig_edge_raw"] = no_vig_edge_raw
        r["probabilities"] = h
        r["opening_win"] = opening_win
        r["live_win"] = live_win

    # Keep scored_runners sorted strictly by calibrated win probability descending (Log-Loss/Brier/ECE benchmark)
    runners.sort(key=lambda x: x["probabilities"]["win"], reverse=True)
    for idx, r in enumerate(runners):
        r["rank"] = idx + 1

    if selection_rule == "no_vig_edge":
        chosen_runner, win_skipped, win_skip_badge, win_skip_reason, exotic_runners = _select_v2_win_and_exotic_order(
            runners,
            min_win_odds=min_win_odds,
            max_win_odds=max_win_odds,
        )
    else:
        chosen_runner = runners[0]
        exotic_runners = list(runners)
        top1_live = float(chosen_runner.get("live_win") or 0.0)
        win_skipped = False
        win_skip_badge = None
        win_skip_reason = None
        if 1.0 < top1_live < min_win_odds:
            win_skipped = True
            win_skip_badge = f"SKIP · ODDS-ON < ${min_win_odds:.2f}"
            win_skip_reason = f"Skipped: Live odds ${top1_live:.2f} < ${min_win_odds:.2f} min (heavy odds-on)"
        elif max_win_odds is not None and top1_live > max_win_odds:
            win_skipped = True
            cap_lbl = f"${int(max_win_odds)}" if max_win_odds == int(max_win_odds) else f"${max_win_odds:.2f}"
            win_skip_badge = f"SKIP · MAX ODDS > {cap_lbl}"
            win_skip_reason = f"Skipped: Live odds ${top1_live:.2f} > ${max_win_odds:.2f} max cap (longshot excluded)"

    # Clean internal scratch key before returning
    for r in runners:
        r.pop("_no_vig_edge_raw", None)

    win_selection = {
        "runner_number": chosen_runner["runner_number"],
        "name": chosen_runner["name"],
        "barrier": chosen_runner["barrier"],
        "jockey": chosen_runner["jockey"],
        "trainer": chosen_runner["trainer"],
        "silk_url": chosen_runner.get("silk_url") or "",
        "composite_score": chosen_runner["composite_score"],
        "win_prob_pct": round(chosen_runner["probabilities"]["win"] * 100.0, 1),
        "rated_price": chosen_runner["rated_price"],
        "opening_price": chosen_runner["opening_win"],
        "live_price": chosen_runner["live_win"],
        "live_place": round(float(chosen_runner.get("live_place") or 0.0), 2) if float(chosen_runner.get("live_place") or 0.0) > 1.0 else None,
        "top_fluc": chosen_runner.get("top_fluc") or extract_pre_jump_top_fluc(chosen_runner),
        "is_value_overlay": chosen_runner["is_value_overlay"],
        "edge_pct": chosen_runner["edge_pct"],
        "no_vig_edge_pct": chosen_runner.get("no_vig_edge_pct", 0.0),
        "selection_rule": selection_rule,
        "market_fluc": chosen_runner["market_fluc"],
        "ai_note": chosen_runner.get("ai_note") or "",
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
            "no_vig_edge_pct": r.get("no_vig_edge_pct", 0.0),
            "fluc_direction": r["market_fluc"]["direction"],
            "fluc_pct": r["market_fluc"]["fluc_pct"],
            "probabilities": r["probabilities"],
        }
        for r in runners[:10]
    ]

    exotics = _build_exotics(exotic_runners)
    if passive_exotics and isinstance(exotics, dict):
        for ek in ("quinella", "exacta", "trifecta", "first4"):
            if isinstance(exotics.get(ek), dict):
                exotics[ek]["passive_shadow"] = True

    return {
        "pricing_mode": pricing_mode,
        "win_selection": win_selection,
        "top_10": top_10,
        "exotics": exotics,
    }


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


def _harville_ordered_prob(order: List[int], mkt_probs: Dict[int, float]) -> float:
    """Exact Harville ordered finishing probability for an Exacta/Trifecta/First 4 anchor sequence."""
    remaining = 1.0
    p_total = 1.0
    for rn in order:
        p = max(0.004, min(0.95, float(mkt_probs.get(int(rn), 0.03))))
        p_total *= min(0.98, p / max(remaining, 1e-4))
        remaining -= p
        if remaining <= 1e-4:
            remaining = 1e-4
    return max(1e-6, min(0.99, p_total))


def _harville_quinella_prob(a: int, b: int, mkt_probs: Dict[int, float]) -> float:
    """Exact Harville unordered Top-2 probability: P(a 1st, b 2nd) + P(b 1st, a 2nd)."""
    return min(0.99, _harville_ordered_prob([a, b], mkt_probs) + _harville_ordered_prob([b, a], mkt_probs))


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
    unordered_pair: bool = False,
) -> Dict[str, Any]:
    min_req = MIN_EXOTIC_RUNNERS[ex_key]
    display = (
        f"Box {','.join(map(str, legs[0]))}"
        if (unordered_pair and len(legs) == 1)
        else " / ".join(",".join(map(str, leg)) for leg in legs)
    )
    structure = "Banker (Short Fav)" if is_short_fav else ("Boxed" if unordered_pair else "Standard")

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

    flexi_pct = round((UNIT_STAKE / max(combos_count, 1)) * 100.0, 2)
    # AU operator minimum flexi % guard (>= 1.0%)
    if flexi_pct < MIN_FLEXI_PCT:
        return {
            "type": label,
            "legs": legs,
            "combinations": combos_count,
            "flexi_pct": flexi_pct,
            "unit_stake": 0.0,
            "display": display,
            "structure": structure,
            "est_anchor_div": None,
            "est_anchor_return": None,
            "skipped": True,
            "skip_badge": "SKIP · MIN FLEXI",
            "skip_reason": f"Skipped: Flexi {flexi_pct:.2f}% < {MIN_FLEXI_PCT:.1f}% AU operator minimum ({combos_count} combos)",
        }

    pool_factor = TAB_EXOTIC_POOL_FACTORS.get(ex_key, TAB_EXOTIC_POOL_FACTOR)
    if unordered_pair:
        anchor_prob = _harville_quinella_prob(anchor_order[0], anchor_order[1], mkt_probs)
    else:
        anchor_prob = _harville_ordered_prob(anchor_order, mkt_probs)
    est_anchor_div = round(pool_factor / anchor_prob, 2)
    effective_est_div = est_anchor_div
    if covered_combos:
        combo_divs = [
            round(
                pool_factor
                / (
                    _harville_quinella_prob(combo[0], combo[1], mkt_probs)
                    if unordered_pair
                    else _harville_ordered_prob(list(combo), mkt_probs)
                ),
                2,
            )
            for combo in covered_combos
        ]
        if combo_divs:
            effective_est_div = min(effective_est_div, min(combo_divs))

    est_anchor_return = round(effective_est_div * (UNIT_STAKE / max(combos_count, 1)), 2)
    min_div = MIN_EXOTIC_DIVIDEND[ex_key]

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
        "unit_stake": round(UNIT_STAKE, 2),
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
        return {"quinella": None, "exacta": None, "trifecta": None, "first4": None}

    mkt_probs = _normalized_market_probs(runners)
    live_win_map = {int(r["runner_number"]): float(r.get("live_win") or 0.0) for r in runners}

    top2_live = [live_win_map.get(rn, 0.0) for rn in nums[:2] if live_win_map.get(rn, 0.0) > 1.0]
    is_short_fav = bool(top2_live and min(top2_live) < SHORT_FAV_ODDS_THRESHOLD)

    def _leg1_min_live(leg1_nums: List[int]) -> Optional[float]:
        valid = [live_win_map.get(rn, 0.0) for rn in leg1_nums if live_win_map.get(rn, 0.0) > 1.0]
        return min(valid) if valid else None

    # Quinella: Short Fav 1 / 2,3 (2 unordered pairs · 500%) | Standard Box 1,2,3 (3 unordered pairs · 333.33%)
    if is_short_fav and n >= 3:
        q_legs = [nums[:1], nums[1:3]]
        q_combos = sorted({(min(nums[0], b), max(nums[0], b)) for b in nums[1:3] if b != nums[0]})
    elif n >= 3:
        q_legs = [nums[:3]]
        q_combos = [(min(a, b), max(a, b)) for a, b in itertools.combinations(nums[:3], 2)]
    else:
        q_legs = [nums[:2]]
        q_combos = [(min(nums[0], nums[1]), max(nums[0], nums[1]))]

    quinella = _build_single_exotic(
        ex_key="quinella",
        label="Quinella",
        legs=q_legs,
        combos_count=len(q_combos),
        anchor_order=nums[:2],
        n_active=n,
        is_short_fav=is_short_fav,
        mkt_probs=mkt_probs,
        anchor_live_win=_leg1_min_live(q_legs[0]),
        covered_combos=q_combos,
        unordered_pair=True,
    )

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

    return {"quinella": quinella, "exacta": exacta, "trifecta": trifecta, "first4": first4}


def _build_multi_leg_ticket(
    meeting: Dict[str, Any],
    meeting_races: List[Dict[str, Any]],
    leg_race_numbers: List[int],
    *,
    ticket_type: str,
    max_picks_per_leg: int = 3,
) -> Optional[Dict[str, Any]]:
    """Build a $10 flexi multi-leg ticket (Quaddie, Early Quaddie, or Running Double) with >=1% flexi guard."""
    if not leg_race_numbers:
        return None
    race_by_num = {int(r.get("race_number") or 0): r for r in meeting_races}
    legs = []
    total_combos = 1
    for rnum in leg_race_numbers:
        r = race_by_num.get(int(rnum))
        if not r:
            return None
        full_top10 = list(r.get("top_10") or [])
        if not full_top10:
            return None
        # Anchor with win_selection first (searching full top_10 / scored_runners BEFORE slicing),
        # then remaining top p_model runners up to max_picks_per_leg.
        ws = r.get("win_selection") or {}
        ws_rn = int(ws.get("runner_number") or 0) if (ws and not ws.get("skipped")) else 0
        ordered_cands = list(full_top10)
        if ws_rn > 0:
            ws_item = next((x for x in ordered_cands if int(x.get("runner_number") or 0) == ws_rn), None)
            if ws_item is None:
                ws_item = next(
                    (
                        x
                        for x in (r.get("scored_runners") or [])
                        if isinstance(x, dict) and not x.get("is_scratched") and int(x.get("runner_number") or 0) == ws_rn
                    ),
                    None,
                )
            if ws_item is not None:
                ordered_cands = [ws_item] + [x for x in ordered_cands if int(x.get("runner_number") or 0) != ws_rn]
        ordered_cands = ordered_cands[:max_picks_per_leg]
        pick_count = 2 if float(ordered_cands[0]["probabilities"]["win"]) >= 0.30 else min(max_picks_per_leg, len(ordered_cands))
        selected = [int(x["runner_number"]) for x in ordered_cands[:pick_count]]
        total_combos *= len(selected)
        legs.append(
            {
                "race_id": r["race_id"],
                "race_number": int(rnum),
                "race_name": r.get("name") or f"Race {rnum}",
                "runner_numbers": selected,
                "runner_names": [x["name"] for x in ordered_cands[:pick_count]],
            }
        )

    flexi_pct = round((UNIT_STAKE / max(total_combos, 1)) * 100.0, 2)
    if flexi_pct < MIN_FLEXI_PCT:
        return None

    return {
        "type": ticket_type,
        "meeting_slug": meeting.get("meeting_slug"),
        "meeting_name": meeting.get("display_name") or meeting.get("name"),
        "date": meeting.get("date"),
        "leg_races": [int(x) for x in leg_race_numbers],
        "quaddie_races": [int(x) for x in leg_race_numbers] if ticket_type in ("quaddie", "early_quaddie") else None,
        "legs": legs,
        "combinations": total_combos,
        "flexi_pct": flexi_pct,
        "unit_stake": round(UNIT_STAKE, 2),
        "display": " / ".join(",".join(map(str, leg["runner_numbers"])) for leg in legs),
    }


def build_meeting_quaddie(meeting: Dict[str, Any], meeting_races: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Generate a $10 flexi Quaddie ticket across the official 4 quaddie races."""
    q_nums = [int(x) for x in (meeting.get("quaddie_races") or []) if str(x).isdigit()]
    if len(q_nums) != 4:
        sorted_r = sorted(meeting_races, key=lambda r: int(r.get("race_number") or 0))
        if len(sorted_r) < 4:
            return None
        q_nums = [int(r["race_number"]) for r in sorted_r[-4:]]
    return _build_multi_leg_ticket(meeting, meeting_races, q_nums, ticket_type="quaddie", max_picks_per_leg=3)


def build_meeting_early_quaddie(meeting: Dict[str, Any], meeting_races: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Generate a $10 flexi Early Quaddie ticket STRICTLY when official `early_quaddie_races` (4 distinct races)
    are declared by the upstream feed and the meeting has >= 6 races (never blindly assume R1-R4!).
    """
    eq_nums = [int(x) for x in (meeting.get("early_quaddie_races") or []) if str(x).isdigit()]
    if len(eq_nums) != 4 or len(set(eq_nums)) != 4:
        return None
    if len(meeting_races) < 6:
        return None
    return _build_multi_leg_ticket(meeting, meeting_races, eq_nums, ticket_type="early_quaddie", max_picks_per_leg=3)


def build_meeting_running_doubles(meeting: Dict[str, Any], meeting_races: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Generate $10 flexi Running Double tickets across consecutive race pairs `(R_k, R_{k+1})`
    (using official `running_double_pairs` when provided, otherwise consecutive pairs on >= 2-race cards).
    """
    raw_pairs = meeting.get("running_double_pairs") or []
    pairs: List[Tuple[int, int]] = []
    for pair in raw_pairs:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            try:
                a, b = int(pair[0]), int(pair[1])
                if a > 0 and b > a:
                    pairs.append((a, b))
            except (TypeError, ValueError):
                continue
    if not pairs:
        sorted_nums = sorted({int(r.get("race_number") or 0) for r in meeting_races if int(r.get("race_number") or 0) > 0})
        pairs = [(a, b) for a, b in zip(sorted_nums, sorted_nums[1:]) if b == a + 1]

    tickets: List[Dict[str, Any]] = []
    for a, b in pairs:
        t = _build_multi_leg_ticket(meeting, meeting_races, [a, b], ticket_type="running_double", max_picks_per_leg=2)
        if t:
            t["pair_key"] = f"R{a}-R{b}"
            tickets.append(t)
    return tickets
