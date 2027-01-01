from __future__ import annotations

import argparse
import copy
import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.engine.backfill_recalc import (
    apply_factor_updates_and_recalculate_race,
    build_wind_updates_for_race,
    recalculate_meeting_quaddie_if_needed,
)
from pipeline.src.engine.settlement import (
    _collect_race_scratched_set,
    _settle_quaddie_ticket,
    settle_single_exotic,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.betfair_bsp import BetfairBspSource
from pipeline.src.sources.ladbrokes import COUNTRY_TRACK_META, TRACKS_CONFIG_PATH, LadbrokesSource, match_track
from pipeline.src.sources.weather import WeatherSource, has_valid_weather_wind

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("patch_healthcheck_fixes")

CORE_STATES = {"VIC", "NSW", "SA"}

SHADOW_DRIFT_TARGETS = [
    ("2026-12-09", "sandown", 5, "ce60c36c-ca42-4b48-bee5-dfcce1a19f76"),
    ("2026-12-10", "illawarra-grange", 7, "77608437-7b94-40a6-8f83-c884a87952a2"),
    ("2026-12-11", "canterbury", 7, "b88e23fa-1528-4595-9343-a079e51afb72"),
    ("2026-12-11", "morphettville", 6, "75638aa1-aa8c-42f6-87fa-8a57425a3ff9"),
    ("2026-12-19", "sunshine-coast", 3, "662329e6-0498-4d95-bd74-bb61ebfcafee"),
    ("2026-12-19", "sunshine-coast", 7, "710826e7-e195-4dd6-8982-e44249f74bde"),
]

DOOMBEN_R9_ID = "6c249695-1314-425a-8c7e-eb7e1759c329"
NEWCASTLE_QUADDIE_ID = "quaddie_2026-12-12_newcastle"


def _iter_dates(start_date: str, end_date: str) -> List[str]:
    d0 = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
    d1 = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
    out: List[str] = []
    cur = d0
    while cur <= d1:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return out


def _eff_stake(bet: Optional[Dict[str, Any]]) -> float:
    if not isinstance(bet, dict):
        return 0.0
    if bet.get("void") or str(bet.get("status") or "").upper() == "VOID":
        return 0.0
    if bet.get("effective_stake") is not None:
        return float(bet["effective_stake"])
    return float(bet.get("stake") if bet.get("stake") is not None else 10.0)


def _is_exotic_void(bet: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(bet, dict):
        return True
    if bet.get("void") or str(bet.get("status") or "").upper() == "VOID":
        return True
    if bet.get("combos_live") is not None and int(bet["combos_live"]) == 0:
        return True
    return _eff_stake(bet) <= 0.0


def _compute_metrics_snapshot(
    settlements: List[Dict[str, Any]],
    meeting_state_map: Dict[Tuple[str, str], str],
) -> Dict[str, Any]:
    """Compute exact summary metrics matching TabProfitability.tsx / profitability.ts."""

    def _agg_bucket() -> Dict[str, Any]:
        return {"bets": 0, "wins": 0, "staked": 0.0, "ret": 0.0, "net": 0.0}

    def _add(b: Dict[str, Any], bet: Optional[Dict[str, Any]], exotic: bool = False) -> None:
        if not isinstance(bet, dict):
            return
        if exotic:
            if _is_exotic_void(bet):
                return
            st = _eff_stake(bet)
        else:
            if bet.get("void") or bet.get("scratched"):
                return
            st = float(bet.get("stake") if bet.get("stake") is not None else 10.0)
            if st <= 0.0:
                return
        b["bets"] += 1
        if bet.get("won"):
            b["wins"] += 1
        b["staked"] += st
        b["ret"] += float(bet.get("return") or 0.0)
        b["net"] += float(bet.get("profit") or 0.0)

    def _fmt(b: Dict[str, Any]) -> Dict[str, Any]:
        st = round(b["staked"], 2)
        net = round(b["net"], 2)
        pot = round((net / st) * 100.0, 2) if st > 0 else 0.0
        return {"bets": b["bets"], "wins": b["wins"], "staked": st, "return": round(b["ret"], 2), "net": net, "pot_pct": pot}

    def _rollup(cats: List[Dict[str, Any]]) -> Dict[str, Any]:
        st = round(sum(c["staked"] for c in cats), 2)
        ret = round(sum(c["ret"] for c in cats), 2)
        net = round(sum(c["net"] for c in cats), 2)
        bets = sum(c["bets"] for c in cats)
        wins = sum(c["wins"] for c in cats)
        pot = round((net / st) * 100.0, 2) if st > 0 else 0.0
        return {"bets": bets, "wins": wins, "staked": st, "return": ret, "net": net, "pot_pct": pot}

    v10_global = {k: _agg_bucket() for k in ("win_all", "win_overlay", "exacta", "trifecta", "first4", "quaddie")}
    v11_core = {k: _agg_bucket() for k in ("win_all", "win_overlay", "exacta", "trifecta", "first4", "quaddie")}
    v11_vic = {k: _agg_bucket() for k in ("win_all", "win_overlay", "exacta", "trifecta", "first4", "quaddie")}
    v11_vic_shadow = {k: _agg_bucket() for k in ("win_all", "win_overlay", "exacta", "trifecta", "first4", "quaddie")}

    h2h_all = {"races": 0, "rank_changed": [], "v11_win": _agg_bucket(), "v10_win": _agg_bucket()}
    h2h_core = {"races": 0, "rank_changed": [], "v11_win": _agg_bucket(), "v10_win": _agg_bucket()}

    v10_wind_pop = 0
    v10_wind_tot = 0

    for s in settlements:
        date_str = str(s.get("date") or "")
        slug = str(s.get("meeting_slug") or "")
        state = str(s.get("state") or meeting_state_map.get((date_str, slug)) or "").upper()
        kind = s.get("kind")
        is_v11 = date_str >= "2026-12-06"

        if kind == "race":
            if not is_v11:
                _add(v10_global["win_all"], s.get("win_all"))
                _add(v10_global["win_overlay"], s.get("win_overlay"))
                _add(v10_global["exacta"], s.get("exacta"), exotic=True)
                _add(v10_global["trifecta"], s.get("trifecta"), exotic=True)
                _add(v10_global["first4"], s.get("first4"), exotic=True)

                w_all = s.get("win_all") or {}
                if not (isinstance(w_all, dict) and (w_all.get("void") or w_all.get("scratched"))):
                    v10_wind_tot += 1
                    fp = s.get("top_runner_factor_populated") or {}
                    fs = s.get("top_runner_factor_scores") or {}
                    pop = bool(fp.get("wind_impact")) if "wind_impact" in fp else (
                        "wind_impact" in fs and fs["wind_impact"] is not None and abs(float(fs["wind_impact"]) - 5.0) > 1e-6
                    )
                    if pop:
                        v10_wind_pop += 1
            else:
                sh = s.get("shadow_v1_0") or {}
                if isinstance(sh, dict):
                    _add(v10_global["win_all"], sh.get("win_all"))
                    _add(v10_global["win_overlay"], sh.get("win_overlay"))
                    _add(v10_global["exacta"], sh.get("exacta"), exotic=True)
                    _add(v10_global["trifecta"], sh.get("trifecta"), exotic=True)
                    _add(v10_global["first4"], sh.get("first4"), exotic=True)

                    h2h_all["races"] += 1
                    if sh.get("rank_changed"):
                        h2h_all["rank_changed"].append(f"{date_str} {slug} R{s.get('race_number')}")
                    _add(h2h_all["v11_win"], s.get("win_all"))
                    _add(h2h_all["v10_win"], sh.get("win_all"))

                    if state in CORE_STATES:
                        h2h_core["races"] += 1
                        if sh.get("rank_changed"):
                            h2h_core["rank_changed"].append(f"{date_str} {slug} R{s.get('race_number')}")
                        _add(h2h_core["v11_win"], s.get("win_all"))
                        _add(h2h_core["v10_win"], sh.get("win_all"))

                if state in CORE_STATES:
                    _add(v11_core["win_all"], s.get("win_all"))
                    _add(v11_core["win_overlay"], s.get("win_overlay"))
                    _add(v11_core["exacta"], s.get("exacta"), exotic=True)
                    _add(v11_core["trifecta"], s.get("trifecta"), exotic=True)
                    _add(v11_core["first4"], s.get("first4"), exotic=True)

                if state == "VIC":
                    _add(v11_vic["win_all"], s.get("win_all"))
                    _add(v11_vic["win_overlay"], s.get("win_overlay"))
                    _add(v11_vic["exacta"], s.get("exacta"), exotic=True)
                    _add(v11_vic["trifecta"], s.get("trifecta"), exotic=True)
                    _add(v11_vic["first4"], s.get("first4"), exotic=True)
                    if isinstance(sh, dict):
                        _add(v11_vic_shadow["win_all"], sh.get("win_all"))
                        _add(v11_vic_shadow["win_overlay"], sh.get("win_overlay"))
                        _add(v11_vic_shadow["exacta"], sh.get("exacta"), exotic=True)
                        _add(v11_vic_shadow["trifecta"], sh.get("trifecta"), exotic=True)
                        _add(v11_vic_shadow["first4"], sh.get("first4"), exotic=True)

        elif kind == "quaddie":
            if not is_v11:
                _add(v10_global["quaddie"], s.get("quaddie"), exotic=True)
            else:
                sh_q = (s.get("shadow_v1_0") or {}).get("quaddie")
                _add(v10_global["quaddie"], sh_q, exotic=True)
                if state in CORE_STATES:
                    _add(v11_core["quaddie"], s.get("quaddie"), exotic=True)
                if state == "VIC":
                    _add(v11_vic["quaddie"], s.get("quaddie"), exotic=True)
                    _add(v11_vic_shadow["quaddie"], sh_q, exotic=True)

    return {
        "v10_wind_populated": f"{v10_wind_pop}/{v10_wind_tot} ({(v10_wind_pop / v10_wind_tot * 100.0) if v10_wind_tot else 0.0:.1f}%)",
        "v10_global": {
            **{k: _fmt(v) for k, v in v10_global.items()},
            "core_rollup": _rollup([v10_global["win_all"], v10_global["exacta"], v10_global["trifecta"]]),
        },
        "v11_core": {
            **{k: _fmt(v) for k, v in v11_core.items()},
            "core_rollup": _rollup([v11_core["win_all"], v11_core["exacta"], v11_core["trifecta"]]),
        },
        "v11_vic": {
            **{k: _fmt(v) for k, v in v11_vic.items()},
            "core_rollup": _rollup([v11_vic["win_all"], v11_vic["exacta"], v11_vic["trifecta"]]),
        },
        "v11_vic_shadow": {
            **{k: _fmt(v) for k, v in v11_vic_shadow.items()},
            "core_rollup": _rollup([v11_vic_shadow["win_all"], v11_vic_shadow["exacta"], v11_vic_shadow["trifecta"]]),
        },
        "h2h_all": {
            "races": h2h_all["races"],
            "rank_changed_count": len(h2h_all["rank_changed"]),
            "rank_changed": sorted(h2h_all["rank_changed"]),
            "v11_win": _fmt(h2h_all["v11_win"]),
            "v10_win": _fmt(h2h_all["v10_win"]),
        },
        "h2h_core": {
            "races": h2h_core["races"],
            "rank_changed_count": len(h2h_core["rank_changed"]),
            "rank_changed": sorted(h2h_core["rank_changed"]),
            "v11_win": _fmt(h2h_core["v11_win"]),
            "v10_win": _fmt(h2h_core["v10_win"]),
        },
    }


def _build_locked_shadow_from_live(settlement: Dict[str, Any]) -> Dict[str, Any]:
    """
    When EVERY runner in a race has #23 (youtube_transcripts) == 5.0, v1.1 and v1.0 are
    mathematically identical in ranking & pricing because the remaining 24 weights scale by an
    identical constant ratio (100.0 / 100.5). Copy locked live v1.1 outcomes cleanly to shadow_v1_0.
    """
    win_all = copy.deepcopy(settlement.get("win_all"))
    top_num = int((win_all or {}).get("runner_number") or 0) or None
    top_name = (win_all or {}).get("runner_name")
    return {
        "model_version": "v1.0",
        "top_runner_number": top_num,
        "top_runner_name": top_name,
        "rank_changed": False,
        "fluc_direction": settlement.get("fluc_direction", "Steady"),
        "win_all": win_all,
        "win_overlay": copy.deepcopy(settlement.get("win_overlay")),
        "win_skipped_reason": settlement.get("win_skipped_reason"),
        "top_runner_won": settlement.get("top_runner_won"),
        "srm": copy.deepcopy(settlement.get("srm") or []),
        "exacta": copy.deepcopy(settlement.get("exacta")),
        "trifecta": copy.deepcopy(settlement.get("trifecta")),
        "first4": copy.deepcopy(settlement.get("first4")),
        "top_runner_factor_scores": copy.deepcopy(settlement.get("top_runner_factor_scores") or {}),
        "top_runner_factor_populated": copy.deepcopy(settlement.get("top_runner_factor_populated") or {}),
    }


def run_patch_healthcheck_fixes(dry_run: bool = False) -> Dict[str, Any]:
    store = FirestoreStore(dry_run=dry_run)
    http = PoliteHttpClient(min_delay_seconds=0.8)
    lb = LadbrokesSource(http)
    ws = WeatherSource(http)
    bsp_src = BetfairBspSource(http)

    tracks_cfg = json.loads(TRACKS_CONFIG_PATH.read_text(encoding="utf-8"))
    tracks_map = dict(tracks_cfg["tracks"]) if isinstance(tracks_cfg, dict) and "tracks" in tracks_cfg else dict(tracks_cfg)
    for k, v in COUNTRY_TRACK_META.items():
        tracks_map.setdefault(k, v)

    all_meetings = store.list_collection("meetings", limit=2000)
    all_settlements = store.list_collection("settlements", limit=5000)
    meeting_state_map: Dict[Tuple[str, str], str] = {
        (str(m.get("date") or ""), str(m.get("meeting_slug") or "")): str(m.get("state") or "").upper()
        for m in all_meetings
        if isinstance(m, dict)
    }

    before_metrics = _compute_metrics_snapshot(all_settlements, meeting_state_map)
    logger.info("BEFORE_METRICS | %s", json.dumps(before_metrics))

    settlement_by_id: Dict[str, Dict[str, Any]] = {
        str(s.get("settlement_id") or s.get("_doc_id") or ""): copy.deepcopy(s)
        for s in all_settlements
        if isinstance(s, dict)
    }

    # =========================================================================
    # PATCH 1: 6 shadow_v1_0 drift races (all runners have #23 == 5.0)
    # =========================================================================
    shadow_patched: List[str] = []
    for date_str, slug, rnum, rid in SHADOW_DRIFT_TARGETS:
        s_doc = store.get_doc("settlements", rid)
        r_doc = store.get_doc("races", rid)
        if not s_doc or not r_doc:
            logger.warning("PATCH1_SKIP missing doc for %s %s R%d (%s)", date_str, slug, rnum, rid)
            continue

        # Verify every runner has #23 == 5.0 before copying locked live v1.1 -> shadow_v1_0
        non_neutral_yt = [
            (sr.get("runner_number"), a.get("score"))
            for sr in (r_doc.get("scored_runners") or [])
            for a in (sr.get("audit_23pt") or [])
            if isinstance(a, dict) and a.get("key") == "youtube_transcripts" and abs(float(a.get("score", 5.0)) - 5.0) > 1e-6
        ]
        if non_neutral_yt:
            logger.warning("PATCH1_ABORT %s %s R%d has non-neutral #23: %s", date_str, slug, rnum, non_neutral_yt)
            continue

        new_shadow = _build_locked_shadow_from_live(s_doc)
        old_sh = s_doc.get("shadow_v1_0") or {}
        if old_sh != new_shadow:
            store.set_doc("settlements", rid, {"shadow_v1_0": new_shadow}, merge=True)
            emb_s = copy.deepcopy(r_doc.get("settlement") or s_doc)
            emb_s["shadow_v1_0"] = new_shadow
            store.set_doc("races", rid, {"settlement": emb_s}, merge=True)
            shadow_patched.append(f"{date_str} {slug} R{rnum} ({rid})")
            logger.info(
                "PATCH1_APPLIED | %s %s R%d | shadow top #%s -> #%s | rank_changed %s -> False",
                date_str,
                slug,
                rnum,
                old_sh.get("top_runner_number"),
                new_shadow.get("top_runner_number"),
                old_sh.get("rank_changed"),
            )
        if rid in settlement_by_id:
            settlement_by_id[rid]["shadow_v1_0"] = new_shadow

    # =========================================================================
    # PATCH 2: 2 Dead-Heat Overpayments (Doomben R9 First 4 & Newcastle Quaddie)
    # =========================================================================
    dead_heat_patched: List[Dict[str, Any]] = []

    # 2A) 2026-12-05 Doomben R9 First 4 (11-3-8-1 official div $67.70 -> $28.21 ret / +$18.21 net)
    doomben_r = store.get_doc("races", DOOMBEN_R9_ID)
    doomben_s = store.get_doc("settlements", DOOMBEN_R9_ID)
    if doomben_r and doomben_s:
        ev = lb.fetch_race_event(DOOMBEN_R9_ID, use_cache=False)
        fresh_divs = (ev or {}).get("dividends") or {}
        fresh_res = (ev or {}).get("results") or doomben_r.get("results") or []
        merged_divs = {**(doomben_r.get("dividends") or {}), **fresh_divs}
        top4_order = doomben_s.get("top4_order") or [r["runner_number"] for r in sorted(fresh_res, key=lambda x: x["position"])[:4]]
        scratched_set = _collect_race_scratched_set(doomben_r)
        new_f4 = settle_single_exotic(
            ex_key="first4",
            ticket=(doomben_r.get("exotics") or {}).get("first4"),
            top4_order=top4_order,
            dividends=merged_divs,
            scratched_set=scratched_set,
            required_order_len=4,
            results=fresh_res,
        )
        old_f4 = doomben_s.get("first4") or {}
        if new_f4 and (
            old_f4.get("dividend") != new_f4.get("dividend")
            or old_f4.get("return") != new_f4.get("return")
            or old_f4.get("profit") != new_f4.get("profit")
        ):
            store.set_doc("settlements", DOOMBEN_R9_ID, {"first4": new_f4}, merge=True)
            emb_s = copy.deepcopy(doomben_r.get("settlement") or doomben_s)
            emb_s["first4"] = new_f4
            store.set_doc("races", DOOMBEN_R9_ID, {"dividends": merged_divs, "settlement": emb_s}, merge=True)
            dead_heat_patched.append(
                {
                    "doc": f"2026-12-05 doomben R9 ({DOOMBEN_R9_ID}) first4",
                    "before": {"dividend": old_f4.get("dividend"), "return": old_f4.get("return"), "profit": old_f4.get("profit")},
                    "after": {"dividend": new_f4.get("dividend"), "return": new_f4.get("return"), "profit": new_f4.get("profit")},
                }
            )
            logger.info(
                "PATCH2A_DOOMBEN_R9 | div %s -> %s | ret %s -> %s | net %s -> %s | first4_by_combo=%s",
                old_f4.get("dividend"),
                new_f4.get("dividend"),
                old_f4.get("return"),
                new_f4.get("return"),
                old_f4.get("profit"),
                new_f4.get("profit"),
                merged_divs.get("first4_by_combo"),
            )
        if new_f4 and DOOMBEN_R9_ID in settlement_by_id:
            settlement_by_id[DOOMBEN_R9_ID]["first4"] = new_f4

    # 2B) 2026-12-12 Newcastle Quaddie (9-1-4-1 official div $31.40 -> live $8.72 ret / -$1.28 net; shadow $5.81 ret / -$4.19 net)
    newc_m = store.get_doc("meetings", "2026-12-12_newcastle")
    newc_q = store.get_doc("settlements", NEWCASTLE_QUADDIE_ID)
    if newc_m and newc_q:
        newc_races = [
            r for r in store.query_by_field("races", "date", "2026-12-12")
            if isinstance(r, dict) and r.get("meeting_slug") == "newcastle"
        ]
        race_by_id = {str(r.get("race_id") or r.get("_doc_id")): r for r in newc_races}
        q_ticket = newc_m.get("quaddie_ticket") or {}
        for leg in q_ticket.get("legs") or []:
            leg_rid = str(leg.get("race_id") or "")
            if not leg_rid or leg_rid not in race_by_id:
                continue
            ev = lb.fetch_race_event(leg_rid, use_cache=False)
            fresh_divs = (ev or {}).get("dividends") or {}
            if fresh_divs:
                merged_d = {**(race_by_id[leg_rid].get("dividends") or {}), **fresh_divs}
                race_by_id[leg_rid]["dividends"] = merged_d
                store.set_doc("races", leg_rid, {"dividends": merged_d}, merge=True)

        new_live_q = _settle_quaddie_ticket(q_ticket, race_by_id, meeting_abandoned=False)
        old_live_q = newc_q.get("quaddie") or {}

        # Rebuild saved shadow ticket from existing shadow_v1_0.quaddie legs (zero drift!)
        old_sh_wrap = newc_q.get("shadow_v1_0") or {}
        old_sh_q = old_sh_wrap.get("quaddie") if isinstance(old_sh_wrap, dict) else None
        new_sh_q = None
        if isinstance(old_sh_q, dict) and old_sh_q.get("legs"):
            leg_rid_by_rnum = {int(l["race_number"]): l["race_id"] for l in (q_ticket.get("legs") or [])}
            sh_ticket = {
                "display": old_sh_q.get("display"),
                "combinations": old_sh_q.get("combos_orig") or old_sh_q.get("combinations"),
                "legs": [
                    {
                        "race_id": leg_rid_by_rnum[int(sl["race_number"])],
                        "race_number": int(sl["race_number"]),
                        "runner_numbers": list(sl.get("runner_numbers") or []),
                        "runner_names": list(sl.get("runner_names") or []),
                    }
                    for sl in old_sh_q["legs"]
                    if int(sl["race_number"]) in leg_rid_by_rnum
                ],
            }
            if len(sh_ticket["legs"]) == 4:
                new_sh_q = _settle_quaddie_ticket(sh_ticket, race_by_id, meeting_abandoned=False)

        q_patch: Dict[str, Any] = {}
        if new_live_q and (
            old_live_q.get("dividend") != new_live_q.get("dividend")
            or old_live_q.get("return") != new_live_q.get("return")
            or old_live_q.get("profit") != new_live_q.get("profit")
        ):
            q_patch["quaddie"] = new_live_q
        if new_sh_q and isinstance(old_sh_q, dict) and (
            old_sh_q.get("dividend") != new_sh_q.get("dividend")
            or old_sh_q.get("return") != new_sh_q.get("return")
            or old_sh_q.get("profit") != new_sh_q.get("profit")
        ):
            q_patch["shadow_v1_0"] = {**old_sh_wrap, "quaddie": new_sh_q}

        if q_patch:
            store.set_doc("settlements", NEWCASTLE_QUADDIE_ID, q_patch, merge=True)
            dead_heat_patched.append(
                {
                    "doc": f"2026-12-12 newcastle quaddie ({NEWCASTLE_QUADDIE_ID})",
                    "live_before": {"dividend": old_live_q.get("dividend"), "return": old_live_q.get("return"), "profit": old_live_q.get("profit")},
                    "live_after": {"dividend": (new_live_q or {}).get("dividend"), "return": (new_live_q or {}).get("return"), "profit": (new_live_q or {}).get("profit")},
                    "shadow_before": {"dividend": (old_sh_q or {}).get("dividend"), "return": (old_sh_q or {}).get("return"), "profit": (old_sh_q or {}).get("profit")},
                    "shadow_after": {"dividend": (new_sh_q or {}).get("dividend"), "return": (new_sh_q or {}).get("return"), "profit": (new_sh_q or {}).get("profit")},
                }
            )
            logger.info(
                "PATCH2B_NEWCASTLE_QUADDIE | live div %s->%s ret %s->%s net %s->%s | shadow ret %s->%s net %s->%s",
                old_live_q.get("dividend"),
                (new_live_q or {}).get("dividend"),
                old_live_q.get("return"),
                (new_live_q or {}).get("return"),
                old_live_q.get("profit"),
                (new_live_q or {}).get("profit"),
                (old_sh_q or {}).get("return"),
                (new_sh_q or {}).get("return"),
                (old_sh_q or {}).get("profit"),
                (new_sh_q or {}).get("profit"),
            )
            if NEWCASTLE_QUADDIE_ID in settlement_by_id:
                settlement_by_id[NEWCASTLE_QUADDIE_ID].update(q_patch)

    # =========================================================================
    # PATCH 3: 22 Historical v1.0 wind_impact Records (2026-11-25 -> 2026-12-05)
    # =========================================================================
    wind_reports: List[Dict[str, Any]] = []
    bsp_cache_by_date: Dict[str, Dict[str, Dict[str, Any]]] = {}

    for date_str in _iter_dates("2026-11-25", "2026-12-05"):
        day_meetings = store.query_by_field("meetings", "date", date_str)
        day_races = store.query_by_field("races", "date", date_str)
        day_settlements = store.query_by_field("settlements", "date", date_str)

        m_by_slug = {str(m.get("meeting_slug") or ""): m for m in day_meetings if isinstance(m, dict) and m.get("meeting_slug")}
        r_by_slug: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in day_races:
            if isinstance(r, dict) and r.get("meeting_slug"):
                r_by_slug[str(r["meeting_slug"])].append(r)
        s_by_rid = {
            str(s.get("race_id") or s.get("settlement_id")): s
            for s in day_settlements
            if isinstance(s, dict) and s.get("kind") == "race"
        }
        q_by_slug = {
            str(s.get("meeting_slug") or ""): s
            for s in day_settlements
            if isinstance(s, dict) and s.get("kind") == "quaddie"
        }

        for slug, m_races in sorted(r_by_slug.items()):
            # Check if ANY settled non-void race in this meeting has unpopulated wind_impact
            needs_wind = False
            for r in m_races:
                rid = str(r.get("race_id") or r.get("_doc_id") or "")
                s = s_by_rid.get(rid)
                if not s:
                    continue
                w_all = s.get("win_all") or {}
                if isinstance(w_all, dict) and (w_all.get("void") or w_all.get("scratched")):
                    continue
                fp = s.get("top_runner_factor_populated") or {}
                fs = s.get("top_runner_factor_scores") or {}
                pop = bool(fp.get("wind_impact")) if "wind_impact" in fp else (
                    "wind_impact" in fs and fs["wind_impact"] is not None and abs(float(fs["wind_impact"]) - 5.0) > 1e-6
                )
                if not pop:
                    needs_wind = True
                    break

            if not needs_wind:
                continue

            m_doc = m_by_slug.get(slug)
            track_meta = dict((m_doc or {}).get("track_meta") or (m_races[0].get("track_meta") or {}))
            if "lat" not in track_meta or "lon" not in track_meta:
                vname = (m_doc or {}).get("display_name") or (m_doc or {}).get("name") or m_races[0].get("meeting_name") or slug
                matched = match_track(str(vname), tracks_map)
                if matched:
                    track_meta = {**matched[1], **track_meta}
                elif slug in tracks_map:
                    track_meta = {**tracks_map[slug], **track_meta}

            resolved_weather = ws.fetch_track_weather(track_meta, target_date=date_str)
            if not has_valid_weather_wind(resolved_weather):
                logger.warning("PATCH3_FAIL Open-Meteo Archive unavailable for %s %s", date_str, slug)
                continue

            wind_kph = round(float(resolved_weather.get("wind_kph") if resolved_weather.get("wind_kph") is not None else resolved_weather.get("wind_speed_kmh")), 1)
            if m_doc:
                m_doc_id = str(m_doc.get("_doc_id") or f"{date_str}_{slug}")
                store.set_doc("meetings", m_doc_id, {"weather": resolved_weather, "wind_kph": wind_kph}, merge=True)

            # Fetch Betfair BSP for this date once so any flipped #1 pick still gets accurate BSP
            if date_str not in bsp_cache_by_date:
                try:
                    bsp_cache_by_date[date_str] = bsp_src.fetch_daily_bsp(date_str) or {}
                except Exception as exc:
                    logger.warning("Betfair BSP fetch failed for %s during patch (non-fatal): %s", date_str, exc)
                    bsp_cache_by_date[date_str] = {}
            day_bsp = bsp_cache_by_date[date_str]

            updated_m_races: List[Dict[str, Any]] = []
            any_score_changed = False
            m_report: Dict[str, Any] = {
                "date": date_str,
                "meeting_slug": slug,
                "weather_effect": resolved_weather.get("effect"),
                "headwind_kmh": resolved_weather.get("headwind_kmh"),
                "wind_kph": wind_kph,
                "races": [],
                "quaddie_diffs": [],
            }

            for r in sorted(m_races, key=lambda x: int(x.get("race_number") or 0)):
                rid = str(r.get("race_id") or r.get("_doc_id") or "")
                existing_s = s_by_rid.get(rid)
                wind_updates = build_wind_updates_for_race(r, resolved_weather)
                res = apply_factor_updates_and_recalculate_race(
                    r,
                    existing_s,
                    wind_updates,
                    weather=resolved_weather,
                    bsp_lookup=day_bsp,
                )
                u_race = res["updated_race"]
                u_settle = res["updated_settlement"]
                updated_m_races.append(u_race)

                if res["score_changed"]:
                    any_score_changed = True
                    race_patch = {
                        "weather": u_race.get("weather"),
                        "wind_kph": u_race.get("wind_kph"),
                        "scored_runners": u_race.get("scored_runners"),
                        "win_selection": u_race.get("win_selection"),
                        "srm_combos": u_race.get("srm_combos"),
                        "exotics": u_race.get("exotics"),
                    }
                    if u_settle is not None:
                        race_patch["settlement"] = u_settle
                        store.set_doc("settlements", rid, u_settle, merge=False)
                        settlement_by_id[rid] = copy.deepcopy(u_settle)
                    store.set_doc("races", rid, race_patch, merge=True)
                else:
                    race_patch = {
                        "weather": u_race.get("weather"),
                        "wind_kph": u_race.get("wind_kph"),
                        "scored_runners": u_race.get("scored_runners"),
                    }
                    if u_settle is not None:
                        race_patch["settlement"] = u_settle
                        s_meta_patch = {
                            "wind_kph": u_settle.get("wind_kph"),
                            "top_runner_factor_populated": u_settle.get("top_runner_factor_populated"),
                            "top_runner_factor_scores": u_settle.get("top_runner_factor_scores"),
                        }
                        store.set_doc("settlements", rid, s_meta_patch, merge=True)
                        if rid in settlement_by_id:
                            settlement_by_id[rid].update(s_meta_patch)
                    store.set_doc("races", rid, race_patch, merge=True)

                m_report["races"].append(
                    {
                        "race_number": r.get("race_number"),
                        "race_id": rid,
                        "score_changed": res["score_changed"],
                        "ranking_changed": res["ranking_changed"],
                        "top5_before": res["top5_before"],
                        "top5_after": res["top5_after"],
                        "bets_changed": res["bets_changed"],
                        "bet_diffs": res["bet_diffs"],
                    }
                )
                logger.info(
                    "PATCH3_RACE | %s %s R%s | score_chg=%s rank_chg=%s (%s->%s) bet_diffs=%d",
                    date_str,
                    slug,
                    r.get("race_number"),
                    res["score_changed"],
                    res["ranking_changed"],
                    res["top5_before"],
                    res["top5_after"],
                    len(res["bet_diffs"]),
                )
                for df in res["bet_diffs"]:
                    logger.info(
                        "  PATCH3_DIFF | %s %s R%s | [%s] %s  ==>  %s (delta=%+.2f)",
                        date_str,
                        slug,
                        r.get("race_number"),
                        df["bet_type"],
                        df["before"],
                        df["after"],
                        df["net_delta"],
                    )

            if m_doc and any_score_changed:
                existing_q = q_by_slug.get(slug)
                q_res = recalculate_meeting_quaddie_if_needed(m_doc, updated_m_races, existing_q)
                if q_res["changed"] and q_res["new_ticket"]:
                    m_doc_id = str(m_doc.get("_doc_id") or f"{date_str}_{slug}")
                    store.set_doc("meetings", m_doc_id, {"quaddie_ticket": q_res["new_ticket"]}, merge=True)
                    if q_res["new_quaddie_settlement"]:
                        q_sid = str(q_res["new_quaddie_settlement"]["settlement_id"])
                        store.set_doc("settlements", q_sid, q_res["new_quaddie_settlement"], merge=False)
                        settlement_by_id[q_sid] = copy.deepcopy(q_res["new_quaddie_settlement"])
                    m_report["quaddie_diffs"] = q_res["diffs"]
                    for df in q_res["diffs"]:
                        logger.info(
                            "  PATCH3_QUADDIE_DIFF | %s %s | [%s] %s  ==>  %s (delta=%+.2f)",
                            date_str,
                            slug,
                            df["bet_type"],
                            df["before"],
                            df["after"],
                            df["net_delta"],
                        )

            wind_reports.append(m_report)

    # Re-read settlements from Firestore when live (not dry-run) to guarantee AFTER reflects persisted state
    final_settlements = list(settlement_by_id.values()) if dry_run else store.list_collection("settlements", limit=5000)
    after_metrics = _compute_metrics_snapshot(final_settlements, meeting_state_map)

    report = {
        "dry_run": dry_run,
        "shadow_patched_count": len(shadow_patched),
        "shadow_patched": shadow_patched,
        "dead_heat_patched": dead_heat_patched,
        "wind_meetings_processed": len(wind_reports),
        "wind_reports": wind_reports,
        "before_metrics": before_metrics,
        "after_metrics": after_metrics,
    }
    logger.info("AFTER_METRICS | %s", json.dumps(after_metrics))
    logger.info("FINAL_PATCH_REPORT | %s", json.dumps(report))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Idempotent Firestore patch for shadow drift, dead-heat dividends, and v1.0 wind_impact backfill.")
    parser.add_argument("--dry-run", action="store_true", default=(os.environ.get("DRY_RUN", "false").lower() == "true"))
    args = parser.parse_args()
    run_patch_healthcheck_fixes(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
