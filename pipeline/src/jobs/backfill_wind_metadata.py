from __future__ import annotations

import argparse
import copy
import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import COUNTRY_TRACK_META, TRACKS_CONFIG_PATH, match_track
from pipeline.src.sources.weather import WeatherSource, has_valid_weather_wind

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("backfill_wind_metadata")

SYDNEY_TZ = ZoneInfo("Australia/Sydney")
CORE_STATES = {"VIC", "NSW", "SA"}


def _iter_dates(start_date: str, end_date: str) -> List[str]:
    d0 = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
    d1 = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
    out: List[str] = []
    cur = d0
    while cur <= d1:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return out


def _extract_wind_kph(weather: Optional[Dict[str, Any]]) -> Optional[float]:
    if not has_valid_weather_wind(weather):
        return None
    assert weather is not None
    raw = weather.get("wind_kph") if weather.get("wind_kph") is not None else weather.get("wind_speed_kmh")
    return round(float(raw), 1) if raw is not None else None


def _patch_runners_wind_metadata(
    scored_runners: List[Dict[str, Any]],
    weather: Dict[str, Any],
    wind_kph: float,
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Field-level update ONLY on `audit_23pt` item `key == 'wind_impact'` (`has_data`, `populated`,
    `wind_kph`, and missing-data reason). Preserves score, weighted_points, composite_score,
    live_win, opening_win, rated_price, rank, and all other 24 factors byte-for-byte.
    """
    patched = copy.deepcopy(scored_runners)
    changed = False
    fallback_reason = f"{weather.get('effect', 'Calm')} ({wind_kph} km/h); wind metadata recorded."
    for r in patched:
        if not isinstance(r, dict):
            continue
        for item in r.get("audit_23pt") or []:
            if not isinstance(item, dict) or item.get("key") != "wind_impact":
                continue
            if not item.get("has_data") or not item.get("populated") or item.get("wind_kph") != wind_kph:
                item["has_data"] = True
                item["populated"] = True
                item["wind_kph"] = wind_kph
                cur_reason = str(item.get("reason") or "").strip().lower()
                if not cur_reason or "no data available" in cur_reason or "no weather data" in cur_reason or "unavailable" in cur_reason:
                    item["reason"] = fallback_reason
                changed = True
    return patched, changed


def _top_runner_wind_score(race: Optional[Dict[str, Any]], runner_number: Optional[int] = None) -> float:
    if not isinstance(race, dict):
        return 5.0
    runners = race.get("scored_runners") or []
    target = None
    if runner_number is not None:
        for r in runners:
            if int(r.get("runner_number") or 0) == int(runner_number):
                target = r
                break
    if target is None and runners:
        target = runners[0]
    if isinstance(target, dict):
        for item in target.get("audit_23pt") or []:
            if isinstance(item, dict) and item.get("key") == "wind_impact":
                try:
                    return float(item.get("score", 5.0))
                except (TypeError, ValueError):
                    return 5.0
    return 5.0


def _patch_settlement_wind_dict(
    settlement: Dict[str, Any],
    wind_kph: float,
    race: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], bool]:
    """
    Prepare a targeted field-level patch for a settlement doc (and embedded shadow_v1_0 if present).
    NEVER modifies win_all, win_overlay, srm, exacta, trifecta, first4, quaddie, or shadow_v1_0 picks/P&L.
    """
    patch: Dict[str, Any] = {}
    changed = False

    if settlement.get("wind_kph") != wind_kph:
        patch["wind_kph"] = wind_kph
        changed = True

    existing_pop = dict(settlement.get("top_runner_factor_populated") or {})
    if existing_pop.get("wind_impact") is not True:
        existing_pop["wind_impact"] = True
        patch["top_runner_factor_populated"] = existing_pop
        changed = True

    existing_scores = dict(settlement.get("top_runner_factor_scores") or {})
    if "wind_impact" not in existing_scores or existing_scores["wind_impact"] is None:
        existing_scores["wind_impact"] = _top_runner_wind_score(race)
        patch["top_runner_factor_scores"] = existing_scores
        changed = True

    sh = settlement.get("shadow_v1_0")
    if isinstance(sh, dict):
        sh_copy = copy.deepcopy(sh)
        sh_changed = False
        sh_pop = dict(sh_copy.get("top_runner_factor_populated") or {})
        if sh_pop.get("wind_impact") is not True:
            sh_pop["wind_impact"] = True
            sh_copy["top_runner_factor_populated"] = sh_pop
            sh_changed = True
        sh_scores = dict(sh_copy.get("top_runner_factor_scores") or {})
        if "wind_impact" not in sh_scores or sh_scores["wind_impact"] is None:
            sh_scores["wind_impact"] = _top_runner_wind_score(race, sh_copy.get("top_runner_number"))
            sh_copy["top_runner_factor_scores"] = sh_scores
            sh_changed = True
        if sh_changed:
            patch["shadow_v1_0"] = sh_copy
            changed = True

    return patch, changed


def run_backfill_wind_metadata(
    start_date: str = "2026-12-06",
    end_date: Optional[str] = None,
    dry_run: bool = False,
    store: Optional[FirestoreStore] = None,
    weather_src: Optional[WeatherSource] = None,
) -> Dict[str, Any]:
    end_d = (end_date or datetime.now(SYDNEY_TZ).strftime("%Y-%m-%d")).strip()[:10]
    dates = _iter_dates(start_date, end_d)
    store = store or FirestoreStore(dry_run=dry_run)
    http = PoliteHttpClient(min_delay_seconds=1.0)
    weather_src = weather_src or WeatherSource(http)
    tracks_cfg = json.loads(TRACKS_CONFIG_PATH.read_text(encoding="utf-8"))
    if isinstance(tracks_cfg, dict) and "tracks" in tracks_cfg:
        tracks_map = dict(tracks_cfg["tracks"])
    else:
        tracks_map = dict(tracks_cfg)
    for k, v in COUNTRY_TRACK_META.items():
        tracks_map.setdefault(k, v)

    total_races_seen = 0
    races_patched = 0
    upcoming_races_patched = 0
    settled_races_patched = 0
    settlements_patched = 0
    meetings_fetched = 0
    meetings_failed = 0

    before_all_pop = 0
    before_all_total = 0
    after_all_pop = 0
    after_all_total = 0

    before_core_pop = 0
    before_core_total = 0
    after_core_pop = 0
    after_core_total = 0

    ascot_today_total = 0
    ascot_today_populated = 0
    ascot_today_wind_kph: Optional[float] = None
    ascot_today_source: Optional[str] = None

    for date_str in dates:
        meetings = store.query_by_field("meetings", "date", date_str)
        races = store.query_by_field("races", "date", date_str)
        settlements = store.query_by_field("settlements", "date", date_str)

        meeting_by_slug: Dict[str, Dict[str, Any]] = {
            str(m.get("meeting_slug") or ""): m for m in meetings if isinstance(m, dict) and m.get("meeting_slug")
        }
        races_by_slug: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        race_by_id: Dict[str, Dict[str, Any]] = {}
        for r in races:
            if not isinstance(r, dict):
                continue
            slug = str(r.get("meeting_slug") or "")
            races_by_slug[slug].append(r)
            if r.get("race_id"):
                race_by_id[str(r["race_id"])] = r

        settlements_by_slug: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for s in settlements:
            if isinstance(s, dict) and s.get("kind") == "race":
                settlements_by_slug[str(s.get("meeting_slug") or "")].append(s)

        all_slugs = sorted(set(meeting_by_slug.keys()) | set(races_by_slug.keys()) | set(settlements_by_slug.keys()))
        for slug in all_slugs:
            if not slug:
                continue
            m_doc = meeting_by_slug.get(slug)
            m_races = races_by_slug.get(slug, [])
            m_settlements = settlements_by_slug.get(slug, [])

            # Resolve state for Core (VIC/NSW/SA) audit metrics
            state = str(
                (m_doc or {}).get("state")
                or (m_races[0].get("state") if m_races else "")
                or ""
            ).strip().upper()

            # 1) Reuse already-valid stored weather if present, else fetch real Open-Meteo weather
            resolved_weather: Optional[Dict[str, Any]] = None
            if m_doc and has_valid_weather_wind(m_doc.get("weather")):
                resolved_weather = dict(m_doc["weather"])
            else:
                for r in m_races:
                    if has_valid_weather_wind(r.get("weather")):
                        resolved_weather = dict(r["weather"])
                        break

            fetched_fresh = False
            if resolved_weather is None:
                track_meta = dict((m_doc or {}).get("track_meta") or {})
                if not track_meta and m_races:
                    track_meta = dict(m_races[0].get("track_meta") or {})
                if not track_meta or ("lat" not in track_meta or "lon" not in track_meta):
                    venue_name = (
                        (m_doc or {}).get("display_name")
                        or (m_doc or {}).get("name")
                        or (m_races[0].get("meeting_name") if m_races else "")
                        or slug
                    )
                    matched = match_track(str(venue_name), tracks_map)
                    if matched:
                        track_meta = {**matched[1], **track_meta}
                    elif slug in tracks_map:
                        track_meta = {**tracks_map[slug], **track_meta}
                if track_meta and "lat" in track_meta and "lon" in track_meta:
                    candidate = weather_src.fetch_track_weather(track_meta, target_date=date_str)
                    if has_valid_weather_wind(candidate):
                        resolved_weather = candidate
                        fetched_fresh = True
                        meetings_fetched += 1
                    else:
                        meetings_failed += 1
                        logger.warning("Open-Meteo weather still unavailable for %s (%s).", slug, date_str)
                else:
                    meetings_failed += 1
                    logger.warning("No track lat/lon found for %s (%s); skipping weather lookup.", slug, date_str)

            wind_kph = _extract_wind_kph(resolved_weather)

            # Ensure meeting doc has valid weather + wind_kph
            if m_doc and resolved_weather is not None and wind_kph is not None:
                m_doc_id = str(m_doc.get("_doc_id") or f"{date_str}_{slug}")
                if fetched_fresh or not has_valid_weather_wind(m_doc.get("weather")) or m_doc.get("wind_kph") != wind_kph:
                    store.set_doc(
                        "meetings",
                        m_doc_id,
                        {"weather": resolved_weather, "wind_kph": wind_kph},
                        merge=True,
                    )

            # 2) Targeted field-level patch on every race doc (both SETTLED and UPCOMING/live!)
            for r in m_races:
                rid = str(r.get("race_id") or r.get("_doc_id") or "")
                if not rid:
                    continue
                total_races_seen += 1
                is_settled_race = bool(r.get("settled")) or (str(r.get("status") or "").lower() == "settled")

                if resolved_weather is not None and wind_kph is not None:
                    race_patch: Dict[str, Any] = {}
                    need_race_write = False
                    if not has_valid_weather_wind(r.get("weather")) or r.get("wind_kph") != wind_kph:
                        race_patch["weather"] = resolved_weather
                        race_patch["wind_kph"] = wind_kph
                        need_race_write = True
                    runners = r.get("scored_runners") or []
                    if runners:
                        patched_runners, runners_changed = _patch_runners_wind_metadata(runners, resolved_weather, wind_kph)
                        if runners_changed:
                            race_patch["scored_runners"] = patched_runners
                            need_race_write = True
                    emb_s = r.get("settlement")
                    if isinstance(emb_s, dict):
                        emb_patch, emb_changed = _patch_settlement_wind_dict(emb_s, wind_kph, r)
                        if emb_changed:
                            race_patch["settlement"] = {**emb_s, **emb_patch}
                            need_race_write = True

                    if need_race_write:
                        store.set_doc("races", rid, race_patch, merge=True)
                        races_patched += 1
                        if is_settled_race:
                            settled_races_patched += 1
                        else:
                            upcoming_races_patched += 1

                    if date_str == end_d and slug == "ascot":
                        ascot_today_total += 1
                        ascot_today_populated += 1
                        ascot_today_wind_kph = wind_kph
                        ascot_today_source = str(resolved_weather.get("source") or "")
                elif date_str == end_d and slug == "ascot":
                    ascot_today_total += 1

            # 3) Targeted field-level patch on every race settlement doc (keeping all P/L & shadow_v1_0 picks untouched!)
            for s in m_settlements:
                sid = str(s.get("settlement_id") or s.get("_doc_id") or "")
                if not sid:
                    continue
                win_all = s.get("win_all")
                is_void_race = bool(isinstance(win_all, dict) and (win_all.get("void") or win_all.get("scratched")))
                if is_void_race:
                    continue

                f_pop_before = s.get("top_runner_factor_populated") or {}
                f_scores_before = s.get("top_runner_factor_scores") or {}
                was_pop = bool(
                    f_pop_before.get("wind_impact")
                    if "wind_impact" in f_pop_before
                    else (
                        "wind_impact" in f_scores_before
                        and f_scores_before["wind_impact"] is not None
                        and abs(float(f_scores_before["wind_impact"]) - 5.0) > 1e-6
                    )
                )
                before_all_total += 1
                if was_pop:
                    before_all_pop += 1
                is_core = state in CORE_STATES
                if is_core:
                    before_core_total += 1
                    if was_pop:
                        before_core_pop += 1

                now_pop = was_pop
                if resolved_weather is not None and wind_kph is not None:
                    linked_race = race_by_id.get(str(s.get("race_id") or sid))
                    s_patch, s_changed = _patch_settlement_wind_dict(s, wind_kph, linked_race)
                    if s_changed:
                        store.set_doc("settlements", sid, s_patch, merge=True)
                        settlements_patched += 1
                    now_pop = True

                after_all_total += 1
                if now_pop:
                    after_all_pop += 1
                if is_core:
                    after_core_total += 1
                    if now_pop:
                        after_core_pop += 1

    before_all_pct = round((before_all_pop / before_all_total) * 100.0, 1) if before_all_total else 0.0
    after_all_pct = round((after_all_pop / after_all_total) * 100.0, 1) if after_all_total else 0.0
    before_core_pct = round((before_core_pop / before_core_total) * 100.0, 1) if before_core_total else 0.0
    after_core_pct = round((after_core_pop / after_core_total) * 100.0, 1) if after_core_total else 0.0

    summary = {
        "start_date": start_date,
        "end_date": end_d,
        "total_races_seen": total_races_seen,
        "races_patched": races_patched,
        "settled_races_patched": settled_races_patched,
        "upcoming_races_patched": upcoming_races_patched,
        "settlements_patched": settlements_patched,
        "meetings_fetched": meetings_fetched,
        "meetings_failed": meetings_failed,
        "v1_1_all_before": f"{before_all_pop}/{before_all_total} ({before_all_pct:.1f}%)",
        "v1_1_all_after": f"{after_all_pop}/{after_all_total} ({after_all_pct:.1f}%)",
        "v1_1_core_before": f"{before_core_pop}/{before_core_total} ({before_core_pct:.1f}%)",
        "v1_1_core_after": f"{after_core_pop}/{after_core_total} ({after_core_pct:.1f}%)",
        "ascot_today_total": ascot_today_total,
        "ascot_today_populated": ascot_today_populated,
        "ascot_today_wind_kph": ascot_today_wind_kph,
        "ascot_today_source": ascot_today_source,
    }
    logger.info(
        "WIND_BACKFILL_SUMMARY | range=%s..%s | races_seen=%d | races_patched=%d (settled=%d, upcoming=%d) | settlements_patched=%d | meetings_fetched=%d (failed=%d)",
        start_date,
        end_d,
        total_races_seen,
        races_patched,
        settled_races_patched,
        upcoming_races_patched,
        settlements_patched,
        meetings_fetched,
        meetings_failed,
    )
    logger.info(
        "WIND_BACKFILL_COVERAGE | v1.1 All: %s -> %s | v1.1 Core (VIC/NSW/SA): %s -> %s | Ascot %s: %d/%d populated (wind_kph=%s, source=%s)",
        summary["v1_1_all_before"],
        summary["v1_1_all_after"],
        summary["v1_1_core_before"],
        summary["v1_1_core_after"],
        end_d,
        ascot_today_populated,
        ascot_today_total,
        ascot_today_wind_kph,
        ascot_today_source,
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Safe field-level wind_impact metadata backfill (2026-12-06+)")
    parser.add_argument("--start-date", default=os.environ.get("START_DATE", "2026-12-06").strip() or "2026-12-06")
    parser.add_argument("--end-date", default=os.environ.get("END_DATE", "").strip() or None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_backfill_wind_metadata(start_date=args.start_date, end_date=args.end_date, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
