from __future__ import annotations

import argparse
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.engine.pricing import (
    build_meeting_early_quaddie,
    build_meeting_quaddie,
    build_meeting_running_doubles,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import (
    attach_enrichment_to_runners,
    compute_meeting_bias,
    resolve_model_version_for_date,
    score_race_23pt,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.jobs.post_race_settle import run_settlement_for_date
from pipeline.src.jobs.pre_jump_analyze import parse_utc_timestamp
from pipeline.src.jobs.rebuild_date_blind import scrub_event_blind
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.ladbrokes import (
    LadbrokesSource,
    append_price_history_snapshot,
    extract_clean_price_flucs,
)
from pipeline.src.sources.news_rss import (
    NewsRssSource,
    archive_pre_race_intel,
    load_archived_pre_race_intel,
    load_archived_ra_form,
    load_archived_youtube_sentiments,
)
from pipeline.src.sources.nsw_freefields import NswFreeFieldsSource, parse_ladbrokes_blog_notes
from pipeline.src.sources.podcast_feed import PodcastFeedDiscovery, match_podcasts_to_meeting
from pipeline.src.sources.racing_australia import RacingAustraliaFormSource, normalize_ra_horse_name
from pipeline.src.sources.weather import WeatherSource, has_valid_weather_wind
from pipeline.src.sources.youtube import load_configured_youtube_urls
from pipeline.src.sources.youtube_feed import YouTubeFeedDiscovery, format_youtube_sentiments_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("morning_ingest")

SYDNEY_TZ = ZoneInfo("Australia/Sydney")
EVENING_REFRESH_CRON = "30 5 * * *"


def should_run_morning_window(force: bool = False, now_syd: Optional[datetime] = None) -> bool:
    """
    Allow all GitHub Actions scheduled cron triggers (even when delayed 90-120m by GitHub cron jitter)
    plus local runs during AU daytime/evening hours (06:xx-20:xx Sydney). Duplicate runs are skipped
    cleanly by `_already_ingested_and_analyzed`.
    """
    if force:
        return True
    if os.environ.get("EVENT_SCHEDULE", "").strip():
        return True
    cur = now_syd or datetime.now(SYDNEY_TZ)
    return 6 <= cur.hour <= 20


def is_evening_refresh_run(force: bool = False, now_syd: Optional[datetime] = None) -> bool:
    """Return True when triggered as the 4:30 PM AEDT pre-evening refresh (or an afternoon local run >= 15:00 Sydney)."""
    sched = os.environ.get("EVENT_SCHEDULE", "").strip()
    if sched == EVENING_REFRESH_CRON:
        return True
    if sched:
        # Delayed morning crons (e.g. firing at 10-11 AM AEDT) remain normal morning ingests unless delayed past 3 PM.
        cur = now_syd or datetime.now(SYDNEY_TZ)
        return cur.hour >= 15
    if not force:
        cur = now_syd or datetime.now(SYDNEY_TZ)
        if cur.hour >= 15:
            return True
    return False


_ABANDONED_STATUSES = frozenset({"abandoned", "postponed", "cancelled"})


def _is_abandoned_status(status: Any) -> bool:
    return str(status or "").strip().lower() in _ABANDONED_STATUSES


def _is_meeting_abandoned(meeting: Dict[str, Any]) -> bool:
    """Return True if a meeting's official feed status is ABANDONED/POSTPONED/CANCELLED or every race on the card is."""
    if _is_abandoned_status(meeting.get("status")):
        return True
    races = meeting.get("races") or []
    if races and all(_is_abandoned_status(r.get("status")) for r in races):
        return True
    return False


def _is_race_already_started(r_summary: Dict[str, Any], existing: Optional[Dict[str, Any]], now_utc: datetime) -> bool:
    """Return True if a race is closed/finished/settled or within 2 minutes of jump."""
    for src in (r_summary, existing or {}):
        st = (src.get("status") or "").strip().lower()
        if st in ("final", "closed", "paying", "settled", "interim") or st in _ABANDONED_STATUSES:
            return True
    if existing and existing.get("settled"):
        return True
    start_str = (existing or {}).get("advertised_start") or r_summary.get("start_time") or ""
    dt = parse_utc_timestamp(start_str)
    if dt is not None and now_utc >= (dt - timedelta(minutes=2)):
        return True
    return False


def _compute_meeting_rss_cutoff(races_list: List[Dict[str, Any]], now_utc: datetime) -> datetime:
    """Use min(now_utc, earliest_jump_utc - 15m) so pre-race RSS never admits post-jump articles."""
    jump_times = []
    for r in races_list:
        dt = parse_utc_timestamp(r.get("advertised_start") or r.get("start_time") or "")
        if dt is not None:
            jump_times.append(dt)
    if not jump_times:
        return now_utc
    earliest = min(jump_times) - timedelta(minutes=15)
    return min(now_utc, earliest)


def build_morning_channel_yield_summary(
    *,
    meetings_total: int,
    meetings_ingested: int,
    meetings_abandoned: int,
    ladbrokes_events_fetched: int,
    ladbrokes_events_failed: int,
    weather_valid_meetings: int,
    weather_unavailable_meetings: int,
    yt_configured_channels: Optional[List[str]] = None,
    yt_fetched_videos: Optional[List[Dict[str, Any]]] = None,
    yt_matched_videos: int = 0,
    yt_meetings_matched: int = 0,
    yt_sentiments_extracted: int = 0,
    podcast_feed_stats: Optional[Dict[str, Dict[str, Any]]] = None,
    podcast_fetched_episodes: Optional[List[Dict[str, Any]]] = None,
    podcast_matched_episodes: int = 0,
    podcast_meetings_matched: int = 0,
    podcast_sentiments_extracted: int = 0,
    podcast_transcript_calls: int = 0,
    podcast_audio_calls: int = 0,
    news_daily_fetched: int = 0,
    news_matched_articles: int = 0,
    news_meetings_matched: int = 0,
    news_zero_match_meetings: int = 0,
    news_google_blocked: bool = False,
    news_google_skipped: int = 0,
    nsw_trials_indexed: int = 0,
    nsw_trials_runners_matched: int = 0,
    nsw_meetings_total: int = 0,
    nsw_pre_stewards_checked: int = 0,
    nsw_pre_stewards_horses_matched: int = 0,
    blog_html_bytes: int = 0,
    blog_runners_matched: int = 0,
) -> Dict[str, Any]:
    """Aggregate compact end-of-run yield counters across all non-RA ingest channels (log-only)."""
    yt_vids = list(yt_fetched_videos or [])
    yt_present = {str(v.get("channel") or "").strip().lower() for v in yt_vids if isinstance(v, dict) and v.get("channel")}
    yt_zero_channels = [
        str(ch).strip()
        for ch in (yt_configured_channels or [])
        if str(ch).strip() and str(ch).strip().lower() not in yt_present
    ]

    p_stats = podcast_feed_stats if isinstance(podcast_feed_stats, dict) else {}
    pod_http_errors = 0
    pod_zero_feeds: List[str] = []
    for slug, st in p_stats.items():
        if not isinstance(st, dict) or not st.get("enabled", True):
            continue
        status_code = st.get("http_status")
        if status_code is None:
            if st.get("error"):
                pod_http_errors += 1
        else:
            try:
                if int(status_code) != 200:
                    pod_http_errors += 1
            except (TypeError, ValueError):
                pod_http_errors += 1
        if int(st.get("episodes") or 0) == 0:
            pod_zero_feeds.append(str(st.get("name") or slug))

    return {
        "meetings": {
            "total": int(meetings_total),
            "ingested": int(meetings_ingested),
            "abandoned": int(meetings_abandoned),
        },
        "ladbrokes": {
            "events_fetched": int(ladbrokes_events_fetched),
            "events_failed": int(ladbrokes_events_failed),
        },
        "weather": {
            "valid_meetings": int(weather_valid_meetings),
            "unavailable_meetings": int(weather_unavailable_meetings),
        },
        "youtube": {
            "fetched_videos": len(yt_vids),
            "matched_videos": int(yt_matched_videos),
            "meetings_matched": int(yt_meetings_matched),
            "sentiments_extracted": int(yt_sentiments_extracted),
            "zero_yield_channels": yt_zero_channels,
        },
        "podcasts": {
            "fetched_episodes": len(list(podcast_fetched_episodes or [])),
            "http_errors": pod_http_errors,
            "matched_episodes": int(podcast_matched_episodes),
            "meetings_matched": int(podcast_meetings_matched),
            "sentiments_extracted": int(podcast_sentiments_extracted),
            "transcript_calls": int(podcast_transcript_calls),
            "audio_calls": int(podcast_audio_calls),
            "zero_yield_feeds": pod_zero_feeds,
        },
        "news_rss": {
            "daily_fetched": int(news_daily_fetched),
            "matched_articles": int(news_matched_articles),
            "meetings_matched": int(news_meetings_matched),
            "zero_match_meetings": int(news_zero_match_meetings),
            "google_news_blocked": bool(news_google_blocked),
            "google_news_skipped": int(news_google_skipped),
        },
        "nsw_trials": {
            "horses_indexed": int(nsw_trials_indexed),
            "runners_matched": int(nsw_trials_runners_matched),
        },
        "nsw_pre_stewards": {
            "nsw_meetings": int(nsw_meetings_total),
            "meetings_checked": int(nsw_pre_stewards_checked),
            "horses_matched": int(nsw_pre_stewards_horses_matched),
        },
        "ladbrokes_blog": {
            "html_bytes": int(blog_html_bytes),
            "runners_matched": int(blog_runners_matched),
        },
    }


def _already_ingested_and_analyzed(store: FirestoreStore, date_str: str, require_gemini: bool) -> bool:
    """Return True if today's meetings and races are already in Firestore with baseline Gemini analysis."""
    existing_meetings = store.query_by_field("meetings", "date", date_str)
    if not existing_meetings:
        return False
    existing_races = store.query_by_field("races", "date", date_str)
    if not existing_races:
        return False
    all_baseline = all(bool(r.get("baseline_analyzed")) for r in existing_races)
    if not all_baseline:
        return False
    if require_gemini:
        any_gemini = any(bool(r.get("ai_model")) for r in existing_races)
        if not any_gemini:
            return False
    logger.info(
        "Idempotency check: %s already has %d meeting(s) & %d Gemini-analyzed race(s) in Firestore. Skipping duplicate run.",
        date_str,
        len(existing_meetings),
        len(existing_races),
    )
    return True


def run_morning_ingest(
    date_str: str,
    dry_run: bool = False,
    max_meetings: int = 0,
    force: bool = False,
    evening_refresh: bool = False,
    auto_settle_recovered: Optional[bool] = None,
) -> None:
    store = FirestoreStore(dry_run=dry_run)
    gemini = GeminiBatchAnalyzer()

    if not force and not evening_refresh and not dry_run and _already_ingested_and_analyzed(store, date_str, require_gemini=gemini.is_configured):
        return

    http = PoliteHttpClient(min_delay_seconds=3.0)
    ladbrokes = LadbrokesSource(http)
    weather_src = WeatherSource(http)
    yt_discovery = YouTubeFeedDiscovery(http)
    podcast_discovery = PodcastFeedDiscovery(http)
    news_rss = NewsRssSource(http)
    nsw_ff = NswFreeFieldsSource(http)
    ra_form = RacingAustraliaFormSource(http)
    yt_fs_config = store.get_doc("config", "youtube_previews")

    meetings = ladbrokes.fetch_aus_meetings(date_str, include_country=False, include_country_features=True)
    if max_meetings > 0:
        meetings = meetings[:max_meetings]

    if not meetings:
        logger.info("No Metro/Provincial/Country Feature AUS thoroughbred meetings found for %s.", date_str)
        return

    now_utc = datetime.now(timezone.utc)
    if evening_refresh:
        logger.info("Running 4:30 PM AEDT pre-evening refresh for %s (preserving locked races & recovering any uningested races).", date_str)

    # Pre-load all existing Firestore race docs for date_str so no race is ever omitted or overwritten
    existing_date_races = store.query_by_field("races", "date", date_str)
    existing_by_race_id: Dict[str, Dict[str, Any]] = {
        str(r["race_id"]): r for r in existing_date_races if isinstance(r, dict) and r.get("race_id")
    }
    existing_by_meeting_slug: Dict[str, List[Dict[str, Any]]] = {}
    for r in existing_date_races:
        if isinstance(r, dict) and r.get("meeting_slug"):
            existing_by_meeting_slug.setdefault(str(r["meeting_slug"]), []).append(r)

    # Fetch zero-key / quota-safe daily enrichments once for the whole day:
    # 1) Allowlisted AU racing YouTube channels (Data API v3 UU... playlistItems + videos.list <=30m, fallback Atom XML)
    # 2) Allowlisted Australian racing news RSS feeds (strictly < now_utc)
    # 3) Racing NSW FreeFields Barrier Trials from past 21 days (strictly < date_str)
    # 4) Ladbrokes daily racing tips blog article matching date_str
    recent_yt_videos = yt_discovery.fetch_recent_channel_videos(upper_bound_utc=now_utc)
    recent_podcast_episodes, podcast_feed_stats = podcast_discovery.fetch_recent_episodes(now_utc=now_utc)
    daily_news_articles = news_rss.fetch_daily_articles(cutoff_utc=now_utc, lookback_hours=72.0)
    nsw_trials_by_horse = nsw_ff.fetch_recent_trials(date_str, lookback_days=21, max_trial_meetings=6)
    ladbrokes_blog_html = nsw_ff.fetch_ladbrokes_daily_blog_html(date_str)

    # Lightweight in-memory yield counters for single end-of-run INFO summary (0 extra HTTP/Firestore calls)
    yield_counts: Dict[str, int] = {
        "meetings_ingested": 0,
        "meetings_abandoned": 0,
        "ladbrokes_events_fetched": 0,
        "ladbrokes_events_failed": 0,
        "weather_valid_meetings": 0,
        "weather_unavailable_meetings": 0,
        "yt_matched_videos": 0,
        "yt_meetings_matched": 0,
        "yt_sentiments_extracted": 0,
        "podcast_matched_episodes": 0,
        "podcast_meetings_matched": 0,
        "podcast_sentiments_extracted": 0,
        "podcast_transcript_calls": 0,
        "podcast_audio_calls": 0,
        "news_matched_articles": 0,
        "news_meetings_matched": 0,
        "news_zero_match_meetings": 0,
        "nsw_trials_runners_matched": 0,
        "nsw_meetings_total": 0,
        "nsw_pre_stewards_checked": 0,
        "nsw_pre_stewards_horses_matched": 0,
        "blog_runners_matched": 0,
    }

    now_iso = now_utc.isoformat()
    any_recovered_post_jump = False
    for meeting in meetings:
        slug = meeting["meeting_slug"]
        meeting_doc_id = f"{date_str}_{slug}"
        existing_meeting_doc = store.get_doc("meetings", meeting_doc_id)
        existing_meeting_races = existing_by_meeting_slug.get(slug, [])

        if _is_meeting_abandoned(meeting):
            yield_counts["meetings_abandoned"] += 1
            if not existing_meeting_doc and not existing_meeting_races:
                logger.info(
                    "Skipping new ABANDONED meeting %s (%s, %s) — not ingesting or tracking.",
                    meeting["display_name"],
                    meeting["state"],
                    date_str,
                )
                continue
            logger.info(
                "Existing meeting %s (%s) is now ABANDONED — updating meeting and %d unsettled race(s) to Abandoned.",
                meeting["display_name"],
                date_str,
                len(existing_meeting_races),
            )
            store.set_doc(
                "meetings",
                meeting_doc_id,
                {"status": "Abandoned", "updated_at": now_iso},
                merge=True,
            )
            for er in existing_meeting_races:
                rid = er.get("race_id")
                if rid and not er.get("settled") and not _is_abandoned_status(er.get("status")):
                    store.set_doc(
                        "races",
                        str(rid),
                        {"status": "Abandoned", "updated_at": now_iso},
                        merge=True,
                    )
            continue

        logger.info("Ingesting %s (%s, %s) — %d races", meeting["display_name"], meeting["state"], meeting["tier"], len(meeting["races"]))

        meeting_start_times = [
            str(r.get("start_time") or r.get("advertised_start") or "")
            for r in (meeting.get("races") or [])
            if isinstance(r, dict) and (r.get("start_time") or r.get("advertised_start"))
        ]
        try:
            weather = weather_src.fetch_track_weather(
                meeting["track_meta"],
                target_date=date_str,
                state=meeting.get("state"),
                race_start_times=meeting_start_times,
            )
        except TypeError:
            weather = weather_src.fetch_track_weather(meeting["track_meta"])
        if has_valid_weather_wind(weather):
            yield_counts["weather_valid_meetings"] += 1
        else:
            yield_counts["weather_unavailable_meetings"] += 1
        meeting_wind_kph = (
            round(float(weather.get("wind_kph") if weather.get("wind_kph") is not None else weather.get("wind_speed_kmh")), 1)
            if has_valid_weather_wind(weather)
            else None
        )
        earlier_settled_for_bias = [
            er
            for er in existing_meeting_races
            if (er.get("results") or er.get("official_top4"))
            and (er.get("status") or "").strip().lower() in ("final", "paying", "settled", "closed")
        ]
        meeting_bias = compute_meeting_bias(
            earlier_settled_for_bias,
            current_track_condition=meeting.get("track_condition"),
        )
        manual_yt_urls = load_configured_youtube_urls(date_str, slug, firestore_config=yt_fs_config)

        fetched_events = []
        preserved_races = []
        existing_map = {}
        summary_map = {}
        rail_position = "True"
        latest_track_condition = meeting.get("track_condition") or "Good4"

        for r_summary in meeting["races"]:
            race_id = r_summary["race_id"]
            if not race_id:
                continue
            existing = existing_by_race_id.get(race_id) or store.get_doc("races", race_id)
            existing_map[race_id] = existing
            summary_map[race_id] = r_summary

            summary_abandoned = _is_abandoned_status(r_summary.get("status"))
            if summary_abandoned:
                if existing:
                    if not existing.get("settled") and not _is_abandoned_status(existing.get("status")):
                        store.set_doc("races", race_id, {"status": "Abandoned", "updated_at": now_iso}, merge=True)
                        existing = {**existing, "status": "Abandoned", "updated_at": now_iso}
                    preserved_races.append(existing)
                else:
                    logger.info("Skipping new ABANDONED race %s R%s.", meeting["display_name"], r_summary.get("race_number"))
                continue

            existing_locked = bool(
                existing
                and (existing.get("baseline_analyzed") or existing.get("pre_jump_analyzed") or existing.get("settled"))
            )
            existing_pre_jump_or_settled = bool(
                existing
                and (
                    existing.get("pre_jump_analyzed")
                    or existing.get("settled")
                    or (existing.get("status") or "").strip().lower() in ("final", "closed", "paying", "settled")
                )
            )
            already_started = _is_race_already_started(r_summary, existing, now_utc)

            # NEVER overwrite locked pre-jump predictions on already-started races (preserve untouched for settlement)
            if existing_locked and already_started:
                preserved_races.append(existing)
                continue

            # During 4:30 PM pre-evening refresh, NEVER overwrite races already pre-jump analyzed or settled
            # (prevents wiping intraday current_meeting_bias and immutable locked_audit_23pt)
            if evening_refresh and existing_pre_jump_or_settled and not force:
                logger.info(
                    "Preserving pre-jump/settled race %s R%s during evening refresh.",
                    meeting["display_name"],
                    existing.get("race_number") or r_summary.get("race_number"),
                )
                preserved_races.append(existing)
                continue

            if existing_locked and not force and not evening_refresh:
                logger.info(
                    "Skipping already baseline-analyzed race %s R%s (force=False).",
                    meeting["display_name"],
                    existing.get("race_number") or r_summary.get("race_number"),
                )
                preserved_races.append(existing)
                continue

            try:
                raw_ev = ladbrokes.fetch_race_event(race_id, use_cache=not evening_refresh)
                yield_counts["ladbrokes_events_fetched"] += 1
            except Exception as exc:
                yield_counts["ladbrokes_events_failed"] += 1
                logger.error("Failed fetching race %s: %s", race_id, exc)
                if existing:
                    preserved_races.append(existing)
                continue

            raw_status = (raw_ev.get("status") or "").strip()
            if _is_abandoned_status(raw_status):
                if existing:
                    if not existing.get("settled") and not _is_abandoned_status(existing.get("status")):
                        store.set_doc("races", race_id, {"status": "Abandoned", "updated_at": now_iso}, merge=True)
                        existing = {**existing, "status": "Abandoned", "updated_at": now_iso}
                    preserved_races.append(existing)
                else:
                    logger.info("Skipping new ABANDONED race %s R%s.", meeting["display_name"], raw_ev.get("race_number") or r_summary.get("race_number"))
                continue

            ev_started = already_started or raw_status.lower() in ("final", "closed", "paying", "settled", "interim")

            if existing_locked and ev_started:
                preserved_races.append(existing)
                continue

            # If an uningested race has already jumped/closed/finished, NEVER omit it — recover it blind
            # by scrubbing post-race results/dividends and reconstructing pre-jump odds from `flucs`!
            if ev_started:
                ev = scrub_event_blind(raw_ev, race_date_str=date_str)
                ev["_recovered_post_jump"] = True
                any_recovered_post_jump = True
                logger.info(
                    "Recovering uningested already-started race %s R%s (raw status=%s) using pre-jump flucs.",
                    meeting["display_name"],
                    ev.get("race_number") or r_summary.get("race_number"),
                    raw_status or "Closed",
                )
            else:
                ev = raw_ev

            rail_position = ev.get("rail_position") or rail_position
            latest_track_condition = ev.get("track_condition") or latest_track_condition
            ev["date"] = date_str
            ev["meeting_slug"] = slug
            ev["meeting_name"] = meeting["display_name"]
            ev["state"] = meeting["state"]
            ev["tier"] = meeting["tier"]
            ev["weather"] = weather
            ev["track_meta"] = meeting["track_meta"]

            if not ev_started:
                existing_open_map = {}
                existing_runner_map = {}
                if existing:
                    for er in existing.get("scored_runners") or existing.get("runners") or []:
                        if er.get("runner_number") is not None:
                            er_num = int(er["runner_number"])
                            existing_runner_map[er_num] = er
                            if er.get("opening_win"):
                                existing_open_map[er_num] = float(er["opening_win"])

                for runner in ev["runners"]:
                    rn = int(runner["runner_number"])
                    prior_r = existing_runner_map.get(rn) or {}
                    if rn in existing_open_map and existing_open_map[rn] > 1.0:
                        runner["opening_win"] = existing_open_map[rn]
                    elif runner["opening_win"] <= 1.0 and runner["live_win"] > 1.0:
                        runner["opening_win"] = runner["live_win"]
                    try:
                        merged_raw_flucs = list(prior_r.get("price_flucs") or prior_r.get("flucs") or []) + list(
                            runner.get("price_flucs") or runner.get("flucs") or []
                        )
                        runner["price_flucs"] = extract_clean_price_flucs(
                            merged_raw_flucs,
                            opening_win=runner.get("opening_win") or 0.0,
                            live_win=runner.get("live_win") or 0.0,
                            max_points=8,
                        )
                        runner["price_history"] = append_price_history_snapshot(
                            prior_r.get("price_history"),
                            runner.get("live_win"),
                            now_iso,
                            max_points=12,
                        )
                    except Exception as exc:
                        logger.debug(
                            "Skipping morning price_flucs/price_history merge for %s R%s #%s: %s",
                            meeting.get("display_name"),
                            ev.get("race_number"),
                            runner.get("runner_number"),
                            exc,
                        )

            fetched_events.append(ev)

        if not fetched_events and preserved_races:
            # Ensure meeting doc still reflects the complete R1..RN persisted card (never drops to 0R)
            all_preserved_map = {str(r["race_id"]): r for r in existing_by_meeting_slug.get(slug, []) if r.get("race_id")}
            for pr in preserved_races:
                if pr.get("race_id"):
                    all_preserved_map[str(pr["race_id"])] = pr
            full_preserved = sorted(all_preserved_map.values(), key=lambda r: int(r.get("race_number") or 0))
            logger.info(
                "All %d race(s) for %s already locked & preserved; ensuring meeting metadata stays intact.",
                len(full_preserved),
                meeting["display_name"],
            )
            store.set_doc(
                "meetings",
                meeting_doc_id,
                {
                    "race_count": len(full_preserved),
                    "race_ids": [r["race_id"] for r in full_preserved],
                    "updated_at": now_iso,
                },
                merge=True,
            )
            continue

        # Enrich runners with Racing NSW Pre-Stewards/Vet comments, 21d Barrier Trials,
        # Ladbrokes Daily Tips blog snippets, native Gemini YouTube audio/video sentiments, and allowlisted Turf Press RSS
        all_runner_names = [
            r.get("name") or ""
            for ev in fetched_events
            for r in (ev.get("runners") or [])
            if not r.get("is_scratched")
        ]
        nsw_checked, pre_stewards_map = nsw_ff.fetch_meeting_pre_stewards(
            date_str=date_str,
            meeting_name=meeting["name"],
            state=meeting["state"],
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["display_name"]],
        )
        cached_ra_form = None if force else load_archived_ra_form(store, date_str, slug)
        if cached_ra_form:
            logger.info(
                "Reusing cached Racing Australia Form.aspx for %s (%d runners; 0 RA HTTP calls).",
                meeting["display_name"],
                cached_ra_form.get("runner_count", 0),
            )
            ra_meeting_form = cached_ra_form
        else:
            ra_meeting_form = ra_form.fetch_meeting_form(
                date_str=date_str,
                state=meeting["state"],
                meeting_name=meeting["display_name"],
                aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["name"]],
            )
        blog_notes_map = parse_ladbrokes_blog_notes(ladbrokes_blog_html, all_runner_names)

        rss_cutoff = _compute_meeting_rss_cutoff(fetched_events, now_utc)
        archived_rss, archived_yt = load_archived_pre_race_intel(store, date_str, slug, cutoff_utc=rss_cutoff)
        cached_yt_sentiments, cached_yt_ids = load_archived_youtube_sentiments(store, date_str, slug, cutoff_utc=rss_cutoff)
        merged_yt_pool = list(recent_yt_videos) + [
            v for v in archived_yt if v.get("video_id") not in {x.get("video_id") for x in recent_yt_videos}
        ]
        yt_urls, yt_meta_text = yt_discovery.fetch_meeting_transcript(
            recent_videos=merged_yt_pool,
            meeting_name=meeting["display_name"],
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["name"]],
            extra_urls=manual_yt_urls,
            runner_names=all_runner_names,
            cutoff_utc=rss_cutoff,
            lookback_hours=72.0,
            historical=False,
            target_date_str=date_str,
            state=meeting.get("state"),
            tier=meeting.get("tier"),
        )
        new_yt_sentiments, newly_extracted_yt_ids = gemini.extract_youtube_runner_sentiments(
            meeting_name=meeting["display_name"],
            video_records=yt_discovery.last_matched_videos,
            runner_names=all_runner_names,
            already_extracted_ids=cached_yt_ids,
        )
        matched_podcasts = match_podcasts_to_meeting(
            recent_podcast_episodes,
            meeting_name=meeting["display_name"],
            cutoff_utc=rss_cutoff,
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["name"]],
            max_episodes=2,
            target_date_str=date_str,
            state=meeting.get("state"),
            tier=meeting.get("tier"),
            existing_youtube_videos=yt_discovery.last_matched_videos,
        )
        new_pod_sentiments, newly_extracted_pod_keys, pod_extract_stats = gemini.extract_podcast_runner_sentiments(
            meeting_name=meeting["display_name"],
            episode_records=matched_podcasts,
            runner_names=all_runner_names,
            already_extracted_keys=cached_yt_ids,
            max_episodes=2,
        )
        yt_runner_sentiments = {**cached_yt_sentiments, **new_pod_sentiments, **new_yt_sentiments}
        all_newly_extracted_ids = list(dict.fromkeys(list(newly_extracted_yt_ids) + list(newly_extracted_pod_keys)))
        yt_sentiment_text = format_youtube_sentiments_text(yt_runner_sentiments)
        yt_transcript = "\n\n".join(part for part in (yt_sentiment_text, yt_meta_text) if part)

        news_urls, news_intel = news_rss.fetch_meeting_news(
            daily_articles=daily_news_articles,
            meeting_name=meeting["display_name"],
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["name"]],
            runner_names=all_runner_names,
            cutoff_utc=rss_cutoff,
            lookback_hours=72.0,
            archived_articles=archived_rss,
        )

        # Accumulate per-meeting channel yield counts
        yield_counts["meetings_ingested"] += 1
        if (meeting.get("state") or "").upper() == "NSW":
            yield_counts["nsw_meetings_total"] += 1
            if nsw_checked:
                yield_counts["nsw_pre_stewards_checked"] += 1
            yield_counts["nsw_pre_stewards_horses_matched"] += len(pre_stewards_map)
        yield_counts["nsw_trials_runners_matched"] += sum(
            1 for rn_name in all_runner_names if normalize_horse_name(rn_name) in nsw_trials_by_horse
        )
        yield_counts["blog_runners_matched"] += len(blog_notes_map)
        yt_matched_count = len(yt_discovery.last_matched_videos)
        yield_counts["yt_matched_videos"] += yt_matched_count
        if yt_matched_count > 0:
            yield_counts["yt_meetings_matched"] += 1
        yield_counts["yt_sentiments_extracted"] += len(new_yt_sentiments)
        pod_matched_count = len(matched_podcasts)
        yield_counts["podcast_matched_episodes"] += pod_matched_count
        if pod_matched_count > 0:
            yield_counts["podcast_meetings_matched"] += 1
        yield_counts["podcast_sentiments_extracted"] += len(new_pod_sentiments)
        if isinstance(pod_extract_stats, dict):
            yield_counts["podcast_transcript_calls"] += int(pod_extract_stats.get("transcript_calls") or 0)
            yield_counts["podcast_audio_calls"] += int(pod_extract_stats.get("audio_calls") or 0)
        news_matched_count = len(news_rss.last_matched_articles)
        yield_counts["news_matched_articles"] += news_matched_count
        if news_matched_count > 0:
            yield_counts["news_meetings_matched"] += 1
        else:
            yield_counts["news_zero_match_meetings"] += 1
        archive_pre_race_intel(
            store=store,
            date_str=date_str,
            meeting_slug=slug,
            meeting_name=meeting["display_name"],
            cutoff_utc=rss_cutoff,
            rss_articles=news_rss.last_matched_articles,
            yt_videos=yt_discovery.last_matched_videos,
            yt_runner_sentiments=yt_runner_sentiments,
            yt_extracted_video_ids=all_newly_extracted_ids,
            ra_form_cache=ra_meeting_form if (ra_meeting_form and ra_meeting_form.get("http_ok")) else None,
        )

        ra_by_rn = ra_meeting_form.get("by_race_and_name") or {}
        ra_by_name = ra_meeting_form.get("by_name") or {}
        for ev in fetched_events:
            attach_enrichment_to_runners(
                ev.get("runners") or [],
                trials_by_horse=nsw_trials_by_horse,
                pre_stewards_by_horse=pre_stewards_map,
                blog_notes_by_horse=blog_notes_map,
                nsw_freefields_checked=nsw_checked,
            )
            # Merge nationwide Racing Australia Form.aspx dated past runs (#10) & inline T/J trials (#8)
            # without downgrading any richer NSW FreeFields trial data already attached
            ev_rnum = int(ev.get("race_number") or 0)
            for r in ev.get("runners") or []:
                norm_n = normalize_ra_horse_name(r.get("name") or "")
                ra_rec = ra_by_rn.get((ev_rnum, norm_n)) or ra_by_name.get(norm_n)
                if not ra_rec:
                    continue
                if ra_rec.get("past_runs") and not r.get("past_performances"):
                    r["past_performances"] = list(ra_rec["past_runs"])
                for rk in (
                    "last_run_date",
                    "days_since_last_run",
                    "career_starts",
                    "is_debutant",
                    "recent_history",
                    "form_stats",
                    "ra_horsecode",
                ):
                    if ra_rec.get(rk) is not None and r.get(rk) in (None, "", [], {}):
                        r[rk] = ra_rec[rk]
                if not r.get("last_run_date") and ra_rec.get("past_runs"):
                    r["last_run_date"] = ra_rec["past_runs"][0].get("date")
                if ra_rec.get("trial_runs"):
                    existing_trials = list(r.get("trial_runs") or [])
                    seen_td = {(t.get("date"), t.get("venue")) for t in existing_trials if isinstance(t, dict)}
                    for tr in ra_rec["trial_runs"]:
                        if (tr.get("date"), tr.get("venue")) not in seen_td:
                            existing_trials.append(tr)
                            seen_td.add((tr.get("date"), tr.get("venue")))
                    existing_trials.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
                    r["trial_runs"] = existing_trials
            ev["scored_runners"] = score_race_23pt(
                ev,
                meeting["track_meta"],
                weather,
                meeting_bias=meeting_bias,
                youtube_transcript=yt_transcript,
                news_intel=news_intel,
                youtube_runner_sentiments=yt_runner_sentiments,
            )

        # Run Gemini meeting-level batch at 8:27 AM (or 4:30 PM pre-evening refresh) so EVERY race on the card gets full
        # Gemini ratings, Win, Exotic, and meeting multi-leg picks immediately (immune to cron jitter!).
        if fetched_events:
            ai_meta = gemini.analyze_meeting_batch(
                meeting_name=meeting["display_name"],
                weather=weather,
                meeting_bias=meeting_bias,
                races=fetched_events,
                youtube_transcript=yt_transcript,
                news_intel=news_intel,
            )
            logger.info("Morning/Evening Gemini baseline batch for %s: %s", meeting["display_name"], ai_meta)

        # Price all fetched events BEFORE generating post-pricing Top 4 race previews
        priced_by_id: Dict[str, Dict[str, Any]] = {}
        for ev in fetched_events:
            p_res = price_and_generate_bets(ev)
            priced_by_id[ev["race_id"]] = p_res
            ev["win_selection"] = p_res.get("win_selection")

        if fetched_events:
            prev_meta = gemini.generate_post_pricing_previews(meeting["display_name"], fetched_events)
            logger.info("Post-pricing Top 4 previews for %s: %s", meeting["display_name"], prev_meta)

        meeting_races = []
        for ev in fetched_events:
            race_id = ev["race_id"]
            existing = existing_map.get(race_id)
            r_summary = summary_map.get(race_id, {})
            pricing = priced_by_id[race_id]

            race_doc = {
                "race_id": race_id,
                "date": date_str,
                "model_version": resolve_model_version_for_date(date_str),
                "pricing_mode": pricing.get("pricing_mode"),
                "meeting_id": meeting["meeting_id"],
                "meeting_slug": slug,
                "meeting_name": meeting["display_name"],
                "state": meeting["state"],
                "tier": meeting["tier"],
                "meeting_tier": meeting["tier"],
                "race_number": ev["race_number"],
                "name": ev["name"],
                "status": ev["status"],
                "advertised_start": ev["advertised_start"] or r_summary.get("start_time") or "",
                "distance": ev["distance"],
                "distance_band": ev["distance_band"],
                "track_condition": ev["track_condition"],
                "track_condition_band": ev["track_condition_band"],
                "rail_position": ev["rail_position"],
                "track_direction": ev.get("track_direction") or meeting["track_meta"].get("turning"),
                "track_home_straight": ev.get("track_home_straight") or meeting["track_meta"].get("home_straight_m"),
                "weather": weather,
                "wind_kph": meeting_wind_kph,
                "meeting_bias": meeting_bias,
                "race_comment": ev.get("race_comment") or "",
                "prize_money": ev.get("prize_money", 0.0),
                "positions_paid": ev.get("positions_paid", 3),
                "scored_runners": ev["scored_runners"],
                "scratched_runners": ev.get("scratched_runners") or [],
                "scratched_numbers": ev.get("scratched_numbers") or [],
                "win_selection": pricing["win_selection"],
                "top_10": pricing["top_10"],
                "exotics": pricing["exotics"],
                "results": ev["results"],
                "dividends": ev["dividends"],
                "baseline_analyzed": True,
                "baseline_analyzed_at": now_iso,
                "pre_jump_analyzed": bool(existing.get("pre_jump_analyzed")) if existing else False,
                "pre_jump_stage": existing.get("pre_jump_stage") if existing else None,
                "settled": bool(existing.get("settled")) if existing else False,
                "recovered_post_jump": bool(ev.get("_recovered_post_jump")),
                "ai_summary": ev.get("ai_summary") or (existing.get("ai_summary", "") if existing else ""),
                "ai_model": ev.get("ai_model") or (existing.get("ai_model") if existing else None),
                "youtube_urls_used": yt_urls,
                "news_urls_used": news_urls,
                "ingested_at": (existing or {}).get("ingested_at") or now_iso,
                "updated_at": now_iso,
            }
            active_scored = [r for r in (ev.get("scored_runners") or []) if not r.get("is_scratched")]
            active_top4 = active_scored[:4]
            ws_rn_p = int((pricing.get("win_selection") or {}).get("runner_number") or 0)
            ws_extra_p = (
                next((r for r in active_scored if int(r.get("runner_number") or 0) == ws_rn_p), None)
                if (ws_rn_p > 0 and not (pricing.get("win_selection") or {}).get("skipped") and ws_rn_p not in {int(r.get("runner_number") or 0) for r in active_top4})
                else None
            )
            preview_val = ev.get("race_preview")
            if not preview_val and existing and existing.get("race_preview"):
                if gemini.validate_race_preview_against_top4(
                    str(existing["race_preview"]),
                    active_top4,
                    extra_allowed_runner=ws_extra_p,
                ):
                    preview_val = existing["race_preview"]
            race_doc["race_preview"] = preview_val or None
            store.set_doc("races", race_id, race_doc, merge=True)
            meeting_races.append(race_doc)

        # Merge newly ingested, preserved, and any previously persisted races for this meeting so R1..RN never drops!
        merged_meeting_map: Dict[str, Dict[str, Any]] = {
            str(r["race_id"]): r for r in existing_by_meeting_slug.get(slug, []) if r.get("race_id")
        }
        for r in preserved_races + meeting_races:
            if r.get("race_id"):
                merged_meeting_map[str(r["race_id"])] = r
        all_meeting_races = sorted(merged_meeting_map.values(), key=lambda r: int(r.get("race_number") or 0))
        quaddie_ticket = build_meeting_quaddie(meeting, all_meeting_races)
        early_quaddie_ticket = build_meeting_early_quaddie(meeting, all_meeting_races)
        running_double_tickets = build_meeting_running_doubles(meeting, all_meeting_races)
        meeting_doc = {
            "meeting_id": meeting["meeting_id"],
            "meeting_slug": slug,
            "date": date_str,
            "model_version": resolve_model_version_for_date(date_str),
            "name": meeting["name"],
            "display_name": meeting["display_name"],
            "state": meeting["state"],
            "tier": meeting["tier"],
            "meeting_tier": meeting["tier"],
            "total_prize_money": meeting.get("total_prize_money") or sum(float(r.get("prize_money") or 0.0) for r in all_meeting_races),
            "max_race_prize_money": meeting.get("max_race_prize_money") or max((float(r.get("prize_money") or 0.0) for r in all_meeting_races), default=0.0),
            "track_condition": latest_track_condition,
            "track_condition_band": meeting_races[-1]["track_condition_band"] if meeting_races else meeting["track_condition_band"],
            "rail_position": rail_position,
            "quaddie_races": meeting["quaddie_races"],
            "early_quaddie_races": meeting.get("early_quaddie_races") or [],
            "quaddie_ticket": quaddie_ticket,
            "early_quaddie_ticket": early_quaddie_ticket,
            "running_double_tickets": running_double_tickets,
            "weather": weather,
            "track_meta": meeting["track_meta"],
            "meeting_bias": meeting_bias,
            "race_count": len(all_meeting_races),
            "race_ids": [r["race_id"] for r in all_meeting_races],
            "updated_at": now_iso,
        }
        store.set_doc("meetings", meeting_doc_id, meeting_doc, merge=True)

    yt_cfg_channels = [
        str(c.get("name") or c.get("channel_id") or "")
        for c in ((getattr(yt_discovery, "cfg", None) or {}).get("channels") or [])
        if isinstance(c, dict)
    ]
    channel_summary = build_morning_channel_yield_summary(
        meetings_total=len(meetings),
        meetings_ingested=yield_counts["meetings_ingested"],
        meetings_abandoned=yield_counts["meetings_abandoned"],
        ladbrokes_events_fetched=yield_counts["ladbrokes_events_fetched"],
        ladbrokes_events_failed=yield_counts["ladbrokes_events_failed"],
        weather_valid_meetings=yield_counts["weather_valid_meetings"],
        weather_unavailable_meetings=yield_counts["weather_unavailable_meetings"],
        yt_configured_channels=yt_cfg_channels,
        yt_fetched_videos=recent_yt_videos,
        yt_matched_videos=yield_counts["yt_matched_videos"],
        yt_meetings_matched=yield_counts["yt_meetings_matched"],
        yt_sentiments_extracted=yield_counts["yt_sentiments_extracted"],
        podcast_feed_stats=podcast_feed_stats,
        podcast_fetched_episodes=recent_podcast_episodes,
        podcast_matched_episodes=yield_counts["podcast_matched_episodes"],
        podcast_meetings_matched=yield_counts["podcast_meetings_matched"],
        podcast_sentiments_extracted=yield_counts["podcast_sentiments_extracted"],
        podcast_transcript_calls=yield_counts["podcast_transcript_calls"],
        podcast_audio_calls=yield_counts["podcast_audio_calls"],
        news_daily_fetched=len(daily_news_articles),
        news_matched_articles=yield_counts["news_matched_articles"],
        news_meetings_matched=yield_counts["news_meetings_matched"],
        news_zero_match_meetings=yield_counts["news_zero_match_meetings"],
        news_google_blocked=bool(getattr(news_rss, "google_news_blocked", False)),
        news_google_skipped=int(getattr(news_rss, "google_news_skipped_after_block", 0)),
        nsw_trials_indexed=len(nsw_trials_by_horse),
        nsw_trials_runners_matched=yield_counts["nsw_trials_runners_matched"],
        nsw_meetings_total=yield_counts["nsw_meetings_total"],
        nsw_pre_stewards_checked=yield_counts["nsw_pre_stewards_checked"],
        nsw_pre_stewards_horses_matched=yield_counts["nsw_pre_stewards_horses_matched"],
        blog_html_bytes=len(ladbrokes_blog_html or ""),
        blog_runners_matched=yield_counts["blog_runners_matched"],
    )
    logger.info("Channel yield summary (%s): %s", date_str, channel_summary)
    logger.info("Morning/Evening ingestion completed for %s (%d meetings).", date_str, len(meetings))

    should_auto_settle = (not dry_run) if auto_settle_recovered is None else bool(auto_settle_recovered)
    if any_recovered_post_jump and should_auto_settle:
        logger.info(
            "Recovered post-jump race(s) on %s — triggering immediate post-race settlement so official results post to Tab 2.",
            date_str,
        )
        try:
            run_settlement_for_date(date_str, store=store, http=http)
        except Exception as exc:
            logger.error("Automatic post-race settlement after afternoon recovery failed for %s: %s", date_str, exc)


