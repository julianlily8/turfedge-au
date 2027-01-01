from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.http_client import PoliteHttpClient

logger = logging.getLogger(__name__)

LADBROKES_BASE = "https://api.ladbrokes.com.au/affiliates/v1/racing"
TRACKS_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "au_tracks.json"

COUNTRY_FEATURE_MIN_TOTAL_PRIZE = 300000.0
COUNTRY_FEATURE_MIN_MAX_RACE_PRIZE = 75000.0

_FEATURE_RACE_KEYWORDS = (
    "cup", "jericho", "showcase", "classic", "guineas", "stakes", "trophy",
    "championship", "feature", "gold", "magic", "kosciuszko", "big dance",
    "little dance", "super", "sprint", "bowl", "plate",
)

# Accurate coordinates & track geometry for common AU Country Feature venues
# (Still strictly gated by >= $300k total OR >= $75k max race prize money!)
COUNTRY_TRACK_META: Dict[str, Dict[str, Any]] = {
    "warrnambool": {
        "name": "Warrnambool", "state": "VIC", "lat": -38.3747, "lon": 142.4958, "bom_geohash": "r1n8z9",
        "turning": "Anti-clockwise", "home_straight_m": 305, "home_straight_bearing": 270,
        "historical_bias": "Undulating coastal circuit (Jericho Cup / May Carnival); stamina & on-pace versatility rewarded.",
    },
    "wodonga": {
        "name": "Wodonga", "state": "VIC", "lat": -36.1297, "lon": 146.8856, "bom_geohash": "r38x2b",
        "turning": "Anti-clockwise", "home_straight_m": 350, "home_straight_bearing": 180,
        "historical_bias": "Fair country circuit (Wodonga Gold Cup); handy sitters perform well.",
    },
    "traralgon": {
        "name": "Traralgon", "state": "VIC", "lat": -38.1836, "lon": 146.5356, "bom_geohash": "r1w9gq",
        "turning": "Anti-clockwise", "home_straight_m": 320, "home_straight_bearing": 260,
        "historical_bias": "Tighter Gippsland circuit favouring forward-settling profiles.",
    },
    "queanbeyan": {
        "name": "Queanbeyan", "state": "NSW", "lat": -35.3494, "lon": 149.2406, "bom_geohash": "r3dpg5",
        "turning": "Clockwise", "home_straight_m": 326, "home_straight_bearing": 170,
        "historical_bias": "Tight turning track with short straight; favours leaders and inside draws.",
    },
    "albury": {
        "name": "Albury", "state": "NSW", "lat": -36.0653, "lon": 146.9258, "bom_geohash": "r38x9k",
        "turning": "Clockwise", "home_straight_m": 400, "home_straight_bearing": 190,
        "historical_bias": "Roomy country track with generous 400m straight.",
    },
    "wagga": {
        "name": "Wagga", "state": "NSW", "lat": -35.1264, "lon": 147.3769, "bom_geohash": "r3c1k2",
        "turning": "Clockwise", "home_straight_m": 420, "home_straight_bearing": 200,
        "historical_bias": "Long 420m straight gives swoopers every chance.",
    },
    "scone": {
        "name": "Scone", "state": "NSW", "lat": -32.0497, "lon": 150.8617, "bom_geohash": "r674k2",
        "turning": "Clockwise", "home_straight_m": 420, "home_straight_bearing": 180,
        "historical_bias": "Spacious country showcase track with fair 420m straight.",
    },
    "grafton": {
        "name": "Grafton", "state": "NSW", "lat": -29.6969, "lon": 152.9428, "bom_geohash": "r6v8h1",
        "turning": "Clockwise", "home_straight_m": 400, "home_straight_bearing": 170,
        "historical_bias": "Big roomy Northern Rivers track with 400m home straight.",
    },
    "coffs-harbour": {
        "name": "Coffs Harbour", "state": "NSW", "lat": -30.3125, "lon": 153.1128, "bom_geohash": "r6u4r5",
        "turning": "Clockwise", "home_straight_m": 400, "home_straight_bearing": 190,
        "historical_bias": "Fair coastal circuit; handles wet tracks well.",
    },
    "tamworth": {
        "name": "Tamworth", "state": "NSW", "lat": -31.0894, "lon": 150.9036, "bom_geohash": "r6d2m4",
        "turning": "Clockwise", "home_straight_m": 400, "home_straight_bearing": 180,
        "historical_bias": "Fair sweeping country showcase track.",
    },
    "dubbo": {
        "name": "Dubbo", "state": "NSW", "lat": -32.2533, "lon": 148.6256, "bom_geohash": "r62y4m",
        "turning": "Clockwise", "home_straight_m": 394, "home_straight_bearing": 180,
        "historical_bias": "Fair regional track with 394m straight.",
    },
    "mudgee": {
        "name": "Mudgee", "state": "NSW", "lat": -32.5875, "lon": 149.5786, "bom_geohash": "r63n2p",
        "turning": "Clockwise", "home_straight_m": 350, "home_straight_bearing": 175,
        "historical_bias": "Well-cambered country circuit favouring handy runners.",
    },
    "echuca": {
        "name": "Echuca", "state": "VIC", "lat": -36.1436, "lon": 144.7564, "bom_geohash": "r1y0u3",
        "turning": "Anti-clockwise", "home_straight_m": 353, "home_straight_bearing": 180,
        "historical_bias": "Fair regional turf track.",
    },
    "wangaratta": {
        "name": "Wangaratta", "state": "VIC", "lat": -36.3642, "lon": 146.3069, "bom_geohash": "r38k4p",
        "turning": "Anti-clockwise", "home_straight_m": 380, "home_straight_bearing": 190,
        "historical_bias": "Roomy country circuit with genuine straight.",
    },
    "rockhampton": {
        "name": "Rockhampton", "state": "QLD", "lat": -23.3822, "lon": 150.5269, "bom_geohash": "r7s14m",
        "turning": "Clockwise", "home_straight_m": 400, "home_straight_bearing": 180,
        "historical_bias": "Wide, long-straight Central QLD feature track.",
    },
    "townsville": {
        "name": "Townsville", "state": "QLD", "lat": -19.2994, "lon": 146.7989, "bom_geohash": "rkj45e",
        "turning": "Clockwise", "home_straight_m": 400, "home_straight_bearing": 170,
        "historical_bias": "Spacious Cluden Park circuit with fair 400m straight.",
    },
    "warwick": {
        "name": "Warwick", "state": "QLD", "lat": -28.2150, "lon": 152.0350, "bom_geohash": "r7h0k5",
        "turning": "Clockwise", "home_straight_m": 340, "home_straight_bearing": 180,
        "historical_bias": "Tighter Darling Downs turf circuit favouring on-pace runners and inside draws.",
    },
    "kalgoorlie": {
        "name": "Kalgoorlie", "state": "WA", "lat": -30.7689, "lon": 121.4814, "bom_geohash": "qdfx4m",
        "turning": "Anti-clockwise", "home_straight_m": 360, "home_straight_bearing": 180,
        "historical_bias": "Goldfields Cup circuit; fair straight.",
    },
    "devonport": {
        "name": "Devonport", "state": "TAS", "lat": -41.1869, "lon": 146.3197, "bom_geohash": "r28k9s",
        "turning": "Anti-clockwise", "home_straight_m": 310, "home_straight_bearing": 180,
        "historical_bias": "Tapeta synthetic track favouring on-pace runners.",
    },
}


