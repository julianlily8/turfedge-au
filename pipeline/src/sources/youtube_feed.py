from __future__ import annotations

import email.utils
import hashlib
import html
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import requests

from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.youtube import (
    MAX_YOUTUBE_DURATION_SECONDS,
    canonical_youtube_url,
    extract_video_id,
    fetch_transcripts_for_urls,
    parse_iso8601_duration_seconds,
)

logger = logging.getLogger(__name__)

YOUTUBE_DATA_API_BASE = "https://www.googleapis.com/youtube/v3"
CHANNELS_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "youtube_channels.json"
ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}

_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:"
    r"(?:✅|📲|🔗|👉)?\s*(?:subscribe|follow us|stay up to date|like .+ on facebook|"
    r"visit .+|check out .+|stream .+|instagram:|tiktok:|facebook:|twitter:|x:|spotify:|apple podcasts:|"
    r"think\.\s*is this a bet|for free and confidential support|gamble responsibly|chances are you)"
    r"|https?://\S+$"
    r")",
    re.IGNORECASE,
)

_YT_POST_RACE_PHRASES = (
    "wins the",
    "results",
    "replays",
    "stewards report",
    "post-race",
    "post race",
    "wins at",
    "takes out",
    "claims the",
    "full replay",
    "race replay",
)
_YT_POST_RACE_WORD_RE = re.compile(r"\b(?:result|results|replay|replays|review|stewards|winner|won)\b", re.IGNORECASE)
_YT_NON_THOROUGHBRED_RE = re.compile(
    r"\b(?:speedway|super rods?|supercars?|sandown 500|motogp|rally|drift|kart|nrl|afl|cricket|tennis|"
    r"greyhound|harness|trot|pacer|pacers|football|soccer|premier league|efl|coventry|match preview|"
    r"nyra|aqueduct|saratoga|churchill downs|gulfstream|remsen stakes|chad brown|belmont at the big a)\b",
    re.IGNORECASE,
)
_YT_RACING_CONTEXT_RE = re.compile(
    r"\b(?:racing|tips|preview|best bets|quaddie|form|trackwork|stakes|cup|handicap|maiden|get on|analyser|sky racing|racing\.com|punters|racenet|sentrack|betfair|rsn|tab|racing nsw|racing victoria|horse)\b",
    re.IGNORECASE,
)
_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def parse_venue_youtube_google_rss(
    xml_text: str,
    meeting_name: str,
    cutoff_utc: datetime,
    lookback_hours: float = 72.0,
) -> List[Dict[str, Any]]:
    """
    Parse Google News `site:youtube.com` RSS for venue-level racing preview videos,
    strictly enforcing pubDate < cutoff_utc, non-post-race titles, and thoroughbred racing context.
    """
    if not xml_text or not xml_text.strip():
        return []
    cutoff_utc = cutoff_utc.astimezone(timezone.utc)
    lower_bound = cutoff_utc - timedelta(hours=lookback_hours)

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    out: List[Dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = _HTML_TAG_STRIP_RE.sub(" ", html.unescape(item.findtext("title") or "")).strip()
        title = re.sub(r"\s+", " ", title)
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = _HTML_TAG_STRIP_RE.sub(" ", html.unescape(item.findtext("description") or "")).strip()
        desc = re.sub(r"\s+", " ", desc)

        if not title or is_post_race_youtube_title(title):
            continue
        if _YT_NON_THOROUGHBRED_RE.search(f"{title} {desc}"):
            continue
        if not _YT_RACING_CONTEXT_RE.search(f"{title} {desc}"):
            continue

        pub_dt = None
        if pub_raw:
            try:
                pub_dt = email.utils.parsedate_to_datetime(pub_raw)
                if pub_dt is not None:
                    if pub_dt.tzinfo is None:
                        pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                    pub_dt = pub_dt.astimezone(timezone.utc)
            except Exception:
                pub_dt = None
        if pub_dt is None or pub_dt >= cutoff_utc or pub_dt < lower_bound:
            continue

        vid = extract_video_id(link) or f"gyt_{hashlib.sha1(title.lower().encode('utf-8')).hexdigest()[:10]}"
        clean_desc = "" if desc.lower().startswith(title.lower()[:35]) else desc[:800]
        out.append(
            {
                "channel": "YouTube Racing Preview",
                "video_id": vid,
                "title": title[:220],
                "description": clean_desc,
                "url": f"https://www.youtube.com/watch?v={vid}" if len(vid) == 11 and not vid.startswith("gyt_") else link,
                "published_at": pub_dt.isoformat(),
            }
        )
    return out


def is_post_race_youtube_title(title: str) -> bool:
    """Return True if a YouTube title looks like a post-race wrap, replay, or review."""
    t = re.sub(r"\s+", " ", (title or "")).strip().lower()
    if not t:
        return True
    if any(p in t for p in _YT_POST_RACE_PHRASES):
        return True
    if _YT_POST_RACE_WORD_RE.search(t):
        return True
    return False


def clean_media_description(raw: str, max_chars: int = 2400) -> str:
    """Clean YouTube <media:description> by dropping boilerplate social/RG footers while keeping tips & timestamps."""
    if not raw:
        return ""
    kept: List[str] = []
    for line in raw.splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s:
            continue
        if _BOILERPLATE_LINE_RE.search(s):
            continue
        # Strip trailing RG blurb appended inline
        s = re.sub(r"\s*THINK\.\s*IS THIS A BET.*$", "", s, flags=re.IGNORECASE).strip()
        if s:
            kept.append(s)
    cleaned = " | ".join(kept)
    return cleaned[:max_chars]


def build_video_metadata_text(video: Dict[str, Any]) -> str:
    """Compose a concise grounded snippet from YouTube Atom XML <title> and <media:description>."""
    channel = (video.get("channel") or "YouTube").strip()
    title = (video.get("title") or "").strip()
    desc = (video.get("description") or "").strip()
    if desc:
        return f"[YouTube {channel} | {title}]: {desc}"
    if title:
        return f"[YouTube {channel} | {title}]"
    return ""


def load_youtube_channels_config() -> Dict[str, Any]:
    if not CHANNELS_CONFIG_PATH.exists():
        return {"lookback_hours": 36, "max_videos_per_meeting": 3, "channels": []}
    return json.loads(CHANNELS_CONFIG_PATH.read_text(encoding="utf-8"))


def parse_youtube_atom_feed(
    xml_text: str,
    channel_name: str,
    now_utc: Optional[datetime] = None,
    lookback_hours: float = 36.0,
    upper_bound_utc: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Parse YouTube public Atom XML feed and return entries published within lookback_hours.
    When upper_bound_utc is supplied (e.g., blind historical replay), strictly excludes any
    video published at or after upper_bound_utc so post-race wraps cannot leak results.
    """
    if not xml_text or not xml_text.strip():
        return []

    anchor_utc = upper_bound_utc or now_utc or datetime.now(timezone.utc)
    cutoff = anchor_utc - timedelta(hours=lookback_hours)

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("Failed parsing YouTube XML feed for %s: %s", channel_name, exc)
        return []

    videos: List[Dict[str, Any]] = []
    for entry in root.findall("atom:entry", ATOM_NS):
        vid_el = entry.find("yt:videoId", ATOM_NS)
        title_el = entry.find("atom:title", ATOM_NS)
        pub_el = entry.find("atom:published", ATOM_NS)
        desc_el = entry.find("media:group/media:description", ATOM_NS)
        if desc_el is None:
            desc_el = entry.find("media:description", ATOM_NS)

        video_id = (vid_el.text or "").strip() if vid_el is not None else ""
        title = (title_el.text or "").strip() if title_el is not None else ""
        pub_raw = (pub_el.text or "").strip() if pub_el is not None else ""
        raw_description = (desc_el.text or "").strip() if desc_el is not None else ""
        description = clean_media_description(raw_description)
        if not video_id or not title:
            continue
        if is_post_race_youtube_title(title):
            continue

        published_dt = None
        if pub_raw:
            try:
                published_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                if published_dt.tzinfo is None:
                    published_dt = published_dt.replace(tzinfo=timezone.utc)
                published_dt = published_dt.astimezone(timezone.utc)
            except Exception:
                published_dt = None

        if published_dt is not None and published_dt < cutoff:
            continue
        if upper_bound_utc is not None:
            if published_dt is None or published_dt >= upper_bound_utc:
                continue

        videos.append(
            {
                "channel": channel_name,
                "video_id": video_id,
                "title": title,
                "description": description,
                "raw_description": raw_description[:2400],
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "published_at": published_dt.isoformat() if published_dt else pub_raw,
            }
        )
    return videos


def channel_id_to_uploads_playlist(channel_id: str) -> str:
    """Convert a YouTube channel ID ('UC...') to its uploads playlist ID ('UU...')."""
    cid = (channel_id or "").strip()
    if cid.startswith("UC") and len(cid) > 2:
        return "UU" + cid[2:]
    return cid


def _parse_iso_utc(raw: str) -> Optional[datetime]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_eligible_preview_duration(duration_seconds: Optional[int], max_seconds: int = MAX_YOUTUBE_DURATION_SECONDS) -> bool:
    """Return True if video duration is unknown or within (0, max_seconds] (<= 30 minutes)."""
    if duration_seconds is None:
        return True
    return 0 < int(duration_seconds) <= int(max_seconds)


def format_youtube_sentiments_text(sentiments: Dict[str, Dict[str, Any]], max_chars: int = 3800) -> str:
    """Format cached native-Gemini YouTube runner sentiment dict into compact grounded text."""
    if not sentiments:
        return ""
    lines: List[str] = []
    for item in sentiments.values():
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        note = (item.get("note") or "").strip()
        ch = (item.get("channel") or "YouTube").strip()
        sc = item.get("score")
        if name and note:
            sc_lbl = f"{float(sc):.1f}/10" if isinstance(sc, (int, float)) else ""
            lines.append(f"[YouTube Audio Sentiment | {ch} | {name} ({sc_lbl})]: {note}")
    return "\n".join(lines)[:max_chars]


def _preview_priority_score(video: Dict[str, Any], venue_patterns: List[re.Pattern]) -> Tuple[int, str]:
    """Score matched preview videos so venue-title & preview/tips videos come first."""
    title = (video.get("title") or "").strip()
    desc = (video.get("description") or "").strip()
    t_low = title.lower()
    score = 0
    if any(p.search(title) for p in venue_patterns):
        score += 10
    elif any(p.search(desc) for p in venue_patterns):
        score += 4
    if any(kw in t_low for kw in ("preview", "tips", "best bet", "quaddie", "get on", "analyser", "form", "race day", "racing")):
        score += 4
    dur = video.get("duration_seconds")
    if isinstance(dur, int) and 60 <= dur <= MAX_YOUTUBE_DURATION_SECONDS:
        score += 2
    return score, str(video.get("published_at") or "")


def match_videos_to_meeting(
    videos: List[Dict[str, Any]],
    meeting_name: str,
    aliases: Optional[List[str]] = None,
    max_videos: int = 3,
) -> List[Dict[str, Any]]:
    """Match feed videos whose title or description contains the meeting name or any venue alias, prioritizing venue/preview titles."""
    terms = []
    for raw in [meeting_name] + list(aliases or []):
        cleaned = (raw or "").strip()
        if cleaned and len(cleaned) >= 4:
            terms.append(cleaned)
    unique_terms = sorted(set(terms), key=len, reverse=True)
    if not unique_terms:
        return []

    patterns = [re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE) for t in unique_terms]
    candidates: List[Dict[str, Any]] = []
    seen_ids = set()
    for v in videos:
        vid = v.get("video_id")
        if not vid or vid in seen_ids:
            continue
        if not is_eligible_preview_duration(v.get("duration_seconds")):
            continue
        searchable = f"{v.get('title') or ''}\n{v.get('description') or ''}"
        if any(p.search(searchable) for p in patterns):
            candidates.append(v)
            seen_ids.add(vid)

    candidates.sort(key=lambda v: _preview_priority_score(v, patterns), reverse=True)
    return candidates[:max_videos]


def extract_runner_relevant_snippets(
    transcript_text: str,
    runner_names: List[str],
    max_total_chars: int = 4800,
    window_chars: int = 240,
) -> str:
    """
    Extract focused snippets around mentioned runner names and 'Race N' cues so
    meeting-level Gemini prompts get high-signal YouTube preview context with zero extra calls.
    """
    text = (transcript_text or "").strip()
    if not text:
        return ""
    if len(text) <= max_total_chars:
        return text

    spans: List[Tuple[int, int]] = []
    lower_text = text.lower()

    for name in runner_names:
        n_clean = (name or "").strip().lower()
        if len(n_clean) < 4:
            continue
        start = 0
        hits = 0
        while hits < 2:
            idx = lower_text.find(n_clean, start)
            if idx == -1:
                break
            spans.append((max(0, idx - window_chars // 2), min(len(text), idx + len(n_clean) + window_chars)))
            start = idx + len(n_clean)
            hits += 1

    # Also capture Race 1..Race 10 headings if runner names didn't match enough
    if len(spans) < 4:
        for m in re.finditer(r"\brace\s+(?:[1-9]|10)\b", lower_text):
            spans.append((max(0, m.start() - 60), min(len(text), m.end() + window_chars)))
            if len(spans) >= 12:
                break

    if not spans:
        return text[:max_total_chars]

    # Merge overlapping spans
    spans.sort()
    merged: List[Tuple[int, int]] = []
    for s, e in spans:
        if not merged or s > merged[-1][1] + 20:
            merged.append((s, e))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))

    chunks = [text[s:e].strip() for s, e in merged]
    combined = " ... ".join(chunks)
    return combined[:max_total_chars]


def match_general_preview_videos(
    videos: List[Dict[str, Any]],
    keywords: List[str],
    exclude_ids: Optional[set] = None,
    max_candidates: int = 4,
) -> List[Dict[str, Any]]:
    """Find general daily preview videos (Best Bets, Racing Preview, Midweek, etc.) via title or <media:description>."""
    exclude_ids = exclude_ids or set()
    kw_lower = [k.lower().strip() for k in keywords if k.strip()]
    out: List[Dict[str, Any]] = []
    seen = set(exclude_ids)
    for v in videos:
        vid = v["video_id"]
        if vid in seen:
            continue
        searchable = f"{v.get('title') or ''}\n{v.get('description') or ''}".lower()
        if any(kw in searchable for kw in kw_lower):
            out.append(v)
            seen.add(vid)
            if len(out) >= max_candidates:
                break
    return out


def count_runner_mentions(transcript_text: str, runner_names: List[str]) -> int:
    if not transcript_text or not runner_names:
        return 0
    tl = transcript_text.lower()
    hits = 0
    seen = set()
    for name in runner_names:
        clean = (name or "").strip().lower()
        if len(clean) >= 4 and clean not in seen:
            seen.add(clean)
            if clean in tl:
                hits += 1
    return hits


class YouTubeFeedDiscovery:
    """
    Quota-safe Australian racing YouTube preview discovery across our 10 allowlisted channels:
      1) Primary: YouTube Data API v3 `playlistItems.list` (UU... uploads playlist, 1 unit / 50 videos)
         + batched `videos.list` (1 unit / 50 IDs) filtering duration <= 30m and strict publishedAt < cutoff_utc.
      2) Fallback: Public YouTube Atom XML feeds + allowlisted per-venue Google Video RSS.
    """

    def __init__(self, http: PoliteHttpClient, api_key: Optional[str] = None) -> None:
        self.http = http
        self.cfg = load_youtube_channels_config()
        self.api_key = (
            api_key
            if api_key is not None
            else (os.environ.get("YOUTUBE_API_KEY") or os.environ.get("GEMINI_API_KEY") or "")
        ).strip()
        self._data_api_available: Optional[bool] = bool(self.api_key)
        self.last_matched_videos: List[Dict[str, Any]] = []

    def _yt_api_get(self, endpoint: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Execute a low-quota YouTube Data API v3 GET request, cleanly degrading on 400/403."""
        if not self.api_key or self._data_api_available is False:
            return None
        url = f"{YOUTUBE_DATA_API_BASE}/{endpoint}"
        q = dict(params, key=self.api_key)
        try:
            resp = requests.get(url, params=q, timeout=15)
            if resp.status_code in (400, 401, 403):
                err_txt = resp.text[:260]
                logger.warning(
                    "YouTube Data API v3 unavailable (HTTP %d on %s: %s); falling back to Atom XML + RSS.",
                    resp.status_code,
                    endpoint,
                    err_txt,
                )
                self._data_api_available = False
                return None
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning("YouTube Data API v3 request failed (%s): %s", endpoint, exc)
            return None

    def _fetch_videos_metadata_batched(self, video_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """Batch-fetch contentDetails.duration & snippet via videos.list (1 unit per 50 IDs)."""
        out: Dict[str, Dict[str, Any]] = {}
        unique_ids = list(dict.fromkeys(v for v in video_ids if v and len(v) == 11))
        for i in range(0, len(unique_ids), 50):
            batch = unique_ids[i : i + 50]
            data = self._yt_api_get(
                "videos",
                {
                    "part": "snippet,contentDetails",
                    "id": ",".join(batch),
                    "maxResults": 50,
                },
            )
            if not data:
                break
            for item in data.get("items") or []:
                if not isinstance(item, dict):
                    continue
                vid = (item.get("id") or "").strip()
                if not vid:
                    continue
                cd = item.get("contentDetails") or {}
                sn = item.get("snippet") or {}
                dur_s = parse_iso8601_duration_seconds(cd.get("duration"))
                live_status = (sn.get("liveBroadcastContent") or "none").lower()
                out[vid] = {
                    "duration_seconds": dur_s,
                    "live_broadcast": live_status,
                    "description": clean_media_description(sn.get("description") or ""),
                    "title": (sn.get("title") or "").strip(),
                    "published_at": sn.get("publishedAt") or "",
                }
        return out

    def _fetch_channel_videos_data_api(
        self,
        channels: List[Dict[str, Any]],
        anchor_utc: datetime,
        lookback_hours: float,
        strict_upper_bound: bool,
        max_pages_per_channel: int = 2,
    ) -> Optional[List[Dict[str, Any]]]:
        """Fetch uploads from allowlisted channel UU... playlists via playlistItems.list + batched videos.list."""
        if not self.api_key or self._data_api_available is False:
            return None

        lower_bound = anchor_utc - timedelta(hours=lookback_hours)
        raw_candidates: List[Dict[str, Any]] = []
        any_api_ok = False

        for ch in channels:
            cid = (ch.get("channel_id") or "").strip()
            cname = (ch.get("name") or cid).strip()
            if not cid:
                continue
            uploads_pid = channel_id_to_uploads_playlist(cid)
            page_token: Optional[str] = None
            ch_count = 0

            for _page in range(max_pages_per_channel):
                params: Dict[str, Any] = {
                    "part": "snippet,contentDetails",
                    "playlistId": uploads_pid,
                    "maxResults": 50,
                }
                if page_token:
                    params["pageToken"] = page_token
                payload = self._yt_api_get("playlistItems", params)
                if payload is None:
                    if self._data_api_available is False:
                        return None
                    break
                any_api_ok = True
                items = payload.get("items") or []
                if not items:
                    break

                reached_older = False
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    sn = item.get("snippet") or {}
                    cd = item.get("contentDetails") or {}
                    vid = (cd.get("videoId") or (sn.get("resourceId") or {}).get("videoId") or "").strip()
                    title = (sn.get("title") or "").strip()
                    pub_raw = (cd.get("videoPublishedAt") or sn.get("publishedAt") or "").strip()
                    pub_dt = _parse_iso_utc(pub_raw)
                    if not vid or not title or pub_dt is None:
                        continue
                    if pub_dt < lower_bound:
                        reached_older = True
                        continue
                    if strict_upper_bound and pub_dt >= anchor_utc:
                        continue
                    if is_post_race_youtube_title(title):
                        continue
                    if _YT_NON_THOROUGHBRED_RE.search(title):
                        continue
                    raw_candidates.append(
                        {
                            "channel": cname,
                            "video_id": vid,
                            "title": title,
                            "description": clean_media_description(sn.get("description") or ""),
                            "url": f"https://www.youtube.com/watch?v={vid}",
                            "published_at": pub_dt.isoformat(),
                        }
                    )
                    ch_count += 1

                page_token = payload.get("nextPageToken")
                if reached_older or not page_token:
                    break

            logger.info("YouTube Data API v3 [%s]: %d pre-cutoff video(s) within %.0fh window", cname, ch_count, lookback_hours)

        if not any_api_ok:
            return None
        if not raw_candidates:
            return []

        # Batched videos.list (1 unit per 50 IDs) to filter out >30m videos and active livestreams
        meta_by_id = self._fetch_videos_metadata_batched([v["video_id"] for v in raw_candidates])
        filtered: List[Dict[str, Any]] = []
        skipped_long = 0
        for v in raw_candidates:
            meta = meta_by_id.get(v["video_id"])
            if meta:
                if meta.get("live_broadcast") in ("live", "upcoming"):
                    continue
                dur_s = meta.get("duration_seconds")
                if not is_eligible_preview_duration(dur_s):
                    skipped_long += 1
                    continue
                v["duration_seconds"] = dur_s
                if meta.get("description"):
                    v["description"] = meta["description"]
            filtered.append(v)

        if skipped_long:
            logger.info("YouTube Data API v3: filtered out %d video(s) exceeding 30-minute cap.", skipped_long)
        return filtered

    def fetch_recent_channel_videos(
        self,
        now_utc: Optional[datetime] = None,
        lookback_hours: Optional[float] = None,
        upper_bound_utc: Optional[datetime] = None,
        historical: bool = False,
    ) -> List[Dict[str, Any]]:
        channels = self.cfg.get("channels") or []
        lookback = float(lookback_hours if lookback_hours is not None else self.cfg.get("lookback_hours", 36))
        anchor_utc = (upper_bound_utc or now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)

        # Primary: quota-safe YouTube Data API v3 (playlistItems.list UU... + batched videos.list <= 30m)
        if self.api_key and self._data_api_available is not False:
            api_vids = self._fetch_channel_videos_data_api(
                channels=channels,
                anchor_utc=anchor_utc,
                lookback_hours=lookback,
                strict_upper_bound=upper_bound_utc is not None,
                max_pages_per_channel=4 if historical else 1,
            )
            if api_vids is not None:
                return api_vids

        # Fallback: Public YouTube Atom XML feeds (zero-key)
        all_videos: List[Dict[str, Any]] = []
        for ch in channels:
            cid = (ch.get("channel_id") or "").strip()
            cname = (ch.get("name") or cid).strip()
            if not cid:
                continue
            feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
            try:
                xml_text = self.http.get_text(
                    feed_url,
                    headers={"Accept": "application/atom+xml, application/xml, text/xml, */*"},
                    allow_404=True,
                )
                if xml_text:
                    vids = parse_youtube_atom_feed(
                        xml_text,
                        cname,
                        now_utc=now_utc,
                        lookback_hours=lookback,
                        upper_bound_utc=upper_bound_utc,
                    )
                    all_videos.extend(vids)
                    logger.info("YouTube XML feed [%s]: %d video(s) within %.0fh window", cname, len(vids), lookback)
            except Exception as exc:
                logger.warning("Could not fetch YouTube XML feed for %s (%s): %s", cname, cid, exc)

        return all_videos

    def fetch_venue_video_rss(
        self,
        meeting_name: str,
        cutoff_utc: Optional[datetime] = None,
        lookback_hours: float = 72.0,
        historical: bool = False,
    ) -> List[Dict[str, Any]]:
        """Query Google News `site:youtube.com` RSS for venue-level horse racing preview videos strictly < cutoff_utc."""
        venue_clean = (meeting_name or "").strip()
        if not venue_clean:
            return []
        anchor = (cutoff_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        next_day_utc = (anchor + timedelta(days=1)).strftime("%Y-%m-%d")
        prev_day_utc = (anchor - timedelta(hours=max(lookback_hours, 72.0))).strftime("%Y-%m-%d")
        date_clause = f" after:{prev_day_utc} before:{next_day_utc}" if historical else f" before:{next_day_utc}"
        q = f'site:youtube.com "{venue_clean}" (tips OR preview OR "best bets" OR "get on" OR "analyser") racing{date_clause}'
        url = f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=en-AU&gl=AU&ceid=AU:en"
        try:
            xml_text = self.http.get_text(
                url,
                headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
                allow_404=True,
            )
            if xml_text:
                vids = parse_venue_youtube_google_rss(
                    xml_text,
                    meeting_name=venue_clean,
                    cutoff_utc=anchor,
                    lookback_hours=lookback_hours,
                )
                if vids:
                    logger.info("YouTube venue RSS discovered %d pre-cutoff video(s) for %s.", len(vids), venue_clean)
                return vids
        except Exception as exc:
            logger.warning("YouTube venue RSS lookup failed for %s: %s", venue_clean, exc)
        return []

    def fetch_meeting_transcript(
        self,
        recent_videos: List[Dict[str, Any]],
        meeting_name: str,
        aliases: Optional[List[str]] = None,
        extra_urls: Optional[List[str]] = None,
        runner_names: Optional[List[str]] = None,
        cutoff_utc: Optional[datetime] = None,
        lookback_hours: float = 72.0,
        historical: bool = False,
    ) -> Tuple[List[str], str]:
        """
        Match venue-specific titles/descriptions from our 10 allowlisted channels (Data API v3 or Atom XML),
        archived pre_race_intel items, and per-venue YouTube/Google video RSS (strictly < cutoff_utc & <= 30m).
        Populates `self.last_matched_videos` for native Gemini FileData(file_uri=url) audio/video extraction.
        Returns (urls_used, focused_metadata_text).
        """
        max_vids = int(self.cfg.get("max_videos_per_meeting", 3))
        min_mentions = int(self.cfg.get("min_runner_mentions_for_general_video", 2))
        gen_keywords = self.cfg.get("general_preview_keywords") or [
            "best bets", "racing preview", "midweek", "saturday racing", "tips",
        ]

        combined_videos = [v for v in (recent_videos or []) if is_eligible_preview_duration(v.get("duration_seconds"))]
        # Only fall back to Google Video RSS if YouTube Data API v3 is unavailable
        if cutoff_utc is not None and self._data_api_available is not True:
            venue_rss_vids = self.fetch_venue_video_rss(
                meeting_name=meeting_name,
                cutoff_utc=cutoff_utc,
                lookback_hours=lookback_hours,
                historical=historical,
            )
            existing_ids = {v.get("video_id") for v in combined_videos}
            for vv in venue_rss_vids:
                if vv.get("video_id") not in existing_ids:
                    combined_videos.append(vv)
                    existing_ids.add(vv.get("video_id"))

        matched_venue = match_videos_to_meeting(combined_videos, meeting_name, aliases=aliases, max_videos=max_vids)
        venue_ids = {v["video_id"] for v in matched_venue}

        urls: List[str] = []
        transcript_parts: List[str] = []
        matched_records: List[Dict[str, Any]] = []
        seen_urls = set()

        # 1) Venue-matched videos (prioritizing venue & race-day preview titles, <= 30m)
        for v in matched_venue:
            u = canonical_youtube_url(v.get("url") or v.get("video_id") or "") or (v.get("url") or "")
            if not u or u in seen_urls:
                continue
            seen_urls.add(u)
            urls.append(u)
            rec = dict(v, url=u)
            matched_records.append(rec)

            meta_text = build_video_metadata_text(rec)
            if meta_text:
                transcript_parts.append(meta_text)
                logger.info(
                    "YouTube venue preview [%s] '%s' matched %s (desc=%dc, dur=%ss)",
                    rec.get("channel"),
                    rec.get("title"),
                    meeting_name,
                    len(rec.get("description") or ""),
                    rec.get("duration_seconds"),
                )

        # 2) Any manually configured URLs
        for raw_u in list(extra_urls or []):
            u = canonical_youtube_url(raw_u) or raw_u
            if u and u not in seen_urls:
                seen_urls.add(u)
                urls.append(u)
                vid = extract_video_id(u)
                if vid:
                    matched_records.append(
                        {
                            "channel": "Configured Preview",
                            "video_id": vid,
                            "title": f"{meeting_name} Configured Preview",
                            "description": "",
                            "url": u,
                            "published_at": (cutoff_utc - timedelta(hours=1)).isoformat() if cutoff_utc else datetime.now(timezone.utc).isoformat(),
                        }
                    )

        # 3) Zero-extra-HTTP scan of descriptions across allowlisted channel videos for >=2 runner mentions
        if runner_names and len(urls) < max_vids:
            for v in combined_videos:
                if len(urls) >= max_vids:
                    break
                vid = v.get("video_id")
                u = canonical_youtube_url(v.get("url") or vid or "") or (v.get("url") or "")
                if not u or vid in venue_ids or u in seen_urls:
                    continue
                meta_text = build_video_metadata_text(v)
                if not meta_text:
                    continue
                mentions = count_runner_mentions(meta_text, runner_names)
                if mentions >= min_mentions:
                    logger.info(
                        "YouTube preview [%s] '%s' matched %d runners for %s!",
                        v.get("channel"),
                        v.get("title"),
                        mentions,
                        meeting_name,
                    )
                    seen_urls.add(u)
                    urls.append(u)
                    matched_records.append(dict(v, url=u))
                    transcript_parts.append(meta_text)

        # 4) If still 0 venue/runner-matched videos, include top 1 general race-day preview video (<= 30m)
        #    for native Gemini audio/video transcription (e.g. 'Wednesday Best Bets' covering multiple venues)
        if not matched_records and combined_videos:
            gen_cands = match_general_preview_videos(
                combined_videos,
                keywords=gen_keywords,
                exclude_ids=venue_ids,
                max_candidates=2,
            )
            for v in gen_cands[:1]:
                u = canonical_youtube_url(v.get("url") or v.get("video_id") or "")
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    urls.append(u)
                    matched_records.append(dict(v, url=u))
                    meta_text = build_video_metadata_text(v)
                    if meta_text:
                        transcript_parts.append(meta_text)

        self.last_matched_videos = matched_records
        if not transcript_parts:
            return urls, ""

        combined_raw = "\n\n".join(transcript_parts)
        focused = extract_runner_relevant_snippets(combined_raw, runner_names or [], max_total_chars=5000)
        return urls, focused
