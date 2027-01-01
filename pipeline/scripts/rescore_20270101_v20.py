"""
Guarded single-date v2.0 cutover re-score script for 2027-01-01 ONLY (`--dry-run` default).

Safety invariants:
  - Hard assertion `date_str == "2027-01-01"` — refuses to touch any archived `<= 2026-12-31` doc!
  - Leak-free: re-scores strictly from frozen pre-jump `locked_audit_23pt` (or `audit_23pt`),
    `live_win`, `live_place`, `opening_win`, and `flucs` — never overwrites pre-jump prices.
  - Flipped-pick SP/BSP integrity: re-matches the NEW `win_selection`'s closing SP, BSP,
    Place SP, and Place BSP strictly from per-runner maps (`final_sp_by_runner`,
    `betfair_bsp_by_runner`, `final_place_sp_by_runner`, `betfair_place_bsp_by_runner`).
    NEVER copies old `v1.2` `win_all` prices onto a flipped runner!
  - Clears `actual_odds_override` if `win_selection` changes, and clears mismatched `race_preview`
    prose so stale `v1.2` Top 4 order never renders on a `v2.0` race.
  - Optional `--backfill-divs` flag fetches post-race Quinella / Early Quaddie / Running Double /
    Place SP dividends from Ladbrokes without mutating any pre-jump fields.
"""
from __future__ import annotations

