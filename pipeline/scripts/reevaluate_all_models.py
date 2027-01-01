from __future__ import annotations

import argparse
import copy
import gzip
import json
import math
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, normalize_runner_gender_pronouns
from pipeline.src.engine.pricing import (
    MAX_WIN_ODDS_V1_2,
    MIN_WIN_ODDS,
    UNIT_STAKE,
    build_meeting_quaddie,
    price_and_generate_bets,
)

# Historical-only SRM constants retained locally for archived pre-v2.0 re-evaluation script compatibility
MIN_SRM_FIELD_SIZE = 5
MIN_SRM_TOP4_FIELD_SIZE = 6
_HIST_SRM_HAIRCUT = {2: 0.75, 3: 0.68, 4: 0.62}
_HIST_SRM_MIN_ODDS = {2: 2.20, 3: 3.20, 4: 5.50}


def get_srm_haircut(leg_count: int, weights_cfg: Optional[Dict[str, Any]] = None) -> float:
    return float(_HIST_SRM_HAIRCUT.get(int(leg_count), 0.62))


def get_srm_min_odds(leg_count: int, weights_cfg: Optional[Dict[str, Any]] = None) -> float:
    return float(_HIST_SRM_MIN_ODDS.get(int(leg_count), 5.50))
from pipeline.src.engine.scorer_23pt import (
    BAYESIAN_SR_PRIOR,
    ELITE_TRAINERS,
    LADBROKES_PRICE_CAP,
    NEUTRAL_SCORE,
    NO_DATA_LABEL,
    bayesian_strike_rate,
    clamp,
    compute_market_fluc,
    compute_race_market_deduction_context,
    extract_pre_jump_top_fluc,
    load_factor_weights,
    load_factor_weights_v1,
    load_factor_weights_v1_2,
    rescore_runners_with_weights,
)
from pipeline.src.engine.settlement import (
    _finish_position_map,
    _settle_quaddie_ticket,
    compute_bsp_profit_net,
    get_betfair_commission_rate,
    settle_single_exotic,
)


def _srm_leg_won(pos: Optional[int], market: str) -> bool:
    if pos is None or pos <= 0:
        return False
    m = (market or "").lower()
    if "top 2" in m:
        return pos <= 2
    if "top 3" in m:
        return pos <= 3
    if "top 4" in m:
        return pos <= 4
    if "top 10" in m:
        return pos <= 10
    return pos == 1
from pipeline.src.sources.weather import has_valid_weather_wind

REEVALUATION_REASON = "audit_20261230_v2_deductions_vet_pronouns"
JOCKEY_COURSE_UNAVAILABLE_REASON = "Course-specific jockey sample unavailable."

_CLEAN_VET_RE = re.compile(
    r"no\s+(?:obvious\s+|significant\s+)?abnormalit|revealed\s+no\b|passed\s+fit|cleared\s+to\s+race|satisfactorily\s+trialled",
    re.IGNORECASE,
)


def _deterministic_injury_history_from_runner(sr: Dict[str, Any]) -> Dict[str, Any]:
    """Recompute #20 injury_history deterministically from persisted runner fields (clean-vet safe)."""
    vet_notes = [str(x) for x in (sr.get("vet_notes") or []) if str(x).strip()]
    vet_clean_notes = [str(x) for x in (sr.get("vet_clean_notes") or []) if str(x).strip()]
    stewards_notes = [str(x) for x in (sr.get("stewards_notes") or []) if str(x).strip()]
    non_clean_stewards = [sn for sn in stewards_notes if not _CLEAN_VET_RE.search(sn)]
    for sn in stewards_notes:
        if _CLEAN_VET_RE.search(sn) and "vet" in sn.lower() and sn not in vet_clean_notes:
            vet_clean_notes.append(sn)

    blob = " ".join(vet_notes + non_clean_stewards).lower()
    has_bleed = any(kw in blob for kw in ("bleed", "bleeder", "epistaxis"))
    has_severe = any(kw in blob for kw in ("lame", "tendon", "surgery", "cardiac", "respiratory"))
    has_general = bool(vet_notes) or any(
        kw in blob for kw in ("vet exam", "veterinary", "tied up", "sore", "stand-down", "vet clearance")
    )
    if has_general and not has_bleed and not has_severe and vet_notes:
        if all(_CLEAN_VET_RE.search(vn) for vn in vet_notes):
            has_general = False
            for vn in vet_notes:
                if vn not in vet_clean_notes:
                    vet_clean_notes.append(vn)

    if has_bleed or has_severe or has_general:
        if has_bleed:
            sc, pref = 2.6, "Bleeding/epistaxis warning: "
        elif has_severe:
            sc, pref = 3.0, "Severe vet/soundness flag: "
        else:
            sc, pref = 3.5, "Vet/stand-down flag: "
        src = (vet_notes[0] if vet_notes else non_clean_stewards[0])[:125]
        return {"score": clamp(sc), "has_data": True, "populated": True, "reason": f"{pref}{src}"}

    if vet_clean_notes:
        return {"score": 5.5, "has_data": True, "populated": True, "reason": f"Vet check cleared: {vet_clean_notes[0][:125]}"}

    days_since = sr.get("days_since_last_run")
    try:
        days_int = int(days_since) if days_since is not None else None
    except (TypeError, ValueError):
        days_int = None
    has_trial = bool(sr.get("trial_runs")) or any(
        isinstance(h, dict) and h.get("type") in ("trial", "jumpout") for h in (sr.get("recent_history") or [])
    )
    if days_int is not None and days_int >= 0:
        if days_int > 150 and not has_trial:
            return {
                "score": 3.8 if days_int > 240 else 4.2,
                "has_data": True,
                "populated": True,
                "reason": f"Extended {days_int}d spell without recorded public trial — fitness/soundness query.",
            }
        if days_int > 120 and has_trial:
            return {
                "score": 5.8,
                "has_data": True,
                "populated": True,
                "reason": f"Resuming off {days_int}d spell with cleared recent trial/jumpout.",
            }
        if days_int <= 45:
            return {
                "score": 5.3,
                "has_data": True,
                "populated": True,
                "reason": f"Recent race-fit outing ({days_int}d ago, zero vet flags).",
            }
        return {
            "score": 4.7,
            "has_data": True,
            "populated": True,
            "reason": f"Mid-range break ({days_int}d since last start, zero vet flags).",
        }

    return {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}


