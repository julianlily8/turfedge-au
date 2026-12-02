from __future__ import annotations

import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

YOUTUBE_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "youtube_urls.json"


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

    # Deduplicate preserving order
    seen = set()
    unique: List[str] = []
    for u in urls:
        if u and u not in seen:
            seen.add(u)
            unique.append(u)
    return unique


def _parse_timedtext_xml(xml_text: str) -> str:
    """Parse YouTube timedtext XML (<transcript><text>...</text></transcript>) into plain text."""
    if not xml_text or "<text" not in xml_text:
        return ""
    try:
        root = ET.fromstring(xml_text)
        parts = [html.unescape("".join(el.itertext())).strip() for el in root.findall(".//text")]
        return re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip()
    except Exception:
        return ""


def fetch_timedtext_captions(vid: str, max_chars: int = 8000, timeout: float = 8.0) -> str:
    """
    Lightweight fallback fetching YouTube timedtext caption tracks directly when
    youtube-transcript-api fails or lacks manual tracks. Gracefully returns '' if blocked.
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; TurfEdgeAU/2.0; +https://horse-racing-app-jl.web.app)",
        "Accept-Language": "en-AU,en;q=0.9",
    }
    # 1) Direct timedtext endpoints (manual + ASR English tracks)
    for params in (
        {"v": vid, "lang": "en"},
        {"v": vid, "lang": "en-AU"},
        {"v": vid, "lang": "en", "kind": "asr"},
    ):
        try:
            resp = requests.get(
                "https://www.youtube.com/api/timedtext",
                params=params,
                headers=headers,
                timeout=timeout,
            )
            if resp.status_code == 200 and resp.text:
                parsed = _parse_timedtext_xml(resp.text)
                if parsed:
                    return parsed[:max_chars]
        except Exception:
            continue

    # 2) Watch-page captionTracks JSON fallback
    try:
        watch = requests.get(f"https://www.youtube.com/watch?v={vid}", headers=headers, timeout=timeout)
        if watch.status_code == 200 and "captionTracks" in watch.text:
            m = re.search(r'"captionTracks"\s*:\s*(\[.*?\])', watch.text)
            if m:
                tracks = json.loads(m.group(1))
                for tr in tracks:
                    if not isinstance(tr, dict):
                        continue
                    lang = str(tr.get("languageCode") or "").lower()
                    base_url = str(tr.get("baseUrl") or "")
                    if base_url and lang.startswith("en"):
                        tr_resp = requests.get(base_url, headers=headers, timeout=timeout)
                        if tr_resp.status_code == 200 and tr_resp.text:
                            parsed = _parse_timedtext_xml(tr_resp.text)
                            if parsed:
                                return parsed[:max_chars]
    except Exception:
        pass
    return ""


def fetch_transcripts_for_urls(urls: List[str], max_chars_per_video: int = 8000) -> str:
    """
    Fetch English YouTube preview transcripts via youtube-transcript-api with
    YouTube timedtext caption track fallback, gracefully handling cloud IP blocks.
    """
    if not urls:
        return ""

    yt_api_cls = None
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        yt_api_cls = YouTubeTranscriptApi
    except ImportError:
        logger.warning("youtube-transcript-api not installed; using timedtext caption fallback.")

    chunks: List[str] = []
    for url in urls:
        vid = extract_video_id(url)
        if not vid:
            continue
        cleaned = ""
        if yt_api_cls is not None:
            try:
                # Support both newer (>=1.x instance .fetch) and older (0.6.x static .get_transcript) APIs
                if hasattr(yt_api_cls, "get_transcript"):
                    segments = yt_api_cls.get_transcript(vid, languages=["en", "en-AU", "en-GB"])
                    text = " ".join(seg.get("text", "") for seg in segments)
                else:
                    api = yt_api_cls()
                    fetched = api.fetch(vid, languages=["en", "en-AU", "en-GB"])
                    text = " ".join(getattr(seg, "text", "") for seg in fetched)
                cleaned = re.sub(r"\s+", " ", text).strip()[:max_chars_per_video]
            except Exception as exc:
                logger.debug("youtube-transcript-api failed for %s (%s); trying timedtext fallback.", vid, exc)

        if not cleaned:
            cleaned = fetch_timedtext_captions(vid, max_chars=max_chars_per_video)

        if cleaned:
            chunks.append(f"[Video {vid}]: {cleaned}")

    return "\n\n".join(chunks)