import argparse
import copy
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.engine.pricing import (
    build_meeting_early_quaddie,
    build_meeting_quaddie,
    build_meeting_running_doubles,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import (
    load_factor_weights,
    rescore_runners_with_weights,
)
from pipeline.src.engine.settlement import (
    _extract_locked_scored_runners,
    settle_meeting_multis,
    settle_race,
)
from pipeline.src.sources.betfair_bsp import normalize_horse_name

logger = logging.getLogger(__name__)
TARGET_CUTOVER_DATE = "2027-01-01"


def validate_rescore_date(date_str: str) -> str:
    """Strictly enforce `date_str == '2027-01-01'` so `<= 2026-12-31` archived docs can never be mutated."""
    cleaned = str(date_str or "").strip()[:10]
    assert cleaned == TARGET_CUTOVER_DATE, (
        f"Refusing to rescore date '{cleaned}': rescore_20270101_v20.py is strictly locked to '{TARGET_CUTOVER_DATE}' "
        "to protect archived v1.2 (2026-12-23..2026-12-31) and legacy v1.0 history."
    )
    return cleaned


def _build_bsp_lookup_from_race(race: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """
    Build per-horse BSP lookup STRICTLY from per-runner maps (`betfair_bsp_by_runner` /
    `betfair_place_bsp_by_runner`). Never reads old `win_all.betfair_bsp` so a flipped
    v2.0 selection can never inherit the old v1.2 runner's BSP!
    """
    win_map = race.get("betfair_bsp_by_runner") or {}
    place_map = race.get("betfair_place_bsp_by_runner") or {}
    lookup: Dict[str, Dict[str, Any]] = {}
    if not isinstance(win_map, dict) and not isinstance(place_map, dict):
        return lookup
    for sr in race.get("scored_runners") or []:
        if not isinstance(sr, dict):
            continue
        rn = str(sr.get("runner_number") or "")
        norm = normalize_horse_name(sr.get("name") or "")
        if not rn or not norm:
            continue
        w_val = float(win_map.get(rn) or 0.0) if isinstance(win_map, dict) else 0.0
        p_val = float(place_map.get(rn) or 0.0) if isinstance(place_map, dict) else 0.0
        if w_val > 1.0 or p_val > 1.0:
            lookup[norm] = {
                "win_bsp": round(w_val, 2) if w_val > 1.0 else None,
                "place_bsp": round(p_val, 2) if p_val > 1.0 else None,
            }
    return lookup


def rescore_race_doc_v20(
    race: Dict[str, Any],
    *,
    weights_cfg: Optional[Dict[str, Any]] = None,
    fresh_dividends: Optional[Dict[str, Any]] = None,
    fresh_place_sp_by_runner: Optional[Dict[str, float]] = None,
    now_iso: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Dict[str, Any]]:
    """
    Pure in-memory v2.0 re-score for a single `2027-01-01` race doc.
    Returns `(updated_race_patch, updated_settlement_doc_or_None, diff_summary)`.
    """
    validate_rescore_date(str(race.get("date") or ""))
    wcfg = weights_cfg or load_factor_weights()
    assert str(wcfg.get("model_version")) == "v2.0", f"Expected v2.0 weights_cfg, got {wcfg.get('model_version')}"
    ts = now_iso or datetime.now(timezone.utc).isoformat()

    old_ws = race.get("win_selection") or {}
    old_rn = int(old_ws.get("runner_number") or 0)
    old_skipped = bool(old_ws.get("skipped"))
    old_version = str(race.get("model_version") or "v1.2")

    # 1) Leak-free re-scoring from immutable locked_audit_23pt (zero mutation of pre-jump odds/flucs).
    # Preserve pre-lock runners that were scratched AFTER lock (they carry locked_audit_23pt / pre_jump_probabilities)
    # so pricing never leaks post-lock scratchings into pre-jump probabilities or win_selection.
    raw_scored = copy.deepcopy(race.get("scored_runners") or [])
    scratched_set = {int(x) for x in (race.get("scratched_numbers") or []) if str(x).isdigit() and int(x) > 0}
    lock_ts = str(race.get("pre_jump_analyzed_at") or "").strip()
    scratch_time_by_num: Dict[int, str] = {}
    for scr_item in race.get("scratched_runners") or []:
        if isinstance(scr_item, dict) and scr_item.get("runner_number") and scr_item.get("scratch_time_utc"):
            scratch_time_by_num[int(scr_item["runner_number"])] = str(scr_item["scratch_time_utc"]).strip()

    pre_lock_candidates: List[Dict[str, Any]] = []
    post_lock_scratched_nums: set = set()
    pre_lock_scratched_rows: List[Dict[str, Any]] = []
    for sr in raw_scored:
        if not isinstance(sr, dict):
            continue
        rn_i = int(sr.get("runner_number") or 0)
        if sr.get("is_scratched"):
            if rn_i > 0:
                scratched_set.add(rn_i)
            scr_ts = scratch_time_by_num.get(rn_i, "")
            scratched_before_lock = bool(lock_ts and scr_ts and scr_ts < lock_ts)
            was_locked_active = (not scratched_before_lock) and bool(
                sr.get("locked_audit_23pt") or sr.get("pre_jump_probabilities")
            )
            if was_locked_active:
                post_lock_scratched_nums.add(rn_i)
                restored = copy.deepcopy(sr)
                restored["is_scratched"] = False
                if isinstance(restored.get("pre_jump_probabilities"), dict):
                    restored["probabilities"] = dict(restored["pre_jump_probabilities"])
                pre_lock_candidates.append(restored)
            else:
                pre_lock_scratched_rows.append(sr)
        else:
            pre_lock_candidates.append(sr)

    active_locked = _extract_locked_scored_runners(pre_lock_candidates)
    scratched_rows = pre_lock_scratched_rows
    rescored_active = rescore_runners_with_weights(active_locked, wcfg)
    # Restore locked_audit_23pt cleanly (drop duplicate audit_23pt on locked docs)
    for sr in rescored_active:
        if sr.get("locked_audit_23pt"):
            sr.pop("audit_23pt", None)
            sr["locked_composite_score"] = sr.get("composite_score")

    merged_dividends = dict(race.get("dividends") or {})
    if isinstance(fresh_dividends, dict):
        for k, v in fresh_dividends.items():
            if v and not merged_dividends.get(k):
                merged_dividends[k] = v

    final_sp_map = dict(race.get("final_sp_by_runner") or {})
    final_place_sp_map = dict(race.get("final_place_sp_by_runner") or {})
    if isinstance(fresh_place_sp_by_runner, dict):
        for k, v in fresh_place_sp_by_runner.items():
            if v and float(v) > 1.0:
                final_place_sp_map[str(k)] = round(float(v), 2)

    work_race = {
        **race,
        "model_version": "v2.0",
        "pricing_mode": str(wcfg.get("pricing_mode") or "convex_log_pool"),
        "scored_runners": rescored_active,
        "dividends": merged_dividends,
        "final_sp_by_runner": final_sp_map,
        "final_place_sp_by_runner": final_place_sp_map,
    }
    pricing = price_and_generate_bets(work_race, weights_cfg=wcfg)
    work_race.update(pricing)

    # Restore post-lock scratched flags cleanly AFTER pre-lock pricing while retaining pre_jump_probabilities
    if post_lock_scratched_nums:
        for sr in rescored_active:
            if int(sr.get("runner_number") or 0) in post_lock_scratched_nums:
                if not sr.get("pre_jump_probabilities") and isinstance(sr.get("probabilities"), dict):
                    sr["pre_jump_probabilities"] = dict(sr["probabilities"])
                sr["is_scratched"] = True

    new_ws = pricing.get("win_selection") or {}
    new_rn = int(new_ws.get("runner_number") or 0)
    new_skipped = bool(new_ws.get("skipped"))
    pick_flipped = (old_rn != new_rn) or (old_skipped != new_skipped)

    # Check if stored Gemini race_preview still matches the new v2.0 Top 4 order
    existing_preview = race.get("race_preview")
    preview_cleared = False
    active_top4 = rescored_active[:4]
    if existing_preview and not GeminiBatchAnalyzer.validate_race_preview_against_top4(str(existing_preview), active_top4):
        preview_cleared = True

    race_patch: Dict[str, Any] = {
        "model_version": "v2.0",
        "pricing_mode": str(wcfg.get("pricing_mode") or "convex_log_pool"),
        "original_model_version": race.get("original_model_version") or old_version,
        "rescored_to_v2_at": ts,
        "scored_runners": rescored_active + scratched_rows,
        "win_selection": pricing["win_selection"],
        "top_10": pricing["top_10"],
        "exotics": pricing["exotics"],
        "dividends": merged_dividends,
        "final_place_sp_by_runner": final_place_sp_map,
        "updated_at": ts,
    }
    if preview_cleared:
        race_patch["race_preview"] = None
        race_patch["race_preview_stale_from_v12"] = True

    settlement_doc: Optional[Dict[str, Any]] = None
    results = race.get("results") or []
    is_settled = bool(race.get("settled") or str(race.get("status") or "").lower() == "settled")
    if is_settled and results:
        bsp_lookup = _build_bsp_lookup_from_race(work_race)
        settlement_doc = settle_race(
            work_race,
            results=results,
            dividends=merged_dividends,
            bsp_lookup=bsp_lookup,
            scratched_numbers=scratched_set,
            final_sp_by_runner=final_sp_map,
            final_place_sp_by_runner=final_place_sp_map,
        )
        settlement_doc["settled_at"] = race.get("settled_at") or ts
        settlement_doc["original_model_version"] = race.get("original_model_version") or old_version
        if pick_flipped and isinstance(settlement_doc.get("win_all"), dict):
            settlement_doc["win_all"]["actual_odds_override"] = None
        race_patch["settlement"] = settlement_doc

    diff = {
        "race_id": race.get("race_id"),
        "meeting_name": race.get("meeting_name"),
        "race_number": race.get("race_number"),
        "old_pick": old_rn,
        "old_skipped": old_skipped,
        "new_pick": new_rn,
        "new_skipped": new_skipped,
        "pick_flipped": pick_flipped,
        "preview_cleared": preview_cleared,
        "settled": settlement_doc is not None,
        "new_tote_sp": ((settlement_doc or {}).get("win_all") or {}).get("tote_sp"),
        "new_bsp": ((settlement_doc or {}).get("win_all") or {}).get("betfair_bsp"),
    }
    return race_patch, settlement_doc, diff


def run_rescore_20270101(
    *,
    date_str: str = TARGET_CUTOVER_DATE,
    apply: bool = False,
    backfill_divs: bool = False,
) -> Dict[str, Any]:
    """Run guarded `2027-01-01` v2.0 re-score against Firestore (`--dry-run` default)."""
    target_date = validate_rescore_date(date_str)
    from pipeline.src.firestore_client import FirestoreStore

    store = FirestoreStore(dry_run=False)
    races = store.query_by_field("races", "date", target_date)
    meetings = store.query_by_field("meetings", "date", target_date)
    wcfg = load_factor_weights()
    now_iso = datetime.now(timezone.utc).isoformat()

    ladbrokes = None
    if backfill_divs:
        from pipeline.src.http_client import PoliteHttpClient
        from pipeline.src.sources.ladbrokes import LadbrokesSource

        ladbrokes = LadbrokesSource(PoliteHttpClient(min_delay_seconds=3.0))

    by_meeting: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    diffs: List[Dict[str, Any]] = []
    flips = 0
    previews_cleared = 0
    settled_rewritten = 0

    for race in sorted(races, key=lambda r: (str(r.get("meeting_slug") or ""), int(r.get("race_number") or 0))):
        fresh_divs: Optional[Dict[str, Any]] = None
        fresh_place_sp: Optional[Dict[str, float]] = None
        if ladbrokes is not None and race.get("race_id"):
            try:
                ev = ladbrokes.fetch_race_event(race["race_id"], use_cache=False)
                fresh_divs = ev.get("dividends") or {}
                fresh_place_sp = {
                    str(int(lr["runner_number"])): round(float(lr["live_place"]), 2)
                    for lr in (ev.get("runners") or [])
                    if not lr.get("is_scratched") and float(lr.get("live_place") or 0.0) > 1.0
                }
            except Exception as exc:
                logger.warning("Optional --backfill-divs fetch skipped for %s: %s", race.get("race_id"), exc)

        race_patch, sett_doc, diff = rescore_race_doc_v20(
            race,
            weights_cfg=wcfg,
            fresh_dividends=fresh_divs,
            fresh_place_sp_by_runner=fresh_place_sp,
            now_iso=now_iso,
        )
        diffs.append(diff)
        if diff["pick_flipped"]:
            flips += 1
        if diff["preview_cleared"]:
            previews_cleared += 1
        if sett_doc is not None:
            settled_rewritten += 1

        updated_race = {**race, **race_patch}
        by_meeting[str(race.get("meeting_slug") or "")].append(updated_race)

        if apply:
            store.set_doc("races", race["race_id"], race_patch, merge=True)
            if sett_doc is not None:
                store.set_doc("settlements", sett_doc["settlement_id"], sett_doc, merge=True)

    meetings_updated = 0
    multis_settled = 0
    for m in meetings:
        slug = str(m.get("meeting_slug") or "")
        m_races = sorted(by_meeting.get(slug, []), key=lambda r: int(r.get("race_number") or 0))
        if not m_races:
            continue
        m_copy = {**m, "model_version": "v2.0"}
        m_copy["quaddie_ticket"] = build_meeting_quaddie(m_copy, m_races)
        m_copy["early_quaddie_ticket"] = build_meeting_early_quaddie(m_copy, m_races)
        m_copy["running_double_tickets"] = build_meeting_running_doubles(m_copy, m_races)

        analyzed_m = [r for r in m_races if r.get("pre_jump_analyzed") or r.get("baseline_analyzed")]
        multis_doc = settle_meeting_multis(m_copy, analyzed_m)
        m_patch: Dict[str, Any] = {
            "model_version": "v2.0",
            "quaddie_ticket": m_copy["quaddie_ticket"],
            "early_quaddie_ticket": m_copy["early_quaddie_ticket"],
            "running_double_tickets": m_copy["running_double_tickets"],
            "updated_at": now_iso,
        }
        if multis_doc is not None:
            multis_doc["settled_at"] = now_iso
            m_patch["quaddie_settlement"] = multis_doc
            m_patch["multis_settlement"] = multis_doc
            multis_settled += 1
        meetings_updated += 1

        if apply:
            doc_id = f"{target_date}_{slug}"
            store.set_doc("meetings", doc_id, m_patch, merge=True)
            if multis_doc is not None:
                store.set_doc("settlements", multis_doc["settlement_id"], multis_doc, merge=True)

    return {
        "mode": "APPLY" if apply else "DRY_RUN",
        "date": target_date,
        "races_processed": len(diffs),
        "pick_flips": flips,
        "previews_cleared": previews_cleared,
        "settled_races_rewritten": settled_rewritten,
        "meetings_updated": meetings_updated,
        "meeting_multis_settled": multis_settled,
        "diffs": diffs,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Guarded 2027-01-01 v2.0 re-score (--dry-run default)")
    parser.add_argument("--date", default=TARGET_CUTOVER_DATE, help="Must be strictly 2027-01-01")
    parser.add_argument("--apply", action="store_true", help="Write re-scored v2.0 docs to Firestore")
    parser.add_argument(
        "--backfill-divs",
        action="store_true",
        help="Optionally fetch post-race Quinella/Early Quaddie/Running Double/Place SP divs from Ladbrokes",
    )
    args = parser.parse_args()
    summary = run_rescore_20270101(date_str=args.date, apply=args.apply, backfill_divs=args.backfill_divs)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
