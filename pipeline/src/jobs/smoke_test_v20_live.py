from __future__ import annotations

import argparse
import time
from collections import Counter
from typing import Any, Dict, List

from pipeline.src.engine.scorer_23pt import load_factor_weights
from pipeline.src.firestore_client import FirestoreStore


def run_smoke_test(target_date: str = "2027-01-01") -> Dict[str, Any]:
    """Strictly read-only live v2.0 Firestore smoke test (0 writes, 0 artifacts)."""
    t0 = time.monotonic()
    store = FirestoreStore(dry_run=False)
    v20_cfg = load_factor_weights()
    factors = list(v20_cfg.get("factors") or [])
    expected_w = {str(f["key"]): float(f["weight"]) for f in factors}
    weight_sum = round(sum(expected_w.values()), 4)

    meetings = store.query_by_field("meetings", "date", target_date)
    races = store.query_by_field("races", "date", target_date)
    settlements = store.query_by_field("settlements", "date", target_date)

    race_settlements = sorted(
        [s for s in settlements if s.get("kind") == "race"],
        key=lambda x: (str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    )
    multis_settlements = [s for s in settlements if s.get("kind") in ("meeting_multis", "quaddie")]

    mv_races = Counter(str(r.get("model_version") or "MISSING") for r in races)
    pm_races = Counter(str(r.get("pricing_mode") or "MISSING") for r in races)
    mv_settles = Counter(str(s.get("model_version") or "MISSING") for s in race_settlements)
    races_with_srm = sum(1 for r in races if r.get("srm_combos"))
    settles_with_srm = sum(1 for s in race_settlements if s.get("srm"))
    shadow_present = sum(1 for s in race_settlements if isinstance(s.get("shadow_v1_0"), dict) and s.get("shadow_v1_0"))
    sp_clv_present = sum(
        1
        for s in race_settlements
        if isinstance(s.get("win_all"), dict) and s["win_all"].get("clv_sp_pct") is not None
    )
    mtj_present = sum(
        1
        for s in race_settlements
        if isinstance(s.get("win_all"), dict) and s["win_all"].get("minutes_to_jump") is not None
    )
    no_overlay_skips = sum(
        1
        for s in race_settlements
        if s.get("win_skipped_reason") == "no_qualifying_overlay"
        or (isinstance(s.get("win_all"), dict) and s["win_all"].get("skip_reason") == "no_qualifying_overlay")
    )

    elapsed = round(time.monotonic() - t0, 2)
    print("=" * 100)
    print(f"FORMLINE — STRICTLY READ-ONLY LIVE v2.0 SMOKE TEST ({target_date})")
    print("Guardrails: 0 Firestore writes | 0 code/weight edits | 0 public artifacts")
    print("=" * 100)
    print(
        f"Config: model_version={v20_cfg.get('model_version')} | pricing_mode={v20_cfg.get('pricing_mode')} | "
        f"convex_lambda={v20_cfg.get('convex_lambda')} | #15_jockey_course={expected_w.get('jockey_course_record')} | "
        f"weight_sum={weight_sum}"
    )
    print(
        f"Inventory ({target_date}): meetings={len(meetings)} | races={len(races)} | "
        f"race_settlements={len(race_settlements)} | meeting_multis={len(multis_settlements)}"
    )
    print(
        f"Versions: race_mv={dict(mv_races)} | race_pm={dict(pm_races)} | settle_mv={dict(mv_settles)}"
    )
    print(
        f"v2.0 Invariants: races_with_srm={races_with_srm}/{len(races)} | "
        f"settles_with_srm={settles_with_srm}/{len(race_settlements)} | "
        f"shadow_v1_0={shadow_present}/{len(race_settlements)} | "
        f"clv_sp_pct={sp_clv_present}/{len(race_settlements)} | "
        f"minutes_to_jump={mtj_present}/{len(race_settlements)} | "
        f"no_overlay_skips={no_overlay_skips} | elapsed={elapsed}s"
    )

    return {
        "date": target_date,
        "meetings": len(meetings),
        "races": len(races),
        "race_settlements": len(race_settlements),
        "meeting_multis": len(multis_settlements),
        "races_with_srm": races_with_srm,
        "settles_with_srm": settles_with_srm,
        "shadow_present": shadow_present,
        "sp_clv_present": sp_clv_present,
        "mtj_present": mtj_present,
        "no_overlay_skips": no_overlay_skips,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Strictly read-only live v2.0 Firestore smoke test.")
    parser.add_argument("--date", default="2027-01-01", help="Target date (YYYY-MM-DD)")
    args = parser.parse_args()
    run_smoke_test(args.date)


if __name__ == "__main__":
    main()
