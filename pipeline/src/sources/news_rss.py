from __future__ import annotations

import email.utils
import html
import inspect
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse

from pipeline.src.http_client import PoliteHttpClient

logger = logging.getLogger(__name__)

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}

# Strictly allowlisted reputable Australian thoroughbred racing outlets
ALLOWED_NEWS_DOMAINS: Tuple[str, ...] = (
    "racing.com",
    "punters.com.au",
    "racenet.com.au",
    "justhorseracing.com.au",
    "smh.com.au",
    "theage.com.au",
    "breednet.com.au",
)

PATH_RESTRICTED_DOMAINS: Dict[str, str] = {
    "smh.com.au": "/sport/racing",
    "theage.com.au": "/sport/racing",
}

DIRECT_RSS_FEEDS: Tuple[Tuple[str, str], ...] = (
    ("JustHorseRacing", "https://www.justhorseracing.com.au/feed"),
    ("SMH Racing", "https://www.smh.com.au/rss/sport.xml"),
    ("The Age Racing", "https://www.theage.com.au/rss/sport.xml"),
)

GOOGLE_NEWS_SITE_FILTER = " OR ".join(
    [
        "site:racing.com",
        "site:punters.com.au",
        "site:racenet.com.au",
        "site:justhorseracing.com.au",
        "site:smh.com.au/sport/racing",
        "site:theage.com.au/sport/racing",
        "site:breednet.com.au",
    ]
)

