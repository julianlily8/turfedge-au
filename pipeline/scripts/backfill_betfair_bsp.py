from __future__ import annotations

import argparse
import csv
import io
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.engine.pricing import UNIT_STAKE
from pipeline.src.engine.settlement import compute_bsp_profit_net
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.betfair_bsp import BETFAIR_BSP_BASE, BetfairBspSource, normalize_horse_name

SYDNEY_TZ = ZoneInfo("Australia/Sydney")


def _fetch_csv_cached(
    http: PoliteHttpClient,
    cache: Dict[str, Tuple[Optional[str], str]],
    kind: str,
    ddmmyyyy: str,
) -> Tuple[Optional[str], str]:
    key = f"{kind}_{ddmmyyyy}"
    if key in cache:
        return cache[key]
    url = f"{BETFAIR_BSP_BASE}/dwbfpricesaus{kind}{ddmmyyyy}.csv"
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/csv,text/plain,*/*",
    }
    try:
        text = http.get_text(url, headers=headers, allow_404=True)
        if text is None:
            cache[key] = (None, "404")
        elif "<html" in text[:400].lower():
            cache[key] = (None, "html_blocked")
        else:
            cache[key] = (text, "200")
    except Exception as exc:
        status = "403" if "403" in str(exc) else f"err:{type(exc).__name__}"
        cache[key] = (None, status)
    return cache[key]


def _build_bsp_lookup_for_date(
    date_str: str,
    http: PoliteHttpClient,
    csv_cache: Dict[str, Tuple[Optional[str], str]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Fetch & union BOTH DDMMYYYY and DDMMYYYY+1 CSVs, filtering strictly by AU local date."""
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    tokens = BetfairBspSource._expected_menu_date_tokens(dt)
    lookup: Dict[str, Dict[str, Any]] = {}
    statuses: Dict[str, str] = {}

    for cand in (dt, dt + timedelta(days=1)):
        ddmmyyyy = cand.strftime("%d%m%Y")
        win_csv, st_w = _fetch_csv_cached(http, csv_cache, "win", ddmmyyyy)
        statuses[f"win_{ddmmyyyy}"] = st_w
        if win_csv:
            for row in csv.DictReader(io.StringIO(win_csv)):
                if not BetfairBspSource._row_matches_au_date(row, dt, tokens):
                    continue
                nm = normalize_horse_name(row.get("selection_name") or "")
                if not nm:
                    continue
                try:
                    bsp = float(row.get("bsp") or 0)
                except ValueError:
                    bsp = 0.0
                if bsp <= 0:
                    continue
                lookup[nm] = {
                    "win_bsp": round(bsp, 2),
                    "place_bsp": None,
                    "win_lose": int(row.get("win_lose") or 0),
                    "menu_hint": row.get("menu_hint") or "",
                }

        place_csv, st_p = _fetch_csv_cached(http, csv_cache, "place", ddmmyyyy)
        statuses[f"place_{ddmmyyyy}"] = st_p
        if place_csv:
            for row in csv.DictReader(io.StringIO(place_csv)):
                if not BetfairBspSource._row_matches_au_date(row, dt, tokens):
                    continue
                nm = normalize_horse_name(row.get("selection_name") or "")
                if not nm:
                    continue
                try:
                    pbsp = float(row.get("bsp") or 0)
                except ValueError:
                    pbsp = 0.0
                if pbsp <= 0:
                    continue
                if nm in lookup:
                    lookup[nm]["place_bsp"] = round(pbsp, 2)
                else:
                    lookup[nm] = {
                        "win_bsp": None,
                        "place_bsp": round(pbsp, 2),
                        "win_lose": 0,
                        "menu_hint": row.get("menu_hint") or "",
                    }

    return lookup, statuses


def _patch_win_bet_bsp(
    bet: Optional[Dict[str, Any]],
    bsp_val: Optional[float],
    state: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    if not isinstance(bet, dict):
        return bet, False
    if bet.get("void") or bet.get("scratched") or bet.get("skipped"):
        return bet, False
    if bsp_val is None or bsp_val <= 1.0:
        return bet, False
    stake = float(bet.get("stake") or UNIT_STAKE)
    won = bool(bet.get("won"))
    bsp_profit_net, comm_rate = compute_bsp_profit_net(bsp_val, won=won, state=state, stake=stake, is_void=False)
    if (
        bet.get("betfair_bsp") == bsp_val
        and bet.get("bsp_profit") is not None
        and bet.get("bsp_profit_net") == bsp_profit_net
        and bet.get("bsp_commission_rate") == comm_rate
    ):
        return bet, False
    updated = dict(bet)
    bsp_ret = round(stake * bsp_val, 2) if won else 0.0
    bsp_profit = round(bsp_ret - stake, 2)
    updated["betfair_bsp"] = bsp_val
    updated["bsp_return"] = bsp_ret
    updated["bsp_profit"] = bsp_profit
    updated["bsp_profit_net"] = bsp_profit_net
    updated["bsp_commission_rate"] = comm_rate
    return updated, True


def run_backfill_betfair_bsp(
    start: Optional[str] = None,
    end: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    _, races, settlements, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    target_races = [r for r in races if in_date_range(r.get("date"), start, end)]
    target_settlements = [
        s for s in settlements if s.get("kind") == "race" and in_date_range(s.get("date"), start, end)
    ]
    dates = sorted({r["date"] for r in target_races if r.get("date")})

    http = PoliteHttpClient(min_delay_seconds=0.4)
    csv_cache: Dict[str, Tuple[Optional[str], str]] = {}
    lookup_by_date: Dict[str, Dict[str, Any]] = {}
    status_by_date: Dict[str, Dict[str, str]] = {}
    for d in dates:
        lookup_by_date[d], status_by_date[d] = _build_bsp_lookup_for_date(d, http, csv_cache)

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    race_updates = 0
    settle_updates = 0
    matched_active_runners = 0
    total_active_runners = 0
    matched_top_picks = 0
    total_top_picks = 0
    unmatched_dec26_races: List[str] = []
    unmatched_non_scratched_runners: List[Dict[str, Any]] = []
    max_race_doc_bytes = 0
    samples: List[Dict[str, Any]] = []

    race_by_id = {r.get("race_id") or r.get("_doc_id"): r for r in target_races}

    for r in target_races:
        d = r.get("date")
        rid = r.get("race_id") or r.get("_doc_id")
        if not d or not rid or (r.get("status") or "").lower() == "abandoned":
            continue
        bmap = lookup_by_date.get(d) or {}
        win_by_rn: Dict[str, float] = dict(r.get("betfair_bsp_by_runner") or {})
        place_by_rn: Dict[str, float] = dict(r.get("betfair_place_bsp_by_runner") or {})
        scratched_nums = {int(x) for x in (r.get("scratched_numbers") or []) if int(x or 0) > 0}
        race_matched_any = False
        changed = False

        for sr in r.get("scored_runners") or []:
            rn = int(sr.get("runner_number") or 0)
            if sr.get("is_scratched") or rn in scratched_nums:
                continue
            total_active_runners += 1
            norm = normalize_horse_name(sr.get("name") or "")
            entry = bmap.get(norm)
            if entry and entry.get("win_bsp"):
                matched_active_runners += 1
                race_matched_any = True
                if win_by_rn.get(str(rn)) != entry["win_bsp"]:
                    win_by_rn[str(rn)] = entry["win_bsp"]
                    changed = True
                if entry.get("place_bsp") and place_by_rn.get(str(rn)) != entry["place_bsp"]:
                    place_by_rn[str(rn)] = entry["place_bsp"]
                    changed = True
            else:
                if bmap:  # CSV existed for date, yet active runner absent -> candidate late scratching!
                    unmatched_non_scratched_runners.append(
                        {
                            "date": d,
                            "race_id": rid,
                            "meeting": r.get("meeting_name"),
                            "race_number": r.get("race_number"),
                            "runner_number": rn,
                            "name": sr.get("name"),
                        }
                    )

        if d == "2026-12-26" and not race_matched_any:
            unmatched_dec26_races.append(f"{r.get('meeting_name')} R{r.get('race_number')} ({r.get('state')})")

        if changed:
            patch = {
                "betfair_bsp_by_runner": win_by_rn,
                "betfair_place_bsp_by_runner": place_by_rn,
            }
            patches.append(("races", rid, patch))
            race_updates += 1
            max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **patch}))

    for s in target_settlements:
        d = s.get("date")
        sid = s.get("settlement_id") or s.get("_doc_id")
        if not d or not sid:
            continue
        bmap = lookup_by_date.get(d) or {}
        wa = s.get("win_all") or {}
        if wa.get("void") or wa.get("scratched") or wa.get("skipped"):
            continue
        total_top_picks += 1
        norm_top = normalize_horse_name(wa.get("runner_name") or "")
        top_entry = bmap.get(norm_top)
        top_bsp = top_entry.get("win_bsp") if top_entry else None
        if top_bsp:
            matched_top_picks += 1

        race_for_s = race_by_id.get(sid) or {}
        s_state = str(s.get("state") or race_for_s.get("state") or "").strip().upper() or None
        new_wa, ch_wa = _patch_win_bet_bsp(wa, top_bsp, state=s_state)
        new_ov, ch_ov = _patch_win_bet_bsp(s.get("win_overlay"), top_bsp, state=s_state)
        ch_sh = False
        new_sh = None
        if isinstance(s.get("shadow_v1_0"), dict):
            sh = dict(s["shadow_v1_0"])
            sh_wa = sh.get("win_all") or {}
            sh_norm = normalize_horse_name(sh_wa.get("runner_name") or "")
            sh_entry = bmap.get(sh_norm)
            sh_bsp = sh_entry.get("win_bsp") if sh_entry else None
            upd_sh_wa, ch_sh_wa = _patch_win_bet_bsp(sh_wa, sh_bsp, state=s_state)
            upd_sh_ov, ch_sh_ov = _patch_win_bet_bsp(sh.get("win_overlay"), sh_bsp, state=s_state)
            if ch_sh_wa or ch_sh_ov:
                sh["win_all"] = upd_sh_wa
                if upd_sh_ov is not None:
                    sh["win_overlay"] = upd_sh_ov
                new_sh = sh
                ch_sh = True

        if ch_wa or ch_ov or ch_sh:
            s_patch: Dict[str, Any] = {"bsp_reconciled": True}
            if ch_wa:
                s_patch["win_all"] = new_wa
            if ch_ov:
                s_patch["win_overlay"] = new_ov
            if ch_sh and new_sh is not None:
                s_patch["shadow_v1_0"] = new_sh
            patches.append(("settlements", sid, s_patch))
            settle_updates += 1
            if len(samples) < 5:
                samples.append(
                    {
                        "date": d,
                        "race": f"{s.get('meeting_name')} R{s.get('race_number')}",
                        "runner": wa.get("runner_name"),
                        "before_bsp": wa.get("betfair_bsp"),
                        "after_bsp": top_bsp,
                        "won": wa.get("won"),
                        "bsp_profit": (new_wa or {}).get("bsp_profit"),
                    }
                )

    committed = commit_patches(store, patches) if apply_mode else 0
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "date_range": [dates[0] if dates else None, dates[-1] if dates else None],
        "http_csv_requests": len(csv_cache),
        "csv_200_count": sum(1 for _, st in csv_cache.values() if st == "200"),
        "csv_404_count": sum(1 for _, st in csv_cache.values() if st == "404"),
        "csv_403_count": sum(1 for _, st in csv_cache.values() if st == "403"),
        "races_scanned": len(target_races),
        "races_to_update": race_updates,
        "settlements_scanned": len(target_settlements),
        "settlements_to_update": settle_updates,
        "active_runner_match": f"{matched_active_runners}/{total_active_runners} ({100*matched_active_runners/max(1,total_active_runners):.1f}%)",
        "top_pick_match": f"{matched_top_picks}/{total_top_picks} ({100*matched_top_picks/max(1,total_top_picks):.1f}%)",
        "unmatched_dec26_races_count": len(unmatched_dec26_races),
        "unmatched_dec26_races": unmatched_dec26_races[:15],
        "unmatched_active_runners_in_covered_dates": len(unmatched_non_scratched_runners),
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent Betfair BSP historical backfill (2-day CSV union)")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_betfair_bsp(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
