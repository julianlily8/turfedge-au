from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from pipeline.src.engine.settlement import settle_meeting_quaddie
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import LadbrokesSource

V1_1_START_DATE = "2026-12-06"


def _v10_quaddie_stats(store: FirestoreStore) -> Dict[str, Any]:
    d0 = datetime.strptime("2026-11-25", "%Y-%m-%d").date()
    d1 = datetime.strptime("2026-12-20", "%Y-%m-%d").date()
    bets = 0
    wins = 0
    staked = 0.0
    ret = 0.0
    cur = d0
    while cur <= d1:
        ds = cur.strftime("%Y-%m-%d")
        for s in store.query_by_field("settlements", "date", ds):
            if s.get("kind") != "quaddie":
                continue
            mv = s.get("model_version") or ("v1.1" if ds >= V1_1_START_DATE else "v1.0")
            q = s.get("quaddie") if mv == "v1.0" else (s.get("shadow_v1_0") or {}).get("quaddie")
            if not isinstance(q, dict) or q.get("void") or q.get("skipped"):
                continue
            eff = float(q.get("effective_stake") if q.get("effective_stake") is not None else q.get("stake") or 0.0)
            if eff <= 0.0:
                continue
            bets += 1
            if q.get("won"):
                wins += 1
            staked += eff
            ret += float(q.get("return") or 0.0)
        cur += timedelta(days=1)
    net = round(ret - staked, 2)
    pot = round((net / staked) * 100.0, 1) if staked > 0 else 0.0
    return {
        "bets": bets,
        "wins": wins,
        "staked": round(staked, 2),
        "ret": round(ret, 2),
        "net": net,
        "pot": pot,
    }


def run_fix() -> None:
    dry_run = (os.getenv("DRY_RUN") or "false").strip().lower() == "true"
    store = FirestoreStore()
    lb = LadbrokesSource(PoliteHttpClient())

    date_str = "2026-12-16"
    slug = "ipswich"
    meeting_id = f"{date_str}_{slug}"
    quaddie_id = f"quaddie_{date_str}_{slug}"

    before_v10_q = _v10_quaddie_stats(store)
    existing_q_doc = store.get_doc("settlements", quaddie_id)
    meeting = store.get_doc("meetings", meeting_id)
    races = [r for r in store.query_by_field("races", "date", date_str) if r.get("meeting_slug") == slug]
    for r in races:
        r.pop("_doc_id", None)

    print("=== 2026-12-16 IPSWICH QUADDIE SURGICAL FIX ===")
    print("Existing settlements/quaddie_2026-12-16_ipswich:", json.dumps(existing_q_doc))
    if not meeting:
        print("Meeting doc not found!")
        return

    # Refresh R4 and R7 official Ladbrokes dividends (R4 Early Quadrella excluded; R7 Quadrella = $7.60 FD pool)
    now_iso = datetime.now(timezone.utc).isoformat()
    updated_races: List[Dict[str, Any]] = []
    for r in sorted(races, key=lambda x: int(x.get("race_number") or 0)):
        rnum = int(r.get("race_number") or 0)
        rid = r["race_id"]
        if rnum in (4, 5, 6, 7):
            ev = lb.fetch_race_event(rid)
            divs = ev.get("dividends") or {}
            print(f"  Ladbrokes R{rnum} ({rid}): status={ev.get('status')}, results={len(ev.get('results') or [])}, parsed_divs={divs}")
            patch: Dict[str, Any] = {"dividends": divs, "updated_at": now_iso}
            if rnum in (5, 6, 7) and str(ev.get("status") or "").lower() == "abandoned":
                patch["status"] = "Abandoned"
                patch["settled"] = False
            if not dry_run:
                store.set_doc("races", rid, patch, merge=True)
            r = {**r, **patch}
        updated_races.append(r)

    analyzed_races = [r for r in updated_races if r.get("pre_jump_analyzed") or r.get("baseline_analyzed")]
    q_doc = settle_meeting_quaddie(meeting, analyzed_races)
    if not q_doc:
        print("settle_meeting_quaddie returned None!")
        return

    q_doc["settled_at"] = now_iso
    print("Settled Ipswich Quaddie (primary):", json.dumps(q_doc.get("quaddie"), indent=2))
    print("Settled Ipswich Quaddie (shadow_v1_0):", json.dumps((q_doc.get("shadow_v1_0") or {}).get("quaddie"), indent=2))

    if not dry_run:
        store.set_doc("settlements", q_doc["settlement_id"], q_doc, merge=True)
        store.set_doc("meetings", meeting_id, {"quaddie_settlement": q_doc, "updated_at": now_iso}, merge=True)

    after_v10_q = _v10_quaddie_stats(store)
    print("v1.0 Global Quaddie BEFORE:", json.dumps(before_v10_q))
    print("v1.0 Global Quaddie AFTER:", json.dumps(after_v10_q))


if __name__ == "__main__":
    run_fix()
