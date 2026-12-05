from __future__ import annotations

import argparse
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.engine.pricing import build_meeting_quaddie, price_and_generate_bets
from pipeline.src.engine.scorer_23pt import (
    attach_enrichment_to_runners,
    compute_meeting_bias,
    resolve_model_version_for_date,
    score_race_23pt,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.jobs.post_race_settle import run_settlement_for_date
from pipeline.src.sources.ladbrokes import LadbrokesSource, filter_runs_before_date
from pipeline.src.sources.news_rss import (
    NewsRssSource,
    archive_pre_race_intel,
    load_archived_pre_race_intel,
    load_archived_youtube_sentiments,
)
from pipeline.src.sources.nsw_freefields import NswFreeFieldsSource, parse_ladbrokes_blog_notes
from pipeline.src.sources.weather import WeatherSource
from pipeline.src.sources.youtube import load_configured_youtube_urls
from pipeline.src.sources.youtube_feed import YouTubeFeedDiscovery, format_youtube_sentiments_text

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("rebuild_date_blind")

FORBIDDEN_RUNNER_KEYS = {
    "finishing_position",
    "position",
    "margin",
    "margin_length",
    "official_top4",
    "result",
    "results",
    "dividends",
    "post_race_comment",
}


_POST_RACE_COMMENT_MARKERS = (
    "won easily",
    "won by ",
    "official result",
    "wins the",
    "finished 1st",
    "beat home",
    "paid $",
)


def _scrub_post_race_comment(text: str) -> str:
    """Keep strictly pre-race preview copy while blanking any post-race wrap commentary."""
    s = (text or "").strip()
    if not s:
        return ""
    sl = s.lower()
    if any(m in sl for m in _POST_RACE_COMMENT_MARKERS):
        return ""
    return s


def scrub_event_blind(ev: Dict[str, Any], race_date_str: str = "") -> Dict[str, Any]:
    """
    Strictly strip ALL post-race results, dividends, margins, finishing positions, and
    post-race wrap commentary from a race event BEFORE scoring, Gemini, or exotic pricing.
    Also enforces start_date < race_date_str on past_performances, trial_runs, and structured
    last_twenty_starts, and reconstructs pre-jump odds from `flucs` without leaking final SPs:
      - len(flucs) >= 3 -> opening_win = flucs[0], live_win = flucs[-2] (pre-jump fluc before final SP)
      - len(flucs) == 2 -> opening_win = flucs[0], live_win = flucs[0]
      - len(flucs) == 1 -> opening_win = flucs[0], live_win = flucs[0]
    """
    eff_date = (race_date_str or ev.get("date") or "").strip()[:10]
    clean = dict(ev)
    clean["status"] = "Open"
    clean["results"] = []
    clean["dividends"] = {}
    clean["race_comment"] = _scrub_post_race_comment(ev.get("race_comment") or "")
    clean.pop("official_top4", None)
    clean.pop("settlement", None)

    clean_runners: List[Dict[str, Any]] = []
    for r in ev.get("runners") or []:
        cr = {k: v for k, v in r.items() if k not in FORBIDDEN_RUNNER_KEYS}
        cr["form_comment"] = _scrub_post_race_comment(cr.get("form_comment") or "")
        cr["race_preview_note"] = _scrub_post_race_comment(cr.get("race_preview_note") or "")
        if eff_date:
            if isinstance(cr.get("past_performances"), list):
                cr["past_performances"] = filter_runs_before_date(cr["past_performances"], eff_date)
            if isinstance(cr.get("trial_runs"), list):
                cr["trial_runs"] = filter_runs_before_date(cr["trial_runs"], eff_date)
            if isinstance(cr.get("last_twenty_starts"), list):
                cr["last_twenty_starts"] = filter_runs_before_date(cr["last_twenty_starts"], eff_date)
        flucs = [float(x) for x in (cr.get("flucs") or []) if x is not None and float(x) > 1.0]
        if len(flucs) >= 3:
            cr["opening_win"] = flucs[0]
            cr["live_win"] = flucs[-2]
            cr["flucs"] = flucs[:-1]
        elif len(flucs) == 2:
            cr["opening_win"] = flucs[0]
            cr["live_win"] = flucs[0]
            cr["flucs"] = flucs[:1]
        elif len(flucs) == 1:
            cr["opening_win"] = flucs[0]
            cr["live_win"] = flucs[0]
        clean_runners.append(cr)
    clean["runners"] = clean_runners
    return clean


def wipe_date_documents(store: FirestoreStore, date_str: str) -> Dict[str, int]:
    """Delete all existing meetings, races, and settlements for date_str."""
    deleted = {}
    for col in ("meetings", "races", "settlements"):
        docs = store.query_by_field(col, "date", date_str)
        for doc in docs:
            doc_id = doc.get("_doc_id") or doc.get("race_id") or doc.get("settlement_id")
            if doc_id:
                store.delete_doc(col, str(doc_id))
        deleted[col] = len(docs)
    logger.info("Wiped existing %s documents from Firestore: %s", date_str, deleted)
    return deleted


def run_blind_two_phase_rebuild(
    date_str: str,
    yt_cutoff_iso: str,
    yt_lookback_hours: float = 60.0,
    dry_run: bool = False,
) -> None:
    store = FirestoreStore(dry_run=dry_run)
    http = PoliteHttpClient(min_delay_seconds=3.0)
    ladbrokes = LadbrokesSource(http)
    weather_src = WeatherSource(http)
    gemini = GeminiBatchAnalyzer()
    yt_discovery = YouTubeFeedDiscovery(http)
    news_rss = NewsRssSource(http)
    nsw_ff = NswFreeFieldsSource(http)
    yt_fs_config = store.get_doc("config", "youtube_previews")

    yt_cutoff_utc = datetime.fromisoformat(yt_cutoff_iso.replace("Z", "+00:00")).astimezone(timezone.utc)

    # STEP 0: Clean wipe of existing date documents
    wipe_date_documents(store, date_str)

    # PHASE A: Strictly blind pre-race ingestion (Metro + Provincial + historical Country Feature discovery),
    # Gemini analysis & exotic/SRM calibration gates
    logger.info("=== PHASE A: Blind Pre-Race Rebuild for %s (cutoff < %s, lookback %.0fh) ===", date_str, yt_cutoff_utc.isoformat(), yt_lookback_hours)
    meetings = ladbrokes.fetch_aus_meetings(date_str, include_country=False, include_country_features=True)
    if not meetings:
        logger.warning("No AUS Metro/Provincial/Country Feature meetings found for %s.", date_str)
        return

    # Strictly pre-race zero-key enrichments (zero hindsight bias):
    # 1) YouTube videos published STRICTLY BEFORE yt_cutoff_utc (prior to Race 1)
    # 2) Allowlisted AU turf press RSS articles published STRICTLY BEFORE yt_cutoff_utc (excluding post-race wraps)
    # 3) NSW Barrier Trials dated STRICTLY BEFORE date_str (21-day lookback)
    # 4) Ladbrokes daily racing tips blog preview for date_str (published pre-race)
    recent_yt_videos = yt_discovery.fetch_recent_channel_videos(
        lookback_hours=yt_lookback_hours,
        upper_bound_utc=yt_cutoff_utc,
        historical=True,
    )
    daily_news_articles = news_rss.fetch_daily_articles(
        cutoff_utc=yt_cutoff_utc,
        lookback_hours=max(yt_lookback_hours, 72.0),
        historical=True,
    )
    nsw_trials_by_horse = nsw_ff.fetch_recent_trials(date_str, lookback_days=21, max_trial_meetings=6)
    ladbrokes_blog_html = nsw_ff.fetch_ladbrokes_daily_blog_html(date_str)
    logger.info(
        "Blind pre-cutoff feeds discovered: %d YouTube video(s), %d allowlisted turf RSS article(s)",
        len(recent_yt_videos),
        len(daily_news_articles),
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    total_races_locked = 0
    exotic_skip_counts = {"exacta": 0, "trifecta": 0, "first4": 0}
    exotic_active_counts = {"exacta": 0, "trifecta": 0, "first4": 0}

    for meeting in meetings:
        slug = meeting["meeting_slug"]
        meeting_doc_id = f"{date_str}_{slug}"
        logger.info("Phase A — %s (%s, %s): %d races", meeting["display_name"], meeting["state"], meeting["tier"], len(meeting["races"]))

        weather = weather_src.fetch_track_weather(meeting["track_meta"])
        manual_yt_urls = load_configured_youtube_urls(date_str, slug, firestore_config=yt_fs_config)

        blind_events: List[Dict[str, Any]] = []
        official_after_lock: Dict[str, Dict[str, Any]] = {}
        summary_map: Dict[str, Dict[str, Any]] = {}
        rail_position = "True"

        for r_summary in sorted(meeting["races"], key=lambda x: int(x.get("race_number") or 0)):
            race_id = r_summary["race_id"]
            if not race_id:
                continue
            raw_ev = ladbrokes.fetch_race_event(race_id)
            # Keep official post-race results strictly isolated until AFTER Race N's picks are locked
            official_after_lock[race_id] = {
                "results": raw_ev.get("results") or [],
                "dividends": raw_ev.get("dividends") or {},
                "status": raw_ev.get("status") or "Final",
            }
            ev = scrub_event_blind(raw_ev, race_date_str=date_str)

            rail_position = ev.get("rail_position") or rail_position
            ev["date"] = date_str
            ev["meeting_slug"] = slug
            ev["meeting_name"] = meeting["display_name"]
            ev["state"] = meeting["state"]
            ev["tier"] = meeting["tier"]
            ev["weather"] = weather
            ev["track_meta"] = meeting["track_meta"]
            summary_map[race_id] = r_summary
            blind_events.append(ev)

        blind_events.sort(key=lambda x: int(x.get("race_number") or 0))

        all_runner_names = [
            r.get("name") or ""
            for ev in blind_events
            for r in (ev.get("runners") or [])
            if not r.get("is_scratched")
        ]
        # Pre-Stewards Comments strictly filtered to incidents dated < date_str
        nsw_checked, pre_stewards_map = nsw_ff.fetch_meeting_pre_stewards(
            date_str=date_str,
            meeting_name=meeting["name"],
            state=meeting["state"],
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["display_name"]],
        )
        blog_notes_map = parse_ladbrokes_blog_notes(ladbrokes_blog_html, all_runner_names)
        archived_rss, archived_yt = load_archived_pre_race_intel(store, date_str, slug, cutoff_utc=yt_cutoff_utc)
        cached_yt_sentiments, cached_yt_ids = load_archived_youtube_sentiments(store, date_str, slug, cutoff_utc=yt_cutoff_utc)
        merged_yt_pool = list(recent_yt_videos) + [
            v for v in archived_yt if v.get("video_id") not in {x.get("video_id") for x in recent_yt_videos}
        ]
        yt_urls, yt_meta_text = yt_discovery.fetch_meeting_transcript(
            recent_videos=merged_yt_pool,
            meeting_name=meeting["display_name"],
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["name"]],
            extra_urls=manual_yt_urls,
            runner_names=all_runner_names,
            cutoff_utc=yt_cutoff_utc,
            lookback_hours=max(yt_lookback_hours, 72.0),
            historical=True,
        )
        new_yt_sentiments, newly_extracted_yt_ids = gemini.extract_youtube_runner_sentiments(
            meeting_name=meeting["display_name"],
            video_records=yt_discovery.last_matched_videos,
            runner_names=all_runner_names,
            already_extracted_ids=cached_yt_ids,
        )
        yt_runner_sentiments = {**cached_yt_sentiments, **new_yt_sentiments}
        yt_sentiment_text = format_youtube_sentiments_text(yt_runner_sentiments)
        yt_transcript = "\n\n".join(part for part in (yt_sentiment_text, yt_meta_text) if part)

        news_urls, news_intel = news_rss.fetch_meeting_news(
            daily_articles=daily_news_articles,
            meeting_name=meeting["display_name"],
            aliases=(meeting.get("track_meta") or {}).get("aliases") or [meeting["name"]],
            runner_names=all_runner_names,
            cutoff_utc=yt_cutoff_utc,
            lookback_hours=max(yt_lookback_hours, 72.0),
            historical=True,
            archived_articles=archived_rss,
        )
        archive_pre_race_intel(
            store=store,
            date_str=date_str,
            meeting_slug=slug,
            meeting_name=meeting["display_name"],
            cutoff_utc=yt_cutoff_utc,
            rss_articles=news_rss.last_matched_articles,
            yt_videos=yt_discovery.last_matched_videos,
            yt_runner_sentiments=yt_runner_sentiments,
            yt_extracted_video_ids=newly_extracted_yt_ids,
        )

        # Sequential Race-by-Race (R1 -> RN) Blind Selection & Progressive Track Bias Loop:
        # Race N sees ONLY already-completed races 1..(N-1) at this venue (R1 starts at neutral 5.0),
        # resetting across mid-meeting Dry <-> Wet track transitions.
        completed_for_bias: List[Dict[str, Any]] = []
        meeting_races: List[Dict[str, Any]] = []
        gemini_updated_total = 0
        last_gemini_model = None

        for ev in blind_events:
            race_id = ev["race_id"]
            race_num = int(ev.get("race_number") or 0)
            r_summary = summary_map.get(race_id, {})

            # 1) Progressive current_meeting_bias strictly from completed races 1..(N-1)
            progressive_bias = compute_meeting_bias(
                completed_for_bias,
                current_track_condition=ev.get("track_condition") or ev.get("track_condition_band"),
            )

            # 2) Attach pre-race zero-key enrichments and run 25-point baseline scoring on scrubbed Race N
            attach_enrichment_to_runners(
                ev.get("runners") or [],
                trials_by_horse=nsw_trials_by_horse,
                pre_stewards_by_horse=pre_stewards_map,
                blog_notes_by_horse=blog_notes_map,
                nsw_freefields_checked=nsw_checked,
            )
            ev["scored_runners"] = score_race_23pt(
                ev,
                meeting["track_meta"],
                weather,
                meeting_bias=progressive_bias,
                youtube_transcript=yt_transcript,
                news_intel=news_intel,
                youtube_runner_sentiments=yt_runner_sentiments,
            )

            # 3) Run Gemini strictly on scrubbed Race N + progressive_bias from 1..(N-1)
            ai_meta = gemini.analyze_meeting_batch(
                meeting_name=meeting["display_name"],
                weather=weather,
                meeting_bias=progressive_bias,
                races=[ev],
                youtube_transcript=yt_transcript,
                news_intel=news_intel,
            )
            gemini_updated_total += int(ai_meta.get("races_updated") or 0)
            if ai_meta.get("model"):
                last_gemini_model = ai_meta["model"]

            # 4) Price Race N (progressive SRM haircuts/min odds + $1 official exotic div gates) & LOCK in Firestore
            pricing = price_and_generate_bets(ev)
            for ek in ("exacta", "trifecta", "first4"):
                ex = (pricing.get("exotics") or {}).get(ek)
                if ex:
                    if ex.get("skipped"):
                        exotic_skip_counts[ek] += 1
                    else:
                        exotic_active_counts[ek] += 1

            race_doc = {
                "race_id": race_id,
                "date": date_str,
                "model_version": resolve_model_version_for_date(date_str),
                "meeting_id": meeting["meeting_id"],
                "meeting_slug": slug,
                "meeting_name": meeting["display_name"],
                "state": meeting["state"],
                "tier": meeting["tier"],
                "meeting_tier": meeting["tier"],
                "race_number": race_num,
                "name": ev["name"],
                "status": "Open",
                "advertised_start": ev["advertised_start"] or r_summary.get("start_time") or "",
                "distance": ev["distance"],
                "distance_band": ev["distance_band"],
                "track_condition": ev["track_condition"],
                "track_condition_band": ev["track_condition_band"],
                "rail_position": ev["rail_position"],
                "track_direction": ev["track_direction"] or meeting["track_meta"].get("turning"),
                "track_home_straight": ev["track_home_straight"] or meeting["track_meta"].get("home_straight_m"),
                "weather": weather,
                "meeting_bias": progressive_bias,
                "race_comment": ev.get("race_comment") or "",
                "prize_money": ev["prize_money"],
                "positions_paid": ev["positions_paid"],
                "scored_runners": ev["scored_runners"],
                "win_selection": pricing["win_selection"],
                "top_10": pricing["top_10"],
                "srm_combos": pricing["srm_combos"],
                "exotics": pricing["exotics"],
                "results": [],
                "dividends": {},
                "baseline_analyzed": True,
                "baseline_analyzed_at": now_iso,
                "pre_jump_analyzed": True,
                "pre_jump_stage": "final",
                "pre_jump_analyzed_at": now_iso,
                "settled": False,
                "ai_summary": ev.get("ai_summary") or "",
                "ai_model": ev.get("ai_model"),
                "youtube_urls_used": yt_urls,
                "news_urls_used": news_urls,
                "blind_rebuild": True,
                "ingested_at": now_iso,
                "updated_at": now_iso,
            }
            store.set_doc("races", race_id, race_doc, merge=False)
            meeting_races.append(race_doc)
            total_races_locked += 1

            logger.info(
                "Locked %s R%d (prior bias sample=%d: %s) -> #1 %s",
                meeting["display_name"],
                race_num,
                progressive_bias["sample_size"],
                progressive_bias["summary"],
                (pricing.get("win_selection") or {}).get("name", "?"),
            )

            # 5) ONLY AFTER Race N's selections are locked in Firestore, attach Race N's official
            #    finishing order to completed_for_bias so it informs Race N+1 with zero hindsight bias.
            off = official_after_lock.get(race_id) or {}
            if off.get("results"):
                completed_for_bias.append(
                    {
                        "race_id": race_id,
                        "race_number": race_num,
                        "track_condition": ev["track_condition"],
                        "track_condition_band": ev["track_condition_band"],
                        "scored_runners": ev["scored_runners"],
                        "results": off["results"],
                    }
                )

        logger.info(
            "Phase A sequential Gemini complete for %s: model=%s, races_updated=%d/%d | Final day bias: %s",
            meeting["display_name"],
            last_gemini_model,
            gemini_updated_total,
            len(blind_events),
            compute_meeting_bias(completed_for_bias)["summary"],
        )

        quaddie_ticket = build_meeting_quaddie(meeting, meeting_races)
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
            "total_prize_money": meeting.get("total_prize_money") or sum(float(r.get("prize_money") or 0.0) for r in meeting_races),
            "max_race_prize_money": meeting.get("max_race_prize_money") or max((float(r.get("prize_money") or 0.0) for r in meeting_races), default=0.0),
            "track_condition": meeting["track_condition"],
            "track_condition_band": meeting["track_condition_band"],
            "rail_position": rail_position,
            "quaddie_races": meeting["quaddie_races"],
            "quaddie_ticket": quaddie_ticket,
            "weather": weather,
            "track_meta": meeting["track_meta"],
            "meeting_bias": compute_meeting_bias(completed_for_bias),
            "race_count": len(meeting_races),
            "race_ids": [r["race_id"] for r in meeting_races],
            "blind_rebuild": True,
            "updated_at": now_iso,
        }
        store.set_doc("meetings", meeting_doc_id, meeting_doc, merge=False)

    logger.info(
        "Phase A COMPLETE & LOCKED for %s: %d meetings, %d races | Active exotics=%s | Skipped low-payout exotics=%s",
        date_str,
        len(meetings),
        total_races_locked,
        exotic_active_counts,
        exotic_skip_counts,
    )

    # PHASE B: Attach official Ladbrokes finishing orders/dividends & settle all races + Quaddies
    logger.info("=== PHASE B: Official Post-Race Result Attachment & Settlement for %s ===", date_str)
    run_settlement_for_date(date_str, store=store, http=http)
    _log_global_firestore_audit(store)
    logger.info("=== Blind Two-Phase Rebuild Complete for %s ===", date_str)


