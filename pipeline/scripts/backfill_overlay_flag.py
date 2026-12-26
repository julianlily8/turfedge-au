from __future__ import annotations

import argparse
import json
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.engine.pricing import MIN_WIN_ODDS


def run_backfill_overlay_flag(
    start: Optional[str] = None,
    end: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Fix historical bogus `is_value_overlay = True` flags caused by the $151.00 rated_price display cap
    (e.g. $201-$401 outsiders where unclipped p_win <= 1 / live_win) or < $1.50 odds-on runners.
    Leaves rated_price, composite_score, probabilities, Top Picks, and shadow_v1_0 100% untouched.
    """
    _, races, _, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    target_races = [r for r in races if in_date_range(r.get("date"), start, end)]

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    runners_fixed = 0
    win_sel_affected = 0
    max_race_doc_bytes = 0
    samples: List[Dict[str, Any]] = []

    for r in target_races:
        rid = r.get("race_id") or r.get("_doc_id")
        scored = r.get("scored_runners") or []
        if not rid or not scored:
            continue

        race_changed = False
        new_scored = []
        fixed_rns = set()

        for sr in scored:
            sr_copy = dict(sr)
            if sr_copy.get("is_value_overlay"):
                lw = float(sr_copy.get("live_win") or 0.0)
                p_win = float((sr_copy.get("probabilities") or {}).get("win") or 0.0)
                should_be_overlay = bool(
                    lw >= MIN_WIN_ODDS and p_win > 0.0 and p_win > (1.0 / lw) + 1e-9
                )
                if not should_be_overlay:
                    old_edge = sr_copy.get("edge_pct")
                    new_edge = round(((p_win * lw) - 1.0) * 100.0, 1) if (lw > 1.0 and p_win > 0.0) else 0.0
                    sr_copy["is_value_overlay"] = False
                    sr_copy["edge_pct"] = new_edge
                    race_changed = True
                    runners_fixed += 1
                    fixed_rns.add(sr_copy.get("runner_number"))
                    if len(samples) < 8:
                        samples.append(
                            {
                                "date": r.get("date"),
                                "race": f"{r.get('meeting_name')} R{r.get('race_number')}",
                                "runner": sr_copy.get("name"),
                                "live_win": lw,
                                "rated_price": sr_copy.get("rated_price"),
                                "p_win": round(p_win, 5),
                                "before_overlay": True,
                                "after_overlay": False,
                                "before_edge": old_edge,
                                "after_edge": new_edge,
                            }
                        )
            new_scored.append(sr_copy)

        if race_changed:
            patch: Dict[str, Any] = {"scored_runners": new_scored}
            if isinstance(r.get("top_10"), list):
                new_t10 = []
                for t in r["top_10"]:
                    if isinstance(t, dict) and t.get("runner_number") in fixed_rns:
                        new_t10.append({**t, "is_value_overlay": False})
                    else:
                        new_t10.append(t)
                patch["top_10"] = new_t10
            if isinstance(r.get("win_selection"), dict) and r["win_selection"].get("runner_number") in fixed_rns:
                win_sel_affected += 1
                matched_sr = next((x for x in new_scored if x.get("runner_number") == r["win_selection"].get("runner_number")), None)
                patch["win_selection"] = {
                    **r["win_selection"],
                    "is_value_overlay": False,
                    "edge_pct": matched_sr.get("edge_pct") if matched_sr else r["win_selection"].get("edge_pct"),
                }
            patches.append(("races", rid, patch))
            max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **patch}))

    committed = commit_patches(store, patches) if apply_mode else 0
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "races_scanned": len(target_races),
        "races_to_update": len(patches),
        "runners_fixed": runners_fixed,
        "win_selections_affected": win_sel_affected,
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent bogus is_value_overlay ($151 cap / <$1.50) backfill")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_overlay_flag(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
