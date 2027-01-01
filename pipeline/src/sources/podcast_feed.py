from __future__ import annotations

import email.utils
import hashlib
import html as html_lib
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.youtube_feed import (
    _KNOWN_VENUE_TITLE_MAP,
    _NATIONAL_SHOW_RE,
    _STATE_REGION_PATTERNS,
    _YT_NON_THOROUGHBRED_RE,
    _extract_title_venues_and_states,
    is_major_au_racing_holiday,
    is_post_race_youtube_title,
    is_video_date_compatible,
)

logger = logging.getLogger(__name__)

PODCAST_FEEDS_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "podcast_feeds.json"
MAX_PODCAST_AUDIO_BYTES = 120 * 1024 * 1024  # 120 MB safety cap

_PODCAST_POST_RACE_RE = re.compile(
    r"\b(?:wash[- ]?up|post[- ]?race|full replay|race replay|recapping the weekend|"
    r"we recap|weekend wrap|monday wrap|sunday wrap|gives away tickets|ticket giveaway|"
    r"milestone|full of praise|enormous.*weekend win)\b",
    re.IGNORECASE,
)
_SRT_TIMESTAMP_RE = re.compile(
    r"^\s*(?:\d+\s*$|\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}.*$|"
    r"\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}\.\d{3}.*$|WEBVTT.*$)",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "into", "over", "day",
    "racing", "race", "races", "preview", "tips", "best", "bets", "show", "full",
    "saturday", "sunday", "wednesday", "friday", "thursday", "today", "tomorrow",
    "meeting", "punters", "racenet", "sentrack", "podcast", "tickets", "hold", "all",
}


def load_podcast_feeds_config() -> Dict[str, Any]:
    if not PODCAST_FEEDS_CONFIG_PATH.exists():
        return {"lookback_hours": 72, "max_episodes_per_meeting": 2, "max_duration_seconds": 6000, "feeds": []}
    return json.loads(PODCAST_FEEDS_CONFIG_PATH.read_text(encoding="utf-8"))


def parse_podcast_duration_seconds(raw: Any) -> int:
    if raw is None:
        return 0
    s = str(raw).strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    parts = [p.strip() for p in s.split(":")]
    if all(p.isdigit() for p in parts):
        nums = [int(p) for p in parts]
        if len(nums) == 3:
            return nums[0] * 3600 + nums[1] * 60 + nums[2]
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
    return 0


def make_podcast_cache_key(feed_slug: str, guid: str) -> str:
    """Stable checkpoint/intel key `podcast:<feed_slug>:<guid>`."""
    raw = (guid or "").strip()
    if len(raw) > 96 or any(c in raw for c in ("/", " ", "\n", "\t")):
        short_hash = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        return f"podcast:{feed_slug}:{short_hash}"
    return f"podcast:{feed_slug}:{raw}"


def is_post_race_podcast_title(title: str) -> bool:
    t = re.sub(r"\s+", " ", (title or "")).strip()
    if not t:
        return True
    if _PODCAST_POST_RACE_RE.search(t):
        return True
    # Reuse YouTube post-race / throwback / win-wrap filter, while allowing preview titles that say "The Races WA" etc.
    if is_post_race_youtube_title(t):
        return True
    return False


def _parse_iso_or_rfc2822_utc(raw: str) -> Optional[datetime]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError) as exc:
        logger.debug("Could not parse podcast pubDate %r: %s", raw, exc)
        return None