def _log_global_firestore_audit(store: FirestoreStore) -> None:
    """Log overall Firestore Coverage Audit (0 Missing check), 25-factor LIVE Coverage %, and 9-strategy POT%."""
    try:
        from pipeline.src.engine.scorer_23pt import load_factor_weights

        meetings = store.list_collection("meetings", limit=1000)
        races = store.list_collection("races", limit=2000)
        settlements = store.list_collection("settlements", limit=2000)
        intel_docs = store.list_collection("pre_race_intel", limit=1000)

        settled_race_ids = {s.get("race_id") for s in settlements if s.get("kind") == "race" and s.get("race_id")}
        settled_quaddie_keys = {
            f"{s.get('date')}_{s.get('meeting_slug')}" for s in settlements if s.get("kind") == "quaddie"
        }

        tracked_finished = 0
        tracked_settled = 0
        missing_races = []
        race_by_id = {}
        for r in races:
            rid = r.get("race_id")
            if rid:
                race_by_id[rid] = r
            is_tracked = bool(r.get("pre_jump_analyzed") or r.get("baseline_analyzed"))
            st = (r.get("status") or "").lower()
            is_finished = st != "abandoned" and (
                bool(r.get("settled")) or st in ("final", "settled", "closed", "paying") or bool(r.get("results"))
            )
            if is_tracked and is_finished:
                tracked_finished += 1
                if rid in settled_race_ids:
                    tracked_settled += 1
                else:
                    missing_races.append(f"{r.get('meeting_name')} R{r.get('race_number')} ({r.get('date')})")

        q_eligible = 0
        q_settled = 0
        missing_q = []
        for m in meetings:
            mkey = f"{m.get('date')}_{m.get('meeting_slug')}"
            has_q = mkey in settled_quaddie_keys
            legs = (m.get("quaddie_ticket") or {}).get("legs") or []
            all4 = len(legs) == 4 and all(
                bool(
                    (race_by_id.get(lg.get("race_id")) or {}).get("settled")
                    or (race_by_id.get(lg.get("race_id")) or {}).get("results")
                )
                for lg in legs
            )
            if all4 or has_q:
                q_eligible += 1
                if has_q:
                    q_settled += 1
                else:
                    missing_q.append(f"{m.get('display_name') or m.get('name')} ({m.get('date')})")

        logger.info(
            "AUDIT_SUMMARY | Tracked Races Settled: %d/%d | Quaddies Settled: %d/%d | Missing: %d (races=%s, quaddies=%s) | pre_race_intel docs: %d",
            tracked_settled,
            tracked_finished,
            q_settled,
            q_eligible,
            len(missing_races) + len(missing_q),
            missing_races[:5],
            missing_q[:5],
            len(intel_docs),
        )

        # 25-Factor Populated % + Non-Neutral (!= 5.0) % + 9-Strategy POT% breakdown
        factors = load_factor_weights().get("factors") or []
        f_pop_counts = {f["key"]: 0 for f in factors}
        f_live_counts = {f["key"]: 0 for f in factors}
        eligible_factor_races = 0
        win_skipped_count = 0

        buckets = {
            k: {"bets": 0, "wins": 0, "staked": 0.0, "ret": 0.0}
            for k in ("win_all", "win_overlay", "srm_2leg", "srm_3leg", "srm_4leg", "exacta", "trifecta", "first4", "quaddie")
        }

        def _add(k: str, stake: float, won: bool, ret: float) -> None:
            if stake <= 0:
                return
            b = buckets[k]
            b["bets"] += 1
            if won:
                b["wins"] += 1
            b["staked"] += stake
            b["ret"] += ret

        for s in settlements:
            wa = s.get("win_all")
            w_void = False
            if isinstance(wa, dict):
                w_void = bool(wa.get("void") or wa.get("scratched") or float(wa.get("stake") or 0) <= 0 or wa.get("finish_position") is None)
                if not w_void and not wa.get("skipped"):
                    _add("win_all", float(wa["stake"]), bool(wa.get("won")), float(wa.get("return") or 0.0))
                    wo = s.get("win_overlay")
                    if isinstance(wo, dict) and not wo.get("void") and not wo.get("skipped") and float(wo.get("stake") or 0) > 0:
                        _add("win_overlay", float(wo["stake"]), bool(wo.get("won")), float(wo.get("return") or 0.0))
            elif s.get("win_skipped_reason"):
                win_skipped_count += 1

            # Count 25-factor coverage across all settled non-void race docs (including skipped odds-on races!)
            if s.get("kind") == "race" and not w_void:
                fscores = s.get("top_runner_factor_scores") or {}
                fpop = s.get("top_runner_factor_populated") or {}
                if isinstance(fscores, dict) and (fscores or fpop):
                    eligible_factor_races += 1
                    for f in factors:
                        fk = f["key"]
                        sc = fscores.get(fk)
                        is_non_neutral = isinstance(sc, (int, float)) and abs(float(sc) - 5.0) > 1e-6
                        if is_non_neutral:
                            f_live_counts[fk] += 1
                        if isinstance(fpop, dict) and fk in fpop:
                            if bool(fpop[fk]):
                                f_pop_counts[fk] += 1
                        elif is_non_neutral:
                            f_pop_counts[fk] += 1

            for srm in s.get("srm") or []:
                if not isinstance(srm, dict) or srm.get("void") or srm.get("skipped") or float(srm.get("stake") or 0) <= 0:
                    continue
                sk = f"srm_{int(srm.get('leg_count') or 0)}leg"
                if sk in buckets:
                    _add(sk, float(srm["stake"]), bool(srm.get("won")), float(srm.get("return") or 0.0))

            for ek in ("exacta", "trifecta", "first4"):
                ex = s.get(ek)
                if isinstance(ex, dict) and not ex.get("void") and not ex.get("skipped") and float(ex.get("stake") or 0) > 0:
                    _add(ek, float(ex["stake"]), bool(ex.get("won")), float(ex.get("return") or 0.0))

            qd = s.get("quaddie")
            if isinstance(qd, dict) and not qd.get("void") and float(qd.get("stake") or 0) > 0:
                _add("quaddie", float(qd["stake"]), bool(qd.get("won")), float(qd.get("return") or 0.0))

        logger.info("AUDIT_WIN_GATE | Skipped odds-on (< $1.50) Win bets: %d | Factor-eligible races: %d", win_skipped_count, eligible_factor_races)

        for k, b in buckets.items():
            net = round(b["ret"] - b["staked"], 2)
            pot = round((net / b["staked"]) * 100.0, 1) if b["staked"] > 0 else 0.0
            sr = round((b["wins"] / b["bets"]) * 100.0, 1) if b["bets"] > 0 else 0.0
            logger.info(
                "AUDIT_POT | %-12s | bets=%3d | wins=%3d (%5.1f%%) | staked=$%7.2f | ret=$%8.2f | net=%+8.2f | POT=%+6.1f%%",
                k,
                b["bets"],
                b["wins"],
                sr,
                b["staked"],
                b["ret"],
                net,
                pot,
            )

        for f in factors:
            fk = f["key"]
            pcnt = f_pop_counts[fk]
            lcnt = f_live_counts[fk]
            ppct = round((pcnt / eligible_factor_races) * 100.0, 1) if eligible_factor_races > 0 else 0.0
            lpct = round((lcnt / eligible_factor_races) * 100.0, 1) if eligible_factor_races > 0 else 0.0
            logger.info(
                "AUDIT_FACTOR | %-26s | %-40s | pop=%3d/%3d (%5.1f%%) | non_neutral=%3d/%3d (%5.1f%%)",
                fk,
                f["label"],
                pcnt,
                eligible_factor_races,
                ppct,
                lcnt,
                eligible_factor_races,
                lpct,
            )
    except Exception as exc:
        logger.warning("Global Firestore audit summary failed (non-fatal): %s", exc)


def main() -> None:
    parser = argparse.ArgumentParser(description="Strict two-phase bias-free historical date rebuild")
    parser.add_argument("--date", required=False, default=os.environ.get("TARGET_DATE", "2026-11-25").strip())
    parser.add_argument("--yt-cutoff-utc", default=os.environ.get("YT_CUTOFF_UTC", "2026-11-25T01:00:00Z").strip())
    parser.add_argument("--yt-lookback-hours", type=float, default=float(os.environ.get("YT_LOOKBACK_HOURS", "60")))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    run_blind_two_phase_rebuild(
        date_str=args.date,
        yt_cutoff_iso=args.yt_cutoff_utc,
        yt_lookback_hours=args.yt_lookback_hours,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
