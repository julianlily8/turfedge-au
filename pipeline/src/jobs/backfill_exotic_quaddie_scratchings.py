from __future__ import annotations

import concurrent.futures
import copy
import json
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from pipeline.src.engine.settlement import _settle_quaddie_ticket, settle_single_exotic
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


def _parse_display_legs(display: str) -> List[List[int]]:
    legs: List[List[int]] = []
    for part in (display or "").split("/"):
        nums: List[int] = []
        for tok in part.split(","):
            tok_s = tok.strip()
            if tok_s.isdigit():
                nums.append(int(tok_s))
        if nums:
            legs.append(nums)
    return legs


def _extract_exotic_ticket(
    ex_key: str,
    existing_bet: Optional[Dict[str, Any]],
    race_exotic_ticket: Optional[Dict[str, Any]],
    required_len: int,
) -> Optional[Dict[str, Any]]:
    """Build a ticket dict suitable for settle_single_exotic without altering saved legs."""
    if not existing_bet or existing_bet.get("skipped"):
        return None
    legs = None
    if isinstance(race_exotic_ticket, dict) and isinstance(race_exotic_ticket.get("legs"), list):
        if len(race_exotic_ticket["legs"]) == required_len and all(
            isinstance(x, list) for x in race_exotic_ticket["legs"]
        ):
            legs = race_exotic_ticket["legs"]
    if legs is None and isinstance(existing_bet.get("legs"), list):
        if len(existing_bet["legs"]) == required_len and all(
            isinstance(x, list) for x in existing_bet["legs"]
        ):
            legs = existing_bet["legs"]
    if legs is None:
        parsed = _parse_display_legs(str(existing_bet.get("display") or ""))
        if len(parsed) == required_len:
            legs = parsed
    if not legs:
        return None
    return {
        "display": existing_bet.get("display") or (race_exotic_ticket or {}).get("display") or "",
        "legs": legs,
        "structure": existing_bet.get("structure") or (race_exotic_ticket or {}).get("structure"),
        "unit_stake": 10.0,
        "skipped": False,
    }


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


