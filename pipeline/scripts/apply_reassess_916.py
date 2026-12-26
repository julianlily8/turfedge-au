from __future__ import annotations

import argparse
import copy
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.scripts.reassess_916_dryrun import _eval_bucket, _extract_pick_record, _load_ra_cache
from pipeline.src.engine.pricing import MAX_WIN_ODDS_V1_2, MIN_WIN_ODDS, UNIT_STAKE, price_and_generate_bets
from pipeline.src.engine.scorer_23pt import (
    NEUTRAL_SCORE,
    NO_DATA_LABEL,
    _days_between_iso,
    _days_since_last_trial,
    _parse_run_iso_date,
    clamp,
    compute_market_fluc,
    expand_track_code,
    extract_pre_jump_top_fluc,
    filter_runs_before_date,
    load_factor_weights,
    rescore_runners_with_weights,
)
from pipeline.src.engine.settlement import _finish_position_map, settle_single_exotic
from pipeline.src.sources.racing_australia import normalize_horse_name
from pipeline.src.sources.weather import has_valid_weather_wind

_STRUCTURED_TRIAL_RE = re.compile(
    r"^(Won |2nd in |3rd in |Finished \d+th in )([A-Z]{2,5}(?:\s+[A-Z]{1,3})?)(\s+(?:barrier trial|jumpout|trial))",
)
_TRACKED_STARTS_RE = re.compile(r"from last (\d+) tracked starts", re.IGNORECASE)

ENRICHMENT_RACE_KEYS = (
    "scratched_runners",
    "scratched_numbers",
    "betfair_bsp_by_runner",
    "final_sp_by_runner",
)
ENRICHMENT_RUNNER_KEYS = (
    "recent_history",
    "price_flucs",
    "price_history",
)


def _expand_structured_trial_reason(reason: str) -> str:
    if not reason:
        return reason

    def _repl(m: re.Match[str]) -> str:
        prefix, code, suffix = m.group(1), m.group(2), m.group(3)
        expanded = expand_track_code(code)
        return f"{prefix}{expanded}{suffix}"

    return _STRUCTURED_TRIAL_RE.sub(_repl, reason, count=1)


def _compute_field_deduction_ratio(
    race: Dict[str, Any],
    orig_srs: List[Dict[str, Any]],
    scratched_set: Set[int],
) -> float:
    """
    Active-field opening -> live overround ratio (100% parity with live scorer_23pt.py),
    with official `scratched_runners[].win_deduction_cents` fallback when fewer than 4 active pairs exist.
    """
    op_sum = lv_sum = 0.0
    pair_cnt = 0
    for sr in orig_srs:
        rn = int(sr.get("runner_number") or 0)
        if rn in scratched_set or sr.get("is_scratched"):
            continue
        ow = float(sr.get("opening_win") or 0.0)
        lw = float(sr.get("live_win") or 0.0)
        if ow > 1.0 and lw > 1.0:
            op_sum += 1.0 / ow
            lv_sum += 1.0 / lw
            pair_cnt += 1
    if pair_cnt >= 4 and op_sum > 0.2:
        return lv_sum / op_sum

    # Fallback for tiny fields: official Ladbrokes scratching deductions
    total_ded_cents = 0
    for s_entry in race.get("scratched_runners") or []:
        if isinstance(s_entry, dict) and isinstance(s_entry.get("win_deduction_cents"), (int, float)):
            total_ded_cents += int(s_entry["win_deduction_cents"])
    if 0 < total_ded_cents < 80:
        return 1.0 / (1.0 - (total_ded_cents / 100.0))
    return 1.0


