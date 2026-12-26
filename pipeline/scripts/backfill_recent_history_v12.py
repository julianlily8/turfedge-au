from __future__ import annotations

import argparse
import json
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.racing_australia import RacingAustraliaFormSource, normalize_horse_name

ALLOWED_RECENT_START_KEYS = (
    "type",
    "date",
    "track",
    "distance_m",
    "track_condition",
    "class_label",
    "finish_pos",
    "field_size",
    "margin_l",
    "barrier",
    "weight_kg",
    "jockey",
    "starting_price",
    "is_spell_before",
)


def sanitize_recent_history_rows(rows: Any, race_date: str, max_items: int = 10) -> List[Dict[str, Any]]:
    """
    Strictly enforce zero-lookahead (`row.date < race_date`) and omit absent/null optional keys
    so stored `recent_history` matches `web/src/lib/types.ts` (`RecentStart[]`) cleanly.
    """
    if not isinstance(rows, list) or not race_date:
        return []
    cleaned: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        r_date = str(raw.get("date") or "").strip()
        r_track = str(raw.get("track") or "").strip()
        r_type = str(raw.get("type") or "").strip().lower()
        if not r_date or len(r_date) != 10 or r_date >= race_date:
            continue
        if r_type not in ("race", "trial", "jumpout") or not r_track:
            continue
        item: Dict[str, Any] = {}
        for k in ALLOWED_RECENT_START_KEYS:
            v = raw.get(k)
            if v is None or v == "":
                continue
            item[k] = v
        sig = (item.get("type"), item.get("date"), item.get("track"), item.get("distance_m"))
        if sig in seen:
            continue
        seen.add(sig)
        cleaned.append(item)
        if len(cleaned) >= max_items:
            break
    return cleaned