# Post-race wrap headline exclusions (hard zero-hindsight filter)
POST_RACE_PHRASES: Tuple[str, ...] = (
    "wins the",
    "results",
    "replays",
    "stewards report",
    "wins at",
    "claims the",
    "takes out",
    "post-race",
    "post race",
    "bolts in",
    "scores in",
    "salutes in",
    "lands the",
    "captures the",
)
_POST_RACE_WORD_RE = re.compile(r"\b(?:result|replay|review|winner|won)\b", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PROMO_HEADLINE_RE = re.compile(
    r"\b(?:promo codes?|betting sites|bonus bets?|sign[- ]up offers?)\b",
    re.IGNORECASE,
)


def _normalize_host(url: str) -> Tuple[str, str]:
    try:
        parsed = urlparse((url or "").strip())
        host = (parsed.hostname or "").lower().strip(".")
        if host.startswith("www."):
            host = host[4:]
        path = (parsed.path or "").lower()
        return host, path
    except (ValueError, TypeError, AttributeError) as exc:
        logger.debug("_normalize_host failed for %r: %s", url, exc)
        return "", ""


def is_allowed_news_url(url: str, source_url: str = "", racing_scoped_feed: bool = False) -> bool:
    """
    Strictly verify that an article's link or RSS <source url> belongs to one of the
    7 allowlisted Australian turf outlets. For smh.com.au / theage.com.au, enforce
    `/sport/racing` path unless coming from an already `site:.../sport/racing` query.
    """
    candidates = [u for u in (source_url, url) if (u or "").strip()]
    for cand in candidates:
        host, path = _normalize_host(cand)
        if not host:
            continue
        if host == "news.google.com":
            # Google News wrapper link itself is not a publisher; require <source url> check
            continue
        for allowed in ALLOWED_NEWS_DOMAINS:
            if host == allowed or host.endswith(f".{allowed}"):
                req_path = PATH_RESTRICTED_DOMAINS.get(allowed)
                if req_path:
                    # Direct article links on smh/theage must live under /sport/racing;
                    # Google News <source url="https://www.smh.com.au"> has empty path when queried via site:smh.com.au/sport/racing
                    if path and path != "/":
                        return req_path in path
                    return bool(racing_scoped_feed)
                return True
    return False


def is_post_race_headline(title: str) -> bool:
    """Return True if headline looks like a post-race result, replay, winner wrap, or stewards report."""
    t = re.sub(r"\s+", " ", (title or "")).strip().lower()
    if not t:
        return True
    if any(phrase in t for phrase in POST_RACE_PHRASES):
        return True
    if _POST_RACE_WORD_RE.search(t):
        return True
    return False


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = _HTML_TAG_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_pub_datetime(raw: str) -> Optional[datetime]:
    s = (raw or "").strip()
    if not s:
        return None
    # Try RFC 2822 (standard RSS <pubDate>)
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass
    # Try ISO 8601 (Atom <published> / <updated>)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError) as exc:
        logger.debug("Could not parse RSS pubDate %r: %s", raw, exc)
        return None


def parse_racing_rss_feed(
    xml_text: str,
    feed_label: str,
    cutoff_utc: datetime,
    lookback_hours: float = 72.0,
    racing_scoped_feed: bool = False,
) -> List[Dict[str, Any]]:
    """
    Parse RSS 2.0 or Atom XML and strictly enforce:
      1. Publisher domain is on ALLOWED_NEWS_DOMAINS (with /sport/racing path guard for SMH/TheAge).
      2. Article has a valid pubDate strictly BEFORE cutoff_utc (`pub_dt < cutoff_utc`) and within lookback_hours.
      3. Headline is NOT a post-race wrap ("wins the", "results", "replays", "stewards report", etc.) or promo spam.
    """
    if not xml_text or not xml_text.strip():
        return []

    cutoff_utc = cutoff_utc.astimezone(timezone.utc)
    lower_bound = cutoff_utc - timedelta(hours=lookback_hours)

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("Failed parsing RSS/Atom XML for %s: %s", feed_label, exc)
        return []

    articles: List[Dict[str, Any]] = []

    # RSS 2.0 <item> entries
    rss_items = root.findall(".//item")
    for item in rss_items:
        title = _strip_html(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = _strip_html(item.findtext("description") or "")
        source_el = item.find("source")
        source_url = (source_el.attrib.get("url") or "").strip() if source_el is not None else ""
        source_name = (source_el.text or feed_label).strip() if source_el is not None else feed_label

        if not title or _PROMO_HEADLINE_RE.search(title):
            continue
        if is_post_race_headline(title):
            continue
        if not is_allowed_news_url(link, source_url=source_url, racing_scoped_feed=racing_scoped_feed):
            continue

        pub_dt = _parse_pub_datetime(pub_raw)
        # Hard zero-lookahead guard: drop articles without valid timestamp or published >= cutoff_utc
        if pub_dt is None or pub_dt >= cutoff_utc or pub_dt < lower_bound:
            continue

        # Clean duplicate title echo often present in Google News RSS description
        if desc.lower().startswith(title.lower()[:40]):
            desc_clean = ""
        else:
            desc_clean = desc[:420]

        articles.append(
            {
                "source": source_name,
                "source_url": source_url or link,
                "url": link or source_url,
                "title": title[:220],
                "description": desc_clean,
                "published_at": pub_dt.isoformat(),
                "_pub_dt": pub_dt,
            }
        )

    # Atom <entry> fallback
    if not rss_items:
        for entry in root.findall("atom:entry", ATOM_NS):
            title = _strip_html(entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "")
            link_el = entry.find("atom:link", ATOM_NS)
            link = (link_el.attrib.get("href") or "").strip() if link_el is not None else ""
            pub_raw = (
                entry.findtext("atom:published", default="", namespaces=ATOM_NS)
                or entry.findtext("atom:updated", default="", namespaces=ATOM_NS)
                or ""
            ).strip()
            desc = _strip_html(
                entry.findtext("atom:summary", default="", namespaces=ATOM_NS)
                or entry.findtext("atom:content", default="", namespaces=ATOM_NS)
                or ""
            )

            if not title or _PROMO_HEADLINE_RE.search(title):
                continue
            if is_post_race_headline(title):
                continue
            if not is_allowed_news_url(link, racing_scoped_feed=racing_scoped_feed):
                continue

            pub_dt = _parse_pub_datetime(pub_raw)
            if pub_dt is None or pub_dt >= cutoff_utc or pub_dt < lower_bound:
                continue

            articles.append(
                {
                    "source": feed_label,
                    "source_url": link,
                    "url": link,
                    "title": title[:220],
                    "description": desc[:420],
                    "published_at": pub_dt.isoformat(),
                    "_pub_dt": pub_dt,
                }
            )

    articles.sort(key=lambda a: a["_pub_dt"], reverse=True)
    for a in articles:
        a.pop("_pub_dt", None)
    return articles


def match_articles_to_meeting(
    articles: List[Dict[str, Any]],
    meeting_name: str,
    aliases: Optional[List[str]] = None,
    runner_names: Optional[List[str]] = None,
    max_articles: int = 8,
) -> List[Dict[str, Any]]:
    """Match pre-race articles to a meeting by venue/aliases OR by >=1 runner name mention."""
    venue_terms = []
    for raw in [meeting_name] + list(aliases or []):
        cleaned = (raw or "").strip()
        if cleaned and len(cleaned) >= 4:
            venue_terms.append(cleaned)
    venue_patterns = [re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE) for t in sorted(set(venue_terms), key=len, reverse=True)]
    clean_runners = sorted({(r or "").strip().lower() for r in (runner_names or []) if len((r or "").strip()) >= 4})

    scored: List[Tuple[int, Dict[str, Any]]] = []
    seen_titles = set()
    for art in articles:
        t_key = (art.get("title") or "").strip().lower()
        if not t_key or t_key in seen_titles:
            continue
        blob = f"{art.get('title') or ''} {art.get('description') or ''}"
        blob_l = blob.lower()
        venue_hit = any(p.search(blob) for p in venue_patterns)
        runner_hits = sum(1 for rn in clean_runners if rn in blob_l)
        if venue_hit or runner_hits >= 1:
            seen_titles.add(t_key)
            # Prioritize articles mentioning specific runners + venue
            priority = (runner_hits * 3) + (2 if venue_hit else 0)
            scored.append((priority, art))

    scored.sort(key=lambda pair: (pair[0], pair[1].get("published_at") or ""), reverse=True)
    return [art for _, art in scored[:max_articles]]


def format_news_intel_context(articles: List[Dict[str, Any]], max_chars: int = 4200) -> str:
    """Format grounded pre-race articles into a compact text block for deterministic & Gemini scoring."""
    parts: List[str] = []
    for art in articles:
        src = (art.get("source") or "Turf Press").strip()
        title = (art.get("title") or "").strip()
        pub = (art.get("published_at") or "")[:16]
        desc = (art.get("description") or "").strip()
        if desc:
            parts.append(f"[{src} | {pub} | {title}]: {desc}")
        elif title:
            parts.append(f"[{src} | {pub} | {title}]")
    combined = "\n".join(parts)
    return combined[:max_chars]


def archive_pre_race_intel(
    store: Any,
    date_str: str,
    meeting_slug: str,
    meeting_name: str,
    cutoff_utc: datetime,
    rss_articles: Optional[List[Dict[str, Any]]] = None,
    yt_videos: Optional[List[Dict[str, Any]]] = None,
    yt_runner_sentiments: Optional[Dict[str, Dict[str, Any]]] = None,
    yt_extracted_video_ids: Optional[List[str]] = None,
    ra_form_cache: Optional[Dict[str, Any]] = None,
) -> Dict[str, int]:
    """
    Persist verified pre-cutoff RSS articles, YouTube items, and native Gemini extracted
    YouTube runner sentiment maps (`{norm_horse: {name, score, note, channel, video_id, published_at}}`)
    into the `pre_race_intel` Firestore collection (doc ID `{date_str}_{meeting_slug}`) so future
    blind rebuilds and race-level batches reuse cached YouTube insights with zero lookahead bias.
    """
    if store is None or not date_str or not meeting_slug:
        return {"rss": 0, "youtube": 0}

    cutoff_utc = cutoff_utc.astimezone(timezone.utc)
    doc_id = f"{date_str}_{meeting_slug}"
    existing = store.get_doc("pre_race_intel", doc_id) or {}

    rss_by_key: Dict[str, Dict[str, Any]] = {}
    for art in list(existing.get("rss_articles") or []) + list(rss_articles or []):
        if not isinstance(art, dict):
            continue
        title = (art.get("title") or "").strip()
        pub_dt = _parse_pub_datetime(art.get("published_at") or art.get("pubDate") or "")
        if not title or pub_dt is None or pub_dt >= cutoff_utc or is_post_race_headline(title):
            continue
        if not is_allowed_news_url(art.get("url") or "", source_url=art.get("source_url") or "", racing_scoped_feed=True):
            continue
        key = (art.get("url") or title).strip().lower()
        rss_by_key[key] = {
            "source": (art.get("source") or "AU Turf Press").strip(),
            "source_url": (art.get("source_url") or art.get("url") or "").strip(),
            "url": (art.get("url") or "").strip(),
            "title": title[:220],
            "description": (art.get("description") or "")[:420],
            "published_at": pub_dt.isoformat(),
            "pubDate": pub_dt.isoformat(),
        }

    yt_by_key: Dict[str, Dict[str, Any]] = {}
    for vid in list(existing.get("youtube_videos") or []) + list(yt_videos or []):
        if not isinstance(vid, dict):
            continue
        vid_id = (vid.get("video_id") or "").strip()
        title = (vid.get("title") or "").strip()
        pub_dt = _parse_pub_datetime(vid.get("published_at") or vid.get("pubDate") or "")
        if not vid_id or not title or pub_dt is None or pub_dt >= cutoff_utc or is_post_race_headline(title):
            continue
        rec: Dict[str, Any] = {
            "channel": (vid.get("channel") or "YouTube").strip(),
            "video_id": vid_id,
            "title": title[:220],
            "description": (vid.get("description") or "")[:2400],
            "url": (vid.get("url") or f"https://www.youtube.com/watch?v={vid_id}").strip(),
            "published_at": pub_dt.isoformat(),
            "pubDate": pub_dt.isoformat(),
        }
        if vid.get("duration_seconds") is not None:
            rec["duration_seconds"] = int(vid["duration_seconds"])
        yt_by_key[vid_id] = rec

    merged_sentiments: Dict[str, Dict[str, Any]] = {}
    for src_map in (existing.get("yt_runner_sentiments") or {}, yt_runner_sentiments or {}):
        if not isinstance(src_map, dict):
            continue
        for hk, entry in src_map.items():
            if not isinstance(entry, dict):
                continue
            pub_raw = entry.get("published_at") or ""
            if pub_raw:
                pub_dt = _parse_pub_datetime(pub_raw)
                if pub_dt is not None and pub_dt >= cutoff_utc:
                    continue
            merged_sentiments[str(hk)] = {
                "name": str(entry.get("name") or hk)[:80],
                "score": round(float(entry.get("score", 5.0)), 2),
                "note": str(entry.get("note") or "")[:220],
                "channel": str(entry.get("channel") or "YouTube")[:60],
                "video_id": str(entry.get("video_id") or "")[:120],
                "published_at": pub_raw,
            }

    merged_extracted_ids = sorted(
        {
            str(x).strip()
            for x in list(existing.get("yt_extracted_video_ids") or []) + list(yt_extracted_video_ids or [])
            if str(x).strip()
        }
    )

    has_ra_cache = isinstance(ra_form_cache, dict) and bool(ra_form_cache.get("http_ok"))
    if not rss_by_key and not yt_by_key and not merged_sentiments and not merged_extracted_ids and not has_ra_cache:
        return {"rss": 0, "youtube": 0}

    payload = {
        "date": date_str,
        "meeting_slug": meeting_slug,
        "meeting_name": meeting_name,
        "cutoff_utc": cutoff_utc.isoformat(),
        "rss_articles": sorted(rss_by_key.values(), key=lambda x: x["published_at"], reverse=True)[:25],
        "youtube_videos": sorted(yt_by_key.values(), key=lambda x: x["published_at"], reverse=True)[:10],
        "yt_runner_sentiments": merged_sentiments,
        "yt_extracted_video_ids": merged_extracted_ids[:40],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if has_ra_cache:
        # Store compact per-runner RA Form.aspx extract so subsequent daily runs reuse it with 0 RA HTTP calls
        def _compact_ra_rec(rec: Dict[str, Any]) -> Dict[str, Any]:
            past_runs = (rec.get("past_runs") or [])[:5]
            lrd = rec.get("last_run_date") or (past_runs[0].get("date") if past_runs and isinstance(past_runs[0], dict) else None)
            out_rec: Dict[str, Any] = {
                "last_run_date": lrd,
                "days_since_last_run": rec.get("days_since_last_run"),
                "days_since_last_trial": rec.get("days_since_last_trial"),
                "career_starts": rec.get("career_starts"),
                "is_debutant": bool(rec.get("is_debutant")),
                "past_runs": past_runs,
                "trial_runs": (rec.get("trial_runs") or [])[:5],
            }
            if rec.get("recent_history"):
                out_rec["recent_history"] = list(rec["recent_history"])[:10]
            if rec.get("form_stats"):
                out_rec["form_stats"] = dict(rec["form_stats"])
            hc_val = rec.get("ra_horsecode") or rec.get("horsecode")
            if hc_val:
                out_rec["ra_horsecode"] = str(hc_val)
            return out_rec

        compact_by_rn: Dict[str, Any] = {}
        name_index: Dict[str, str] = {}
        for k, rec in (ra_form_cache.get("by_race_and_name") or {}).items():
            sk = f"{k[0]}|{k[1]}" if isinstance(k, tuple) else str(k)
            if isinstance(rec, dict):
                compact_by_rn[sk] = _compact_ra_rec(rec)
                if "|" in sk:
                    _, nm_part = sk.split("|", 1)
                    if nm_part and nm_part not in name_index:
                        name_index[nm_part] = sk
        # Fallback for any name-only entries not present in by_race_and_name
        extra_by_name: Dict[str, Any] = {}
        for nk, rec in (ra_form_cache.get("by_name") or {}).items():
            nk_s = str(nk)
            if nk_s not in name_index and isinstance(rec, dict):
                extra_by_name[nk_s] = _compact_ra_rec(rec)
        payload["ra_form_cache"] = {
            "http_ok": True,
            "key": ra_form_cache.get("key"),
            "runner_count": int(ra_form_cache.get("runner_count") or len(compact_by_rn)),
            "by_race_and_name": compact_by_rn,
            "by_name_index": name_index,
            **({"by_name": extra_by_name} if extra_by_name else {}),
        }
    try:
        store.set_doc("pre_race_intel", doc_id, payload, merge=True)
    except Exception as exc:
        logger.warning("Could not archive pre_race_intel for %s: %s", doc_id, exc)
    return {"rss": len(payload["rss_articles"]), "youtube": len(payload["youtube_videos"])}


def load_archived_ra_form(
    store: Any,
    date_str: str,
    meeting_slug: str,
) -> Optional[Dict[str, Any]]:
    """Reload cached Racing Australia Form.aspx meeting parse from `pre_race_intel` (0 extra RA HTTP calls)."""
    if store is None or not date_str or not meeting_slug:
        return None
    doc = store.get_doc("pre_race_intel", f"{date_str}_{meeting_slug}")
    if not isinstance(doc, dict):
        return None
    cached = doc.get("ra_form_cache")
    if not isinstance(cached, dict) or not cached.get("http_ok"):
        return None
    by_rn_raw = cached.get("by_race_and_name") or {}
    by_rn: Dict[Tuple[int, str], Dict[str, Any]] = {}
    for sk, rec in by_rn_raw.items():
        if "|" in str(sk) and isinstance(rec, dict):
            r_part, nm_part = str(sk).split("|", 1)
            try:
                by_rn[(int(r_part), nm_part)] = rec
            except ValueError:
                pass
    reconstructed_by_name: Dict[str, Dict[str, Any]] = {}
    # Rehydrate deduplicated lightweight `by_name_index` pointers cleanly
    for nm, ref_key in (cached.get("by_name_index") or {}).items():
        rec = by_rn_raw.get(ref_key)
        if isinstance(rec, dict):
            reconstructed_by_name[str(nm)] = rec
    # Backwards-compatible fallback for legacy full `by_name` dicts or name-only extras
    for nm, rec in (cached.get("by_name") or {}).items():
        if isinstance(rec, dict) and str(nm) not in reconstructed_by_name:
            reconstructed_by_name[str(nm)] = rec
    for (_, nm_part), rec in by_rn.items():
        if nm_part not in reconstructed_by_name:
            reconstructed_by_name[nm_part] = rec
    return {
        "http_ok": True,
        "key": cached.get("key"),
        "runner_count": int(cached.get("runner_count") or len(by_rn)),
        "by_race_and_name": by_rn,
        "by_name": reconstructed_by_name,
    }


def load_archived_youtube_sentiments(
    store: Any,
    date_str: str,
    meeting_slug: str,
    cutoff_utc: datetime,
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """
    Reload cached native-Gemini YouTube runner sentiment maps & already-extracted video IDs
    from `pre_race_intel`, strictly enforcing published_at < cutoff_utc.
    """
    if store is None or not date_str or not meeting_slug:
        return {}, []
    cutoff_utc = cutoff_utc.astimezone(timezone.utc)
    doc = store.get_doc("pre_race_intel", f"{date_str}_{meeting_slug}")
    if not isinstance(doc, dict):
        return {}, []

    valid_sentiments: Dict[str, Dict[str, Any]] = {}
    for hk, entry in (doc.get("yt_runner_sentiments") or {}).items():
        if not isinstance(entry, dict):
            continue
        pub_raw = entry.get("published_at") or ""
        if pub_raw:
            pub_dt = _parse_pub_datetime(pub_raw)
            if pub_dt is None or pub_dt >= cutoff_utc:
                continue
        valid_sentiments[str(hk)] = entry

    extracted_ids = [str(x).strip() for x in (doc.get("yt_extracted_video_ids") or []) if str(x).strip()]
    return valid_sentiments, extracted_ids


def load_archived_pre_race_intel(
    store: Any,
    date_str: str,
    meeting_slug: str,
    cutoff_utc: datetime,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Load archived pre-race RSS articles and YouTube items from `pre_race_intel`,
    re-enforcing strict pubDate < cutoff_utc and non-post-race headline filtering.
    """
    if store is None or not date_str or not meeting_slug:
        return [], []

    cutoff_utc = cutoff_utc.astimezone(timezone.utc)
    doc = store.get_doc("pre_race_intel", f"{date_str}_{meeting_slug}")
    if not isinstance(doc, dict):
        return [], []

    valid_rss: List[Dict[str, Any]] = []
    for art in doc.get("rss_articles") or []:
        if not isinstance(art, dict):
            continue
        title = (art.get("title") or "").strip()
        pub_dt = _parse_pub_datetime(art.get("published_at") or art.get("pubDate") or "")
        if not title or pub_dt is None or pub_dt >= cutoff_utc or is_post_race_headline(title):
            continue
        if not is_allowed_news_url(art.get("url") or "", source_url=art.get("source_url") or "", racing_scoped_feed=True):
            continue
        valid_rss.append(art)

    valid_yt: List[Dict[str, Any]] = []
    for vid in doc.get("youtube_videos") or []:
        if not isinstance(vid, dict):
            continue
        title = (vid.get("title") or "").strip()
        pub_dt = _parse_pub_datetime(vid.get("published_at") or vid.get("pubDate") or "")
        if not title or pub_dt is None or pub_dt >= cutoff_utc or is_post_race_headline(title):
            continue
        valid_yt.append(vid)

    return valid_rss, valid_yt


_GN_STATUS_429_RE = re.compile(
    r"(?:\bhttp[^\s]*\s+429\b|\bstatus[^0-9]*429\b|\b429\s+client\s+error\b|\btoo\s+many\s+requests\b)",
    re.IGNORECASE,
)
_GN_STATUS_503_RE = re.compile(
    r"(?:\bhttp[^\s]*\s+503\b|\bstatus[^0-9]*503\b|\b503\s+server\s+error\b|\bservice\s+unavailable\b)",
    re.IGNORECASE,
)


def _extract_google_news_throttle_status(exc: Exception) -> Optional[int]:
    """Return 429 or 503 if `exc` represents a Google News rate-limit/service-unavailable response, else None."""
    resp = getattr(exc, "response", None)
    status_code = getattr(resp, "status_code", None)
    if status_code in (429, 503):
        return int(status_code)
    msg = str(exc)
    if _GN_STATUS_429_RE.search(msg):
        return 429
    if _GN_STATUS_503_RE.search(msg):
        return 503
    return None


def _callable_accepts_kwarg(fn: Any, kwarg_name: str) -> bool:
    """Return True if `fn` accepts `kwarg_name` explicitly or via `**kwargs`."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == kwarg_name:
            return True
    return False


class NewsRssSource:
    """
    Zero-key reputable Australian racing news RSS/Atom aggregator.
    Strictly allowlisted to racing.com, punters.com.au, racenet.com.au,
    justhorseracing.com.au, smh.com.au/sport/racing, theage.com.au/sport/racing, and breednet.com.au.
    Enforces strict pubDate < cutoff_utc and post-race wrap exclusion for zero lookahead bias.
    Includes a run-scoped host circuit-breaker for `news.google.com` (`1x HTTP 429` or `2x consecutive HTTP 503`)
    so Google News throttling fast-fails without stalling pre-jump/ingest windows while direct RSS feeds
    and archived articles continue uninterrupted.
    """

    def __init__(
        self,
        http: PoliteHttpClient,
        google_news_503_threshold: int = 2,
    ) -> None:
        self.http = http
        self.last_matched_articles: List[Dict[str, Any]] = []
        self.google_news_blocked: bool = False
        self.google_news_block_reason: Optional[str] = None
        self.google_news_skipped_after_block: int = 0
        self.google_news_requests_made: int = 0
        self._google_news_consecutive_503: int = 0
        self._google_news_503_threshold: int = max(1, int(google_news_503_threshold))
        self._google_news_block_logged: bool = False

    def telemetry_summary(self) -> Dict[str, Any]:
        return {
            "google_news_blocked": self.google_news_blocked,
            "google_news_skipped_after_block": self.google_news_skipped_after_block,
            "google_news_requests_made": self.google_news_requests_made,
            "google_news_block_reason": self.google_news_block_reason,
        }

    def _trip_google_news_breaker(self, context_label: str, reason: str) -> None:
        self.google_news_blocked = True
        if not self.google_news_block_reason:
            self.google_news_block_reason = reason
        if not self._google_news_block_logged:
            self._google_news_block_logged = True
            logger.info(
                "Google News RSS throttled/unavailable (%s) during %s — "
                "short-circuiting remaining news.google.com queries for this run "
                "(google_news_blocked=true); direct RSS & archived articles remain active.",
                reason,
                context_label,
            )

    def _fetch_google_news_xml(self, gn_url: str, context_label: str) -> Optional[str]:
        """Fetch a `news.google.com` RSS query with `max_retries=0` fast-fail and run-scoped circuit-breaker."""
        if self.google_news_blocked:
            self.google_news_skipped_after_block += 1
            return None

        self.google_news_requests_made += 1
        req_kwargs: Dict[str, Any] = {
            "headers": {"Accept": "application/rss+xml, application/xml, text/xml, */*"},
            "allow_404": True,
        }
        if _callable_accepts_kwarg(self.http.get_text, "max_retries"):
            req_kwargs["max_retries"] = 0

        try:
            xml_text = self.http.get_text(gn_url, **req_kwargs)
            self._google_news_consecutive_503 = 0
            return xml_text
        except Exception as exc:
            throttle_status = _extract_google_news_throttle_status(exc)
            if throttle_status == 429:
                self._trip_google_news_breaker(context_label, f"HTTP 429: {exc}")
                return None
            if throttle_status == 503:
                self._google_news_consecutive_503 += 1
                if self._google_news_consecutive_503 >= self._google_news_503_threshold:
                    self._trip_google_news_breaker(
                        context_label,
                        f"{self._google_news_consecutive_503}x consecutive HTTP 503: {exc}",
                    )
                else:
                    logger.info(
                        "Google News RSS returned transient HTTP 503 (%d/%d) during %s; "
                        "direct RSS & archived articles remain active.",
                        self._google_news_consecutive_503,
                        self._google_news_503_threshold,
                        context_label,
                    )
                return None
            self._google_news_consecutive_503 = 0
            logger.warning("Google News RSS fetch failed for %s: %s", context_label, exc)
            return None

    def fetch_daily_articles(
        self,
        cutoff_utc: Optional[datetime] = None,
        lookback_hours: float = 72.0,
        historical: bool = False,
    ) -> List[Dict[str, Any]]:
        """Fetch general daily pre-race articles across direct feeds + allowlisted Google News RSS."""
        anchor = (cutoff_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        all_articles: List[Dict[str, Any]] = []

        # 1) Direct allowlisted publisher RSS feeds (always independent of news.google.com breaker)
        for label, url in DIRECT_RSS_FEEDS:
            try:
                xml_text = self.http.get_text(
                    url,
                    headers={"Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
                    allow_404=True,
                )
                if xml_text:
                    parsed = parse_racing_rss_feed(
                        xml_text,
                        feed_label=label,
                        cutoff_utc=anchor,
                        lookback_hours=lookback_hours,
                        racing_scoped_feed=False,
                    )
                    all_articles.extend(parsed)
            except Exception as exc:
                logger.warning("Direct RSS fetch failed for %s: %s", label, exc)

        # 2) Broad allowlisted AU turf preview/trackwork RSS query (with before:<next_day_utc> for historical dates)
        next_day_utc = (anchor + timedelta(days=1)).strftime("%Y-%m-%d")
        prev_day_utc = (anchor - timedelta(hours=max(lookback_hours, 72.0))).strftime("%Y-%m-%d")
        date_scope = f" after:{prev_day_utc} before:{next_day_utc}" if historical else f" before:{next_day_utc}"
        q_broad = f"({GOOGLE_NEWS_SITE_FILTER}) (tips OR preview OR trackwork OR trial OR barrier OR gear OR market){date_scope}"
        gn_url = f"https://news.google.com/rss/search?q={quote_plus(q_broad)}&hl=en-AU&gl=AU&ceid=AU:en"
        xml_text = self._fetch_google_news_xml(gn_url, context_label="broad daily query")
        if xml_text:
            parsed = parse_racing_rss_feed(
                xml_text,
                feed_label="AU Turf Press RSS",
                cutoff_utc=anchor,
                lookback_hours=lookback_hours,
                racing_scoped_feed=True,
            )
            all_articles.extend(parsed)

        logger.info("Fetched %d pre-cutoff allowlisted AU turf RSS article(s) (cutoff < %s).", len(all_articles), anchor.isoformat())
        return all_articles

    def fetch_meeting_news(
        self,
        daily_articles: List[Dict[str, Any]],
        meeting_name: str,
        aliases: Optional[List[str]] = None,
        runner_names: Optional[List[str]] = None,
        cutoff_utc: Optional[datetime] = None,
        lookback_hours: float = 72.0,
        max_articles: int = 10,
        historical: bool = False,
        archived_articles: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[List[str], str]:
        """
        Combine daily + archived pre-race articles with per-venue allowlisted Google News RSS
        queries (`"<Venue>" tips OR preview OR trackwork`, using `before:<next_day_utc>`),
        strictly < cutoff_utc and free of post-race wraps. Returns (urls_used, formatted_text)
        and stores matched article dicts on `self.last_matched_articles` for Firestore archival.
        """
        anchor = (cutoff_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        combined_pool = list(archived_articles or []) + list(daily_articles or [])

        venue_clean = (meeting_name or "").strip()
        if venue_clean:
            next_day_utc = (anchor + timedelta(days=1)).strftime("%Y-%m-%d")
            prev_day_utc = (anchor - timedelta(hours=max(lookback_hours, 72.0))).strftime("%Y-%m-%d")
            date_clause = f" after:{prev_day_utc} before:{next_day_utc}" if historical else f" before:{next_day_utc}"

            queries = [
                f'({GOOGLE_NEWS_SITE_FILTER}) "{venue_clean}" (tips OR preview OR trackwork){date_clause}',
                f'({GOOGLE_NEWS_SITE_FILTER}) "{venue_clean}"{date_clause}',
            ]
            venue_hits_total = 0
            for q_idx, q_venue in enumerate(queries):
                if q_idx > 0 and venue_hits_total >= 4:
                    break
                gn_url = f"https://news.google.com/rss/search?q={quote_plus(q_venue)}&hl=en-AU&gl=AU&ceid=AU:en"
                xml_text = self._fetch_google_news_xml(gn_url, context_label=f"{venue_clean} q{q_idx + 1}")
                if xml_text:
                    venue_articles = parse_racing_rss_feed(
                        xml_text,
                        feed_label=f"AU Turf Press ({venue_clean})",
                        cutoff_utc=anchor,
                        lookback_hours=lookback_hours,
                        racing_scoped_feed=True,
                    )
                    venue_hits_total += len(venue_articles)
                    combined_pool.extend(venue_articles)

        matched = match_articles_to_meeting(
            combined_pool,
            meeting_name=meeting_name,
            aliases=aliases,
            runner_names=runner_names,
            max_articles=max_articles,
        )
        self.last_matched_articles = matched
        urls = [a["url"] for a in matched if a.get("url")]
        text = format_news_intel_context(matched, max_chars=4800)
        if matched:
            logger.info("Matched %d pre-cutoff AU turf press article(s) for %s.", len(matched), meeting_name)
        return urls, text
