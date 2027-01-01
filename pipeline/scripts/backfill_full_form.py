from __future__ import annotations

import argparse
import copy
import json
import logging
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.ladbrokes import LadbrokesSource, normalize_horse_colour
from pipeline.src.sources.racing_australia import RacingAustraliaFormSource, normalize_ra_horse_name

logger = logging.getLogger(__name__)

MAX_SAFE_FIRESTORE_DOC_BYTES = 800_000
SYDNEY_TZ = ZoneInfo("Australia/Sydney")

ALLOWED_RECENT_START_KEYS: Tuple[str, ...] = (
    "type",
    "date",
    "track",
    "distance_m",
    "track_condition",
    "class_label",
    "class_code",
    "class_raw",
    "age_restriction",
    "sex_restriction",
    "qualifiers",
    "finish_pos",
    "field_size",
    "margin_l",
    "barrier",
    "weight_kg",
    "jockey",
    "claim_kg",
    "winner_name",
    "winner_weight_kg",
    "second_place_name",
    "second_weight_kg",
    "race_time",
    "last_600m",
    "prize_money",
    "pos_800m",
    "pos_400m",
    "starting_price",
    "is_spell_before",
)

ALLOWED_FORM_STATS_KEYS: Tuple[str, ...] = (
    "career",
    "track",
    "distance",
    "track_distance",
    "firm",
    "good",
    "soft",
    "heavy",
    "synthetic",
    "first_up",
    "second_up",
    "third_up",
    "fourth_up",
)


def sanitize_enriched_recent_history(rows: Any, race_date: str, max_items: int = 10) -> List[Dict[str, Any]]:
    """
    Strictly enforce zero-lookahead (`row.date < race_date`) and strip null/empty optional keys
    so stored `recent_history` stays compact and 100% aligned with `web/src/lib/types.ts`.
    """
    if not isinstance(rows, list) or not race_date:
        return []
    cutoff = str(race_date).strip()[:10]
    cleaned: List[Dict[str, Any]] = []
    seen = set()
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        r_date = str(raw.get("date") or "").strip()[:10]
        r_track = str(raw.get("track") or "").strip()
        r_type = str(raw.get("type") or "").strip().lower()
        if not r_date or len(r_date) != 10 or r_date >= cutoff:
            continue
        if r_type not in ("race", "trial", "jumpout") or not r_track:
            continue
        item: Dict[str, Any] = {}
        for k in ALLOWED_RECENT_START_KEYS:
            v = raw.get(k)
            if v is None or v == "" or v == []:
                continue
            item[k] = v
        sig = (item.get("type"), item.get("date"), item.get("track"), item.get("distance_m"))
        if sig in seen:
            continue
        seen.add(sig)
        cleaned.append(item)
        if len(cleaned) >= max_items:
            break
    cleaned.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    return cleaned[:max_items]


def sanitize_form_stats(raw_stats: Any) -> Dict[str, str]:
    if not isinstance(raw_stats, dict):
        return {}
    out: Dict[str, str] = {}
    for k in ALLOWED_FORM_STATS_KEYS:
        v = raw_stats.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()
    return out


def apply_additive_runner_patch(
    existing_runner: Dict[str, Any],
    race_date: str,
    *,
    colour: Optional[str] = None,
    form_stats: Optional[Dict[str, Any]] = None,
    ra_horsecode: Optional[str] = None,
    recent_history: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], bool]:
    """
    Strictly additive patch helper: copies `existing_runner` verbatim and updates ONLY
    `colour`, `form_stats`, `ra_horsecode`, and `recent_history` (strict `date < race_date`).
    NEVER mutates probabilities, composite_score, rated_price, audit_23pt, locked_audit_23pt,
    price_flucs, or any other existing field.
    """
    updated = copy.deepcopy(existing_runner)
    changed = False

    norm_col = normalize_horse_colour(colour) if colour else ""
    if norm_col and updated.get("colour") != norm_col:
        updated["colour"] = norm_col
        changed = True

    clean_stats = sanitize_form_stats(form_stats)
    if clean_stats and updated.get("form_stats") != clean_stats:
        updated["form_stats"] = clean_stats
        changed = True

    hc = str(ra_horsecode or "").strip()
    if hc and updated.get("ra_horsecode") != hc:
        updated["ra_horsecode"] = hc
        changed = True

    if recent_history:
        clean_rh = sanitize_enriched_recent_history(recent_history, race_date=race_date, max_items=10)
        if clean_rh and updated.get("recent_history") != clean_rh:
            updated["recent_history"] = clean_rh
            changed = True

    return updated, changed


