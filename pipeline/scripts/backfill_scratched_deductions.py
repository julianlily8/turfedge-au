from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import LadbrokesSource


def _has_existing_scratched_runners(race: Dict[str, Any]) -> bool:
    existing = race.get("scratched_runners")
    if not isinstance(existing, list) or not existing:
        return False
    nums = {int(x) for x in (race.get("scratched_numbers") or []) if str(x).isdigit()}
    covered = {
        int(sr.get("runner_number") or 0)
        for sr in existing
        if isinstance(sr, dict) and int(sr.get("runner_number") or 0) > 0 and sr.get("name")
    }
    return bool(covered) and nums.issubset(covered)


def _race_has_scratchings(race: Dict[str, Any]) -> bool:
    if race.get("scratched_numbers"):
        return True
    if any(isinstance(sr, dict) and sr.get("is_scratched") for sr in (race.get("scored_runners") or [])):
        return True
    return False


def run_backfill_scratched_deductions(
    start: Optional[str] = "2026-11-25",
    end: Optional[str] = "2026-12-26",
    only_with_scratchings: bool = True,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
    delay: float = 3.0,
    max_races: int = 0,
    race_id_filter: Optional[str] = None,
    refresh: bool = False,
) -> Dict[str, Any]:
    """
    Idempotently backfill additive `scratched_runners[]` (with official Ladbrokes
    `win_deduction_cents`, `place_deduction_cents`, `deduction_source: "official"`,
    `scratch_time_utc`, and `pre_scratch_win_odds`) onto `races` documents.
    Strictly leaves `scored_runners` and `settlements` untouched.
    """
    _, races, _, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    in_range_races = [
        r
        for r in races
        if in_date_range(r.get("date"), start, end)
        and (r.get("status") or "").strip().lower() != "abandoned"
    ]
    all_with_scratchings = [r for r in in_range_races if _race_has_scratchings(r)]

    target_races = list(all_with_scratchings if only_with_scratchings else in_range_races)
    target_races.sort(key=lambda r: (str(r.get("date") or ""), str(r.get("meeting_slug") or ""), int(r.get("race_number") or 0)))

    if race_id_filter:
        target_races = [
            r for r in target_races
            if (r.get("race_id") or r.get("_doc_id")) == race_id_filter
        ]
    if max_races > 0:
        target_races = target_races[:max_races]

    http = PoliteHttpClient(min_delay_seconds=max(0.5, float(delay)))
    lb = LadbrokesSource(http)

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    http_calls = 0
    already_populated_races = 0
    failed_fetches = 0
    empty_api_scratchings = 0
    scratched_runners_found = 0
    official_deductions_found = 0
    total_win_deduction_cents_sum = 0
    max_race_doc_bytes = 0
    samples: List[Dict[str, Any]] = []

    total_to_process = len(target_races)
    for idx, r in enumerate(target_races, start=1):
        rid = str(r.get("race_id") or r.get("_doc_id") or "").strip()
        if not rid:
            continue
        if (not refresh) and _has_existing_scratched_runners(r):
            already_populated_races += 1
            continue

        try:
            ev = lb.fetch_race_event(rid, use_cache=True)
            http_calls += 1
        except Exception as exc:
            failed_fetches += 1
            print(f"[scratched_deductions] WARN failed {rid}: {exc}", file=sys.stderr, flush=True)
            continue

        if apply_mode and (http_calls % 25 == 0 or idx == total_to_process):
            print(
                f"[scratched_deductions] progress {idx}/{total_to_process} "
                f"(http={http_calls}, patches={len(patches)}, failed={failed_fetches})",
                file=sys.stderr,
                flush=True,
            )

        ev_scr_runners = ev.get("scratched_runners") or []
        ev_scr_nums = ev.get("scratched_numbers") or []
        if not ev_scr_runners:
            empty_api_scratchings += 1
            continue

        existing_nums = [int(x) for x in (r.get("scratched_numbers") or []) if str(x).isdigit()]
        merged_nums = sorted(set(existing_nums) | {int(x) for x in ev_scr_nums if str(x).isdigit()})

        scratched_runners_found += len(ev_scr_runners)
        race_ded_cents = 0
        for sr in ev_scr_runners:
            wdc = sr.get("win_deduction_cents")
            if isinstance(wdc, (int, float)):
                official_deductions_found += 1
                race_ded_cents += int(wdc)
        total_win_deduction_cents_sum += race_ded_cents

        patch: Dict[str, Any] = {
            "scratched_runners": ev_scr_runners,
            "scratched_numbers": merged_nums,
        }
        if patch["scratched_runners"] != r.get("scratched_runners") or patch["scratched_numbers"] != r.get("scratched_numbers"):
            patches.append(("races", rid, patch))
            max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **patch}))
            if len(samples) < 8:
                samples.append(
                    {
                        "date": r.get("date"),
                        "race": f"{r.get('meeting_name')} R{r.get('race_number')}",
                        "race_id": rid,
                        "scratched_count": len(ev_scr_runners),
                        "total_win_deduction_cents": race_ded_cents,
                        "scratched_runners": [
                            {
                                "runner_number": sr.get("runner_number"),
                                "name": sr.get("name"),
                                "win_deduction_cents": sr.get("win_deduction_cents"),
                                "place_deduction_cents": sr.get("place_deduction_cents"),
                                "deduction_source": sr.get("deduction_source"),
                                "pre_scratch_win_odds": sr.get("pre_scratch_win_odds"),
                                "scratch_time_utc": sr.get("scratch_time_utc"),
                            }
                            for sr in ev_scr_runners
                        ],
                    }
                )

    committed = commit_patches(store, patches) if apply_mode else 0
    full_eta_sec = len(all_with_scratchings) * float(delay)
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "date_range": [start, end],
        "only_with_scratchings": only_with_scratchings,
        "in_range_non_abandoned_races": len(in_range_races),
        "total_races_with_scratchings_in_range": len(all_with_scratchings),
        "estimated_full_run_minutes": round(full_eta_sec / 60.0, 1),
        "target_races_scanned": len(target_races),
        "already_populated_races": already_populated_races,
        "races_to_update": len(patches),
        "empty_api_scratchings": empty_api_scratchings,
        "failed_fetches": failed_fetches,
        "scratched_runners_found": scratched_runners_found,
        "official_deductions_found": official_deductions_found,
        "total_win_deduction_cents_sum": total_win_deduction_cents_sum,
        "ladbrokes_http_calls": http_calls,
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent additive Ladbrokes scratched_runners + official deductions backfill")
    p.add_argument("--start", default="2026-11-25")
    p.add_argument("--end", default="2026-12-26")
    p.add_argument("--only-with-scratchings", action="store_true", default=False)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    p.add_argument("--delay", type=float, default=3.0)
    p.add_argument("--max-races", type=int, default=0)
    p.add_argument("--race-id", default=None)
    p.add_argument("--refresh", action="store_true", default=False)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_scratched_deductions(
        start=args.start,
        end=args.end,
        only_with_scratchings=bool(args.only_with_scratchings or not args.race_id),
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
        delay=args.delay,
        max_races=args.max_races,
        race_id_filter=args.race_id,
        refresh=args.refresh,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