def _restore_corrupted_nodata_factor(fk: str, sr: Dict[str, Any]) -> Dict[str, Any]:
    """
    Restore deterministic reason/score for factors previously overwritten by Gemini's
    'No data available' + 5.0 blend bug, guaranteeing 0 'No data available' + non-5.0 mismatches.
    """
    if fk == "injury_history":
        return _deterministic_injury_history_from_runner(sr)
    if fk == "gear_changes":
        gear = str(sr.get("gear") or "").strip()
        if gear:
            gl = gear.lower()
            if "first time" in gl or "1st" in gl:
                sc = 7.0 if "blinker" in gl else 6.2
                return {"score": sc, "has_data": True, "populated": True, "reason": f"Key gear addition: {gear}."}
            return {"score": 5.2, "has_data": True, "populated": True, "reason": f"Standard gear: {gear}."}
        return {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": "No gear listed."}
    if fk == "pedigree_suitability":
        sire = str(sr.get("sire") or "").strip()
        if sire:
            return {"score": 5.2, "has_data": True, "populated": True, "reason": f"By {sire} — standard distance/surface profile."}
        return {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}
    if fk == "target_race_prep":
        days_since = sr.get("days_since_last_run")
        l20 = str(sr.get("last_twenty_starts") or "").strip().lower()
        if days_since is not None:
            try:
                di = int(days_since)
                if 10 <= di <= 28:
                    return {"score": 5.8, "has_data": True, "populated": True, "reason": f"Standard race-fit preparation ({di}d since last start)."}
                if di > 60:
                    return {"score": 5.3, "has_data": True, "populated": True, "reason": f"First-up preparation off {di}d spell."}
                return {"score": 5.2, "has_data": True, "populated": True, "reason": f"In-prep spacing ({di}d since last start)."}
            except (TypeError, ValueError):
                pass
        if l20.endswith("x"):
            return {"score": 5.3, "has_data": True, "populated": True, "reason": "First-up preparation resuming from spell."}
        return {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}
    return {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}

# Regex helpers for detecting non-genuine #15 reasons and placeholder #23/#24 reasons
_BROKEN_JCR_PATTERNS = (
    "<5 course starts",
    "fewer than 5 starts",
    "home-course ",
    "l50 fallback",
    "proven metro-tier",
    "proven provincial-tier",
    "proven country",
    "no course-specific jockey record",
    "course-specific jockey sample unavailable",
)
_UNGROUNDED_MEDIA_PLACEHOLDERS = (
    "no data available",
    "checked for meeting; runner not singled out",
    "ready for gemini",
    "no specific preview mention",
    "no youtube preview",
    "not mentioned",
    "unmentioned",
)


def _load_snapshot_any(snapshot_path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not snapshot_path:
        return None
    p = Path(os.path.expanduser(snapshot_path))
    if not p.exists():
        raise FileNotFoundError(f"Snapshot file not found: {p}")
    if str(p).endswith(".gz"):
        with gzip.open(p, "rb") as gz:
            return json.loads(gz.read().decode("utf-8"))
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _normalize_clone_reason(reason: str) -> str:
    s = re.sub(r"\s+", " ", (reason or "").strip().lower())
    s = re.sub(r"^(?:youtube\s*\([^)]+\)|turf press(?:\s*rss)?)\s*:\s*", "", s)
    return s.strip(" .")


def _detect_meeting_media_clones(
    meeting_races: List[Dict[str, Any]],
) -> Dict[str, Set[str]]:
    """
    Identify identical non-neutral `#23 youtube_transcripts` or `#24 turf_press_intel`
    normalized reason templates duplicated across >= 2 distinct horses in the same meeting.
    """
    clones: Dict[str, Set[str]] = {"youtube_transcripts": set(), "turf_press_intel": set()}
    for fk in ("youtube_transcripts", "turf_press_intel"):
        by_reason: Dict[str, Set[str]] = defaultdict(set)
        for race in meeting_races:
            for sr in race.get("scored_runners") or []:
                if not isinstance(sr, dict):
                    continue
                aud = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
                item = next((a for a in aud if isinstance(a, dict) and a.get("key") == fk), None)
                if not item:
                    continue
                sc = float(item.get("score", NEUTRAL_SCORE))
                if abs(sc - NEUTRAL_SCORE) <= 1e-6:
                    continue
                norm_r = _normalize_clone_reason(str(item.get("reason") or ""))
                if not norm_r or any(ph in norm_r for ph in _UNGROUNDED_MEDIA_PLACEHOLDERS):
                    continue
                by_reason[norm_r].add(str(sr.get("name") or "").strip().lower())
        for norm_r, horses in by_reason.items():
            if len(horses) >= 2:
                clones[fk].add(norm_r)
    return clones


def _should_scrub_media_item(
    factor_key: str,
    item: Dict[str, Any],
    runner: Dict[str, Any],
    race: Dict[str, Any],
    meeting_clone_reasons: Set[str],
    intel_text: Optional[str] = None,
) -> Optional[str]:
    """
    Return scrub reason string if a `#23 youtube_transcripts` or `#24 turf_press_intel`
    audit entry fails strict runner-level grounding/anti-contamination checks, else None.
    """
    sc = float(item.get("score", NEUTRAL_SCORE))
    reason = str(item.get("reason") or "").strip()
    reason_l = reason.lower()
    is_non_neutral = abs(sc - NEUTRAL_SCORE) > 1e-6 or bool(item.get("populated"))

    if not is_non_neutral:
        return None

    # 1) Non-neutral score attached to an empty / placeholder reason
    if not reason or any(ph in reason_l for ph in _UNGROUNDED_MEDIA_PLACEHOLDERS):
        if abs(sc - NEUTRAL_SCORE) > 1e-6 or item.get("populated"):
            return "ungrounded_placeholder"
        return None

    # 2) Conflicting booked jockey attribution (e.g. Rachel King on #1 Hy ridden by Deon Le Roux)
    conflict_j = GeminiBatchAnalyzer.check_conflicting_jockey_in_note(reason, runner, race)
    if conflict_j:
        return f"conflicting_jockey:{conflict_j}"

    # 3) Wrong feature-race or wrong race-number bleed (e.g. Winterbottom Stakes on Ascot R9/R10)
    wrong_race = GeminiBatchAnalyzer.check_wrong_race_feature_in_note(reason, race)
    if wrong_race:
        return f"wrong_race:{wrong_race}"

    # 4) Known fabricated generic panelist clone template
    if GeminiBatchAnalyzer.is_generic_panelist_clone(reason):
        return "generic_panelist_clone"

    # 5) Exact identical reason copied across >= 2 different horses in this meeting
    norm_r = _normalize_clone_reason(reason)
    if norm_r in meeting_clone_reasons:
        return "meeting_identical_clone"

    # 6) Cross-runner horse-name bleed inside the same race (reason names a DIFFERENT horse in this race
    #    and does NOT mention this runner's own name)
    own_name = str(runner.get("name") or "").strip()
    if own_name and not GeminiBatchAnalyzer.is_horse_explicitly_named(reason, own_name):
        for peer in race.get("scored_runners") or []:
            if not isinstance(peer, dict):
                continue
            pname = str(peer.get("name") or "").strip()
            if not pname or pname.lower() == own_name.lower() or len(pname) < 4:
                continue
            if GeminiBatchAnalyzer.is_horse_explicitly_named(reason, pname):
                return f"other_horse_bleed:{pname}"

    # 7) If archived pre_race_intel text is available (admin SDK run), verify explicit horse-name grounding
    if intel_text:
        if not GeminiBatchAnalyzer.is_horse_explicitly_named(intel_text, own_name):
            return "not_named_in_archived_intel"

    return None


def _relabel_trainer_form(runner: Dict[str, Any], orig_item: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """
    Honestly relabel `#16 trainer_form` so it states `Jockey-trainer combo (...)` when scored from
    `jockey_stats.trainer`, keeping score and weight 100% untouched.
    """
    item = dict(orig_item)
    old_reason = str(item.get("reason") or "")
    trainer = str(runner.get("trainer") or "").strip()
    trainer_l = trainer.lower()
    j_stats = runner.get("jockey_stats") if isinstance(runner.get("jockey_stats"), dict) else {}
    tr_combo = j_stats.get("trainer") if isinstance(j_stats, dict) else None

    if isinstance(tr_combo, dict) and int(tr_combo.get("number_of_starts") or 0) >= 5:
        tst = int(tr_combo["number_of_starts"])
        tw = int(tr_combo.get("number_of_wins") or 0)
        tp_minor = int(tr_combo.get("number_of_seconds") or 0) + int(tr_combo.get("number_of_thirds") or 0)
        raw_tsr = tw / tst
        bayes_tsr = bayesian_strike_rate(tw, tst, prior_sr=BAYESIAN_SR_PRIOR)
        w_lbl = "win" if tw == 1 else "wins"
        p_lbl = "placing" if tp_minor == 1 else "placings"
        new_reason = (
            f"Jockey-trainer combo ({trainer}): {tw} {w_lbl}, {tp_minor} {p_lbl} from {tst} rides "
            f"({raw_tsr*100:.0f}% raw → {bayes_tsr*100:.1f}% Bayes SR)."
        )
    elif any(et in trainer_l for et in ELITE_TRAINERS):
        new_reason = f"Leading stable ({trainer}; jockey-trainer sample < 5 rides)."
    else:
        new_reason = f"Stable: {trainer} (jockey-trainer sample < 5 rides; baseline)."

    if new_reason != old_reason:
        item["reason"] = new_reason
        return item, True
    return item, False


def _clean_runner_audit(
    sr: Dict[str, Any],
    race: Dict[str, Any],
    meeting_clones: Dict[str, Set[str]],
    intel_yt_text: Optional[str],
    intel_news_text: Optional[str],
    stats: Dict[str, Any],
    ded_ctx: Optional[Dict[str, Any]] = None,
    market_fluc_deltas: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Point-in-time clean a single runner's `locked_audit_23pt` (falling back to `audit_23pt` when
    un-locked), returning a runner copy with clean `locked_audit_23pt` and NO duplicate `audit_23pt`.
    Includes Part 1 deduction-adjusted `#25 market_fluc`, `#20` / Gemini 'No data available' repair,
    and deterministic gender/pronoun normalization on `ai_note` & `form_comment`.
    """
    sr_out = copy.deepcopy(sr)
    had_dup = bool(sr_out.get("locked_audit_23pt") and sr_out.get("audit_23pt"))
    if had_dup:
        stats["duplicate_audit_23pt_stripped"] += 1

    # Gender/pronoun & awkward editorial idiom scrub on ai_note & form_comment
    sex_val = sr_out.get("sex")
    for text_key in ("ai_note", "form_comment"):
        old_t = str(sr_out.get(text_key) or "")
        if old_t.strip():
            new_t = normalize_runner_gender_pronouns(old_t, sex_val)
            if new_t != old_t:
                sr_out[text_key] = new_t
                stats["pronouns_fixed"] += 1

    # Compute deduction-adjusted real market fluc (single source of truth)
    ctx = ded_ctx or {
        "total_win_deduction": 0,
        "effective_deduction_cents": 0,
        "deduction_already_in_open": False,
        "book_ratio": 1.0,
    }
    ow_raw = float(sr_out.get("opening_win") or 0.0)
    lw_raw = float(sr_out.get("live_win") or 0.0)
    if ow_raw <= 1.0 and isinstance(sr_out.get("market_fluc"), dict):
        ow_raw = float(sr_out["market_fluc"].get("opening_win_raw") or sr_out["market_fluc"].get("opening_win") or 0.0)
    if lw_raw <= 1.0 and isinstance(sr_out.get("market_fluc"), dict):
        lw_raw = float(sr_out["market_fluc"].get("live_win") or 0.0)
    new_fluc = compute_market_fluc(
        ow_raw,
        lw_raw,
        deduction_ratio=float(ctx.get("book_ratio") or 1.0),
        total_win_deduction_cents=int(ctx.get("total_win_deduction") or 0),
        effective_deduction_cents=int(ctx.get("effective_deduction_cents") or 0),
        deduction_already_in_open=bool(ctx.get("deduction_already_in_open")),
    )
    sr_out["market_fluc"] = new_fluc

    base_audit = sr_out.get("locked_audit_23pt") or sr_out.get("audit_23pt") or []
    cleaned_audit: List[Dict[str, Any]] = []

    for raw_item in base_audit:
        if not isinstance(raw_item, dict) or not raw_item.get("key"):
            continue
        item = dict(raw_item)
        fk = str(item["key"])

        if fk == "market_fluc":
            old_sc = float(item.get("score", NEUTRAL_SCORE))
            if new_fluc["opening_win"] > 1.0 and new_fluc["live_win"] > 1.0:
                if (
                    new_fluc.get("opening_win_raw", new_fluc["opening_win"]) >= LADBROKES_PRICE_CAP
                    and new_fluc["live_win"] >= LADBROKES_PRICE_CAP
                ):
                    new_sc = NEUTRAL_SCORE
                    new_reason = f"Price-capped roughie (${new_fluc['opening_win']:.2f} → ${new_fluc['live_win']:.2f}); neutral market signal."
                else:
                    real_mv = float(new_fluc.get("real_move_pct", new_fluc["fluc_pct"]))
                    new_sc = clamp(5.5 + (real_mv / 8.0))
                    eff_ded = int(new_fluc.get("effective_deduction_cents") or 0)
                    open_r = float(new_fluc.get("opening_win_raw", new_fluc["opening_win"]))
                    open_a = float(new_fluc.get("opening_win_adj", new_fluc["opening_win"]))
                    if eff_ded > 0 and abs(open_r - open_a) >= 0.02:
                        new_reason = (
                            f"{new_fluc['direction']} ({real_mv:+.1f}% real, {eff_ded}¢ scr. ded. removed): "
                            f"${open_r:.2f} (adj. ${open_a:.2f}) → ${new_fluc['live_win']:.2f}."
                        )
                    else:
                        new_reason = (
                            f"{new_fluc['direction']} ({real_mv:+.1f}% rel, {new_fluc['implied_prob_delta_pct']:+.1f}pp implied): "
                            f"${open_r:.2f} → ${new_fluc['live_win']:.2f}."
                        )
                item["score"] = new_sc
                item["has_data"] = True
                item["populated"] = True
                item["reason"] = new_reason
                if abs(new_sc - old_sc) >= 0.05:
                    stats["market_fluc_adjusted"] += 1
                    if market_fluc_deltas is not None and not sr_out.get("is_scratched"):
                        market_fluc_deltas.append(
                            {
                                "date": race.get("date"),
                                "meeting": race.get("meeting_name"),
                                "race_number": race.get("race_number"),
                                "runner": f"#{sr_out.get('runner_number')} {sr_out.get('name')}",
                                "open_raw": new_fluc.get("opening_win_raw"),
                                "open_adj": new_fluc.get("opening_win_adj"),
                                "live": new_fluc.get("live_win"),
                                "eff_ded_c": new_fluc.get("effective_deduction_cents"),
                                "is_capped": new_fluc.get("is_price_capped"),
                                "real_move_pct": new_fluc.get("real_move_pct"),
                                "old_score": round(old_sc, 2),
                                "new_score": round(new_sc, 2),
                                "delta": round(new_sc - old_sc, 2),
                            }
                        )
            else:
                item["score"] = NEUTRAL_SCORE
                item["has_data"] = False
                item["populated"] = False
                item["reason"] = "Opening/live odds not yet available."

        elif fk == "jockey_course_record":
            reason_l = str(item.get("reason") or "").lower()
            is_broken = (
                any(pat in reason_l for pat in _BROKEN_JCR_PATTERNS)
                or abs(float(item.get("score", NEUTRAL_SCORE)) - NEUTRAL_SCORE) > 1e-6
                or bool(item.get("populated"))
                or bool(item.get("has_data"))
            )
            # Only keep if genuine course-specific starts (e.g. "from 12 course rides" with NO fallback/combo)
            is_genuine_course = (
                ("course ride" in reason_l or "recent ride" in reason_l)
                and not any(pat in reason_l for pat in _BROKEN_JCR_PATTERNS)
            )
            if is_broken and not is_genuine_course:
                was_non_neutral = (
                    abs(float(item.get("score", NEUTRAL_SCORE)) - NEUTRAL_SCORE) > 1e-6
                    or bool(item.get("populated"))
                    or item.get("reason") != JOCKEY_COURSE_UNAVAILABLE_REASON
                )
                item["score"] = NEUTRAL_SCORE
                item["has_data"] = False
                item["populated"] = False
                item["reason"] = JOCKEY_COURSE_UNAVAILABLE_REASON
                if was_non_neutral:
                    stats["jcr_neutralized"] += 1

        elif fk == "trainer_form":
            item, relabeled = _relabel_trainer_form(sr_out, item)
            if relabeled:
                stats["trainer_form_relabeled"] += 1

        elif fk in ("youtube_transcripts", "turf_press_intel"):
            intel_txt = intel_yt_text if fk == "youtube_transcripts" else intel_news_text
            scrub_why = _should_scrub_media_item(
                fk,
                item,
                sr_out,
                race,
                meeting_clones.get(fk, set()),
                intel_text=intel_txt,
            )
            if scrub_why:
                item["score"] = NEUTRAL_SCORE
                item["has_data"] = False
                item["populated"] = False
                item["reason"] = NO_DATA_LABEL
                if fk == "youtube_transcripts":
                    stats["yt_scrubbed"] += 1
                    stats["yt_scrub_reasons"][scrub_why.split(":")[0]] += 1
                else:
                    stats["news_scrubbed"] += 1
                    stats["news_scrub_reasons"][scrub_why.split(":")[0]] += 1

        elif fk == "injury_history":
            rsn_l = str(item.get("reason") or "").strip().lower()
            sc_cur = float(item.get("score", NEUTRAL_SCORE))
            only_clean_vet_penalized = bool(
                not sr_out.get("vet_notes") and sr_out.get("vet_clean_notes") and sc_cur < 5.0
            )
            is_corrupted_nodata = (
                rsn_l in ("", "no data available", "neutral (no data)")
                and (abs(sc_cur - NEUTRAL_SCORE) > 1e-6 or bool(item.get("has_data")) or bool(item.get("populated")))
            )
            if only_clean_vet_penalized or is_corrupted_nodata:
                restored = _deterministic_injury_history_from_runner(sr_out)
                item["score"] = restored["score"]
                item["has_data"] = restored["has_data"]
                item["populated"] = restored["populated"]
                item["reason"] = restored["reason"]
                stats["injury_history_repaired"] += 1

        else:
            # Repair ANY other factor where Gemini overwrote reason='No data available' while leaving non-5.0 or has_data=True
            rsn_l = str(item.get("reason") or "").strip().lower()
            sc_cur = float(item.get("score", NEUTRAL_SCORE))
            if rsn_l in ("", "no data available", "neutral (no data)") and (
                abs(sc_cur - NEUTRAL_SCORE) > 1e-6 or bool(item.get("has_data")) or bool(item.get("populated"))
            ):
                restored = _restore_corrupted_nodata_factor(fk, sr_out)
                item["score"] = restored["score"]
                item["has_data"] = restored["has_data"]
                item["populated"] = restored["populated"]
                item["reason"] = restored["reason"]
                stats["nodata_factors_repaired"] += 1

        cleaned_audit.append(item)

    sr_out["locked_audit_23pt"] = cleaned_audit
    # Keep `audit_23pt` populated temporarily for rescoring helpers; stripped cleanly before persisting!
    sr_out["audit_23pt"] = copy.deepcopy(cleaned_audit)
    return sr_out


def _re_settle_single_model(
    race: Dict[str, Any],
    orig_model_block: Dict[str, Any],
    priced: Dict[str, Any],
    rescored_runners: List[Dict[str, Any]],
    scratched_set: Set[int],
    model_version: str,
    state: Optional[str],
    is_v12: bool,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Re-settle a single model (`v1.2` or `v1.0` shadow) with strict runner-matched pricing,
    2026 Betfair AU MBR commission (`10%` NSW/ACT, `8%` other AU, `6%` Intl), dead-heat / void
    safety, and zero-payout winner protection.
    """
    results = race.get("results") or []
    dividends = race.get("dividends") or {}
    pos_map = _finish_position_map(results)
    top4_order = [int(r["runner_number"]) for r in sorted(results, key=lambda x: int(x.get("position") or 99))[:4]]
    best_tote_win = dividends.get("best_tote_win") or {}
    final_sp_map = race.get("final_sp_by_runner") or {}
    bsp_by_runner = race.get("betfair_bsp_by_runner") or {}
    runner_by_num = {int(sr.get("runner_number") or 0): sr for sr in rescored_runners if int(sr.get("runner_number") or 0) > 0}

    orig_wa = orig_model_block.get("win_all") or {}
    orig_rn = int(orig_wa.get("runner_number") or 0) if isinstance(orig_wa, dict) else 0
    orig_won = bool(orig_wa.get("won")) if isinstance(orig_wa, dict) else False

    win_sel = priced.get("win_selection")
    win_bet: Optional[Dict[str, Any]] = None
    overlay_bet: Optional[Dict[str, Any]] = None
    win_skipped_reason: Optional[str] = None
    top_runner_won: Optional[bool] = None
    race_abandoned = str(race.get("status") or "").strip().lower() == "abandoned"
    has_official_results = bool(results)
    race_state = (state or race.get("state") or "").strip().upper() or None

    diag = {
        "flipped": False,
        "flipped_winner": False,
        "zero_payout_winner": False,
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
        exceeds_v12_max = bool(is_v12 and live_price_pre > MAX_WIN_ODDS_V1_2)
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

            # Strictly runner-matched BSP
            raw_bsp = bsp_by_runner.get(str(rn)) if isinstance(bsp_by_runner, dict) else None
            if raw_bsp is None:
                raw_bsp = sr.get("betfair_bsp")
            if raw_bsp is None and is_same_runner and isinstance(orig_wa, dict):
                raw_bsp = orig_wa.get("betfair_bsp")
            win_bsp = round(float(raw_bsp), 2) if isinstance(raw_bsp, (int, float)) and float(raw_bsp) > 1.0 else None
            diag["bsp_matched"] = win_bsp is not None

            # Strictly runner-matched Fixed SP
            closing_sp_raw = final_sp_map.get(str(rn)) if isinstance(final_sp_map, dict) else None
            closing_sp_val = float(closing_sp_raw) if isinstance(closing_sp_raw, (int, float)) and float(closing_sp_raw) > 1.0 else 0.0
            if closing_sp_val <= 1.0 and is_same_runner and isinstance(orig_wa, dict) and orig_wa.get("tote_sp_source") == "fixed_sp":
                orig_tsp = float(orig_wa.get("tote_sp") or 0.0)
                if orig_tsp > 1.0:
                    closing_sp_val = orig_tsp

            tote_div_for_rn = float(best_tote_win.get(str(rn)) or 0.0) if isinstance(best_tote_win, dict) else 0.0
            actual_odds_override = (
                orig_wa.get("actual_odds_override")
                if (is_same_runner and isinstance(orig_wa, dict))
                else None
            )

            won = (not is_void) and (finish_pos == 1)
            if is_same_runner and orig_won and won:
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
                one_pool_win_div = round(tote_div_for_rn, 2) if tote_div_for_rn > 1.0 else None
            else:
                if closing_sp_val > 1.0:
                    effective_odds = closing_sp_val
                    settlement_price_source = "fixed_sp_reassessed" if not is_same_runner else "fixed_sp"
                elif live_price_pre > 1.0:
                    effective_odds = live_price_pre
                    settlement_price_source = "live_price_reassessed" if not is_same_runner else "live_price"
                elif win_bsp and win_bsp > 1.0:
                    effective_odds = win_bsp
                    settlement_price_source = "betfair_bsp"
                else:
                    effective_odds = float(win_sel.get("opening_price") or 0.0)
                    settlement_price_source = "opening_price"
                one_pool_win_div = round(tote_div_for_rn, 2) if tote_div_for_rn > 1.0 else (
                    orig_wa.get("one_pool_win_div") if is_same_runner and isinstance(orig_wa, dict) else None
                )

            if closing_sp_val > 1.0:
                recorded_tote_sp = closing_sp_val
                tote_sp_source = "fixed_sp"
            elif tote_div_for_rn > 1.0:
                recorded_tote_sp = tote_div_for_rn
                tote_sp_source = "one_pool_win_div"
            elif is_same_runner and isinstance(orig_wa, dict) and float(orig_wa.get("tote_sp") or 0.0) > 1.0:
                recorded_tote_sp = float(orig_wa["tote_sp"])
                tote_sp_source = orig_wa.get("tote_sp_source")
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
                bsp_profit_net, bsp_comm_rate = compute_bsp_profit_net(
                    win_bsp, won=False, state=race_state, stake=UNIT_STAKE, is_void=True
                )
                tf_ret = 0.0 if top_fluc_val else None
                tf_profit = 0.0 if top_fluc_val else None
            else:
                stake = UNIT_STAKE
                ret = round(UNIT_STAKE * effective_odds, 2) if (won and effective_odds > 0) else 0.0
                profit = round(ret - UNIT_STAKE, 2)
                if won and ret <= 0.0:
                    diag["zero_payout_winner"] = True
                bsp_ret = round(UNIT_STAKE * win_bsp, 2) if (won and win_bsp) else (0.0 if win_bsp else None)
                bsp_profit = round(bsp_ret - UNIT_STAKE, 2) if bsp_ret is not None else None
                bsp_profit_net, bsp_comm_rate = compute_bsp_profit_net(
                    win_bsp, won=won, state=race_state, stake=UNIT_STAKE, is_void=False
                )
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
                "one_pool_win_div": round(float(one_pool_win_div), 2) if one_pool_win_div else None,
                "betfair_bsp": win_bsp,
                "top_fluc": top_fluc_val,
                "top_fluc_return": tf_ret,
                "top_fluc_profit": tf_profit,
                "actual_odds_override": actual_odds_override,
                "return": ret,
                "profit": profit,
                "bsp_return": bsp_ret,
                "bsp_profit": bsp_profit,
                "bsp_profit_net": bsp_profit_net,
                "bsp_commission_rate": bsp_comm_rate,
                "is_value_overlay": bool(win_sel.get("is_value_overlay")),
                "rated_price": win_sel.get("rated_price"),
                "live_price": win_sel.get("live_price"),
                "fluc_direction": (win_sel.get("market_fluc") or {}).get("direction", "Steady"),
                "fluc_pct": (win_sel.get("market_fluc") or {}).get("fluc_pct", 0.0),
            }
            if win_sel.get("is_value_overlay"):
                overlay_bet = dict(win_bet, category="win_overlay")

    # SRMs (active on v1.0, retired on v1.2)
    active_runners_count = sum(
        1
        for r in rescored_runners
        if not r.get("is_scratched") and int(r.get("runner_number") or 0) not in scratched_set
    )
    srm_settlements: List[Dict[str, Any]] = []
    for combo in priced.get("srm_combos") or []:
        leg_count = int(combo.get("leg_count") or len(combo.get("legs") or []))
        raw_harville = float(combo.get("raw_harville_odds") or combo.get("estimated_odds") or 1.0)
        haircut = float(combo.get("haircut_factor") or get_srm_haircut(leg_count))
        min_odds_gate = float(combo.get("min_odds_gate") or get_srm_min_odds(leg_count))
        est_odds = round(float(combo.get("estimated_odds") or max(1.25, raw_harville * haircut)), 2)
        field_gated = (active_runners_count > 0 and active_runners_count < MIN_SRM_FIELD_SIZE) or (
            active_runners_count > 0 and active_runners_count < MIN_SRM_TOP4_FIELD_SIZE and leg_count >= 3
        )
        if combo.get("skipped") or float(combo.get("unit_stake", UNIT_STAKE)) <= 0.0 or field_gated or est_odds < min_odds_gate:
            continue
        legs = combo.get("legs") or []
        leg_void = (
            (not legs)
            or race_abandoned
            or (not has_official_results)
            or any(int(leg["runner_number"]) in scratched_set for leg in legs)
        )
        if leg_void:
            all_won, stake, ret, profit = False, 0.0, 0.0, 0.0
        else:
            all_won = all(_srm_leg_won(pos_map.get(int(leg["runner_number"])), leg["market"]) for leg in legs)
            stake = UNIT_STAKE
            ret = round(UNIT_STAKE * est_odds, 2) if all_won else 0.0
            profit = round(ret - UNIT_STAKE, 2)
        srm_settlements.append(
            {
                "category": f"srm_{leg_count}leg",
                "leg_count": leg_count,
                "label": combo.get("label") or f"{leg_count}-Leg SRM",
                "legs": legs,
                "stake": stake,
                "won": all_won,
                "void": leg_void,
                "raw_harville_odds": round(raw_harville, 2),
                "haircut_factor": haircut,
                "settled_odds": est_odds,
                "actual_odds_override": None,
                "return": ret,
                "profit": profit,
            }
        )

    # Exotics
    exotics = priced.get("exotics") or {}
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

    # Top runner factor attribution
    weather_obj = race.get("weather") or {}
    weather_wind_valid = has_valid_weather_wind(weather_obj)
    top_runner = next((r for r in rescored_runners if not r.get("is_scratched")), None)
    factor_scores: Dict[str, Any] = {}
    factor_populated: Dict[str, bool] = {}
    if top_runner:
        for a in (top_runner.get("locked_audit_23pt") or top_runner.get("audit_23pt") or []):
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
    out = {
        "model_version": model_version,
        "top_runner_number": int(win_sel["runner_number"]) if win_sel else None,
        "top_runner_name": win_sel.get("name") if win_sel else None,
        "fluc_direction": fluc_dir,
        "win_all": win_bet,
        "win_overlay": overlay_bet,
        "win_skipped_reason": win_skipped_reason,
        "top_runner_won": top_runner_won,
        "srm": srm_settlements,
        "exacta": exotic_settlements.get("exacta"),
        "trifecta": exotic_settlements.get("trifecta"),
        "first4": exotic_settlements.get("first4"),
        "top_runner_factor_scores": factor_scores,
        "top_runner_factor_populated": factor_populated,
    }
    return out, diag


def _is_preview_out_of_sync(race: Dict[str, Any], top4_nums: List[int]) -> bool:
    """Check whether stored `race_preview` is out-of-order, omits a Top 4 horse, or names a non-Top-4 horse."""
    preview = str(race.get("race_preview") or "").strip()
    if not preview or len(top4_nums) < 4:
        return False
    mentioned = [int(m.group(1)) for m in re.finditer(r"#(\d{1,2})\b", preview)]
    if not mentioned:
        return False
    # Check non-Top-4 mentions
    top4_set = set(top4_nums)
    if any(n not in top4_set for n in mentioned):
        return True
    # Check all Top 4 present & in exact order of first appearance
    first_seen: List[int] = []
    for n in mentioned:
        if n not in first_seen:
            first_seen.append(n)
    if first_seen != top4_nums:
        return True
    return False


def _compute_metrics_bucket(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute Win %, Corporate P/L & POT, Betfair BSP Gross & Net (8%/10% MBR), ECE, Log-Loss, Brier."""
    staked = [r for r in records if r.get("staked")]
    n = len(staked)
    wins = sum(1 for r in staked if r.get("won"))
    corp_stake = sum(float(r.get("stake") or 0.0) for r in staked)
    corp_profit = sum(float(r.get("profit") or 0.0) for r in staked)
    corp_pot = round((corp_profit / corp_stake) * 100.0, 2) if corp_stake > 0 else 0.0

    bsp_rows = [r for r in staked if r.get("betfair_bsp") is not None and float(r["betfair_bsp"]) > 1.0]
    bsp_n = len(bsp_rows)
    bsp_stake = sum(float(r.get("stake") or UNIT_STAKE) for r in bsp_rows)
    bsp_gross = sum(float(r.get("bsp_profit") or 0.0) for r in bsp_rows)
    bsp_net = sum(float(r.get("bsp_profit_net") or 0.0) for r in bsp_rows)
    bsp_gross_pot = round((bsp_gross / bsp_stake) * 100.0, 2) if bsp_stake > 0 else 0.0
    bsp_net_pot = round((bsp_net / bsp_stake) * 100.0, 2) if bsp_stake > 0 else 0.0

    # Calibration metrics (ECE, Binary Log-Loss, Brier) on all picks with valid p in (0, 1)
    cal_rows = [r for r in staked if isinstance(r.get("prob"), (int, float)) and 0.0 < float(r["prob"]) < 1.0]
    ll = brier = ece = None
    if cal_rows:
        cn = len(cal_rows)
        ll_sum = 0.0
        br_sum = 0.0
        bins: Dict[int, List[Tuple[float, float]]] = defaultdict(list)
        for r in cal_rows:
            p = min(0.9999, max(0.0001, float(r["prob"])))
            y = 1.0 if r.get("won") else 0.0
            ll_sum += -(y * math.log(p) + (1.0 - y) * math.log(1.0 - p))
            br_sum += (p - y) ** 2
            b_idx = min(4, int(p * 10.0))  # 0-10%, 10-20%, 20-30%, 30-40%, 40%+
            bins[b_idx].append((p, y))
        ll = round(ll_sum / cn, 4)
        brier = round(br_sum / cn, 4)
        ece_val = 0.0
        for pts in bins.values():
            avg_p = sum(p for p, _ in pts) / len(pts)
            avg_y = sum(y for _, y in pts) / len(pts)
            ece_val += (len(pts) / cn) * abs(avg_p - avg_y)
        ece = round(ece_val * 100.0, 2)

    zero_payout_winners = sum(
        1 for r in staked if r.get("won") and float(r.get("return") or 0.0) <= 0.0
    )

    return {
        "bets": n,
        "wins": wins,
        "win_pct": round((wins / n) * 100.0, 2) if n > 0 else 0.0,
        "corp_pl": round(corp_profit, 2),
        "corp_pot_pct": corp_pot,
        "bsp_n": bsp_n,
        "bsp_gross_pl": round(bsp_gross, 2),
        "bsp_gross_pot_pct": bsp_gross_pot,
        "bsp_net_pl": round(bsp_net, 2),
        "bsp_net_pot_pct": bsp_net_pot,
        "ece_pct": ece,
        "log_loss": ll,
        "brier": brier,
        "zero_payout_winners": zero_payout_winners,
    }


def _extract_eval_rec(
    win_bet: Optional[Dict[str, Any]],
    prob: Optional[float],
    state: Optional[str],
) -> Dict[str, Any]:
    if not isinstance(win_bet, dict) or win_bet.get("void") or win_bet.get("scratched"):
        return {"staked": False}
    stake = float(win_bet.get("stake") or 0.0)
    if stake <= 0.0:
        return {"staked": False}
    won = bool(win_bet.get("won"))
    win_bsp = win_bet.get("betfair_bsp")
    bsp_net = win_bet.get("bsp_profit_net")
    if bsp_net is None and win_bsp is not None and float(win_bsp) > 1.0:
        bsp_net, _ = compute_bsp_profit_net(float(win_bsp), won=won, state=state, stake=stake, is_void=False)
    return {
        "staked": True,
        "won": won,
        "stake": stake,
        "return": float(win_bet.get("return") or 0.0),
        "profit": float(win_bet.get("profit") or 0.0),
        "betfair_bsp": float(win_bsp) if win_bsp is not None and float(win_bsp) > 1.0 else None,
        "bsp_profit": float(win_bet.get("bsp_profit") or 0.0) if win_bsp else None,
        "bsp_profit_net": float(bsp_net) if bsp_net is not None else None,
        "prob": prob,
    }


def _compute_multiclass_metrics(race_entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Full-field multiclass Log-Loss, Brier Score, and Skill vs Base Win Rate (`1 / N_active`)
    across ALL active runners on each settled race.
    """
    n_races = 0
    total_runners = 0
    ll_sum = 0.0
    ll_base_sum = 0.0
    brier_sum = 0.0
    brier_base_sum = 0.0
    eps = 1e-6
    for entry in race_entries:
        probs_map: Dict[int, float] = entry["probs"]
        winners: Set[int] = entry["winners"]
        if not probs_map or not winners:
            continue
        k = len(probs_map)
        if k < 2:
            continue
        # Ensure clean normalization across active field
        s_p = sum(max(0.0, p) for p in probs_map.values())
        if s_p <= 0:
            continue
        norm_p = {rn: max(eps, min(1.0 - eps, p / s_p)) for rn, p in probs_map.items()}
        # Multiclass winner log-loss (handles dead-heats via average across co-winners)
        w_ll = sum(-math.log(norm_p.get(w, eps)) for w in winners if w in norm_p)
        valid_w = sum(1 for w in winners if w in norm_p)
        if valid_w == 0:
            continue
        ll_sum += w_ll / valid_w
        ll_base_sum += math.log(k)

        # Full-field multiclass Brier score: sum_i (p_i - y_i)^2 (where y_i = 1/valid_w for winner(s), 0 else)
        base_p = 1.0 / k
        race_brier = 0.0
        race_brier_base = 0.0
        for rn, p in norm_p.items():
            y = (1.0 / valid_w) if rn in winners else 0.0
            race_brier += (p - y) ** 2
            race_brier_base += (base_p - y) ** 2
        brier_sum += race_brier
        brier_base_sum += race_brier_base
        n_races += 1
        total_runners += k

    if n_races == 0:
        return {
            "races": 0,
            "runners": 0,
            "multiclass_log_loss": None,
            "base_log_loss": None,
            "log_loss_skill_pct": None,
            "multiclass_brier": None,
            "base_brier": None,
            "brier_skill_pct": None,
        }
    mc_ll = ll_sum / n_races
    base_ll = ll_base_sum / n_races
    mc_brier = brier_sum / n_races
    base_brier = brier_base_sum / n_races
    return {
        "races": n_races,
        "runners": total_runners,
        "multiclass_log_loss": round(mc_ll, 4),
        "base_log_loss": round(base_ll, 4),
        "log_loss_skill_pct": round((1.0 - mc_ll / base_ll) * 100.0, 2) if base_ll > 0 else None,
        "multiclass_brier": round(mc_brier, 4),
        "base_brier": round(base_brier, 4),
        "brier_skill_pct": round((1.0 - mc_brier / base_brier) * 100.0, 2) if base_brier > 0 else None,
    }


def run_reevaluate_all_models(
    start: str = "2026-11-25",
    end: str = "2026-12-30",
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
    write_cleaned_snapshot: Optional[str] = None,
) -> Dict[str, Any]:
    """
    All-Model (`v1.2` + `v1.0`/`shadow_v1_0`) point-in-time historical re-evaluation over cleaned
    inputs with frozen weights (`factor_weights.json` & `factor_weights_v1.json`).
    Defaults strictly to `--dry-run` (0 Firestore writes).
    """
    pre_race_intel_by_key: Dict[str, Dict[str, Any]] = {}
    if snapshot_json:
        snap_data = _load_snapshot_any(snapshot_json)
        assert snap_data is not None
        meetings = snap_data.get("meetings") or snap_data.get("collections", {}).get("meetings") or []
        races = snap_data.get("races") or snap_data.get("collections", {}).get("races") or []
        settlements = snap_data.get("settlements") or snap_data.get("collections", {}).get("settlements") or []
        for intel_doc in snap_data.get("collections", {}).get("pre_race_intel") or []:
            if isinstance(intel_doc, dict) and intel_doc.get("_doc_id"):
                pre_race_intel_by_key[str(intel_doc["_doc_id"])] = intel_doc
        store = None
        if apply_mode:
            from pipeline.src.firestore_client import FirestoreStore

            store = FirestoreStore(dry_run=False)
            if not store.db:
                raise RuntimeError("FIREBASE_SERVICE_ACCOUNT is required for --apply mode.")
    else:
        meetings, races, settlements, store = load_collections(snapshot_json=None, apply_mode=apply_mode)
        if apply_mode and store and store.db:
            for snap in store.db.collection("pre_race_intel").stream():
                d = snap.to_dict() or {}
                d["_doc_id"] = snap.id
                pre_race_intel_by_key[snap.id] = d

    now_iso = datetime.now(timezone.utc).isoformat()
    v12_cfg = load_factor_weights_v1_2()
    v10_cfg = {
        **load_factor_weights_v1(),
        "pricing_mode": "legacy_72_28",
        "max_win_odds": None,
        "retire_srms": False,
        "passive_exotics": False,
    }
    # 2x2 diagnostic ablation configs (strictly read-only in-memory diagnostics — ZERO weight file edits!)
    v10_benter_cfg = {
        **load_factor_weights_v1(),
        "pricing_mode": "benter_log_pool",
        "benter_a": v12_cfg.get("benter_a", 1.03),
        "benter_b": v12_cfg.get("benter_b", 0.24),
        "benter_composite_center": v12_cfg.get("benter_composite_center", 50.0),
        "benter_composite_scale": v12_cfg.get("benter_composite_scale", 10.0),
        "max_win_odds": MAX_WIN_ODDS_V1_2,
    }
    v12_legacy_cfg = {
        **v12_cfg,
        "pricing_mode": "legacy_72_28",
        "max_win_odds": MAX_WIN_ODDS_V1_2,
    }

    meeting_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for m in meetings:
        k = (str(m.get("date") or "")[:10], str(m.get("meeting_slug") or ""))
        meeting_by_key[k] = m

    target_races = [r for r in races if in_date_range(r.get("date"), start, end)]
    race_by_id: Dict[str, Dict[str, Any]] = {
        str(r.get("race_id") or r.get("_doc_id")): r for r in target_races
    }
    sett_by_id: Dict[str, Dict[str, Any]] = {}
    quaddie_setts: List[Dict[str, Any]] = []
    for s in settlements:
        if not in_date_range(s.get("date"), start, end):
            continue
        if s.get("kind") == "quaddie" or str(s.get("_doc_id") or "").startswith("quaddie_"):
            quaddie_setts.append(s)
        else:
            sid = str(s.get("settlement_id") or s.get("race_id") or s.get("_doc_id") or "")
            if sid:
                sett_by_id[sid] = s

    # Group races by meeting for cross-horse identical-reason clone detection
    races_by_meeting: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in target_races:
        races_by_meeting[(str(r.get("date") or "")[:10], str(r.get("meeting_slug") or ""))].append(r)

    stats: Dict[str, Any] = {
        "races_total": len(target_races),
        "races_non_abandoned": 0,
        "races_abandoned_normalized": 0,
        "settlements_race_total": 0,
        "yt_scrubbed": 0,
        "yt_scrub_reasons": Counter(),
        "news_scrubbed": 0,
        "news_scrub_reasons": Counter(),
        "jcr_neutralized": 0,
        "trainer_form_relabeled": 0,
        "market_fluc_adjusted": 0,
        "injury_history_repaired": 0,
        "nodata_factors_repaired": 0,
        "pronouns_fixed": 0,
        "duplicate_audit_23pt_stripped": 0,
        "prob_drift_races_before": 0,
        "prob_drift_races_after": 0,
        "scratched_nonzero_prob_before": 0,
        "scratched_nonzero_prob_after": 0,
        "settlement_state_populated": 0,
        "settlement_bsp_net_populated": 0,
        "race_previews_total": 0,
        "race_previews_out_of_sync_after": 0,
        "race_previews_cleared": 0,
        "v12_flips_all": 0,
        "v12_flips_live": 0,
        "v10_flips_all": 0,
        "v10_flips_live": 0,
        "quaddies_updated": 0,
        "quaddies_shadow_updated": 0,
        "quaddies_shadow_skipped": 0,
        "max_race_doc_bytes_before": 0,
        "max_race_doc_bytes_after": 0,
    }

    eval_buckets: Dict[str, List[Dict[str, Any]]] = {
        "v12_all_before": [],
        "v12_all_after": [],
        "v12_live_before": [],
        "v12_live_after": [],
        "v10_all_before": [],
        "v10_all_after": [],
        "v10_all_after_15cap": [],
        "v10_live_before": [],
        "v10_live_after": [],
        "v10_live_after_15cap": [],
    }
    ablation_eval: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        k: {"all": [], "live": []}
        for k in ("v10_legacy", "v10_legacy_15cap", "v10_benter", "v12_legacy", "v12_benter")
    }
    ablation_mc: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        k: {"all": [], "live": []}
        for k in ("v10_legacy", "v10_benter", "v12_legacy", "v12_benter")
    }
    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    updated_v12_races_by_meeting: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    updated_v10_races_by_meeting: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    sample_flips_v12: List[Dict[str, Any]] = []
    sample_flips_v10: List[Dict[str, Any]] = []
    market_fluc_deltas: List[Dict[str, Any]] = []
    cleaned_races_out: List[Dict[str, Any]] = []
    cleaned_setts_out: List[Dict[str, Any]] = []

    for mkey, m_races in sorted(races_by_meeting.items()):
        m_date, m_slug = mkey
        meeting_doc = meeting_by_key.get(mkey) or {}
        meeting_state = str(meeting_doc.get("state") or "").strip().upper() or None
        meeting_clones = _detect_meeting_media_clones(m_races)

        intel_doc = pre_race_intel_by_key.get(f"{m_date}_{m_slug}") or {}
        intel_yt_text = str(intel_doc.get("youtube_transcript") or "") or None
        intel_news_text = str(intel_doc.get("news_intel") or "") or None

        for race in sorted(m_races, key=lambda x: int(x.get("race_number") or 0)):
            rid = str(race.get("race_id") or race.get("_doc_id") or "")
            if not rid:
                continue
            r_state = str(race.get("state") or meeting_state or "").strip().upper() or None
            sz_before = doc_size_bytes(race)
            stats["max_race_doc_bytes_before"] = max(stats["max_race_doc_bytes_before"], sz_before)

            is_abandoned = str(race.get("status") or "").strip().lower() == "abandoned"
            if is_abandoned:
                if race.get("model_version") != "v1.2":
                    ab_patch: Dict[str, Any] = {"model_version": "v1.2"}
                    if not race.get("original_model_version"):
                        ab_patch["original_model_version"] = str(race.get("model_version") or "v1.1")
                    ab_patch["reevaluated_at_utc"] = now_iso
                    ab_patch["reevaluation_reason"] = REEVALUATION_REASON
                    patches.append(("races", rid, ab_patch))
                    stats["races_abandoned_normalized"] += 1
                updated_v12_races_by_meeting[mkey].append(race)
                updated_v10_races_by_meeting[mkey].append(race)
                continue

            stats["races_non_abandoned"] += 1
            orig_srs = race.get("scored_runners") or []
            scratched_set: Set[int] = set()
            for rn_s in race.get("scratched_numbers") or []:
                try:
                    if int(rn_s) > 0:
                        scratched_set.add(int(rn_s))
                except (TypeError, ValueError):
                    pass
            for sr in orig_srs:
                if isinstance(sr, dict) and sr.get("is_scratched"):
                    rn_i = int(sr.get("runner_number") or 0)
                    if rn_i > 0:
                        scratched_set.add(rn_i)

            # Track BEFORE probability drift & scratched non-zero probabilities
            act_prob_before = sum(
                float((sr.get("probabilities") or {}).get("win") or 0.0)
                for sr in orig_srs
                if isinstance(sr, dict)
                and not sr.get("is_scratched")
                and int(sr.get("runner_number") or 0) not in scratched_set
            )
            if orig_srs and abs(act_prob_before - 1.0) > 0.02:
                stats["prob_drift_races_before"] += 1
            for sr in orig_srs:
                if isinstance(sr, dict) and (sr.get("is_scratched") or int(sr.get("runner_number") or 0) in scratched_set):
                    if float((sr.get("probabilities") or {}).get("win") or 0.0) > 0.0:
                        stats["scratched_nonzero_prob_before"] += 1

            # 1) Clean all runners' locked_audit_23pt identically for BOTH models
            ded_ctx = compute_race_market_deduction_context(
                [sr for sr in orig_srs if isinstance(sr, dict) and not sr.get("is_scratched") and int(sr.get("runner_number") or 0) not in scratched_set],
                race.get("scratched_runners") or [],
            )
            cleaned_runners: List[Dict[str, Any]] = []
            for sr in orig_srs:
                if not isinstance(sr, dict):
                    continue
                rn_i = int(sr.get("runner_number") or 0)
                c_sr = _clean_runner_audit(
                    sr,
                    race,
                    meeting_clones,
                    intel_yt_text,
                    intel_news_text,
                    stats,
                    ded_ctx=ded_ctx,
                    market_fluc_deltas=market_fluc_deltas,
                )
                if rn_i in scratched_set or c_sr.get("is_scratched"):
                    c_sr["is_scratched"] = True
                    c_sr["probabilities"] = {"win": 0.0, "top2": 0.0, "top3": 0.0, "top4": 0.0}
                cleaned_runners.append(c_sr)

            # 2) Re-score & Re-price v1.2 (frozen factor_weights.json, benter_log_pool)
            # CRITICAL ANTI-LOOKAHEAD RULE FOR POST-LOCK LATE SCRATCHINGS:
            # Runners present in `orig_srs` with valid pre-jump `live_win > 1.0` that were scratched AFTER
            # pre-jump lock (e.g., at the barrier: 2026-12-12 Randwick R3 #13 Isawyou, 2026-12-18 Gold Coast R8
            # #5 Swing State, 2026-12-06 Pinjarra R8 #8 Ganggajang) MUST stay in the pre-jump pricing field so
            # settlement keeps them honestly VOID/SCR instead of retroactively promoting #2 to Top Pick!
            # Display `probabilities` on scratched runners are still zeroed and active runners renormalized to 1.0.
            v12_prelock_field = [
                r
                for r in cleaned_runners
                if (not r.get("is_scratched")) or float(r.get("live_win") or 0.0) > 1.0
            ]
            v12_excluded_scr = [
                r
                for r in cleaned_runners
                if r.get("is_scratched") and float(r.get("live_win") or 0.0) <= 1.0
            ]
            v12_rescored_prelock = rescore_runners_with_weights(copy.deepcopy(v12_prelock_field), v12_cfg)
            v12_race_work = {**race, "model_version": "v1.2", "scored_runners": v12_rescored_prelock}
            v12_priced = price_and_generate_bets(v12_race_work, weights_cfg=v12_cfg)
            v12_priced_runners = v12_race_work["scored_runners"]

            # Zero scratched runners' display probabilities & renormalize active runners strictly to 1.0000
            v12_final_active = [r for r in v12_priced_runners if not r.get("is_scratched")]
            v12_final_scratched = [r for r in v12_priced_runners if r.get("is_scratched")] + v12_excluded_scr
            act_sum_v12 = sum(float((r.get("probabilities") or {}).get("win") or 0.0) for r in v12_final_active)
            if v12_final_active and act_sum_v12 > 0 and abs(act_sum_v12 - 1.0) > 1e-4:
                for r in v12_final_active:
                    if isinstance(r.get("probabilities"), dict):
                        r["probabilities"]["win"] = round(float(r["probabilities"]["win"]) / act_sum_v12, 6)
            for sc_r in v12_final_scratched:
                sc_r["probabilities"] = {"win": 0.0, "top2": 0.0, "top3": 0.0, "top4": 0.0}

            v12_final_runners = v12_final_active + v12_final_scratched
            # Verify AFTER prob drift & scratched non-zero probabilities
            act_prob_after = sum(
                float((r.get("probabilities") or {}).get("win") or 0.0)
                for r in v12_final_runners
                if not r.get("is_scratched")
            )
            if v12_final_active and abs(act_prob_after - 1.0) > 0.02:
                stats["prob_drift_races_after"] += 1
            for r in v12_final_runners:
                if r.get("is_scratched") and float((r.get("probabilities") or {}).get("win") or 0.0) > 0.0:
                    stats["scratched_nonzero_prob_after"] += 1

            # Strip duplicate `audit_23pt` on locked/settled races before persisting
            is_locked_or_settled = bool(race.get("settled") or race.get("pre_jump_locked"))
            persisted_runners: List[Dict[str, Any]] = []
            for r in v12_final_runners:
                rp = copy.deepcopy(r)
                if is_locked_or_settled and rp.get("locked_audit_23pt"):
                    rp.pop("audit_23pt", None)
                persisted_runners.append(rp)

            # Check stored race_preview sync vs new Top 4 (also clear em-dash stitched previews)
            clear_stale_preview = False
            if str(race.get("race_preview") or "").strip():
                stats["race_previews_total"] += 1
                raw_prev = str(race.get("race_preview") or "")
                new_top4 = [int(r["runner_number"]) for r in v12_final_active[:4]]
                if (
                    _is_preview_out_of_sync(race, new_top4)
                    or not GeminiBatchAnalyzer.validate_race_preview_against_top4(raw_prev, v12_final_active[:4])
                    or " — " in raw_prev
                ):
                    stats["race_previews_out_of_sync_after"] += 1
                    stats["race_previews_cleared"] += 1
                    clear_stale_preview = True

            # 3) Re-score & Re-price v1.0 (`shadow_v1_0` frozen factor_weights_v1.json, legacy_72_28)
            # Same post-lock late-scratching void preservation rule!
            v10_rescored_prelock = rescore_runners_with_weights(copy.deepcopy(v12_prelock_field), v10_cfg)
            v10_race_work = {**race, "model_version": "v1.0", "scored_runners": v10_rescored_prelock}
            v10_priced = price_and_generate_bets(v10_race_work, weights_cfg=v10_cfg)
            v10_priced_runners = v10_race_work["scored_runners"]
            v10_final_active = [r for r in v10_priced_runners if not r.get("is_scratched")]
            v10_final_scratched = [r for r in v10_priced_runners if r.get("is_scratched")] + copy.deepcopy(v12_excluded_scr)
            act_sum_v10 = sum(float((r.get("probabilities") or {}).get("win") or 0.0) for r in v10_final_active)
            if v10_final_active and act_sum_v10 > 0 and abs(act_sum_v10 - 1.0) > 1e-4:
                for r in v10_final_active:
                    if isinstance(r.get("probabilities"), dict):
                        r["probabilities"]["win"] = round(float(r["probabilities"]["win"]) / act_sum_v10, 6)
            for sc_r in v10_final_scratched:
                sc_r["probabilities"] = {"win": 0.0, "top2": 0.0, "top3": 0.0, "top4": 0.0}
            v10_final_runners = v10_final_active + v10_final_scratched

            # Track updated meeting races for Quaddie re-evaluation
            v12_race_for_q = {**race, **v12_priced, "scored_runners": persisted_runners}
            v10_race_for_q = {**race, **v10_priced, "model_version": "v1.0", "scored_runners": v10_final_runners}
            updated_v12_races_by_meeting[mkey].append(v12_race_for_q)
            updated_v10_races_by_meeting[mkey].append(v10_race_for_q)

            # Build race patch (preserving original_model_version / original_win_selection untouched!)
            orig_sett = sett_by_id.get(rid)
            orig_shadow_win = (
                (orig_sett.get("shadow_v1_0") or {}).get("win_all")
                if isinstance(orig_sett, dict) and isinstance(orig_sett.get("shadow_v1_0"), dict)
                else None
            )
            race_patch: Dict[str, Any] = {
                "model_version": "v1.2",
                "scored_runners": persisted_runners,
                "win_selection": v12_priced.get("win_selection"),
                "top_10": v12_priced.get("top_10"),
                "srm_combos": v12_priced.get("srm_combos"),
                "exotics": v12_priced.get("exotics"),
                "reevaluated_at_utc": now_iso,
                "reevaluation_reason": REEVALUATION_REASON,
            }
            if clear_stale_preview:
                race_patch["race_preview"] = None
            if not race.get("pre_audit_fix_original"):
                race_patch["pre_audit_fix_original"] = {
                    "pre_fix_v1_2_win_selection": copy.deepcopy(race.get("win_selection")),
                    "pre_fix_shadow_v1_0_win_selection": copy.deepcopy(orig_shadow_win),
                    "reevaluated_at_utc": now_iso,
                    "reevaluation_reason": REEVALUATION_REASON,
                }
            if not race.get("pre_fix_v2_original"):
                race_patch["pre_fix_v2_original"] = {
                    "pre_fix_v1_2_win_selection": copy.deepcopy(race.get("win_selection")),
                    "pre_fix_shadow_v1_0_win_selection": copy.deepcopy(orig_shadow_win),
                    "reevaluated_at_utc": now_iso,
                    "reevaluation_reason": REEVALUATION_REASON,
                }

            cand_race = {**race, **race_patch}
            sz_after = doc_size_bytes(cand_race)
            stats["max_race_doc_bytes_after"] = max(stats["max_race_doc_bytes_after"], sz_after)

            # 4) Re-settle BOTH v1.2 & shadow_v1_0 if race settlement exists
            if orig_sett is not None:
                stats["settlements_race_total"] += 1
                is_live_v12 = (
                    str(race.get("date") or "")[:10] >= "2026-12-23"
                    or str(race.get("original_model_version") or "") == "v1.2"
                )
                if not orig_sett.get("state") and r_state:
                    stats["settlement_state_populated"] += 1
                orig_wa = orig_sett.get("win_all") if isinstance(orig_sett.get("win_all"), dict) else {}
                if orig_wa.get("betfair_bsp") and orig_wa.get("bsp_profit_net") is None:
                    stats["settlement_bsp_net_populated"] += 1

                # BEFORE evaluation records
                orig_by_rn = {int(sr.get("runner_number") or 0): sr for sr in orig_srs if isinstance(sr, dict)}
                orig_v12_rn = int(orig_wa.get("runner_number") or 0) if orig_wa else 0
                orig_v12_prob = (
                    float((orig_by_rn.get(orig_v12_rn, {}).get("probabilities") or {}).get("win") or 0.0)
                    if orig_v12_rn
                    else None
                )
                rec_v12_before = _extract_eval_rec(orig_wa, orig_v12_prob, r_state)
                eval_buckets["v12_all_before"].append(rec_v12_before)
                if is_live_v12:
                    eval_buckets["v12_live_before"].append(rec_v12_before)

                orig_sh = orig_sett.get("shadow_v1_0") if isinstance(orig_sett.get("shadow_v1_0"), dict) else {}
                orig_sh_wa = orig_sh.get("win_all") if isinstance(orig_sh.get("win_all"), dict) else {}
                orig_sh_rp = float(orig_sh_wa.get("rated_price") or 0.0) if orig_sh_wa else 0.0
                orig_sh_prob = (1.0 / orig_sh_rp) if orig_sh_rp > 1.0 else None
                rec_v10_before = _extract_eval_rec(orig_sh_wa, orig_sh_prob, r_state)
                eval_buckets["v10_all_before"].append(rec_v10_before)
                if is_live_v12:
                    eval_buckets["v10_live_before"].append(rec_v10_before)

                # Re-settle v1.2
                new_v12_s, diag_v12 = _re_settle_single_model(
                    race=race,
                    orig_model_block=orig_sett,
                    priced=v12_priced,
                    rescored_runners=v12_final_runners,
                    scratched_set=scratched_set,
                    model_version="v1.2",
                    state=r_state,
                    is_v12=True,
                )
                # Re-settle v1.0 shadow
                new_v10_s, diag_v10 = _re_settle_single_model(
                    race=race,
                    orig_model_block=orig_sh,
                    priced=v10_priced,
                    rescored_runners=v10_final_runners,
                    scratched_set=scratched_set,
                    model_version="v1.0",
                    state=r_state,
                    is_v12=False,
                )

                v12_top_num = int(new_v12_s.get("top_runner_number") or 0)
                v10_top_num = int(new_v10_s.get("top_runner_number") or 0)
                new_v10_s["rank_changed"] = bool(v12_top_num and v10_top_num and v12_top_num != v10_top_num)

                if diag_v12["flipped"]:
                    stats["v12_flips_all"] += 1
                    if is_live_v12:
                        stats["v12_flips_live"] += 1
                    if len(sample_flips_v12) < 12:
                        sample_flips_v12.append(
                            {
                                "date": race.get("date"),
                                "race": f"{race.get('meeting_name')} R{race.get('race_number')}",
                                "old_pick": f"#{orig_v12_rn} {orig_wa.get('runner_name')}",
                                "new_pick": f"#{v12_top_num} {new_v12_s.get('top_runner_name')}",
                                "old_won": bool(orig_wa.get("won")),
                                "new_won": bool((new_v12_s.get("win_all") or {}).get("won")),
                            }
                        )

                if diag_v10["flipped"]:
                    stats["v10_flips_all"] += 1
                    if is_live_v12:
                        stats["v10_flips_live"] += 1
                    if len(sample_flips_v10) < 12:
                        sample_flips_v10.append(
                            {
                                "date": race.get("date"),
                                "race": f"{race.get('meeting_name')} R{race.get('race_number')}",
                                "old_pick": f"#{orig_sh_wa.get('runner_number')} {orig_sh_wa.get('runner_name')}",
                                "new_pick": f"#{v10_top_num} {new_v10_s.get('top_runner_name')}",
                                "old_won": bool(orig_sh_wa.get("won")),
                                "new_won": bool((new_v10_s.get("win_all") or {}).get("won")),
                            }
                        )

                # AFTER evaluation records
                v12_by_rn = {int(r["runner_number"]): r for r in v12_final_runners}
                new_v12_prob = (
                    float((v12_by_rn.get(v12_top_num, {}).get("probabilities") or {}).get("win") or 0.0)
                    if v12_top_num
                    else None
                )
                rec_v12_after = _extract_eval_rec(new_v12_s.get("win_all"), new_v12_prob, r_state)
                eval_buckets["v12_all_after"].append(rec_v12_after)
                if is_live_v12:
                    eval_buckets["v12_live_after"].append(rec_v12_after)

                v10_by_rn = {int(r["runner_number"]): r for r in v10_final_runners}
                new_v10_prob = (
                    float((v10_by_rn.get(v10_top_num, {}).get("probabilities") or {}).get("win") or 0.0)
                    if v10_top_num
                    else None
                )
                rec_v10_after = _extract_eval_rec(new_v10_s.get("win_all"), new_v10_prob, r_state)
                eval_buckets["v10_all_after"].append(rec_v10_after)
                if is_live_v12:
                    eval_buckets["v10_live_after"].append(rec_v10_after)

                # Build settlement patch
                s_doc_id = str(orig_sett.get("_doc_id") or orig_sett.get("settlement_id") or rid)
                sett_patch: Dict[str, Any] = {
                    "model_version": "v1.2",
                    "state": r_state,
                    "fluc_direction": new_v12_s["fluc_direction"],
                    "win_all": new_v12_s["win_all"],
                    "win_overlay": new_v12_s["win_overlay"],
                    "win_skipped_reason": new_v12_s["win_skipped_reason"],
                    "top_runner_won": new_v12_s["top_runner_won"],
                    "srm": new_v12_s["srm"],
                    "exacta": new_v12_s["exacta"],
                    "trifecta": new_v12_s["trifecta"],
                    "first4": new_v12_s["first4"],
                    "top_runner_factor_scores": new_v12_s["top_runner_factor_scores"],
                    "top_runner_factor_populated": new_v12_s["top_runner_factor_populated"],
                    "bsp_reconciled": bool(
                        new_v12_s["win_all"] and new_v12_s["win_all"].get("betfair_bsp") is not None
                    ),
                    "bsp_commission_rate": get_betfair_commission_rate(r_state),
                    "shadow_v1_0": new_v10_s,
                    "reevaluated_at_utc": now_iso,
                    "reevaluation_reason": REEVALUATION_REASON,
                }
                if not orig_sett.get("pre_audit_fix_original"):
                    sett_patch["pre_audit_fix_original"] = {
                        "pre_fix_v1_2_win_selection": copy.deepcopy(orig_wa),
                        "pre_fix_shadow_v1_0_win_selection": copy.deepcopy(orig_sh_wa),
                        "reevaluated_at_utc": now_iso,
                        "reevaluation_reason": REEVALUATION_REASON,
                    }

                # Also track v1.0 Shadow filtered strictly to $1.50-$15.00 + 2x2 diagnostic ablation (read-only!)
                v10_new_wa = new_v10_s.get("win_all") if isinstance(new_v10_s.get("win_all"), dict) else {}
                v10_live_odds = float(v10_new_wa.get("live_price") or v10_new_wa.get("settled_odds") or 0.0) if v10_new_wa else 0.0
                v10_after_rec_15 = (
                    rec_v10_after
                    if (rec_v10_after.get("staked") and 1.50 <= v10_live_odds <= MAX_WIN_ODDS_V1_2)
                    else {"staked": False}
                )
                eval_buckets["v10_all_after_15cap"].append(v10_after_rec_15)
                if is_live_v12:
                    eval_buckets["v10_live_after_15cap"].append(v10_after_rec_15)

                # Multiclass winner set for exact v1.2 ∩ v1.0 shared-race full-field scoring
                pos_map_mc = _finish_position_map(race.get("results") or [])
                winner_rns = {rn for rn, pos in pos_map_mc.items() if pos == 1 and rn not in scratched_set}
                if winner_rns and len(v12_final_active) >= 2 and len(v10_final_active) >= 2:
                    ablation_eval["v10_legacy"]["all"].append(rec_v10_after)
                    ablation_eval["v10_legacy_15cap"]["all"].append(v10_after_rec_15)
                    ablation_eval["v12_benter"]["all"].append(rec_v12_after)
                    v12_mc_entry = {
                        "probs": {int(r["runner_number"]): float((r.get("probabilities") or {}).get("win") or 0.0) for r in v12_final_active},
                        "winners": winner_rns,
                    }
                    v10_mc_entry = {
                        "probs": {int(r["runner_number"]): float((r.get("probabilities") or {}).get("win") or 0.0) for r in v10_final_active},
                        "winners": winner_rns,
                    }
                    ablation_mc["v12_benter"]["all"].append(v12_mc_entry)
                    ablation_mc["v10_legacy"]["all"].append(v10_mc_entry)
                    if is_live_v12:
                        ablation_eval["v10_legacy"]["live"].append(rec_v10_after)
                        ablation_eval["v10_legacy_15cap"]["live"].append(v10_after_rec_15)
                        ablation_eval["v12_benter"]["live"].append(rec_v12_after)
                        ablation_mc["v12_benter"]["live"].append(v12_mc_entry)
                        ablation_mc["v10_legacy"]["live"].append(v10_mc_entry)

                    # Off-diagonal cells of 2x2 ablation (v1.0 weights + benter_log_pool, v1.2 weights + legacy_72_28)
                    for ab_key, ab_cfg, ab_base_runners, ab_is_v12 in (
                        ("v10_benter", v10_benter_cfg, v10_rescored_prelock, True),
                        ("v12_legacy", v12_legacy_cfg, v12_rescored_prelock, True),
                    ):
                        ab_work = {**race, "model_version": ab_key, "scored_runners": copy.deepcopy(ab_base_runners)}
                        ab_priced = price_and_generate_bets(ab_work, weights_cfg=ab_cfg)
                        ab_act = [r for r in ab_work["scored_runners"] if not r.get("is_scratched")]
                        ab_sum = sum(float((r.get("probabilities") or {}).get("win") or 0.0) for r in ab_act)
                        ab_probs = {
                            int(r["runner_number"]): (float((r.get("probabilities") or {}).get("win") or 0.0) / ab_sum if ab_sum > 0 else 0.0)
                            for r in ab_act
                        }
                        ab_settled, _ = _re_settle_single_model(
                            race=race,
                            orig_model_block=orig_sett,
                            priced=ab_priced,
                            rescored_runners=ab_act,
                            scratched_set=scratched_set,
                            model_version=ab_key,
                            state=r_state,
                            is_v12=ab_is_v12,
                        )
                        ab_wa = ab_settled.get("win_all") if isinstance(ab_settled.get("win_all"), dict) else {}
                        ab_rn = int(ab_wa.get("runner_number") or 0) if ab_wa else 0
                        ab_rec = _extract_eval_rec(ab_wa, ab_probs.get(ab_rn), r_state)
                        ablation_eval[ab_key]["all"].append(ab_rec)
                        ablation_mc[ab_key]["all"].append({"probs": ab_probs, "winners": winner_rns})
                        if is_live_v12:
                            ablation_eval[ab_key]["live"].append(ab_rec)
                            ablation_mc[ab_key]["live"].append({"probs": ab_probs, "winners": winner_rns})

                # Mirror updated settlement summary on race doc too
                race_patch["settlement"] = {
                    **(race.get("settlement") or {}),
                    "model_version": "v1.2",
                    "state": r_state,
                    "win_all": new_v12_s["win_all"],
                    "win_overlay": new_v12_s["win_overlay"],
                    "win_skipped_reason": new_v12_s["win_skipped_reason"],
                    "top_runner_won": new_v12_s["top_runner_won"],
                    "bsp_commission_rate": get_betfair_commission_rate(r_state),
                    "shadow_v1_0": new_v10_s,
                }
                patches.append(("settlements", s_doc_id, sett_patch))
                if write_cleaned_snapshot:
                    cleaned_setts_out.append({**orig_sett, **sett_patch})

            patches.append(("races", rid, race_patch))
            if write_cleaned_snapshot:
                cleaned_races_out.append({**race, **race_patch})

    # 5) Re-evaluate Quaddies (safely update shadow_v1_0 on the 70 quaddies that have it; skip 49 without cleanly)
    for qs in quaddie_setts:
        q_doc_id = str(qs.get("_doc_id") or qs.get("settlement_id") or "")
        q_date = str(qs.get("date") or "")[:10]
        q_slug = str(qs.get("meeting_slug") or "")
        mkey = (q_date, q_slug)
        meeting_doc = meeting_by_key.get(mkey) or {}
        q_state = str(qs.get("state") or meeting_doc.get("state") or "").strip().upper() or None
        q_patch: Dict[str, Any] = {}
        if not qs.get("state") and q_state:
            q_patch["state"] = q_state
            stats["settlement_state_populated"] += 1

        if isinstance(qs.get("shadow_v1_0"), dict) and qs["shadow_v1_0"]:
            sh_races = updated_v10_races_by_meeting.get(mkey) or []
            if sh_races and meeting_doc:
                shadow_ticket = build_meeting_quaddie(meeting_doc, sh_races)
                if shadow_ticket and len(shadow_ticket.get("legs") or []) == 4:
                    s_by_id = {str(sr.get("race_id")): sr for sr in sh_races if sr.get("race_id")}
                    meeting_ab = str(meeting_doc.get("status") or "").strip().lower() == "abandoned"
                    sh_q_settled = _settle_quaddie_ticket(shadow_ticket, s_by_id, meeting_abandoned=meeting_ab)
                    if sh_q_settled is not None:
                        q_patch["shadow_v1_0"] = {"model_version": "v1.0", "quaddie": sh_q_settled}
                        stats["quaddies_shadow_updated"] += 1
        else:
            stats["quaddies_shadow_skipped"] += 1

        if q_patch and q_doc_id:
            q_patch["reevaluated_at_utc"] = now_iso
            q_patch["reevaluation_reason"] = REEVALUATION_REASON
            patches.append(("settlements", q_doc_id, q_patch))
            stats["quaddies_updated"] += 1

    # 6) Commit ONLY when apply_mode=True (chunks <= 40 ops AND <= 2.5 MiB via _common.commit_patches)
    written = commit_patches(store, patches) if apply_mode else 0

    if write_cleaned_snapshot:
        out_p = Path(os.path.expanduser(write_cleaned_snapshot)).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        snap_payload = {
            "exported_at_utc": now_iso,
            "mode": "dry_run_cleaned_preview",
            "collections": {
                "meetings": meetings,
                "races": cleaned_races_out,
                "settlements": cleaned_setts_out,
            },
        }
        raw_b = json.dumps(snap_payload, separators=(",", ":"), default=str).encode("utf-8")
        if str(out_p).endswith(".gz"):
            with gzip.open(out_p, "wb", compresslevel=6) as gz:
                gz.write(raw_b)
        else:
            out_p.write_bytes(raw_b)

    metrics = {k: _compute_metrics_bucket(v) for k, v in eval_buckets.items()}
    zero_payout_total = sum(
        m["zero_payout_winners"]
        for k, m in metrics.items()
        if k.endswith("_after")
    )

    ablation_2x2 = {}
    for split in ("all", "live"):
        ablation_2x2[split] = {
            "v10_weights_legacy_72_28_uncapped": {
                **_compute_metrics_bucket(ablation_eval["v10_legacy"][split]),
                **_compute_multiclass_metrics(ablation_mc["v10_legacy"][split]),
            },
            "v10_weights_legacy_72_28_15cap": {
                **_compute_metrics_bucket(ablation_eval["v10_legacy_15cap"][split]),
                **_compute_multiclass_metrics(ablation_mc["v10_legacy"][split]),
            },
            "v10_weights_benter_log_pool": {
                **_compute_metrics_bucket(ablation_eval["v10_benter"][split]),
                **_compute_multiclass_metrics(ablation_mc["v10_benter"][split]),
            },
            "v12_weights_legacy_72_28": {
                **_compute_metrics_bucket(ablation_eval["v12_legacy"][split]),
                **_compute_multiclass_metrics(ablation_mc["v12_legacy"][split]),
            },
            "v12_weights_benter_log_pool": {
                **_compute_metrics_bucket(ablation_eval["v12_benter"][split]),
                **_compute_multiclass_metrics(ablation_mc["v12_benter"][split]),
            },
        }

    market_fluc_deltas.sort(key=lambda x: abs(float(x.get("delta") or 0.0)), reverse=True)

    return {
        "mode": "APPLY" if apply_mode else "DRY_RUN",
        "date_range": f"{start}..{end}",
        "eval_scoring_definition": "metrics_before_after log_loss/brier are binary #1-pick scores; ablation_2x2 includes full-field multiclass_log_loss & multiclass_brier + skill vs base win rate on exact shared v1.2 ∩ v1.0 race intersection.",
        "patches_prepared": len(patches),
        "patches_written": written,
        "cleaning_stats": {
            **stats,
            "yt_scrub_reasons": dict(stats["yt_scrub_reasons"]),
            "news_scrub_reasons": dict(stats["news_scrub_reasons"]),
            "max_race_doc_kb_before": round(stats["max_race_doc_bytes_before"] / 1024.0, 1),
            "max_race_doc_kb_after": round(stats["max_race_doc_bytes_after"] / 1024.0, 1),
        },
        "zero_payout_winners_after": zero_payout_total,
        "metrics_before_after": metrics,
        "ablation_2x2": ablation_2x2,
        "top_15_market_fluc_changes": market_fluc_deltas[:15],
        "sample_flips_v12": sample_flips_v12,
        "sample_flips_v10": sample_flips_v10,
    }


def main() -> None:
    p = argparse.ArgumentParser(
        description="All-Model (v1.2 + v1.0 shadow_v1_0) historical re-evaluation over cleaned point-in-time inputs."
    )
    p.add_argument("--start", default="2026-11-25")
    p.add_argument("--end", default="2026-12-30")
    p.add_argument("--snapshot-json", default=None, help="Optional local .json or .json.gz backup snapshot.")
    p.add_argument(
        "--write-cleaned-snapshot",
        default=None,
        help="Optional local .json.gz path to dump the dry-run cleaned snapshot for offline invariant auditing (0 Firestore writes).",
    )
    p.add_argument("--dry-run", action="store_true", help="Preview full diff table with 0 Firestore writes (default).")
    p.add_argument("--apply", action="store_true", help="Commit patches to Firestore (<=40 ops / <=2.5 MiB batches).")
    args = p.parse_args()

    apply_mode = bool(args.apply) and not bool(args.dry_run)
    res = run_reevaluate_all_models(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
        write_cleaned_snapshot=args.write_cleaned_snapshot,
    )
    print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