def parse_podcast_rss_xml(
    xml_text: str,
    feed_cfg: Dict[str, Any],
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Parse a public Podcast RSS XML feed into normalized episode dicts, applying per-feed
    duration bounds, title include/exclude filters, non-thoroughbred filter, and post-race filter.
    """
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("Failed parsing Podcast RSS XML for %s: %s", feed_cfg.get("slug"), exc)
        return []

    slug = str(feed_cfg.get("slug") or "podcast").strip()
    feed_name = str(feed_cfg.get("name") or slug).strip()
    network = str(feed_cfg.get("network") or feed_name).strip()
    min_dur = int(feed_cfg.get("min_duration_seconds") or 60)
    max_dur = int(feed_cfg.get("max_duration_seconds") or 6000)
    inc_re = re.compile(feed_cfg["title_include_regex"], re.IGNORECASE) if feed_cfg.get("title_include_regex") else None
    exc_re = re.compile(feed_cfg["title_exclude_regex"], re.IGNORECASE) if feed_cfg.get("title_exclude_regex") else None

    episodes: List[Dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = re.sub(r"\s+", " ", html_lib.unescape(item.findtext("title") or "")).strip()
        if not title:
            continue
        pub_dt = _parse_iso_or_rfc2822_utc(item.findtext("pubDate") or "")
        if pub_dt is None:
            continue
        if start_utc is not None and pub_dt < start_utc:
            continue
        if end_utc is not None and pub_dt >= end_utc:
            continue

        if exc_re and exc_re.search(title):
            continue
        if inc_re and not inc_re.search(title):
            continue
        if is_post_race_podcast_title(title):
            continue
        if _YT_NON_THOROUGHBRED_RE.search(title):
            continue

        dur_s = 0
        transcript_url = ""
        transcript_type = ""
        for child in item:
            tag = child.tag.lower()
            if tag.endswith("duration") and not dur_s:
                dur_s = parse_podcast_duration_seconds(child.text)
            elif tag.endswith("transcript"):
                cand_u = (child.attrib.get("url") or "").strip()
                cand_t = (child.attrib.get("type") or "").strip().lower()
                if cand_u and (not transcript_url or "srt" in cand_t or "vtt" in cand_t or "plain" in cand_t):
                    transcript_url = cand_u
                    transcript_type = cand_t

        if dur_s > 0 and (dur_s < min_dur or dur_s > max_dur):
            continue

        enc = item.find("enclosure")
        audio_url = (enc.attrib.get("url") or "").strip() if enc is not None else ""
        if not transcript_url and not audio_url:
            continue

        raw_guid = (item.findtext("guid") or audio_url or title).strip()
        raw_desc = _HTML_TAG_RE.sub(" ", html_lib.unescape(item.findtext("description") or ""))
        desc = re.sub(r"\s+", " ", raw_desc).strip()[:1600]
        cache_key = make_podcast_cache_key(slug, raw_guid)

        episodes.append(
            {
                "cache_key": cache_key,
                "guid": raw_guid,
                "feed_slug": slug,
                "feed_name": feed_name,
                "channel": f"{feed_name} ({network})" if network.lower() not in feed_name.lower() else feed_name,
                "network": network,
                "title": title[:220],
                "description": desc,
                "published_at": pub_dt.isoformat(),
                "duration_seconds": dur_s,
                "audio_url": audio_url,
                "transcript_url": transcript_url,
                "transcript_type": transcript_type,
                "has_transcript": bool(transcript_url),
                "state_scope": list(feed_cfg.get("state_scope") or []),
                "national_saturday_metro": bool(feed_cfg.get("national_saturday_metro")),
                "saturday_state_metro": bool(feed_cfg.get("saturday_state_metro")),
                "youtube_twin_channels": list(feed_cfg.get("youtube_twin_channels") or []),
                "lookback_hours": float(feed_cfg.get("lookback_hours") or 72.0),
            }
        )
    return episodes


def _significant_title_tokens(text: str) -> Set[str]:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    return {t for t in cleaned.split() if len(t) >= 4 and t not in _STOPWORDS}


def is_duplicate_of_youtube(
    episode: Dict[str, Any],
    youtube_videos: List[Dict[str, Any]],
    max_hours_apart: float = 36.0,
) -> Optional[str]:
    """
    Detect if a Podcast RSS episode is an identical cross-posted twin of a YouTube video
    already present in `cached=True` YouTube docs or succeeded YouTube checkpoints.
    Returns the matching YouTube `video_id` if duplicate, else None.
    """
    twin_channels = {c.strip().lower() for c in (episode.get("youtube_twin_channels") or []) if c}
    if not twin_channels or not youtube_videos:
        return None
    ep_dt = _parse_iso_or_rfc2822_utc(str(episode.get("published_at") or ""))
    if ep_dt is None:
        return None
    ep_title = str(episode.get("title") or "")
    ep_tokens = _significant_title_tokens(ep_title)
    ep_venues, _ = _extract_title_venues_and_states(ep_title)
    ep_venue_set = set(ep_venues)

    for yv in youtube_videos:
        if not isinstance(yv, dict):
            continue
        yt_ch = str(yv.get("channel") or "").strip().lower()
        if yt_ch not in twin_channels:
            continue
        yt_dt = _parse_iso_or_rfc2822_utc(str(yv.get("published_at") or ""))
        if yt_dt is None:
            continue
        if abs((ep_dt - yt_dt).total_seconds()) > max_hours_apart * 3600.0:
            continue

        yt_title = str(yv.get("title") or "")
        yt_tokens = _significant_title_tokens(yt_title)
        yt_venues, _ = _extract_title_venues_and_states(yt_title)
        shared_tokens = ep_tokens & yt_tokens
        shared_venues = ep_venue_set & set(yt_venues)

        # Prevent a short (<5m) YouTube jockey/best-bet clip from suppressing a 20m+ full podcast episode
        ep_dur = int(episode.get("duration_seconds") or 0)
        yt_dur = int(yv.get("duration_seconds") or yv.get("duration_sec") or 0)
        if ep_dur >= 900 and 0 < yt_dur < 300 and len(shared_tokens) < 4:
            continue

        # Match if titles share >= 2 meaningful keywords OR share a venue + >= 1 keyword (e.g. Winterbottom / Sandown / Ballarat)
        if len(shared_tokens) >= 2 or (shared_venues and (len(shared_tokens) >= 1 or ep_title.lower()[:25] == yt_title.lower()[:25])):
            return str(yv.get("video_id") or "")
    return None


def clean_podcast_transcript_text(raw_text: str, content_type: str = "", max_chars: int = 85000) -> str:
    """Strip SRT/VTT timestamps, HTML tags, or JSON wrappers into clean spoken text for Gemini."""
    if not raw_text:
        return ""
    ct = (content_type or "").lower()
    text = raw_text
    if "json" in ct or text.lstrip().startswith("{"):
        try:
            obj = json.loads(text)
            segs = obj.get("segments") or obj.get("transcript") or []
            if isinstance(segs, list):
                text = " ".join(str(s.get("body") or s.get("text") or "") for s in segs if isinstance(s, dict))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.debug("Podcast transcript JSON parse fallback to text: %s", exc)
    if "html" in ct or "<p" in text[:400].lower() or "<div" in text[:400].lower():
        text = _HTML_TAG_RE.sub(" ", html_lib.unescape(text))
    else:
        lines: List[str] = []
        for ln in text.splitlines():
            if _SRT_TIMESTAMP_RE.match(ln):
                continue
            s = _HTML_TAG_RE.sub(" ", html_lib.unescape(ln)).strip()
            if s:
                lines.append(s)
        text = " ".join(lines)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def fetch_podcast_transcript_text(
    transcript_url: str,
    content_type: str = "",
    timeout: float = 20.0,
) -> str:
    if not transcript_url:
        return ""
    try:
        r = requests.get(
            transcript_url,
            headers={"User-Agent": "TurfEdgeAU/1.0 (+https://github.com/julianlily8/turfedge-au)"},
            timeout=timeout,
        )
        if r.status_code != 200 or not r.text:
            return ""
        return clean_podcast_transcript_text(r.text, content_type=content_type or r.headers.get("Content-Type", ""))
    except Exception as exc:
        logger.warning("Failed fetching podcast transcript %s: %s", transcript_url, exc)
        return ""


def download_podcast_audio(audio_url: str, dest_path: Path, timeout: float = 60.0) -> Optional[Path]:
    """Stream MP3 audio to `dest_path` (strictly capped at MAX_PODCAST_AUDIO_BYTES)."""
    if not audio_url:
        return None
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(
            audio_url,
            headers={"User-Agent": "TurfEdgeAU/1.0 (+https://github.com/julianlily8/turfedge-au)"},
            stream=True,
            timeout=timeout,
        ) as resp:
            if resp.status_code != 200:
                logger.warning("Podcast audio download HTTP %d for %s", resp.status_code, audio_url)
                return None
            total = 0
            with open(dest_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=131072):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_PODCAST_AUDIO_BYTES:
                        logger.warning("Podcast audio exceeded %d MB cap; aborting %s", MAX_PODCAST_AUDIO_BYTES // (1024 * 1024), audio_url)
                        return None
                    f.write(chunk)
        return dest_path if dest_path.exists() and dest_path.stat().st_size > 1024 else None
    except Exception as exc:
        logger.warning("Podcast audio download failed for %s: %s", audio_url, exc)
        if dest_path.exists():
            try:
                dest_path.unlink()
            except OSError:
                pass
        return None


def match_podcasts_to_meeting(
    episodes: List[Dict[str, Any]],
    meeting_name: str,
    cutoff_utc: datetime,
    aliases: Optional[List[str]] = None,
    max_episodes: int = 3,
    target_date_str: Optional[str] = None,
    state: Optional[str] = None,
    tier: Optional[str] = None,
    existing_youtube_videos: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Match strictly pre-cutoff (`pubDate < cutoff_utc`) Podcast RSS episodes to a meeting with:
      - Zero lookahead (`pubDate < cutoff_utc` and inside per-feed lookback window),
      - Strict venue/state collision guard (e.g., NSW 'Warwick Farm' never matches QLD 'Warwick'),
      - Cross-source YouTube ↔ Podcast twin deduplication, and
      - Distinct-feed source balance (at most 1 episode per feed per meeting, preferring venue-named & transcript feeds).
    """
    terms = [c.strip() for c in ([meeting_name] + list(aliases or [])) if c and len(c.strip()) >= 4]
    unique_terms = sorted(set(terms), key=len, reverse=True)
    if not unique_terms:
        return []

    patterns = [re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE) for t in unique_terms]
    meeting_blob = " ".join(unique_terms).lower()
    st_up = (state or "").strip().upper()
    tier_l = (tier or "").strip().lower()
    is_metro = tier_l == "metro"
    is_metro_or_feature = tier_l in ("metro", "country feature")

    target_d = None
    target_wd: Optional[int] = None
    if target_date_str:
        try:
            target_d = datetime.strptime(target_date_str[:10], "%Y-%m-%d").date()
            target_wd = target_d.weekday()
        except ValueError:
            target_d = None
            target_wd = None
    is_saturday = (
        (target_wd == 5 or is_major_au_racing_holiday(target_d))
        if target_d is not None
        else True
    )

    cutoff_utc = cutoff_utc.astimezone(timezone.utc)
    yt_list = list(existing_youtube_videos or [])

    scored_candidates: List[Tuple[Tuple[int, int, str], Dict[str, Any]]] = []
    seen_keys: Set[str] = set()
    for ep in episodes:
        ckey = str(ep.get("cache_key") or "")
        if not ckey or ckey in seen_keys:
            continue
        pub_dt = _parse_iso_or_rfc2822_utc(str(ep.get("published_at") or ""))
        if pub_dt is None or pub_dt >= cutoff_utc:
            continue
        lb_hours = float(ep.get("lookback_hours") or 72.0)
        if pub_dt < cutoff_utc - timedelta(hours=lb_hours):
            continue

        title = str(ep.get("title") or "")
        desc = str(ep.get("description") or "")
        if is_post_race_podcast_title(title) or _YT_NON_THOROUGHBRED_RE.search(title):
            continue
        if not is_video_date_compatible({"title": title, "published_at": ep.get("published_at")}, target_date_str):
            continue

        # Feed-level state scope guard (e.g. RSN -> VIC, The Races WA -> WA)
        feed_states = [s.upper() for s in (ep.get("state_scope") or []) if s]
        if feed_states and st_up and st_up not in feed_states:
            continue

        # Cross-source YouTube twin deduplication
        if yt_list and is_duplicate_of_youtube(ep, yt_list):
            continue

        title_venues, title_states = _extract_title_venues_and_states(title)
        title_venue_hit = any(p.search(title) for p in patterns) or any(
            tv in meeting_blob or (tv == "kembla grange" and "illawarra" in meeting_blob)
            for tv in title_venues
        )
        # Marquee race name mapping (The Ingham / Festival Stakes -> Randwick/Rosehill NSW; Gold Rush -> Ascot WA; Vic Magic Millions -> Sandown/VIC)
        t_low = title.lower()
        if "the ingham" in t_low and "randwick" in meeting_blob and st_up == "NSW":
            title_venue_hit = True
            if "randwick" not in title_venues:
                title_venues.append("randwick")
            if "NSW" not in title_states:
                title_states.append("NSW")
        elif "festival stakes" in t_low and "rosehill" in meeting_blob and st_up == "NSW":
            title_venue_hit = True
            if "rosehill" not in title_venues:
                title_venues.append("rosehill")
            if "NSW" not in title_states:
                title_states.append("NSW")
        elif "gold rush" in t_low and "ascot" in meeting_blob and st_up == "WA":
            title_venue_hit = True
            if "ascot" not in title_venues:
                title_venues.append("ascot")
            if "WA" not in title_states:
                title_states.append("WA")
        elif "vic magic millions" in t_low and st_up == "VIC" and is_metro_or_feature and is_saturday:
            title_venue_hit = True
            if "VIC" not in title_states:
                title_states.append("VIC")

        desc_venue_hit = any(p.search(desc) for p in patterns)
        is_national = bool(ep.get("national_saturday_metro")) and (
            bool(_NATIONAL_SHOW_RE.search(title))
            or bool(re.search(r"\b(?:race card|hold all tickets|out the gate)\b", title, re.IGNORECASE))
        )
        is_sat_state_metro = (
            bool(ep.get("saturday_state_metro"))
            and is_metro_or_feature
            and is_saturday
            and (not feed_states or st_up in feed_states)
        )

        matched = False
        priority = 0
        if title_venue_hit:
            # Guard state consistency (e.g., NSW 'Warwick Farm' never matches QLD 'Warwick')
            if title_states and st_up and st_up not in title_states:
                continue
            matched = True
            priority = 12
        elif title_venues:
            # Title explicitly names other venue(s) — only allow if national multi-venue show on Saturday Metro
            if is_national and is_metro and is_saturday:
                matched = True
                priority = 6
            else:
                continue
        elif title_states:
            if st_up in title_states and (is_metro_or_feature or desc_venue_hit):
                matched = True
                priority = 9
            elif is_national and is_metro and is_saturday:
                matched = True
                priority = 5
            else:
                continue
        elif is_sat_state_metro:
            matched = True
            priority = 10
        elif desc_venue_hit and (not feed_states or st_up in feed_states):
            matched = True
            priority = 7
        elif is_national and is_metro and is_saturday:
            matched = True
            priority = 5

        if not matched:
            continue

        tr_bonus = 2 if ep.get("has_transcript") else 0
        seen_keys.add(ckey)
        scored_candidates.append(((priority + tr_bonus, 1 if ep.get("has_transcript") else 0, str(ep.get("published_at") or "")), ep))

    scored_candidates.sort(key=lambda x: x[0], reverse=True)

    # Source balance: at most 1 episode per feed_slug per meeting so one chatty feed never crowds out flagship shows
    selected: List[Dict[str, Any]] = []
    used_feeds: Set[str] = set()
    for _, ep in scored_candidates:
        fs = str(ep.get("feed_slug") or "")
        if fs in used_feeds:
            continue
        selected.append(ep)
        used_feeds.add(fs)
        if len(selected) >= max_episodes:
            break
    return selected


