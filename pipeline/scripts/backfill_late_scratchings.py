from __future__ import annotations

import argparse
import json
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections


def run_backfill_late_scratchings(
    start: Optional[str] = None,
    end: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Reconcile post-lock late scratchings: flip `scored_runners[].is_scratched = True` for any
    runner already confirmed in `race.scratched_numbers` (official post-race scratching list).
    Strictly reports whether any settlement P/L or Top Pick would be affected (0 expected because
    settlement.py already reads `race.scratched_numbers`), and NEVER modifies `settlements`.
    """
    _, races, settlements, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    target_races = [r for r in races if in_date_range(r.get("date"), start, end)]
    settle_by_rid = {s.get("race_id"): s for s in settlements if s.get("kind") == "race"}

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    runners_flipped = 0
    settlement_impact: List[Dict[str, Any]] = []
    max_race_doc_bytes = 0
    samples: List[Dict[str, Any]] = []

    for r in target_races:
        rid = r.get("race_id") or r.get("_doc_id")
        scr_set = {int(x) for x in (r.get("scratched_numbers") or []) if int(x or 0) > 0}
        if not rid or not scr_set:
            continue
        scored = r.get("scored_runners") or []
        changed = False
        new_scored = []
        for sr in scored:
            sr_c = dict(sr)
            rn = int(sr_c.get("runner_number") or 0)
            if rn in scr_set and not sr_c.get("is_scratched"):
                sr_c["is_scratched"] = True
                changed = True
                runners_flipped += 1
                s = settle_by_rid.get(rid) or {}
                wa = s.get("win_all") or {}
                sh_wa = (s.get("shadow_v1_0") or {}).get("win_all") or {}
                if wa.get("runner_number") == rn and not wa.get("void"):
                    settlement_impact.append({"model": "primary", "date": r.get("date"), "race": f"{r.get('meeting_name')} R{r.get('race_number')}", "runner": sr_c.get("name"), "profit": wa.get("profit")})
                if sh_wa.get("runner_number") == rn and not sh_wa.get("void"):
                    settlement_impact.append({"model": "shadow_v1_0", "date": r.get("date"), "race": f"{r.get('meeting_name')} R{r.get('race_number')}", "runner": sr_c.get("name"), "profit": sh_wa.get("profit")})
                if len(samples) < 8:
                    samples.append({"date": r.get("date"), "race": f"{r.get('meeting_name')} R{r.get('race_number')}", "runner_number": rn, "name": sr_c.get("name")})
            new_scored.append(sr_c)

        if changed:
            patch = {"scored_runners": new_scored}
            patches.append(("races", rid, patch))
            max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **patch}))

    committed = commit_patches(store, patches) if apply_mode else 0
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "races_scanned": len(target_races),
        "races_to_update": len(patches),
        "runners_to_flip_scratched": runners_flipped,
        "settlement_pl_or_top_pick_impact_count": len(settlement_impact),
        "settlement_impact": settlement_impact,
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent post-lock late is_scratched reconciliation")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_late_scratchings(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
