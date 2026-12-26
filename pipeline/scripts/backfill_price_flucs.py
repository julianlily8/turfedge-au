from __future__ import annotations

import argparse
import json
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import LadbrokesSource, extract_clean_price_flucs


def _has_backward_fluc_tail(sr: Dict[str, Any], final_sp_map: Dict[str, Any]) -> bool:
    """Detect earlier backfill bug where pre-jump live_win was appended AFTER closing SP."""
    pf = sr.get("price_flucs")
    if not isinstance(pf, list) or len(pf) < 3:
        return False
    rn = str(sr.get("runner_number") or "")
    sp_raw = final_sp_map.get(rn)
    try:
        sp = float(sp_raw) if sp_raw is not None else 0.0
        last_v = float(pf[-1])
        prev_v = float(pf[-2])
    except (TypeError, ValueError):
        return False
    return sp > 1.0 and abs(last_v - sp) >= 0.05 and abs(prev_v - sp) < 0.05


def run_backfill_price_flucs(
    start: Optional[str] = None,
    end: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
    max_races: int = 0,
    v12_only: bool = False,
    refresh: bool = False,
) -> Dict[str, Any]:
    """
    Idempotently backfill multi-point `price_flucs` on `races[].scored_runners[]` from Ladbrokes
    `/events/{race_id}` (for active runners lacking `price_flucs`, with backward SP tails, or under `--refresh`).
    Skips cleanly when Ladbrokes no longer serves post-race `flucs` without overwriting existing `flucs`.
    Never alters scores, ratings, picks, or settlements.
    """
    _, races, _, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    target_races = [
        r
        for r in races
        if in_date_range(r.get("date"), start, end) and (not v12_only or r.get("model_version") == "v1.2")
    ]
    if max_races > 0:
        target_races = target_races[:max_races]

    http = PoliteHttpClient(min_delay_seconds=3.0)
    lb = LadbrokesSource(http)

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    http_calls = 0
    runners_updated = 0
    already_populated_races = 0
    skipped_no_flucs_races = 0
    max_race_doc_bytes = 0
    samples: List[Dict[str, Any]] = []

    for r in target_races:
        rid = r.get("race_id") or r.get("_doc_id")
        scored = r.get("scored_runners") or []
        if not rid or not scored or (r.get("status") or "").lower() == "abandoned":
            continue
        fsp_map = r.get("final_sp_by_runner") or {}
        active = [sr for sr in scored if not sr.get("is_scratched")]
        needs_race = refresh or any(
            (not (isinstance(sr.get("price_flucs"), list) and len(sr["price_flucs"]) >= 2))
            or _has_backward_fluc_tail(sr, fsp_map)
            for sr in active
        )
        if active and not needs_race:
            already_populated_races += 1
            continue

        try:
            ev = lb.fetch_race_event(rid, use_cache=True)
            http_calls += 1
        except Exception:
            skipped_no_flucs_races += 1
            continue

        lb_by_rn = {int(x.get("runner_number") or 0): x for x in (ev.get("runners") or []) if int(x.get("runner_number") or 0) > 0}
        changed = False
        new_scored = []
        for sr in scored:
            sr_c = dict(sr)
            rn = int(sr_c.get("runner_number") or 0)
            needs_runner = refresh or (
                not (isinstance(sr_c.get("price_flucs"), list) and len(sr_c["price_flucs"]) >= 2)
                or _has_backward_fluc_tail(sr_c, fsp_map)
            )
            if not sr_c.get("is_scratched") and needs_runner:
                lr = lb_by_rn.get(rn) or {}
                raw_lb_flucs = lr.get("flucs") or []
                if len(raw_lb_flucs) >= 2:
                    # On settled/post-jump races, use Ladbrokes' closing live_win (never append an earlier
                    # pre-jump locked price after post-race SP, which created backward spikes like $19 -> $12).
                    terminal_price = lr.get("live_win") or 0.0
                    flucs = extract_clean_price_flucs(
                        raw_lb_flucs,
                        opening_win=sr_c.get("opening_win") or lr.get("opening_win") or 0.0,
                        live_win=terminal_price,
                        max_points=8,
                    )
                    if len(flucs) >= 2 and flucs != sr_c.get("price_flucs"):
                        prev_flucs = sr_c.get("price_flucs")
                        sr_c["price_flucs"] = flucs
                        changed = True
                        runners_updated += 1
                        if len(samples) < 8:
                            samples.append(
                                {
                                    "date": r.get("date"),
                                    "race": f"{r.get('meeting_name')} R{r.get('race_number')}",
                                    "runner": sr_c.get("name"),
                                    "before": prev_flucs,
                                    "after": flucs,
                                }
                            )
            new_scored.append(sr_c)

        if changed:
            patch = {"scored_runners": new_scored}
            patches.append(("races", rid, patch))
            max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **patch}))
        else:
            skipped_no_flucs_races += 1

    committed = commit_patches(store, patches) if apply_mode else 0
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "v12_only": v12_only,
        "refresh": refresh,
        "races_scanned": len(target_races),
        "already_populated_races": already_populated_races,
        "races_to_update": len(patches),
        "skipped_no_flucs_races": skipped_no_flucs_races,
        "runners_updated": runners_updated,
        "ladbrokes_http_calls": http_calls,
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent Ladbrokes price_flucs historical backfill")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    p.add_argument("--max-races", type=int, default=0)
    p.add_argument("--v12-only", action="store_true", default=False)
    p.add_argument("--refresh", action="store_true", default=False)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_price_flucs(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
        max_races=args.max_races,
        v12_only=args.v12_only,
        refresh=args.refresh,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
