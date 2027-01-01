from __future__ import annotations

import argparse
import json
import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from pipeline.scripts._common import commit_patches, in_date_range, load_collections
from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer

logger = logging.getLogger(__name__)


def run_refresh_race_previews(
    start: str = "2026-12-31",
    end: str = "2026-12-31",
    *,
    apply_mode: bool = False,
    clear_only: bool = False,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Strictly preview-only refresh for `race.race_preview` on non-abandoned races in `[start, end]`.
    NEVER mutates scores, probabilities, rated_price, win_selection, locked_audit_23pt, or settlements.
    - `--dry-run` (default): previews exact before/after diffs with 0 Firestore writes.
    - `--clear-only`: sets `race_preview = None` (so frontend renders deterministic fact-based Top 4).
    - Otherwise invokes the upgraded cliché-free `GeminiBatchAnalyzer.generate_post_pricing_previews()`
      with cross-meeting opener tracking and structured rejection logging.
    """
    gemini = GeminiBatchAnalyzer()
    if not clear_only and not gemini.is_configured:
        logger.error(
            "GEMINI_API_KEY is not configured — cannot regenerate race_preview without --clear-only. "
            "Export GEMINI_API_KEY or pass --clear-only."
        )
        return {
            "status": "skipped_missing_gemini_api_key",
            "mode": "APPLY" if apply_mode else "DRY_RUN",
            "clear_only": clear_only,
            "date_range": f"{start}..{end}",
            "meetings_count": 0,
            "races_scanned": 0,
            "previews_valid": 0,
            "previews_repaired": 0,
            "previews_rejected": 0,
            "previews_cleared": 0,
            "repair_reasons": {},
            "rejection_reasons": {},
            "patches_prepared": 0,
            "patches_written": 0,
            "samples": [],
        }

    _, races, _, store = load_collections(
        snapshot_json=snapshot_json,
        apply_mode=apply_mode,
        start_date=start,
        end_date=end,
        collections=("races",),
    )
    target_races = [
        r
        for r in races
        if in_date_range(r.get("date"), start, end)
        and (r.get("status") or "").lower() != "abandoned"
    ]

    by_meeting: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in target_races:
        key = (str(r.get("date") or ""), str(r.get("meeting_name") or r.get("meeting_slug") or ""))
        by_meeting[key].append(r)

    patches: List[Tuple[str, str, Dict[str, Any]]] = []
    samples: List[Dict[str, Any]] = []
    valid_total = 0
    repaired_total = 0
    rejected_total = 0
    cleared_total = 0
    repair_reasons: Dict[str, int] = {}
    rejection_reasons: Dict[str, int] = {}

    for (d, m_name), m_races in sorted(by_meeting.items()):
        m_races_sorted = sorted(m_races, key=lambda x: int(x.get("race_number") or 0))
        old_previews = {str(r.get("race_id") or r.get("_doc_id") or ""): r.get("race_preview") for r in m_races_sorted}

        if clear_only:
            for r in m_races_sorted:
                r["race_preview"] = None
        else:
            meta = gemini.generate_post_pricing_previews(m_name, m_races_sorted)
            valid_total += int(meta.get("previews_valid") or 0)
            repaired_total += int(meta.get("previews_repaired") or 0)
            rejected_total += int(meta.get("previews_rejected") or 0)
            for rk, rv in (meta.get("repair_reasons") or {}).items():
                repair_reasons[rk] = repair_reasons.get(rk, 0) + int(rv)
            for rk, rv in (meta.get("rejection_reasons") or {}).items():
                rejection_reasons[rk] = rejection_reasons.get(rk, 0) + int(rv)

        for r in m_races_sorted:
            rid = str(r.get("race_id") or r.get("_doc_id") or "")
            if not rid:
                continue
            before = old_previews.get(rid)
            after = r.get("race_preview")
            if before != after:
                patches.append(("races", rid, {"race_preview": after}))
                if after is None:
                    cleared_total += 1
                if len(samples) < 8:
                    samples.append(
                        {
                            "date": d,
                            "meeting": m_name,
                            "race_number": r.get("race_number"),
                            "before": (before or "")[:160],
                            "after": (after or "")[:160],
                        }
                    )

    written = commit_patches(store, patches) if apply_mode else 0
    return {
        "status": "ok",
        "mode": "APPLY" if apply_mode else "DRY_RUN",
        "clear_only": clear_only,
        "date_range": f"{start}..{end}",
        "meetings_count": len(by_meeting),
        "races_scanned": len(target_races),
        "previews_valid": valid_total,
        "previews_repaired": repaired_total,
        "previews_rejected": rejected_total,
        "previews_cleared": cleared_total,
        "repair_reasons": repair_reasons,
        "rejection_reasons": rejection_reasons,
        "patches_prepared": len(patches),
        "patches_written": written,
        "samples": samples,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    p = argparse.ArgumentParser(
        description="Preview-only refresh for race_preview using cliché-free post-pricing Gemini writer (dry-run default)."
    )
    p.add_argument("--start", default="2026-12-31")
    p.add_argument("--end", default="2026-12-31")
    p.add_argument("--clear-only", action="store_true", help="Clear race_preview to None so frontend fact-composer renders.")
    p.add_argument("--snapshot-json", default=None, help="Optional local .json/.json.gz snapshot for offline dry-run.")
    p.add_argument("--dry-run", action="store_true", help="Preview diffs with 0 Firestore writes (default).")
    p.add_argument("--apply", action="store_true", help="Write updated race_preview fields to Firestore.")
    args = p.parse_args()

    apply_mode = bool(args.apply) and not bool(args.dry_run)
    res = run_refresh_race_previews(
        start=args.start,
        end=args.end,
        apply_mode=apply_mode,
        clear_only=bool(args.clear_only),
        snapshot_json=args.snapshot_json,
    )
    print(json.dumps(res, indent=2, default=str))
    if res.get("status") == "skipped_missing_gemini_api_key":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
