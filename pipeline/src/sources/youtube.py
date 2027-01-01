from __future__ import annotations

import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

YOUTUBE_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "youtube_urls.json"
MAX_YOUTUBE_DURATION_SECONDS = 30 * 60  # 30 minutes max for standard single-venue clips
MAX_FLAGSHIP_PREVIEW_DURATION_SECONDS = 65 * 60  # 65 minutes max for flagship multi-meeting preview shows

_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$",
    re.IGNORECASE,
)


def extract_video_id(url_or_id: str) -> Optional[str]:
    s = (url_or_id or "").strip()
    if not s:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    patterns = [
        r"(?:v=|/v/|youtu\.be/|/embed/|/shorts/|/live/)([A-Za-z0-9_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, s)
        if m:
            return m.group(1)
    return None


def canonical_youtube_url(url_or_id: str) -> Optional[str]:
    """Return canonical public YouTube watch URL for an 11-character video ID or URL."""
    vid = extract_video_id(url_or_id)
    return f"https://www.youtube.com/watch?v={vid}" if vid else None


def parse_iso8601_duration_seconds(duration_str: Optional[str]) -> Optional[int]:
    """Parse YouTube Data API v3 ISO-8601 contentDetails.duration (e.g. 'PT14M32S', 'PT1H5M') into seconds."""
    raw = (duration_str or "").strip()
    if not raw:
        return None
    m = _ISO_DURATION_RE.match(raw)
    if not m:
        return None
    days = int(m.group("days") or 0)
    hours = int(m.group("hours") or 0)
    minutes = int(m.group("minutes") or 0)
    seconds = int(m.group("seconds") or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def load_configured_youtube_urls(date_str: str, meeting_slug: str, firestore_config: Optional[Dict] = None) -> List[str]:
    urls: List[str] = []
    if YOUTUBE_CONFIG_PATH.exists():
        try:
            cfg = json.loads(YOUTUBE_CONFIG_PATH.read_text(encoding="utf-8"))
            day_map = (cfg.get("meetings") or {}).get(date_str) or {}
            urls.extend(day_map.get(meeting_slug, []))
            urls.extend(day_map.get("all", []))
        except Exception as exc:
            logger.warning("Failed reading youtube_urls.json: %s", exc)

    if firestore_config:
        day_map = (firestore_config.get("meetings") or {}).get(date_str) or {}
        urls.extend(day_map.get(meeting_slug, []))
        urls.extend(day_map.get("all", []))

    seen = set()
    unique: List[str] = []
    for u in urls:
        canon = canonical_youtube_url(u) or u
        if canon and canon not in seen:
            seen.add(canon)
            unique.append(canon)
    return unique


def _parse_timedtext_xml(xml_text: str) -> str:
    """Parse YouTube timedtext XML (<transcript><text>...</text></transcript>) into plain text."""
    if not xml_text or "<text" not in xml_text:
        return ""
    try:
        root = ET.fromstring(xml_text)
        parts = [html.unescape("".join(el.itertext())).strip() for el in root.findall(".//text")]
        return re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip()
    except Exception as exc:
        logger.debug("YouTube timedtext XML parse failed: %s", exc)
        return ""


def fetch_local_video_captions(video_id: str, max_chars: int = 18000) -> str:
    """
    Optional local-only caption fetcher via youtube-transcript-api (used during manual local dry-runs
    when running from residential IPs; gracefully returns '' on datacenter/IP-blocked runners).
    """
    vid = extract_video_id(video_id)
    if not vid:
        return ""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        tr = YouTubeTranscriptApi().fetch(vid)
        text = " ".join(str(getattr(c, "text", "") or "").strip() for c in tr)
        return re.sub(r"\s+", " ", text).strip()[:max_chars]
    except Exception as exc:
        logger.debug("YouTubeTranscriptApi fallback for %s: %s", vid, exc)
        return ""


def fetch_transcripts_for_urls(urls: List[str], max_chars_per_video: int = 8000) -> str:
    """
    Datacenter HTTP caption scraping (timedtext / youtube-transcript-api) is disabled on cloud runners
    because YouTube IP-blocks Azure/GitHub Actions runners. Audio/video transcription is now handled
    natively via Gemini FileData(file_uri=watch_url) once per meeting and cached in pre_race_intel.
    """
    return ""