def qualifies_as_country_feature(total_prize_money: float, max_race_prize_money: float) -> bool:
    """Return True when a non-Metro/Provincial card meets Country Feature purse thresholds."""
    return (
        float(total_prize_money) >= COUNTRY_FEATURE_MIN_TOTAL_PRIZE
        or float(max_race_prize_money) >= COUNTRY_FEATURE_MIN_MAX_RACE_PRIZE
    )


def _extract_inline_race_prize(race_obj: Dict[str, Any]) -> float:
    pm = race_obj.get("prize_monies")
    if isinstance(pm, dict):
        val = _safe_float(pm.get("total_value"), 0.0)
        if val > 0:
            return val
    return _safe_float(race_obj.get("prize_money") or pm, 0.0)


def load_au_tracks() -> Dict[str, Dict[str, Any]]:
    raw = json.loads(TRACKS_CONFIG_PATH.read_text(encoding="utf-8"))
    return raw.get("tracks", {})


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def match_track(
    meeting_name: str,
    tracks: Optional[Dict[str, Dict[str, Any]]] = None,
    state: Optional[str] = None,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    Match a Ladbrokes meeting name against the Australian Metro & Provincial track directory.
    Enforces state consistency whenever `state` is supplied so e.g. QLD 'Warwick' NEVER
    collides with NSW 'Warwick Farm'.
    """
    tracks = tracks or load_au_tracks()
    norm = meeting_name.strip().lower()
    st_up = (state or "").strip().upper()
    if st_up in ("AUS", ""):
        st_up = ""

    def _state_compatible(info: Dict[str, Any]) -> bool:
        if not st_up:
            return True
        info_st = str(info.get("state") or "").strip().upper()
        return (not info_st) or (info_st == st_up)

    # Pass 1: exact slug or exact alias match (state-checked)
    norm_slug = slugify(norm)
    for slug, info in tracks.items():
        if not _state_compatible(info):
            continue
        if slug == norm_slug:
            return slug, info
        for alias in info.get("aliases", []):
            if norm == alias.strip().lower():
                return slug, info

    # Pass 2: substring alias match (strictly state-checked; never let bare 'warwick' match 'warwick farm')
    for slug, info in tracks.items():
        if not _state_compatible(info):
            continue
        for alias in info.get("aliases", []):
            a_norm = alias.strip().lower()
            if a_norm in norm or (norm in a_norm and len(norm.split()) >= len(a_norm.split())):
                return slug, info
    return None


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace("$", "").replace(",", "").replace("kg", "").strip())
    except (ValueError, TypeError):
        return default


def extract_clean_price_flucs(
    raw_flucs: Any,
    opening_win: float = 0.0,
    live_win: float = 0.0,
    max_points: int = 8,
) -> List[float]:
    """
    Non-fatally extract and normalize up to `max_points` (default 8) meaningful price fluctuation
    points (> $1.00), deduplicating consecutive identical prices while preserving the opening price
    and the most recent moves.
    """
    try:
        cap = max(2, int(max_points))
        raw_vals: List[float] = []
        if isinstance(raw_flucs, (list, tuple)):
            for item in raw_flucs:
                val = _safe_float(item, 0.0)
                if val > 1.0:
                    raw_vals.append(round(val, 2))

        open_v = round(_safe_float(opening_win, 0.0), 2)
        live_v = round(_safe_float(live_win, 0.0), 2)

        if open_v > 1.0 and (not raw_vals or abs(raw_vals[0] - open_v) >= 0.01):
            raw_vals.insert(0, open_v)
        if live_v > 1.0 and (not raw_vals or abs(raw_vals[-1] - live_v) >= 0.01):
            raw_vals.append(live_v)

        deduped: List[float] = []
        for p in raw_vals:
            if not deduped or abs(deduped[-1] - p) >= 0.01:
                deduped.append(p)

        if len(deduped) > cap:
            deduped = [deduped[0]] + deduped[-(cap - 1) :]
        return deduped
    except Exception as exc:
        logger.debug("merge_price_flucs fallback to []: %s", exc)
        return []


def append_price_history_snapshot(
    existing_history: Any,
    price: Any,
    ts_iso: str,
    max_points: int = 12,
) -> List[Dict[str, Any]]:
    """
    Non-fatally append a `{ts, price}` snapshot to a runner's capped `price_history` list
    only when `price > 1.0` and differs from the last recorded price by >= $0.01.
    Preserves the earliest snapshot alongside the most recent moves when trimming.
    """
    try:
        cap = max(2, int(max_points))
        cleaned: List[Dict[str, Any]] = []
        if isinstance(existing_history, list):
            for entry in existing_history:
                if not isinstance(entry, dict):
                    continue
                p = round(_safe_float(entry.get("price"), 0.0), 2)
                ts = str(entry.get("ts") or "").strip()
                if p > 1.0 and ts:
                    if not cleaned or abs(cleaned[-1]["price"] - p) >= 0.01:
                        cleaned.append({"ts": ts, "price": p})

        new_p = round(_safe_float(price, 0.0), 2)
        ts_clean = str(ts_iso or "").strip()
        if new_p > 1.0 and ts_clean:
            if not cleaned or abs(cleaned[-1]["price"] - new_p) >= 0.01:
                cleaned.append({"ts": ts_clean, "price": new_p})

        if len(cleaned) > cap:
            cleaned = [cleaned[0]] + cleaned[-(cap - 1) :]
        return cleaned
    except Exception as exc:
        logger.debug("append_price_history_snapshot fallback to []: %s", exc)
        return []


_HORSE_COLOUR_MAP: Dict[str, str] = {
    "b": "Bay",
    "bay": "Bay",
    "br": "Brown",
    "brown": "Brown",
    "ch": "Chestnut",
    "chestnut": "Chestnut",
    "gr": "Grey",
    "grey": "Grey",
    "gray": "Grey",
    "blk": "Black",
    "bl": "Black",
    "black": "Black",
    "b/br": "Bay/Brown",
    "b or br": "Bay/Brown",
    "br/b": "Bay/Brown",
    "br/blk": "Brown/Black",
    "br or blk": "Brown/Black",
    "blk/br": "Brown/Black",
    "b/blk": "Bay/Black",
    "ro": "Roan",
    "rn": "Roan",
    "roan": "Roan",
    "gr/b": "Grey/Bay",
    "gr/br": "Grey/Brown",
    "gr/ch": "Grey/Chestnut",
    "gr/ro": "Grey/Roan",
    "ch/ro": "Chestnut/Roan",
    "wh": "White",
    "white": "White",
}


def normalize_horse_colour(raw: Any) -> str:
    """Normalize Ladbrokes coat colour codes (e.g. 'B' -> 'Bay', 'B/BR' -> 'Bay/Brown')."""
    if raw is None:
        return ""
    s = re.sub(r"\s+", " ", str(raw).replace(".", "").strip())
    if not s:
        return ""
    key = re.sub(r"\s*/\s*", "/", s.lower())
    if key in _HORSE_COLOUR_MAP:
        return _HORSE_COLOUR_MAP[key]
    if "/" in key:
        parts = [_HORSE_COLOUR_MAP.get(p.strip(), p.strip().title()) for p in key.split("/") if p.strip()]
        if parts:
            return "/".join(parts)
    return s.title()


def sanitize_gear_label(raw: Any) -> str:
    """
    Strip stray literal square brackets and list-item quotes from Ladbrokes gear payloads
    (e.g. `"[Tongue Tie]"` -> `"Tongue Tie"`, `["Blinkers", "Tongue Tie"]` -> `"Blinkers, Tongue Tie"`),
    matching `FullFormCard.tsx`'s `sanitizeGearLabel()` behavior while keeping clean/empty values intact.
    """
    if raw is None or isinstance(raw, dict):
        return ""
    if isinstance(raw, (list, tuple)):
        items: List[str] = []
        for elem in raw:
            cleaned = sanitize_gear_label(elem)
            if cleaned:
                items.append(cleaned)
        return ", ".join(items)
    text = str(raw).replace("[", "").replace("]", "")
    parts: List[str] = []
    for part in text.split(","):
        p = part.strip().strip("'\"").strip()
        if p:
            parts.append(p)
    return ", ".join(parts)


def normalize_speedmap(raw_speedmap: Any) -> Tuple[str, Optional[float], int]:
    """
    Normalize Ladbrokes speedmap payload into `(speedmap_label, settling_lengths, settling_position)`.
    Maps empty `{}` and invalid labels (e.g. 'invalid settling lengths') strictly to `('', None, 0)`
    so debutants & unmapped runners never receive fabricated settling data.
    """
    if not isinstance(raw_speedmap, dict) or not raw_speedmap:
        return "", None, 0
    raw_label = re.sub(r"\s+", " ", str(raw_speedmap.get("label") or "").strip())
    low = raw_label.lower()
    if not raw_label or "invalid" in low or low in ("unknown", "none", "n/a", "tba"):
        return "", None, 0
    sl = _safe_float(raw_speedmap.get("settling_lengths"), -1.0)
    settling_lengths: Optional[float] = round(sl, 2) if sl > 0 else None
    settling_pos = int(_safe_float(raw_speedmap.get("settling_position") or raw_speedmap.get("position"), 0))
    return raw_label, settling_lengths, settling_pos


def _parse_allowance(runner: Dict[str, Any]) -> float:
    raw = runner.get("allowance_weight")
    if raw:
        return _safe_float(raw, 0.0)
    app = str(runner.get("apprentice_indicator") or "")
    m = re.search(r"(\d+(?:\.\d+)?)", app)
    return float(m.group(1)) if m else 0.0


def normalize_track_condition_band(condition: str) -> str:
    c = (condition or "").lower()
    if "heavy" in c:
        return "Heavy"
    if "soft" in c:
        return "Soft"
    if "firm" in c:
        return "Firm"
    if "synth" in c or "poly" in c:
        return "Synthetic"
    return "Good"


def normalize_distance_band(distance_m: int) -> str:
    if distance_m <= 1200:
        return "Sprint"
    if distance_m <= 1600:
        return "Middle"
    return "Staying"


def _parse_run_iso_date(run: Dict[str, Any]) -> Optional[str]:
    """Extract YYYY-MM-DD from common Ladbrokes past-run date keys, or None if unavailable."""
    for key in ("start_date", "date", "meeting_date", "race_date", "start_time"):
        raw = run.get(key)
        if not raw:
            continue
        s = str(raw).strip()
        m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
        if m_iso:
            return m_iso.group(1)
        m_au = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s)
        if m_au:
            dd, mm, yyyy = int(m_au.group(1)), int(m_au.group(2)), int(m_au.group(3))
            return f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    return None


def filter_runs_before_date(runs: List[Dict[str, Any]], race_date_str: str) -> List[Dict[str, Any]]:
    """
    Strict historical lookahead guard: drop any past performance / trial entry whose
    start_date >= race_date_str so future runs never leak backward during historical rebuilds.
    """
    if not runs or not race_date_str:
        return list(runs or [])
    cutoff = str(race_date_str).strip()[:10]
    kept: List[Dict[str, Any]] = []
    for run in runs:
        if not isinstance(run, dict):
            continue
        rd = _parse_run_iso_date(run)
        if rd is not None and rd >= cutoff:
            continue
        kept.append(run)
    return kept


def normalize_apostrophe_casing(raw: Optional[str]) -> str:
    """
    Fix broken `.title()` apostrophe casing on horse/person names (e.g. "They'Reallsisters" -> "They'reallsisters",
    "Don'T" -> "Don't", "King'S" -> "King's", "I'M" -> "I'm") while preserving Irish/French single-letter
    surname/article prefixes ("O'Donnell", "D'Argento", "L'Amour", "M'Lady").
    """
    s = (raw or "").strip()
    if not s or ("'" not in s and "’" not in s):
        return s
    # Lowercase letters following an apostrophe when preceded by 2+ letters (e.g. They'Reallsisters -> They'reallsisters)
    s = re.sub(
        r"([A-Za-z]{2,})(['’])([A-Z][a-z]*)",
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3).lower()}",
        s,
    )
    # Fix single-letter "I'" contractions (I'M, I'Ll, I'Ve, I'D) without touching O'/D'/L'/M'
    s = re.sub(
        r"\b(I['’])(M|Ll|Ve|D)\b",
        lambda m: f"{m.group(1)}{m.group(2).lower()}",
        s,
    )
    return s


def normalize_person_name(raw: Optional[str]) -> str:
    """
    Normalize Australian jockey/trainer person names that arrive with broken `.title()` casing
    from Ladbrokes (e.g. "Shaun O'donnell" -> "Shaun O'Donnell", "Jye Mcneil" -> "Jye McNeil",
    "Kerrin Mcevoy" -> "Kerrin McEvoy", "Cian Macredmond" -> "Cian MacRedmond").
    """
    s = normalize_apostrophe_casing(raw)
    if not s:
        return ""
    s = re.sub(r"\b(O['’])([a-z])", lambda m: f"{m.group(1)}{m.group(2).upper()}", s)
    s = re.sub(r"\b(Mc)([a-z])([a-z]{2,})", lambda m: f"{m.group(1)}{m.group(2).upper()}{m.group(3)}", s)
    s = re.sub(r"\bMacredmond\b", "MacRedmond", s)
    return s


def _trim_snippet_cleanly(snippet: str, max_len: int = 420) -> str:
    """Trim editorial snippets cleanly at a sentence boundary (never mid-word or dangling clause)."""
    s = re.sub(r"\s+", " ", (snippet or "")).strip()
    if len(s) > max_len:
        window = s[:max_len]
        # Prefer the last full sentence boundary within the window (at least 120 chars in)
        sent_matches = list(re.finditer(r"[.!?](?=\s|$)", window))
        if sent_matches and sent_matches[-1].end() >= 120:
            s = window[: sent_matches[-1].end()].strip()
        else:
            # Fall back to last clean word boundary
            cut = window.rfind(" ")
            s = (window[:cut] if cut >= 100 else window).rstrip(" ,;:-")
    # Strip dangling trailing clauses left by upstream rival-mention cuts
    s = re.sub(
        r"[,;:\-\s]+\b(?:as\s+has|to\s+finish\s+(?:first|second|third|fourth|fifth)\s+to|having\s+(?:beaten|defeated|edged)|has\s+a\s+use|a\s+use)\s*$",
        "",
        s,
        flags=re.IGNORECASE,
    ).rstrip(" ,;:-")
    if s and s[-1] not in ".!?":
        s += "."
    return s


def extract_runner_preview_comments(race_comment: str, runners: List[Dict[str, Any]]) -> Dict[int, str]:
    """
    Parse Ladbrokes' official pre-race `race.comment` ('HORSE NAME (N) ...') into
    per-runner pre-race preview snippets keyed by runner_number.
    """
    text = re.sub(r"\s+", " ", (race_comment or "")).strip()
    if not text or not runners:
        return {}

    # Locate every 'UPPERCASE NAME (num)' anchor first; only allow bare-name fallback at sentence start
    # so rival horse names mentioned mid-sentence (e.g. "...having beaten WRITTEN WORDS here...") NEVER
    # chop a runner's sentence in half!
    anchors: List[Tuple[int, int]] = []
    seen_pos = set()
    for r in runners:
        rn = int(r.get("runner_number") or 0)
        name = (r.get("name") or "").strip()
        if rn <= 0 or len(name) < 3:
            continue
        # Primary pattern: exact Ladbrokes format "HORSE NAME (7)"
        pat_num = re.compile(rf"{re.escape(name)}\s*\(\s*{rn}\s*\)", re.IGNORECASE)
        m = pat_num.search(text)
        if m and m.start() not in seen_pos:
            anchors.append((m.start(), rn))
            seen_pos.add(m.start())
            continue
        # Sentence-start fallback ONLY (never split mid-clause on a rival mention)
        pat_sent_start = re.compile(rf"(?:^|[.!?]\s+)({re.escape(name)})\b", re.IGNORECASE)
        m2 = pat_sent_start.search(text)
        if m2 and m2.start(1) not in seen_pos:
            anchors.append((m2.start(1), rn))
            seen_pos.add(m2.start(1))

    if not anchors:
        return {}

    anchors.sort(key=lambda pair: pair[0])
    out: Dict[int, str] = {}
    for idx, (start_pos, rn) in enumerate(anchors):
        end_pos = anchors[idx + 1][0] if idx + 1 < len(anchors) else len(text)
        snippet = _trim_snippet_cleanly(text[start_pos:end_pos], max_len=420)
        if snippet:
            out[rn] = snippet
    return out


class LadbrokesSource:
    """Zero-key public Australian thoroughbred racing client (Ladbrokes Affiliates v1)."""

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http
        self.tracks = load_au_tracks()
        self._event_cache: Dict[str, Dict[str, Any]] = {}

    def _build_country_track_meta(self, name: str, slug: str, state: str, tier: str) -> Dict[str, Any]:
        preset = COUNTRY_TRACK_META.get(slug)
        if not preset:
            norm = (name or "").strip().lower()
            for k, v in COUNTRY_TRACK_META.items():
                if k in slug or v["name"].lower() in norm or norm in v["name"].lower():
                    preset = v
                    break
        if preset:
            return {
                **preset,
                "name": preset.get("name") or name,
                "aliases": [name, preset.get("name") or name],
                "state": state or preset.get("state", "AUS"),
                "tier": tier,
            }
        # Fallback geographic defaults by state
        state_coords = {
            "VIC": (-37.8136, 144.9631, "r1r0f9", "Anti-clockwise"),
            "NSW": (-33.8688, 151.2093, "r3gx2f", "Clockwise"),
            "QLD": (-27.4698, 153.0251, "r7hgdg", "Clockwise"),
            "SA": (-34.9285, 138.6007, "r1f90u", "Anti-clockwise"),
            "WA": (-31.9505, 115.8605, "qd66hv", "Anti-clockwise"),
            "TAS": (-42.8821, 147.3272, "r22u1t", "Anti-clockwise"),
        }
        lat, lon, gh, turn = state_coords.get((state or "").upper(), (-33.8688, 151.2093, "r3gx2f", "Clockwise"))
        return {
            "name": name,
            "aliases": [name],
            "state": state or "AUS",
            "tier": tier,
            "lat": lat,
            "lon": lon,
            "bom_geohash": gh,
            "turning": turn,
            "home_straight_m": 350,
            "home_straight_bearing": 180,
            "historical_bias": "Australian country feature circuit.",
        }

    def _evaluate_country_feature_prize_money(self, raw_meeting: Dict[str, Any]) -> Tuple[bool, float, float]:
        """
        Evaluate whether a non-Metro/Provincial AUS meeting qualifies as a 'Country Feature'
        (total_prize_money >= $300,000 OR max_race_prize_money >= $75,000).
        Uses inline prize fields if available; otherwise smartly probes cached race events
        (feature-named races first) and exits early when qualification is proven or unreachable.
        """
        raw_races = raw_meeting.get("races", []) or []
        if not raw_races:
            return False, 0.0, 0.0

        # Fast path: inline prize_money already present on meeting races
        inline_prizes = [_extract_inline_race_prize(rc) for rc in raw_races]
        if any(p > 0 for p in inline_prizes):
            tot = sum(inline_prizes)
            mx = max(inline_prizes)
            return qualifies_as_country_feature(tot, mx), tot, mx

        # Prioritize feature-named races (Cup, Jericho, Showcase, Classic, etc.) then late/early races
        def _probe_priority(rc: Dict[str, Any]) -> Tuple[int, int]:
            nm = (rc.get("name") or "").lower()
            rnum = int(rc.get("race_number") or 0)
            is_feat = any(kw in nm for kw in _FEATURE_RACE_KEYWORDS)
            if is_feat:
                return (0, -rnum)
            if rnum in (7, 8, 6):
                return (1, -rnum)
            if rnum == 1:
                return (2, rnum)
            return (3, rnum)

        ordered = sorted(raw_races, key=_probe_priority)
        n_total = len(ordered)
        checked_prizes: List[float] = []

        for idx, rc in enumerate(ordered):
            rid = rc.get("id")
            if not rid:
                continue
            try:
                ev = self.fetch_race_event(rid, use_cache=True)
                pm = float(ev.get("prize_money") or 0.0)
            except Exception as exc:
                logger.warning("Prize probe failed for %s R%s (%s): %s", raw_meeting.get("name"), rc.get("race_number"), rid, exc)
                pm = 0.0

            checked_prizes.append(pm)
            tot_so_far = sum(checked_prizes)
            mx_so_far = max(checked_prizes) if checked_prizes else 0.0

            # Immediate qualification as soon as either threshold is satisfied
            if qualifies_as_country_feature(tot_so_far, mx_so_far):
                return True, tot_so_far, mx_so_far

            # After probing at least 2 races (and all feature-named races), check if $300k total is still reachable
            remaining_races = ordered[idx + 1 :]
            has_unchecked_feature = any(
                any(kw in (rem.get("name") or "").lower() for kw in _FEATURE_RACE_KEYWORDS)
                for rem in remaining_races
            )
            if len(checked_prizes) >= 2 and not has_unchecked_feature:
                # Conservative upper bound: assume remaining unchecked races could average at most max(mx_so_far, 35000 if mx_so_far >= 27000 else mx_so_far * 1.25)
                est_cap_per_race = max(mx_so_far, 38000.0) if mx_so_far >= 28000.0 else max(mx_so_far * 1.25, 25000.0)
                if tot_so_far + (len(remaining_races) * est_cap_per_race) < COUNTRY_FEATURE_MIN_TOTAL_PRIZE:
                    return False, tot_so_far, mx_so_far

        tot_final = sum(checked_prizes)
        mx_final = max(checked_prizes) if checked_prizes else 0.0
        return qualifies_as_country_feature(tot_final, mx_final), tot_final, mx_final

    def fetch_aus_meetings(
        self,
        date_str: str,
        include_country: bool = False,
        include_country_features: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Fetch AUS thoroughbred meetings for YYYY-MM-DD.
        Includes Metro, Provincial, and (by default) Country Feature / Showcase meetings
        where total_prize_money >= $300,000 OR max_race_prize_money >= $75,000.
        """
        url = f"{LADBROKES_BASE}/meetings"
        params = {
            "category": "T",
            "date_from": date_str,
            "date_to": date_str,
            "enc": "json",
        }
        payload = self.http.get_json(url, params=params) or {}
        raw_meetings = payload.get("data", {}).get("meetings", []) or []

        filtered: List[Dict[str, Any]] = []
        for m in raw_meetings:
            if (m.get("country") or "").upper() != "AUS":
                continue
            name = (m.get("name") or "").strip()
            state = m.get("state") or "AUS"
            total_prize_money = 0.0
            max_race_prize_money = 0.0

            matched = match_track(name, self.tracks, state=state)
            if matched:
                slug, track_meta = matched
                tier = track_meta["tier"]
            else:
                slug = slugify(name)
                is_feature = False
                if include_country_features:
                    is_feature, total_prize_money, max_race_prize_money = self._evaluate_country_feature_prize_money(m)
                if is_feature:
                    tier = "Country Feature"
                    track_meta = self._build_country_track_meta(name, slug, state, tier)
                    logger.info(
                        "Included Country Feature meeting %s (%s): total_prize>=$%s, max_race>=$%s",
                        name,
                        state,
                        f"{total_prize_money:,.0f}",
                        f"{max_race_prize_money:,.0f}",
                    )
                elif include_country:
                    tier = "Country"
                    track_meta = self._build_country_track_meta(name, slug, state, tier)
                else:
                    continue

            races_summary = []
            for r in m.get("races", []) or []:
                races_summary.append(
                    {
                        "race_id": r.get("id"),
                        "race_number": int(r.get("race_number") or 0),
                        "name": r.get("name") or f"Race {r.get('race_number')}",
                        "start_time": r.get("start_time"),
                        "distance": int(r.get("distance") or 0),
                        "track_condition": r.get("track_condition") or m.get("track_condition") or "Good4",
                        "weather": r.get("weather") or "",
                        "status": r.get("status") or "Open",
                    }
                )
            races_summary.sort(key=lambda x: x["race_number"])

            filtered.append(
                {
                    "meeting_id": m.get("meeting"),
                    "meeting_slug": slug,
                    "date": date_str,
                    "name": name,
                    "display_name": track_meta.get("name", name),
                    "state": m.get("state") or track_meta.get("state", "AUS"),
                    "status": (m.get("status") or "").strip(),
                    "tier": tier,
                    "meeting_tier": tier,
                    "total_prize_money": total_prize_money,
                    "max_race_prize_money": max_race_prize_money,
                    "track_condition": m.get("track_condition") or "Good4",
                    "track_condition_band": normalize_track_condition_band(m.get("track_condition") or "Good4"),
                    "quaddie_races": [int(x) for x in (m.get("quaddie") or []) if str(x).isdigit()],
                    "early_quaddie_races": [
                        int(x)
                        for x in (m.get("early_quaddie") or m.get("early_quaddie_races") or [])
                        if str(x).isdigit()
                    ],
                    "track_meta": track_meta,
                    "races": races_summary,
                }
            )

        logger.info("Found %d AUS Metro/Provincial/Country Feature meetings for %s", len(filtered), date_str)
        return filtered

    def fetch_race_event(self, race_id: str, use_cache: bool = True) -> Dict[str, Any]:
        """Fetch detailed race card, runners, odds, flucs, speedmap, past runs, results & dividends."""
        if use_cache and race_id in self._event_cache:
            return json.loads(json.dumps(self._event_cache[race_id]))
        url = f"{LADBROKES_BASE}/events/{race_id}"
        payload = self.http.get_json(url, params={"enc": "json"}) or {}
        data = payload.get("data") or {}
        race = data.get("race") or {}
        runners_raw = data.get("runners") or []
        results_raw = data.get("results") or []
        dividends_raw = data.get("dividends") or []

        distance = int(race.get("distance") or 0)
        track_cond = race.get("track_condition") or "Good4"
        race_comment_raw = (race.get("comment") or "").strip()
        preview_by_num = extract_runner_preview_comments(race_comment_raw, runners_raw)

        runners: List[Dict[str, Any]] = []
        emergency_runners: List[Dict[str, Any]] = []
        has_any_drawn_barrier = any(int(x.get("barrier") or 0) > 0 for x in runners_raw)
        for r in runners_raw:
            odds = r.get("odds") or {}
            raw_flucs_arr = r.get("flucs") or r.get("price_flucs") or r.get("Flucs") or []
            flucs = [float(x) for x in raw_flucs_arr if _safe_float(x) > 0]
            fixed_win = _safe_float(odds.get("fixed_win"), 0.0)
            fixed_place = _safe_float(odds.get("fixed_place"), 0.0)
            opening_win = flucs[0] if flucs else fixed_win
            price_flucs = extract_clean_price_flucs(
                raw_flucs_arr,
                opening_win=opening_win,
                live_win=fixed_win,
                max_points=8,
            )

            weight_obj = r.get("weight") or {}
            allocated_w = _safe_float(weight_obj.get("allocated"), 57.0)
            total_w = _safe_float(weight_obj.get("total"), allocated_w)
            claim_kg = _parse_allowance(r)

            speedmap = r.get("speedmap") or {}
            past_perfs_raw = r.get("past_performances")
            jockey_perfs_raw = r.get("jockey_past_performances")
            past_perfs_list = past_perfs_raw if isinstance(past_perfs_raw, list) else []
            past_perfs_stats = past_perfs_raw if isinstance(past_perfs_raw, dict) else {}
            jockey_perfs_list = jockey_perfs_raw if isinstance(jockey_perfs_raw, list) else []
            jockey_perfs_stats = jockey_perfs_raw if isinstance(jockey_perfs_raw, dict) else {}

            raw_l20 = r.get("last_twenty_starts")
            l20_structured = [x for x in raw_l20 if isinstance(x, dict)] if isinstance(raw_l20, list) else []
            all_structured_runs = past_perfs_list + [x for x in l20_structured if x not in past_perfs_list]

            # Extract any genuine pre-race text fields & per-runner preview excerpt without inventing anything
            r_num = int(r.get("runner_number") or 0)
            direct_comment = (r.get("form_comment") or r.get("comment") or r.get("overview") or "").strip()
            race_preview_note = preview_by_num.get(r_num, "")
            form_comment = direct_comment or race_preview_note

            raw_indicators = r.get("form_indicators") or []
            form_indicators = [
                {"name": str(fi.get("name") or ""), "group": str(fi.get("group") or ""), "negative": bool(fi.get("negative", False))}
                for fi in raw_indicators
                if isinstance(fi, dict) and fi.get("name")
            ]
            stewards_notes = self._extract_stewards_from_past_runs(all_structured_runs)
            stewards_notes = list(dict.fromkeys(stewards_notes + self._extract_stewards_from_text(form_comment, race_preview_note)))
            trial_runs = self._extract_trials_from_past_runs(all_structured_runs)
            vet_notes = self._extract_vet_notes(form_comment, stewards_notes, race_preview_note)

            raw_jockey = (r.get("jockey") or "").strip()
            raw_trainer = (r.get("trainer_name") or "").strip()
            raw_silk_colours = (r.get("silk_colours") or r.get("colours") or "").strip()
            raw_ded = r.get("deduction")
            has_official_ded = isinstance(raw_ded, dict) and ("win" in raw_ded or "place" in raw_ded)
            win_ded_cents: Optional[int] = (
                int(round(_safe_float(raw_ded.get("win"), 0.0) * 100)) if has_official_ded else None
            )
            place_ded_cents: Optional[int] = (
                int(round(_safe_float(raw_ded.get("place"), 0.0) * 100)) if has_official_ded else None
            )

            scratch_time_utc: Optional[str] = None
            raw_epoch = r.get("scratch_time")
            raw_iso = r.get("scr_time")
            if raw_epoch is not None and str(raw_epoch).strip().isdigit() and int(str(raw_epoch).strip()) > 1_000_000_000:
                scratch_time_utc = datetime.fromtimestamp(int(str(raw_epoch).strip()), tz=timezone.utc).isoformat()
            elif isinstance(raw_iso, str) and raw_iso.strip():
                s_iso = raw_iso.strip()
                if s_iso.isdigit() and int(s_iso) > 1_000_000_000:
                    scratch_time_utc = datetime.fromtimestamp(int(s_iso), tz=timezone.utc).isoformat()
                else:
                    try:
                        parsed_dt = datetime.fromisoformat(s_iso.replace("Z", "+00:00"))
                        scratch_time_utc = parsed_dt.astimezone(timezone.utc).isoformat()
                    except ValueError:
                        scratch_time_utc = None

            if has_official_ded:
                if (win_ded_cents or 0) > 0 or (place_ded_cents or 0) > 0:
                    deduction_status = "applied"
                elif fixed_win > 1.0 or fixed_place > 1.0 or bool(flucs):
                    deduction_status = "none"
                else:
                    deduction_status = "pre_market"
            else:
                deduction_status = "unknown"

            colour_val = normalize_horse_colour(r.get("colour"))
            sm_label, sm_lengths, sm_pos = normalize_speedmap(speedmap)
            raw_barrier = int(r.get("barrier") or 0)
            is_scratched_flag = bool(r.get("is_scratched", False))
            explicit_emergency = bool(
                r.get("is_emergency")
                or r.get("emergency")
                or r.get("is_reserve")
                or r.get("emergency_indicator")
                or re.search(r"\(\s*em\d*\s*\)\s*$", str(r.get("name") or ""), re.IGNORECASE)
            )
            is_unpromoted_emergency = bool(
                (not is_scratched_flag)
                and raw_barrier == 0
                and (explicit_emergency or (has_any_drawn_barrier and r_num > 0))
            )

            runner_rec = {
                    "entrant_id": r.get("entrant_id") or "",
                    "runner_number": r_num,
                    "name": normalize_apostrophe_casing(r.get("name")),
                    "barrier": raw_barrier,
                    "is_scratched": is_scratched_flag,
                    "is_emergency": explicit_emergency or is_unpromoted_emergency,
                    **({"is_unpromoted_emergency": True} if is_unpromoted_emergency else {}),
                    "jockey": normalize_person_name(raw_jockey) or "TBA",
                    "trainer": normalize_person_name(raw_trainer) or "Unknown",
                    "trainer_location": (r.get("trainer_location") or "").strip(),
                    "apprentice_claim_kg": claim_kg,
                    "weight_allocated": allocated_w,
                    "weight_carried": max(48.0, total_w - claim_kg) if total_w == allocated_w and claim_kg > 0 else total_w,
                    "gear": sanitize_gear_label(r.get("gear")),
                    "sire": normalize_apostrophe_casing(r.get("sire")),
                    "dam": normalize_apostrophe_casing(r.get("dam")),
                    "breeding": (r.get("breeding") or "").strip(),
                    "age": int(r.get("age") or 0),
                    "sex": (r.get("sex") or "").strip(),
                    **({"colour": colour_val} if colour_val else {}),
                    "prize_money": _safe_float(r.get("prize_money"), 0.0),
                    "last_twenty_starts": (
                        raw_l20
                        if isinstance(raw_l20, list)
                        else (raw_l20 or "").strip()
                    ),
                    "silk_url": r.get("silk_url_64x64") or r.get("silk_url_128x128") or "",
                    "silk_colours": raw_silk_colours,
                    "favourite": bool(r.get("favourite", False)),
                    "mover": bool(r.get("mover", False)),
                    "opening_win": opening_win,
                    "live_win": fixed_win,
                    "live_place": fixed_place,
                    "flucs": flucs,
                    "price_flucs": price_flucs,
                    "speedmap_label": sm_label,
                    "settling_lengths": sm_lengths,
                    "settling_position": sm_pos,
                    "form_comment": form_comment,
                    "race_preview_note": race_preview_note,
                    "form_indicators": form_indicators,
                    "stewards_notes": stewards_notes,
                    "vet_notes": vet_notes,
                    "vet_clean_notes": [],
                    "trial_runs": trial_runs,
                    "blog_notes": [],
                    "nsw_freefields_checked": False,
                    "past_performances": past_perfs_list,
                    "past_performance_stats": past_perfs_stats,
                    "jockey_past_performances": jockey_perfs_list,
                    "jockey_stats": jockey_perfs_stats,
                    "deduction_status": deduction_status,
                    **(
                        {
                            "win_deduction_cents": win_ded_cents,
                            "place_deduction_cents": place_ded_cents,
                            "deduction_source": "official",
                        }
                        if has_official_ded
                        else {}
                    ),
                    **({"scratch_time_utc": scratch_time_utc} if scratch_time_utc else {}),
            }
            if is_unpromoted_emergency:
                emergency_runners.append(runner_rec)
            else:
                runners.append(runner_rec)

        runners.sort(key=lambda x: x["runner_number"])
        emergency_runners.sort(key=lambda x: x["runner_number"])

        scratched_runners: List[Dict[str, Any]] = []
        scratched_numbers: List[int] = []
        for rr in runners:
            if not rr.get("is_scratched"):
                continue
            rn_i = int(rr["runner_number"])
            scratched_numbers.append(rn_i)
            j_clean = str(rr.get("jockey") or "").strip()
            if j_clean.lower() in ("unknown", "tba", "not notified", "none"):
                j_clean = ""
            t_clean = str(rr.get("trainer") or "").strip()
            if t_clean.lower() in ("unknown", "none"):
                t_clean = ""
            s_entry: Dict[str, Any] = {
                "runner_number": rn_i,
                "name": rr.get("name") or f"Runner #{rn_i}",
                "barrier": int(rr.get("barrier") or 0),
                "jockey": j_clean,
                "trainer": t_clean,
                "silk_url": rr.get("silk_url") or "",
                "silk_colours": rr.get("silk_colours") or "",
                "is_scratched": True,
                "deduction_status": rr.get("deduction_status") or "unknown",
            }
            if rr.get("win_deduction_cents") is not None:
                s_entry["win_deduction_cents"] = int(rr["win_deduction_cents"])
                s_entry["deduction_source"] = rr.get("deduction_source") or "official"
            if rr.get("place_deduction_cents") is not None:
                s_entry["place_deduction_cents"] = int(rr["place_deduction_cents"])
            if rr.get("scratch_time_utc"):
                s_entry["scratch_time_utc"] = rr["scratch_time_utc"]
            if float(rr.get("live_win") or 0.0) > 1.0:
                s_entry["pre_scratch_win_odds"] = round(float(rr["live_win"]), 2)
            if float(rr.get("live_place") or 0.0) > 1.0:
                s_entry["pre_scratch_place_odds"] = round(float(rr["live_place"]), 2)
            scratched_runners.append(s_entry)

        parsed_results = [
            {
                "position": int(res.get("position") or 0),
                "runner_number": int(res.get("runner_number") or 0),
                "name": (res.get("name") or "").strip(),
                "barrier": int(res.get("barrier") or 0),
                "margin_length": _safe_float(res.get("margin_length"), 0.0),
                "entrant_id": res.get("entrant_id") or "",
            }
            for res in results_raw
            if int(res.get("position") or 0) > 0
        ]
        parsed_results.sort(key=lambda x: x["position"])

        parsed_dividends = self._parse_dividends(dividends_raw)

        # Optional protest / correct-weight metadata (gracefully defaults when absent)
        protest_raw = race.get("protest") or data.get("protest") or {}
        protest_status_str = str(
            race.get("protest_status")
            or (protest_raw.get("status") if isinstance(protest_raw, dict) else protest_raw)
            or ""
        ).strip()
        protest_status_l = protest_status_str.lower()
        protest_lodged = bool(
            race.get("protest_lodged")
            or (isinstance(protest_raw, dict) and protest_raw.get("lodged"))
            or any(k in protest_status_l for k in ("lodged", "pending", "under protest", "hearing"))
        )
        protest_upheld = bool(
            race.get("protest_upheld")
            or (isinstance(protest_raw, dict) and protest_raw.get("upheld"))
            or ("upheld" in protest_status_l)
        )
        protest_summary = str(
            race.get("protest_summary")
            or (protest_raw.get("summary") if isinstance(protest_raw, dict) else "")
            or (protest_status_str if (protest_lodged or protest_upheld) else "")
        ).strip()
        relegated_numbers = [
            int(x)
            for x in (
                race.get("relegated_numbers")
                or (protest_raw.get("relegated_numbers") if isinstance(protest_raw, dict) else [])
                or []
            )
            if str(x).strip().isdigit() and int(str(x).strip()) > 0
        ]
        promoted_numbers = [
            int(x)
            for x in (
                race.get("promoted_numbers")
                or (protest_raw.get("promoted_numbers") if isinstance(protest_raw, dict) else [])
                or []
            )
            if str(x).strip().isdigit() and int(str(x).strip()) > 0
        ]

        official_sub: Optional[int] = None
        for sub_key in ("substitute", "tote_substitute", "substitute_runner_number", "official_substitute"):
            raw_sub = race.get(sub_key)
            if raw_sub is not None and str(raw_sub).strip().isdigit():
                sub_i = int(str(raw_sub).strip())
                if sub_i > 0:
                    official_sub = sub_i
                    break

        result_payload = {
            "race_id": race_id,
            "meeting_id": race.get("meeting_id") or "",
            "meeting_name": race.get("meeting_name") or race.get("display_meeting_name") or "",
            "race_number": int(race.get("race_number") or 0),
            "name": race.get("description") or f"Race {race.get('race_number')}",
            "status": race.get("status") or "Open",
            "advertised_start": race.get("advertised_start_string") or "",
            "distance": distance,
            "distance_band": normalize_distance_band(distance),
            "track_condition": track_cond,
            "track_condition_band": normalize_track_condition_band(track_cond),
            "rail_position": (race.get("rail_position") or "True").strip(),
            "track_direction": (race.get("track_direction") or "").strip(),
            "track_home_straight": int(_safe_float(race.get("track_home_straight"), 0)),
            "weather_code": (race.get("weather") or "").strip(),
            "race_comment": (race.get("comment") or "").strip(),
            "prize_money": _safe_float(
                (race.get("prize_monies") or {}).get("total_value")
                if isinstance(race.get("prize_monies"), dict)
                else race.get("prize_monies"),
                0.0,
            ),
            "positions_paid": int(race.get("positions_paid") or 3),
            "official_substitute": official_sub,
            "protest_lodged": protest_lodged,
            "protest_upheld": protest_upheld,
            "protest_summary": protest_summary,
            "relegated_numbers": relegated_numbers,
            "promoted_numbers": promoted_numbers,
            "runners": runners,
            "emergency_runners": emergency_runners,
            "scratched_runners": scratched_runners,
            "scratched_numbers": scratched_numbers,
            "results": parsed_results,
            "dividends": parsed_dividends,
        }
        if use_cache:
            self._event_cache[race_id] = json.loads(json.dumps(result_payload))
        return result_payload

    @staticmethod
    def _extract_stewards_from_past_runs(past_perfs: List[Dict[str, Any]]) -> List[str]:
        notes: List[str] = []
        seen = set()
        for pp in past_perfs:
            if not isinstance(pp, dict):
                continue
            for key in (
                "stewards_comment",
                "stewards_report",
                "stewards",
                "in_running_comment",
                "in_running",
                "run_comment",
                "comment",
                "notes",
                "summary",
            ):
                val = (pp.get(key) or "").strip() if isinstance(pp.get(key), str) else ""
                if val and len(val) > 8 and val not in seen:
                    notes.append(val)
                    seen.add(val)
        return notes

    @staticmethod
    def _extract_stewards_from_text(*texts: str) -> List[str]:
        """Extract nationwide stewards/in-running excuse or warning cues from pre-race runner comments."""
        signal_kws = (
            "checked", "held up", "blocked", "wide throughout", "wide without cover", "raced wide",
            "wide gate", "no cover", "slow to begin", "slow away", "missed the start", "awkwardly away",
            "hampered", "eased", "bumped", "interference", "restricted room", "traffic", "crowded",
            "squeezed", "unlucky", "no luck", "pocketed", "too far back", "vet exam", "lame",
            "bleed", "bleeder", "overraced", "raced keenly", "hung out", "hung in", "failed to respond",
            "weakened", "tailed off",
        )
        hits: List[str] = []
        for t in texts:
            s = (t or "").strip()
            if not s:
                continue
            sl = s.lower()
            if any(kw in sl for kw in signal_kws):
                hits.append(s[:220])
        return hits

    @staticmethod
    def _extract_trials_from_past_runs(past_perfs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        trials: List[Dict[str, Any]] = []
        for pp in past_perfs:
            if not isinstance(pp, dict):
                continue
            cls = " ".join(
                str(pp.get(k) or "")
                for k in ("race_type", "type", "class", "race_class", "name", "description")
            ).lower()
            if "trial" in cls or "jumpout" in cls or "jump-out" in cls or "barrier" in cls or bool(pp.get("is_trial")):
                trials.append(pp)
        return trials

    @staticmethod
    def _extract_vet_notes(form_comment: str, stewards_notes: List[str], race_preview_note: str = "") -> List[str]:
        vet_keywords = (
            "vet exam", "vet", "lame", "bleed", "bleeder", "epistaxis", "injury",
            "surgery", "tendon", "respiratory", "cardiac", "tied up", "sore",
        )
        combined = [form_comment, race_preview_note] + list(stewards_notes or [])
        hits: List[str] = []
        seen = set()
        for t in combined:
            s = (t or "").strip()
            if s and s not in seen and any(kw in s.lower() for kw in vet_keywords):
                hits.append(s[:220])
                seen.add(s)
        return hits

    @staticmethod
    def _parse_dividends(dividends_raw: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Extract Best Tote Win/Place and official Quinella, Exacta, Trifecta, First4, Quaddie,
        Early Quaddie, and Running Double dividends.
        Also stores per-combination maps (`*_by_combo`) keyed by official `positions` (with
        canonical sorted `min-max` keys for Quinella) so dead-heat races sum exact payouts.
        """
        win_divs: Dict[int, List[float]] = {}
        place_divs: Dict[int, List[float]] = {}
        exotics: Dict[str, List[float]] = {
            "quinella": [],
            "exacta": [],
            "trifecta": [],
            "first4": [],
            "quaddie": [],
            "early_quaddie": [],
            "running_double": [],
        }
        exotics_by_combo: Dict[str, Dict[str, List[float]]] = {
            "quinella": {},
            "exacta": {},
            "trifecta": {},
            "first4": {},
            "quaddie": {},
            "early_quaddie": {},
            "running_double": {},
        }

        def _combo_key(pos_list: Any, expected_len: int, unordered: bool = False) -> Optional[str]:
            if not isinstance(pos_list, list) or len(pos_list) != expected_len:
                return None
            try:
                if all(isinstance(p, dict) for p in pos_list):
                    ordered = sorted(pos_list, key=lambda p: int(p.get("position") or 0))
                    nums = [int(p.get("runner_number") or 0) for p in ordered]
                else:
                    nums = [int(p) for p in pos_list]
                if all(n > 0 for n in nums):
                    if unordered:
                        nums = sorted(nums)
                    return "-".join(str(n) for n in nums)
            except (TypeError, ValueError, AttributeError):
                return None
            return None

        for d in dividends_raw:
            if not isinstance(d, dict):
                continue
            pname_raw = (d.get("product_name") or d.get("type") or "").strip().lower()
            pname_norm = re.sub(r"[^a-z0-9]+", "_", pname_raw).strip("_")
            val = _safe_float(d.get("dividend"), 0.0)
            if val <= 0:
                continue
            positions = d.get("positions") or []
            if "running_double" in pname_norm or ("running" in pname_raw and "double" in pname_raw):
                exotics["running_double"].append(val)
                ck = _combo_key(positions, 2)
                if ck:
                    exotics_by_combo["running_double"].setdefault(ck, []).append(val)
            elif "win" in pname_raw and "double" not in pname_raw and positions:
                rn = int(positions[0].get("runner_number") or 0)
                if rn:
                    win_divs.setdefault(rn, []).append(val)
            elif "place" in pname_raw and positions:
                rn = int(positions[0].get("runner_number") or 0)
                if rn:
                    place_divs.setdefault(rn, []).append(val)
            elif "quinella" in pname_norm:
                exotics["quinella"].append(val)
                ck = _combo_key(positions, 2, unordered=True)
                if ck:
                    exotics_by_combo["quinella"].setdefault(ck, []).append(val)
            elif "exacta" in pname_norm:
                exotics["exacta"].append(val)
                ck = _combo_key(positions, 2)
                if ck:
                    exotics_by_combo["exacta"].setdefault(ck, []).append(val)
            elif "trifecta" in pname_norm:
                exotics["trifecta"].append(val)
                ck = _combo_key(positions, 3)
                if ck:
                    exotics_by_combo["trifecta"].setdefault(ck, []).append(val)
            elif (
                pname_norm in ("first_4", "first4", "first_four", "firstfour", "superfecta")
                or ("first" in pname_raw and ("4" in pname_raw or "four" in pname_raw))
                or "superfecta" in pname_raw
            ):
                exotics["first4"].append(val)
                ck = _combo_key(positions, 4)
                if ck:
                    exotics_by_combo["first4"].setdefault(ck, []).append(val)
            elif ("quaddie" in pname_norm or "quadrella" in pname_norm) and "early" in pname_norm:
                exotics["early_quaddie"].append(val)
                ck = _combo_key(positions, 4)
                if ck:
                    exotics_by_combo["early_quaddie"].setdefault(ck, []).append(val)
            elif ("quaddie" in pname_norm or "quadrella" in pname_norm) and "early" not in pname_norm:
                exotics["quaddie"].append(val)
                ck = _combo_key(positions, 4)
                if ck:
                    exotics_by_combo["quaddie"].setdefault(ck, []).append(val)

        return {
            "best_tote_win": {str(k): round(max(v), 2) for k, v in win_divs.items()},
            "best_tote_place": {str(k): round(max(v), 2) for k, v in place_divs.items()},
            "quinella": round(max(exotics["quinella"]), 2) if exotics["quinella"] else None,
            "exacta": round(max(exotics["exacta"]), 2) if exotics["exacta"] else None,
            "trifecta": round(max(exotics["trifecta"]), 2) if exotics["trifecta"] else None,
            "first4": round(max(exotics["first4"]), 2) if exotics["first4"] else None,
            "quaddie": round(max(exotics["quaddie"]), 2) if exotics["quaddie"] else None,
            "early_quaddie": round(max(exotics["early_quaddie"]), 2) if exotics["early_quaddie"] else None,
            "running_double": round(max(exotics["running_double"]), 2) if exotics["running_double"] else None,
            "quinella_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["quinella"].items()},
            "exacta_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["exacta"].items()},
            "trifecta_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["trifecta"].items()},
            "first4_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["first4"].items()},
            "quaddie_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["quaddie"].items()},
            "early_quaddie_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["early_quaddie"].items()},
            "running_double_by_combo": {ck: round(max(vs), 2) for ck, vs in exotics_by_combo["running_double"].items()},
        }