def _recompute_runner_pass(
    sr: Dict[str, Any],
    race_date: str,
    ra_rec: Optional[Dict[str, Any]],
    field_deduction_ratio: float,
    apply_deduction_fluc: bool,
) -> Tuple[Dict[str, Any], Dict[str, bool]]:
    """
    Recompute ONLY the confirmed buggy factors (#8 recent_trials with expanded AU track names,
    #10 days_since_run, honest CTD copy, and Pass B deduction-adjusted #25 market_fluc)
    strictly from pre-jump locked audits while preserving all enrichment fields verbatim.
    """
    sr_out = copy.deepcopy(sr)
    orig_audit = sr_out.get("locked_audit_23pt") or sr_out.get("audit_23pt") or []
    aud_map = {a["key"]: dict(a) for a in orig_audit if isinstance(a, dict) and a.get("key")}
    flags = {"trials_changed": False, "d10_changed": False, "fluc_changed": False, "ctd_copy_changed": False}

    # 1. Resolve pre-race last_run_date & days_since_last_run strictly < race_date
    last_run_date: Optional[str] = None
    days_since: Optional[int] = None

    stored_lrd = str(sr_out.get("last_run_date") or "").strip()[:10]
    if stored_lrd and stored_lrd < race_date:
        delta = _days_between_iso(stored_lrd, race_date)
        if delta is not None and delta > 0:
            last_run_date, days_since = stored_lrd, delta

    if days_since is None and isinstance(sr_out.get("recent_history"), list):
        for rh in sr_out["recent_history"]:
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

    if days_since is None and sr_out.get("days_since_last_run") is not None:
        try:
            ds_i = int(sr_out["days_since_last_run"])
            if ds_i > 0:
                days_since = ds_i
        except (TypeError, ValueError):
            pass

    if days_since is None and "days_since_run" in aud_map:
        d10_r = str(aud_map["days_since_run"].get("reason") or "")
        if "trial" not in d10_r.lower():
            m = re.search(
                r"(\d+)(?:\s*days?\s+since\s+last\s+run|-day\s+turnaround|-day\s+spacing|\s*d\s+since\s+last)",
                d10_r,
                re.I,
            )
            if m:
                days_since = int(m.group(1))

    last_twenty = str(sr_out.get("last_twenty_starts") or "").strip()
    has_digits = bool(re.search(r"[0-9]", last_twenty))
    career_starts = sr_out.get("career_starts")
    if career_starts is None and isinstance(ra_rec, dict):
        career_starts = ra_rec.get("career_starts")
    is_debutant = sr_out.get("is_debutant")
    if is_debutant is None and isinstance(ra_rec, dict):
        is_debutant = ra_rec.get("is_debutant")
    if is_debutant is None:
        is_debutant = (days_since is None) and (not has_digits)

    # Persist resolved #10 metadata cleanly without clobbering valid existing fields
    if last_run_date and not sr_out.get("last_run_date"):
        sr_out["last_run_date"] = last_run_date
    if days_since is not None and sr_out.get("days_since_last_run") is None:
        sr_out["days_since_last_run"] = int(days_since)
    if career_starts is not None and sr_out.get("career_starts") is None:
        sr_out["career_starts"] = int(career_starts)
    if sr_out.get("is_debutant") is None:
        sr_out["is_debutant"] = bool(is_debutant)

    # 2. Recompute #8 recent_trials strictly post-last-race & <= 60d + expanded AU track names
    raw_trials = list(sr_out.get("trial_runs") or [])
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
                t_venue = expand_track_code(t0.get("venue") or t0.get("track") or "AUS")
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
    elif old_t8 is not None:
        expanded_r = _expand_structured_trial_reason(str(old_t8.get("reason") or ""))
        if expanded_r != old_t8.get("reason"):
            aud_map["recent_trials"] = {**old_t8, "reason": expanded_r}
            flags["trials_changed"] = True

    # 3. Recompute #10 days_since_run if mid-prep raced runner was overwritten by trial (e.g. 2026-12-23)
    old_d10 = aud_map.get("days_since_run")
    if old_d10 is not None and days_since is not None:
        old_d10_r = str(old_d10.get("reason") or "")
        is_resuming = bool(days_since > 90 or last_twenty.lower().endswith("x"))
        days_since_trial = _days_since_last_trial(valid_trials, race_date)
        should_fix_d10 = (
            "pre-race trial" in old_d10_r.lower()
            and not (is_resuming and days_since_trial is not None and days_since_trial < days_since)
        )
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

    # 4. Honest CTD copy update ("tracked starts" -> "career starts" / "recent starts", score unchanged)
    old_ctd = aud_map.get("class_track_distance")
    if old_ctd is not None:
        ctd_r = str(old_ctd.get("reason") or "")
        m_ctd = _TRACKED_STARTS_RE.search(ctd_r)
        if m_ctd:
            starts_n = int(m_ctd.group(1))
            scope_lbl = "career starts" if (career_starts is not None and int(career_starts) == starts_n) else "recent starts"
            new_ctd_r = _TRACKED_STARTS_RE.sub(f"from last {starts_n} {scope_lbl}", ctd_r)
            if new_ctd_r != ctd_r:
                aud_map["class_track_distance"] = {**old_ctd, "reason": new_ctd_r}
                flags["ctd_copy_changed"] = True

    # 5. Pass B deduction-adjusted #25 market_fluc
    if apply_deduction_fluc and "market_fluc" in aud_map:
        ow = float(sr_out.get("opening_win") or 0.0)
        lw = float(sr_out.get("live_win") or 0.0)
        if ow > 1.0 and lw > 1.0:
            fluc = compute_market_fluc(ow, lw, deduction_ratio=field_deduction_ratio)
            mf_sc = round(clamp(5.5 + (fluc["fluc_pct"] / 8.0)), 2)
            old_mf = aud_map["market_fluc"]
            sr_out["market_fluc"] = fluc
            if abs(mf_sc - float(old_mf.get("score") or 5.0)) > 1e-6:
                flags["fluc_changed"] = True
                aud_map["market_fluc"] = {
                    **old_mf,
                    "score": mf_sc,
                    "reason": (
                        f"{fluc['direction']} ({fluc['fluc_pct']:+.1f}% rel, "
                        f"{fluc['implied_prob_delta_pct']:+.1f}pp implied): ${ow:.2f} → ${lw:.2f}."
                    ),
                }

    ordered = [aud_map[a["key"]] for a in orig_audit if isinstance(a, dict) and a.get("key") in aud_map]
    sr_out["audit_23pt"] = ordered
    sr_out["locked_audit_23pt"] = copy.deepcopy(ordered)
    return sr_out, flags