def main() -> None:
    parser = argparse.ArgumentParser(description="Morning Australian horse racing ingestion & pre-evening refresh")
    parser.add_argument("--date", default=os.environ.get("TARGET_DATE", "").strip(), help="YYYY-MM-DD (defaults to today in Australia/Sydney)")
    parser.add_argument("--dry-run", action="store_true", help="Write to local JSON store instead of Firestore")
    parser.add_argument("--force", action="store_true", help="Bypass Sydney local-hour cron guard")
    parser.add_argument("--evening-refresh", action="store_true", help="Force pre-evening refresh mode (skip already-started races)")
    parser.add_argument("--max-meetings", type=int, default=0, help="Limit meetings for fast local testing")
    args = parser.parse_args()

    force = args.force or os.environ.get("FORCE_RUN", "").lower() == "true" or args.dry_run
    evening_refresh = args.evening_refresh or is_evening_refresh_run(force=force)
    if not should_run_morning_window(force=force or evening_refresh):
        logger.info("Skipping run: current Australia/Sydney hour is %d (outside 06-20 local window).", datetime.now(SYDNEY_TZ).hour)
        return

    date_str = args.date or datetime.now(SYDNEY_TZ).strftime("%Y-%m-%d")
    run_morning_ingest(
        date_str=date_str,
        dry_run=args.dry_run,
        max_meetings=args.max_meetings,
        force=force,
        evening_refresh=evening_refresh,
    )


if __name__ == "__main__":
    main()