def _meeting_already_enriched(
    m_races: List[Dict[str, Any]],
    *,
    need_ra: bool,
    need_ladbrokes: bool,
) -> bool:
    """
    Return True when a meeting's active runners are already enriched for all requested sources
    so `--skip-existing` avoids redundant RA/Ladbrokes HTTP calls on resumed runs.
    """
    active = [
        sr
        for r in m_races
        for sr in (r.get("scored_runners") or [])
        if isinstance(sr, dict) and not sr.get("is_scratched")
    ]
    if not active:
        return True
    if need_ra:
        ra_cov = sum(1 for sr in active if sr.get("form_stats") and sr.get("ra_horsecode")) / len(active)
        if ra_cov < 0.8:
            return False
        # Also verify structured class fields (class_code / class_raw) exist on race rows so
        # `--skip-existing` backfills meetings ingested prior to structured class splitting.
        race_rows = [
            h
            for sr in active
            for h in (sr.get("recent_history") or [])
            if isinstance(h, dict) and h.get("type") == "race"
        ]
        if race_rows:
            cls_cov = sum(1 for h in race_rows if h.get("class_code") or h.get("class_raw")) / len(race_rows)
            if cls_cov < 0.8:
                return False
    if need_ladbrokes:
        col_cov = sum(1 for sr in active if sr.get("colour")) / len(active)
        if col_cov < 0.8:
            return False
    return True


