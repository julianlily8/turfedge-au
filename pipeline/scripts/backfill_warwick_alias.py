from __future__ import annotations

import argparse
import json
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, in_date_range, load_collections


def run_backfill_warwick_alias(
    start: Optional[str] = None,
    end: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Patch display venue fields (`display_name`, `meeting_name`, `track_meta.name`) for QLD Warwick
    cards that were mislabelled as 'Warwick Farm' WITHOUT touching doc IDs, meeting_slug foreign keys,
    or NSW Warwick Farm meetings.
    """
    meetings, races, settlements, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    qld_meeting_keys = set()
    qld_race_ids = set()
    nsw_untouched = 0
    samples: List[Dict[str, Any]] = []

    for m in meetings:
        if not in_date_range(m.get("date"), start, end):
            continue
        st = str(m.get("state") or "").upper()
        name_blob = f"{m.get('name') or ''} {m.get('display_name') or ''} {m.get('meeting_slug') or ''}".lower()
        if st == "NSW" and "warwick" in name_blob:
            nsw_untouched += 1
            continue
        if st == "QLD" and "warwick" in name_blob:
            doc_id = m.get("_doc_id") or f"{m.get('date')}_{m.get('meeting_slug')}"
            qld_meeting_keys.add((m.get("date"), m.get("meeting_slug")))
            needs_fix = (
                "warwick farm" in str(m.get("display_name") or "").lower()
                or "warwick farm" in str((m.get("track_meta") or {}).get("name") or "").lower()
            )
            if needs_fix:
                tm = dict(m.get("track_meta") or {})
                tm["name"] = "Warwick"
                tm["state"] = "QLD"
                tm["aliases"] = ["Warwick"]
                patch = {
                    "name": "Warwick",
                    "display_name": "Warwick",
                    "state": "QLD",
                    "track_meta": tm,
                }
                patches.append(("meetings", doc_id, patch))
                samples.append(
                    {
                        "collection": "meetings",
                        "doc_id": doc_id,
                        "before": {"display_name": m.get("display_name"), "state": m.get("state")},
                        "after": {"display_name": "Warwick", "state": "QLD"},
                    }
                )

    for r in races:
        if not in_date_range(r.get("date"), start, end):
            continue
        st = str(r.get("state") or "").upper()
        rid = r.get("race_id") or r.get("_doc_id")
        if st == "QLD" and ("warwick" in str(r.get("meeting_name") or "").lower() or (r.get("date"), r.get("meeting_slug")) in qld_meeting_keys):
            qld_race_ids.add(rid)
            if "warwick farm" in str(r.get("meeting_name") or "").lower():
                r_patch: Dict[str, Any] = {"meeting_name": "Warwick", "state": "QLD"}
                if isinstance(r.get("settlement"), dict) and "warwick farm" in str(r["settlement"].get("meeting_name") or "").lower():
                    r_patch["settlement"] = {**r["settlement"], "meeting_name": "Warwick", "state": "QLD"}
                patches.append(("races", rid, r_patch))
                if len(samples) < 6:
                    samples.append(
                        {
                            "collection": "races",
                            "doc_id": rid,
                            "before": r.get("meeting_name"),
                            "after": "Warwick",
                        }
                    )

    for s in settlements:
        if not in_date_range(s.get("date"), start, end):
            continue
        sid = s.get("settlement_id") or s.get("_doc_id")
        is_qld_warwick = (
            s.get("race_id") in qld_race_ids
            or (s.get("date"), s.get("meeting_slug")) in qld_meeting_keys
            or (str(s.get("state") or "").upper() == "QLD" and "warwick farm" in str(s.get("meeting_name") or "").lower())
        )
        if is_qld_warwick and (
            "warwick farm" in str(s.get("meeting_name") or "").lower()
            or str(s.get("state") or "").upper() != "QLD"
        ):
            patches.append(("settlements", sid, {"meeting_name": "Warwick", "state": "QLD"}))
            if len(samples) < 8:
                samples.append(
                    {
                        "collection": "settlements",
                        "doc_id": sid,
                        "kind": s.get("kind"),
                        "before": {"meeting_name": s.get("meeting_name"), "state": s.get("state")},
                        "after": {"meeting_name": "Warwick", "state": "QLD"},
                    }
                )

    committed = commit_patches(store, patches) if apply_mode else 0
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "qld_warwick_meetings_found": len(qld_meeting_keys),
        "nsw_warwick_farm_untouched": nsw_untouched,
        "meetings_to_update": sum(1 for c, _, _ in patches if c == "meetings"),
        "races_to_update": sum(1 for c, _, _ in patches if c == "races"),
        "settlements_to_update": sum(1 for c, _, _ in patches if c == "settlements"),
        "total_doc_patches": len(patches),
        "patches_committed": committed,
        "foreign_key_note": "Preserves doc IDs and meeting_slug ('warwick-farm') strictly untouched; updates display labels + state only.",
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent Warwick (QLD) display venue label backfill")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_warwick_alias(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