def _compute_portfolio_snapshot(
    settlements: List[Dict[str, Any]],
    state_lookup: Dict[str, str],
) -> Dict[str, Dict[str, Dict[str, float]]]:
    """Compute Exacta, Trifecta, First 4, Quaddie, Win All, and Core Rollup across v1.0 Global and v1.1 Core."""

    def _empty_buckets() -> Dict[str, Dict[str, float]]:
        return {
            k: {"bets": 0, "wins": 0, "staked": 0.0, "ret": 0.0}
            for k in ("win_all", "exacta", "trifecta", "first4", "quaddie")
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

    def _eval_view(docs: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
        buckets = _empty_buckets()
        for s in docs:
            if s.get("kind") == "quaddie":
                q = s.get("quaddie")
                if q and not _is_exotic_void(q):
                    st = _effective_stake(q)
                    _add(buckets, "quaddie", st, bool(q.get("won")), float(q.get("return") or 0.0))
                continue
            wa = s.get("win_all")
            if (
                wa
                and not wa.get("void")
                and not wa.get("scratched")
                and not wa.get("skipped")
                and float(wa.get("stake") or 0.0) > 0.0
                and wa.get("finish_position") is not None
            ):
                _add(buckets, "win_all", float(wa["stake"]), bool(wa.get("won")), float(wa.get("return") or 0.0))
            for ex_key in ("exacta", "trifecta", "first4"):
                ex = s.get(ex_key)
                if ex and not _is_exotic_void(ex):
                    st = _effective_stake(ex)
                    _add(buckets, ex_key, st, bool(ex.get("won")), float(ex.get("return") or 0.0))

        # Core Rollup = Win (All) + Exacta + Trifecta
        rollup_bets = sum(buckets[k]["bets"] for k in ("win_all", "exacta", "trifecta"))
        rollup_wins = sum(buckets[k]["wins"] for k in ("win_all", "exacta", "trifecta"))
        rollup_staked = sum(buckets[k]["staked"] for k in ("win_all", "exacta", "trifecta"))
        rollup_ret = sum(buckets[k]["ret"] for k in ("win_all", "exacta", "trifecta"))
        buckets["core_rollup"] = {
            "bets": rollup_bets,
            "wins": rollup_wins,
            "staked": rollup_staked,
            "ret": rollup_ret,
        }

        summary: Dict[str, Dict[str, float]] = {}
        for k, b in buckets.items():
            net = round(b["ret"] - b["staked"], 2)
            pot = round((net / b["staked"]) * 100.0, 1) if b["staked"] > 0 else 0.0
            summary[k] = {
                "bets": int(b["bets"]),
                "wins": int(b["wins"]),
                "staked": round(b["staked"], 2),
                "ret": round(b["ret"], 2),
                "net": net,
                "pot": pot,
            }
        return summary

    # Build v1.0 Global projection (same rules as profitability.ts applyModelVersionView('v1.0'))
    v10_docs: List[Dict[str, Any]] = []
    v11_core_docs: List[Dict[str, Any]] = []
    for s in settlements:
        mv = _model_version(s)
        if mv == "v1.0":
            v10_docs.append(s)
        else:
            st = _resolve_state(s, state_lookup)
            if st in CORE_STATES:
                v11_core_docs.append(s)
            sh = s.get("shadow_v1_0")
            if isinstance(sh, dict):
                if s.get("kind") == "quaddie":
                    if sh.get("quaddie"):
                        v10_docs.append({**s, "model_version": "v1.0", "quaddie": sh["quaddie"]})
                else:
                    v10_docs.append(
                        {
                            **s,
                            "model_version": "v1.0",
                            "win_all": sh.get("win_all"),
                            "exacta": sh.get("exacta"),
                            "trifecta": sh.get("trifecta"),
                            "first4": sh.get("first4"),
                        }
                    )

    return {
        "v1.0_global": _eval_view(v10_docs),
        "v1.1_core": _eval_view(v11_core_docs),
    }


def _rehydrate_quaddie_ticket(
    existing_q: Dict[str, Any],
    meeting: Dict[str, Any],
    meeting_races: List[Dict[str, Any]],
    use_meeting_ticket: bool = False,
) -> Optional[Dict[str, Any]]:
    if use_meeting_ticket and isinstance(meeting.get("quaddie_ticket"), dict):
        mt = meeting["quaddie_ticket"]
        if len(mt.get("legs") or []) == 4:
            return mt

    raw_legs = existing_q.get("legs") or []
    if len(raw_legs) != 4:
        return None
    by_rnum = {int(r.get("race_number") or 0): r for r in meeting_races if r.get("race_id")}
    rebuilt_legs: List[Dict[str, Any]] = []
    for leg in raw_legs:
        rnum = int(leg.get("race_number") or 0)
        rid = leg.get("race_id") or (by_rnum.get(rnum) or {}).get("race_id")
        if not rid:
            return None
        rebuilt_legs.append(
            {
                "race_id": rid,
                "race_number": rnum,
                "runner_numbers": [int(x) for x in (leg.get("runner_numbers") or [])],
                "runner_names": leg.get("runner_names") or [],
            }
        )
    return {
        "display": existing_q.get("display") or "",
        "combinations": int(existing_q.get("combos_orig") or existing_q.get("combinations") or 0),
        "legs": rebuilt_legs,
    }


def _fetch_event_safe(race_id: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    client = LadbrokesSource(PoliteHttpClient())
    try:
        ev = client.fetch_race_event(race_id)
        return race_id, ev
    except Exception as exc:
        print(f"  [WARN] fetch_race_event({race_id}) failed: {exc}")
        return race_id, None


def run_backfill() -> None:
    start_date = (os.getenv("START_DATE") or "2026-11-25").strip()
    end_date = (os.getenv("END_DATE") or datetime.now(AU_TZ).strftime("%Y-%m-%d")).strip()
    dry_run = (os.getenv("DRY_RUN") or "false").strip().lower() == "true"

    store = FirestoreStore()
    dates = _date_range(start_date, end_date)
    print(f"=== Settled-Only Exotic & Quaddie Scratchings Backfill ({start_date} -> {end_date}, dry_run={dry_run}) ===")

    all_meetings: List[Dict[str, Any]] = []
    all_races: List[Dict[str, Any]] = []
    all_settlements: List[Dict[str, Any]] = []

    for dt in dates:
        ms = store.query_by_field("meetings", "date", dt)
        rs = store.query_by_field("races", "date", dt)
        ss = store.query_by_field("settlements", "date", dt)
        for d in ms:
            d.pop("_doc_id", None)
        for d in rs:
            d.pop("_doc_id", None)
        for d in ss:
            d.pop("_doc_id", None)
        all_meetings.extend(ms)
        all_races.extend(rs)
        all_settlements.extend(ss)

    print(
        f"Loaded {len(all_meetings)} meetings, {len(all_races)} races, {len(all_settlements)} settlements across {len(dates)} dates."
    )

    state_lookup: Dict[str, str] = {}
    meeting_by_key: Dict[str, Dict[str, Any]] = {}
    for m in all_meetings:
        mk = f"{m.get('date')}_{m.get('meeting_slug')}"
        meeting_by_key[mk] = m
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
    races_by_meeting: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_races:
        rid = r.get("race_id")
        if rid:
            race_by_id[rid] = r
        mk = f"{r.get('date')}_{r.get('meeting_slug')}"
        races_by_meeting.setdefault(mk, []).append(r)
        st = str(r.get("state") or "").strip().upper()
        if st:
            if rid:
                state_lookup[rid] = st
            state_lookup[mk] = st
            if r.get("meeting_name"):
                state_lookup[str(r["meeting_name"]).lower()] = st

    settlement_by_id: Dict[str, Dict[str, Any]] = {}
    for s in all_settlements:
        sid = s.get("settlement_id")
        if sid:
            settlement_by_id[sid] = s

    # Strict settled-only guard: count and skip every unsettled/pending/upcoming/awaiting-settlement race
    settled_race_ids: Set[str] = set()
    skipped_unsettled_races: List[Dict[str, Any]] = []
    for r in all_races:
        rid = r.get("race_id")
        st_lower = str(r.get("status") or "").strip().lower()
        has_sdoc = bool(rid and rid in settlement_by_id)
        is_settled = bool(r.get("settled") and st_lower == "settled" and has_sdoc)
        if is_settled:
            settled_race_ids.add(rid)
        else:
            if st_lower != "abandoned":
                skipped_unsettled_races.append(
                    {
                        "race_id": rid,
                        "date": r.get("date"),
                        "meeting": r.get("meeting_name"),
                        "race_number": r.get("race_number"),
                        "status": r.get("status"),
                        "settled_flag": bool(r.get("settled")),
                        "has_settlement_doc": has_sdoc,
                    }
                )

    print(
        f"Settled races eligible: {len(settled_race_ids)} | Unsettled/pending races cleanly skipped: {len(skipped_unsettled_races)}"
    )
    if skipped_unsettled_races:
        for sr in skipped_unsettled_races[:25]:
            print(
                f"  [SKIP UNSETTLED] {sr['date']} {sr['meeting']} R{sr['race_number']} "
                f"(status={sr['status']}, settled={sr['settled_flag']}, has_doc={sr['has_settlement_doc']})"
            )

    # Snapshot BEFORE metrics
    before_snapshot = _compute_portfolio_snapshot(all_settlements, state_lookup)

    # Identify all settled race_ids we need final scratchings & SPs for (exotics + settled Quaddie legs)
    target_race_ids: Set[str] = set()
    settled_quaddie_docs: List[Dict[str, Any]] = []
    for s in all_settlements:
        if s.get("kind") == "quaddie":
            settled_quaddie_docs.append(s)
            mk = f"{s.get('date')}_{s.get('meeting_slug')}"
            for r in races_by_meeting.get(mk, []):
                if r.get("race_id") in settled_race_ids:
                    target_race_ids.add(r["race_id"])
            continue
        rid = s.get("race_id")
        if not rid or rid not in settled_race_ids:
            continue
        has_any_exotic = any(s.get(k) for k in ("exacta", "trifecta", "first4"))
        sh = s.get("shadow_v1_0")
        if isinstance(sh, dict):
            has_any_exotic = has_any_exotic or any(sh.get(k) for k in ("exacta", "trifecta", "first4"))
        if has_any_exotic:
            target_race_ids.add(rid)

    print(f"Fetching official Ladbrokes event scratchings & final SPs for {len(target_race_ids)} settled races...")
    event_cache: Dict[str, Optional[Dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_fetch_event_safe, rid) for rid in sorted(target_race_ids)]
        for fut in concurrent.futures.as_completed(futs):
            rid, ev = fut.result()
            event_cache[rid] = ev

    fetched_ok = sum(1 for v in event_cache.values() if v is not None)
    print(f"Ladbrokes event fetch complete: {fetched_ok}/{len(target_race_ids)} OK.")

    # Enrich in-memory race docs with official scratched_numbers, final_sp_by_runner, official_substitute, dividends
    race_meta_updates: Dict[str, Dict[str, Any]] = {}
    for rid, ev in event_cache.items():
        r = race_by_id.get(rid)
        if not r or not ev:
            continue
        scratched = sorted(
            {
                int(x["runner_number"])
                for x in (ev.get("runners") or [])
                if x.get("is_scratched") and int(x.get("runner_number") or 0) > 0
            }
        )
        final_sp_map: Dict[str, float] = {}
        for x in ev.get("runners") or []:
            rn_i = int(x.get("runner_number") or 0)
            if rn_i <= 0 or x.get("is_scratched"):
                continue
            sp_v = float(x.get("live_win") or 0.0)
            if sp_v <= 1.0:
                flucs = [float(f) for f in (x.get("flucs") or []) if f is not None and float(f) > 1.0]
                if flucs:
                    sp_v = flucs[-1]
            if sp_v > 1.0:
                final_sp_map[str(rn_i)] = round(sp_v, 2)
        ev_divs = ev.get("dividends") or {}
        merged_divs = dict(r.get("dividends") or {})
        for dk, dv in ev_divs.items():
            if dv and not merged_divs.get(dk):
                merged_divs[dk] = dv
        official_sub = ev.get("official_substitute")

        # Update in-memory race doc for downstream Quaddie evaluation
        r["scratched_numbers"] = scratched
        r["final_sp_by_runner"] = final_sp_map
        r["official_substitute"] = official_sub
        if merged_divs:
            r["dividends"] = merged_divs

        race_meta_updates[rid] = {
            "scratched_numbers": scratched,
            "final_sp_by_runner": final_sp_map,
            "official_substitute": official_sub,
        }

    # --- PART 1: Re-settle Exotics (Exacta, Trifecta, First 4) on settled races ONLY ---
    exotic_audit_rows: List[Dict[str, Any]] = []
    exotic_summary_counts = {
        "v1.0": {"void": 0, "partial": 0, "refund_total": 0.0},
        "v1.1": {"void": 0, "partial": 0, "refund_total": 0.0},
    }
    races_exotic_changed = 0
    exotic_shapes_seen: Dict[str, int] = {}

    for s in all_settlements:
        if s.get("kind") != "race":
            continue
        rid = s.get("race_id")
        if not rid or rid not in settled_race_ids:
            continue
        race = race_by_id.get(rid)
        if not race:
            continue

        top4_order = [int(x) for x in (s.get("top4_order") or [])]
        if len(top4_order) < 2 and race.get("results"):
            top4_order = [
                int(x["runner_number"])
                for x in sorted(race["results"], key=lambda z: int(z.get("position") or 99))[:4]
            ]

        scratched_set: Set[int] = set(int(x) for x in (race.get("scratched_numbers") or []))
        for rr in race.get("scored_runners") or []:
            if isinstance(rr, dict) and rr.get("is_scratched") and rr.get("runner_number"):
                scratched_set.add(int(rr["runner_number"]))
        if isinstance(s.get("win_all"), dict) and s["win_all"].get("scratched") and s["win_all"].get("runner_number"):
            scratched_set.add(int(s["win_all"]["runner_number"]))

        ev = event_cache.get(rid) or {}
        ev_divs = ev.get("dividends") or {}
        race_divs = race.get("dividends") or {}
        race_exotics = race.get("exotics") or {}
        mv = _model_version(s)
        top1_num = int(((race.get("win_selection") or {}).get("runner_number")) or 0)

        s_patch: Dict[str, Any] = {}
        changed_this_race = False

        for ex_key, req_len in (("exacta", 2), ("trifecta", 3), ("first4", 4)):
            old_ex = s.get(ex_key)
            if not old_ex or old_ex.get("skipped"):
                continue
            ticket = _extract_exotic_ticket(ex_key, old_ex, race_exotics.get(ex_key), req_len)
            if not ticket:
                continue
            shape_lbl = f"{ex_key}:{ticket.get('structure') or 'Standard'}:{len(ticket['legs'])}"
            exotic_shapes_seen[shape_lbl] = exotic_shapes_seen.get(shape_lbl, 0) + 1

            div_val = old_ex.get("dividend") or race_divs.get(ex_key) or ev_divs.get(ex_key) or 0.0
            new_ex = settle_single_exotic(
                ex_key=ex_key,
                ticket=ticket,
                top4_order=top4_order,
                dividends={ex_key: div_val},
                scratched_set=scratched_set,
                required_order_len=req_len,
            )
            if new_ex is None:
                continue
            # Preserve any manual override if present
            if old_ex.get("actual_odds_override") is not None:
                new_ex["actual_odds_override"] = old_ex["actual_odds_override"]

            if new_ex.get("status") in ("VOID", "PARTIAL"):
                bucket = exotic_summary_counts[mv]
                if new_ex["status"] == "VOID":
                    bucket["void"] += 1
                else:
                    bucket["partial"] += 1
                bucket["refund_total"] = round(bucket["refund_total"] + float(new_ex.get("refund") or 0.0), 2)
                scr_hit = new_ex.get("scratched_runners") or []
                is_non_top1_only = bool(scr_hit and top1_num not in scr_hit)
                exotic_audit_rows.append(
                    {
                        "scope": mv,
                        "date": s.get("date"),
                        "meeting": s.get("meeting_name"),
                        "race_number": s.get("race_number"),
                        "ex_key": ex_key,
                        "display": new_ex.get("display"),
                        "top1_num": top1_num,
                        "scratched_hit": scr_hit,
                        "non_top1_only": is_non_top1_only,
                        "combos_orig": new_ex.get("combos_orig"),
                        "combos_live": new_ex.get("combos_live"),
                        "status": new_ex.get("status"),
                        "effective_stake": new_ex.get("effective_stake"),
                        "refund": new_ex.get("refund"),
                        "won": new_ex.get("won"),
                        "old_profit": old_ex.get("profit"),
                        "new_profit": new_ex.get("profit"),
                        "dividend": new_ex.get("dividend"),
                    }
                )

            if old_ex != new_ex:
                s[ex_key] = new_ex
                s_patch[ex_key] = new_ex
                changed_this_race = True

        # Shadow v1.0 exotics (on v1.1 races)
        sh = s.get("shadow_v1_0")
        if isinstance(sh, dict):
            sh_copy = copy.deepcopy(sh)
            sh_changed = False
            sh_top1 = int(sh_copy.get("top_runner_number") or 0)
            for ex_key, req_len in (("exacta", 2), ("trifecta", 3), ("first4", 4)):
                old_sh_ex = sh_copy.get(ex_key)
                if not old_sh_ex or old_sh_ex.get("skipped"):
                    continue
                sh_ticket = _extract_exotic_ticket(ex_key, old_sh_ex, None, req_len)
                if not sh_ticket:
                    continue
                div_val = old_sh_ex.get("dividend") or race_divs.get(ex_key) or ev_divs.get(ex_key) or 0.0
                new_sh_ex = settle_single_exotic(
                    ex_key=ex_key,
                    ticket=sh_ticket,
                    top4_order=top4_order,
                    dividends={ex_key: div_val},
                    scratched_set=scratched_set,
                    required_order_len=req_len,
                )
                if new_sh_ex is None:
                    continue
                if new_sh_ex.get("status") in ("VOID", "PARTIAL"):
                    # Count shadow v1.0 exotics under v1.0 ledger totals too
                    b_v10 = exotic_summary_counts["v1.0"]
                    if new_sh_ex["status"] == "VOID":
                        b_v10["void"] += 1
                    else:
                        b_v10["partial"] += 1
                    b_v10["refund_total"] = round(b_v10["refund_total"] + float(new_sh_ex.get("refund") or 0.0), 2)
                    scr_hit = new_sh_ex.get("scratched_runners") or []
                    exotic_audit_rows.append(
                        {
                            "scope": "v1.0_shadow",
                            "date": s.get("date"),
                            "meeting": s.get("meeting_name"),
                            "race_number": s.get("race_number"),
                            "ex_key": ex_key,
                            "display": new_sh_ex.get("display"),
                            "top1_num": sh_top1,
                            "scratched_hit": scr_hit,
                            "non_top1_only": bool(scr_hit and sh_top1 not in scr_hit),
                            "combos_orig": new_sh_ex.get("combos_orig"),
                            "combos_live": new_sh_ex.get("combos_live"),
                            "status": new_sh_ex.get("status"),
                            "effective_stake": new_sh_ex.get("effective_stake"),
                            "refund": new_sh_ex.get("refund"),
                            "won": new_sh_ex.get("won"),
                            "old_profit": old_sh_ex.get("profit"),
                            "new_profit": new_sh_ex.get("profit"),
                            "dividend": new_sh_ex.get("dividend"),
                        }
                    )
                if old_sh_ex != new_sh_ex:
                    sh_copy[ex_key] = new_sh_ex
                    sh_changed = True
            if sh_changed:
                s["shadow_v1_0"] = sh_copy
                s_patch["shadow_v1_0"] = sh_copy
                changed_this_race = True

        # Persist ONLY changed fields on settled race/settlement docs (never touching scores/weights/win/srm!)
        if changed_this_race:
            races_exotic_changed += 1
            if not dry_run:
                store.set_doc("settlements", rid, s_patch, merge=True)
                race_patch = dict(race_meta_updates.get(rid) or {})
                race_patch["settlement"] = s
                store.set_doc("races", rid, race_patch, merge=True)
        elif rid in race_meta_updates and not dry_run:
            # Persist final scratchings / SP metadata onto settled race doc if newly populated
            rm = race_meta_updates[rid]
            if (
                race.get("scratched_numbers") != rm["scratched_numbers"]
                or not race.get("final_sp_by_runner")
            ):
                store.set_doc("races", rid, rm, merge=True)

    # --- PART 2: Re-settle Existing Settled Quaddies with AU Tote Substitute Rules ---
    quaddie_sub_audit: List[Dict[str, Any]] = []
    quaddies_changed = 0
    unresolved_quaddies: List[Dict[str, Any]] = []

    for qdoc in settled_quaddie_docs:
        qid = qdoc.get("settlement_id")
        mk = f"{qdoc.get('date')}_{qdoc.get('meeting_slug')}"
        meeting = meeting_by_key.get(mk) or {
            "date": qdoc.get("date"),
            "meeting_slug": qdoc.get("meeting_slug"),
            "name": qdoc.get("meeting_name"),
            "status": "Final",
        }
        m_races = races_by_meeting.get(mk, [])
        if not m_races:
            continue
        r_by_id = {r["race_id"]: r for r in m_races if r.get("race_id")}

        old_q = qdoc.get("quaddie")
        if not isinstance(old_q, dict):
            continue

        # Ensure official stored Quaddie dividend is preserved on at least one leg if not already in race.dividends
        existing_div = old_q.get("dividend")
        if existing_div and float(existing_div) > 0:
            has_leg_div = any(((r.get("dividends") or {}).get("quaddie") or 0) > 0 for r in m_races)
            if not has_leg_div and m_races:
                m_races[-1].setdefault("dividends", {})["quaddie"] = float(existing_div)

        ticket = _rehydrate_quaddie_ticket(old_q, meeting, m_races, use_meeting_ticket=True)
        if not ticket:
            continue
        meeting_abandoned = str(meeting.get("status") or "").strip().lower() == "abandoned"
        new_q = _settle_quaddie_ticket(ticket, r_by_id, meeting_abandoned=meeting_abandoned)
        if new_q is None:
            continue
        if old_q.get("actual_odds_override") is not None:
            new_q["actual_odds_override"] = old_q["actual_odds_override"]

        if new_q.get("unresolved_substitutions"):
            unresolved_quaddies.append(
                {
                    "date": qdoc.get("date"),
                    "meeting": qdoc.get("meeting_name"),
                    "scope": _model_version(qdoc),
                    "substitutions": new_q.get("substitutions"),
                }
            )

        if new_q.get("has_substitutions") or new_q.get("void"):
            quaddie_sub_audit.append(
                {
                    "scope": _model_version(qdoc),
                    "date": qdoc.get("date"),
                    "meeting": qdoc.get("meeting_name"),
                    "display": new_q.get("display"),
                    "substitutions": new_q.get("substitutions") or [],
                    "hit_count": new_q.get("hit_count"),
                    "old_won": old_q.get("won"),
                    "old_legs_won": old_q.get("legs_won"),
                    "old_return": old_q.get("return"),
                    "old_profit": old_q.get("profit"),
                    "new_won": new_q.get("won"),
                    "new_legs_won": new_q.get("legs_won"),
                    "new_return": new_q.get("return"),
                    "new_profit": new_q.get("profit"),
                    "dividend": new_q.get("dividend"),
                    "status": new_q.get("status"),
                }
            )

        q_patch: Dict[str, Any] = {}
        q_changed = False
        if old_q != new_q:
            qdoc["quaddie"] = new_q
            q_patch["quaddie"] = new_q
            q_changed = True

        # Shadow v1.0 Quaddie
        sh = qdoc.get("shadow_v1_0")
        if isinstance(sh, dict) and isinstance(sh.get("quaddie"), dict):
            old_sh_q = sh["quaddie"]
            sh_div = old_sh_q.get("dividend") or existing_div
            if sh_div and float(sh_div) > 0:
                has_leg_div = any(((r.get("dividends") or {}).get("quaddie") or 0) > 0 for r in m_races)
                if not has_leg_div and m_races:
                    m_races[-1].setdefault("dividends", {})["quaddie"] = float(sh_div)
            sh_ticket = _rehydrate_quaddie_ticket(old_sh_q, meeting, m_races, use_meeting_ticket=False)
            if sh_ticket:
                new_sh_q = _settle_quaddie_ticket(sh_ticket, r_by_id, meeting_abandoned=meeting_abandoned)
                if new_sh_q is not None:
                    if new_sh_q.get("has_substitutions") or new_sh_q.get("void"):
                        quaddie_sub_audit.append(
                            {
                                "scope": "v1.0_shadow",
                                "date": qdoc.get("date"),
                                "meeting": qdoc.get("meeting_name"),
                                "display": new_sh_q.get("display"),
                                "substitutions": new_sh_q.get("substitutions") or [],
                                "hit_count": new_sh_q.get("hit_count"),
                                "old_won": old_sh_q.get("won"),
                                "old_legs_won": old_sh_q.get("legs_won"),
                                "old_return": old_sh_q.get("return"),
                                "old_profit": old_sh_q.get("profit"),
                                "new_won": new_sh_q.get("won"),
                                "new_legs_won": new_sh_q.get("legs_won"),
                                "new_return": new_sh_q.get("return"),
                                "new_profit": new_sh_q.get("profit"),
                                "dividend": new_sh_q.get("dividend"),
                                "status": new_sh_q.get("status"),
                            }
                        )
                    if old_sh_q != new_sh_q:
                        sh_new = dict(sh, quaddie=new_sh_q)
                        qdoc["shadow_v1_0"] = sh_new
                        q_patch["shadow_v1_0"] = sh_new
                        q_changed = True

        if q_changed:
            quaddies_changed += 1
            if not dry_run and qid:
                store.set_doc("settlements", qid, q_patch, merge=True)
                if mk in meeting_by_key:
                    store.set_doc("meetings", mk, {"quaddie_settlement": qdoc}, merge=True)

    # Snapshot AFTER metrics
    after_snapshot = _compute_portfolio_snapshot(all_settlements, state_lookup)

    # --- STRUCTURED AUDIT REPORT ---
    print("\n================ AUDIT REPORT ================")
    print("1) EXOTIC COMBO SHAPES OBSERVED:", json.dumps(exotic_shapes_seen, sort_keys=True))
    print("2) EXOTIC SCRATCHING SUMMARY (VOID & PARTIAL):")
    print("   ", json.dumps(exotic_summary_counts, indent=2))
    print(f"   Races with exotic settlement updated: {races_exotic_changed}")
    print(f"   Total VOID/PARTIAL exotic rows (primary + shadow): {len(exotic_audit_rows)}")
    for row in sorted(exotic_audit_rows, key=lambda x: (str(x["date"]), str(x["meeting"]), int(x["race_number"] or 0), str(x["ex_key"]))):
        tag = "NON-#1-SCR" if row["non_top1_only"] else "#1-INCLUDED-SCR"
        print(
            f"   [EXOTIC {row['scope']}] {row['date']} {row['meeting']} R{row['race_number']} {row['ex_key'].upper()} "
            f"[{row['display']}] ({tag}, scr={row['scratched_hit']}): "
            f"{row['combos_live']}/{row['combos_orig']} live -> {row['status']} "
            f"(stake=${row['effective_stake']:.2f}, ref=${row['refund']:.2f}, won={row['won']}, "
            f"profit {row['old_profit']} -> {row['new_profit']})"
        )

    print(f"\n3) QUADDIE SUBSTITUTE AUDIT (Quaddies updated: {quaddies_changed}, Affected entries: {len(quaddie_sub_audit)}):")
    for qa in sorted(quaddie_sub_audit, key=lambda x: (str(x["date"]), str(x["meeting"]), str(x["scope"]))):
        sub_desc = ", ".join(
            f"L{sub['leg']}(R{sub.get('race_number')}): #{sub['scratched']}->#{sub['sub']} ({sub.get('sub_name')})"
            + (" [2x DUP SHARE]" if sub.get("duplicate_share") else "")
            for sub in qa["substitutions"]
        )
        outcome_changed = (qa["old_won"] != qa["new_won"]) or (qa["old_profit"] != qa["new_profit"]) or (qa["old_legs_won"] != qa["new_legs_won"])
        print(
            f"   [QUADDIE {qa['scope']}] {qa['date']} {qa['meeting']} [{qa['display']}] | {sub_desc} | "
            f"legs {qa['old_legs_won']}/4 -> {qa['new_legs_won']}/4 | won {qa['old_won']} -> {qa['new_won']} | "
            f"hit_count={qa['hit_count']} | profit {qa['old_profit']} -> {qa['new_profit']} | changed={outcome_changed}"
        )
    if unresolved_quaddies:
        print("   [UNRESOLVED QUADDIE SUBSTITUTES]:", json.dumps(unresolved_quaddies))
    else:
        print("   Unresolved Quaddie substitute legs: 0")

    print(f"\n4) UNSETTLED / PENDING RACES CLEANLY SKIPPED: {len(skipped_unsettled_races)}")

    print("\n5) BEFORE vs AFTER PORTFOLIO METRICS:")
    print("BEFORE:", json.dumps(before_snapshot, indent=2))
    print("AFTER:", json.dumps(after_snapshot, indent=2))
    print("==============================================")


if __name__ == "__main__":
    run_backfill()
