from __future__ import annotations

import argparse
import copy
import logging
import os
from collections import defaultdict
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
    compute_meeting_bias,
    resolve_model_version_for_date,
    score_race_23pt,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.ladbrokes import (
    LadbrokesSource,
    append_price_history_snapshot,
    extract_clean_price_flucs,
    normalize_track_condition_band,
)
from pipeline.src.sources.news_rss import (
    NewsRssSource,
    archive_pre_race_intel,
    load_archived_pre_race_intel,
    load_archived_ra_form,
    load_archived_youtube_sentiments,
)
from pipeline.src.sources.racing_australia import normalize_ra_horse_name
from pipeline.src.sources.youtube import load_configured_youtube_urls
from pipeline.src.sources.weather import WeatherSource, has_valid_weather_wind
from pipeline.src.sources.youtube_feed import build_video_metadata_text, format_youtube_sentiments_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("pre_jump_analyze")

SYDNEY_TZ = ZoneInfo("Australia/Sydney")

# Widened pre-jump scan window (T-2m to T-120m) so GitHub Actions cron jitter never skips a race.
# Races analyzed early (T-20..T-120m) are tagged 'early' and upgraded/locked once more at T-2..T-20m ('final')
# so R(n) locks after R(n-1) finishes/settles with fresher current_meeting_bias and final odds.
WINDOW_MIN_MINUTES = 2.0
WINDOW_MAX_MINUTES = 120.0
FINAL_LOCK_THRESHOLD_MINUTES = 20.0


def parse_utc_timestamp(ts: str) -> Optional[datetime]:
    """Parse ISO-8601 ('...Z') and Go-formatted ('2026-11-25 03:55:00 +0000 UTC') timestamps."""
    raw = (ts or "").strip()
    if not raw:
        return None
    # Strip trailing ' UTC' emitted by Ladbrokes Go time.Time.String()
    if raw.endswith(" UTC"):
        raw = raw[:-4].strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def build_pre_jump_channel_yield_summary(
    *,
    meetings_processed: int,
    races_refreshed: int,
    ladbrokes_fetch_errors: int,
    weather_valid_meetings: int,
    weather_repaired_meetings: int,
    weather_unavailable_meetings: int,
    news_daily_fetched: int,
    news_matched_articles: int,
    news_meetings_matched: int,
    news_zero_match_meetings: int,
    yt_meetings_with_urls: int,
    yt_meetings_with_sentiments: int,
    yt_total_cached_sentiments: int,
    ra_cache_hits: int,
    ra_cache_misses: int,
    news_google_blocked: bool = False,
    news_google_skipped: int = 0,
) -> Dict[str, Any]:
    """Aggregate compact end-of-run yield counters for pre-jump analysis (log-only)."""
    return {
        "meetings_processed": int(meetings_processed),
        "races_refreshed": int(races_refreshed),
        "ladbrokes_fetch_errors": int(ladbrokes_fetch_errors),
        "weather": {
            "valid_meetings": int(weather_valid_meetings),
            "repaired_meetings": int(weather_repaired_meetings),
            "unavailable_meetings": int(weather_unavailable_meetings),
        },
        "news_rss": {
            "daily_fetched": int(news_daily_fetched),
            "matched_articles": int(news_matched_articles),
            "meetings_matched": int(news_meetings_matched),
            "zero_match_meetings": int(news_zero_match_meetings),
            "google_news_blocked": bool(news_google_blocked),
            "google_news_skipped": int(news_google_skipped),
        },
        "youtube_cached": {
            "meetings_with_urls": int(yt_meetings_with_urls),
            "meetings_with_sentiments": int(yt_meetings_with_sentiments),
            "total_cached_sentiments": int(yt_total_cached_sentiments),
        },
        "ra_cache": {
            "meetings_with_cache": int(ra_cache_hits),
            "meetings_missing_cache": int(ra_cache_misses),
        },
    }