def run_backfill_recent_history_v12(
    start: str = "2026-12-23",
    end: str = "2026-12-26",
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
    delay_seconds: float = 4.0,
    refresh: bool = False,
) -> Dict[str, Any]:
    """
    Idempotently backfill structured `recent_history` on `model_version == "v1.2"` races
    (`2026-12-23` & `2026-12-26` ONLY) using meeting-level Racing Australia `Form.aspx` pages
    (1 HTTP request per meeting; NEVER calls per-runner `HorseFullForm.aspx`).
    Preserves scores, ratings, picks, `locked_audit_23pt`, `current_meeting_bias`, and settlements.
    """
    _, races, _, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    v12_races = [
        r
        for r in races
        if r.get("model_version") == "v1.2"
        and in_date_range(r.get("date"), start, end)
        and (r.get("status") or "").lower() != "abandoned"
    ]

    # Group races by (date, state, meeting_slug) so RA Form.aspx is fetched at most once per meeting
    by_meeting: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in v12_races:
        key = (str(r.get("date") or ""), str(r.get("state") or "").upper(), str(r.get("meeting_slug") or r.get("meeting_name") or ""))
        by_meeting[key].append(r)

    http = PoliteHttpClient(min_delay_seconds=max(3.0, float(delay_seconds)), max_retries=0)
    ra = RacingAustraliaFormSource(http)

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    meetings_ok: List[Dict[str, Any]] = []
    meetings_skipped: List[Dict[str, Any]] = []
    runners_updated = 0
    active_runners_total = 0
    active_runners_with_rh_after = 0
    lookahead_violations = 0
    max_race_doc_bytes = 0
    samples: List[Dict[str, Any]] = []

    for (d, state, mslug), m_races in sorted(by_meeting.items()):
        m_name = str(m_races[0].get("meeting_name") or mslug)
        aliases: List[str] = []
        if state == "QLD" and "warwick" in m_name.lower():
            aliases.append("Warwick")
        if "sandown" in m_name.lower():
            aliases.extend(["Sportsbet Sandown Lakeside", "Sandown Lakeside", "Sandown Hillside"])

        # Skip fetching RA only when not forcing refresh and every active runner already has recent_history
        needs_fetch = bool(refresh)
        if not needs_fetch:
            for r in m_races:
                for sr in r.get("scored_runners") or []:
                    if not sr.get("is_scratched") and not (isinstance(sr.get("recent_history"), list) and len(sr["recent_history"]) > 0):
                        needs_fetch = True
                        break
                if needs_fetch:
                    break

        if not needs_fetch:
            meetings_ok.append({"date": d, "state": state, "meeting": m_name, "status": "already_populated"})
            continue

        ra_res = ra.fetch_meeting_form(d, state, m_name, aliases=aliases)
        if not ra_res.get("http_ok"):
            meetings_skipped.append(
                {
                    "date": d,
                    "state": state,
                    "meeting": m_name,
                    "key_tried": ra_res.get("key"),
                    "challenge_blocked": bool(ra_res.get("challenge_blocked")),
                }
            )
            continue

        by_race_name = ra_res.get("by_race_and_name") or {}
        by_name = ra_res.get("by_name") or {}
        m_runners_updated = 0

        for r in sorted(m_races, key=lambda x: int(x.get("race_number") or 0)):
            rid = r.get("race_id") or r.get("_doc_id")
            rnum = int(r.get("race_number") or 0)
            scored = r.get("scored_runners") or []
            changed = False
            new_scored: List[Dict[str, Any]] = []

            for sr in scored:
                sr_c = dict(sr)
                is_scr = bool(sr_c.get("is_scratched"))
                if not is_scr:
                    active_runners_total += 1
                norm_nm = normalize_horse_name(sr_c.get("name") or "")
                rec = by_race_name.get((rnum, norm_nm)) or by_name.get(norm_nm)

                if isinstance(rec, dict) and not is_scr:
                    existing_rh = sr_c.get("recent_history")
                    should_update_rh = refresh or not (isinstance(existing_rh, list) and len(existing_rh) > 0)
                    if should_update_rh:
                        rh = sanitize_recent_history_rows(rec.get("recent_history"), race_date=d, max_items=10)
                        for row in rh:
                            if str(row.get("date") or "") >= d:
                                lookahead_violations += 1
                        if rh and rh != existing_rh:
                            prev_sps = [x.get("starting_price") for x in (existing_rh or []) if isinstance(x, dict) and x.get("type") == "race"][:4]
                            new_sps = [x.get("starting_price") for x in rh if x.get("type") == "race"][:4]
                            sr_c["recent_history"] = rh
                            changed = True
                            runners_updated += 1
                            m_runners_updated += 1
                            if len(samples) < 8:
                                samples.append(
                                    {
                                        "date": d,
                                        "race": f"{m_name} R{rnum}",
                                        "runner": sr_c.get("name"),
                                        "rows": len(rh),
                                        "before_sps": prev_sps,
                                        "after_sps": new_sps,
                                        "first_row": rh[0],
                                    }
                                )
                    # Preserve valid existing is_debutant / career_starts; fill only when missing
                    if sr_c.get("career_starts") is None and rec.get("career_starts") is not None:
                        sr_c["career_starts"] = rec["career_starts"]
                        changed = True
                    if sr_c.get("is_debutant") is None and rec.get("is_debutant") is not None:
                        sr_c["is_debutant"] = rec["is_debutant"]
                        changed = True

                if not is_scr and isinstance(sr_c.get("recent_history"), list) and len(sr_c["recent_history"]) > 0:
                    active_runners_with_rh_after += 1
                new_scored.append(sr_c)

            if changed and rid:
                patch = {"scored_runners": new_scored}
                patches.append(("races", rid, patch))
                max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **patch}))

        meetings_ok.append(
            {
                "date": d,
                "state": state,
                "meeting": m_name,
                "ra_key": ra_res.get("key"),
                "ra_runners_parsed": ra_res.get("runner_count", 0),
                "runners_updated": m_runners_updated,
            }
        )

    assert lookahead_violations == 0, f"Zero-lookahead assertion failed: {lookahead_violations} violations"
    committed = commit_patches(store, patches) if apply_mode else 0
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "date_range": [start, end],
        "v12_races_scanned": len(v12_races),
        "meetings_total": len(by_meeting),
        "meetings_ok_count": len(meetings_ok),
        "meetings_skipped_count": len(meetings_skipped),
        "races_to_update": len(patches),
        "runners_updated": runners_updated,
        "active_runners_with_recent_history_after": f"{active_runners_with_rh_after}/{active_runners_total} ({100*active_runners_with_rh_after/max(1,active_runners_total):.1f}%)",
        "zero_lookahead_violations": lookahead_violations,
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "meetings_ok": meetings_ok,
        "meetings_skipped": meetings_skipped,
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent v1.2-only Racing Australia Form.aspx recent_history backfill")
    p.add_argument("--start", default="2026-12-23")
    p.add_argument("--end", default="2026-12-26")
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    p.add_argument("--delay", type=float, default=4.0)
    p.add_argument("--refresh", action="store_true", default=False)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_recent_history_v12(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
        delay_seconds=args.delay,
        refresh=args.refresh,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