class PodcastFeedDiscovery:
    """Public Podcast RSS discovery & transcript/audio fetcher across verified Australian racing podcasts."""

    def __init__(self, http: Optional[PoliteHttpClient] = None) -> None:
        self.http = http or PoliteHttpClient(min_delay_seconds=3.0, max_retries=1, timeout_seconds=25.0)
        self.cfg = load_podcast_feeds_config()
        self.last_matched_episodes: List[Dict[str, Any]] = []

    def fetch_recent_episodes(
        self,
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        now_utc: Optional[datetime] = None,
        lookback_hours: Optional[float] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        """Fetch all enabled public Podcast RSS feeds and return (episodes, per_feed_stats)."""
        anchor = (end_utc or now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        default_lb = float(lookback_hours if lookback_hours is not None else self.cfg.get("lookback_hours", 72))
        all_eps: List[Dict[str, Any]] = []
        stats: Dict[str, Dict[str, Any]] = {}

        for fcfg in self.cfg.get("feeds") or []:
            slug = str(fcfg.get("slug") or "")
            if not fcfg.get("enabled", True):
                stats[slug] = {"name": fcfg.get("name"), "enabled": False, "http_status": None, "episodes": 0}
                continue
            url = str(fcfg.get("rss_url") or "").strip()
            if not url:
                continue
            lb = max(default_lb, float(fcfg.get("lookback_hours") or default_lb))
            s_utc = start_utc.astimezone(timezone.utc) if start_utc is not None else (anchor - timedelta(hours=lb))
            try:
                resp = self.http.get(
                    url,
                    headers={"User-Agent": "TurfEdgeAU/1.0 (+https://github.com/julianlily8/turfedge-au)"},
                    allow_404=True,
                )
                status = resp.status_code if resp is not None else 404
                eps = parse_podcast_rss_xml(resp.text, fcfg, start_utc=s_utc, end_utc=anchor) if (resp is not None and status == 200) else []
            except Exception as exc:
                logger.warning("Podcast RSS fetch failed for %s (%s): %s", slug, url, exc)
                status = getattr(getattr(exc, "response", None), "status_code", 0) or 0
                eps = []
            all_eps.extend(eps)
            stats[slug] = {
                "name": fcfg.get("name"),
                "rss_url": url,
                "enabled": True,
                "http_status": status,
                "episodes": len(eps),
                "transcript_count": sum(1 for e in eps if e.get("has_transcript")),
                "mp3_only_count": sum(1 for e in eps if not e.get("has_transcript")),
            }
            logger.info(
                "Podcast RSS [%s]: HTTP %s | %d eligible episode(s) (%d transcript, %d mp3)",
                fcfg.get("name"),
                status,
                len(eps),
                stats[slug]["transcript_count"],
                stats[slug]["mp3_only_count"],
            )

        all_eps.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
        return all_eps, stats
