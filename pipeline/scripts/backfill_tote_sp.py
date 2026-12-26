from __future__ import annotations

import argparse
import json
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, doc_size_bytes, in_date_range, load_collections
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import LadbrokesSource


def _extract_event_sp_and_one_pool(ev: Dict[str, Any]) -> Tuple[Dict[str, float], Dict[str, float]]:
    """
    Return `(fixed_sp_by_runner, one_pool_win_div_by_runner)` separately so closing-SP CLV
    uses ONE consistent pool (Fixed SP) across both winners and losers, while preserving
    `best_tote_win` (TAB One Pool dividend) as an intact reference.
    """
    fixed_sp: Dict[str, float] = {}
    one_pool: Dict[str, float] = {}

    div_bt = (ev.get("dividends") or {}).get("best_tote_win") or {}
    for rn_k, val in div_bt.items():
        try:
            fv = float(val or 0.0)
            if fv > 1.0:
                one_pool[str(rn_k)] = round(fv, 2)
        except (TypeError, ValueError):
            pass

    for lr in ev.get("runners") or []:
        rn = int(lr.get("runner_number") or 0)
        if rn <= 0 or lr.get("is_scratched"):
            continue
        flucs = [float(x) for x in (lr.get("flucs") or []) if x is not None and float(x) > 1.0]
        sp_val = float(lr.get("live_win") or 0.0)
        if sp_val <= 1.0 and flucs:
            sp_val = flucs[-1]
        if sp_val > 1.0:
            fixed_sp[str(rn)] = round(sp_val, 2)

    return fixed_sp, one_pool


def _resolve_consistent_sp(
    rn: str,
    existing_bet: Dict[str, Any],
    fixed_sp_map: Dict[str, float],
    one_pool_map: Dict[str, float],
) -> Tuple[Optional[float], Optional[str], Optional[float]]:
    """
    Resolve `(target_tote_sp, tote_sp_source, one_pool_win_div)` for a single win bet.
    Prefers Fixed SP (`fixed_sp_map[rn]`) on BOTH winners and losers for same-pool CLV;
    falls back to One Pool win dividend ONLY when Fixed SP is absent.
    """
    fsp_raw = fixed_sp_map.get(rn)
    fsp = round(float(fsp_raw), 2) if isinstance(fsp_raw, (int, float)) and float(fsp_raw) > 1.0 else None

    op_raw = one_pool_map.get(rn)
    if not (isinstance(op_raw, (int, float)) and float(op_raw) > 1.0):
        # Preserve any previously recorded winning TAB One Pool dividend
        op_raw = existing_bet.get("one_pool_win_div")
        if not (isinstance(op_raw, (int, float)) and float(op_raw) > 1.0) and existing_bet.get("won"):
            prev_ts = existing_bet.get("tote_sp")
            if isinstance(prev_ts, (int, float)) and float(prev_ts) > 1.0 and existing_bet.get("tote_sp_source") != "fixed_sp":
                op_raw = prev_ts
    one_pool = round(float(op_raw), 2) if isinstance(op_raw, (int, float)) and float(op_raw) > 1.0 else None

    if fsp is not None:
        return fsp, "fixed_sp", one_pool
    if one_pool is not None:
        return one_pool, "one_pool_win_div", one_pool
    prev = existing_bet.get("tote_sp")
    if isinstance(prev, (int, float)) and float(prev) > 1.0:
        return round(float(prev), 2), existing_bet.get("tote_sp_source") or "one_pool_win_div", one_pool
    return None, None, one_pool


