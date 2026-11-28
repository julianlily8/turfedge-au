from __future__ import annotations

import email.utils
import html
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
_POST_RACE_WORD_RE = re.compile(r"\b(?:result|replay|winner|won)\b", re.IGNORECASE)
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
    except Exception:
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
    except Exception:
        pass
    # Try ISO 8601 (Atom <published> / <updated>)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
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


class NewsRssSource:
    """
    Zero-key reputable Australian racing news RSS/Atom aggregator.
    Strictly allowlisted to racing.com, punters.com.au, racenet.com.au,
    justhorseracing.com.au, smh.com.au/sport/racing, theage.com.au/sport/racing, and breednet.com.au.
    Enforces strict pubDate < cutoff_utc and post-race wrap exclusion for zero lookahead bias.
    """

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http

    def fetch_daily_articles(
        self,
        cutoff_utc: Optional[datetime] = None,
        lookback_hours: float = 72.0,
    ) -> List[Dict[str, Any]]:
        """Fetch general daily pre-race articles across direct feeds + allowlisted Google News RSS."""
        anchor = (cutoff_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        all_articles: List[Dict[str, Any]] = []

        # 1) Direct allowlisted publisher RSS feeds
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

        # 2) Broad allowlisted AU turf preview/trackwork RSS query
        q_broad = f"({GOOGLE_NEWS_SITE_FILTER}) (tips OR preview OR trackwork OR trial OR barrier OR gear OR market)"
        gn_url = f"https://news.google.com/rss/search?q={quote_plus(q_broad)}&hl=en-AU&gl=AU&ceid=AU:en"
        try:
            xml_text = self.http.get_text(
                gn_url,
                headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
                allow_404=True,
            )
            if xml_text:
                parsed = parse_racing_rss_feed(
                    xml_text,
                    feed_label="AU Turf Press RSS",
                    cutoff_utc=anchor,
                    lookback_hours=lookback_hours,
                    racing_scoped_feed=True,
                )
                all_articles.extend(parsed)
        except Exception as exc:
            logger.warning("Allowlisted broad racing RSS fetch failed: %s", exc)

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
        max_articles: int = 8,
    ) -> Tuple[List[str], str]:
        """
        Combine daily pre-race articles with one meeting-scoped allowlisted RSS query
        (strictly < cutoff_utc and free of post-race wraps), returning (urls_used, formatted_text).
        """
        anchor = (cutoff_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        combined_pool = list(daily_articles or [])

        # Fetch one targeted venue query strictly scoped to the 7 allowlisted outlets
        venue_clean = (meeting_name or "").strip()
        if venue_clean:
            q_venue = f'({GOOGLE_NEWS_SITE_FILTER}) "{venue_clean}"'
            gn_url = f"https://news.google.com/rss/search?q={quote_plus(q_venue)}&hl=en-AU&gl=AU&ceid=AU:en"
            try:
                xml_text = self.http.get_text(
                    gn_url,
                    headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
                    allow_404=True,
                )
                if xml_text:
                    venue_articles = parse_racing_rss_feed(
                        xml_text,
                        feed_label=f"AU Turf Press ({venue_clean})",
                        cutoff_utc=anchor,
                        lookback_hours=lookback_hours,
                        racing_scoped_feed=True,
                    )
                    combined_pool.extend(venue_articles)
            except Exception as exc:
                logger.warning("Meeting-scoped RSS fetch failed for %s: %s", venue_clean, exc)

        matched = match_articles_to_meeting(
            combined_pool,
            meeting_name=meeting_name,
            aliases=aliases,
            runner_names=runner_names,
            max_articles=max_articles,
        )
        urls = [a["url"] for a in matched if a.get("url")]
        text = format_news_intel_context(matched, max_chars=4200)
        if matched:
            logger.info("Matched %d pre-cutoff AU turf press article(s) for %s.", len(matched), meeting_name)
        return urls, text