def _preserve_shadow_v10(orig_settlement: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Keep frozen `shadow_v1_0` completely untouched whenever it already exists (2026-12-06..2026-12-26).
    For 2026-11-25..2026-12-05 native `v1.0` settlements that did not previously store `shadow_v1_0`,
    preserve the untouched original live `v1.0` settlement verbatim inside `shadow_v1_0` so the
    Legacy (v1.0) view retains the full 916-race comparison baseline.
    """
    existing = orig_settlement.get("shadow_v1_0")
    if isinstance(existing, dict) and existing:
        return copy.deepcopy(existing)
    if str(orig_settlement.get("model_version") or "") == "v1.0":
        wa = orig_settlement.get("win_all") or {}
        return {
            "model_version": "v1.0",
            "top_runner_number": wa.get("runner_number") if isinstance(wa, dict) else None,
            "top_runner_name": wa.get("runner_name") if isinstance(wa, dict) else None,
            "rank_changed": False,
            "fluc_direction": orig_settlement.get("fluc_direction", "Steady"),
            "win_all": copy.deepcopy(orig_settlement.get("win_all")),
            "win_overlay": copy.deepcopy(orig_settlement.get("win_overlay")),
            "win_skipped_reason": orig_settlement.get("win_skipped_reason"),
            "top_runner_won": orig_settlement.get("top_runner_won"),
            "srm": copy.deepcopy(orig_settlement.get("srm") or []),
            "exacta": copy.deepcopy(orig_settlement.get("exacta")),
            "trifecta": copy.deepcopy(orig_settlement.get("trifecta")),
            "first4": copy.deepcopy(orig_settlement.get("first4")),
            "top_runner_factor_scores": copy.deepcopy(orig_settlement.get("top_runner_factor_scores") or {}),
            "top_runner_factor_populated": copy.deepcopy(orig_settlement.get("top_runner_factor_populated") or {}),
        }
    return None


def _build_reassessed_settlement(
    race: Dict[str, Any],
    orig_settlement: Dict[str, Any],
    v12_priced: Dict[str, Any],
    v12_scored: List[Dict[str, Any]],
    scratched_set: Set[int],
    pass_mode: str,
    reassessed_at: str,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Build the updated `v1.2` settlement document enforcing strict flipped-pick safety:
    - Keeps frozen `shadow_v1_0` untouched as baseline comparison.
    - Matches `betfair_bsp` / `bsp_profit` and `tote_sp` (`fixed_sp`) strictly to the newly selected runner.
    - On flipped winners: NEVER reuses the old runner's `best_tote_win` dividend and NEVER leaves payout at $0;
      settles cleanly from `final_sp_by_runner` (`settlement_price_source: "fixed_sp_reassessed"`), only keeping
      `best_tote_win` when the selected runner equals the original settled winner.
    """
    results = race.get("results") or []
    dividends = race.get("dividends") or {}
    pos_map = _finish_position_map(results)
    top4_order = [int(r["runner_number"]) for r in sorted(results, key=lambda x: int(x.get("position") or 99))[:4]]
    best_tote_win = dividends.get("best_tote_win") or {}
    final_sp_map = race.get("final_sp_by_runner") or {}
    bsp_by_runner = race.get("betfair_bsp_by_runner") or {}
    runner_by_num = {int(sr.get("runner_number") or 0): sr for sr in v12_scored if int(sr.get("runner_number") or 0) > 0}

    orig_wa = orig_settlement.get("win_all") or {}
    orig_rn = int(orig_wa.get("runner_number") or 0) if isinstance(orig_wa, dict) else 0
    orig_won = bool(orig_wa.get("won")) if isinstance(orig_wa, dict) else False

    win_sel = v12_priced.get("win_selection")
    win_bet: Optional[Dict[str, Any]] = None
    overlay_bet: Optional[Dict[str, Any]] = None
    win_skipped_reason: Optional[str] = None
    top_runner_won: Optional[bool] = None
    race_abandoned = str(race.get("status") or "").strip().lower() == "abandoned"
    has_official_results = bool(results)

    diag = {
        "flipped": False,
        "flipped_winner": False,
        "flipped_winner_zero_payout": False,
        "flipped_winner_price_source": None,
        "bsp_matched": False,
    }

    if win_sel:
        rn = int(win_sel["runner_number"])
        sr = runner_by_num.get(rn) or {}
        finish_pos = pos_map.get(rn)
        is_scratched = rn in scratched_set or bool(sr.get("is_scratched"))
        is_void = is_scratched or race_abandoned or (not has_official_results)
        if not is_void:
            top_runner_won = finish_pos == 1

        live_price_pre = float(win_sel.get("live_price") or 0.0)
        exceeds_v12_max = bool(live_price_pre > MAX_WIN_ODDS_V1_2)
        win_is_skipped = bool(
            win_sel.get("skipped")
            or float(win_sel.get("unit_stake", UNIT_STAKE)) <= 0.0
            or (1.0 < live_price_pre < MIN_WIN_ODDS)
            or exceeds_v12_max
        )

        if win_is_skipped:
            if win_sel.get("skip_reason"):
                win_skipped_reason = str(win_sel["skip_reason"])
            elif exceeds_v12_max:
                win_skipped_reason = (
                    f"Skipped: Live odds ${live_price_pre:.2f} > ${MAX_WIN_ODDS_V1_2:.2f} max cap (longshot excluded)"
                )
            else:
                win_skipped_reason = (
                    f"Skipped: Live odds ${live_price_pre:.2f} < ${MIN_WIN_ODDS:.2f} min (heavy odds-on)"
                )
        else:
            is_same_runner = (orig_rn > 0 and rn == orig_rn)
            diag["flipped"] = bool(orig_rn > 0 and rn != orig_rn)

            # Strictly runner-matched BSP (NEVER carry over old runner's BSP!)
            raw_bsp = bsp_by_runner.get(str(rn)) if isinstance(bsp_by_runner, dict) else None
            if raw_bsp is None:
                raw_bsp = sr.get("betfair_bsp")
            if raw_bsp is None and is_same_runner and isinstance(orig_wa, dict):
                raw_bsp = orig_wa.get("betfair_bsp")
            win_bsp = round(float(raw_bsp), 2) if isinstance(raw_bsp, (int, float)) and float(raw_bsp) > 1.0 else None
            diag["bsp_matched"] = win_bsp is not None

            # Strictly runner-matched Fixed SP (`final_sp_by_runner`)
            closing_sp_raw = final_sp_map.get(str(rn)) if isinstance(final_sp_map, dict) else None
            closing_sp_val = float(closing_sp_raw) if isinstance(closing_sp_raw, (int, float)) and float(closing_sp_raw) > 1.0 else 0.0
            if closing_sp_val <= 1.0 and is_same_runner and isinstance(orig_wa, dict) and orig_wa.get("tote_sp_source") == "fixed_sp":
                orig_tsp = float(orig_wa.get("tote_sp") or 0.0)
                if orig_tsp > 1.0:
                    closing_sp_val = orig_tsp

            # Runner-specific One Pool `best_tote_win` (ONLY valid if keyed to THIS runner!)
            tote_div_for_rn = float(best_tote_win.get(str(rn)) or 0.0) if isinstance(best_tote_win, dict) else 0.0

            # Preserve original manual override ONLY when runner is unchanged
            actual_odds_override = (
                orig_wa.get("actual_odds_override")
                if (is_same_runner and isinstance(orig_wa, dict))
                else None
            )

            # Determine settlement price & source under strict flipped-pick safety rule
            won = (not is_void) and (finish_pos == 1)
            if is_same_runner and orig_won and won:
                # Unflipped winner: preserve original settled best_tote_win / settled_odds
                orig_settled = float(orig_wa.get("settled_odds") or 0.0) if isinstance(orig_wa, dict) else 0.0
                if tote_div_for_rn > 1.0:
                    effective_odds = tote_div_for_rn
                    settlement_price_source = "one_pool_win_div"
                elif orig_settled > 1.0:
                    effective_odds = orig_settled
                    settlement_price_source = str(orig_wa.get("settlement_price_source") or "original_settled")
                elif closing_sp_val > 1.0:
                    effective_odds = closing_sp_val
                    settlement_price_source = "fixed_sp"
                else:
                    effective_odds = live_price_pre if live_price_pre > 1.0 else (win_bsp or 0.0)
                    settlement_price_source = "live_price_fallback"
                one_pool_win_div = round(tote_div_for_rn, 2) if tote_div_for_rn > 1.0 else orig_wa.get("one_pool_win_div")
            elif (not is_same_runner) and won:
                # Flipped winner: NEVER reuse old runner's best_tote_win, settle cleanly from Fixed SP
                diag["flipped_winner"] = True
                if closing_sp_val > 1.0:
                    effective_odds = closing_sp_val
                    settlement_price_source = "fixed_sp_reassessed"
                elif tote_div_for_rn > 1.0:
                    effective_odds = tote_div_for_rn
                    settlement_price_source = "one_pool_win_div_reassessed"
                elif win_bsp and win_bsp > 1.0:
                    effective_odds = win_bsp
                    settlement_price_source = "betfair_bsp_reassessed"
                elif live_price_pre > 1.0:
                    effective_odds = live_price_pre
                    settlement_price_source = "live_price_reassessed"
                else:
                    effective_odds = float(win_sel.get("opening_price") or 0.0)
                    settlement_price_source = "opening_price_reassessed"
                diag["flipped_winner_price_source"] = settlement_price_source
                one_pool_win_div = round(tote_div_for_rn, 2) if tote_div_for_rn > 1.0 else None
            else:
                # Loser or void: match Fixed SP first, then live_price
                if closing_sp_val > 1.0:
                    effective_odds = closing_sp_val
                    settlement_price_source = "fixed_sp_reassessed" if not is_same_runner else "fixed_sp"
                elif live_price_pre > 1.0:
                    effective_odds = live_price_pre
                    settlement_price_source = "live_price_reassessed" if not is_same_runner else "live_price"
                elif win_bsp and win_bsp > 1.0:
                    effective_odds = win_bsp
                    settlement_price_source = "betfair_bsp_fallback"
                else:
                    effective_odds = float(win_sel.get("opening_price") or 0.0)
                    settlement_price_source = "opening_price_fallback"
                one_pool_win_div = round(tote_div_for_rn, 2) if tote_div_for_rn > 1.0 else None

            if closing_sp_val > 1.0:
                recorded_tote_sp = closing_sp_val
                tote_sp_source = "fixed_sp"
            elif tote_div_for_rn > 1.0 and is_same_runner:
                recorded_tote_sp = tote_div_for_rn
                tote_sp_source = "one_pool_win_div"
            else:
                recorded_tote_sp = 0.0
                tote_sp_source = None

            top_fluc_val = extract_pre_jump_top_fluc(sr)
            if not top_fluc_val:
                tf_cands = [
                    float(v)
                    for v in (win_sel.get("top_fluc"), win_sel.get("opening_price"), win_sel.get("live_price"))
                    if v is not None and float(v) > 1.0
                ]
                top_fluc_val = round(max(tf_cands), 2) if tf_cands else None
            else:
                top_fluc_val = round(float(top_fluc_val), 2)

            if is_void:
                stake = 0.0
                ret = 0.0
                profit = 0.0
                bsp_ret = 0.0 if win_bsp else None
                bsp_profit = 0.0 if win_bsp else None
                tf_ret = 0.0 if top_fluc_val else None
                tf_profit = 0.0 if top_fluc_val else None
            else:
                stake = UNIT_STAKE
                payout_odds = float(actual_odds_override) if (isinstance(actual_odds_override, (int, float)) and float(actual_odds_override) > 1.0) else effective_odds
                ret = round(UNIT_STAKE * payout_odds, 2) if (won and payout_odds > 0) else 0.0
                profit = round(ret - UNIT_STAKE, 2)
                if diag["flipped_winner"] and ret <= 0.0:
                    diag["flipped_winner_zero_payout"] = True
                bsp_ret = round(UNIT_STAKE * win_bsp, 2) if (won and win_bsp) else (0.0 if win_bsp else None)
                bsp_profit = round(bsp_ret - UNIT_STAKE, 2) if bsp_ret is not None else None
                tf_ret = round(UNIT_STAKE * top_fluc_val, 2) if (won and top_fluc_val and top_fluc_val > 1.0) else (0.0 if top_fluc_val else None)
                tf_profit = round(tf_ret - UNIT_STAKE, 2) if tf_ret is not None else None

            win_bet = {
                "category": "win_all",
                "runner_number": rn,
                "runner_name": win_sel["name"],
                "stake": stake,
                "won": won,
                "void": is_void,
                "scratched": is_scratched,
                "finish_position": finish_pos,
                "settled_odds": round(effective_odds, 2),
                "settlement_price_source": settlement_price_source,
                "tote_sp": round(recorded_tote_sp, 2) if recorded_tote_sp > 1.0 else None,
                "tote_sp_source": tote_sp_source,
                "one_pool_win_div": one_pool_win_div,
                "betfair_bsp": win_bsp,
                "top_fluc": top_fluc_val,
                "top_fluc_return": tf_ret,
                "top_fluc_profit": tf_profit,
                "actual_odds_override": actual_odds_override,
                "return": ret,
                "profit": profit,
                "bsp_return": bsp_ret,
                "bsp_profit": bsp_profit,
                "is_value_overlay": bool(win_sel.get("is_value_overlay")),
                "rated_price": win_sel.get("rated_price"),
                "live_price": win_sel.get("live_price"),
                "fluc_direction": (win_sel.get("market_fluc") or {}).get("direction", "Steady"),
                "fluc_pct": (win_sel.get("market_fluc") or {}).get("fluc_pct", 0.0),
            }
            if win_sel.get("is_value_overlay"):
                overlay_bet = dict(win_bet, category="win_overlay")

    # Settle v1.2 passive exotics cleanly from reassessed exotics & stored dividends
    exotics = v12_priced.get("exotics") or {}
    exotic_settlements: Dict[str, Any] = {}
    for ex_key, req_len in (("exacta", 2), ("trifecta", 3), ("first4", 4)):
        settled_ex = settle_single_exotic(
            ex_key=ex_key,
            ticket=exotics.get(ex_key),
            top4_order=top4_order,
            dividends=dividends,
            scratched_set=scratched_set,
            required_order_len=req_len,
            results=results,
        )
        if settled_ex is not None:
            exotic_settlements[ex_key] = settled_ex

    # Factor attribution from reassessed #1 runner
    weather_obj = race.get("weather") or {}
    weather_wind_valid = has_valid_weather_wind(weather_obj)
    top_runner = v12_scored[0] if v12_scored else None
    factor_scores: Dict[str, Any] = {}
    factor_populated: Dict[str, bool] = {}
    if top_runner:
        for a in top_runner.get("audit_23pt") or []:
            fk = a.get("key")
            if not fk:
                continue
            is_pop = bool(a.get("populated", a.get("has_data", False)))
            if fk == "wind_impact":
                is_pop = is_pop or weather_wind_valid
            factor_populated[fk] = is_pop
            if is_pop or a.get("has_data"):
                factor_scores[fk] = a["score"]

    fluc_dir = (
        (win_bet or {}).get("fluc_direction")
        or ((win_sel or {}).get("market_fluc") or {}).get("direction")
        or "Steady"
    )

    # Preserve original audit trail idempotently (never clobber if already reassessed once)
    orig_model_ver = str(orig_settlement.get("original_model_version") or orig_settlement.get("model_version") or "v1.0")
    orig_win_sel_audit = orig_settlement.get("original_win_selection")
    if orig_win_sel_audit is None:
        orig_win_sel_audit = {
            "runner_number": orig_wa.get("runner_number") if isinstance(orig_wa, dict) else None,
            "runner_name": orig_wa.get("runner_name") if isinstance(orig_wa, dict) else None,
            "live_price": orig_wa.get("live_price") if isinstance(orig_wa, dict) else None,
            "rated_price": orig_wa.get("rated_price") if isinstance(orig_wa, dict) else None,
            "won": orig_wa.get("won") if isinstance(orig_wa, dict) else None,
            "settled_odds": orig_wa.get("settled_odds") if isinstance(orig_wa, dict) else None,
            "profit": orig_wa.get("profit") if isinstance(orig_wa, dict) else None,
            "skipped_reason": orig_settlement.get("win_skipped_reason"),
        }

    shadow_v1_0 = _preserve_shadow_v10(orig_settlement)

    settlement_patch: Dict[str, Any] = {
        "model_version": "v1.2",
        "original_model_version": orig_model_ver,
        "reassessed_from_version": orig_model_ver,
        "original_win_selection": orig_win_sel_audit,
        "reassessed_pass": pass_mode,
        "reassessed_at_utc": reassessed_at,
        "fluc_direction": fluc_dir,
        "win_all": win_bet,
        "win_overlay": overlay_bet,
        "win_skipped_reason": win_skipped_reason,
        "top_runner_won": top_runner_won,
        "srm": [],  # Retired on v1.2 (preserved on shadow_v1_0)
        "exacta": exotic_settlements.get("exacta"),
        "trifecta": exotic_settlements.get("trifecta"),
        "first4": exotic_settlements.get("first4"),
        "top_runner_factor_scores": factor_scores,
        "top_runner_factor_populated": factor_populated,
        "bsp_reconciled": bool(win_bet and win_bet.get("betfair_bsp") is not None),
    }
    if shadow_v1_0 is not None:
        settlement_patch["shadow_v1_0"] = shadow_v1_0

    return settlement_patch, diag


def _write_immutable_backup(
    backup_path: str,
    races_to_backup: List[Dict[str, Any]],
    settlements_to_backup: List[Dict[str, Any]],
    meta: Dict[str, Any],
) -> str:
    abs_path = os.path.abspath(os.path.expanduser(backup_path))
    if os.path.exists(abs_path):
        raise FileExistsError(
            f"Refusing to overwrite existing immutable backup file: {abs_path}. "
            "Pass a fresh timestamped --backup-path."
        )
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    payload = {
        "backup_meta": meta,
        "races_count": len(races_to_backup),
        "settlements_count": len(settlements_to_backup),
        "races": races_to_backup,
        "settlements": settlements_to_backup,
    }
    with open(abs_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"), default=str)
    # Lock permissions read-only (0444) so backup stays immutable
    try:
        os.chmod(abs_path, 0o444)
    except OSError:
        pass
    return abs_path


def run_apply_reassess_916(
    pass_mode: str = "B",
    start: str = "2026-11-25",
    end: str = "2026-12-26",
    backup_path: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    pass_upper = str(pass_mode or "B").strip().upper()
    if pass_upper not in ("A", "B"):
        raise ValueError(f"--pass must be 'A' or 'B', got {pass_mode!r}")
    apply_deduction_fluc = pass_upper == "B"

    _, races, settlements, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    ra_cache = _load_ra_cache()
    v12_cfg = load_factor_weights()
    sett_by_rid = {
        str(s.get("race_id") or s.get("_doc_id")): s
        for s in settlements
        if s.get("kind") == "race"
    }

    reassessed_at = datetime.now(timezone.utc).isoformat()
    race_patches: List[Tuple[str, str, Dict[str, Any]]] = []
    settlement_patches: List[Tuple[str, str, Dict[str, Any]]] = []
    touched_orig_races: List[Dict[str, Any]] = []
    touched_orig_settlements: List[Dict[str, Any]] = []

    re_v12_pre: List[Dict[str, Any]] = []
    re_v12_post: List[Dict[str, Any]] = []
    re_v12_all: List[Dict[str, Any]] = []

    runners_changed = 0
    trials_changed = 0
    d10_changed = 0
    fluc_changed = 0
    ctd_copy_changed = 0
    top_picks_flipped = 0
    flipped_winners = 0
    flipped_winner_zero_payouts = 0
    flipped_winner_sources: Dict[str, int] = {}
    enrichment_fields_wiped = 0
    max_race_doc_bytes = 0
    spot_checks: Dict[str, Any] = {}
    sample_flipped_winners: List[Dict[str, Any]] = []

    target_races = [
        r
        for r in races
        if in_date_range(r.get("date"), start, end)
        and (r.get("status") or "").strip().lower() != "abandoned"
    ]
    target_races.sort(key=lambda r: (str(r.get("date") or ""), str(r.get("meeting_slug") or ""), int(r.get("race_number") or 0)))

    for r in target_races:
        rid = str(r.get("race_id") or r.get("_doc_id") or "").strip()
        s = sett_by_rid.get(rid)
        results = r.get("results") or []
        orig_srs = r.get("scored_runners") or []
        if not rid or not s or not results or not orig_srs:
            continue

        d = str(r.get("date") or "")[:10]
        winner_set = {int(x["runner_number"]) for x in results if int(x.get("position") or 99) == 1}
        scratched_set = {int(x) for x in (r.get("scratched_numbers") or []) if str(x).isdigit()}
        for sr in orig_srs:
            if sr.get("is_scratched"):
                scratched_set.add(int(sr.get("runner_number") or 0))

        ded_ratio = _compute_field_deduction_ratio(r, orig_srs, scratched_set)

        patched_srs: List[Dict[str, Any]] = []
        for sr in orig_srs:
            rn = int(sr.get("runner_number") or 0)
            if rn in scratched_set or sr.get("is_scratched"):
                sr_keep = copy.deepcopy(sr)
                if sr_keep.get("locked_audit_23pt"):
                    sr_keep["audit_23pt"] = copy.deepcopy(sr_keep["locked_audit_23pt"])
                patched_srs.append(sr_keep)
                continue
            ra_rec = ra_cache.get((d, normalize_horse_name(sr.get("name") or "")))
            sr_fixed, flags = _recompute_runner_pass(sr, d, ra_rec, ded_ratio, apply_deduction_fluc)
            if any(flags.values()):
                runners_changed += 1
                if flags["trials_changed"]:
                    trials_changed += 1
                if flags["d10_changed"]:
                    d10_changed += 1
                if flags["fluc_changed"]:
                    fluc_changed += 1
                if flags["ctd_copy_changed"]:
                    ctd_copy_changed += 1
            patched_srs.append(sr_fixed)

        v12_rescored = rescore_runners_with_weights(patched_srs, v12_cfg)
        v12_race_work = {**r, "model_version": "v1.2", "scored_runners": v12_rescored}
        v12_priced = price_and_generate_bets(v12_race_work, weights_cfg=v12_cfg)

        # Verify zero enrichment fields were wiped on any runner
        orig_by_rn = {int(sr.get("runner_number") or 0): sr for sr in orig_srs}
        for new_sr in v12_rescored:
            rn = int(new_sr.get("runner_number") or 0)
            old_sr = orig_by_rn.get(rn) or {}
            for ek in ENRICHMENT_RUNNER_KEYS:
                if old_sr.get(ek) and not new_sr.get(ek):
                    enrichment_fields_wiped += 1

        orig_race_model_ver = str(r.get("original_model_version") or r.get("model_version") or "v1.0")
        orig_race_win_sel = r.get("original_win_selection")
        if orig_race_win_sel is None:
            orig_race_win_sel = copy.deepcopy(r.get("win_selection"))

        v12_win_sel = v12_priced.get("win_selection")
        top_p_win = None
        top_rated_price = None
        if v12_rescored:
            top_p_win = (v12_rescored[0].get("probabilities") or {}).get("win")
            top_rated_price = v12_rescored[0].get("rated_price")

        race_patch: Dict[str, Any] = {
            "model_version": "v1.2",
            "original_model_version": orig_race_model_ver,
            "reassessed_from_version": orig_race_model_ver,
            "original_win_selection": orig_race_win_sel,
            "reassessed_pass": pass_upper,
            "reassessed_at_utc": reassessed_at,
            "scored_runners": v12_rescored,
            "win_selection": v12_win_sel,
            "p_win": round(float(top_p_win), 4) if isinstance(top_p_win, (int, float)) else None,
            "rated_price": top_rated_price,
            "top_10": v12_priced.get("top_10") or [],
            "srm_combos": v12_priced.get("srm_combos") or [],
            "exotics": v12_priced.get("exotics") or {},
        }

        # Verify race-level enrichment preservation after merge
        merged_race_preview = {**r, **race_patch}
        for rk in ENRICHMENT_RACE_KEYS:
            if r.get(rk) and not merged_race_preview.get(rk):
                enrichment_fields_wiped += 1
        max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes(merged_race_preview))

        sett_patch, diag = _build_reassessed_settlement(
            race=merged_race_preview,
            orig_settlement=s,
            v12_priced=v12_priced,
            v12_scored=v12_rescored,
            scratched_set=scratched_set,
            pass_mode=pass_upper,
            reassessed_at=reassessed_at,
        )
        if diag["flipped"]:
            top_picks_flipped += 1
        if diag["flipped_winner"]:
            flipped_winners += 1
            src = str(diag["flipped_winner_price_source"] or "unknown")
            flipped_winner_sources[src] = flipped_winner_sources.get(src, 0) + 1
            if diag["flipped_winner_zero_payout"]:
                flipped_winner_zero_payouts += 1
            if len(sample_flipped_winners) < 10:
                wa_new = sett_patch.get("win_all") or {}
                wa_old = s.get("win_all") or {}
                sample_flipped_winners.append(
                    {
                        "date": d,
                        "race": f"{r.get('meeting_name')} R{r.get('race_number')}",
                        "old_pick": f"#{wa_old.get('runner_number')} {wa_old.get('runner_name')}",
                        "new_pick": f"#{wa_new.get('runner_number')} {wa_new.get('runner_name')}",
                        "settled_odds": wa_new.get("settled_odds"),
                        "price_source": wa_new.get("settlement_price_source"),
                        "return": wa_new.get("return"),
                        "profit": wa_new.get("profit"),
                        "betfair_bsp": wa_new.get("betfair_bsp"),
                    }
                )

        # Spot-check requested runners (Elonia, Kick On Command, El Jasor, Tapildoodledo)
        for new_sr in v12_rescored:
            nm_l = str(new_sr.get("name") or "").strip().lower()
            if (d == "2026-12-26" and "toowoomba" in str(r.get("meeting_name") or "").lower() and r.get("race_number") == 1 and nm_l == "elonia") or nm_l in ("kick on command", "el jasor", "tapildoodledo"):
                aud_by_k = {a.get("key"): a for a in (new_sr.get("audit_23pt") or []) if isinstance(a, dict)}
                spot_checks[f"{d} {r.get('meeting_name')} R{r.get('race_number')} #{new_sr.get('runner_number')} {new_sr.get('name')}"] = {
                    "recent_trials": aud_by_k.get("recent_trials"),
                    "days_since_run": aud_by_k.get("days_since_run"),
                    "class_track_distance": aud_by_k.get("class_track_distance"),
                    "market_fluc": aud_by_k.get("market_fluc"),
                    "rated_price": new_sr.get("rated_price"),
                    "composite_score": new_sr.get("composite_score"),
                }

        rec_v12 = _extract_pick_record(merged_race_preview, v12_win_sel, v12_rescored, winner_set, scratched_set)
        if rec_v12:
            re_v12_all.append(rec_v12)
            if d >= "2026-12-23":
                re_v12_post.append(rec_v12)
            else:
                re_v12_pre.append(rec_v12)

        sid = str(s.get("_doc_id") or s.get("settlement_id") or rid)
        race_patches.append(("races", rid, race_patch))
        settlement_patches.append(("settlements", sid, sett_patch))
        touched_orig_races.append({k: v for k, v in r.items() if k != "_doc_id"})
        touched_orig_settlements.append({k: v for k, v in s.items() if k != "_doc_id"})

    assert enrichment_fields_wiped == 0, f"Safety abort: {enrichment_fields_wiped} enrichment fields would be wiped!"
    assert flipped_winner_zero_payouts == 0, f"Safety abort: {flipped_winner_zero_payouts} flipped winners had $0 payout!"

    backup_written_path: Optional[str] = None
    committed = 0
    if apply_mode:
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target_backup = backup_path or f"/tmp/formline_backup_pre_pass{pass_upper}_{ts_tag}.json"
        backup_written_path = _write_immutable_backup(
            target_backup,
            touched_orig_races,
            touched_orig_settlements,
            meta={
                "created_at_utc": reassessed_at,
                "pass_mode": pass_upper,
                "date_range": [start, end],
                "race_patches": len(race_patches),
                "settlement_patches": len(settlement_patches),
            },
        )
        all_patches = race_patches + settlement_patches
        committed = commit_patches(store, all_patches)

    return {
        "mode": "apply" if apply_mode else "dry-run",
        "pass_mode": pass_upper,
        "date_range": [start, end],
        "races_to_update": len(race_patches),
        "settlements_to_update": len(settlement_patches),
        "total_patches": len(race_patches) + len(settlement_patches),
        "patches_committed": committed,
        "backup_written_path": backup_written_path,
        "runners_changed": runners_changed,
        "trials_changed": trials_changed,
        "d10_changed": d10_changed,
        "fluc_changed": fluc_changed,
        "ctd_copy_changed": ctd_copy_changed,
        "top_picks_flipped": top_picks_flipped,
        "flipped_winners": flipped_winners,
        "flipped_winner_zero_payouts": flipped_winner_zero_payouts,
        "flipped_winner_price_sources": flipped_winner_sources,
        "enrichment_fields_wiped": enrichment_fields_wiped,
        "max_race_doc_bytes": max_race_doc_bytes,
        "summary": {
            "reassessed_v12_11_25_to_12_22": _eval_bucket(re_v12_pre),
            "reassessed_v12_12_23_to_12_26": _eval_bucket(re_v12_post),
            "reassessed_v12_full": _eval_bucket(re_v12_all),
        },
        "sample_flipped_winners": sample_flipped_winners[:8],
        "spot_checks": spot_checks,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Safe, backup-first Pass B full-history v1.2 reassessment apply script")
    p.add_argument("--pass", dest="pass_mode", choices=["A", "B", "a", "b"], default="B")
    p.add_argument("--start", default="2026-11-25")
    p.add_argument("--end", default="2026-12-26")
    p.add_argument("--backup-path", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_apply_reassess_916(
        pass_mode=args.pass_mode,
        start=args.start,
        end=args.end,
        backup_path=args.backup_path,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
