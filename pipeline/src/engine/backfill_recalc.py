from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.src.engine.pricing import build_meeting_quaddie, price_and_generate_bets
from pipeline.src.engine.scorer_23pt import (
    NEUTRAL_SCORE,
    clamp,
    compute_wind_impact_audit,
    load_factor_weights,
    load_factor_weights_v1,
    load_factor_weights_v1_2,
    rescore_runners_with_weights,
    resolve_model_version_for_date,
)
from pipeline.src.engine.settlement import (
    _extract_locked_scored_runners,
    settle_meeting_quaddie,
    settle_race,
    _settle_quaddie_ticket,
)
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.weather import has_valid_weather_wind


def _days_between_iso(date_a: Optional[str], date_b: Optional[str]) -> Optional[int]:
    if not date_a or not date_b:
        return None
    try:
        da = datetime.strptime(str(date_a)[:10], "%Y-%m-%d").date()
        db = datetime.strptime(str(date_b)[:10], "%Y-%m-%d").date()
        diff = (db - da).days
        return diff if diff > 0 else None
    except ValueError:
        return None


def compute_days_since_run_audit(
    days_since_run: Optional[int],
    days_since_trial: Optional[int] = None,
    last_twenty: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Canonical Factor #10 (days_since_run) scoring matching scorer_23pt.py identically.
    Returns None when neither dated past run nor dated trial is available (caller preserves existing).
    """
    if days_since_run is not None and days_since_run > 0:
        if 10 <= days_since_run <= 24:
            sc, reason = 7.2, f"Peak spacing ({days_since_run} days since last run)."
        elif 6 <= days_since_run < 10:
            sc, reason = 6.2, f"Quick {days_since_run}-day backup."
        elif 25 <= days_since_run <= 42:
            sc, reason = 5.8, f"Fresh {days_since_run}-day spacing."
        elif days_since_run > 90:
            sc, reason = 5.4, f"Resuming off {days_since_run}-day spell."
        else:
            sc, reason = 5.0, f"{days_since_run} days since last start."
        return {"score": clamp(sc), "has_data": True, "populated": True, "reason": reason}

    if days_since_trial is not None and days_since_trial > 0:
        if 7 <= days_since_trial <= 21:
            sc, reason = 7.0, f"Peak trial recency ({days_since_trial} days since last pre-race trial)."
        elif 1 <= days_since_trial < 7:
            sc, reason = 6.0, f"Quick {days_since_trial}-day turnaround off pre-race trial."
        elif 22 <= days_since_trial <= 42:
            sc, reason = 5.8, f"Fresh {days_since_trial}-day spacing off pre-race trial."
        else:
            sc, reason = 5.2, f"{days_since_trial} days since last pre-race trial."
        return {"score": clamp(sc), "has_data": True, "populated": True, "reason": reason}

    return None


def compute_recent_trials_audit(
    trial_runs: List[Dict[str, Any]],
    race_date: str,
    max_lookback_days: int = 90,
) -> Optional[Dict[str, Any]]:
    """
    Canonical Factor #8 (recent_trials) scoring matching scorer_23pt.py identically.
    Filters strictly to trials dated < race_date within max_lookback_days.
    """
    valid: List[Tuple[int, Dict[str, Any]]] = []
    for t in trial_runs or []:
        if not isinstance(t, dict):
            continue
        t_iso = str(t.get("date") or "")[:10]
        t_days = _days_between_iso(t_iso, race_date)
        if t_days is None or t_days <= 0 or t_days > max_lookback_days:
            continue
        valid.append((t_days, t))
    if not valid:
        return None

    valid.sort(key=lambda x: x[0])
    t_days, t0 = valid[0]
    t_pos = int(t0.get("position") or 99)
    t_margin = float(t0.get("margin") or 0.0)
    t_venue = t0.get("venue") or "Official"
    t_date = str(t0.get("date") or "recent")[:10]
    t_kind = str(t0.get("kind") or "barrier trial").lower()
    recency_adj = 0.3 if t_days <= 28 else (-0.3 if t_days > 60 else 0.0)
    recency_lbl = f", {t_days}d ago"

    if t_pos == 1:
        t_score = 8.4 + recency_adj
        t_reason = f"Won {t_venue} {t_kind} ({t_date}{recency_lbl}) cleanly ({len(valid)} recent trial(s))."
    elif t_pos == 2:
        t_score = (7.4 if t_margin <= 1.5 else 6.8) + recency_adj
        t_reason = f"2nd in {t_venue} {t_kind} ({t_date}{recency_lbl}, {t_margin:.1f}L margin)."
    elif t_pos == 3:
        t_score = (6.4 if t_margin <= 2.5 else 5.8) + recency_adj
        t_reason = f"3rd in {t_venue} {t_kind} ({t_date}{recency_lbl}, {t_margin:.1f}L margin)."
    else:
        t_score = (4.9 if t_margin <= 4.0 else 4.3) + recency_adj
        t_reason = f"Finished {t_pos}th in {t_venue} {t_kind} ({t_date}{recency_lbl}, {t_margin:.1f}L)."

    return {"score": clamp(t_score), "has_data": True, "populated": True, "reason": t_reason}


def compute_stewards_comments_audit(stewards_notes: List[str]) -> Optional[Dict[str, Any]]:
    """Canonical Factor #21 (stewards_comments) scoring matching scorer_23pt.py identically."""
    if not stewards_notes:
        return None
    st_text = " ".join(stewards_notes).lower()
    severe_excuse_kws = (
        "held up", "blocked", "checked", "severely checked", "badly hampered", "hampered",
        "bumped heavily", "wide throughout", "trapped wide", "raced wide", "slow to begin",
        "missed the start", "crowded", "disappointed for a run", "unable to obtain clear running",
        "inconvenienced", "tightened",
    )
    moderate_excuse_kws = (
        "bumped", "shifted", "awkwardly placed", "eased", "clipped heels", "over-raced",
        "overraced", "keen", "hung", "laid in", "laid out", "lost a plate", "cast a plate",
    )
    vet_st_kws = ("bleed", "epistaxis", "lame", "lameness", "vet exam", "veterinary", "stand-down", "stood down", "embargo", "cardiac", "respiratory", "abnormality")
    adverse_kws = ("poor performance", "beaten margin", "faded", "weakened", "failed to respond", "disappointing")

    severe_hits = sum(1 for kw in severe_excuse_kws if kw in st_text)
    mod_hits = sum(1 for kw in moderate_excuse_kws if kw in st_text)
    has_vet_st = any(kw in st_text for kw in vet_st_kws) and ("no abnormalities" not in st_text)
    has_adverse = any(kw in st_text for kw in adverse_kws)

    if has_vet_st:
        st_score = 2.6 if ("bleed" in st_text or "epistaxis" in st_text) else (3.0 if "lame" in st_text else 3.5)
        st_prefix = "Stewards vet/bleeding warning: "
    elif (severe_hits + mod_hits) > 0 and not has_adverse:
        if severe_hits >= 2 or (severe_hits >= 1 and mod_hits >= 1):
            st_score = 7.6
        elif severe_hits >= 1:
            st_score = 7.2
        elif mod_hits >= 2:
            st_score = 6.9
        else:
            st_score = 6.4
        st_prefix = "Stewards forgive/excuse: "
    elif has_adverse and (severe_hits + mod_hits) == 0:
        st_score = 4.2
        st_prefix = "Stewards caution: "
    elif (severe_hits + mod_hits) > 0 and has_adverse:
        st_score = 5.6
        st_prefix = "Mixed stewards note: "
    else:
        st_score = 5.4
        st_prefix = "Stewards note: "

    return {
        "score": clamp(st_score),
        "has_data": True,
        "populated": True,
        "reason": f"{st_prefix}{stewards_notes[0][:125]}",
    }


def compute_youtube_transcripts_audit(sentiment: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Canonical Factor #23 (youtube_transcripts) scoring matching scorer_23pt.py identically."""
    if not isinstance(sentiment, dict) or sentiment.get("score") is None:
        return None
    yt_ch = str(sentiment.get("channel") or "YouTube").strip()
    yt_note = str(sentiment.get("note") or "Discussed in pre-race YouTube preview.").strip()
    return {
        "score": clamp(float(sentiment["score"])),
        "has_data": True,
        "populated": True,
        "reason": f"YouTube ({yt_ch}): {yt_note[:135]}",
    }


def _bet_summary(bet: Optional[Dict[str, Any]], kind: str) -> str:
    if not isinstance(bet, dict):
        return "None"
    if kind in ("win_all", "win_overlay"):
        status = "VOID" if bet.get("void") else ("W" if bet.get("won") else "L")
        rn = bet.get("runner_number")
        name = bet.get("runner_name") or ""
        stake = float(bet.get("stake") or 0.0)
        ret = float(bet.get("return") or 0.0)
        net = float(bet.get("profit") or 0.0)
        odds = bet.get("settled_odds")
        return f"#{rn} {name} {status} (${odds}, stake=${stake:.2f}, ret=${ret:.2f}, net={net:+.2f})"
    if kind == "srm":
        status = "VOID" if bet.get("void") else ("W" if bet.get("won") else "L")
        legs_txt = "/".join(f"#{l.get('runner_number')}:{l.get('market')}" for l in (bet.get("legs") or []))
        return f"{bet.get('category')} [{legs_txt}] {status} (${bet.get('settled_odds')}, net={float(bet.get('profit') or 0.0):+.2f})"
    if kind in ("exacta", "trifecta", "first4", "quaddie"):
        status = str(bet.get("status") or ("VOID" if bet.get("void") else ("W" if bet.get("won") else "L")))
        disp = bet.get("display") or ""
        stake = float(bet.get("effective_stake") if bet.get("effective_stake") is not None else (bet.get("stake") or 0.0))
        ret = float(bet.get("return") or 0.0)
        net = float(bet.get("profit") or 0.0)
        return f"{disp} {status} (stake=${stake:.2f}, ret=${ret:.2f}, net={net:+.2f})"
    return str(bet)


def _diff_settlement_bets(
    old_s: Optional[Dict[str, Any]],
    new_s: Optional[Dict[str, Any]],
    prefix: str = "",
) -> List[Dict[str, Any]]:
    """Return structured before/after diffs for every bet type whose ticket or outcome changed."""
    diffs: List[Dict[str, Any]] = []
    old_d = old_s if isinstance(old_s, dict) else {}
    new_d = new_s if isinstance(new_s, dict) else {}

    for k in ("win_all", "win_overlay", "exacta", "trifecta", "first4"):
        o_str = _bet_summary(old_d.get(k), k)
        n_str = _bet_summary(new_d.get(k), k)
        if o_str != n_str:
            o_net = float((old_d.get(k) or {}).get("profit") or 0.0) if isinstance(old_d.get(k), dict) else 0.0
            n_net = float((new_d.get(k) or {}).get("profit") or 0.0) if isinstance(new_d.get(k), dict) else 0.0
            diffs.append(
                {
                    "bet_type": f"{prefix}{k}",
                    "before": o_str,
                    "after": n_str,
                    "net_delta": round(n_net - o_net, 2),
                }
            )

    old_srms = {str(x.get("category")): x for x in (old_d.get("srm") or []) if isinstance(x, dict)}
    new_srms = {str(x.get("category")): x for x in (new_d.get("srm") or []) if isinstance(x, dict)}
    for cat in sorted(set(old_srms.keys()) | set(new_srms.keys())):
        o_str = _bet_summary(old_srms.get(cat), "srm")
        n_str = _bet_summary(new_srms.get(cat), "srm")
        if o_str != n_str:
            o_net = float((old_srms.get(cat) or {}).get("profit") or 0.0)
            n_net = float((new_srms.get(cat) or {}).get("profit") or 0.0)
            diffs.append(
                {
                    "bet_type": f"{prefix}{cat}",
                    "before": o_str,
                    "after": n_str,
                    "net_delta": round(n_net - o_net, 2),
                }
            )
    return diffs


def _compute_legacy_v10_shadow_runners(
    base_runners: List[Dict[str, Any]],
    old_yt_by_runner: Dict[int, float],
    delta_wp_v10_by_runner: Dict[int, float],
    v11_cfg: Dict[str, Any],
    v10_cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    On legacy v1.1 races without `locked_audit_23pt`, derive each runner's exact pre-settlement
    locked v1.0 composite score directly from its locked v1.1 composite score using the exact
    proportional scaling identity between v1.1 and v1.0 weights, then apply exact v1.0 `delta_wp`.
    This guarantees ZERO leakage of post-lock progressive `current_meeting_bias` mutations into shadow_v1_0.
    """
    m11 = {str(f["key"]): float(f["weight"]) for f in v11_cfg.get("factors", [])}
    m10 = {str(f["key"]): float(f["weight"]) for f in v10_cfg.get("factors", [])}
    tot11 = sum(m11.values()) or 100.0
    tot10 = sum(m10.values()) or 100.0
    w11_yt = m11.get("youtube_transcripts", 2.985)
    w10_yt = m10.get("youtube_transcripts", 2.5)
    non_yt_ratio = (tot10 - w10_yt) / max(tot11 - w11_yt, 1e-9)

    shadow_runners: List[Dict[str, Any]] = []
    for r in base_runners:
        rn = int(r.get("runner_number") or 0)
        clone = copy.deepcopy(r)
        old_v11_comp = float(
            clone.get("locked_composite_score")
            if clone.get("locked_composite_score") is not None
            else (clone.get("composite_score") or 0.0)
        )
        old_yt_sc = float(old_yt_by_runner.get(rn, NEUTRAL_SCORE))
        old_v11_wp = (old_v11_comp / 100.0) * tot11
        old_yt_wp_v11 = (old_yt_sc / 10.0) * w11_yt
        old_non_yt_wp_v11 = old_v11_wp - old_yt_wp_v11
        old_v10_wp = old_non_yt_wp_v11 * non_yt_ratio + (old_yt_sc / 10.0) * w10_yt
        new_v10_wp = old_v10_wp + float(delta_wp_v10_by_runner.get(rn, 0.0))
        clone["composite_score"] = round((new_v10_wp / tot10) * 100.0, 2)
        shadow_runners.append(clone)

    shadow_runners.sort(key=lambda x: float(x.get("composite_score") or 0.0), reverse=True)
    for idx, sr in enumerate(shadow_runners, start=1):
        sr["rank"] = idx
    return shadow_runners


def apply_factor_updates_and_recalculate_race(
    race: Dict[str, Any],
    existing_settlement: Optional[Dict[str, Any]],
    factor_updates_by_runner: Dict[int, Dict[str, Dict[str, Any]]],
    *,
    weather: Optional[Dict[str, Any]] = None,
    results: Optional[List[Dict[str, Any]]] = None,
    dividends: Optional[Dict[str, Any]] = None,
    scratched_numbers: Optional[Set[int]] = None,
    bsp_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Apply backfilled factor audit entries to a race's pre-jump locked baseline and enforce the
    Mandatory Dual-Model Conditional Recalculation Rule:
      - If no runner's factor score changed (metadata-only): preserve composite_score,
        rated_price, rankings, bets, and settlement P/L untouched.
      - If ANY runner's factor score changed:
        * Races with `locked_audit_23pt`: recompute from locked_audit_23pt directly.
        * Legacy races without `locked_audit_23pt`: apply exact per-model `delta_wp` onto each
          model's pre-settlement locked composite score (NEVER mutated post-lock progressive bias!).
        * Regenerate rated_price, rankings, Win / Overlay / SRM / Exotics and re-settle BOTH
          active model AND shadow_v1_0 (for >= 2026-12-06) using hardened settlement logic.
    """
    updated_race = copy.deepcopy(race)
    base_runners = copy.deepcopy(_extract_locked_scored_runners(updated_race.get("scored_runners") or []))
    if not base_runners:
        return {
            "score_changed": False,
            "metadata_changed": False,
            "ranking_changed": False,
            "top1_changed": False,
            "bets_changed": False,
            "updated_race": updated_race,
            "shadow_race": None,
            "updated_settlement": copy.deepcopy(existing_settlement) if existing_settlement else None,
            "bet_diffs": [],
            "top5_before": [],
            "top5_after": [],
        }

    top5_before = [int(r.get("runner_number") or 0) for r in base_runners[:5]]
    old_composites = {int(r.get("runner_number") or 0): float(r.get("composite_score") or 0.0) for r in base_runners}
    old_rated = {int(r.get("runner_number") or 0): float(r.get("rated_price") or 0.0) for r in base_runners}

    wind_kph_val: Optional[float] = None
    if weather is not None and has_valid_weather_wind(weather):
        raw_wk = weather.get("wind_kph") if weather.get("wind_kph") is not None else weather.get("wind_speed_kmh")
        wind_kph_val = round(float(raw_wk), 1) if raw_wk is not None else None
        updated_race["weather"] = copy.deepcopy(weather)
        updated_race["wind_kph"] = wind_kph_val

    score_changed = False
    metadata_changed = False
    model_version = str(updated_race.get("model_version") or resolve_model_version_for_date(updated_race.get("date")))
    v10_cfg = load_factor_weights_v1()
    v11_cfg = load_factor_weights_v1_2() if model_version == "v1.2" else load_factor_weights()
    weights_cfg = v10_cfg if model_version == "v1.0" else v11_cfg
    weight_map = {str(f["key"]): float(f["weight"]) for f in weights_cfg.get("factors", [])}
    weight_map_v10 = {str(f["key"]): float(f["weight"]) for f in v10_cfg.get("factors", [])}
    total_weight = sum(weight_map.values()) or 100.0

    delta_wp_by_runner: Dict[int, float] = {}
    delta_wp_v10_by_runner: Dict[int, float] = {}
    old_yt_by_runner: Dict[int, float] = {}

    for r in base_runners:
        rn = int(r.get("runner_number") or 0)
        audit_list = r.get("audit_23pt") or []
        by_key = {str(a.get("key")): a for a in audit_list if isinstance(a, dict) and a.get("key")}
        old_yt_item = by_key.get("youtube_transcripts")
        old_yt_by_runner[rn] = float(old_yt_item.get("score", NEUTRAL_SCORE)) if old_yt_item else NEUTRAL_SCORE

        updates = factor_updates_by_runner.get(rn) or {}
        if not updates:
            delta_wp_by_runner[rn] = 0.0
            delta_wp_v10_by_runner[rn] = 0.0
            continue

        r_delta_wp = 0.0
        r_delta_wp_v10 = 0.0
        for fk, new_vals in updates.items():
            item = by_key.get(fk)
            if item is None:
                continue
            old_sc = float(item.get("score", NEUTRAL_SCORE))
            new_sc = float(new_vals.get("score", old_sc))
            w = float(weight_map.get(fk, item.get("weight", 0.0)))
            w10 = float(weight_map_v10.get(fk, item.get("weight", 0.0)))
            if abs(new_sc - old_sc) > 1e-6:
                score_changed = True
                old_wp = round((old_sc / 10.0) * w, 3)
                new_wp = round((new_sc / 10.0) * w, 3)
                r_delta_wp += (new_wp - old_wp)
                old_wp10 = round((old_sc / 10.0) * w10, 3)
                new_wp10 = round((new_sc / 10.0) * w10, 3)
                r_delta_wp_v10 += (new_wp10 - old_wp10)
                item["weighted_points"] = new_wp
            for field_k, field_v in new_vals.items():
                if item.get(field_k) != field_v:
                    item[field_k] = field_v
                    metadata_changed = True
        delta_wp_by_runner[rn] = r_delta_wp
        delta_wp_v10_by_runner[rn] = r_delta_wp_v10

    # Metadata-only fast path: zero score changes -> do NOT touch composite_score, rated_price, picks, or P/L
    if not score_changed:
        for r in base_runners:
            if "locked_audit_23pt" in r and r.get("audit_23pt"):
                r["locked_audit_23pt"] = copy.deepcopy(r["audit_23pt"])
        updated_race["scored_runners"] = base_runners

        updated_settlement = copy.deepcopy(existing_settlement) if isinstance(existing_settlement, dict) else None
        if updated_settlement is not None:
            if wind_kph_val is not None:
                updated_settlement["wind_kph"] = wind_kph_val
            top_rn = int((updated_settlement.get("win_all") or {}).get("runner_number") or (base_runners[0].get("runner_number") or 0))
            top_r = next((x for x in base_runners if int(x.get("runner_number") or 0) == top_rn), base_runners[0])
            top_pop = dict(updated_settlement.get("top_runner_factor_populated") or {})
            top_sc = dict(updated_settlement.get("top_runner_factor_scores") or {})
            for item in top_r.get("audit_23pt") or []:
                fk = item.get("key")
                if fk and fk in (factor_updates_by_runner.get(int(top_r.get("runner_number") or 0)) or {}):
                    top_pop[fk] = bool(item.get("populated", item.get("has_data", False)))
                    top_sc[fk] = float(item.get("score", NEUTRAL_SCORE))
            updated_settlement["top_runner_factor_populated"] = top_pop
            updated_settlement["top_runner_factor_scores"] = top_sc
            if isinstance(updated_settlement.get("shadow_v1_0"), dict):
                sh = updated_settlement["shadow_v1_0"]
                sh_rn = int(sh.get("top_runner_number") or top_rn)
                sh_r = next((x for x in base_runners if int(x.get("runner_number") or 0) == sh_rn), base_runners[0])
                sh_pop = dict(sh.get("top_runner_factor_populated") or {})
                sh_sc = dict(sh.get("top_runner_factor_scores") or {})
                for item in sh_r.get("audit_23pt") or []:
                    fk = item.get("key")
                    if fk and fk in (factor_updates_by_runner.get(int(sh_r.get("runner_number") or 0)) or {}):
                        sh_pop[fk] = bool(item.get("populated", item.get("has_data", False)))
                        sh_sc[fk] = float(item.get("score", NEUTRAL_SCORE))
                sh["top_runner_factor_populated"] = sh_pop
                sh["top_runner_factor_scores"] = sh_sc
            if isinstance(updated_race.get("settlement"), dict):
                updated_race["settlement"] = copy.deepcopy(updated_settlement)

        return {
            "score_changed": False,
            "metadata_changed": metadata_changed,
            "ranking_changed": False,
            "top1_changed": False,
            "bets_changed": False,
            "updated_race": updated_race,
            "shadow_race": None,
            "updated_settlement": updated_settlement,
            "bet_diffs": [],
            "top5_before": top5_before,
            "top5_after": top5_before,
        }

    # Score changed -> full deterministic recalculation from pre-jump locked baseline!
    has_locked_audit = all(bool(r.get("locked_audit_23pt")) for r in base_runners)
    if has_locked_audit:
        rescored = rescore_runners_with_weights(base_runners, weights_cfg)
    else:
        rescored = []
        for r in base_runners:
            rn = int(r.get("runner_number") or 0)
            clone = copy.deepcopy(r)
            old_comp = float(
                clone.get("locked_composite_score")
                if clone.get("locked_composite_score") is not None
                else (clone.get("composite_score") or 0.0)
            )
            d_wp = float(delta_wp_by_runner.get(rn, 0.0))
            clone["composite_score"] = round(old_comp + (d_wp / total_weight) * 100.0, 2)
            rescored.append(clone)
        rescored.sort(key=lambda x: float(x.get("composite_score") or 0.0), reverse=True)

    for idx, sr in enumerate(rescored, start=1):
        sr["rank"] = idx
        if has_locked_audit:
            sr["locked_audit_23pt"] = copy.deepcopy(sr.get("audit_23pt") or [])
            sr["locked_composite_score"] = sr.get("composite_score")

    updated_race["model_version"] = model_version
    updated_race["scored_runners"] = rescored
    new_pricing = price_and_generate_bets(updated_race, weights_cfg=weights_cfg)
    updated_race.update(new_pricing)

    after_runners = updated_race.get("scored_runners") or []
    top5_after = [int(r.get("runner_number") or 0) for r in after_runners[:5]]
    ranking_changed = top5_after != top5_before
    top1_changed = bool(top5_before and top5_after and top5_before[0] != top5_after[0])
    composite_changed = any(
        abs(float(r.get("composite_score") or 0.0) - old_composites.get(int(r.get("runner_number") or 0), 0.0)) > 1e-6
        for r in after_runners
    )
    rated_price_changed = any(
        abs(float(r.get("rated_price") or 0.0) - old_rated.get(int(r.get("runner_number") or 0), 0.0)) > 1e-6
        for r in after_runners
    )

    eff_results = results if results is not None else (updated_race.get("results") or [])
    eff_dividends = dividends if dividends is not None else (updated_race.get("dividends") or {})
    if eff_dividends and eff_dividends != updated_race.get("dividends"):
        updated_race["dividends"] = copy.deepcopy(eff_dividends)
    if eff_results and eff_results != updated_race.get("results"):
        updated_race["results"] = copy.deepcopy(eff_results)

    eff_scratched: Set[int] = set(scratched_numbers or set())
    for sn in updated_race.get("scratched_numbers") or []:
        try:
            eff_scratched.add(int(sn))
        except (TypeError, ValueError):
            pass
    for r in after_runners:
        if r.get("is_scratched"):
            try:
                eff_scratched.add(int(r.get("runner_number") or 0))
            except (TypeError, ValueError):
                pass

    eff_bsp = dict(bsp_lookup or {})
    if isinstance(existing_settlement, dict):
        old_win = existing_settlement.get("win_all") or {}
        if isinstance(old_win, dict) and old_win.get("betfair_bsp") is not None and old_win.get("runner_name"):
            norm_n = normalize_horse_name(str(old_win["runner_name"]))
            if norm_n and norm_n not in eff_bsp:
                eff_bsp[norm_n] = {"win_bsp": float(old_win["betfair_bsp"])}

    # Build bias-free shadow_v1_0 race for >= 2026-12-06
    shadow_race: Optional[Dict[str, Any]] = None
    if model_version != "v1.0":
        if has_locked_audit:
            sh_runners = rescore_runners_with_weights(base_runners, v10_cfg)
        else:
            sh_runners = _compute_legacy_v10_shadow_runners(
                base_runners=base_runners,
                old_yt_by_runner=old_yt_by_runner,
                delta_wp_v10_by_runner=delta_wp_v10_by_runner,
                v11_cfg=v11_cfg,
                v10_cfg=v10_cfg,
            )
        shadow_race = {**updated_race, "model_version": "v1.0", "scored_runners": sh_runners}
        sh_pricing = price_and_generate_bets(shadow_race, weights_cfg=v10_cfg)
        shadow_race.update(sh_pricing)

    updated_settlement: Optional[Dict[str, Any]] = None
    bet_diffs: List[Dict[str, Any]] = []
    if eff_results or existing_settlement is not None:
        updated_settlement = settle_race(
            updated_race,
            results=eff_results,
            dividends=eff_dividends,
            bsp_lookup=eff_bsp,
            scratched_numbers=eff_scratched,
            compute_shadow_v1=False,  # Attached cleanly below using bias-free shadow_race
        )
        if shadow_race is not None:
            shadow_settled = settle_race(
                shadow_race,
                results=eff_results,
                dividends=eff_dividends,
                bsp_lookup=eff_bsp,
                scratched_numbers=eff_scratched,
                compute_shadow_v1=False,
            )
            v11_top_num = int((updated_race.get("win_selection") or {}).get("runner_number") or 0)
            v10_sel = shadow_race.get("win_selection") or {}
            v10_top_num = int(v10_sel.get("runner_number") or 0)
            updated_settlement["shadow_v1_0"] = {
                "model_version": "v1.0",
                "top_runner_number": v10_top_num or None,
                "top_runner_name": v10_sel.get("name"),
                "rank_changed": bool(v11_top_num and v10_top_num and v11_top_num != v10_top_num),
                "fluc_direction": shadow_settled.get("fluc_direction", "Steady"),
                "win_all": shadow_settled.get("win_all"),
                "win_overlay": shadow_settled.get("win_overlay"),
                "win_skipped_reason": shadow_settled.get("win_skipped_reason"),
                "top_runner_won": shadow_settled.get("top_runner_won"),
                "srm": shadow_settled.get("srm") or [],
                "exacta": shadow_settled.get("exacta"),
                "trifecta": shadow_settled.get("trifecta"),
                "first4": shadow_settled.get("first4"),
                "top_runner_factor_scores": shadow_settled.get("top_runner_factor_scores") or {},
                "top_runner_factor_populated": shadow_settled.get("top_runner_factor_populated") or {},
            }

        updated_race["settlement"] = copy.deepcopy(updated_settlement)
        bet_diffs.extend(_diff_settlement_bets(existing_settlement, updated_settlement, prefix=""))
        if model_version != "v1.0":
            old_sh = (existing_settlement or {}).get("shadow_v1_0") if isinstance(existing_settlement, dict) else None
            new_sh = updated_settlement.get("shadow_v1_0")
            bet_diffs.extend(_diff_settlement_bets(old_sh, new_sh, prefix="shadow_v1_0."))

    return {
        "score_changed": True,
        "metadata_changed": True,
        "composite_changed": composite_changed,
        "rated_price_changed": rated_price_changed,
        "ranking_changed": ranking_changed,
        "top1_changed": top1_changed,
        "bets_changed": bool(bet_diffs),
        "updated_race": updated_race,
        "shadow_race": shadow_race,
        "updated_settlement": updated_settlement,
        "bet_diffs": bet_diffs,
        "top5_before": top5_before,
        "top5_after": top5_after,
    }


def build_wind_updates_for_race(
    race: Dict[str, Any],
    weather: Dict[str, Any],
) -> Dict[int, Dict[str, Dict[str, Any]]]:
    """Build per-runner `wind_impact` factor update map using the canonical scorer_23pt wind formula."""
    updates: Dict[int, Dict[str, Dict[str, Any]]] = {}
    for r in race.get("scored_runners") or []:
        if not isinstance(r, dict):
            continue
        rn = int(r.get("runner_number") or 0)
        if rn <= 0:
            continue
        updates[rn] = {"wind_impact": compute_wind_impact_audit(r, weather)}
    return updates


def recalculate_meeting_quaddie_if_needed(
    meeting: Dict[str, Any],
    updated_meeting_races: List[Dict[str, Any]],
    existing_quaddie_settlement: Optional[Dict[str, Any]],
    shadow_meeting_races: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Rebuild a meeting's Quaddie ticket from updated race rankings and re-settle BOTH active model
    and shadow_v1_0 (for >= 2026-12-06, using bias-free shadow_meeting_races whenever provided)
    if the ticket or settled outcome changed.
    """
    old_ticket = meeting.get("quaddie_ticket")
    new_ticket = build_meeting_quaddie(meeting, updated_meeting_races)
    updated_meeting = copy.deepcopy(meeting)
    if new_ticket:
        updated_meeting["quaddie_ticket"] = new_ticket

    new_q_settlement = settle_meeting_quaddie(updated_meeting, updated_meeting_races) if new_ticket else None

    # Override shadow_v1_0 Quaddie with bias-free shadow_meeting_races when supplied (legacy >= 2026-12-06)
    model_version = str(meeting.get("model_version") or resolve_model_version_for_date(meeting.get("date")))
    if new_q_settlement and model_version != "v1.0" and shadow_meeting_races:
        sh_ticket = build_meeting_quaddie(updated_meeting, shadow_meeting_races)
        if sh_ticket and len(sh_ticket.get("legs") or []) == 4:
            sh_by_id = {sr["race_id"]: sr for sr in shadow_meeting_races if sr.get("race_id")}
            meeting_abandoned = (meeting.get("status") or "").strip().lower() == "abandoned"
            sh_q_settled = _settle_quaddie_ticket(sh_ticket, sh_by_id, meeting_abandoned=meeting_abandoned)
            if sh_q_settled is not None:
                new_q_settlement["shadow_v1_0"] = {
                    "model_version": "v1.0",
                    "quaddie": sh_q_settled,
                }

    old_disp = (old_ticket or {}).get("display") if isinstance(old_ticket, dict) else None
    new_disp = (new_ticket or {}).get("display") if isinstance(new_ticket, dict) else None

    diffs: List[Dict[str, Any]] = []
    old_q = (existing_quaddie_settlement or {}).get("quaddie") if isinstance(existing_quaddie_settlement, dict) else None
    new_q = (new_q_settlement or {}).get("quaddie") if isinstance(new_q_settlement, dict) else None
    o_str = _bet_summary(old_q, "quaddie")
    n_str = _bet_summary(new_q, "quaddie")
    if o_str != n_str or old_disp != new_disp:
        o_net = float((old_q or {}).get("profit") or 0.0) if isinstance(old_q, dict) else 0.0
        n_net = float((new_q or {}).get("profit") or 0.0) if isinstance(new_q, dict) else 0.0
        diffs.append(
            {
                "bet_type": "quaddie",
                "before": o_str,
                "after": n_str,
                "net_delta": round(n_net - o_net, 2),
            }
        )

    old_sh_q = ((existing_quaddie_settlement or {}).get("shadow_v1_0") or {}).get("quaddie") if isinstance(existing_quaddie_settlement, dict) else None
    new_sh_q = ((new_q_settlement or {}).get("shadow_v1_0") or {}).get("quaddie") if isinstance(new_q_settlement, dict) else None
    if old_sh_q is not None or new_sh_q is not None:
        os_str = _bet_summary(old_sh_q, "quaddie")
        ns_str = _bet_summary(new_sh_q, "quaddie")
        if os_str != ns_str:
            o_net = float((old_sh_q or {}).get("profit") or 0.0) if isinstance(old_sh_q, dict) else 0.0
            n_net = float((new_sh_q or {}).get("profit") or 0.0) if isinstance(new_sh_q, dict) else 0.0
            diffs.append(
                {
                    "bet_type": "shadow_v1_0.quaddie",
                    "before": os_str,
                    "after": ns_str,
                    "net_delta": round(n_net - o_net, 2),
                }
            )

    return {
        "changed": bool(diffs),
        "updated_meeting": updated_meeting,
        "new_ticket": new_ticket,
        "new_quaddie_settlement": new_q_settlement,
        "diffs": diffs,
    }