def _minutes_until_jump(advertised_start: str, now_utc: datetime) -> Optional[float]:
    dt = parse_utc_timestamp(advertised_start)
    if dt is None:
        return None
    return (dt - now_utc).total_seconds() / 60.0


def run_pre_jump_analysis(date_str: str, dry_run: bool = False, force_all: bool = False) -> None:
    store = FirestoreStore(dry_run=dry_run)
    races = store.query_by_field("races", "date", date_str)
    if not races:
        logger.info("No races in Firestore for %s. Exiting quickly.", date_str)
        return

    now_utc = datetime.now(timezone.utc)
    by_meeting: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    all_by_meeting: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for race in races:
        slug = race.get("meeting_slug") or "unknown"
        all_by_meeting[slug].append(race)

        status = (race.get("status") or "Open").lower()
        if status in ("final", "closed", "abandoned", "postponed", "cancelled", "paying", "settled"):
            continue

        mins = _minutes_until_jump(race.get("advertised_start") or "", now_utc)
        already_analyzed = bool(race.get("pre_jump_analyzed"))
        stage = race.get("pre_jump_stage") or ("final" if already_analyzed else None)

        # Skip if already locked in the final T-2..T-40m window (unless force_all)
        if already_analyzed and stage == "final" and not force_all:
            continue
        # If an early T-40..T-120m pass already ran, only re-score once the race enters T-2..T-40m
        if already_analyzed and stage == "early" and not force_all:
            if mins is None or not (WINDOW_MIN_MINUTES <= mins <= FINAL_LOCK_THRESHOLD_MINUTES):
                continue

        if force_all or (mins is not None and WINDOW_MIN_MINUTES <= mins <= WINDOW_MAX_MINUTES):
            race["_mins_to_jump"] = mins
            by_meeting[slug].append(race)

    if not by_meeting:
        logger.info(
            "No races requiring pre-jump analysis within T-%.0fm..T-%.0fm window for %s. Exiting cleanly.",
            WINDOW_MIN_MINUTES,
            WINDOW_MAX_MINUTES,
            date_str,
        )
        return

    http = PoliteHttpClient(min_delay_seconds=3.0)
    ladbrokes = LadbrokesSource(http)
    weather_src = WeatherSource(http)
    news_rss = NewsRssSource(http)
    gemini = GeminiBatchAnalyzer()
    yt_fs_config = store.get_doc("config", "youtube_previews")
    daily_news_articles = news_rss.fetch_daily_articles(cutoff_utc=now_utc, lookback_hours=72.0)

    pj_counts: Dict[str, int] = {
        "meetings_processed": 0,
        "races_refreshed": 0,
        "ladbrokes_fetch_errors": 0,
        "weather_valid_meetings": 0,
        "weather_repaired_meetings": 0,
        "weather_unavailable_meetings": 0,
        "news_matched_articles": 0,
        "news_meetings_matched": 0,
        "news_zero_match_meetings": 0,
        "yt_meetings_with_urls": 0,
        "yt_meetings_with_sentiments": 0,
        "yt_total_cached_sentiments": 0,
        "ra_cache_hits": 0,
        "ra_cache_misses": 0,
    }

    for slug, pending_races in by_meeting.items():
        meeting_doc_id = f"{date_str}_{slug}"
        meeting = store.get_doc("meetings", meeting_doc_id) or {}
        track_meta = meeting.get("track_meta") or {}
        weather = meeting.get("weather") or {}
        weather_refreshed = False
        if not has_valid_weather_wind(weather) and track_meta:
            pj_start_times = [
                str(r.get("advertised_start") or "")
                for r in pending_races
                if isinstance(r, dict) and r.get("advertised_start")
            ]
            try:
                repaired_weather = weather_src.fetch_track_weather(
                    track_meta,
                    target_date=date_str,
                    state=meeting.get("state"),
                    race_start_times=pj_start_times,
                )
            except TypeError:
                repaired_weather = weather_src.fetch_track_weather(track_meta, target_date=date_str)
            if has_valid_weather_wind(repaired_weather):
                weather = repaired_weather
                weather_refreshed = True
                logger.info(
                    "Repaired missing morning weather for %s during pre-jump: %s (%s km/h)",
                    meeting.get("display_name") or slug,
                    weather.get("source"),
                    weather.get("wind_kph"),
                )
        meeting_wind_kph = (
            round(float(weather.get("wind_kph") if weather.get("wind_kph") is not None else weather.get("wind_speed_kmh")), 1)
            if has_valid_weather_wind(weather)
            else None
        )
        pj_counts["meetings_processed"] += 1
        if weather_refreshed:
            pj_counts["weather_repaired_meetings"] += 1
        if has_valid_weather_wind(weather):
            pj_counts["weather_valid_meetings"] += 1
        else:
            pj_counts["weather_unavailable_meetings"] += 1
        meeting_name = meeting.get("display_name") or pending_races[0].get("meeting_name") or slug

        # Compute live Current Meeting Track Bias from any earlier finalized/settled races at this venue today
        earlier_settled = [
            r
            for r in all_by_meeting[slug]
            if (r.get("results") or r.get("official_top4"))
            and (r.get("status") or "").lower() in ("final", "paying", "settled", "closed")
        ]
        meeting_bias = compute_meeting_bias(earlier_settled)

        # Pull configured + auto-discovered YouTube URLs & reuse cached pre_race_intel audio sentiments (zero extra video calls)
        stored_yt = []
        for r in pending_races:
            stored_yt.extend(r.get("youtube_urls_used") or [])
        yt_urls = list(dict.fromkeys(stored_yt + load_configured_youtube_urls(date_str, slug, firestore_config=yt_fs_config)))

        # Strict pre-race cutoff for RSS & cached YouTube intel: min(now_utc, earliest pending jump - 15m)
        pending_jumps = [
            dt
            for dt in (parse_utc_timestamp(r.get("advertised_start") or "") for r in pending_races)
            if dt is not None
        ]
        rss_cutoff = min(now_utc, min(pending_jumps) - timedelta(minutes=15)) if pending_jumps else now_utc
        pending_runner_names = [
            sr.get("name") or ""
            for pr in pending_races
            for sr in (pr.get("scored_runners") or [])
            if not sr.get("is_scratched")
        ]
        archived_rss, archived_yt = load_archived_pre_race_intel(store, date_str, slug, cutoff_utc=rss_cutoff)
        cached_yt_sentiments, _ = load_archived_youtube_sentiments(store, date_str, slug, cutoff_utc=rss_cutoff)
        ra_cached = load_archived_ra_form(store, date_str, slug) or {}
        ra_by_rn = ra_cached.get("by_race_and_name") or {}
        ra_by_name = ra_cached.get("by_name") or {}
        if ra_by_rn or ra_by_name:
            pj_counts["ra_cache_hits"] += 1
        else:
            pj_counts["ra_cache_misses"] += 1
        if yt_urls:
            pj_counts["yt_meetings_with_urls"] += 1
        if cached_yt_sentiments:
            pj_counts["yt_meetings_with_sentiments"] += 1
            pj_counts["yt_total_cached_sentiments"] += len(cached_yt_sentiments)
        yt_meta_text = "\n\n".join(build_video_metadata_text(v) for v in archived_yt if build_video_metadata_text(v))
        yt_sentiment_text = format_youtube_sentiments_text(cached_yt_sentiments)
        yt_transcript = "\n\n".join(part for part in (yt_sentiment_text, yt_meta_text) if part)

        logger.info(
            "Pre-jump batch for %s: %d race(s) in T-%.0fm..T-%.0fm window (YT URLs: %d, cached YT sentiments: %d, earlier bias sample: %d — %s)",
            meeting_name,
            len(pending_races),
            WINDOW_MIN_MINUTES,
            WINDOW_MAX_MINUTES,
            len(yt_urls),
            len(cached_yt_sentiments),
            meeting_bias["sample_size"],
            meeting_bias["summary"],
        )
        news_urls, news_intel = news_rss.fetch_meeting_news(
            daily_articles=daily_news_articles,
            meeting_name=meeting_name,
            aliases=(track_meta.get("aliases") or [meeting_name]),
            runner_names=pending_runner_names,
            cutoff_utc=rss_cutoff,
            lookback_hours=72.0,
            archived_articles=archived_rss,
        )
        matched_news_cnt = len(news_rss.last_matched_articles)
        pj_counts["news_matched_articles"] += matched_news_cnt
        if matched_news_cnt > 0:
            pj_counts["news_meetings_matched"] += 1
        else:
            pj_counts["news_zero_match_meetings"] += 1
        archive_pre_race_intel(
            store=store,
            date_str=date_str,
            meeting_slug=slug,
            meeting_name=meeting_name,
            cutoff_utc=rss_cutoff,
            rss_articles=news_rss.last_matched_articles,
        )

        refreshed_races: List[Dict[str, Any]] = []
        race_bias_by_id: Dict[str, Dict[str, Any]] = {}
        latest_live_track_cond = meeting.get("track_condition") or ""
        latest_live_rail_position = (meeting.get("rail_position") or "").strip()
        enrichment_keys = (
            "trial_runs",
            "stewards_notes",
            "vet_notes",
            "vet_clean_notes",
            "stewards_trial_notes",
            "blog_notes",
            "nsw_freefields_checked",
            "last_run_date",
            "days_since_last_run",
            "career_starts",
            "is_debutant",
            "recent_history",
            "form_stats",
            "ra_horsecode",
            "colour",
            "price_flucs",
            "price_history",
        )
        for race in sorted(pending_races, key=lambda x: int(x.get("race_number") or 0)):
            race_id = race["race_id"]
            curr_num = int(race.get("race_number") or 0)

            # Preserve morning opening odds snapshot and zero-key enrichments (NSW FreeFields / blog)
            prior_by_num = {
                int(r["runner_number"]): r
                for r in (race.get("scored_runners") or [])
                if r.get("runner_number") is not None
            }

            try:
                live_ev = ladbrokes.fetch_race_event(race_id, use_cache=False)
            except Exception as exc:
                pj_counts["ladbrokes_fetch_errors"] += 1
                logger.error("Failed live refresh for race %s: %s", race_id, exc)
                continue

            # Always overwrite track_condition with latest live steward rating (e.g. Good4 -> Soft6)
            # before re-scoring #1 Weather & Ground Forecast and evaluating Dry <-> Wet bias transitions
            prev_cond = (race.get("track_condition") or "").strip()
            live_cond = (live_ev.get("track_condition") or prev_cond or "Good4").strip()
            live_ev["track_condition"] = live_cond
            live_ev["track_condition_band"] = normalize_track_condition_band(live_cond)
            latest_live_track_cond = live_cond
            live_rail = (live_ev.get("rail_position") or "").strip()
            if live_rail:
                latest_live_rail_position = live_rail
            if prev_cond and live_cond and prev_cond.lower() != live_cond.lower():
                logger.info(
                    "Live steward track rating shift for %s R%d: %s -> %s (%s)",
                    meeting_name,
                    curr_num,
                    prev_cond,
                    live_cond,
                    live_ev["track_condition_band"],
                )

            # Strictly earlier finished races at this venue (race_number < current_race_number),
            # resetting automatically if the track crossed a Dry (Good 1-4) <-> Wet (Soft 5-7 / Heavy 8-10) boundary
            strictly_earlier = [r for r in earlier_settled if int(r.get("race_number") or 0) < curr_num]
            race_bias = compute_meeting_bias(strictly_earlier, current_track_condition=live_cond)
            race_bias_by_id[race_id] = race_bias

            for runner in live_ev["runners"]:
                rn = int(runner["runner_number"])
                prior = prior_by_num.get(rn) or {}
                prior_open = float(prior.get("opening_win") or 0.0)
                if prior_open > 1.0:
                    runner["opening_win"] = prior_open
                elif runner["opening_win"] <= 1.0 and runner["live_win"] > 1.0:
                    runner["opening_win"] = runner["live_win"]
                for ek in enrichment_keys:
                    if prior.get(ek) is not None and runner.get(ek) in (None, "", [], {}):
                        runner[ek] = prior[ek]
                # Non-fatally merge multi-point flucs and append live snapshot to price_history
                try:
                    merged_raw_flucs = list(prior.get("price_flucs") or prior.get("flucs") or []) + list(
                        runner.get("price_flucs") or runner.get("flucs") or []
                    )
                    runner["price_flucs"] = extract_clean_price_flucs(
                        merged_raw_flucs,
                        opening_win=runner.get("opening_win") or 0.0,
                        live_win=runner.get("live_win") or 0.0,
                        max_points=8,
                    )
                    runner["price_history"] = append_price_history_snapshot(
                        prior.get("price_history"),
                        runner.get("live_win"),
                        now_utc.isoformat(),
                        max_points=12,
                    )
                except Exception as exc:
                    logger.debug(
                        "Skipping pre-jump price_flucs/price_history merge for %s #%s: %s",
                        race_id,
                        runner.get("runner_number"),
                        exc,
                    )
                # Fallback to cached pre_race_intel RA Form.aspx extract (0 extra HTTP calls; also heals
                # morning-ingested races created before runner-level days_since_last_run persistence)
                if ra_by_rn or ra_by_name:
                    norm_n = normalize_ra_horse_name(runner.get("name") or "")
                    ra_rec = ra_by_rn.get((curr_num, norm_n)) or ra_by_name.get(norm_n)
                    if isinstance(ra_rec, dict):
                        if ra_rec.get("past_runs") and not runner.get("past_performances"):
                            runner["past_performances"] = list(ra_rec["past_runs"])
                        for rk in (
                            "last_run_date",
                            "days_since_last_run",
                            "career_starts",
                            "is_debutant",
                            "recent_history",
                            "form_stats",
                            "ra_horsecode",
                        ):
                            if ra_rec.get(rk) is not None and runner.get(rk) in (None, "", [], {}):
                                runner[rk] = ra_rec[rk]

            live_ev["date"] = date_str
            live_ev["meeting_slug"] = slug
            live_ev["meeting_name"] = meeting_name
            live_ev["state"] = race.get("state") or meeting.get("state", "AUS")
            live_ev["tier"] = race.get("tier") or meeting.get("tier", "Provincial")

            scored = score_race_23pt(
                live_ev,
                track_meta=track_meta,
                weather=weather,
                meeting_bias=race_bias,
                youtube_transcript=yt_transcript,
                news_intel=news_intel,
                youtube_runner_sentiments=cached_yt_sentiments,
            )
            live_ev["scored_runners"] = scored
            refreshed_races.append(live_ev)
            pj_counts["races_refreshed"] += 1

        if not refreshed_races:
            continue

        # Batch-analyze entire meeting chunk with Gemini 3.1 Flash Lite (10s spacing + strict anti-hallucination guard)
        latest_batch_bias = race_bias_by_id.get(refreshed_races[-1]["race_id"], meeting_bias)
        ai_meta = gemini.analyze_meeting_batch(
            meeting_name=meeting_name,
            weather=weather,
            meeting_bias=latest_batch_bias,
            races=refreshed_races,
            youtube_transcript=yt_transcript,
            news_intel=news_intel,
        )
        logger.info("Gemini batch status for %s: %s", meeting_name, ai_meta)

        now_iso = datetime.now(timezone.utc).isoformat()
        mins_lookup = {r["race_id"]: r.get("_mins_to_jump") for r in pending_races}
        # Price all refreshed races FIRST so post-pricing Top 4 previews match locked 1->2->3->4 order!
        priced_by_id: Dict[str, Dict[str, Any]] = {}
        for live_ev in refreshed_races:
            p_res = price_and_generate_bets(live_ev)
            priced_by_id[live_ev["race_id"]] = p_res
            live_ev["win_selection"] = p_res.get("win_selection")

        prev_meta = gemini.generate_post_pricing_previews(meeting_name, refreshed_races)
        logger.info("Post-pricing Top 4 previews for %s: %s", meeting_name, prev_meta)

        for live_ev in refreshed_races:
            pricing = priced_by_id[live_ev["race_id"]]
            # Snapshot immutable pre-jump factor audit & composite_score on every runner so shadow_v1_0
            # always compares apples-to-apples against the exact pre-jump locked state, and drop the
            # redundant duplicate `audit_23pt` copy to cut locked race document size by ~40% forward.
            for sr in live_ev.get("scored_runners") or []:
                if isinstance(sr, dict):
                    aud = sr.get("audit_23pt") or sr.get("locked_audit_23pt")
                    if aud:
                        sr["locked_audit_23pt"] = copy.deepcopy(aud)
                        sr.pop("audit_23pt", None)
                        sr["locked_composite_score"] = sr.get("composite_score")
            m_to_jump = mins_lookup.get(live_ev["race_id"])
            if m_to_jump is None and live_ev.get("advertised_start"):
                adv_dt = parse_utc_timestamp(live_ev["advertised_start"])
                if adv_dt is not None:
                    m_to_jump = (adv_dt - datetime.now(timezone.utc)).total_seconds() / 60.0
            minutes_to_jump_val = round(float(m_to_jump), 1) if m_to_jump is not None else None
            stage = "final" if (force_all or m_to_jump is None or m_to_jump <= FINAL_LOCK_THRESHOLD_MINUTES) else "early"
            race_bias = race_bias_by_id.get(live_ev["race_id"], meeting_bias)
            update_doc = {
                "model_version": resolve_model_version_for_date(date_str),
                "pricing_mode": pricing.get("pricing_mode"),
                "status": live_ev["status"],
                "track_condition": live_ev["track_condition"],
                "track_condition_band": live_ev["track_condition_band"],
                "rail_position": live_ev["rail_position"],
                "weather": weather,
                "wind_kph": meeting_wind_kph,
                "meeting_bias": race_bias,
                "scored_runners": live_ev["scored_runners"],
                "scratched_runners": live_ev.get("scratched_runners") or [],
                "scratched_numbers": live_ev.get("scratched_numbers") or [],
                "win_selection": pricing["win_selection"],
                "top_10": pricing["top_10"],
                "exotics": pricing["exotics"],
                "ai_summary": live_ev.get("ai_summary", ""),
                "ai_model": live_ev.get("ai_model"),
                "youtube_urls_used": yt_urls,
                "news_urls_used": news_urls,
                "pre_jump_analyzed": True,
                "pre_jump_stage": stage,
                "pre_jump_analyzed_at": now_iso,
                "minutes_to_jump": minutes_to_jump_val,
                "updated_at": now_iso,
            }
            active_scored = [r for r in (live_ev.get("scored_runners") or []) if not r.get("is_scratched")]
            active_top4 = active_scored[:4]
            ws_rn_p = int((pricing.get("win_selection") or {}).get("runner_number") or 0)
            ws_extra_p = (
                next((r for r in active_scored if int(r.get("runner_number") or 0) == ws_rn_p), None)
                if (ws_rn_p > 0 and not (pricing.get("win_selection") or {}).get("skipped") and ws_rn_p not in {int(r.get("runner_number") or 0) for r in active_top4})
                else None
            )
            cand_prev = live_ev.get("race_preview")
            if cand_prev and gemini.validate_race_preview_against_top4(
                str(cand_prev),
                active_top4,
                extra_allowed_runner=ws_extra_p,
            ):
                update_doc["race_preview"] = cand_prev
            else:
                update_doc["race_preview"] = None
            store.set_doc("races", live_ev["race_id"], update_doc, merge=True)

            # Update in-memory list for Quaddie refresh
            for idx, existing_r in enumerate(all_by_meeting[slug]):
                if existing_r["race_id"] == live_ev["race_id"]:
                    all_by_meeting[slug][idx] = {**existing_r, **update_doc}
                    break

        # Refresh meeting Quaddie / Early Quaddie / Running Doubles, live steward track condition, & live track bias
        if meeting:
            quaddie = build_meeting_quaddie(meeting, all_by_meeting[slug])
            early_quaddie = build_meeting_early_quaddie(meeting, all_by_meeting[slug])
            running_doubles = build_meeting_running_doubles(meeting, all_by_meeting[slug])
            meeting_patch: Dict[str, Any] = {
                "meeting_bias": latest_batch_bias,
                "quaddie_ticket": quaddie,
                "early_quaddie_ticket": early_quaddie,
                "running_double_tickets": running_doubles,
                "updated_at": now_iso,
            }
            if latest_live_track_cond:
                meeting_patch["track_condition"] = latest_live_track_cond
                meeting_patch["track_condition_band"] = normalize_track_condition_band(latest_live_track_cond)
            if latest_live_rail_position:
                meeting_patch["rail_position"] = latest_live_rail_position
            if weather_refreshed:
                meeting_patch["weather"] = weather
                meeting_patch["wind_kph"] = meeting_wind_kph
            store.set_doc("meetings", meeting_doc_id, meeting_patch, merge=True)

    pre_jump_summary = build_pre_jump_channel_yield_summary(
        meetings_processed=pj_counts["meetings_processed"],
        races_refreshed=pj_counts["races_refreshed"],
        ladbrokes_fetch_errors=pj_counts["ladbrokes_fetch_errors"],
        weather_valid_meetings=pj_counts["weather_valid_meetings"],
        weather_repaired_meetings=pj_counts["weather_repaired_meetings"],
        weather_unavailable_meetings=pj_counts["weather_unavailable_meetings"],
        news_daily_fetched=len(daily_news_articles),
        news_matched_articles=pj_counts["news_matched_articles"],
        news_meetings_matched=pj_counts["news_meetings_matched"],
        news_zero_match_meetings=pj_counts["news_zero_match_meetings"],
        news_google_blocked=bool(getattr(news_rss, "google_news_blocked", False)),
        news_google_skipped=int(getattr(news_rss, "google_news_skipped_after_block", 0)),
        yt_meetings_with_urls=pj_counts["yt_meetings_with_urls"],
        yt_meetings_with_sentiments=pj_counts["yt_meetings_with_sentiments"],
        yt_total_cached_sentiments=pj_counts["yt_total_cached_sentiments"],
        ra_cache_hits=pj_counts["ra_cache_hits"],
        ra_cache_misses=pj_counts["ra_cache_misses"],
    )
    logger.info("Pre-jump channel yield summary (%s): %s", date_str, pre_jump_summary)


def main() -> None:
    parser = argparse.ArgumentParser(description="Pre-jump T-5..T-60m analysis & Gemini batch engine")
    parser.add_argument("--date", default=os.environ.get("TARGET_DATE", "").strip(), help="YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true", help="Use local JSON store")
    parser.add_argument("--force-all", action="store_true", help="Analyze all open races regardless of jump window")
    args = parser.parse_args()

    force_all = args.force_all or os.environ.get("FORCE_ALL", "").lower() == "true"
    date_str = args.date or datetime.now(SYDNEY_TZ).strftime("%Y-%m-%d")
    run_pre_jump_analysis(date_str=date_str, dry_run=args.dry_run, force_all=force_all)


if __name__ == "__main__":
    main()
