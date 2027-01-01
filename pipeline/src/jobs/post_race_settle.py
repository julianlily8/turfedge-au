from __future__ import annotations

import argparse
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from pipeline.src.engine.scorer_23pt import (
    apply_progressive_meeting_bias,
    compute_meeting_bias,
    extract_pre_jump_top_fluc,
)
from pipeline.src.engine.settlement import (
    ABANDONED_STATUSES,
    is_abandoned_status,
    settle_meeting_multis,
    settle_meeting_quaddie,
    settle_race,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.jobs.pre_jump_analyze import parse_utc_timestamp
from pipeline.src.sources.betfair_bsp import BetfairBspSource, normalize_horse_name
from pipeline.src.sources.ladbrokes import LadbrokesSource
from pipeline.src.sources.weather import has_valid_weather_wind

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("post_race_settle")

SYDNEY_TZ = ZoneInfo("Australia/Sydney")


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def compute_final_sp_coverage(races: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute purely in-memory SP / Top-Fluc / BSP coverage metrics across settled, non-abandoned
    race docs (0 Firestore reads/writes). Used for per-date settlement telemetry and global audit.
    """
    settled_races = 0
    races_with_final_sp = 0
    races_missing_final_sp = 0
    winner_sp_present = 0
    winner_sp_missing = 0
    top_fluc_present = 0
    bsp_present = 0
    tote_sp_fixed_source = 0
    tote_sp_one_pool_fallback = 0
    missing_final_sp_race_ids: List[str] = []

    for r in races or []:
        if not isinstance(r, dict):
            continue
        st = str(r.get("status") or "").strip().lower()
        if is_abandoned_status(st):
            continue
        if not (bool(r.get("settled")) or st == "settled"):
            continue

        settled_races += 1
        raw_fsp = r.get("final_sp_by_runner")
        valid_fsp: Dict[str, float] = {}
        if isinstance(raw_fsp, dict):
            for k, v in raw_fsp.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if fv > 1.0:
                    valid_fsp[str(k)] = fv

        if valid_fsp:
            races_with_final_sp += 1
        else:
            races_missing_final_sp += 1
            if len(missing_final_sp_race_ids) < 10 and r.get("race_id"):
                missing_final_sp_race_ids.append(str(r["race_id"]))

        # Check winner SP coverage (handles dead heats by requiring all position==1 winners)
        results = [res for res in (r.get("results") or []) if isinstance(res, dict)]
        winner_nums = [
            str(_safe_int(res.get("runner_number"), 0))
            for res in results
            if _safe_int(res.get("position"), 0) == 1 and _safe_int(res.get("runner_number"), 0) > 0
        ]
        if not winner_nums and results and _safe_int(results[0].get("runner_number"), 0) > 0:
            winner_nums = [str(_safe_int(results[0].get("runner_number"), 0))]
        if winner_nums:
            if all(wn in valid_fsp for wn in winner_nums):
                winner_sp_present += 1
            else:
                winner_sp_missing += 1

        settlement = r.get("settlement") if isinstance(r.get("settlement"), dict) else {}
        win_all = settlement.get("win_all") if isinstance(settlement.get("win_all"), dict) else {}
        try:
            tf_val = float(win_all.get("top_fluc") or 0.0)
        except (TypeError, ValueError):
            tf_val = 0.0
        if tf_val > 1.0:
            top_fluc_present += 1

        try:
            bsp_val = float(win_all.get("betfair_bsp") or 0.0)
        except (TypeError, ValueError):
            bsp_val = 0.0
        bsp_map = r.get("betfair_bsp_by_runner") if isinstance(r.get("betfair_bsp_by_runner"), dict) else {}
        has_map_bsp = False
        for bv in bsp_map.values():
            try:
                if float(bv or 0.0) > 1.0:
                    has_map_bsp = True
                    break
            except (TypeError, ValueError):
                continue
        if bsp_val > 1.0 or has_map_bsp:
            bsp_present += 1

        sp_src = win_all.get("tote_sp_source")
        if sp_src == "fixed_sp":
            tote_sp_fixed_source += 1
        elif sp_src == "one_pool_win_div":
            tote_sp_one_pool_fallback += 1

    return {
        "settled_races": settled_races,
        "races_with_final_sp": races_with_final_sp,
        "races_missing_final_sp": races_missing_final_sp,
        "winner_sp_present": winner_sp_present,
        "winner_sp_missing": winner_sp_missing,
        "top_fluc_present": top_fluc_present,
        "bsp_present": bsp_present,
        "tote_sp_fixed_source": tote_sp_fixed_source,
        "tote_sp_one_pool_fallback": tote_sp_one_pool_fallback,
        "missing_final_sp_race_ids": missing_final_sp_race_ids,
    }


def _race_has_jumped(advertised_start: str, now_utc: datetime) -> bool:
    if not advertised_start:
        return True
    dt = parse_utc_timestamp(advertised_start)
    if dt is None:
        return True
    return now_utc >= (dt + timedelta(minutes=3))


def renormalize_late_scratched_probabilities(
    scored_runners: List[Dict[str, Any]],
    scratched_numbers: set,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    When late scratchings arrive after pre-jump lock, zero `probabilities` on scratched runners
    and renormalize remaining active runners' `probabilities.win` to sum cleanly to 1.0.
    Does NOT mutate `win_selection` so void settlement remains 100% honest.
    """
    if not scored_runners or not scratched_numbers:
        return scored_runners, False

    needs_renorm = False
    for sr in scored_runners:
        rn = int(sr.get("runner_number") or 0)
        if rn in scratched_numbers:
            pw = float((sr.get("probabilities") or {}).get("win") or 0.0)
            if not sr.get("is_scratched") or pw > 0.0:
                needs_renorm = True
                break
    if not needs_renorm:
        return scored_runners, False

    active_sum = sum(
        float((sr.get("probabilities") or {}).get("win") or 0.0)
        for sr in scored_runners
        if int(sr.get("runner_number") or 0) not in scratched_numbers and not sr.get("is_scratched")
    )

    updated: List[Dict[str, Any]] = []
    for sr in scored_runners:
        clone = dict(sr)
        if not clone.get("pre_jump_probabilities") and isinstance(sr.get("probabilities"), dict):
            clone["pre_jump_probabilities"] = dict(sr["probabilities"])
        rn = int(clone.get("runner_number") or 0)
        if rn in scratched_numbers or clone.get("is_scratched"):
            clone["is_scratched"] = True
            clone["probabilities"] = {"win": 0.0, "top2": 0.0, "top3": 0.0, "top4": 0.0, "top10": 0.0}
        elif active_sum > 0.0:
            probs = dict(clone.get("probabilities") or {})
            old_w = float(probs.get("win") or 0.0)
            probs["win"] = round(old_w / active_sum, 4)
            clone["probabilities"] = probs
        updated.append(clone)
    return updated, True


def _merge_post_lock_scratched_runners(
    existing_scratched: Optional[List[Dict[str, Any]]],
    fresh_scratched: Optional[List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Merge existing pre-jump `scratched_runners[]` with post-race Ladbrokes `scratched_runners[]`,
    preserving deduction fields and appending genuine post-lock scratchings."""
    by_num: Dict[int, Dict[str, Any]] = {}
    for item in existing_scratched or []:
        if not isinstance(item, dict):
            continue
        rn = int(item.get("runner_number") or 0)
        if rn > 0:
            by_num[rn] = dict(item)
    for item in fresh_scratched or []:
        if not isinstance(item, dict):
            continue
        rn = int(item.get("runner_number") or 0)
        if rn <= 0:
            continue
        prev = by_num.get(rn)
        if prev is None:
            by_num[rn] = dict(item)
        else:
            merged = dict(prev)
            for k, v in item.items():
                if v not in (None, "", []) and (
                    merged.get(k) in (None, "", [])
                    or (k == "deduction_status" and merged.get(k) == "unknown" and v != "unknown")
                    or (
                        k in ("deduction_win_cents", "deduction_place_cents")
                        and float(merged.get(k) or 0) == 0
                        and float(v or 0) > 0
                    )
                ):
                    merged[k] = v
            by_num[rn] = merged
    return [by_num[k] for k in sorted(by_num)]


def _has_missing_exotic_dividend(settlement: Optional[Dict[str, Any]]) -> bool:
    """Return True if any winning exotic bet (Quinella/Exacta/Trifecta/First4) has a missing or $0 dividend/return."""
    if not isinstance(settlement, dict):
        return False
    for key in ("quinella", "exacta", "trifecta", "first4"):
        bet = settlement.get(key)
        if isinstance(bet, dict) and bet.get("won"):
            div = bet.get("dividend")
            ret = bet.get("return") or 0.0
            if not div or float(div) <= 0.0 or float(ret) <= 0.0:
                return True
    return False


def _count_active_runners(race: Dict[str, Any]) -> int:
    scr = {int(x) for x in (race.get("scratched_numbers") or []) if str(x).isdigit() and int(x) > 0}
    cnt = 0
    for sr in race.get("scored_runners") or []:
        if not isinstance(sr, dict):
            continue
        rn = int(sr.get("runner_number") or 0)
        if not sr.get("is_scratched") and rn not in scr:
            cnt += 1
    return cnt


def _needs_full_field_tail_refresh(race: Dict[str, Any], now_utc: datetime) -> bool:
    """
    Bounded 2-hour full-field tail refresh (max 2 attempts):
    Triggers when a settled race stored fewer finishers than active runners (e.g. initial Top-4
    only like Pinjarra R3 or 5-row DH like Gosford R7) so 5th..Nth placings populate once published.
    """
    if not _settled_within_hours(race, now_utc, hours=2.0):
        return False
    attempts = int(race.get("full_field_refresh_attempts") or 0)
    if attempts >= 2:
        return False
    results = race.get("results") or []
    active_cnt = _count_active_runners(race)
    return active_cnt > 4 and 0 < len(results) < active_cnt


def _needs_protest_recheck(race: Dict[str, Any], now_utc: datetime) -> bool:
    """Bounded 2-hour re-check when a race has an active/unresolved protest lodged."""
    if not race.get("protest_lodged"):
        return False
    if race.get("protest_upheld"):
        return False
    return _settled_within_hours(race, now_utc, hours=2.0)


def _needs_position_or_false_void_repair(race: Dict[str, Any], settlement: Optional[Dict[str, Any]]) -> bool:
    """
    Return True if a settled race should be refreshed from Ladbrokes within 48h because:
      1) A non-scratched win_all bet was previously falsely marked void, OR
      2) Only Top-4 results were stored initially (len(results) <= 4) and win_all still has finish_position=None
         so full 5th+ official placings can be populated once published.
    """
    if not isinstance(settlement, dict):
        return False
    wa = settlement.get("win_all")
    if isinstance(wa, dict) and not wa.get("scratched"):
        if wa.get("void"):
            return True
        if wa.get("finish_position") is None and len(race.get("results") or []) <= 4:
            return True
    return False


def _needs_tote_sp_backfill(settlement: Optional[Dict[str, Any]]) -> bool:
    """Return True if a non-void settled race is missing official Fixed SP (or fell back to one_pool_win_div)."""
    if not isinstance(settlement, dict):
        return False
    wa = settlement.get("win_all")
    if isinstance(wa, dict) and not wa.get("void") and not wa.get("scratched") and not wa.get("skipped"):
        sp = wa.get("tote_sp")
        if sp is None or float(sp or 0.0) <= 1.0 or wa.get("tote_sp_source") == "one_pool_win_div":
            return True
    sh_wa = (settlement.get("shadow_v1_0") or {}).get("win_all")
    if isinstance(sh_wa, dict) and not sh_wa.get("void") and not sh_wa.get("scratched") and not sh_wa.get("skipped"):
        sh_sp = sh_wa.get("tote_sp")
        if sh_sp is None or float(sh_sp or 0.0) <= 1.0 or sh_wa.get("tote_sp_source") == "one_pool_win_div":
            return True
    return False


def _settled_within_hours(race: Dict[str, Any], now_utc: datetime, hours: float = 48.0) -> bool:
    """Return True if a settled race was settled (or jumped) within the last `hours` hours."""
    ts = race.get("settled_at") or (race.get("settlement") or {}).get("settled_at") or race.get("advertised_start") or ""
    dt = parse_utc_timestamp(ts)
    if dt is None:
        return True
    age_hours = (now_utc - dt).total_seconds() / 3600.0
    return age_hours <= hours


def _merge_existing_bsp_lookup(
    race: Dict[str, Any],
    existing_settlement: Optional[Dict[str, Any]],
    fresh_bsp_lookup: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """
    Preserve already-populated valid Betfair BSP values on previously synced races when a
    subsequent post-race settlement run is CDN 403-blocked (`fresh_bsp_lookup == {}`),
    while allowing non-empty fresh fetches to update/populate BSP cleanly.
    """
    merged: Dict[str, Dict[str, Any]] = {}
    win_by_rn = race.get("betfair_bsp_by_runner") or {}
    place_by_rn = race.get("betfair_place_bsp_by_runner") or {}
    if isinstance(win_by_rn, dict) and win_by_rn:
        for sr in race.get("scored_runners") or []:
            rn = str(sr.get("runner_number") or "")
            norm = normalize_horse_name(sr.get("name") or "")
            if not rn or not norm:
                continue
            raw_win = win_by_rn.get(rn)
            if raw_win is not None and float(raw_win or 0.0) > 1.0:
                raw_pl = place_by_rn.get(rn) if isinstance(place_by_rn, dict) else None
                merged[norm] = {
                    "win_bsp": round(float(raw_win), 2),
                    "place_bsp": round(float(raw_pl), 2) if (raw_pl is not None and float(raw_pl or 0.0) > 1.0) else None,
                }

    if isinstance(existing_settlement, dict):
        candidates = [
            existing_settlement.get("win_all"),
            existing_settlement.get("win_overlay"),
            (existing_settlement.get("shadow_v1_0") or {}).get("win_all"),
            (existing_settlement.get("shadow_v1_0") or {}).get("win_overlay"),
        ]
        for bet in candidates:
            if not isinstance(bet, dict):
                continue
            raw_bsp = bet.get("betfair_bsp")
            norm = normalize_horse_name(bet.get("runner_name") or "")
            if norm and raw_bsp is not None and float(raw_bsp or 0.0) > 1.0 and norm not in merged:
                merged[norm] = {"win_bsp": round(float(raw_bsp), 2), "place_bsp": None}

    if fresh_bsp_lookup:
        for norm, fresh_entry in fresh_bsp_lookup.items():
            if not isinstance(fresh_entry, dict):
                continue
            prev = merged.get(norm)
            if isinstance(prev, dict):
                combined = dict(prev)
                for k, v in fresh_entry.items():
                    if v is not None:
                        combined[k] = v
                merged[norm] = combined
            else:
                merged[norm] = dict(fresh_entry)
    return merged


def run_settlement_for_date(
    date_str: str,
    store: FirestoreStore,
    http: PoliteHttpClient,
    betfair: Optional[BetfairBspSource] = None,
) -> Dict[str, Any]:
    races = store.query_by_field("races", "date", date_str)
    if not races:
        logger.info("No races found for settlement on %s.", date_str)
        return {
            "date": date_str,
            "settled_updates": 0,
            "progressive_bias_updates": 0,
            "backfilled_results": 0,
            "cleaned_baseline": 0,
            "bsp_cdn_blocked": bool(getattr(betfair, "cdn_blocked", False)),
            "bsp_skipped_after_403": int(getattr(betfair, "skipped_after_403", 0)),
            "sp_coverage": compute_final_sp_coverage([]),
            "updated_races": [],
            "updated_settlements": [],
        }

    now_utc = datetime.now(timezone.utc)
    ladbrokes = LadbrokesSource(http)
    betfair = betfair if betfair is not None else BetfairBspSource(http)

    # Fetch Betfair daily BSP CSV once per date — short-circuits across dates on first CDN 403/challenge
    # so BSP network blocks never fail, stall, or spam race settlement.
    try:
        bsp_lookup = betfair.fetch_daily_bsp(date_str)
    except Exception as exc:
        logger.warning("Betfair BSP fetch skipped for %s (non-fatal): %s", date_str, exc)
        bsp_lookup = {}

    by_meeting: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    written_settlements: List[Dict[str, Any]] = []
    settled_updates = 0
    cleaned_baseline = 0
    backfilled_results = 0

    for race in races:
        slug = race.get("meeting_slug") or "unknown"
        status_lower = (race.get("status") or "").lower()
        already_settled = bool(race.get("settled")) or (status_lower == "settled")
        existing_settlement = race.get("settlement") or {}

        # Settle any race that completed pre-jump analysis OR morning Gemini baseline analysis
        # so GitHub cron jitter never skips a race or breaks a meeting's Quaddie.
        if not (race.get("pre_jump_analyzed") or race.get("baseline_analyzed")):
            if already_settled:
                store.delete_doc("settlements", race["race_id"])
                store.set_doc(
                    "races",
                    race["race_id"],
                    {"settled": False, "settlement": None, "updated_at": now_utc.isoformat()},
                    merge=True,
                )
                cleaned_baseline += 1

            # Backfill Official Result Top 4 strip & Final status on Tab 1 for historical
            # non-analyzed races WITHOUT creating a Tab 2 POT% settlement record.
            has_results = bool(race.get("results"))
            if (not has_results or status_lower not in ("final", "closed", *ABANDONED_STATUSES)) and _race_has_jumped(
                race.get("advertised_start") or "", now_utc
            ):
                try:
                    ev = ladbrokes.fetch_race_event(race["race_id"])
                    ev_results = ev.get("results") or []
                    ev_status = (ev.get("status") or "").strip()
                    if ev_results or ev_status.lower() in ("final", "closed", *ABANDONED_STATUSES):
                        update_hist = {
                            "status": "Final" if ev_results else (ev_status or "Final"),
                            "results": ev_results,
                            "dividends": ev.get("dividends") or {},
                            "settled": False,
                            "updated_at": now_utc.isoformat(),
                        }
                        store.set_doc("races", race["race_id"], update_hist, merge=True)
                        race = {**race, **update_hist}
                        backfilled_results += 1
                except Exception as exc:
                    logger.warning("Could not backfill historical results for %s: %s", race["race_id"], exc)

            by_meeting[slug].append(race)
            continue

        within_48h = _settled_within_hours(race, now_utc, hours=48.0)
        bsp_reconciled = bool(existing_settlement.get("bsp_reconciled"))
        missing_exotic_div = _has_missing_exotic_dividend(existing_settlement)
        needs_pos_repair = _needs_position_or_false_void_repair(race, existing_settlement)
        needs_full_field_tail = already_settled and _needs_full_field_tail_refresh(race, now_utc)
        needs_protest_check = already_settled and _needs_protest_recheck(race, now_utc)
        needs_sp_backfill = already_settled and within_48h and _needs_tote_sp_backfill(existing_settlement)
        existing_fsp = race.get("final_sp_by_runner") or {}
        wa_rn = str((existing_settlement.get("win_all") or {}).get("runner_number") or "")
        sh_rn = str(((existing_settlement.get("shadow_v1_0") or {}).get("win_all") or {}).get("runner_number") or "")
        has_stored_sp_for_catchup = bool(
            (not wa_rn or float(existing_fsp.get(wa_rn) or 0.0) > 1.0)
            and (not sh_rn or float(existing_fsp.get(sh_rn) or 0.0) > 1.0)
        )

        # Re-process if:
        # 1) Not settled yet (and not already marked Abandoned) and either recovered post-jump or past jump time, OR
        # 2) Settled within the past 48h and missing an exotic dividend / needs false-void or full-position refresh / missing late tote_sp, OR
        # 3) Settled within 2h and needs bounded full-field tail refresh (len(results) < active_runners) or protest resolution re-check, OR
        # 4) Settled within the past 48h and Betfair BSP CSV is now available.
        needs_fetch = (
            (
                not already_settled
                and not is_abandoned_status(status_lower)
                and (
                    bool(race.get("recovered_post_jump"))
                    or _race_has_jumped(race.get("advertised_start") or "", now_utc)
                )
            )
            or (within_48h and (missing_exotic_div or needs_pos_repair))
            or needs_full_field_tail
            or needs_protest_check
            or (needs_sp_backfill and not has_stored_sp_for_catchup)
        )
        needs_bsp_enrich = (already_settled and within_48h and not bsp_reconciled and bool(bsp_lookup))
        needs_sp_local_enrich = needs_sp_backfill and has_stored_sp_for_catchup

        if not needs_fetch and not needs_bsp_enrich and not needs_sp_local_enrich:
            by_meeting[slug].append(race)
            continue

        results = race.get("results") or []
        dividends = race.get("dividends") or {}
        status = race.get("status") or "Open"
        scratched_numbers = {
            int(r.get("runner_number") or 0)
            for r in (race.get("scored_runners") or [])
            if r.get("is_scratched")
        }
        for srn in race.get("scratched_numbers") or []:
            if int(srn or 0) > 0:
                scratched_numbers.add(int(srn))

        post_race_runners_by_num: Dict[int, Dict[str, Any]] = {}
        final_sp_by_runner: Dict[str, float] = dict(race.get("final_sp_by_runner") or {})
        final_place_sp_by_runner: Dict[str, float] = dict(race.get("final_place_sp_by_runner") or {})
        official_substitute = race.get("official_substitute")
        final_track_condition = race.get("final_track_condition")
        positions_paid = race.get("positions_paid")
        fresh_scratched_runners: List[Dict[str, Any]] = []
        protest_lodged = bool(race.get("protest_lodged"))
        protest_upheld = bool(race.get("protest_upheld"))
        protest_summary = str(race.get("protest_summary") or "")
        relegated_numbers = list(race.get("relegated_numbers") or [])
        promoted_numbers = list(race.get("promoted_numbers") or [])
        if needs_fetch:
            try:
                ev = ladbrokes.fetch_race_event(race["race_id"])
                results = ev.get("results") or []
                dividends = ev.get("dividends") or {}
                status = ev.get("status") or status
                if ev.get("positions_paid") is not None and int(ev.get("positions_paid") or 0) > 0:
                    positions_paid = int(ev["positions_paid"])
                fresh_scratched_runners = list(ev.get("scratched_runners") or [])
                protest_lodged = bool(ev.get("protest_lodged"))
                protest_upheld = bool(ev.get("protest_upheld"))
                if ev.get("protest_summary"):
                    protest_summary = str(ev["protest_summary"]).strip()
                if ev.get("relegated_numbers"):
                    relegated_numbers = list(ev["relegated_numbers"])
                if ev.get("promoted_numbers"):
                    promoted_numbers = list(ev["promoted_numbers"])
                if ev.get("track_condition"):
                    final_track_condition = str(ev["track_condition"]).strip()
                if ev.get("official_substitute"):
                    official_substitute = ev["official_substitute"]
                for lr in ev.get("runners") or []:
                    lr_num = int(lr.get("runner_number") or 0)
                    if lr_num > 0:
                        post_race_runners_by_num[lr_num] = lr
                    if lr.get("is_scratched"):
                        scratched_numbers.add(lr_num)
                    elif lr_num > 0:
                        flucs = [float(x) for x in (lr.get("flucs") or []) if x is not None and float(x) > 1.0]
                        sp_val = float(lr.get("live_win") or 0.0)
                        if sp_val <= 1.0 and flucs:
                            sp_val = flucs[-1]
                        if sp_val > 1.0:
                            final_sp_by_runner[str(lr_num)] = round(sp_val, 2)
                        psp_val = float(lr.get("live_place") or 0.0)
                        if psp_val > 1.0:
                            final_place_sp_by_runner[str(lr_num)] = round(psp_val, 2)
            except Exception as exc:
                logger.error("Failed fetching post-race results for %s: %s", race["race_id"], exc)
                by_meeting[slug].append(race)
                continue

        if is_abandoned_status(status) and not results:
            has_multi_leg_div = bool(
                dividends
                and any(float(dividends.get(k) or 0.0) > 0.0 for k in ("quaddie", "early_quaddie", "running_double"))
            )
            if not is_abandoned_status(status_lower) or has_multi_leg_div:
                aband_update: Dict[str, Any] = {
                    "status": "Abandoned",
                    "settled": False,
                    "updated_at": now_utc.isoformat(),
                }
                if dividends:
                    aband_update["dividends"] = dividends
                store.set_doc("races", race["race_id"], aband_update, merge=True)
                race = {**race, **aband_update}
            by_meeting[slug].append(race)
            continue

        # Protest safety gate: require official Final / Paying / Settled status (never settle on Interim or Closed
        # while a protest may still be lodged/unresolved).
        if not results or status.lower() not in ("final", "paying", "settled"):
            if protest_lodged and not already_settled:
                store.set_doc(
                    "races",
                    race["race_id"],
                    {
                        "protest_lodged": True,
                        "protest_summary": protest_summary,
                        "updated_at": now_utc.isoformat(),
                    },
                    merge=True,
                )
            by_meeting[slug].append(race)
            continue

        if protest_lodged and not protest_upheld and status.lower() not in ("paying", "settled"):
            store.set_doc(
                "races",
                race["race_id"],
                {
                    "protest_lodged": True,
                    "protest_summary": protest_summary,
                    "updated_at": now_utc.isoformat(),
                },
                merge=True,
            )
            by_meeting[slug].append(race)
            continue

        # Record strictly pre-jump Top Fluc (excludes post-jump SP) for passive execution benchmarking
        top_fluc_by_runner: Dict[int, float] = {}
        merged_scratched_pre = _merge_post_lock_scratched_runners(
            race.get("scratched_runners"),
            fresh_scratched_runners,
        )
        for sr in race.get("scored_runners") or []:
            rn_i = int(sr.get("runner_number") or 0)
            if rn_i <= 0:
                continue
            tf_val = extract_pre_jump_top_fluc(
                sr,
                post_race_runners_by_num.get(rn_i),
                scratched_runners=merged_scratched_pre,
            )
            if tf_val is not None:
                top_fluc_by_runner[rn_i] = tf_val

        race_for_settle = {
            **race,
            "protest_lodged": protest_lodged,
            "protest_upheld": protest_upheld,
            "protest_summary": protest_summary,
            **({"positions_paid": positions_paid} if positions_paid is not None else {}),
            **({"final_track_condition": final_track_condition} if final_track_condition else {}),
        }
        effective_bsp_lookup = _merge_existing_bsp_lookup(race, existing_settlement, bsp_lookup)
        settlement_doc = settle_race(
            race_for_settle,
            results=results,
            dividends=dividends,
            bsp_lookup=effective_bsp_lookup,
            scratched_numbers=scratched_numbers,
            top_fluc_by_runner=top_fluc_by_runner,
            final_sp_by_runner=final_sp_by_runner,
            final_place_sp_by_runner=final_place_sp_by_runner,
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        settlement_doc["settled_at"] = race.get("settled_at") or now_iso

        raw_scored_pre_renorm = race.get("scored_runners") or []
        renorm_scored, did_renorm = renormalize_late_scratched_probabilities(
            raw_scored_pre_renorm,
            scratched_numbers,
        )
        merged_scratched_runners = _merge_post_lock_scratched_runners(
            race.get("scratched_runners"),
            fresh_scratched_runners,
        )
        race_update: Dict[str, Any] = {
            "status": "Settled",
            "results": results,
            "dividends": dividends,
            "scratched_numbers": sorted(scratched_numbers),
            "final_sp_by_runner": final_sp_by_runner,
            "final_place_sp_by_runner": final_place_sp_by_runner,
            "official_substitute": official_substitute,
            "protest_lodged": protest_lodged,
            "protest_upheld": protest_upheld,
            "protest_summary": protest_summary,
            "relegated_numbers": relegated_numbers,
            "promoted_numbers": promoted_numbers,
            "settlement": settlement_doc,
            "settled": True,
            "settled_at": settlement_doc["settled_at"],
            "updated_at": now_iso,
        }
        if positions_paid is not None:
            race_update["positions_paid"] = int(positions_paid)
        if merged_scratched_runners:
            race_update["scratched_runners"] = merged_scratched_runners
        if needs_full_field_tail:
            race_update["full_field_refresh_attempts"] = int(race.get("full_field_refresh_attempts") or 0) + 1
        if final_track_condition:
            race_update["final_track_condition"] = final_track_condition
        if did_renorm:
            if not race.get("pre_jump_probabilities"):
                race_update["pre_jump_probabilities"] = {
                    str(int(sr["runner_number"])): dict(sr["probabilities"])
                    for sr in raw_scored_pre_renorm
                    if isinstance(sr, dict)
                    and sr.get("runner_number")
                    and isinstance(sr.get("probabilities"), dict)
                }
            race_update["scored_runners"] = renorm_scored
            # Filter late-scratched runners out of `top_10` so Top 4 never displays a scratched horse (e.g. Gosford R7 #12)
            existing_top10 = race.get("top_10") or []
            if existing_top10:
                filtered_top10 = [
                    item
                    for item in existing_top10
                    if isinstance(item, dict) and int(item.get("runner_number") or 0) not in scratched_numbers
                ]
                for idx_t, item in enumerate(filtered_top10, start=1):
                    item["rank"] = idx_t
                race_update["top_10"] = filtered_top10
        store.set_doc("races", race["race_id"], race_update, merge=True)
        store.set_doc("settlements", settlement_doc["settlement_id"], settlement_doc, merge=True)
        settled_updates += 1
        written_settlements.append(settlement_doc)

        by_meeting[slug].append({**race, **race_update})

    # Update progressive intraday meeting_bias per race (strictly race_number < current_race_number)
    # and settle Meeting Quaddies
    progressive_bias_updates = 0
    for slug, m_races in by_meeting.items():
        meeting_doc_id = f"{date_str}_{slug}"
        meeting = store.get_doc("meetings", meeting_doc_id)

        m_races_sorted = sorted(m_races, key=lambda r: int(r.get("race_number") or 0))
        finished_so_far: List[Dict[str, Any]] = []
        now_bias_iso = datetime.now(timezone.utc).isoformat()

        for r in m_races_sorted:
            # Never mutate scored_runners[].audit_23pt on races that are already locked (pre_jump_analyzed),
            # settled, baseline_analyzed-only, or already jumped — prevents post-lock / baseline look-ahead drift.
            if (
                r.get("settled")
                or r.get("pre_jump_analyzed")
                or r.get("baseline_analyzed")
                or _race_has_jumped(str(r.get("advertised_start") or ""), now_utc)
            ):
                if r.get("results"):
                    finished_so_far.append(r)
                continue

            prev_bias = r.get("meeting_bias") or {}
            prev_sample = int(prev_bias.get("sample_size") or 0)
            prev_summary = str(prev_bias.get("summary") or "")
            expected_bias = compute_meeting_bias(
                finished_so_far,
                current_track_condition=r.get("track_condition") or r.get("track_condition_band"),
            )
            expected_sample = int(expected_bias.get("sample_size") or 0)
            if (expected_sample > 0 or expected_bias.get("track_transition_reset")) and (
                prev_sample != expected_sample or prev_summary != expected_bias.get("summary")
            ):
                # Re-check Firestore immediately before writing progressive bias so concurrent
                # pre-jump lock runs can never be overwritten across separate concurrency groups.
                fresh_doc = store.get_doc("races", r["race_id"])
                if fresh_doc and (fresh_doc.get("pre_jump_analyzed") or fresh_doc.get("settled")):
                    if fresh_doc.get("results"):
                        finished_so_far.append(fresh_doc)
                    continue
                updated_bias = apply_progressive_meeting_bias(r, finished_so_far)
                race_bias_patch: Dict[str, Any] = {
                    "meeting_bias": updated_bias,
                    "scored_runners": r.get("scored_runners") or [],
                    "updated_at": now_bias_iso,
                }
                store.set_doc("races", r["race_id"], race_bias_patch, merge=True)
                progressive_bias_updates += 1

            if r.get("results"):
                finished_so_far.append(r)

        if not meeting:
            continue

        settled_m_races = [r for r in m_races_sorted if r.get("results")]
        meeting_bias = compute_meeting_bias(settled_m_races)
        # Include any leg that completed pre-jump OR morning Gemini baseline analysis
        analyzed_m_races = [r for r in m_races_sorted if r.get("pre_jump_analyzed") or r.get("baseline_analyzed")]
        multis_settlement = settle_meeting_multis(meeting, analyzed_m_races)

        update_m: Dict[str, Any] = {
            "meeting_bias": meeting_bias,
            "updated_at": now_bias_iso,
        }
        if multis_settlement:
            multis_settlement["settled_at"] = update_m["updated_at"]
            update_m["quaddie_settlement"] = multis_settlement
            update_m["multis_settlement"] = multis_settlement
            store.set_doc("settlements", multis_settlement["settlement_id"], multis_settlement, merge=True)
            written_settlements.append(multis_settlement)

        store.set_doc("meetings", meeting_doc_id, update_m, merge=True)

    bsp_cdn_blocked = bool(getattr(betfair, "cdn_blocked", False))
    bsp_skipped_after_403 = int(getattr(betfair, "skipped_after_403", 0))
    in_memory_date_races = [r for m_list in by_meeting.values() for r in m_list]
    sp_coverage = compute_final_sp_coverage(in_memory_date_races)
    logger.info(
        "Post-race settlement finished for %s (%d race(s) settled/enriched, %d progressive bias update(s), "
        "%d historical result(s) backfilled, %d non-analyzed baseline settlement(s) cleaned; "
        "bsp_cdn_blocked=%s, bsp_skipped_after_403=%d).",
        date_str,
        settled_updates,
        progressive_bias_updates,
        backfilled_results,
        cleaned_baseline,
        bsp_cdn_blocked,
        bsp_skipped_after_403,
    )
    if sp_coverage["settled_races"] > 0:
        logger.info(
            "SETTLE_SP_COVERAGE (%s) | settled=%d | final_sp=%d (missing=%d) | winner_sp=%d (missing=%d) | "
            "top_fluc=%d | bsp=%d | tote_sp_src(fixed=%d, one_pool=%d)%s",
            date_str,
            sp_coverage["settled_races"],
            sp_coverage["races_with_final_sp"],
            sp_coverage["races_missing_final_sp"],
            sp_coverage["winner_sp_present"],
            sp_coverage["winner_sp_missing"],
            sp_coverage["top_fluc_present"],
            sp_coverage["bsp_present"],
            sp_coverage["tote_sp_fixed_source"],
            sp_coverage["tote_sp_one_pool_fallback"],
            (
                f" | missing_ids={sp_coverage['missing_final_sp_race_ids']}"
                if sp_coverage["missing_final_sp_race_ids"]
                else ""
            ),
        )
    return {
        "date": date_str,
        "settled_updates": settled_updates,
        "progressive_bias_updates": progressive_bias_updates,
        "backfilled_results": backfilled_results,
        "cleaned_baseline": cleaned_baseline,
        "bsp_cdn_blocked": bsp_cdn_blocked,
        "bsp_skipped_after_403": bsp_skipped_after_403,
        "sp_coverage": sp_coverage,
        "updated_races": in_memory_date_races,
        "updated_settlements": written_settlements,
    }


def _log_coverage_audit(
    store: FirestoreStore,
    extra_races: Optional[List[Dict[str, Any]]] = None,
    extra_settlements: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Log compact global coverage audit (Tracked Races Settled, Quaddies Settled, Missing count).

    Merges any same-tick in-memory `extra_races` / `extra_settlements` without extra Firestore reads
    so freshly settled docs are always reflected accurately in the audit summary.
    """
    def _list_all(coll: str) -> List[Dict[str, Any]]:
        try:
            return list(store.list_collection(coll, limit=5000))
        except TypeError:
            return list(store.list_collection(coll))

    races = _list_all("races")
    meetings = _list_all("meetings")
    settlements = _list_all("settlements")

    if extra_races:
        race_idx = {str(r.get("race_id")): i for i, r in enumerate(races) if isinstance(r, dict) and r.get("race_id")}
        for er in extra_races:
            if not isinstance(er, dict) or not er.get("race_id"):
                continue
            rid = str(er["race_id"])
            if rid in race_idx:
                races[race_idx[rid]] = {**races[race_idx[rid]], **er}
            else:
                race_idx[rid] = len(races)
                races.append(er)

    if extra_settlements:
        settle_idx = {
            str(s.get("settlement_id")): i
            for i, s in enumerate(settlements)
            if isinstance(s, dict) and s.get("settlement_id")
        }
        for es in extra_settlements:
            if not isinstance(es, dict) or not es.get("settlement_id"):
                continue
            sid = str(es["settlement_id"])
            if sid in settle_idx:
                settlements[settle_idx[sid]] = {**settlements[settle_idx[sid]], **es}
            else:
                settle_idx[sid] = len(settlements)
                settlements.append(es)
    settled_race_ids = {s.get("race_id") for s in settlements if s.get("kind") == "race" and s.get("race_id")}
    settled_q_keys = {
        f"{s.get('date')}_{s.get('meeting_slug')}"
        for s in settlements
        if s.get("kind") in ("quaddie", "meeting_multis") and s.get("quaddie") is not None
    }

    tracked_finished = 0
    tracked_settled = 0
    missing_races: List[str] = []
    race_by_id: Dict[str, Dict[str, Any]] = {}
    for r in races:
        rid = r.get("race_id")
        if rid:
            race_by_id[rid] = r
        st = (r.get("status") or "").lower()
        if is_abandoned_status(st):
            continue
        is_tracked = bool(r.get("pre_jump_analyzed") or r.get("baseline_analyzed"))
        finished = bool(r.get("settled") or st in ("final", "settled", "closed", "paying") or (r.get("results") or []))
        if is_tracked and finished:
            tracked_finished += 1
            if rid in settled_race_ids:
                tracked_settled += 1
            else:
                missing_races.append(f"{r.get('meeting_name')} R{r.get('race_number')} ({r.get('date')})")

    q_eligible = 0
    q_settled = 0
    missing_q: List[str] = []
    for m in meetings:
        m_key = f"{m.get('date')}_{m.get('meeting_slug')}"
        has_q = m_key in settled_q_keys
        legs = (m.get("quaddie_ticket") or {}).get("legs") or []
        all_4 = len(legs) == 4 and all(
            bool(
                (race_by_id.get(leg.get("race_id")) or {}).get("pre_jump_analyzed")
                or (race_by_id.get(leg.get("race_id")) or {}).get("baseline_analyzed")
            )
            and bool(
                (race_by_id.get(leg.get("race_id")) or {}).get("settled")
                or ((race_by_id.get(leg.get("race_id")) or {}).get("status") or "").lower()
                in ("final", "settled", "closed", "paying")
                or ((race_by_id.get(leg.get("race_id")) or {}).get("results") or [])
            )
            for leg in legs
        )
        if all_4 or has_q:
            q_eligible += 1
            if has_q:
                q_settled += 1
            else:
                missing_q.append(f"{m.get('display_name') or m.get('name')} ({m.get('date')})")

    sp_cov = compute_final_sp_coverage(races)
    logger.info(
        "SETTLE_AUDIT_SUMMARY | Tracked Races Settled: %d/%d | Quaddies Settled: %d/%d | Missing: %d (races=%s, quaddies=%s)",
        tracked_settled,
        tracked_finished,
        q_settled,
        q_eligible,
        len(missing_races) + len(missing_q),
        missing_races,
        missing_q,
    )
    logger.info(
        "SETTLE_SP_COVERAGE (global) | settled=%d | final_sp=%d (missing=%d) | winner_sp=%d (missing=%d) | "
        "top_fluc=%d | bsp=%d | tote_sp_src(fixed=%d, one_pool=%d)%s",
        sp_cov["settled_races"],
        sp_cov["races_with_final_sp"],
        sp_cov["races_missing_final_sp"],
        sp_cov["winner_sp_present"],
        sp_cov["winner_sp_missing"],
        sp_cov["top_fluc_present"],
        sp_cov["bsp_present"],
        sp_cov["tote_sp_fixed_source"],
        sp_cov["tote_sp_one_pool_fallback"],
        f" | missing_ids={sp_cov['missing_final_sp_race_ids']}" if sp_cov["missing_final_sp_race_ids"] else "",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Post-race settlement & Betfair BSP reconciliation")
    parser.add_argument("--date", default=os.environ.get("TARGET_DATE", "").strip(), help="YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true", help="Use local JSON store")
    parser.add_argument(
        "--audit",
        action="store_true",
        default=os.environ.get("PRINT_AUDIT", "").lower() == "true",
        help="Print global Firestore coverage audit summary after settlement",
    )
    args = parser.parse_args()

    store = FirestoreStore(dry_run=args.dry_run)
    http = PoliteHttpClient(min_delay_seconds=3.0)

    if args.date:
        dates = [args.date]
    else:
        today = datetime.now(SYDNEY_TZ).date()
        # Multi-day lookback (today + past 3 days) so night meetings, delayed exotic dividends,
        # and next-morning Betfair BSP CSV reconciliation are always caught.
        dates = [(today - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(4)]

    betfair = BetfairBspSource(http)
    tick_races: List[Dict[str, Any]] = []
    tick_settlements: List[Dict[str, Any]] = []
    for d in dates:
        res = run_settlement_for_date(d, store=store, http=http, betfair=betfair)
        if isinstance(res, dict):
            tick_races.extend(res.get("updated_races") or [])
            tick_settlements.extend(res.get("updated_settlements") or [])

    bsp_meta = betfair.telemetry_summary()
    logger.info(
        "Post-race settlement run summary: dates=%s bsp_cdn_blocked=%s bsp_requests_made=%d bsp_skipped_after_403=%d",
        dates,
        bsp_meta["bsp_cdn_blocked"],
        bsp_meta["bsp_requests_made"],
        bsp_meta["bsp_skipped_after_403"],
    )

    if args.audit:
        _log_coverage_audit(store, extra_races=tick_races, extra_settlements=tick_settlements)


if __name__ == "__main__":
    main()
