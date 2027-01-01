from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.src.engine.backfill_recalc import (
    apply_factor_updates_and_recalculate_race,
    compute_days_since_run_audit,
    compute_recent_trials_audit,
    compute_stewards_comments_audit,
    compute_youtube_transcripts_audit,
    recalculate_meeting_quaddie_if_needed,
)
from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.betfair_bsp import BetfairBspSource, normalize_horse_name
from pipeline.src.sources.news_rss import load_archived_youtube_sentiments
from pipeline.src.sources.nsw_freefields import NswFreeFieldsSource
from pipeline.src.sources.podcast_feed import (
    PodcastFeedDiscovery,
    is_duplicate_of_youtube,
    match_podcasts_to_meeting,
)
from pipeline.src.sources.racing_australia import RacingAustraliaFormSource, normalize_ra_horse_name
from pipeline.src.sources.youtube import fetch_local_video_captions
from pipeline.src.sources.youtube_feed import (
    YouTubeFeedDiscovery,
    is_eligible_preview_duration,
    is_video_date_compatible,
    match_videos_to_meeting,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("backfill_factors_v2")

CORE_STATES = {"VIC", "NSW", "SA"}
TARGET_FACTORS = ("days_since_run", "recent_trials", "stewards_comments", "youtube_transcripts")
FIRESTORE_BATCH_MAX_OPS = 45
FIRESTORE_BATCH_MAX_BYTES = 2_000_000  # ~1.91 MiB UTF-8 JSON (generous headroom for protobuf + DocumentMask under Firestore limits)
FIRESTORE_SINGLE_DOC_WARN_BYTES = 850_000
FIRESTORE_BATCH_LIMIT = FIRESTORE_BATCH_MAX_OPS


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith(" UTC"):
            s = s[:-4].strip().replace(" ", "T").replace(" +0000", "Z")
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _compute_meeting_cutoff_utc(date_str: str, meeting_races: List[Dict[str, Any]]) -> datetime:
    """Compute strict pre-race UTC cutoff (earliest R1 advertised_start - 15m, fallback date 01:00Z)."""
    starts: List[datetime] = []
    for r in meeting_races:
        dt = _parse_iso_utc(r.get("advertised_start"))
        if dt is not None:
            starts.append(dt)
    if starts:
        return min(starts) - timedelta(minutes=15)
    d = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return d + timedelta(hours=1)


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


def _factor_is_populated(settlement: Dict[str, Any], fk: str) -> bool:
    fp = settlement.get("top_runner_factor_populated") or {}
    fs = settlement.get("top_runner_factor_scores") or {}
    if fk in fp:
        return bool(fp[fk])
    if fk in fs and fs[fk] is not None:
        try:
            return abs(float(fs[fk]) - 5.0) > 1e-6
        except (TypeError, ValueError):
            return False
    return False


def compute_full_ledger_snapshot(
    settlements: List[Dict[str, Any]],
    meeting_state_map: Dict[Tuple[str, str], str],
) -> Dict[str, Any]:
    """Compute profitability + factor populated coverage across v1.0 Global, v1.1 Core, v1.1 VIC, and Head-to-Head."""

    def _agg() -> Dict[str, Any]:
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

    keys = ("win_all", "win_overlay", "exacta", "trifecta", "first4", "quaddie")
    v10_global = {k: _agg() for k in keys}
    v11_core = {k: _agg() for k in keys}
    v11_vic = {k: _agg() for k in keys}
    v11_vic_sh = {k: _agg() for k in keys}
    h2h_all = {"races": 0, "rank_changed": [], "v11_win": _agg(), "v10_win": _agg()}
    h2h_core = {"races": 0, "rank_changed": [], "v11_win": _agg(), "v10_win": _agg()}

    # Factor populated coverage: {version: {factor: {"overall": [pop, tot], "by_state": {st: [pop, tot]}}}}
    cov: Dict[str, Dict[str, Dict[str, Any]]] = {
        ver: {fk: {"overall": [0, 0], "by_state": defaultdict(lambda: [0, 0])} for fk in TARGET_FACTORS}
        for ver in ("v1.0", "v1.1")
    }

    for s in settlements:
        date_str = str(s.get("date") or "")
        slug = str(s.get("meeting_slug") or "")
        state = str(s.get("state") or meeting_state_map.get((date_str, slug)) or "UNK").upper()
        kind = s.get("kind")
        is_v11 = date_str >= "2026-12-06"
        ver = "v1.1" if is_v11 else "v1.0"

        if kind == "race":
            w_all = s.get("win_all") or {}
            is_void_race = isinstance(w_all, dict) and (w_all.get("void") or w_all.get("scratched"))
            if not is_void_race:
                for fk in TARGET_FACTORS:
                    pop = _factor_is_populated(s, fk)
                    cov[ver][fk]["overall"][1] += 1
                    cov[ver][fk]["by_state"][state][1] += 1
                    if pop:
                        cov[ver][fk]["overall"][0] += 1
                        cov[ver][fk]["by_state"][state][0] += 1

            if not is_v11:
                _add(v10_global["win_all"], s.get("win_all"))
                _add(v10_global["win_overlay"], s.get("win_overlay"))
                _add(v10_global["exacta"], s.get("exacta"), exotic=True)
                _add(v10_global["trifecta"], s.get("trifecta"), exotic=True)
                _add(v10_global["first4"], s.get("first4"), exotic=True)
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
                        _add(v11_vic_sh["win_all"], sh.get("win_all"))
                        _add(v11_vic_sh["win_overlay"], sh.get("win_overlay"))
                        _add(v11_vic_sh["exacta"], sh.get("exacta"), exotic=True)
                        _add(v11_vic_sh["trifecta"], sh.get("trifecta"), exotic=True)
                        _add(v11_vic_sh["first4"], sh.get("first4"), exotic=True)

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
                    _add(v11_vic_sh["quaddie"], sh_q, exotic=True)

    def _fmt_cov_pair(pair: List[int]) -> str:
        p, t = pair[0], pair[1]
        pct = (p / t * 100.0) if t else 0.0
        return f"{p}/{t} ({pct:.1f}%)"

    cov_formatted = {
        ver: {
            fk: {
                "overall": _fmt_cov_pair(cov[ver][fk]["overall"]),
                "overall_pct": round((cov[ver][fk]["overall"][0] / cov[ver][fk]["overall"][1] * 100.0), 1)
                if cov[ver][fk]["overall"][1]
                else 0.0,
                "by_state": {st: _fmt_cov_pair(pr) for st, pr in sorted(cov[ver][fk]["by_state"].items())},
            }
            for fk in TARGET_FACTORS
        }
        for ver in ("v1.0", "v1.1")
    }

    return {
        "coverage": cov_formatted,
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
            **{k: _fmt(v) for k, v in v11_vic_sh.items()},
            "core_rollup": _rollup([v11_vic_sh["win_all"], v11_vic_sh["exacta"], v11_vic_sh["trifecta"]]),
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


def _estimate_firestore_op_bytes(coll: str, doc_id: str, data: Dict[str, Any]) -> int:
    """Estimate UTF-8 serialized JSON payload size for a single Firestore write op."""
    payload = json.dumps(data, separators=(",", ":"), default=str).encode("utf-8")
    return len(payload) + len(coll.encode("utf-8")) + len(doc_id.encode("utf-8")) + 64


def _chunk_firestore_ops(
    ops: List[Tuple[str, str, Dict[str, Any], bool]],
    *,
    max_ops: int = FIRESTORE_BATCH_MAX_OPS,
    max_bytes: int = FIRESTORE_BATCH_MAX_BYTES,
) -> List[Tuple[List[Tuple[str, str, Dict[str, Any], bool]], int]]:
    """
    Split Firestore write ops into batches bounded by BOTH operation count (`<= max_ops`)
    and estimated serialized UTF-8 byte size (`<= max_bytes`).
    """
    if not ops:
        return []
    safe_max_ops = max(1, int(max_ops))
    safe_max_bytes = max(1, int(max_bytes))
    chunks: List[Tuple[List[Tuple[str, str, Dict[str, Any], bool]], int]] = []
    cur_chunk: List[Tuple[str, str, Dict[str, Any], bool]] = []
    cur_bytes = 0

    for op in ops:
        coll, doc_id, data, _merge = op
        op_bytes = _estimate_firestore_op_bytes(coll, doc_id, data)
        if op_bytes >= FIRESTORE_SINGLE_DOC_WARN_BYTES:
            logger.warning(
                "Large single Firestore op %s/%s: est_bytes=%d (approaching 1 MiB doc cap)",
                coll, doc_id, op_bytes,
            )
        if cur_chunk and (len(cur_chunk) >= safe_max_ops or (cur_bytes + op_bytes) > safe_max_bytes):
            chunks.append((cur_chunk, cur_bytes))
            cur_chunk = []
            cur_bytes = 0
        cur_chunk.append(op)
        cur_bytes += op_bytes

    if cur_chunk:
        chunks.append((cur_chunk, cur_bytes))
    return chunks


def _commit_firestore_batches(
    store: FirestoreStore,
    ops: List[Tuple[str, str, Dict[str, Any], bool]],
    *,
    max_ops: int = FIRESTORE_BATCH_MAX_OPS,
    max_bytes: int = FIRESTORE_BATCH_MAX_BYTES,
) -> int:
    """Commit Firestore writes in count-bounded and byte-bounded batches with progress logging."""
    if store.dry_run or not ops:
        return 0
    db = getattr(store, "db", None)
    if db is None:
        for coll, doc_id, data, merge in ops:
            store.set_doc(coll, doc_id, data, merge=merge)
        return len(ops)

    chunks = _chunk_firestore_ops(ops, max_ops=max_ops, max_bytes=max_bytes)
    total_chunks = len(chunks)
    written = 0
    for idx, (chunk, est_bytes) in enumerate(chunks, start=1):
        batch = db.batch()
        for coll, doc_id, data, merge in chunk:
            ref = db.collection(coll).document(doc_id)
            batch.set(ref, data, merge=merge)
        batch.commit()
        written += len(chunk)
        logger.info(
            "Committed Firestore batch %d/%d | ops=%d | est_bytes=%d | cumulative_committed=%d",
            idx, total_chunks, len(chunk), est_bytes, written,
        )
    return written


def _load_checkpoint(path: Path) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Could not load backfill checkpoint %s (starting fresh): %s", path, exc)
    return {
        "ra_forms": {},
        "nsw_stewards": {},
        "yt_channel_videos": [],
        "yt_video_sentiments": {},
        "podcast_episodes": [],
        "podcast_sentiments": {},
    }


def _save_checkpoint(path: Path, ckpt: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(ckpt, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed saving checkpoint to %s: %s", path, exc)


def _load_collection_bundle(
    snapshot_json: Optional[str],
    read_store: Optional[FirestoreStore],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    if snapshot_json and Path(snapshot_json).exists():
        snap = json.loads(Path(snapshot_json).read_text(encoding="utf-8"))
        return (
            list(snap.get("meetings") or []),
            list(snap.get("races") or []),
            list(snap.get("settlements") or []),
        )
    assert read_store is not None
    return (
        read_store.list_collection("meetings", limit=2000),
        read_store.list_collection("races", limit=5000),
        read_store.list_collection("settlements", limit=5000),
    )


def harvest_ra_cache(
    start_date: str = "2026-11-25",
    end_date: str = "2026-12-20",
    ra_cache_dir: str = "scratch/ra_cache",
    delay_seconds: float = 4.0,
    max_meetings: int = 25,
    snapshot_json: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Polite, strictly single-threaded local Racing Australia Form.aspx harvester (`max_workers=1`).
    - Saves each meeting to `<ra_cache_dir>/<date>_<slug>.json`.
    - Skips any meeting already cached with `http_ok == True`.
    - Immediately aborts on any anti-bot / 'Are you human?' challenge without retrying.
    """
    cache_dir = Path(ra_cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    read_store = None if (snapshot_json and Path(snapshot_json).exists()) else FirestoreStore(dry_run=False)
    all_meetings, all_races, _ = _load_collection_bundle(snapshot_json, read_store)

    meetings_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for m in all_meetings:
        if isinstance(m, dict):
            d, slug = str(m.get("date") or ""), str(m.get("meeting_slug") or "")
            if start_date <= d <= end_date and slug and str(m.get("status") or "").lower() != "abandoned":
                meetings_by_key[(d, slug)] = m

    races_by_meeting: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in all_races:
        if isinstance(r, dict):
            d, slug = str(r.get("date") or ""), str(r.get("meeting_slug") or "")
            if start_date <= d <= end_date and slug and str(r.get("status") or "").lower() != "abandoned":
                races_by_meeting[(d, slug)].append(r)

    active_keys = sorted(set(meetings_by_key.keys()) | set(races_by_meeting.keys()))
    already_cached: List[str] = []
    pending: List[Tuple[str, str]] = []
    for mk in active_keys:
        ckey = f"{mk[0]}_{mk[1]}"
        f = cache_dir / f"{ckey}.json"
        if f.exists():
            try:
                obj = json.loads(f.read_text(encoding="utf-8"))
                if obj.get("http_ok"):
                    already_cached.append(ckey)
                    continue
            except (OSError, ValueError, TypeError) as exc:
                logger.debug("Ignoring unreadable RA cache %s: %s", f, exc)
        pending.append(mk)

    logger.info(
        "RA_HARVEST_START | total=%d | already_cached=%d | pending=%d | batch_limit=%d | delay=%.1fs",
        len(active_keys), len(already_cached), len(pending), max_meetings, delay_seconds,
    )
    if not pending:
        return {
            "total": len(active_keys),
            "cached": len(already_cached),
            "fetched_this_run": 0,
            "challenge_blocked": False,
            "remaining": [],
        }

    # Load cached calendar keys if saved locally so we don't re-hit Calendar_Results.aspx on every batch!
    cal_file = cache_dir / "_calendar_keys.json"
    cal_cache: Dict[str, List[str]] = {}
    if cal_file.exists():
        try:
            cal_cache = json.loads(cal_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Could not load cached RA calendar keys %s: %s", cal_file, exc)
            cal_cache = {}

    http_ra = PoliteHttpClient(min_delay_seconds=max(3.0, float(delay_seconds)))
    ra_src = RacingAustraliaFormSource(http_ra)
    for st, ks in cal_cache.items():
        if ks:
            ra_src._calendar_cache[st] = list(ks)

    batch = pending[: max(1, int(max_meetings))]
    states_needed = sorted(
        {
            str((meetings_by_key.get(mk) or {}).get("state") or (races_by_meeting.get(mk) or [{}])[0].get("state") or "").upper()
            for mk in batch
        }
        - {""}
    )
    for st in states_needed:
        if st not in ra_src._calendar_cache:
            ks = ra_src.get_state_calendar_keys(st, include_upcoming=False)
            if ks:
                cal_cache[st] = ks
                cal_file.write_text(json.dumps(cal_cache, indent=2), encoding="utf-8")

    fetched_ok = 0
    failed_this_run: List[str] = []
    challenge_blocked = False

    for mk in batch:
        if ra_src.challenge_hit:
            challenge_blocked = True
            break
        d, slug = mk
        ckey = f"{d}_{slug}"
        m_doc = meetings_by_key.get(mk) or {}
        m_races = races_by_meeting.get(mk) or []
        st = str(m_doc.get("state") or (m_races[0].get("state") if m_races else "") or "").upper()
        m_name = str(m_doc.get("display_name") or m_doc.get("name") or (m_races[0].get("meeting_name") if m_races else slug))
        aliases = list((m_doc.get("track_meta") or {}).get("aliases") or [])
        if m_doc.get("name") and m_doc.get("name") not in aliases:
            aliases.append(str(m_doc["name"]))

        parsed = ra_src.fetch_meeting_form(date_str=d, state=st, meeting_name=m_name, aliases=aliases)
        if parsed.get("challenge_blocked") or ra_src.challenge_hit:
            challenge_blocked = True
            logger.warning("RA_HARVEST_HALTED | anti-bot challenge encountered on %s — stopping immediately.", ckey)
            break

        if parsed.get("http_ok"):
            ser = {
                "http_ok": True,
                "key": parsed.get("key"),
                "race_count": parsed.get("race_count", 0),
                "runner_count": parsed.get("runner_count", 0),
                "by_race_and_name": {f"{k[0]}|{k[1]}": v for k, v in (parsed.get("by_race_and_name") or {}).items()},
                "by_name": parsed.get("by_name") or {},
            }
            (cache_dir / f"{ckey}.json").write_text(json.dumps(ser), encoding="utf-8")
            fetched_ok += 1
        else:
            failed_this_run.append(ckey)

    remaining: List[str] = []
    for mk in active_keys:
        ckey = f"{mk[0]}_{mk[1]}"
        f = cache_dir / f"{ckey}.json"
        ok = False
        if f.exists():
            try:
                ok = bool(json.loads(f.read_text(encoding="utf-8")).get("http_ok"))
            except (OSError, ValueError, TypeError) as exc:
                logger.debug("Unreadable RA cache %s during summary: %s", f, exc)
                ok = False
        if not ok:
            remaining.append(ckey)

    cached_now = len(active_keys) - len(remaining)
    logger.info(
        "RA_HARVEST_DONE | cached=%d/%d | fetched_this_run=%d | failed=%d | challenge_blocked=%s | remaining=%d",
        cached_now, len(active_keys), fetched_ok, len(failed_this_run), challenge_blocked, len(remaining),
    )
    return {
        "total": len(active_keys),
        "cached": cached_now,
        "fetched_this_run": fetched_ok,
        "failed_this_run": failed_this_run,
        "challenge_blocked": challenge_blocked,
        "remaining": remaining,
    }


def run_backfill_factors(
    start_date: str = "2026-11-25",
    end_date: str = "2026-12-20",
    dry_run: bool = True,
    max_workers: int = 4,
    max_gemini_videos: int = 25,
    use_local_captions: bool = False,
    checkpoint_path: str = "backfill_factors_checkpoint.json",
    report_path: str = "backfill_factors_report.json",
    ra_cache_dir: Optional[str] = None,
    nsw_cache_dir: Optional[str] = None,
    snapshot_json: Optional[str] = None,
    clear_empty_yt_cache: bool = False,
    refresh_yt_list: bool = False,
    enable_podcasts: bool = True,
    max_podcast_episodes: int = 35,
    podcast_cache_dir: Optional[str] = None,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    # Read-only Firestore store when dry_run=True! We still read live Firestore docs, just never write.
    use_snap = bool(snapshot_json and Path(snapshot_json).exists())
    read_store = None if use_snap else FirestoreStore(dry_run=False)
    write_store = FirestoreStore(dry_run=dry_run)

    ckpt_file = Path(checkpoint_path)
    ckpt = _load_checkpoint(ckpt_file)

    all_meetings, all_races, all_settlements = _load_collection_bundle(snapshot_json, read_store)

    meeting_state_map: Dict[Tuple[str, str], str] = {
        (str(m.get("date") or ""), str(m.get("meeting_slug") or "")): str(m.get("state") or "").upper()
        for m in all_meetings
        if isinstance(m, dict)
    }

    before_snap = compute_full_ledger_snapshot(all_settlements, meeting_state_map)

    # Index meetings, races, settlements within [start_date, end_date]
    meetings_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for m in all_meetings:
        if not isinstance(m, dict):
            continue
        d = str(m.get("date") or "")
        slug = str(m.get("meeting_slug") or "")
        if start_date <= d <= end_date and slug:
            if str(m.get("status") or "").lower() != "abandoned":
                meetings_by_key[(d, slug)] = m

    races_by_meeting: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in all_races:
        if not isinstance(r, dict):
            continue
        d = str(r.get("date") or "")
        slug = str(r.get("meeting_slug") or "")
        if start_date <= d <= end_date and slug:
            if str(r.get("status") or "").lower() != "abandoned":
                races_by_meeting[(d, slug)].append(r)

    settlement_by_id: Dict[str, Dict[str, Any]] = {
        str(s.get("settlement_id") or s.get("_doc_id") or ""): copy.deepcopy(s)
        for s in all_settlements
        if isinstance(s, dict)
    }
    quaddie_by_meeting: Dict[Tuple[str, str], Dict[str, Any]] = {
        (str(s.get("date") or ""), str(s.get("meeting_slug") or "")): s
        for s in all_settlements
        if isinstance(s, dict) and s.get("kind") == "quaddie"
    }

    active_meeting_keys = sorted(set(meetings_by_key.keys()) | set(races_by_meeting.keys()))
    logger.info("Loaded %d unique non-abandoned meetings in %s..%s", len(active_meeting_keys), start_date, end_date)

    # =========================================================================
    # PHASE 1: Racing Australia Form.aspx (#10 days_since_run & #8 recent_trials)
    # =========================================================================
    http_ra = PoliteHttpClient(min_delay_seconds=3.0)
    ra_src = RacingAustraliaFormSource(http_ra)

    ra_forms: Dict[str, Dict[str, Any]] = ckpt.setdefault("ra_forms", {})
    if ra_cache_dir and Path(ra_cache_dir).exists():
        for mk in active_meeting_keys:
            ckey = f"{mk[0]}_{mk[1]}"
            f = Path(ra_cache_dir) / f"{ckey}.json"
            if f.exists():
                try:
                    obj = json.loads(f.read_text(encoding="utf-8"))
                    if obj.get("http_ok"):
                        ra_forms[ckey] = obj
                except (OSError, ValueError, TypeError) as exc:
                    logger.debug("Skipping corrupted RA cache %s: %s", f, exc)

    # Pre-warm Calendar_Results.aspx keys ONLY for states with uncached meetings
    uncached_ra_keys = [mk for mk in active_meeting_keys if not (ra_forms.get(f"{mk[0]}_{mk[1]}") or {}).get("http_ok")]
    states_present = sorted({meeting_state_map.get(mk) or str((races_by_meeting.get(mk) or [{}])[0].get("state") or "").upper() for mk in uncached_ra_keys} - {""})
    for st in states_present:
        ra_src.get_state_calendar_keys(st, include_upcoming=False)

    ra_lock = threading.Lock()
    ra_ok = 0
    ra_fail = 0
    ra_http_calls = 0
    ra_failed_keys: List[str] = []

    def _fetch_one_ra(mk: Tuple[str, str]) -> Tuple[str, Dict[str, Any], bool]:
        d, slug = mk
        ckey = f"{d}_{slug}"
        if ckey in ra_forms and ra_forms[ckey].get("http_ok"):
            return ckey, ra_forms[ckey], False
        m_doc = meetings_by_key.get(mk) or {}
        m_races = races_by_meeting.get(mk) or []
        st = (m_doc.get("state") or (m_races[0].get("state") if m_races else "") or "").upper()
        m_name = str(m_doc.get("display_name") or m_doc.get("name") or (m_races[0].get("meeting_name") if m_races else slug))
        aliases = list((m_doc.get("track_meta") or {}).get("aliases") or [])
        if m_doc.get("name") and m_doc.get("name") not in aliases:
            aliases.append(str(m_doc["name"]))
        # Serialize per-host polite calls gently
        parsed = ra_src.fetch_meeting_form(date_str=d, state=st, meeting_name=m_name, aliases=aliases)
        # Convert tuple keys to JSON-serializable strings for checkpointing
        ser = {
            "http_ok": bool(parsed.get("http_ok")),
            "key": parsed.get("key"),
            "race_count": parsed.get("race_count", 0),
            "runner_count": parsed.get("runner_count", 0),
            "by_race_and_name": {f"{k[0]}|{k[1]}": v for k, v in (parsed.get("by_race_and_name") or {}).items()},
            "by_name": parsed.get("by_name") or {},
        }
        return ckey, ser, True

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 6))) as pool:
        futs = {pool.submit(_fetch_one_ra, mk): mk for mk in active_meeting_keys}
        for fut in as_completed(futs):
            ckey, ser, did_http = fut.result()
            with ra_lock:
                if did_http:
                    ra_http_calls += 1
                ra_forms[ckey] = ser
                if ser.get("http_ok"):
                    ra_ok += 1
                else:
                    ra_fail += 1
                    ra_failed_keys.append(ckey)

    _save_checkpoint(ckpt_file, ckpt)
    logger.info(
        "PHASE1_RA_COMPLETE | ok=%d/%d (%.1f%%) | http_calls=%d | failed=%s",
        ra_ok, len(active_meeting_keys), ra_ok / max(1, len(active_meeting_keys)) * 100.0, ra_http_calls, ra_failed_keys[:10],
    )

    # =========================================================================
    # PHASE 2: Recent <= 14d NSW PreStewardsComments.aspx (#21 stewards_comments)
    # =========================================================================
    http_nsw = PoliteHttpClient(min_delay_seconds=0.5)
    nsw_src = NswFreeFieldsSource(http_nsw)
    nsw_cutoff_date = (datetime.strptime(end_date[:10], "%Y-%m-%d").date() - timedelta(days=14)).strftime("%Y-%m-%d")
    nsw_stewards_cache: Dict[str, Dict[str, Any]] = ckpt.setdefault("nsw_stewards", {})
    nsw_cache_supplied = bool(nsw_cache_dir and Path(nsw_cache_dir).exists())
    if nsw_cache_supplied:
        for jf in sorted(Path(nsw_cache_dir).glob("*.json")):
            try:
                obj = json.loads(jf.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and obj.get("checked"):
                    nsw_stewards_cache[jf.stem] = obj
            except (OSError, ValueError, TypeError) as exc:
                logger.debug("Skipping corrupted NSW stewards cache %s: %s", jf, exc)
    nsw_checked_meetings = 0
    nsw_horses_matched = 0
    nsw_http_calls = 0

    for mk in active_meeting_keys:
        d, slug = mk
        st = (meeting_state_map.get(mk) or "").upper()
        if st != "NSW":
            continue
        ckey = f"{d}_{slug}"
        if ckey not in nsw_stewards_cache:
            # Whenever --nsw-cache-dir is supplied, NEVER make live Racing NSW HTTP calls for uncached meetings
            if nsw_cache_supplied or d < nsw_cutoff_date:
                continue
            m_doc = meetings_by_key.get(mk) or {}
            m_name = str(m_doc.get("display_name") or m_doc.get("name") or slug)
            aliases = list((m_doc.get("track_meta") or {}).get("aliases") or [])
            checked, parsed = nsw_src.fetch_meeting_pre_stewards(date_str=d, meeting_name=m_name, state="NSW", aliases=aliases)
            nsw_http_calls += 1
            nsw_stewards_cache[ckey] = {"checked": checked, "horses": parsed}
        if nsw_stewards_cache[ckey].get("checked"):
            nsw_checked_meetings += 1
            nsw_horses_matched += len(nsw_stewards_cache[ckey].get("horses") or {})

    _save_checkpoint(ckpt_file, ckpt)
    logger.info(
        "PHASE2_NSW_STEWARDS_COMPLETE | checked=%d NSW meetings | http_calls=%d | horses_with_incidents=%d",
        nsw_checked_meetings, nsw_http_calls, nsw_horses_matched,
    )

    # =========================================================================
    # PHASE 3: YouTube Multi-Meeting Previews (#23 youtube_transcripts)
    # =========================================================================
    http_yt = PoliteHttpClient(min_delay_seconds=0.4)
    yt_disc = YouTubeFeedDiscovery(http_yt)
    gemini = GeminiBatchAnalyzer()

    # Single playlistItems.list + videos.list sweep across active allowlisted channels spanning start_date-3d..end_date
    anchor_end = datetime.strptime(end_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(hours=12)
    span_hours = max(72.0, ((anchor_end - datetime.strptime(start_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)).total_seconds() / 3600.0) + 72.0)

    yt_videos: List[Dict[str, Any]] = [] if refresh_yt_list else (ckpt.get("yt_channel_videos") or [])
    if not yt_videos:
        yt_videos = yt_disc.fetch_recent_channel_videos(
            now_utc=anchor_end,
            lookback_hours=span_hours,
            upper_bound_utc=anchor_end,
            historical=True,
        )
        ckpt["yt_channel_videos"] = yt_videos
        _save_checkpoint(ckpt_file, ckpt)
    yt_api_units = yt_disc.api_units_used

    # Match eligible pre-cutoff, date-compatible videos per meeting (skipping WA/TAS/ACT provincial with no venue match)
    meeting_matched_vids: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    video_to_meetings: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    video_by_id: Dict[str, Dict[str, Any]] = {}
    newly_matched_log: List[Dict[str, Any]] = []

    for mk in active_meeting_keys:
        d, slug = mk
        m_doc = meetings_by_key.get(mk) or {}
        m_races = races_by_meeting.get(mk) or []
        if not m_races:
            continue
        st = (m_doc.get("state") or m_races[0].get("state") or "").upper()
        tier = str(m_doc.get("tier") or m_races[0].get("tier") or "Provincial")
        m_name = str(m_doc.get("display_name") or m_doc.get("name") or m_races[0].get("meeting_name") or slug)
        aliases = list((m_doc.get("track_meta") or {}).get("aliases") or [])
        if m_doc.get("name") and m_doc.get("name") not in aliases:
            aliases.append(str(m_doc["name"]))

        # Guardrail: skip WA/TAS/ACT provincial meetings for #23 unless venue-specific video exists
        cutoff_utc = _compute_meeting_cutoff_utc(d, m_races)
        lower_utc = cutoff_utc - timedelta(hours=72.0)
        window_vids = []
        for v in yt_videos:
            pub_dt = _parse_iso_utc(v.get("published_at"))
            if pub_dt is None or pub_dt >= cutoff_utc or pub_dt < lower_utc:
                continue
            window_vids.append(v)

        eff_tier = tier
        if st in ("WA", "TAS", "ACT") and tier.lower() == "provincial":
            eff_tier = "Provincial-NoGeneral"  # venue-name match only, no generic national fallback

        matched = match_videos_to_meeting(
            window_vids,
            meeting_name=m_name,
            aliases=aliases,
            max_videos=3,
            target_date_str=d,
            state=st,
            tier=eff_tier,
        )
        if matched:
            meeting_matched_vids[mk] = matched
            for v in matched:
                vid = v["video_id"]
                video_by_id[vid] = v
                video_to_meetings[vid].append(mk)

    # Check pre_race_intel cache + extract once per unique video (capped by max_gemini_videos)
    yt_video_sentiments: Dict[str, Dict[str, Dict[str, Any]]] = ckpt.setdefault("yt_video_sentiments", {})
    if clear_empty_yt_cache:
        empty_keys = [k for k, v in list(yt_video_sentiments.items()) if not v]
        for k in empty_keys:
            yt_video_sentiments.pop(k, None)
        if empty_keys:
            logger.info("Cleared %d empty/failed YouTube sentiment entries from checkpoint (preserving %d succeeded videos).", len(empty_keys), len(yt_video_sentiments))
            _save_checkpoint(ckpt_file, ckpt)
    gemini_calls = 0
    gemini_video_seconds = 0
    est_gemini_tokens = 0
    caption_calls = 0

    # Preload any already-archived pre_race_intel sentiments by meeting so we don't re-call Gemini
    existing_intel_by_meeting: Dict[Tuple[str, str], Dict[str, Dict[str, Any]]] = {}
    existing_extracted_vids: Set[str] = set()
    for mk in meeting_matched_vids:
        d, slug = mk
        cutoff_utc = _compute_meeting_cutoff_utc(d, races_by_meeting.get(mk) or [])
        sents, ext_ids = load_archived_youtube_sentiments(read_store, d, slug, cutoff_utc=cutoff_utc)
        if sents:
            existing_intel_by_meeting[mk] = sents
        existing_extracted_vids.update(ext_ids)

    # Prioritize newly missed videos: v1.1 (>= 2026-12-06) first, then multi-meeting flagship coverage, newest first
    unique_vids_sorted = sorted(
        video_to_meetings.keys(),
        key=lambda vid: (
            vid not in existing_extracted_vids,
            any(d >= "2026-12-06" for d, _ in video_to_meetings[vid]),
            len(video_to_meetings[vid]),
            str(video_by_id[vid].get("published_at") or ""),
        ),
        reverse=True,
    )

    for vid in unique_vids_sorted:
        v = video_by_id[vid]
        mkeys = video_to_meetings[vid]
        log_entry: Dict[str, Any] = {
            "video_id": vid,
            "channel": v.get("channel"),
            "title": v.get("title"),
            "published_at": v.get("published_at"),
            "duration_sec": v.get("duration_seconds"),
            "already_in_intel": vid in existing_extracted_vids,
            "gemini_processed": False,
            "extracted_runners": 0,
            "meetings": [f"{d} {slug}" for d, slug in mkeys],
        }
        newly_matched_log.append(log_entry)
        if vid in yt_video_sentiments or vid in existing_extracted_vids:
            if vid in yt_video_sentiments:
                log_entry["extracted_runners"] = len(yt_video_sentiments[vid])
            continue

        # Collect runner names strictly from the meetings matched to this video
        union_runners: List[str] = []
        seen_rn = set()
        for mk in mkeys:
            for r in races_by_meeting.get(mk) or []:
                for sr in r.get("scored_runners") or []:
                    if sr.get("is_scratched"):
                        continue
                    nm = str(sr.get("name") or "").strip()
                    if nm and nm.lower() not in seen_rn:
                        seen_rn.add(nm.lower())
                        union_runners.append(nm)

        if not union_runners:
            yt_video_sentiments[vid] = {}
            continue

        extracted: Dict[str, Dict[str, Any]] = {}
        succeeded_extract = False
        if use_local_captions:
            cap = fetch_local_video_captions(vid)
            if cap:
                caption_calls += 1
                succeeded_extract = True
                cap_low = cap.lower()
                for nm in union_runners:
                    if len(nm) >= 4 and nm.lower() in cap_low:
                        idx = cap_low.find(nm.lower())
                        snip = cap[max(0, idx - 60) : idx + 140].strip()
                        extracted[normalize_horse_name(nm)] = {
                            "name": nm,
                            "score": 6.4,
                            "note": snip[:130],
                            "channel": v.get("channel") or "YouTube",
                            "video_id": vid,
                        }

        if not extracted and gemini.is_configured and gemini_calls < max_gemini_videos:
            m_label = ", ".join(sorted({str((meetings_by_key.get(mk) or {}).get("display_name") or mk[1]) for mk in mkeys}))
            try:
                sents, ext_ids = gemini.extract_youtube_runner_sentiments(
                    meeting_name=m_label,
                    video_records=[v],
                    runner_names=union_runners,
                    already_extracted_ids=[],
                )
                if ext_ids:
                    extracted = sents or {}
                    succeeded_extract = True
                    dur_s = int(v.get("duration_seconds") or 600)
                    gemini_calls += 1
                    gemini_video_seconds += dur_s
                    tok_per_s = 58 if dur_s > 1800 else 85
                    est_gemini_tokens += dur_s * tok_per_s + len(union_runners) * 4
                    log_entry["gemini_processed"] = True
                    log_entry["extracted_runners"] = len(extracted)
            except Exception as exc:
                logger.warning("Gemini YouTube extraction failed for %s (%s): %s", vid, v.get("title"), exc)

        if succeeded_extract:
            yt_video_sentiments[vid] = extracted
            _save_checkpoint(ckpt_file, ckpt)

    logger.info(
        "PHASE3_YOUTUBE_COMPLETE | api_units=%d | matched_videos=%d | gemini_calls=%d | est_video_min=%.1f | est_tokens=%d",
        yt_api_units,
        len(unique_vids_sorted),
        gemini_calls,
        gemini_video_seconds / 60.0,
        est_gemini_tokens,
    )

    # =========================================================================
    # PHASE 3B: Podcast RSS Previews (folded into #23 youtube_transcripts)
    # =========================================================================
    podcast_sentiments: Dict[str, Dict[str, Dict[str, Any]]] = ckpt.setdefault("podcast_sentiments", {})
    if clear_empty_yt_cache:
        empty_pkeys = [k for k, v in list(podcast_sentiments.items()) if not v]
        for k in empty_pkeys:
            podcast_sentiments.pop(k, None)

    meeting_matched_podcasts: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    podcast_matched_log: List[Dict[str, Any]] = []
    pod_transcript_calls = 0
    pod_audio_calls = 0
    pod_audio_seconds = 0
    pod_est_tokens = 0
    pod_yt_dups_dropped = 0

    if enable_podcasts:
        pod_disc = PodcastFeedDiscovery()
        pod_start = datetime.strptime(start_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc) - timedelta(days=3)
        pod_end = datetime.strptime(end_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(hours=24)
        pod_eps: List[Dict[str, Any]] = [] if refresh_yt_list else (ckpt.get("podcast_episodes") or [])
        if not pod_eps:
            pod_eps, _ = pod_disc.fetch_recent_episodes(start_utc=pod_start, end_utc=pod_end)
            ckpt["podcast_episodes"] = pod_eps
            _save_checkpoint(ckpt_file, ckpt)

        # Build set of already-present YouTube videos (cached in pre_race_intel OR succeeded in checkpoint) for twin dedup
        yt_present_for_dedup: List[Dict[str, Any]] = [
            video_by_id[vid]
            for vid in video_by_id
            if vid in existing_extracted_vids or bool(yt_video_sentiments.get(vid))
        ]
        for ep in pod_eps:
            if is_duplicate_of_youtube(ep, yt_present_for_dedup):
                pod_yt_dups_dropped += 1

        pod_to_meetings: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
        pod_by_key: Dict[str, Dict[str, Any]] = {}
        for mk in active_meeting_keys:
            d, slug = mk
            m_doc = meetings_by_key.get(mk) or {}
            m_races = races_by_meeting.get(mk) or []
            if not m_races:
                continue
            st = (m_doc.get("state") or m_races[0].get("state") or "").upper()
            tier = str(m_doc.get("tier") or m_races[0].get("tier") or "Provincial")
            m_name = str(m_doc.get("display_name") or m_doc.get("name") or m_races[0].get("meeting_name") or slug)
            aliases = list((m_doc.get("track_meta") or {}).get("aliases") or [])
            if m_doc.get("name") and m_doc.get("name") not in aliases:
                aliases.append(str(m_doc["name"]))
            cutoff_utc = _compute_meeting_cutoff_utc(d, m_races)
            matched_eps = match_podcasts_to_meeting(
                pod_eps,
                meeting_name=m_name,
                cutoff_utc=cutoff_utc,
                aliases=aliases,
                max_episodes=3,
                target_date_str=d,
                state=st,
                tier=tier,
                existing_youtube_videos=yt_present_for_dedup,
            )
            if matched_eps:
                meeting_matched_podcasts[mk] = matched_eps
                for ep in matched_eps:
                    pck = ep["cache_key"]
                    pod_by_key[pck] = ep
                    pod_to_meetings[pck].append(mk)

        # Prioritize <podcast:transcript> episodes FIRST (fast text), then v1.1 (>=2026-12-06) MP3 shows, newest first
        unique_pods_sorted = sorted(
            pod_to_meetings.keys(),
            key=lambda pk: (
                bool(pod_by_key[pk].get("has_transcript")),
                any(d >= "2026-12-06" for d, _ in pod_to_meetings[pk]),
                len(pod_to_meetings[pk]),
                str(pod_by_key[pk].get("published_at") or ""),
            ),
            reverse=True,
        )
        pod_processed = 0
        for pck in unique_pods_sorted:
            ep = pod_by_key[pck]
            mkeys = pod_to_meetings[pck]
            plog: Dict[str, Any] = {
                "cache_key": pck,
                "feed_slug": ep.get("feed_slug"),
                "channel": ep.get("channel"),
                "title": ep.get("title"),
                "published_at": ep.get("published_at"),
                "duration_sec": ep.get("duration_seconds"),
                "has_transcript": bool(ep.get("has_transcript")),
                "already_cached": pck in podcast_sentiments or pck in existing_extracted_vids,
                "gemini_processed": False,
                "extracted_runners": len(podcast_sentiments.get(pck) or {}),
                "meetings": [f"{d} {slug}" for d, slug in mkeys],
            }
            podcast_matched_log.append(plog)
            if pck in podcast_sentiments or pck in existing_extracted_vids:
                continue
            if not gemini.is_configured or pod_processed >= max_podcast_episodes:
                continue

            union_runners_p: List[str] = []
            seen_prn = set()
            for mk in mkeys:
                for r in races_by_meeting.get(mk) or []:
                    for sr in r.get("scored_runners") or []:
                        if sr.get("is_scratched"):
                            continue
                        nm = str(sr.get("name") or "").strip()
                        if nm and nm.lower() not in seen_prn:
                            seen_prn.add(nm.lower())
                            union_runners_p.append(nm)
            if not union_runners_p:
                continue

            m_label = ", ".join(sorted({str((meetings_by_key.get(mk) or {}).get("display_name") or mk[1]) for mk in mkeys}))
            try:
                psents, pkeys, pstats = gemini.extract_podcast_runner_sentiments(
                    meeting_name=m_label,
                    episode_records=[ep],
                    runner_names=union_runners_p,
                    already_extracted_keys=[],
                    max_episodes=1,
                    audio_cache_dir=podcast_cache_dir,
                )
                if pkeys:
                    podcast_sentiments[pck] = psents or {}
                    _save_checkpoint(ckpt_file, ckpt)
                    pod_processed += 1
                    pod_transcript_calls += int(pstats.get("transcript_calls") or 0)
                    pod_audio_calls += int(pstats.get("audio_calls") or 0)
                    pod_audio_seconds += int(pstats.get("audio_seconds") or 0)
                    pod_est_tokens += int(pstats.get("est_tokens") or 0)
                    plog["gemini_processed"] = True
                    plog["extracted_runners"] = len(psents or {})
            except Exception as exc:
                logger.warning("Podcast extraction failed for %s (%s): %s", pck, ep.get("title"), exc)

        logger.info(
            "PHASE3B_PODCAST_COMPLETE | matched_eps=%d | yt_dups_dropped=%d | transcript_calls=%d | audio_calls=%d | audio_min=%.1f | est_tokens=%d",
            len(unique_pods_sorted),
            pod_yt_dups_dropped,
            pod_transcript_calls,
            pod_audio_calls,
            pod_audio_seconds / 60.0,
            pod_est_tokens,
        )

    # =========================================================================
    # PHASE 4: Dual-Model Conditional Recalculation & Dry-Run Diff Simulation
    # =========================================================================
    bsp_cache: Dict[str, Dict[str, Dict[str, Any]]] = {}

    matched_runners_total = 0
    debutants_total = 0
    unmatched_runners_total = 0

    races_score_changed = 0
    races_top1_changed = 0
    races_other_bet_changed = 0
    quaddies_changed = 0
    material_swings: List[Dict[str, Any]] = []
    new_h2h_flips: List[Dict[str, Any]] = []
    write_ops: List[Tuple[str, str, Dict[str, Any], bool]] = []

    projected_settlements_by_id = copy.deepcopy(settlement_by_id)

    for mk in active_meeting_keys:
        d, slug = mk
        m_doc = meetings_by_key.get(mk)
        m_races = sorted(races_by_meeting.get(mk) or [], key=lambda x: int(x.get("race_number") or 0))
        if not m_races:
            continue

        ckey = f"{d}_{slug}"
        ra_m = ra_forms.get(ckey) or {}
        ra_by_rn = ra_m.get("by_race_and_name") or {}
        ra_by_name = ra_m.get("by_name") or {}
        nsw_stew_horses = (nsw_stewards_cache.get(ckey) or {}).get("horses") or {}

        # Build meeting-scoped YouTube + Podcast RSS runner sentiments (folded into #23, strictly runners on THIS card!)
        meeting_yt_sentiments: Dict[str, Dict[str, Any]] = dict(existing_intel_by_meeting.get(mk) or {})
        for v in meeting_matched_vids.get(mk) or []:
            vid = v["video_id"]
            for norm_n, s_obj in (yt_video_sentiments.get(vid) or {}).items():
                if norm_n not in meeting_yt_sentiments:
                    meeting_yt_sentiments[norm_n] = s_obj
        for ep in meeting_matched_podcasts.get(mk) or []:
            pck = ep["cache_key"]
            for norm_n, s_obj in (podcast_sentiments.get(pck) or {}).items():
                if norm_n not in meeting_yt_sentiments:
                    meeting_yt_sentiments[norm_n] = s_obj
                else:
                    # Blend multiple independent audio/video sources smoothly when both discuss the same horse
                    prev = meeting_yt_sentiments[norm_n]
                    if str(prev.get("video_id") or "") != pck:
                        blended_sc = round(0.5 * float(prev.get("score", 5.0)) + 0.5 * float(s_obj.get("score", 5.0)), 2)
                        note_a = str(prev.get("note") or "")
                        note_b = str(s_obj.get("note") or "")
                        merged_note = note_a if note_b.lower() in note_a.lower() else f"{note_a} | {note_b}"[:220]
                        meeting_yt_sentiments[norm_n] = {**prev, "score": blended_sc, "note": merged_note}

        updated_m_races: List[Dict[str, Any]] = []
        shadow_m_races: List[Dict[str, Any]] = []
        any_m_score_changed = False

        for r in m_races:
            rid = str(r.get("race_id") or r.get("_doc_id") or "")
            rnum = int(r.get("race_number") or 0)
            existing_s = settlement_by_id.get(rid)
            scored_runners = r.get("scored_runners") or []
            factor_updates_by_runner: Dict[int, Dict[str, Dict[str, Any]]] = {}

            for sr in scored_runners:
                if not isinstance(sr, dict) or sr.get("is_scratched"):
                    continue
                rn = int(sr.get("runner_number") or 0)
                if rn <= 0:
                    continue
                raw_name = str(sr.get("name") or "")
                norm_ra = normalize_ra_horse_name(raw_name)
                norm_bh = normalize_horse_name(raw_name)
                aud_by_key = {str(a.get("key")): a for a in (sr.get("audit_23pt") or []) if isinstance(a, dict) and a.get("key")}
                r_updates: Dict[str, Dict[str, Any]] = {}

                # 1) Racing Australia #10 (days_since_run) & #8 (recent_trials)
                ra_rec = ra_by_rn.get(f"{rnum}|{norm_ra}") or ra_by_name.get(norm_ra)
                if ra_rec:
                    matched_runners_total += 1
                    if ra_rec.get("is_debutant"):
                        debutants_total += 1

                    # #10 days_since_run: populate from exact dated past run or trial recency
                    ds_aud = compute_days_since_run_audit(
                        days_since_run=ra_rec.get("days_since_last_run"),
                        days_since_trial=ra_rec.get("days_since_last_trial"),
                        last_twenty=str(sr.get("last_twenty_starts") or ""),
                    )
                    if ds_aud is not None:
                        old_ds = aud_by_key.get("days_since_run") or {}
                        if not old_ds.get("populated") or abs(float(old_ds.get("score", 5.0)) - float(ds_aud["score"])) > 1e-6:
                            r_updates["days_since_run"] = ds_aud

                    # #8 recent_trials: DO NOT downgrade already-populated NSW runner with richer existing trial data!
                    old_tr = aud_by_key.get("recent_trials") or {}
                    if not old_tr.get("populated") and ra_rec.get("trial_runs"):
                        tr_aud = compute_recent_trials_audit(ra_rec["trial_runs"], race_date=d)
                        if tr_aud is not None:
                            r_updates["recent_trials"] = tr_aud
                elif ra_m.get("http_ok"):
                    unmatched_runners_total += 1

                # 2) NSW <= 14d #21 stewards_comments
                old_st = aud_by_key.get("stewards_comments") or {}
                if not old_st.get("populated") and norm_bh in nsw_stew_horses:
                    st_notes = (nsw_stew_horses[norm_bh] or {}).get("stewards_notes") or []
                    st_aud = compute_stewards_comments_audit(st_notes)
                    if st_aud is not None:
                        r_updates["stewards_comments"] = st_aud

                # 3) YouTube #23 youtube_transcripts (only if not already populated!)
                old_yt = aud_by_key.get("youtube_transcripts") or {}
                if not old_yt.get("populated") and norm_bh in meeting_yt_sentiments:
                    yt_aud = compute_youtube_transcripts_audit(meeting_yt_sentiments[norm_bh])
                    if yt_aud is not None:
                        r_updates["youtube_transcripts"] = yt_aud

                if r_updates:
                    factor_updates_by_runner[rn] = r_updates

            if not factor_updates_by_runner:
                updated_m_races.append(r)
                shadow_m_races.append(r)
                continue

            res = apply_factor_updates_and_recalculate_race(
                r,
                existing_s,
                factor_updates_by_runner,
                bsp_lookup=bsp_cache.get(d) or {},
            )
            u_race = res["updated_race"]
            u_settle = res["updated_settlement"]
            sh_race = res.get("shadow_race") or u_race
            updated_m_races.append(u_race)
            shadow_m_races.append(sh_race)

            if res["score_changed"]:
                any_m_score_changed = True
                races_score_changed += 1
                if res["top1_changed"]:
                    races_top1_changed += 1
                elif res["bets_changed"] or res["ranking_changed"]:
                    races_other_bet_changed += 1

                if u_settle is not None:
                    projected_settlements_by_id[rid] = copy.deepcopy(u_settle)
                    # Check if a NEW v1.1 vs v1.0 Shadow #1 flip was triggered!
                    old_rc = bool(((existing_s or {}).get("shadow_v1_0") or {}).get("rank_changed"))
                    new_rc = bool((u_settle.get("shadow_v1_0") or {}).get("rank_changed"))
                    if new_rc and not old_rc:
                        new_h2h_flips.append(
                            {
                                "race": f"{d} {slug} R{rnum}",
                                "state": meeting_state_map.get(mk, ""),
                                "v11_top": (u_settle.get("win_all") or {}).get("runner_number"),
                                "v11_net": (u_settle.get("win_all") or {}).get("profit"),
                                "v10_top": (u_settle.get("shadow_v1_0") or {}).get("top_runner_number"),
                                "v10_net": ((u_settle.get("shadow_v1_0") or {}).get("win_all") or {}).get("profit"),
                            }
                        )

                for df in res["bet_diffs"]:
                    if abs(float(df.get("net_delta") or 0.0)) >= 10.0:
                        material_swings.append(
                            {
                                "race": f"{d} {slug} R{rnum}",
                                "state": meeting_state_map.get(mk, ""),
                                "version": "v1.1" if d >= "2026-12-06" else "v1.0",
                                **df,
                            }
                        )

                if not dry_run:
                    r_patch = {
                        "scored_runners": u_race.get("scored_runners"),
                        "win_selection": u_race.get("win_selection"),
                        "srm_combos": u_race.get("srm_combos"),
                        "exotics": u_race.get("exotics"),
                    }
                    if u_settle is not None:
                        r_patch["settlement"] = u_settle
                        write_ops.append(("settlements", rid, u_settle, False))
                    write_ops.append(("races", rid, r_patch, True))
            elif res["metadata_changed"] and u_settle is not None:
                projected_settlements_by_id[rid] = copy.deepcopy(u_settle)
                if not dry_run:
                    write_ops.append(
                        (
                            "settlements",
                            rid,
                            {
                                "top_runner_factor_populated": u_settle.get("top_runner_factor_populated"),
                                "top_runner_factor_scores": u_settle.get("top_runner_factor_scores"),
                            },
                            True,
                        )
                    )
                    write_ops.append(("races", rid, {"scored_runners": u_race.get("scored_runners"), "settlement": u_settle}, True))

        # Meeting-level Quaddie conditional recalculation for BOTH models
        if m_doc and any_m_score_changed:
            existing_q = quaddie_by_meeting.get(mk)
            q_res = recalculate_meeting_quaddie_if_needed(
                m_doc,
                updated_m_races,
                existing_q,
                shadow_meeting_races=shadow_m_races if d >= "2026-12-06" else None,
            )
            if q_res["changed"] and q_res["new_ticket"]:
                quaddies_changed += 1
                if q_res["new_quaddie_settlement"]:
                    q_sid = str(q_res["new_quaddie_settlement"]["settlement_id"])
                    projected_settlements_by_id[q_sid] = copy.deepcopy(q_res["new_quaddie_settlement"])
                    if not dry_run:
                        m_doc_id = str(m_doc.get("_doc_id") or f"{d}_{slug}")
                        write_ops.append(("meetings", m_doc_id, {"quaddie_ticket": q_res["new_ticket"]}, True))
                        write_ops.append(("settlements", q_sid, q_res["new_quaddie_settlement"], False))
                for df in q_res["diffs"]:
                    if abs(float(df.get("net_delta") or 0.0)) >= 10.0:
                        material_swings.append(
                            {
                                "race": f"{d} {slug} QUADDIE",
                                "state": meeting_state_map.get(mk, ""),
                                "version": "v1.1" if d >= "2026-12-06" else "v1.0",
                                **df,
                            }
                        )

    writes_committed = 0
    if not dry_run and write_ops:
        writes_committed = _commit_firestore_batches(write_store, write_ops)

    after_snap = compute_full_ledger_snapshot(list(projected_settlements_by_id.values()), meeting_state_map)
    elapsed_s = round(time.monotonic() - t0, 1)
    material_swings.sort(key=lambda x: abs(float(x.get("net_delta") or 0.0)), reverse=True)

    report = {
        "dry_run": dry_run,
        "firestore_writes": writes_committed,
        "planned_write_ops": len(write_ops),
        "runtime_seconds": elapsed_s,
        "date_range": f"{start_date}..{end_date}",
        "meetings_total": len(active_meeting_keys),
        "ra_http_ok": ra_ok,
        "ra_http_fail": ra_fail,
        "ra_http_calls": ra_http_calls,
        "ra_failed_meetings": ra_failed_keys,
        "runners_matched": matched_runners_total,
        "runners_debutants": debutants_total,
        "runners_unmatched": unmatched_runners_total,
        "nsw_stewards_meetings_checked": nsw_checked_meetings,
        "nsw_stewards_http_calls": nsw_http_calls,
        "nsw_stewards_horses_matched": nsw_horses_matched,
        "youtube_api_units_used": yt_api_units,
        "youtube_matched_videos": newly_matched_log,
        "gemini_video_calls": gemini_calls,
        "gemini_video_minutes": round(gemini_video_seconds / 60.0, 1),
        "gemini_est_tokens": est_gemini_tokens,
        "podcast_matched_episodes": podcast_matched_log,
        "podcast_yt_duplicates_dropped": pod_yt_dups_dropped,
        "podcast_transcript_calls": pod_transcript_calls,
        "podcast_audio_calls": pod_audio_calls,
        "podcast_audio_minutes": round(pod_audio_seconds / 60.0, 1),
        "podcast_est_tokens": pod_est_tokens,
        "caption_calls": caption_calls,
        "races_score_changed": races_score_changed,
        "races_top1_changed": races_top1_changed,
        "races_other_bet_changed": races_other_bet_changed,
        "quaddies_changed": quaddies_changed,
        "new_h2h_flips": new_h2h_flips,
        "top_material_swings": material_swings[:30],
        "before": before_snap,
        "after": after_snap,
    }

    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Print clean plain-text report (avoiding JSON braces so GitHub Actions secret masking never garbles numbers)
    logger.info("================ BACKFILL FACTORS V2 SUMMARY (dry_run=%s) ================", dry_run)
    logger.info(
        "STATS | runtime=%.1fs | firestore_writes=%d | ra_ok=%d/%d (%.1f%%) | matched=%d | debutants=%d | unmatched=%d",
        elapsed_s, writes_committed, ra_ok, len(active_meeting_keys),
        ra_ok / max(1, len(active_meeting_keys)) * 100.0,
        matched_runners_total, debutants_total, unmatched_runners_total,
    )
    logger.info(
        "YT_NSW | nsw_stew_meetings=%d (horses=%d) | yt_api_units=%d | yt_matched_vids=%d | gemini_calls=%d | est_min=%.1f | est_tokens=%d",
        nsw_checked_meetings, nsw_horses_matched, yt_api_units, len(newly_matched_log),
        gemini_calls, gemini_video_seconds / 60.0, est_gemini_tokens,
    )
    for mv in newly_matched_log:
        logger.info(
            "  YT_VIDEO | %s | %s | pub=%s | dur=%ss | cached=%s | %s | meetings=%s",
            mv["video_id"], mv["channel"], str(mv["published_at"])[:16], mv["duration_sec"],
            mv["already_in_intel"], str(mv["title"])[:85], ", ".join(mv["meetings"]),
        )
    logger.info(
        "CHANGES | races_score_changed=%d | top1_changed=%d | other_bet_or_rank_changed=%d | quaddies_changed=%d | new_h2h_flips=%d",
        races_score_changed, races_top1_changed, races_other_bet_changed, quaddies_changed, len(new_h2h_flips),
    )
    for ver in ("v1.0", "v1.1"):
        for fk in TARGET_FACTORS:
            b_cov = before_snap["coverage"][ver][fk]
            a_cov = after_snap["coverage"][ver][fk]
            logger.info("  COV %s %-20s | %s -> %s", ver, fk, b_cov["overall"], a_cov["overall"])
            st_line = " | ".join(f"{st}: {b_cov['by_state'].get(st,'0/0')} -> {a_cov['by_state'].get(st,'0/0')}" for st in sorted(a_cov["by_state"].keys()))
            logger.info("      STATES: %s", st_line)

    for scope_lbl, scope_k in (("v1.0 Global", "v10_global"), ("v1.1 Core", "v11_core"), ("v1.1 VIC", "v11_vic"), ("v1.1 VIC Shadow", "v11_vic_shadow")):
        for strat in ("win_all", "win_overlay", "exacta", "trifecta", "first4", "quaddie", "core_rollup"):
            bv = before_snap[scope_k][strat]
            av = after_snap[scope_k][strat]
            logger.info(
                "  METRIC %-15s %-11s | BEFORE %d bets %dW net=%+.2f pot=%+.2f%%  -->  AFTER %d bets %dW net=%+.2f pot=%+.2f%%",
                scope_lbl, strat, bv["bets"], bv["wins"], bv["net"], bv["pot_pct"],
                av["bets"], av["wins"], av["net"], av["pot_pct"],
            )
    for h_lbl, h_k in (("H2H All", "h2h_all"), ("H2H Core", "h2h_core")):
        bh = before_snap[h_k]
        ah = after_snap[h_k]
        logger.info(
            "  %s | flips: %d -> %d (%s) | v11_win=%dW %+.2f (%+.2f%%) vs v10_win=%dW %+.2f (%+.2f%%)",
            h_lbl, bh["rank_changed_count"], ah["rank_changed_count"], ", ".join(ah["rank_changed"]),
            ah["v11_win"]["wins"], ah["v11_win"]["net"], ah["v11_win"]["pot_pct"],
            ah["v10_win"]["wins"], ah["v10_win"]["net"], ah["v10_win"]["pot_pct"],
        )
    for fl in new_h2h_flips:
        logger.info("  NEW_H2H_FLIP | %s (%s) | v11=#%s (%+.2f) vs v10=#%s (%+.2f)", fl["race"], fl["state"], fl["v11_top"], fl["v11_net"] or 0.0, fl["v10_top"], fl["v10_net"] or 0.0)
    for sw in material_swings[:20]:
        logger.info("  SWING | %s (%s %s) [%s] delta=%+.2f | %s ==> %s", sw["race"], sw["version"], sw["state"], sw["bet_type"], sw["net_delta"], sw["before"], sw["after"])

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Cached historical backfill for #10, #8, NSW #21, and #23 with dual-model conditional recalculation.")
    parser.add_argument("--start-date", default=os.environ.get("START_DATE", "2026-11-25").strip() or "2026-11-25")
    parser.add_argument("--end-date", default=os.environ.get("END_DATE", "2026-12-20").strip() or "2026-12-20")
    parser.add_argument("--dry-run", action="store_true", help="Explicitly run in dry-run mode (default; 0 Firestore writes).")
    parser.add_argument("--apply", action="store_true", help="Commit batched Firestore writes (default is strictly --dry-run).")
    parser.add_argument("--harvest-ra-cache", action="store_true", help="Run polite single-threaded Racing Australia cache harvester only.")
    parser.add_argument("--ra-cache-dir", default=os.environ.get("RA_CACHE_DIR", "").strip() or None)
    parser.add_argument("--nsw-cache-dir", default=os.environ.get("NSW_CACHE_DIR", "").strip() or None)
    parser.add_argument("--snapshot-json", default=os.environ.get("SNAPSHOT_JSON", "").strip() or None)
    parser.add_argument("--delay", type=float, default=4.0, help="Polite per-request delay for --harvest-ra-cache.")
    parser.add_argument("--max-meetings", type=int, default=25, help="Max meetings to harvest per --harvest-ra-cache batch.")
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--max-gemini-videos", type=int, default=int(os.environ.get("MAX_GEMINI_VIDEOS", "25")))
    parser.add_argument("--use-local-captions", action="store_true")
    parser.add_argument("--clear-empty-yt-cache", action="store_true", help="Drop only empty/failed {} yt_video_sentiments entries while keeping succeeded videos.")
    parser.add_argument("--refresh-yt-list", action="store_true", help="Re-fetch YouTube Data API v3 channel list (populates ytAgeRestricted flags).")
    parser.add_argument("--no-podcasts", action="store_true", help="Disable Podcast RSS ingestion.")
    parser.add_argument("--max-podcast-episodes", type=int, default=int(os.environ.get("MAX_PODCAST_EPISODES", "35")))
    parser.add_argument("--podcast-cache-dir", default=os.environ.get("PODCAST_CACHE_DIR", "").strip() or None)
    parser.add_argument("--checkpoint-path", default="backfill_factors_checkpoint.json")
    parser.add_argument("--report-path", default="backfill_factors_report.json")
    args = parser.parse_args()

    if args.harvest_ra_cache:
        res = harvest_ra_cache(
            start_date=args.start_date,
            end_date=args.end_date,
            ra_cache_dir=args.ra_cache_dir or "scratch/ra_cache",
            delay_seconds=args.delay,
            max_meetings=args.max_meetings,
            snapshot_json=args.snapshot_json,
        )
        print(json.dumps(res, indent=2))
        return

    env_dry = os.environ.get("DRY_RUN", "true").strip().lower() != "false"
    dry_run = True if args.dry_run else ((not args.apply) and env_dry)
    run_backfill_factors(
        start_date=args.start_date,
        end_date=args.end_date,
        dry_run=dry_run,
        max_workers=args.max_workers,
        max_gemini_videos=args.max_gemini_videos,
        use_local_captions=args.use_local_captions,
        checkpoint_path=args.checkpoint_path,
        report_path=args.report_path,
        ra_cache_dir=args.ra_cache_dir,
        nsw_cache_dir=args.nsw_cache_dir,
        snapshot_json=args.snapshot_json,
        clear_empty_yt_cache=args.clear_empty_yt_cache,
        refresh_yt_list=args.refresh_yt_list,
        enable_podcasts=not args.no_podcasts,
        max_podcast_episodes=args.max_podcast_episodes,
        podcast_cache_dir=args.podcast_cache_dir,
    )


if __name__ == "__main__":
    main()
