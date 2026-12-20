from __future__ import annotations

import concurrent.futures
import copy
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from pipeline.src.engine.pricing import UNIT_STAKE
from pipeline.src.engine.settlement import _finish_position_map, _srm_leg_won
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import LadbrokesSource

AU_TZ = ZoneInfo("Australia/Sydney")
V1_1_START_DATE = "2026-12-06"
CORE_STATES = {"VIC", "NSW", "SA"}

FALLBACK_VENUE_STATE = {
    "wyong": "NSW",
    "hawkesbury": "NSW",
    "canterbury": "NSW",
    "canterbury park": "NSW",
    "randwick": "NSW",
    "royal randwick": "NSW",
    "rosehill": "NSW",
    "warwick farm": "NSW",
    "newcastle": "NSW",
    "gosford": "NSW",
    "kembla grange": "NSW",
    "geelong": "VIC",
    "ladbrokes geelong": "VIC",
    "mornington": "VIC",
    "pakenham": "VIC",
    "flemington": "VIC",
    "caulfield": "VIC",
    "sandown": "VIC",
    "moonee valley": "VIC",
    "cranbourne": "VIC",
    "bendigo": "VIC",
    "ballarat": "VIC",
    "ipswich": "QLD",
    "doomben": "QLD",
    "eagle farm": "QLD",
    "sunshine coast": "QLD",
    "gold coast": "QLD",
    "launceston": "TAS",
    "hobart": "TAS",
    "morphettville": "SA",
    "ascot": "WA",
    "belmont": "WA",
    "warrnambool": "VIC",
    "wodonga": "VIC",
    "traralgon": "VIC",
    "queanbeyan": "NSW",
    "albury": "NSW",
    "wagga": "NSW",
    "scone": "NSW",
    "grafton": "NSW",
    "coffs harbour": "NSW",
    "tamworth": "NSW",
    "dubbo": "NSW",
    "mudgee": "NSW",
    "rockhampton": "QLD",
    "townsville": "QLD",
    "toowoomba": "QLD",
    "kalgoorlie": "WA",
    "bunbury": "WA",
    "pinjarra": "WA",
    "pinjarra park": "WA",
    "devonport": "TAS",
    "canberra": "ACT",
    "darwin": "NT",
    "fannie bay": "NT",
    "alice springs": "NT",
    "murray bridge": "SA",
    "gawler": "SA",
    "strathalbyn": "SA",
}


def _date_range(start_date: str, end_date: str) -> List[str]:
    d0 = datetime.strptime(start_date, "%Y-%m-%d").date()
    d1 = datetime.strptime(end_date, "%Y-%m-%d").date()
    out: List[str] = []
    cur = d0
    while cur <= d1:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return out


def _model_version(doc: Dict[str, Any]) -> str:
    mv = doc.get("model_version")
    if mv in ("v1.0", "v1.1"):
        return str(mv)
    return "v1.1" if str(doc.get("date") or "") >= V1_1_START_DATE else "v1.0"


def _resolve_state(doc: Dict[str, Any], state_lookup: Dict[str, str]) -> str:
    rid = doc.get("race_id")
    if rid and rid in state_lookup:
        return state_lookup[rid]
    mk = f"{doc.get('date')}_{doc.get('meeting_slug')}"
    if mk in state_lookup:
        return state_lookup[mk]
    slug = str(doc.get("meeting_slug") or "").strip().lower()
    if slug in state_lookup:
        return state_lookup[slug]
    mname = str(doc.get("meeting_name") or "").strip().lower()
    if mname in state_lookup:
        return state_lookup[mname]
    if mname in FALLBACK_VENUE_STATE:
        return FALLBACK_VENUE_STATE[mname]
    if slug in FALLBACK_VENUE_STATE:
        return FALLBACK_VENUE_STATE[slug]
    return "AUS"