def run_backfill_full_form(
    start: str = "2026-11-25",
    end: str = "2026-12-30",
    apply_mode: bool = False,
    skip_ra: bool = False,
    skip_ladbrokes: bool = False,
    ra_start: Optional[str] = None,
    delay_seconds: float = 3.5,
    snapshot_json: Optional[str] = None,
    skip_existing: bool = True,
    checkpoint_every: int = 1,
    allow_today: bool = False,
) -> Dict[str, Any]:
    """
    One-off additive backfill for `colour` (Ladbrokes) + `form_stats`, `ra_horsecode`, and
    enriched `recent_history` (Racing Australia `Form.aspx`, strictly 1 HTTP call/meeting).
    Supports optional `ra_start` (e.g. Ladbrokes `colour` 2026-11-25..2026-12-22 + RA Form.aspx
    2026-12-08..2026-12-30), `--skip-existing` resume support, per-meeting incremental
    `commit_patches()` checkpoints (`checkpoint_every`), and clean abort on anti-bot challenge.
    """
    today_syd = datetime.now(SYDNEY_TZ).strftime("%Y-%m-%d")
    if not allow_today and in_date_range(today_syd, start, end):
        raise ValueError(
            f"Refusing to run backfill_full_form across today's active raceday ({today_syd}) "
            f"within {start}..{end}. Pass --allow-today explicitly to override."
        )
    _, races, _, store = load_collections(
        snapshot_json=snapshot_json,
        apply_mode=apply_mode,
        start_date=start,
        end_date=end,
        collections=("races",),
    )
    target_races = [
        r
        for r in races
        if in_date_range(r.get("date"), start, end)
        and (r.get("status") or "").lower() != "abandoned"
    ]

    by_meeting: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in target_races:
        key = (
            str(r.get("date") or ""),
            str(r.get("state") or "").upper(),
            str(r.get("meeting_slug") or r.get("meeting_name") or ""),
        )
        by_meeting[key].append(r)

    safe_delay = max(3.0, float(delay_seconds))
    ckpt_every = max(1, int(checkpoint_every or 1))
    ra_http = PoliteHttpClient(min_delay_seconds=safe_delay, max_retries=0)
    ra_source = RacingAustraliaFormSource(ra_http)
    lb_client = LadbrokesSource(PoliteHttpClient(min_delay_seconds=max(3.0, safe_delay), max_retries=1))

    pending_patches: List[Tuple[str, str, Dict[str, Any]]] = []
    total_patches_prepared = 0
    written_total = 0
    checkpoint_flushes = 0
    meetings_skipped_existing = 0
    meetings_processed_since_ckpt = 0
    meetings_ra_ok: List[Dict[str, Any]] = []
    meetings_ra_skipped: List[Dict[str, Any]] = []
    ladbrokes_races_fetched = 0
    ladbrokes_races_failed = 0
    runners_updated = 0
    active_runners_total = 0
    active_with_form_stats = 0
    active_with_colour = 0
    active_with_rh = 0
    lookahead_violations = 0
    max_race_doc_bytes = 0
    oversized_races_skipped: List[str] = []
    sample_race: Optional[Dict[str, Any]] = None

    ra_challenge_halted = False
    for (d, state, mslug), m_races in sorted(by_meeting.items()):
        m_name = str(m_races[0].get("meeting_name") or mslug)
        want_ra_for_date = (not skip_ra) and (not ra_start or d >= ra_start)
        if skip_existing and _meeting_already_enriched(
            m_races,
            need_ra=want_ra_for_date,
            need_ladbrokes=(not skip_ladbrokes),
        ):
            meetings_skipped_existing += 1
            for r in m_races:
                for sr in r.get("scored_runners") or []:
                    if isinstance(sr, dict) and not sr.get("is_scratched"):
                        active_runners_total += 1
                        if sr.get("form_stats"):
                            active_with_form_stats += 1
                        if sr.get("colour"):
                            active_with_colour += 1
                        if sr.get("recent_history"):
                            active_with_rh += 1
            logger.info("Skipping already-enriched meeting %s %s (%s)", d, m_name, state)
            continue

        aliases: List[str] = []
        if state == "QLD" and "warwick" in m_name.lower():
            aliases.append("Warwick")
        if "sandown" in m_name.lower():
            aliases.extend(["Sportsbet Sandown Lakeside", "Sandown Lakeside", "Sandown Hillside"])
        if "yarra valley" in m_name.lower():
            aliases.append("bet365 Yarra Valley")

        ra_by_rn: Dict[Tuple[int, str], Dict[str, Any]] = {}
        ra_by_name: Dict[str, Dict[str, Any]] = {}
        do_ra_for_date = want_ra_for_date and (not ra_challenge_halted)
        if do_ra_for_date:
            ra_res = ra_source.fetch_meeting_form(d, state, m_name, aliases=aliases)
            if ra_res.get("http_ok"):
                ra_by_rn = ra_res.get("by_race_and_name") or {}
                ra_by_name = ra_res.get("by_name") or {}
                meetings_ra_ok.append(
                    {
                        "date": d,
                        "state": state,
                        "meeting": m_name,
                        "key": ra_res.get("key"),
                        "runner_count": int(ra_res.get("runner_count") or 0),
                    }
                )
            else:
                was_challenged = bool(ra_res.get("challenge_blocked"))
                meetings_ra_skipped.append(
                    {
                        "date": d,
                        "state": state,
                        "meeting": m_name,
                        "key_tried": ra_res.get("key"),
                        "challenge_blocked": was_challenged,
                    }
                )
                if was_challenged:
                    logger.warning("RA anti-bot challenge hit on %s %s; halting further RA fetches cleanly.", d, m_name)
                    ra_challenge_halted = True

        meeting_patches: List[Tuple[str, str, Dict[str, Any]]] = []
        for r in sorted(m_races, key=lambda x: int(x.get("race_number") or 0)):
            rid = str(r.get("race_id") or r.get("_doc_id") or "")
            rnum = int(r.get("race_number") or 0)
            scored = r.get("scored_runners") or []
            if not rid or not scored:
                continue

            # Optional Ladbrokes colour lookup (only fetch if at least 1 runner lacks `colour`)
            lb_colour_by_num_name: Dict[Tuple[int, str], str] = {}
            lb_colour_by_name: Dict[str, str] = {}
            needs_colour = any(not sr.get("colour") for sr in scored if isinstance(sr, dict))
            if not skip_ladbrokes and needs_colour:
                try:
                    ev = lb_client.fetch_race_event(rid, use_cache=False)
                    ladbrokes_races_fetched += 1
                    for lr in ev.get("runners") or []:
                        col = normalize_horse_colour(lr.get("colour"))
                        if not col:
                            continue
                        lr_num = int(lr.get("runner_number") or 0)
                        lr_norm = normalize_horse_name(lr.get("name") or "")
                        if lr_num > 0 and lr_norm:
                            lb_colour_by_num_name[(lr_num, lr_norm)] = col
                        if lr_norm:
                            lb_colour_by_name[lr_norm] = col
                except Exception as exc:
                    ladbrokes_races_failed += 1
                    logger.warning("Ladbrokes colour fetch skipped for %s (%s R%d): %s", rid, m_name, rnum, exc)

            race_changed = False
            new_scored: List[Dict[str, Any]] = []
            for sr in scored:
                if not isinstance(sr, dict):
                    continue
                is_scr = bool(sr.get("is_scratched"))
                rn_i = int(sr.get("runner_number") or 0)
                norm_lb = normalize_horse_name(sr.get("name") or "")
                norm_ra = normalize_ra_horse_name(sr.get("name") or "")

                col_val = lb_colour_by_num_name.get((rn_i, norm_lb)) or lb_colour_by_name.get(norm_lb)
                ra_rec = ra_by_rn.get((rnum, norm_ra)) or ra_by_name.get(norm_ra) or {}

                patched_sr, sr_changed = apply_additive_runner_patch(
                    sr,
                    race_date=d,
                    colour=col_val,
                    form_stats=ra_rec.get("form_stats") if isinstance(ra_rec, dict) else None,
                    ra_horsecode=(
                        (ra_rec.get("ra_horsecode") or ra_rec.get("horsecode"))
                        if isinstance(ra_rec, dict)
                        else None
                    ),
                    recent_history=ra_rec.get("recent_history") if isinstance(ra_rec, dict) else None,
                )

                # Hard zero-lookahead verification
                for h_row in patched_sr.get("recent_history") or []:
                    if str(h_row.get("date") or "") >= d:
                        lookahead_violations += 1

                if not is_scr:
                    active_runners_total += 1
                    if patched_sr.get("form_stats"):
                        active_with_form_stats += 1
                    if patched_sr.get("colour"):
                        active_with_colour += 1
                    if patched_sr.get("recent_history"):
                        active_with_rh += 1

                if sr_changed:
                    runners_updated += 1
                    race_changed = True
                new_scored.append(patched_sr)

            candidate_doc = {**r, "scored_runners": new_scored}
            sz = doc_size_bytes(candidate_doc)
            if sz > max_race_doc_bytes:
                max_race_doc_bytes = sz

            if race_changed:
                if sz >= MAX_SAFE_FIRESTORE_DOC_BYTES:
                    oversized_races_skipped.append(f"{rid} ({sz} B)")
                    continue
                meeting_patches.append(("races", rid, {"scored_runners": new_scored}))
                if sample_race is None:
                    sample_runner = next(
                        (x for x in new_scored if not x.get("is_scratched") and x.get("form_stats")),
                        new_scored[0],
                    )
                    sample_race = {
                        "race_id": rid,
                        "date": d,
                        "meeting": m_name,
                        "race_number": rnum,
                        "doc_bytes": sz,
                        "sample_runner": {
                            "runner_number": sample_runner.get("runner_number"),
                            "name": sample_runner.get("name"),
                            "colour": sample_runner.get("colour"),
                            "ra_horsecode": sample_runner.get("ra_horsecode"),
                            "form_stats": sample_runner.get("form_stats"),
                            "recent_history_count": len(sample_runner.get("recent_history") or []),
                            "recent_history_first": (sample_runner.get("recent_history") or [None])[0],
                        },
                    }

        if lookahead_violations > 0:
            raise RuntimeError(f"ABORT: {lookahead_violations} lookahead violations detected in recent_history!")

        if meeting_patches:
            pending_patches.extend(meeting_patches)
            total_patches_prepared += len(meeting_patches)
        meetings_processed_since_ckpt += 1

        if apply_mode and pending_patches and meetings_processed_since_ckpt >= ckpt_every:
            flushed = commit_patches(store, pending_patches)
            written_total += flushed
            checkpoint_flushes += 1
            logger.info(
                "Incremental checkpoint #%d committed %d race patches (cumulative=%d) through %s %s",
                checkpoint_flushes,
                flushed,
                written_total,
                d,
                m_name,
            )
            pending_patches = []
            meetings_processed_since_ckpt = 0

    if lookahead_violations > 0:
        raise RuntimeError(f"ABORT: {lookahead_violations} lookahead violations detected in recent_history!")

    if apply_mode and pending_patches:
        written_total += commit_patches(store, pending_patches)
        checkpoint_flushes += 1
        pending_patches = []

    def _pct(n: int, denom: int) -> float:
        return round((100.0 * n / denom), 1) if denom > 0 else 0.0

    return {
        "mode": "APPLY" if apply_mode else "DRY_RUN",
        "date_range": f"{start}..{end}",
        "skip_ra": skip_ra,
        "skip_ladbrokes": skip_ladbrokes,
        "skip_existing": skip_existing,
        "checkpoint_every": ckpt_every,
        "checkpoint_flushes": checkpoint_flushes,
        "meetings_total": len(by_meeting),
        "meetings_skipped_existing": meetings_skipped_existing,
        "meetings_ra_ok": len(meetings_ra_ok),
        "meetings_ra_skipped_count": len(meetings_ra_skipped),
        "meetings_ra_skipped": meetings_ra_skipped,
        "ladbrokes_races_fetched": ladbrokes_races_fetched,
        "ladbrokes_races_failed": ladbrokes_races_failed,
        "races_to_patch": total_patches_prepared,
        "races_written": written_total,
        "runners_updated": runners_updated,
        "active_runners_total": active_runners_total,
        "form_stats_coverage_pct": _pct(active_with_form_stats, active_runners_total),
        "colour_coverage_pct": _pct(active_with_colour, active_runners_total),
        "recent_history_coverage_pct": _pct(active_with_rh, active_runners_total),
        "lookahead_violations": lookahead_violations,
        "max_race_doc_bytes": max_race_doc_bytes,
        "max_race_doc_kb": round(max_race_doc_bytes / 1024.0, 1),
        "oversized_races_skipped": oversized_races_skipped,
        "sample_race": sample_race,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    p = argparse.ArgumentParser(
        description="Additive backfill for runner colour (Ladbrokes) + form_stats / ra_horsecode / enriched recent_history (RA Form.aspx)."
    )
    p.add_argument("--start", default="2026-11-25")
    p.add_argument("--end", default="2026-12-30")
    p.add_argument("--ra-start", default=None, help="Optional earliest date for RA Form.aspx fetches (e.g. 2026-12-08).")
    p.add_argument("--skip-ra", action="store_true", help="Skip Racing Australia Form.aspx fetches.")
    p.add_argument("--skip-ladbrokes", action="store_true", help="Skip Ladbrokes colour fetches.")
    p.add_argument(
        "--skip-existing",
        action="store_true",
        default=True,
        help="Skip meetings already enriched (>=80%% active runners have form_stats+ra_horsecode) so resumed runs continue cleanly (default: enabled).",
    )
    p.add_argument("--force", action="store_true", help="Re-process already-enriched meetings (disables --skip-existing).")
    p.add_argument(
        "--checkpoint-every",
        type=int,
        default=1,
        help="Commit Firestore patches every N meetings in --apply mode (default: 1 for per-meeting durability).",
    )
    p.add_argument("--delay", type=float, default=3.5, help="Polite per-host delay in seconds (>= 3.0).")
    p.add_argument("--dry-run", action="store_true", help="Preview changes with zero Firestore writes (default).")
    p.add_argument("--apply", action="store_true", help="Write additive patches to Firestore (merge=True).")
    p.add_argument("--allow-today", action="store_true", help="Explicit override permitting backfill on today's active Sydney date.")
    p.add_argument("--snapshot-json", default=None, help="Optional offline snapshot JSON for local dry-runs.")
    args = p.parse_args()

    apply_mode = bool(args.apply) and not bool(args.dry_run)
    res = run_backfill_full_form(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        skip_ra=bool(args.skip_ra),
        skip_ladbrokes=bool(args.skip_ladbrokes),
        ra_start=args.ra_start,
        delay_seconds=float(args.delay),
        snapshot_json=args.snapshot_json,
        skip_existing=(not bool(args.force)) and bool(args.skip_existing),
        checkpoint_every=max(1, int(args.checkpoint_every)),
        allow_today=bool(args.allow_today),
    )
    print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