def run_backfill_tote_sp(
    start: Optional[str] = None,
    end: Optional[str] = None,
    apply_mode: bool = False,
    snapshot_json: Optional[str] = None,
    fetch_ladbrokes: bool = True,
) -> Dict[str, Any]:
    _, races, settlements, store = load_collections(snapshot_json=snapshot_json, apply_mode=apply_mode)
    race_by_id = {r.get("race_id") or r.get("_doc_id"): r for r in races}
    target_settlements = [
        s for s in settlements if s.get("kind") == "race" and in_date_range(s.get("date"), start, end)
    ]

    http = PoliteHttpClient(min_delay_seconds=3.0)
    ladbrokes = LadbrokesSource(http) if fetch_ladbrokes else None

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    http_calls = 0
    already_fixed_sp = 0
    winners_aligned_to_fixed_sp = 0
    winners_kept_one_pool = 0
    losers_recovered_local = 0
    losers_recovered_api = 0
    shadow_only_updates = 0
    still_missing = 0
    before_had_any_sp = 0
    after_fixed_sp = 0
    after_one_pool_fallback = 0
    per_date = defaultdict(lambda: {"fixed_sp": 0, "one_pool_only": 0, "missing": 0})
    samples: List[Dict[str, Any]] = []
    max_race_doc_bytes = 0

    for s in target_settlements:
        d = s.get("date") or ""
        sid = s.get("settlement_id") or s.get("_doc_id")
        rid = s.get("race_id") or sid
        wa = s.get("win_all") or {}
        if wa.get("void") or wa.get("scratched") or wa.get("skipped"):
            continue

        rn = str(wa.get("runner_number") or "")
        sh = s.get("shadow_v1_0") if isinstance(s.get("shadow_v1_0"), dict) else None
        sh_wa = (sh.get("win_all") or {}) if sh else {}
        sh_rn = str(sh_wa.get("runner_number") or "") if sh_wa and not sh_wa.get("void") and not sh_wa.get("scratched") else ""

        wa_prev_sp = wa.get("tote_sp")
        wa_had_any = isinstance(wa_prev_sp, (int, float)) and float(wa_prev_sp) > 1.0
        if wa_had_any:
            before_had_any_sp += 1

        r = race_by_id.get(rid) or {}
        fsp: Dict[str, float] = dict(r.get("final_sp_by_runner") or {})
        one_pool_map: Dict[str, float] = dict(((r.get("dividends") or {}).get("best_tote_win") or {}))
        used_api = False

        # Fetch Ladbrokes event if either primary OR shadow runner lacks Fixed SP in stored `final_sp_by_runner`
        need_wa_fsp = not (isinstance(fsp.get(rn), (int, float)) and float(fsp[rn]) > 1.0)
        need_sh_fsp = bool(sh_rn) and not (isinstance(fsp.get(sh_rn), (int, float)) and float(fsp[sh_rn]) > 1.0)

        if (need_wa_fsp or need_sh_fsp) and ladbrokes is not None and rid:
            try:
                ev = ladbrokes.fetch_race_event(rid, use_cache=True)
                http_calls += 1
                fetched_fsp, fetched_op = _extract_event_sp_and_one_pool(ev)
                if fetched_fsp:
                    fsp.update(fetched_fsp)
                    used_api = True
                if fetched_op:
                    for k, v in fetched_op.items():
                        one_pool_map.setdefault(k, v)
            except Exception:
                pass

        wa_sp, wa_src, wa_op = _resolve_consistent_sp(rn, wa, fsp, one_pool_map)
        sh_sp, sh_src, sh_op = (
            _resolve_consistent_sp(sh_rn, sh_wa, fsp, one_pool_map) if sh_rn else (None, None, None)
        )

        # Accounting on primary win_all
        if wa_sp is not None and wa_src == "fixed_sp":
            after_fixed_sp += 1
            per_date[d]["fixed_sp"] += 1
            if wa.get("won"):
                if wa_had_any and wa.get("tote_sp_source") == "fixed_sp" and abs(float(wa_prev_sp) - wa_sp) < 0.005:
                    already_fixed_sp += 1
                else:
                    winners_aligned_to_fixed_sp += 1
            else:
                if wa_had_any and wa.get("tote_sp_source") == "fixed_sp" and abs(float(wa_prev_sp) - wa_sp) < 0.005:
                    already_fixed_sp += 1
                elif used_api:
                    losers_recovered_api += 1
                else:
                    losers_recovered_local += 1
        elif wa_sp is not None:
            after_one_pool_fallback += 1
            per_date[d]["one_pool_only"] += 1
            if wa.get("won"):
                winners_kept_one_pool += 1
        else:
            still_missing += 1
            per_date[d]["missing"] += 1

        s_patch: Dict[str, Any] = {}
        wa_changed = (
            wa_sp is not None
            and (
                wa.get("tote_sp") != wa_sp
                or wa.get("tote_sp_source") != wa_src
                or (wa_op is not None and wa.get("one_pool_win_div") != wa_op)
            )
        )
        if wa_changed:
            upd_wa = {**wa, "tote_sp": wa_sp, "tote_sp_source": wa_src}
            if wa_op is not None:
                upd_wa["one_pool_win_div"] = wa_op
            s_patch["win_all"] = upd_wa
            if isinstance(s.get("win_overlay"), dict):
                upd_ov = {**s["win_overlay"], "tote_sp": wa_sp, "tote_sp_source": wa_src}
                if wa_op is not None:
                    upd_ov["one_pool_win_div"] = wa_op
                s_patch["win_overlay"] = upd_ov

        sh_changed = (
            bool(sh and sh_rn and sh_sp is not None)
            and (
                sh_wa.get("tote_sp") != sh_sp
                or sh_wa.get("tote_sp_source") != sh_src
                or (sh_op is not None and sh_wa.get("one_pool_win_div") != sh_op)
            )
        )
        if sh_changed and sh is not None:
            upd_sh = dict(sh)
            upd_sh_wa = {**sh_wa, "tote_sp": sh_sp, "tote_sp_source": sh_src}
            if sh_op is not None:
                upd_sh_wa["one_pool_win_div"] = sh_op
            upd_sh["win_all"] = upd_sh_wa
            if isinstance(sh.get("win_overlay"), dict):
                upd_sh_ov = {**sh["win_overlay"], "tote_sp": sh_sp, "tote_sp_source": sh_src}
                if sh_op is not None:
                    upd_sh_ov["one_pool_win_div"] = sh_op
                upd_sh["win_overlay"] = upd_sh_ov
            s_patch["shadow_v1_0"] = upd_sh
            if not wa_changed:
                shadow_only_updates += 1

        if s_patch:
            patches.append(("settlements", sid, s_patch))
            r_patch: Dict[str, Any] = {"settlement": {**(r.get("settlement") or {}), **s_patch}}
            if used_api and fsp:
                r_patch["final_sp_by_runner"] = fsp
            patches.append(("races", rid, r_patch))
            max_race_doc_bytes = max(max_race_doc_bytes, doc_size_bytes({**r, **r_patch}))
            if len(samples) < 6:
                samples.append(
                    {
                        "date": d,
                        "race": f"{s.get('meeting_name')} R{s.get('race_number')}",
                        "runner": wa.get("runner_name"),
                        "won": bool(wa.get("won")),
                        "before_tote_sp": wa_prev_sp,
                        "after_tote_sp": wa_sp,
                        "tote_sp_source": wa_src,
                        "one_pool_win_div": wa_op,
                    }
                )

    committed = commit_patches(store, patches) if apply_mode else 0
    total_active = after_fixed_sp + after_one_pool_fallback + still_missing
    after_any = after_fixed_sp + after_one_pool_fallback
    return {
        "mode": "apply" if apply_mode else "dry-run",
        "settlements_scanned": total_active,
        "coverage_before": f"{before_had_any_sp}/{total_active} ({100*before_had_any_sp/max(1,total_active):.1f}%)",
        "coverage_after_total": f"{after_any}/{total_active} ({100*after_any/max(1,total_active):.1f}%)",
        "coverage_after_fixed_sp_same_pool": f"{after_fixed_sp}/{total_active} ({100*after_fixed_sp/max(1,total_active):.1f}%)",
        "one_pool_fallback_only": after_one_pool_fallback,
        "winners_aligned_to_fixed_sp": winners_aligned_to_fixed_sp,
        "winners_kept_one_pool": winners_kept_one_pool,
        "losers_recovered_local": losers_recovered_local,
        "losers_recovered_api": losers_recovered_api,
        "shadow_only_updates": shadow_only_updates,
        "still_missing": still_missing,
        "ladbrokes_http_calls": http_calls,
        "total_doc_patches": len(patches),
        "max_race_doc_bytes": max_race_doc_bytes,
        "patches_committed": committed,
        "per_date": dict(sorted(per_date.items())),
        "samples": samples,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Idempotent same-pool Fixed SP (tote_sp) historical backfill")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--dry-run", action="store_true", default=False)
    p.add_argument("--apply", action="store_true", default=False)
    p.add_argument("--snapshot-json", default=None)
    p.add_argument("--no-fetch-ladbrokes", action="store_true", default=False)
    args = p.parse_args()
    apply_mode = bool(args.apply and not args.dry_run)
    res = run_backfill_tote_sp(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        snapshot_json=args.snapshot_json,
        fetch_ladbrokes=not args.no_fetch_ladbrokes,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
