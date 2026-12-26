from __future__ import annotations

import glob
import json
import math
import os
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.engine.pricing import price_and_generate_bets
from pipeline.src.engine.scorer_23pt import (
    NEUTRAL_SCORE,
    NO_DATA_LABEL,
    _days_between_iso,
    _days_since_last_trial,
    _parse_run_iso_date,
    _trailing_runs_since_spell,
    clamp,
    compute_market_fluc,
    filter_runs_before_date,
    load_factor_weights,
    load_factor_weights_v1,
    rescore_runners_with_weights,
)
from pipeline.src.sources.racing_australia import normalize_horse_name

RA_CACHE_DIR = "/Users/julianlily/.gemini/antigravity/brain/efb93824-8ffc-4e1c-a14e-1341a6084d6c/scratch/ra_cache"
UNIT_STAKE = 10.0


def _load_ra_cache() -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Load cached RA meeting extracts keyed by (date_str, norm_horse_name) for zero-HTTP 11-25..12-20 lookup."""
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if not os.path.isdir(RA_CACHE_DIR):
        return out
    for fp in sorted(glob.glob(os.path.join(RA_CACHE_DIR, "*.json"))):
        base = os.path.basename(fp)
        if base.startswith("_"):
            continue
        date_str = base[:10]
        try:
            data = json.load(open(fp, "r", encoding="utf-8"))
        except Exception:
            continue
        for nm, rec in (data.get("by_name") or {}).items():
            if isinstance(rec, dict):
                out[(date_str, nm)] = rec
    return out


def _recompute_fixed_audit_for_runner(
    sr: Dict[str, Any],
    race_date: str,
    ra_rec: Optional[Dict[str, Any]],
    field_deduction_ratio: float,
    apply_deduction_fluc: bool,
) -> Tuple[List[Dict[str, Any]], Dict[str, bool]]:
    """
    Recompute ONLY the confirmed buggy factors (#8 recent_trials, #10 days_since_run, and optionally
    deduction-adjusted #25 market_fluc) onto a copy of the runner's locked pre-jump audit.
    Preserves all other locked factors with ZERO post-race lookahead.
    """
    orig_audit = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
    aud_map = {a["key"]: dict(a) for a in orig_audit if isinstance(a, dict) and a.get("key")}
    flags = {"trials_changed": False, "d10_changed": False, "fluc_changed": False}

    # 1. Resolve pre-race last_run_date & days_since_last_run strictly < race_date
    last_run_date: Optional[str] = None
    days_since: Optional[int] = None

    stored_lrd = str(sr.get("last_run_date") or "").strip()[:10]
    if stored_lrd and stored_lrd < race_date:
        delta = _days_between_iso(stored_lrd, race_date)
        if delta is not None and delta > 0:
            last_run_date, days_since = stored_lrd, delta

    if days_since is None and isinstance(sr.get("recent_history"), list):
        for rh in sr["recent_history"]:
            if isinstance(rh, dict) and rh.get("type") == "race" and rh.get("date"):
                d_iso = str(rh["date"]).strip()[:10]
                if d_iso < race_date:
                    delta = _days_between_iso(d_iso, race_date)
                    if delta is not None and delta > 0:
                        last_run_date, days_since = d_iso, delta
                        break

    if days_since is None and isinstance(ra_rec, dict):
        for pr in ra_rec.get("past_runs") or []:
            d_iso = _parse_run_iso_date(pr)
            if d_iso and d_iso < race_date:
                delta = _days_between_iso(d_iso, race_date)
                if delta is not None and delta > 0:
                    last_run_date, days_since = d_iso, delta
                    break
        if days_since is None and ra_rec.get("days_since_last_run") is not None:
            try:
                ds_i = int(ra_rec["days_since_last_run"])
                if ds_i > 0:
                    days_since = ds_i
            except (TypeError, ValueError):
                pass

    if days_since is None and sr.get("days_since_last_run") is not None:
        try:
            ds_i = int(sr["days_since_last_run"])
            if ds_i > 0:
                days_since = ds_i
        except (TypeError, ValueError):
            pass

    if days_since is None and "days_since_run" in aud_map:
        d10_r = str(aud_map["days_since_run"].get("reason") or "")
        if "trial" not in d10_r.lower():
            m = re.search(r"(\d+)(?:\s*days?\s+since\s+last\s+run|-day\s+turnaround|-day\s+spacing|\s*d\s+since\s+last)", d10_r, re.I)
            if m:
                days_since = int(m.group(1))

    last_twenty = str(sr.get("last_twenty_starts") or "").strip()
    has_digits = bool(re.search(r"[0-9]", last_twenty))
    career_starts = sr.get("career_starts")
    if career_starts is None and isinstance(ra_rec, dict):
        career_starts = ra_rec.get("career_starts")
    is_debutant = sr.get("is_debutant")
    if is_debutant is None and isinstance(ra_rec, dict):
        is_debutant = ra_rec.get("is_debutant")
    if is_debutant is None:
        is_debutant = (days_since is None) and (not has_digits)

    # 2. Recompute #8 recent_trials strictly post-last-race & <= 60d
    raw_trials = list(sr.get("trial_runs") or [])
    if not raw_trials and isinstance(ra_rec, dict):
        raw_trials = list(ra_rec.get("trial_runs") or [])
    all_trials = filter_runs_before_date(raw_trials, race_date)
    all_trials.sort(key=lambda tr: _parse_run_iso_date(tr) or "", reverse=True)

    valid_trials: List[Dict[str, Any]] = []
    had_stale = False
    for tr in all_trials:
        tr_iso = _parse_run_iso_date(tr)
        tr_days = _days_between_iso(tr_iso, race_date) if tr_iso else None
        if tr_days is not None and tr_days > 60:
            had_stale = True
            continue
        if tr_iso and last_run_date and tr_iso <= last_run_date:
            had_stale = True
            continue
        if tr_days is not None and days_since is not None and tr_days >= days_since:
            had_stale = True
            continue
        valid_trials.append(tr)

    old_t8 = aud_map.get("recent_trials")
    if old_t8 is not None and (all_trials or re.search(r"(\d+)d ago", str(old_t8.get("reason") or ""))):
        # Only re-evaluate structured trial scores (preserve genuine preview/RSS/blog/stewards notes when no structured trials existed)
        old_r = str(old_t8.get("reason") or "")
        is_structured_t8 = bool(all_trials) or bool(re.search(r"^(?:Won |2nd in |3rd in |Finished \d+th in )", old_r))
        if is_structured_t8:
            if valid_trials:
                t0 = valid_trials[0]
                t_pos = int(t0.get("position") or t0.get("finishing_position") or t0.get("finish_position") or 5)
                t_margin_raw = t0.get("margin") if t0.get("margin") is not None else t0.get("margin_length")
                t_margin: Optional[float] = None
                if t_margin_raw is not None:
                    try:
                        mv = float(t_margin_raw)
                        if mv > 0.0 or t_pos == 1:
                            t_margin = mv
                    except (TypeError, ValueError):
                        t_margin = None
                t_venue = t0.get("venue") or t0.get("track") or "AUS"
                t_kind_str = f"{t0.get('kind') or ''} {t0.get('source') or ''}".lower()
                is_jumpout = "jump" in t_kind_str
                trial_lbl = "jumpout" if is_jumpout else "barrier trial"
                trial_plural = "jumpout(s)" if is_jumpout else "trial(s)"
                t_iso = _parse_run_iso_date(t0)
                t_days = _days_between_iso(t_iso, race_date)
                t_date = t_iso or t0.get("date") or "recent"
                recency_adj = 0.3 if (t_days is not None and t_days <= 28) else 0.0
                recency_lbl = f", {t_days}d ago" if t_days is not None else ""
                margin_lbl = f", {t_margin:.1f}L margin" if t_margin is not None else ""
                if t_pos == 1:
                    t_sc = clamp(8.4 + recency_adj)
                    t_rs = f"Won {t_venue} {trial_lbl} ({t_date}{recency_lbl}) cleanly ({len(valid_trials)} recent {trial_plural})."
                elif t_pos == 2:
                    t_sc = clamp(((7.4 if t_margin <= 1.5 else 6.8) if t_margin is not None else 7.1) + recency_adj)
                    t_rs = f"2nd in {t_venue} {trial_lbl} ({t_date}{recency_lbl}{margin_lbl})."
                elif t_pos == 3:
                    t_sc = clamp(((6.4 if t_margin <= 2.5 else 5.8) if t_margin is not None else 6.1) + recency_adj)
                    t_rs = f"3rd in {t_venue} {trial_lbl} ({t_date}{recency_lbl}{margin_lbl})."
                else:
                    t_sc = clamp(((4.9 if t_margin <= 4.0 else 4.3) if t_margin is not None else 4.7) + recency_adj)
                    t_ms = f", {t_margin:.1f}L" if t_margin is not None else ""
                    t_rs = f"Finished {t_pos}th in {t_venue} {trial_lbl} ({t_date}{recency_lbl}{t_ms})."
                new_t8 = {**old_t8, "score": round(t_sc, 2), "has_data": True, "populated": True, "reason": t_rs}
            else:
                new_t8 = {
                    **old_t8,
                    "score": NEUTRAL_SCORE,
                    "has_data": False,
                    "populated": False,
                    "reason": "No trial/jumpout since last race." if had_stale else NO_DATA_LABEL,
                }
            if abs(float(new_t8["score"]) - float(old_t8.get("score") or 5.0)) > 1e-6 or new_t8["reason"] != old_t8.get("reason"):
                flags["trials_changed"] = True
            aud_map["recent_trials"] = new_t8

    # 3. Recompute #10 days_since_run if mid-prep raced runner was overwritten by trial (e.g. 2026-12-23)
    old_d10 = aud_map.get("days_since_run")
    if old_d10 is not None and days_since is not None:
        old_d10_r = str(old_d10.get("reason") or "")
        is_resuming = bool(days_since > 90 or last_twenty.lower().endswith("x"))
        days_since_trial = _days_since_last_trial(valid_trials, race_date)
        should_fix_d10 = ("pre-race trial" in old_d10_r.lower() and not (is_resuming and days_since_trial is not None and days_since_trial < days_since))
        if should_fix_d10:
            if 10 <= days_since <= 24:
                ds_sc, ds_rs = 7.4, f"Peak {days_since}-day turnaround since last run."
            elif 1 <= days_since < 10:
                ds_sc, ds_rs = 6.2, f"Quick {days_since}-day backup."
            elif 25 <= days_since <= 45:
                ds_sc, ds_rs = 6.0, f"Fresh {days_since}-day spacing."
            elif 46 <= days_since <= 90:
                ds_sc, ds_rs = 5.2, f"Mini-freshen ({days_since} days since last run)."
            else:
                ds_sc, ds_rs = 4.6, f"First-up off {days_since}-day spell."
            aud_map["days_since_run"] = {**old_d10, "score": round(ds_sc, 2), "has_data": True, "populated": True, "reason": ds_rs}
            if abs(ds_sc - float(old_d10.get("score") or 5.0)) > 1e-6:
                flags["d10_changed"] = True

    # 4. Optionally apply scratching-deduction-adjusted #25 market_fluc
    if apply_deduction_fluc and "market_fluc" in aud_map:
        ow = float(sr.get("opening_win") or 0.0)
        lw = float(sr.get("live_win") or 0.0)
        if ow > 1.0 and lw > 1.0:
            fluc = compute_market_fluc(ow, lw, deduction_ratio=field_deduction_ratio)
            mf_sc = round(clamp(5.5 + (fluc["fluc_pct"] / 8.0)), 2)
            old_mf = aud_map["market_fluc"]
            if abs(mf_sc - float(old_mf.get("score") or 5.0)) > 1e-6:
                flags["fluc_changed"] = True
                aud_map["market_fluc"] = {
                    **old_mf,
                    "score": mf_sc,
                    "reason": f"{fluc['direction']} ({fluc['fluc_pct']:+.1f}% rel, {fluc['implied_prob_delta_pct']:+.1f}pp implied): ${ow:.2f} → ${lw:.2f}.",
                }

    ordered = [aud_map[a["key"]] for a in orig_audit if isinstance(a, dict) and a.get("key") in aud_map]
    return ordered, flags


def _eval_bucket(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(records)
    if n == 0:
        return {"bets": 0}
    wins = sum(1 for x in records if x["won"])

    # Uniform Betfair BSP pool
    bsp_recs = [x for x in records if x["bsp"] is not None and x["bsp"] > 1.0]
    bsp_stake = UNIT_STAKE * len(bsp_recs)
    bsp_gross_profit = sum((UNIT_STAKE * (x["bsp"] - 1.0) if x["won"] else -UNIT_STAKE) for x in bsp_recs)
    bsp_net5_profit = sum((UNIT_STAKE * (x["bsp"] - 1.0) * 0.95 if x["won"] else -UNIT_STAKE) for x in bsp_recs)
    bsp_clvs = [(x["live_price"] / x["bsp"] - 1.0) * 100.0 for x in bsp_recs if x["live_price"] and x["live_price"] > 1.0]

    # Uniform Fixed SP pool
    fsp_recs = [x for x in records if x["fixed_sp"] is not None and x["fixed_sp"] > 1.0]
    fsp_stake = UNIT_STAKE * len(fsp_recs)
    fsp_profit = sum((UNIT_STAKE * (x["fixed_sp"] - 1.0) if x["won"] else -UNIT_STAKE) for x in fsp_recs)
    fsp_clvs = [(x["live_price"] / x["fixed_sp"] - 1.0) * 100.0 for x in fsp_recs if x["live_price"] and x["live_price"] > 1.0]

    # Log-Loss & Brier on top pick's predicted probability (p = 1/rated_price or p_win)
    lls = []
    briers = []
    for x in records:
        p = min(0.99, max(0.01, float(x["p_win"])))
        y = 1.0 if x["won"] else 0.0
        lls.append(-(y * math.log(p) + (1.0 - y) * math.log(1.0 - p)))
        briers.append((p - y) ** 2)

    return {
        "bets": n,
        "wins": wins,
        "win_pct": round(100.0 * wins / n, 2),
        "bsp_n": len(bsp_recs),
        "bsp_missing": n - len(bsp_recs),
        "bsp_gross_pl": round(bsp_gross_profit, 2),
        "bsp_gross_pot": round(100.0 * bsp_gross_profit / max(1.0, bsp_stake), 2),
        "bsp_net5_pl": round(bsp_net5_profit, 2),
        "bsp_net5_pot": round(100.0 * bsp_net5_profit / max(1.0, bsp_stake), 2),
        "bsp_clv_pct": round(sum(bsp_clvs) / max(1, len(bsp_clvs)), 2) if bsp_clvs else None,
        "fsp_n": len(fsp_recs),
        "fsp_missing": n - len(fsp_recs),
        "fsp_pl": round(fsp_profit, 2),
        "fsp_pot": round(100.0 * fsp_profit / max(1.0, fsp_stake), 2),
        "fsp_clv_pct": round(sum(fsp_clvs) / max(1, len(fsp_clvs)), 2) if fsp_clvs else None,
        "log_loss": round(sum(lls) / len(lls), 4),
        "brier": round(sum(briers) / len(briers), 4),
    }


def _extract_pick_record(
    race: Dict[str, Any],
    win_sel: Optional[Dict[str, Any]],
    scored_runners: List[Dict[str, Any]],
    winner_set: set,
    scratched_set: set,
) -> Optional[Dict[str, Any]]:
    if not win_sel or win_sel.get("skipped") or float(win_sel.get("unit_stake", UNIT_STAKE)) <= 0.0:
        return None
    rn = int(win_sel.get("runner_number") or 0)
    if rn <= 0 or rn in scratched_set:
        return None
    live_p = float(win_sel.get("live_price") or 0.0)
    if live_p > 0 and live_p < 1.50:
        return None
    sr = next((x for x in scored_runners if int(x.get("runner_number") or 0) == rn), {})
    bsp_map = race.get("betfair_bsp_by_runner") or {}
    bsp_raw = bsp_map.get(str(rn)) if isinstance(bsp_map, dict) else None
    if bsp_raw is None:
        bsp_raw = sr.get("betfair_bsp")
    bsp = float(bsp_raw) if isinstance(bsp_raw, (int, float)) and float(bsp_raw) > 1.0 else None
    fsp_map = race.get("final_sp_by_runner") or {}
    fsp_raw = fsp_map.get(str(rn))
    fsp = float(fsp_raw) if isinstance(fsp_raw, (int, float)) and float(fsp_raw) > 1.0 else None
    p_win = (sr.get("probabilities") or {}).get("win")
    if not (isinstance(p_win, (int, float)) and 0 < float(p_win) < 1):
        rp = float(win_sel.get("rated_price") or sr.get("rated_price") or 5.0)
        p_win = 1.0 / max(1.01, rp)
    return {
        "race_id": race.get("race_id"),
        "date": race.get("date"),
        "race": f"{race.get('meeting_name')} R{race.get('race_number')}",
        "runner_number": rn,
        "runner_name": win_sel.get("name") or sr.get("name"),
        "live_price": live_p,
        "rated_price": float(win_sel.get("rated_price") or sr.get("rated_price") or 0.0),
        "p_win": float(p_win),
        "won": rn in winner_set,
        "bsp": bsp,
        "fixed_sp": fsp,
    }


def run_reassessment_dryrun(snapshot_path: str = "/tmp/audit_916_snapshot.json") -> Dict[str, Any]:
    snap = json.load(open(snapshot_path, "r", encoding="utf-8"))
    ra_cache = _load_ra_cache()
    races = snap["races"]
    sett_by_rid = {s.get("race_id") or s.get("_doc_id"): s for s in snap["settlements"] if s.get("kind") == "race"}

    v12_cfg = load_factor_weights()
    v10_cfg = {
        **load_factor_weights_v1(),
        "pricing_mode": "legacy_72_28",
        "max_win_odds": None,
        "retire_srms": False,
        "passive_exotics": False,
    }

    def _run_pass(apply_deduction_fluc: bool) -> Dict[str, Any]:
        orig_live_recs: List[Dict[str, Any]] = []
        re_v12_pre: List[Dict[str, Any]] = []
        re_v12_post: List[Dict[str, Any]] = []
        re_v12_all: List[Dict[str, Any]] = []
        sh_v10_orig: List[Dict[str, Any]] = []
        sh_v10_fixed: List[Dict[str, Any]] = []

        runners_changed = 0
        trials_changed = 0
        d10_changed = 0
        fluc_changed = 0
        rated_price_shifts = 0
        top_picks_flipped_all = 0
        top_picks_flipped_pre = 0
        top_picks_flipped_post = 0
        shadow_picks_flipped = 0
        flipped_missing_bsp = 0
        flipped_missing_fsp = 0
        sample_flips: List[Dict[str, Any]] = []

        for r in races:
            if (r.get("status") or "").lower() == "abandoned":
                continue
            rid = r.get("race_id") or r.get("_doc_id")
            s = sett_by_rid.get(rid)
            results = r.get("results") or []
            if not s or not results:
                continue
            d = r.get("date") or ""
            winner_set = {int(x["runner_number"]) for x in results if int(x.get("position") or 99) == 1}
            scratched_set = {int(x) for x in (r.get("scratched_numbers") or []) if str(x).isdigit()}
            orig_srs = r.get("scored_runners") or []
            for sr in orig_srs:
                if sr.get("is_scratched"):
                    scratched_set.add(int(sr.get("runner_number") or 0))

            # Active-field overround ratio for deduction adjustment
            op_sum = lv_sum = 0.0
            pair_cnt = 0
            for sr in orig_srs:
                if int(sr.get("runner_number") or 0) in scratched_set:
                    continue
                ow, lw = float(sr.get("opening_win") or 0), float(sr.get("live_win") or 0)
                if ow > 1.0 and lw > 1.0:
                    op_sum += 1.0 / ow
                    lv_sum += 1.0 / lw
                    pair_cnt += 1
            ded_ratio = (lv_sum / op_sum) if (pair_cnt >= 4 and op_sum > 0.2) else 1.0

            # Original live pick (from stored settlement win_all)
            wa = s.get("win_all") or {}
            orig_rn = int(wa.get("runner_number") or 0) if (wa and not wa.get("void") and not wa.get("scratched") and not wa.get("skipped")) else 0
            if orig_rn > 0:
                orig_sr = next((x for x in orig_srs if int(x.get("runner_number") or 0) == orig_rn), {})
                orig_bsp = wa.get("betfair_bsp") if (isinstance(wa.get("betfair_bsp"), (int, float)) and float(wa["betfair_bsp"]) > 1.0) else orig_sr.get("betfair_bsp")
                orig_fsp = wa.get("tote_sp") if (isinstance(wa.get("tote_sp"), (int, float)) and float(wa["tote_sp"]) > 1.0) else (r.get("final_sp_by_runner") or {}).get(str(orig_rn))
                p_w = (orig_sr.get("probabilities") or {}).get("win") or (1.0 / max(1.01, float(wa.get("rated_price") or 5.0)))
                orig_live_recs.append({
                    "race_id": rid, "date": d, "race": f"{r.get('meeting_name')} R{r.get('race_number')}",
                    "runner_number": orig_rn, "runner_name": wa.get("runner_name"),
                    "live_price": float(wa.get("live_price") or 0.0), "rated_price": float(wa.get("rated_price") or 0.0),
                    "p_win": float(p_w), "won": bool(wa.get("won")),
                    "bsp": float(orig_bsp) if isinstance(orig_bsp, (int, float)) and float(orig_bsp) > 1.0 else None,
                    "fixed_sp": float(orig_fsp) if isinstance(orig_fsp, (int, float)) and float(orig_fsp) > 1.0 else None,
                })

            # Build patched runner list (strict zero-lookahead)
            patched_srs = []
            orig_locked_srs = []
            for sr in orig_srs:
                base_sr = {**sr, "audit_23pt": sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []}
                orig_locked_srs.append(base_sr)
                if int(sr.get("runner_number") or 0) in scratched_set:
                    patched_srs.append(base_sr)
                    continue
                ra_rec = ra_cache.get((d, normalize_horse_name(sr.get("name") or "")))
                new_aud, flags = _recompute_fixed_audit_for_runner(sr, d, ra_rec, ded_ratio, apply_deduction_fluc)
                if any(flags.values()):
                    runners_changed += 1
                    if flags["trials_changed"]: trials_changed += 1
                    if flags["d10_changed"]: d10_changed += 1
                    if flags["fluc_changed"]: fluc_changed += 1
                patched_srs.append({**sr, "audit_23pt": new_aud, "locked_audit_23pt": new_aud})

            # Re-score & re-price with v1.2 weights + benter_log_pool
            v12_rescored = rescore_runners_with_weights(patched_srs, v12_cfg)
            v12_race = {**r, "model_version": "v1.2", "scored_runners": v12_rescored}
            v12_priced = price_and_generate_bets(v12_race, weights_cfg=v12_cfg)
            v12_win_sel = v12_priced.get("win_selection")

            # Count rated_price shifts vs stored rated_price (on v1.2 era or all)
            for new_sr in v12_rescored:
                if int(new_sr.get("runner_number") or 0) in scratched_set:
                    continue
                old_sr = next((x for x in orig_srs if int(x.get("runner_number") or 0) == int(new_sr.get("runner_number") or 0)), None)
                if old_sr and abs(float(new_sr.get("rated_price") or 0) - float(old_sr.get("rated_price") or 0)) >= 0.05:
                    rated_price_shifts += 1

            rec_v12 = _extract_pick_record(v12_race, v12_win_sel, v12_rescored, winner_set, scratched_set)
            if rec_v12:
                re_v12_all.append(rec_v12)
                if d >= "2026-12-23":
                    re_v12_post.append(rec_v12)
                else:
                    re_v12_pre.append(rec_v12)
                if orig_rn > 0 and rec_v12["runner_number"] != orig_rn:
                    top_picks_flipped_all += 1
                    if d >= "2026-12-23":
                        top_picks_flipped_post += 1
                    else:
                        top_picks_flipped_pre += 1
                    if rec_v12["bsp"] is None:
                        flipped_missing_bsp += 1
                    if rec_v12["fixed_sp"] is None:
                        flipped_missing_fsp += 1
                    if len(sample_flips) < 12:
                        old_won = orig_rn in winner_set
                        sample_flips.append({
                            "date": d,
                            "race": rec_v12["race"],
                            "old_pick": f"#{orig_rn} {wa.get('runner_name')} ({'WIN' if old_won else 'L'})",
                            "new_pick": f"#{rec_v12['runner_number']} {rec_v12['runner_name']} ({'WIN' if rec_v12['won'] else 'L'})",
                            "new_bsp": rec_v12["bsp"],
                            "new_fsp": rec_v12["fixed_sp"],
                        })

            # Shadow v1.0 baseline: original locked vs bug-fixed locked (both on frozen v1.0 72/28)
            v10_orig_res = rescore_runners_with_weights(orig_locked_srs, v10_cfg)
            v10_orig_race = {**r, "model_version": "v1.0", "scored_runners": v10_orig_res}
            v10_orig_sel = price_and_generate_bets(v10_orig_race, weights_cfg=v10_cfg).get("win_selection")
            rec_sh_orig = _extract_pick_record(v10_orig_race, v10_orig_sel, v10_orig_res, winner_set, scratched_set)
            if rec_sh_orig:
                sh_v10_orig.append(rec_sh_orig)

            v10_fix_res = rescore_runners_with_weights(patched_srs, v10_cfg)
            v10_fix_race = {**r, "model_version": "v1.0", "scored_runners": v10_fix_res}
            v10_fix_sel = price_and_generate_bets(v10_fix_race, weights_cfg=v10_cfg).get("win_selection")
            rec_sh_fix = _extract_pick_record(v10_fix_race, v10_fix_sel, v10_fix_res, winner_set, scratched_set)
            if rec_sh_fix:
                sh_v10_fixed.append(rec_sh_fix)
                if rec_sh_orig and rec_sh_fix["runner_number"] != rec_sh_orig["runner_number"]:
                    shadow_picks_flipped += 1

        return {
            "apply_deduction_fluc": apply_deduction_fluc,
            "runners_changed": runners_changed,
            "trials_changed": trials_changed,
            "d10_changed": d10_changed,
            "fluc_changed": fluc_changed,
            "rated_price_shifts": rated_price_shifts,
            "top_picks_flipped_all": top_picks_flipped_all,
            "top_picks_flipped_11_25_to_12_22": top_picks_flipped_pre,
            "top_picks_flipped_12_23_to_12_26": top_picks_flipped_post,
            "shadow_v10_picks_flipped": shadow_picks_flipped,
            "flipped_missing_bsp": flipped_missing_bsp,
            "flipped_missing_fsp": flipped_missing_fsp,
            "summary": {
                "original_live_916": _eval_bucket(orig_live_recs),
                "reassessed_v12_11_25_to_12_22": _eval_bucket(re_v12_pre),
                "reassessed_v12_12_23_to_12_26": _eval_bucket(re_v12_post),
                "reassessed_v12_full_916": _eval_bucket(re_v12_all),
                "shadow_v10_original_916": _eval_bucket(sh_v10_orig),
                "shadow_v10_bugfixed_916": _eval_bucket(sh_v10_fixed),
            },
            "sample_flips": sample_flips[:10],
        }

    return {
        "pass_a_trials_and_d10_only": _run_pass(apply_deduction_fluc=False),
        "pass_b_with_deduction_adjusted_fluc": _run_pass(apply_deduction_fluc=True),
    }


if __name__ == "__main__":
    print(json.dumps(run_reassessment_dryrun(), indent=2))