def _is_exotic_void(bet: Optional[Dict[str, Any]]) -> bool:
    if not bet or bet.get("void") or bet.get("skipped"):
        return True
    if str(bet.get("status") or "").upper() == "VOID":
        return True
    if bet.get("combos_live") is not None and int(bet["combos_live"]) <= 0:
        return True
    eff = bet.get("effective_stake") if bet.get("effective_stake") is not None else bet.get("stake")
    try:
        return float(eff or 0.0) <= 0.0
    except (TypeError, ValueError):
        return True


def _effective_stake(bet: Optional[Dict[str, Any]]) -> float:
    if not bet or _is_exotic_void(bet):
        return 0.0
    eff = bet.get("effective_stake") if bet.get("effective_stake") is not None else bet.get("stake")
    if eff is None:
        return 10.0
    return round(float(eff), 2)


def _compute_metrics_snapshot(
    settlements: List[Dict[str, Any]],
    state_lookup: Dict[str, str],
    legacy_null_pos_is_void: bool = False,
) -> Dict[str, Dict[str, Dict[str, float]]]:
    """Compute Win All, Win Overlay, 2L/3L/4L SRM, and Core Rollup across v1.0 Global, v1.1 Core, and v1.1 VIC."""

    def _empty() -> Dict[str, Dict[str, float]]:
        return {
            k: {"bets": 0, "wins": 0, "staked": 0.0, "ret": 0.0}
            for k in ("win_all", "win_overlay", "srm_2leg", "srm_3leg", "srm_4leg", "exacta", "trifecta")
        }

    def _add(buckets: Dict[str, Dict[str, float]], key: str, stake: float, won: bool, ret: float) -> None:
        if stake <= 0.0:
            return
        b = buckets[key]
        b["bets"] += 1
        if won:
            b["wins"] += 1
        b["staked"] += stake
        b["ret"] += ret

    def _eval(docs: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
        buckets = _empty()
        for s in docs:
            if s.get("kind") != "race":
                continue
            wa = s.get("win_all")
            win_void = bool(
                wa
                and (
                    wa.get("void")
                    or wa.get("scratched")
                    or wa.get("skipped")
                    or float(wa.get("stake") or 0.0) <= 0.0
                    or (legacy_null_pos_is_void and wa.get("finish_position") is None)
                )
            )
            if wa and not win_void:
                _add(buckets, "win_all", float(wa["stake"]), bool(wa.get("won")), float(wa.get("return") or 0.0))

            wo = s.get("win_overlay")
            if wo and not wo.get("skipped") and not win_void and not wo.get("void") and not wo.get("scratched") and float(wo.get("stake") or 0.0) > 0.0:
                _add(buckets, "win_overlay", float(wo["stake"]), bool(wo.get("won")), float(wo.get("return") or 0.0))

            for srm in s.get("srm") or []:
                if srm.get("void") or srm.get("skipped") or float(srm.get("stake") or 0.0) <= 0.0:
                    continue
                k = f"srm_{int(srm.get('leg_count') or 0)}leg"
                if k in buckets:
                    _add(buckets, k, float(srm["stake"]), bool(srm.get("won")), float(srm.get("return") or 0.0))

            for ex_key in ("exacta", "trifecta"):
                ex = s.get(ex_key)
                if ex and not _is_exotic_void(ex):
                    st = _effective_stake(ex)
                    _add(buckets, ex_key, st, bool(ex.get("won")), float(ex.get("return") or 0.0))

        rollup_keys = ("win_all", "exacta", "trifecta")
        buckets["core_rollup"] = {
            "bets": sum(buckets[k]["bets"] for k in rollup_keys),
            "wins": sum(buckets[k]["wins"] for k in rollup_keys),
            "staked": sum(buckets[k]["staked"] for k in rollup_keys),
            "ret": sum(buckets[k]["ret"] for k in rollup_keys),
        }

        out: Dict[str, Dict[str, float]] = {}
        for k in ("win_all", "win_overlay", "srm_2leg", "srm_3leg", "srm_4leg", "core_rollup"):
            b = buckets[k]
            net = round(b["ret"] - b["staked"], 2)
            pot = round((net / b["staked"]) * 100.0, 1) if b["staked"] > 0 else 0.0
            out[k] = {
                "bets": int(b["bets"]),
                "wins": int(b["wins"]),
                "staked": round(b["staked"], 2),
                "ret": round(b["ret"], 2),
                "net": net,
                "pot": pot,
            }
        return out

    v10_docs: List[Dict[str, Any]] = []
    v11_core_docs: List[Dict[str, Any]] = []
    v11_vic_docs: List[Dict[str, Any]] = []

    for s in settlements:
        if s.get("kind") != "race":
            continue
        mv = _model_version(s)
        st = _resolve_state(s, state_lookup)
        if mv == "v1.0":
            v10_docs.append(s)
        else:
            if st in CORE_STATES:
                v11_core_docs.append(s)
            if st == "VIC":
                v11_vic_docs.append(s)
            sh = s.get("shadow_v1_0")
            if isinstance(sh, dict):
                v10_docs.append(
                    {
                        **s,
                        "model_version": "v1.0",
                        "win_all": sh.get("win_all"),
                        "win_overlay": sh.get("win_overlay"),
                        "srm": sh.get("srm") or [],
                        "exacta": sh.get("exacta"),
                        "trifecta": sh.get("trifecta"),
                    }
                )

    return {
        "v1.0_global": _eval(v10_docs),
        "v1.1_core": _eval(v11_core_docs),
        "v1.1_vic": _eval(v11_vic_docs),
    }


def _block_has_void_or_null_pos(block: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(block, dict):
        return False
    wa = block.get("win_all")
    if isinstance(wa, dict) and not wa.get("skipped"):
        if wa.get("void") or wa.get("scratched") or wa.get("finish_position") is None:
            return True
    wo = block.get("win_overlay")
    if isinstance(wo, dict) and not wo.get("skipped"):
        if wo.get("void") or wo.get("scratched") or wo.get("finish_position") is None:
            return True
    for srm in block.get("srm") or []:
        if isinstance(srm, dict) and not srm.get("skipped") and srm.get("void"):
            return True
    return False


def _repair_win_bet(
    bet: Dict[str, Any],
    pos_map: Dict[int, int],
    scratched_set: Set[int],
    race_abandoned: bool,
) -> Tuple[Dict[str, Any], bool]:
    """Repair a single win_all or win_overlay dict in-place on a copy. Returns (new_bet, flipped_from_void_to_loss)."""
    nb = copy.deepcopy(bet)
    rn = int(nb.get("runner_number") or 0)
    was_void = bool(nb.get("void") or nb.get("scratched") or float(nb.get("stake") or 0.0) <= 0.0)
    is_scratched = rn in scratched_set
    is_void = is_scratched or race_abandoned
    new_pos = pos_map.get(rn)

    eff_odds = float(nb.get("settled_odds") or nb.get("tote_sp") or nb.get("live_price") or 0.0)
    win_bsp = nb.get("betfair_bsp")
    top_fluc_val = nb.get("top_fluc")

    if is_void:
        nb["won"] = False
        nb["void"] = True
        nb["scratched"] = is_scratched
        nb["finish_position"] = None
        nb["stake"] = 0.0
        nb["return"] = 0.0
        nb["profit"] = 0.0
        nb["bsp_return"] = 0.0 if win_bsp else None
        nb["bsp_profit"] = 0.0 if win_bsp else None
        nb["top_fluc_return"] = 0.0 if top_fluc_val else None
        nb["top_fluc_profit"] = 0.0 if top_fluc_val else None
        return nb, False

    won = new_pos == 1
    ret = round(UNIT_STAKE * eff_odds, 2) if (won and eff_odds > 0.0) else 0.0
    profit = round(ret - UNIT_STAKE, 2)
    bsp_ret = round(UNIT_STAKE * float(win_bsp), 2) if (won and win_bsp) else (0.0 if win_bsp else None)
    bsp_profit = round(bsp_ret - UNIT_STAKE, 2) if bsp_ret is not None else None
    tf_ret = (
        round(UNIT_STAKE * float(top_fluc_val), 2)
        if (won and top_fluc_val and float(top_fluc_val) > 1.0)
        else (0.0 if top_fluc_val else None)
    )
    tf_profit = round(tf_ret - UNIT_STAKE, 2) if tf_ret is not None else None

    nb["won"] = won
    nb["void"] = False
    nb["scratched"] = False
    nb["finish_position"] = new_pos
    nb["stake"] = UNIT_STAKE
    nb["return"] = ret
    nb["profit"] = profit
    nb["bsp_return"] = bsp_ret
    nb["bsp_profit"] = bsp_profit
    nb["top_fluc_return"] = tf_ret
    nb["top_fluc_profit"] = tf_profit

    flipped = was_void and (not is_void)
    return nb, flipped


def _repair_settlement_block(
    block: Dict[str, Any],
    pos_map: Dict[int, int],
    scratched_set: Set[int],
    race_abandoned: bool,
) -> Tuple[Dict[str, Any], List[str], Optional[int], Optional[int], Optional[str]]:
    """Repair win_all, win_overlay, top_runner_won, and srm on a primary or shadow_v1_0 block."""
    out = copy.deepcopy(block)
    flipped_types: List[str] = []
    runner_num: Optional[int] = None
    runner_name: Optional[str] = None
    restored_pos: Optional[int] = None

    wa = out.get("win_all")
    if isinstance(wa, dict) and not wa.get("skipped"):
        new_wa, flipped = _repair_win_bet(wa, pos_map, scratched_set, race_abandoned)
        out["win_all"] = new_wa
        out["top_runner_won"] = None if new_wa.get("void") else bool(new_wa.get("won"))
        if flipped:
            flipped_types.append("Win")
            runner_num = int(new_wa.get("runner_number") or 0)
            runner_name = str(new_wa.get("runner_name") or "")
            restored_pos = new_wa.get("finish_position")

    wo = out.get("win_overlay")
    if isinstance(wo, dict) and not wo.get("skipped"):
        new_wo, flipped = _repair_win_bet(wo, pos_map, scratched_set, race_abandoned)
        out["win_overlay"] = new_wo
        if flipped:
            flipped_types.append("Overlay")
            if runner_num is None:
                runner_num = int(new_wo.get("runner_number") or 0)
                runner_name = str(new_wo.get("runner_name") or "")
                restored_pos = new_wo.get("finish_position")

    new_srms: List[Dict[str, Any]] = []
    for srm in out.get("srm") or []:
        if not isinstance(srm, dict):
            continue
        ns = copy.deepcopy(srm)
        if ns.get("skipped"):
            new_srms.append(ns)
            continue
        legs = ns.get("legs") or []
        was_void = bool(ns.get("void") or float(ns.get("stake") or 0.0) <= 0.0)
        leg_void = (
            (not legs)
            or race_abandoned
            or any(int(leg["runner_number"]) in scratched_set for leg in legs)
        )
        if leg_void:
            ns["won"] = False
            ns["void"] = True
            ns["stake"] = 0.0
            ns["return"] = 0.0
            ns["profit"] = 0.0
        else:
            all_won = all(_srm_leg_won(pos_map.get(int(leg["runner_number"])), leg["market"]) for leg in legs)
            est_odds = float(ns.get("settled_odds") or 0.0)
            ret = round(UNIT_STAKE * est_odds, 2) if all_won else 0.0
            ns["won"] = all_won
            ns["void"] = False
            ns["stake"] = UNIT_STAKE
            ns["return"] = ret
            ns["profit"] = round(ret - UNIT_STAKE, 2)
            if was_void:
                lc = int(ns.get("leg_count") or len(legs))
                flipped_types.append(f"{lc}L SRM")
                if runner_num is None and legs:
                    for leg in legs:
                        rn = int(leg["runner_number"])
                        p = pos_map.get(rn)
                        if p is None or p > 4:
                            runner_num = rn
                            runner_name = str(leg.get("name") or f"#{rn}")
                            restored_pos = p
                            break
        new_srms.append(ns)
    if "srm" in out:
        out["srm"] = new_srms

    return out, flipped_types, runner_num, restored_pos, runner_name


def _fetch_event_safe(race_id: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    client = LadbrokesSource(PoliteHttpClient())
    try:
        return race_id, client.fetch_race_event(race_id)
    except Exception as exc:
        print(f"  [WARN] fetch_race_event({race_id}) failed: {exc}")
        return race_id, None


def run_backfill() -> None:
    start_date = (os.getenv("START_DATE") or "2026-11-25").strip()
    end_date = (os.getenv("END_DATE") or datetime.now(AU_TZ).strftime("%Y-%m-%d")).strip()
    dry_run = (os.getenv("DRY_RUN") or "false").strip().lower() == "true"

    store = FirestoreStore()
    dates = _date_range(start_date, end_date)
    print(f"=== Settled-Only False VOID/SCR Backfill ({start_date} -> {end_date}, dry_run={dry_run}) ===")

    all_meetings: List[Dict[str, Any]] = []
    all_races: List[Dict[str, Any]] = []
    all_settlements: List[Dict[str, Any]] = []

    for dt in dates:
        for coll, target in (("meetings", all_meetings), ("races", all_races), ("settlements", all_settlements)):
            docs = store.query_by_field(coll, "date", dt)
            for d in docs:
                d.pop("_doc_id", None)
            target.extend(docs)

    print(f"Loaded {len(all_meetings)} meetings, {len(all_races)} races, {len(all_settlements)} settlements.")

    state_lookup: Dict[str, str] = {}
    for m in all_meetings:
        mk = f"{m.get('date')}_{m.get('meeting_slug')}"
        st = str(m.get("state") or "").strip().upper()
        if st:
            state_lookup[mk] = st
            if m.get("meeting_slug"):
                state_lookup[str(m["meeting_slug"]).lower()] = st
            if m.get("name"):
                state_lookup[str(m["name"]).lower()] = st
            if m.get("display_name"):
                state_lookup[str(m["display_name"]).lower()] = st

    race_by_id: Dict[str, Dict[str, Any]] = {}
    for r in all_races:
        rid = r.get("race_id")
        if rid:
            race_by_id[rid] = r
        st = str(r.get("state") or "").strip().upper()
        if st:
            if rid:
                state_lookup[rid] = st
            state_lookup[f"{r.get('date')}_{r.get('meeting_slug')}"] = st
            if r.get("meeting_name"):
                state_lookup[str(r["meeting_name"]).lower()] = st

    settlement_by_id: Dict[str, Dict[str, Any]] = {
        s["settlement_id"]: s for s in all_settlements if s.get("settlement_id")
    }

    # --- Inspect & fix the 2 stale Ipswich 2026-12-16 races (leave 2026-12-20 Bunbury R8 untouched!) ---
    ipswich_audit: List[Dict[str, Any]] = []
    skipped_pending: List[str] = []
    settled_race_ids: Set[str] = set()

    for r in all_races:
        rid = r.get("race_id")
        st_lower = str(r.get("status") or "").strip().lower()
        has_sdoc = bool(rid and rid in settlement_by_id)
        if r.get("settled") and st_lower == "settled" and has_sdoc:
            settled_race_ids.add(rid)
            continue
        if (
            r.get("date") == "2026-12-16"
            and "ipswich" in str(r.get("meeting_slug") or r.get("meeting_name") or "").lower()
            and int(r.get("race_number") or 0) in (5, 6)
        ):
            _, ev = _fetch_event_safe(rid)
            ev_status = (ev or {}).get("status") or "Unknown"
            ev_results = (ev or {}).get("results") or []
            action = "no_change"
            if ev_status.lower() == "abandoned" and not ev_results:
                action = "marked_Abandoned"
                if not dry_run and st_lower != "abandoned":
                    store.set_doc(
                        "races",
                        rid,
                        {"status": "Abandoned", "settled": False, "updated_at": datetime.now(timezone.utc).isoformat()},
                        merge=True,
                    )
            ipswich_audit.append(
                {
                    "date": r.get("date"),
                    "meeting": r.get("meeting_name"),
                    "race_number": r.get("race_number"),
                    "race_id": rid,
                    "old_status": r.get("status"),
                    "ladbrokes_status": ev_status,
                    "ladbrokes_results_count": len(ev_results),
                    "action": action,
                }
            )
        elif st_lower != "abandoned":
            skipped_pending.append(f"{r.get('date')} {r.get('meeting_name')} R{r.get('race_number')} (status={r.get('status')})")

    # Snapshot BEFORE metrics (matching legacy frontend behavior where finish_position=None was treated as void)
    before_snapshot = _compute_metrics_snapshot(all_settlements, state_lookup, legacy_null_pos_is_void=True)

    # Identify every settled race where primary OR shadow_v1_0 has any void/scratched/null finish_position
    candidate_race_ids: Set[str] = set()
    for s in all_settlements:
        if s.get("kind") != "race":
            continue
        rid = s.get("race_id")
        if not rid or rid not in settled_race_ids:
            continue
        if _block_has_void_or_null_pos(s) or _block_has_void_or_null_pos(s.get("shadow_v1_0")):
            candidate_race_ids.add(rid)

    print(
        f"Settled races eligible: {len(settled_race_ids)} | Candidate races with void/SCR/null finish_position: {len(candidate_race_ids)} | Pending races skipped: {len(skipped_pending)}"
    )

    event_cache: Dict[str, Optional[Dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_fetch_event_safe, rid) for rid in sorted(candidate_race_ids)]
        for fut in concurrent.futures.as_completed(futs):
            rid, ev = fut.result()
            event_cache[rid] = ev

    print(f"Fetched live Ladbrokes events for {sum(1 for v in event_cache.values() if v)}/{len(candidate_race_ids)} candidate races.")

    flipped_audit_rows: List[Dict[str, Any]] = []
    genuine_scratched_kept: List[Dict[str, Any]] = []
    races_updated = 0

    for s in all_settlements:
        if s.get("kind") != "race":
            continue
        rid = s.get("race_id")
        if not rid or rid not in candidate_race_ids:
            continue
        race = race_by_id.get(rid)
        ev = event_cache.get(rid)
        if not race or not ev:
            continue

        ev_results = ev.get("results") or []
        ev_status = str(ev.get("status") or "").strip().lower()
        race_abandoned = ev_status == "abandoned" or (not ev_results)
        scratched_set: Set[int] = {
            int(x["runner_number"])
            for x in (ev.get("runners") or [])
            if x.get("is_scratched") and int(x.get("runner_number") or 0) > 0
        }
        pos_map = _finish_position_map(ev_results)

        repaired_primary, prim_flips, p_rn, p_pos, p_name = _repair_settlement_block(
            s, pos_map, scratched_set, race_abandoned
        )

        sh_flips: List[str] = []
        sh_rn: Optional[int] = None
        sh_pos: Optional[int] = None
        sh_name: Optional[str] = None
        if isinstance(s.get("shadow_v1_0"), dict):
            repaired_sh, sh_flips, sh_rn, sh_pos, sh_name = _repair_settlement_block(
                s["shadow_v1_0"], pos_map, scratched_set, race_abandoned
            )
            repaired_primary["shadow_v1_0"] = repaired_sh

        all_flips = list(prim_flips)
        if sh_flips:
            all_flips.append(f"shadow_v1_0({', '.join(sh_flips)})")

        if all_flips:
            flipped_audit_rows.append(
                {
                    "date": s.get("date"),
                    "state": _resolve_state(s, state_lookup),
                    "model_version": _model_version(s),
                    "meeting": s.get("meeting_name"),
                    "race_number": s.get("race_number"),
                    "runner_number": p_rn if p_rn is not None else sh_rn,
                    "runner_name": p_name or sh_name or "",
                    "restored_finish_position": p_pos if p_rn is not None else sh_pos,
                    "flipped_bets": all_flips,
                    "scratched_in_race": sorted(scratched_set),
                }
            )
        else:
            wa_after = repaired_primary.get("win_all") or {}
            if wa_after.get("scratched"):
                genuine_scratched_kept.append(
                    {
                        "date": s.get("date"),
                        "meeting": s.get("meeting_name"),
                        "race_number": s.get("race_number"),
                        "runner_number": wa_after.get("runner_number"),
                        "runner_name": wa_after.get("runner_name"),
                    }
                )

        # Build surgical Firestore patch (NEVER touch factor_scores, rated_price, scored_runners, exotics!)
        s_patch: Dict[str, Any] = {}
        for k in ("win_all", "win_overlay", "top_runner_won", "srm", "shadow_v1_0"):
            if repaired_primary.get(k) != s.get(k):
                s[k] = repaired_primary.get(k)
                s_patch[k] = repaired_primary.get(k)

        race_needs_results_update = len(ev_results) > len(race.get("results") or [])
        sorted_scr = sorted(scratched_set)
        race_needs_scr_update = sorted_scr != sorted(int(x) for x in (race.get("scratched_numbers") or []))

        if s_patch or race_needs_results_update or race_needs_scr_update:
            races_updated += 1
            if not dry_run:
                if s_patch:
                    store.set_doc("settlements", rid, s_patch, merge=True)
                race_patch: Dict[str, Any] = {"scratched_numbers": sorted_scr}
                if race_needs_results_update:
                    race_patch["results"] = ev_results
                if s_patch:
                    race_patch["settlement"] = s
                store.set_doc("races", rid, race_patch, merge=True)

    # Snapshot AFTER metrics (new exact rules)
    after_snapshot = _compute_metrics_snapshot(all_settlements, state_lookup, legacy_null_pos_is_void=False)

    print("\n================ FALSE VOID/SCR AUDIT REPORT ================")
    print(f"1) FLIPPED FALSE VOID/SCR -> LOSS RACES: {len(flipped_audit_rows)} (docs updated: {races_updated})")
    for row in sorted(flipped_audit_rows, key=lambda x: (str(x["date"]), str(x["meeting"]), int(x["race_number"] or 0))):
        pos_lbl = f"{row['restored_finish_position']}" if row["restored_finish_position"] is not None else "Unplaced"
        print(
            f"   [FLIP {row['model_version']} {row['state']}] {row['date']} {row['meeting']} R{row['race_number']} | "
            f"#{row['runner_number']} {row['runner_name']} | restored_pos={pos_lbl} | "
            f"flipped={', '.join(row['flipped_bets'])} | race_scratched={row['scratched_in_race']}"
        )

    print(f"\n   GENUINE SCRATCHINGS PRESERVED AS VOID/SCR: {len(genuine_scratched_kept)}")
    for g in sorted(genuine_scratched_kept, key=lambda x: (str(x["date"]), str(x["meeting"]), int(x["race_number"] or 0))):
        print(f"   [KEPT SCR] {g['date']} {g['meeting']} R{g['race_number']} #{g['runner_number']} {g['runner_name']}")

    print(f"\n2) STALE IPSWICH 2026-12-16 R5 & R6 AUDIT:")
    print("   ", json.dumps(ipswich_audit, indent=2))
    print(f"   PENDING/UNSETTLED RACES LEFT UNTOUCHED ({len(skipped_pending)}): {skipped_pending}")

    print("\n3) BEFORE vs AFTER METRICS (v1.0 Global, v1.1 Core, v1.1 VIC):")
    print("BEFORE:", json.dumps(before_snapshot, indent=2))
    print("AFTER:", json.dumps(after_snapshot, indent=2))
    print("=============================================================")


if __name__ == "__main__":
    run_backfill()
