from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.engine.scorer_23pt import NEUTRAL_SCORE, NO_DATA_LABEL, STRICT_TEXT_FACTORS, clamp, load_factor_weights
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.podcast_feed import download_podcast_audio, fetch_podcast_transcript_text
from pipeline.src.sources.youtube import canonical_youtube_url, extract_video_id
from pipeline.src.sources.youtube_feed import is_eligible_preview_duration

logger = logging.getLogger(__name__)

PRIMARY_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODEL = "gemini-2.5-flash-lite"
MIN_GEMINI_SPACING_SECONDS = 10.0
GEMINI_REQUEST_TIMEOUT_MS = 75_000   # 75s hard per-request HTTP timeout (google-genai HttpOptions.timeout is in ms)
GEMINI_MEDIA_TIMEOUT_MS = 120_000    # 120s hard per-request timeout for multimodal YouTube/MP3 uploads & extraction

_JARGON_BLOCK_RE = re.compile(
    r"\b(?:bayes(?:\s+sr)?|no-?vig|model\s+lean|fair\s+market|\+?ev\b|rating\s+\d+(?:\.\d+)?/100|rated\s+\$\d)",
    re.IGNORECASE,
)
_LITERAL_TAB_RE = re.compile(r"#tab\b", re.IGNORECASE)
_DANGLING_PREP_RE = re.compile(
    r"\s+\b(?:at|in|for|of|to|by|with|on|from|into|over|under|as|and|or|the|a|an)\s*$",
    re.IGNORECASE,
)


def normalize_runner_gender_pronouns(text: str, sex: Optional[str]) -> str:
    """
    Deterministic sex -> pronoun/noun validator for Australian racing prose (`ai_note`, `form_comment`, blurbs).
    Fixes mismatches such as calling a Gelding 'Debutante' or 'she', or calling a Filly/Mare 'gelding' or 'he/his'.
    Preserves female-jockey references ('her ride/mount/mnt') and race-class terms ('Fillies & Mares').
    Also cleans awkward editorial idioms ('is near enough' -> 'reads well enough', 'a Mdn' -> 'a maiden').
    """
    s = (text or "").strip()
    if not s:
        return s

    s = re.sub(r"\bis\s+near\s+enough\b", "reads well enough", s, flags=re.IGNORECASE)
    s = re.sub(r"\ba\s+Mdn\b", "a maiden", s)
    s = re.sub(r"\bin\s+Mdn\b", "in maiden", s)
    s = re.sub(r"\bwill\s+be\s+hoping\s+the\s+run\s+along\b", "will be hoping they roll along", s, flags=re.IGNORECASE)

    sx = str(sex or "").strip().upper()[:1]
    if sx not in ("G", "C", "H", "E", "R", "F", "M"):
        return s

    def _match_case(orig: str, repl: str) -> str:
        if orig.isupper():
            return repl.upper()
        if orig[0].isupper():
            return repl[0].upper() + repl[1:]
        return repl

    if sx in ("G", "C", "H", "E", "R"):
        male_noun = "colt" if sx == "C" else ("entire" if sx in ("H", "E") else "gelding")
        s = re.sub(r"\bdebutante\b", lambda m: _match_case(m.group(0), "debutant"), s, flags=re.IGNORECASE)
        s = re.sub(r"\bherself\b", lambda m: _match_case(m.group(0), "himself"), s, flags=re.IGNORECASE)
        s = re.sub(r"\bshe\b", lambda m: _match_case(m.group(0), "he"), s, flags=re.IGNORECASE)
        s = re.sub(r"\bhers\b", lambda m: _match_case(m.group(0), "his"), s, flags=re.IGNORECASE)
        s = re.sub(
            r"\bher\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions)\b)",
            lambda m: _match_case(m.group(0), "his"),
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(
            r"\b(?:filly|mare)\b(?!\s*(?:&|and)\s*(?:mares?|fillies)\b)",
            lambda m: _match_case(m.group(0), male_noun),
            s,
            flags=re.IGNORECASE,
        )
    elif sx in ("F", "M"):
        fem_noun = "filly" if sx == "F" else "mare"
        s = re.sub(r"\bdebutant\b", lambda m: _match_case(m.group(0), "debutante"), s, flags=re.IGNORECASE)
        s = re.sub(r"\bhimself\b", lambda m: _match_case(m.group(0), "herself"), s, flags=re.IGNORECASE)
        s = re.sub(r"\bhe\b", lambda m: _match_case(m.group(0), "she"), s, flags=re.IGNORECASE)
        s = re.sub(r"\bhim\b", lambda m: _match_case(m.group(0), "her"), s, flags=re.IGNORECASE)
        s = re.sub(
            r"\bhis\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions)\b)",
            lambda m: _match_case(m.group(0), "her"),
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(
            r"\b(?:gelding|colt|stallion)\b",
            lambda m: _match_case(m.group(0), fem_noun),
            s,
            flags=re.IGNORECASE,
        )
    return s


# RISA / Racing Australia uppercase track codes expanded in prose so raw codes never leak (e.g. "NHIL victory" -> "Nhill victory")
_RISA_TRACK_CODE_MAP: Dict[str, str] = {
    # VIC
    "NHIL": "Nhill",
    "FLEM": "Flemington",
    "CAUL": "Caulfield",
    "CAUH": "Caulfield Heath",
    "MORN": "Mornington",
    "SANH": "Sandown Hillside",
    "SANL": "Sandown Lakeside",
    "SAND": "Sandown",
    "PAKM": "Pakenham",
    "PAKS": "Pakenham Synthetic",
    "CRAN": "Cranbourne",
    "GEEL": "Geelong",
    "BEND": "Bendigo",
    "BDGO": "Bendigo",
    "BRAT": "Ballarat",
    "BRTS": "Ballarat Synthetic",
    "SALE": "Sale",
    "WERR": "Werribee",
    "WNBL": "Warrnambool",
    "SEYM": "Seymour",
    "KILM": "Kilmore",
    "KYNE": "Kyneton",
    "WANG": "Wangaratta",
    "WOD": "Wodonga",
    "ECHA": "Echuca",
    "SWAN": "Swan Hill",
    "HSHM": "Horsham",
    "STAW": "Stawell",
    "ARAT": "Ararat",
    "TRAR": "Traralgon",
    "BAIR": "Bairnsdale",
    "BLLA": "Benalla",
    "YVL": "Yarra Valley",
    "COLC": "Colac",
    "TER": "Terang",
    "CAMP": "Camperdown",
    "MORT": "Mortlake",
    "MILD": "Mildura",
    # NSW & ACT
    "RAND": "Randwick",
    "RHIL": "Rosehill",
    "CANT": "Canterbury",
    "KENS": "Kensington",
    "W FM": "Warwick Farm",
    "WFM": "Warwick Farm",
    "NCLE": "Newcastle",
    "K GR": "Kembla Grange",
    "KGR": "Kembla Grange",
    "HAWK": "Hawkesbury",
    "GOSF": "Gosford",
    "WYNG": "Wyong",
    "CANB": "Canberra",
    "SCON": "Scone",
    "SCNE": "Scone",
    "TAMW": "Tamworth",
    "WAGG": "Wagga",
    "ALBY": "Albury",
    "GOUL": "Goulburn",
    "NOWR": "Nowra",
    "BATH": "Bathurst",
    "ORAN": "Orange",
    "DUBB": "Dubbo",
    "MDGE": "Mudgee",
    "GRAF": "Grafton",
    "COFF": "Coffs Harbour",
    "PMQ": "Port Macquarie",
    "TARE": "Taree",
    "MWBK": "Muswellbrook",
    "QBYN": "Queanbeyan",
    "MREE": "Moree",
    "LISM": "Lismore",
    "BLNA": "Ballina",
    "CBLE": "Coonamble",
    "CESS": "Cessnock",
    "KEMP": "Kempsey",
    "INVL": "Inverell",
    "WCHA": "Walcha",
    "ARM": "Armidale",
    "GUNN": "Gunnedah",
    "QUIR": "Quirindi",
    "WELL": "Wellington",
    "PRKS": "Parkes",
    "FORB": "Forbes",
    "COWR": "Cowra",
    "GUND": "Gundagai",
    "MRYA": "Moruya",
    "SAPH": "Sapphire Coast",
    # SA
    "MUBR": "Murray Bridge",
    "MRPK": "Morphettville Parks",
    "MORP": "Morphettville",
    "GAWL": "Gawler",
    "BKVA": "Balaklava",
    "OAKB": "Oakbank",
    "SBYN": "Strathalbyn",
    "BORD": "Bordertown",
    "NARA": "Naracoorte",
    "PNLA": "Penola",
    "MTG": "Mount Gambier",
    "PTL": "Port Lincoln",
    "HDON": "Halidon",
    "CLRE": "Clare",
    "PTAU": "Port Augusta",
    "STKY": "Streaky Bay",
    # QLD
    "E FM": "Eagle Farm",
    "EFM": "Eagle Farm",
    "DOOM": "Doomben",
    "SCST": "Sunshine Coast",
    "SCSP": "Sunshine Coast Poly",
    "GCST": "Gold Coast",
    "GCSP": "Gold Coast Poly",
    "IPSW": "Ipswich",
    "TWBA": "Toowoomba",
    "TWBI": "Toowoomba Inner",
    "DEAG": "Deagon",
    "BDST": "Beaudesert",
    "GATT": "Gatton",
    "DALB": "Dalby",
    "KCOY": "Kilcoy",
    "CHIN": "Chinchilla",
    "WARW": "Warwick",
    "ROCK": "Rockhampton",
    "TOWN": "Townsville",
    "MKAY": "Mackay",
    "CRNS": "Cairns",
    "ROMA": "Roma",
    "GOON": "Goondiwindi",
    "GYMP": "Gympie",
    "YEPP": "Yeppoon",
    "BUND": "Bundaberg",
    "EMER": "Emerald",
    "GAYN": "Gayndah",
    "MACK": "Mackay",
    # WA
    "ASCT": "Ascot",
    "BLMT": "Belmont",
    "PINJ": "Pinjarra",
    "PINS": "Pinjarra",
    "BUNB": "Bunbury",
    "NTHM": "Northam",
    "ABNY": "Albany",
    "GTON": "Geraldton",
    "GERA": "Geraldton",
    "KALG": "Kalgoorlie",
    "LARK": "Lark Hill",
    "NGIN": "Narrogin",
    "ESPR": "Esperance",
    "MTBA": "Mount Barker",
    "YORK": "York",
    # TAS & NT
    "HOBT": "Hobart",
    "LAUN": "Launceston",
    "DEVS": "Devonport",
    "LFRD": "Longford",
    "DRWN": "Darwin",
    "ALSP": "Alice Springs",
}

_RISA_CODE_ALT = "|".join(
    re.escape(k) for k in sorted(_RISA_TRACK_CODE_MAP.keys(), key=len, reverse=True)
)
_RISA_CODE_STANDALONE_RE = re.compile(rf"(?<![A-Za-z0-9])({_RISA_CODE_ALT})(?![A-Za-z0-9])")


def expand_risa_track_codes_in_prose(text: str) -> str:
    """Replace standalone uppercase RISA track codes in prose (e.g. 'NHIL victory' -> 'Nhill victory')."""
    if not text:
        return ""
    return _RISA_CODE_STANDALONE_RE.sub(lambda m: _RISA_TRACK_CODE_MAP.get(m.group(1), m.group(1)), text)


def sanitize_race_preview(raw: Any, max_chars: int = 650) -> Optional[str]:
    """
    Strictly validate and sanitize an optional Gemini-generated `race_preview`.
    Returns `None` if empty, too short (<40 chars), or polluted with modelling jargon
    so the frontend gracefully falls back to its deterministic preview.
    """
    try:
        if not isinstance(raw, str):
            return None
        text = re.sub(r"\s+", " ", raw).strip()
        # Strip accidental markdown bolding (frontend bolds #tab Name tokens safely via JSX)
        text = text.replace("**", "").replace("__", "").strip()
        text = expand_risa_track_codes_in_prose(text)
        if len(text) < 40:
            return None
        if _JARGON_BLOCK_RE.search(text) or _LITERAL_TAB_RE.search(text):
            return None
        if len(text) > max_chars:
            cut = text[: max_chars - 1]
            last_period = cut.rfind(".")
            if last_period >= int(max_chars * 0.55):
                text = cut[: last_period + 1].strip()
            else:
                sp = cut.rfind(" ")
                text = (cut[:sp] if sp > int(max_chars * 0.6) else cut).rstrip(",;:- ")
        trailing_punct = text[-1] if text and text[-1] in ".!?" else ""
        body = text[:-1].strip() if trailing_punct else text
        for _ in range(3):
            cleaned = _DANGLING_PREP_RE.sub("", body).rstrip(",;:- ").strip()
            if cleaned == body:
                break
            body = cleaned
        if len(body) < 40:
            return None
        return f"{body}{trailing_punct or '.'}"
    except Exception as exc:
        logger.debug("sanitize_race_preview failed: %s", exc)
        return None


_BANNED_PREVIEW_CLICHES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("sets the standard", re.compile(r"\bsets\s+the\s+standard\b", re.I)),
    ("main danger", re.compile(r"\bmain\s+danger\b", re.I)),
    ("next best", re.compile(r"\bnext\s+best\b", re.I)),
    ("keep safe", re.compile(r"\bkeep\s+safe\b", re.I)),
    ("rounds out", re.compile(r"\brounds\s+out\b", re.I)),
    ("one to beat", re.compile(r"\bone\s+to\s+beat\b", re.I)),
    ("hard to beat", re.compile(r"\bhard(?:est)?\s+to\s+beat\b", re.I)),
    ("in the mix", re.compile(r"\bin\s+the\s+mix\b", re.I)),
    ("clearly on top", re.compile(r"\bclearly\s+on\s+top\b", re.I)),
    ("value play", re.compile(r"\bvalue\s+play\b", re.I)),
    ("is the top pick", re.compile(r"\b(?:is|as)\s+the\s+top\s+pick\b", re.I)),
    ("gets the nod on top", re.compile(r"\bgets\s+the\s+nod\s+on\s+top\b", re.I)),
    ("takes top billing", re.compile(r"\b(?:takes|earns|gets)\s+top\s+billing\b", re.I)),
)


_GENDER_MALE_PRONOUN_RE = re.compile(
    r"\b(?:he|him|himself|gelding|colt|stallion|debutant)\b|\bhis\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions|stable|yard|team)\b)",
    re.IGNORECASE,
)
_GENDER_FEMALE_PRONOUN_RE = re.compile(
    r"\b(?:she|hers|herself|debutante)\b|\bher\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions|stable|yard|team)\b)|\b(?:filly|mare)\b(?!\s*(?:&|and)\s*(?:mares?|fillies)\b)",
    re.IGNORECASE,
)
_CONSISTENT_CLAIM_RE = re.compile(r"\bconsistent(?:ly|cy)?\b", re.IGNORECASE)


def _runner_has_unplaced_in_last4(runner: Dict[str, Any]) -> bool:
    """
    Return True if any of the runner's last 4 race starts finished outside the top 4
    (e.g. '1x081' -> last 4 runs include 10th+ and 8th, so calling the horse 'consistent' is false).
    """
    hist = [
        h for h in (runner.get("recent_history") or [])
        if isinstance(h, dict) and h.get("type") == "race"
    ]
    checked_hist = 0
    for h in hist[:4]:
        fp = h.get("finish_pos")
        if isinstance(fp, int):
            checked_hist += 1
            if fp == 0 or fp > 4:
                return True
    if checked_hist > 0:
        return False

    l20 = runner.get("last_twenty_starts")
    if isinstance(l20, str) and l20.strip():
        digits = [c for c in l20 if c.isdigit()]
        for d in digits[-4:]:
            if d in ("0", "5", "6", "7", "8", "9"):
                return True
    return False


def _extract_runner_segments(preview_text: str) -> List[Tuple[int, str]]:
    """Split a preview paragraph into `(runner_number, segment_text)` slices starting at each `#N` token."""
    matches = list(re.finditer(r"#(\d{1,2})\b", preview_text))
    segs: List[Tuple[int, str]] = []
    for idx, m in enumerate(matches):
        r_num = int(m.group(1))
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(preview_text)
        segs.append((r_num, preview_text[start:end]))
    return segs


def _extract_preview_opener_stem(preview_text: str) -> str:
    """
    Extract a normalized 3-word opening stem (ignoring leading `#N HorseName` token)
    so cross-race meeting diversity rejects consecutive races using identical opener scaffolding.
    """
    txt = re.sub(r"\s+", " ", (preview_text or "").strip())
    if not txt:
        return ""
    first_sent = re.split(r"(?<=[.!?])\s+", txt, maxsplit=1)[0]
    # Strip leading `#N Horse Name` (up to 4 title/word tokens after `#N`)
    without_horse = re.sub(r"^#\d{1,2}\s+(?:[A-Za-z0-9'\-]+\s+){1,4}?(?=(?:is|has|was|looks|brings|comes|arrives|steps|drops|rises|maps|draws|gets|earns|holds|rates|leads|heads|anchors|shapes|won|ran|placed|resumes|returns|carries|enjoys|loves|suits|takes|makes|can|should|will)\b)", "", first_sent, flags=re.I)
    tokens = re.findall(r"[a-z]+", without_horse.lower())
    return " ".join(tokens[:3])


_CLASS_DROP_INDICATOR_RE = re.compile(r"\bclass\s*drop\b", re.I)


def _is_heavy_last_start_defeat(runner: Dict[str, Any]) -> bool:
    """
    Return True when the runner's most recent race start was a heavy defeat
    (margin_l >= 6.0L or bottom-half finish outside the placings).
    """
    hist = [
        h for h in (runner.get("recent_history") or [])
        if isinstance(h, dict) and h.get("type") == "race"
    ]
    last_race = hist[0] if hist else None
    if last_race is None:
        pp = [p for p in (runner.get("past_performances") or []) if isinstance(p, dict)]
        last_race = pp[0] if pp else None
    if not last_race:
        return False

    fp = last_race.get("finish_pos")
    if fp is None:
        fp = last_race.get("position")
    fs = last_race.get("field_size")
    if fs is None:
        fs = last_race.get("starters")
    mg = last_race.get("margin_l")
    if mg is None:
        mg = last_race.get("margin")

    if isinstance(fp, int) and fp > 1 and isinstance(mg, (int, float)) and mg >= 6.0:
        return True
    if isinstance(fp, int) and isinstance(fs, int) and fs >= 4 and fp > 3 and fp > (fs / 2.0):
        return True
    return False


def _filter_runner_form_indicators(runner: Dict[str, Any]) -> List[str]:
    """Extract Ladbrokes form_indicators, suppressing 'Class Drop' after a heavy last-start defeat."""
    suppress_class_drop = _is_heavy_last_start_defeat(runner)
    out: List[str] = []
    for fi in (runner.get("form_indicators") or []):
        name = fi.get("name") if isinstance(fi, dict) else (fi if isinstance(fi, str) else None)
        if not name:
            continue
        cleaned = str(name).strip()
        if not cleaned:
            continue
        if suppress_class_drop and _CLASS_DROP_INDICATOR_RE.search(cleaned):
            continue
        out.append(cleaned)
    return out


_SEX_PRONOUN_LABELS: Dict[str, str] = {
    "G": "gelding (he/his/debutant)",
    "C": "colt (he/his/debutant)",
    "H": "entire (he/his/debutant)",
    "E": "entire (he/his/debutant)",
    "R": "rig (he/his/debutant)",
    "F": "filly (she/her/debutante)",
    "M": "mare (she/her/debutante)",
}

_PREVIEW_HUMAN_CONTEXT_RE = re.compile(
    r"\b(?:jockey|rider|hoop|apprentice|trainer|mentor|handler|steers|aboard|reins|"
    r"saddle|claiming|bookings?|stable|yard|team|connections|partnership|booked|"
    r"rides|riding|mount|mnt|whip|instructions)\b",
    re.IGNORECASE,
)
_OBJECT_HER_BEFORE_RE = re.compile(
    r"\b(?:suits|gives|brings|finds|sees|puts|leaves|keeps|sets|offers|hands|allows|"
    r"helps|favours|favors|awaits|faces|tests|makes)\s+$",
    re.IGNORECASE,
)
_OBJECT_HER_AFTER_RE = re.compile(
    r"^(?:\s*(?:[.,;!?]|$)|\s+(?:here|today|well|nicely|ideally|perfectly|strongly|"
    r"back|up|down|out|in|into|at|on|for|to|with|from|and|but|so)\b(?!-))",
    re.IGNORECASE,
)
_OPPONENT_CLAUSE_MARKER_RE = re.compile(
    r"\b(?:beat(?:ing|s|en)?|defeat(?:ed|ing|s)?|edged|caught|chased|behind|against|"
    r"overpowered|another|fellow|rival)\b",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(r"[,;:.!?]|\b(?:and|while|whereas|but|who|which|that)\b", re.IGNORECASE)
_SAFE_CLICHE_SWAPS: Tuple[Tuple[str, re.Pattern[str], str], ...] = (
    ("cliche_swap:rounds_out", re.compile(r"\brounds\s+out\b", re.IGNORECASE), "completes"),
)


def _match_replacement_case(orig: str, repl: str) -> str:
    if orig.isupper():
        return repl.upper()
    if orig and orig[0].isupper():
        return repl[0].upper() + repl[1:]
    return repl


def _extract_human_name_tokens(runners: List[Dict[str, Any]]) -> List[re.Pattern[str]]:
    """Build word-boundary patterns for booked jockey/trainer names so ambiguous human pronouns are never rewritten."""
    seen: set = set()
    patterns: List[re.Pattern[str]] = []
    for r in runners:
        if not isinstance(r, dict):
            continue
        for field in ("jockey", "trainer"):
            raw = re.sub(r"\s+", " ", str(r.get(field) or "").strip())
            if not raw or raw.lower() in ("unknown", "tba", "tbc", "none", "n/a"):
                continue
            parts = [raw]
            words = [w for w in re.split(r"[\s,]+", raw) if len(w) >= 3 and w.isalpha()]
            if len(words) >= 2:
                parts.append(words[-1])  # surname
            for token in parts:
                tl = token.lower()
                if tl in seen or len(tl) < 3:
                    continue
                seen.add(tl)
                patterns.append(re.compile(r"(?<![A-Za-z])" + re.escape(token) + r"(?![A-Za-z])", re.IGNORECASE))
    return patterns


def _is_v20_aligned_race(race: Dict[str, Any]) -> bool:
    if not isinstance(race, dict):
        return False
    if str(race.get("pricing_mode") or "").strip().lower() == "convex_log_pool":
        return True
    if str(race.get("model_version") or "").strip().lower() == "v2.0":
        return True
    date_s = str(race.get("date") or "").strip()[:10]
    if len(date_s) == 10 and date_s >= "2027-01-01":
        return True
    return False


def build_preview_top4_runners(
    race: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """
    Build the locked Top 4 runner order for race previews:
      - On v2.0 races (`convex_log_pool` / `v2.0` / `date >= 2027-01-01`) with an active
        staked `win_selection`, place `win_selection` in slot #1 and fill slots #2-#4 with
        the top 3 remaining active runners by `probabilities.win` desc (matching `pricing.py`
        exotic anchors and `topFour.ts`), with `extra_allowed_runner = None`.
      - On archived v1.2/v1.0 races or skipped races, keep pure `p_model` order (`active[:4]`)
        and return any outside `win_selection` as `extra_allowed_runner`.
    """
    if not isinstance(race, dict):
        return [], None
    scratch_nums = set()
    for n in race.get("scratched_numbers") or []:
        try:
            ni = int(n)
            if ni > 0:
                scratch_nums.add(ni)
        except (TypeError, ValueError):
            continue
    for sr in race.get("scratched_runners") or []:
        if isinstance(sr, dict) and sr.get("runner_number") is not None:
            try:
                ni = int(sr["runner_number"])
                if ni > 0:
                    scratch_nums.add(ni)
            except (TypeError, ValueError):
                continue

    def _p_win(r: Dict[str, Any]) -> float:
        p = (r.get("probabilities") or {}).get("win")
        if isinstance(p, (int, float)) and p > 0:
            return float(p)
        rp = r.get("rated_price")
        if isinstance(rp, (int, float)) and rp > 0:
            return 1.0 / float(rp)
        return 0.0

    active = [
        r
        for r in (race.get("scored_runners") or [])
        if isinstance(r, dict)
        and not r.get("is_scratched")
        and int(r.get("runner_number") or 0) not in scratch_nums
    ]
    has_pricing_order = any(
        _p_win(r) > 0.0 or int(r.get("rank") or 0) > 0 for r in active
    )
    if has_pricing_order:
        active_sorted = [
            r
            for _, r in sorted(
                enumerate(active),
                key=lambda ir: (
                    -_p_win(ir[1]),
                    float(ir[1].get("rated_price") or 9999.0) if float(ir[1].get("rated_price") or 0.0) > 0 else 9999.0,
                    int(ir[1].get("rank") or 999) if int(ir[1].get("rank") or 0) > 0 else 999,
                    ir[0],
                ),
            )
        ]
    else:
        active_sorted = list(active)

    ws = race.get("win_selection") or {}
    ws_active = (
        isinstance(ws, dict)
        and not ws.get("skipped")
        and float(ws.get("unit_stake", 10.0) if ws.get("unit_stake") is not None else 10.0) > 0.0
    )
    ws_rn = int(ws.get("runner_number") or 0) if ws_active else 0
    ws_runner = (
        next((r for r in active_sorted if int(r.get("runner_number") or 0) == ws_rn), None)
        if ws_rn > 0
        else None
    )

    if _is_v20_aligned_race(race) and ws_runner is not None:
        remaining = [r for r in active_sorted if int(r.get("runner_number") or 0) != ws_rn]
        return [ws_runner] + remaining[:3], None

    top4 = active_sorted[:4]
    top4_nums = {int(r.get("runner_number") or 0) for r in top4}
    ws_extra = ws_runner if (ws_runner is not None and ws_rn not in top4_nums) else None
    return top4, ws_extra


def _build_runner_preview_fact_card(runner: Dict[str, Any], pick_rank: int) -> Dict[str, Any]:
    """
    Build a concise, strictly factual per-runner card from stored Firestore fields for
    post-pricing Top 4 preview writing (zero fabricated stats or ungrounded commentary).
    """
    hist = [
        h for h in (runner.get("recent_history") or [])
        if isinstance(h, dict) and h.get("type") == "race"
    ]
    last_race = hist[0] if hist else None
    last_start_summary: Optional[Dict[str, Any]] = None
    last_beaten_heavy = _is_heavy_last_start_defeat(runner)
    if last_race:
        last_start_summary = {
            k: last_race[k]
            for k in (
                "date",
                "track",
                "distance_m",
                "track_condition",
                "class_label",
                "class_code",
                "finish_pos",
                "field_size",
                "margin_l",
                "race_time",
                "last_600m",
                "pos_800m",
                "pos_400m",
                "starting_price",
                "weight_kg",
                "claim_kg",
                "is_dead_heat",
                "protest_outcome",
            )
            if last_race.get(k) not in (None, "")
        }
        # Never pass raw `margin_l: 0.0` (causes Gemini to write "within 0.0L last time out")
        raw_mg = last_start_summary.get("margin_l")
        if isinstance(raw_mg, (int, float)) and raw_mg < 0.05:
            last_start_summary.pop("margin_l", None)
            fp_val = last_start_summary.get("finish_pos")
            if last_start_summary.get("is_dead_heat"):
                last_start_summary["margin_text"] = "dead heat"
            elif fp_val == 1:
                last_start_summary["margin_text"] = "won by a nose"
            else:
                last_start_summary["margin_text"] = "nose"

    fluc = runner.get("market_fluc") if isinstance(runner.get("market_fluc"), dict) else None
    fluc_fact = None
    if fluc and not fluc.get("is_price_capped"):
        mv = fluc.get("real_move_pct", fluc.get("fluc_pct"))
        if isinstance(mv, (int, float)) and abs(mv) >= 8.0:
            fluc_fact = {
                "direction": fluc.get("direction"),
                "open_adj": fluc.get("opening_win_adj", fluc.get("opening_win")),
                "live": fluc.get("live_win"),
                "real_move_pct": mv,
            }

    audit = runner.get("locked_audit_23pt") or runner.get("audit_23pt") or []
    verified_media: List[str] = []
    for a in audit:
        if not isinstance(a, dict):
            continue
        if a.get("key") in ("youtube_transcripts", "turf_press_intel"):
            if (a.get("populated") or a.get("has_data")) and abs(float(a.get("score") or 5.0) - 5.0) >= 0.4:
                rsn = str(a.get("reason") or "").strip()
                if rsn and "not singled out" not in rsn.lower() and "no data" not in rsn.lower():
                    verified_media.append(rsn[:140])

    fstats = runner.get("form_stats") if isinstance(runner.get("form_stats"), dict) else {}
    compact_splits = {
        k: fstats[k]
        for k in ("career", "track", "distance", "track_distance", "good", "soft", "heavy", "first_up", "second_up")
        if fstats.get(k)
    }

    raw_sex = str(runner.get("sex") or "").strip().upper()[:1]
    raw_jockey = str(runner.get("jockey") or "").strip()
    raw_trainer = str(runner.get("trainer") or "").strip()
    card: Dict[str, Any] = {
        "pick_rank": pick_rank,
        "is_top_selection": pick_rank == 1,
        "token": f"#{runner['runner_number']} {runner['name']}",
        "sex": raw_sex,
        "sex_pronouns": _SEX_PRONOUN_LABELS.get(raw_sex, ""),
        "barrier": runner.get("barrier"),
        "weight_carried": runner.get("weight_carried"),
        "apprentice_claim_kg": runner.get("apprentice_claim_kg") or 0,
        "speedmap": runner.get("speedmap_label") or "",
        "days_since_last_run": runner.get("days_since_last_run"),
        "is_debutant": bool(runner.get("is_debutant")),
        "last_twenty": runner.get("last_twenty_starts") or "",
        "do_not_praise_class_drop": last_beaten_heavy,
        "do_not_call_consistent": _runner_has_unplaced_in_last4(runner),
    }
    if raw_jockey and raw_jockey.lower() not in ("tba", "tbc", "unknown", "none", "not notified"):
        card["jockey"] = raw_jockey
    if raw_trainer and raw_trainer.lower() not in ("tba", "tbc", "unknown", "none"):
        card["trainer"] = raw_trainer
    if last_start_summary:
        card["last_start"] = last_start_summary
    if compact_splits:
        card["splits"] = compact_splits
    if fluc_fact:
        card["market_move"] = fluc_fact
    if verified_media:
        card["verified_media"] = verified_media[:2]
    filtered_indicators = _filter_runner_form_indicators(runner)
    if filtered_indicators:
        card["form_indicators"] = filtered_indicators
    if runner.get("form_comment"):
        card["form_comment"] = str(runner["form_comment"])[:220]
    if runner.get("ai_note"):
        card["ai_note"] = str(runner["ai_note"])[:180]
    return card


class GeminiBatchAnalyzer:
    """
    Meeting-level batched Gemini API analyzer using gemini-3.1-flash-lite.
    - Enforces >=10-second spacing between requests to stay strictly within free-tier RPM/RPD/TPM limits.
    - Enforces strict anti-hallucination validation: factors without source text stay locked at 5.0 / 'No data available'.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        min_spacing_seconds: float = MIN_GEMINI_SPACING_SECONDS,
        request_timeout_ms: int = GEMINI_REQUEST_TIMEOUT_MS,
        media_timeout_ms: int = GEMINI_MEDIA_TIMEOUT_MS,
    ) -> None:
        self.api_key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
        self.min_spacing_seconds = max(10.0, float(min_spacing_seconds))
        self.request_timeout_ms = max(5_000, int(request_timeout_ms))
        self.media_timeout_ms = max(10_000, int(media_timeout_ms))
        self._last_call_ts: Optional[float] = None
        self._daily_quota_exhausted: bool = False
        self._consecutive_429_calls: int = 0
        self.weights_cfg = load_factor_weights()

    @staticmethod
    def _build_http_options(types: Any, timeout_ms: int) -> Any:
        """Build google-genai HttpOptions with hard millisecond timeout & attempts=1 (avoid hidden 5x SDK retry hangs)."""
        http_opts_cls = getattr(types, "HttpOptions", None)
        if http_opts_cls is None:
            return None
        kwargs: Dict[str, Any] = {"timeout": int(timeout_ms)}
        retry_cls = getattr(types, "HttpRetryOptions", None)
        if retry_cls is not None:
            kwargs["retry_options"] = retry_cls(attempts=1)
        return http_opts_cls(**kwargs)

    def _create_client(self, genai: Any, types: Any, *, timeout_ms: Optional[int] = None) -> Any:
        t_ms = int(timeout_ms or self.request_timeout_ms)
        http_opts = self._build_http_options(types, t_ms)
        if http_opts is not None:
            return genai.Client(api_key=self.api_key, http_options=http_opts)
        return genai.Client(api_key=self.api_key)

    @staticmethod
    def _is_timeout_error(exc: Exception) -> bool:
        if isinstance(exc, TimeoutError):
            return True
        sig = f"{type(exc).__name__} {exc}".lower()
        return any(
            tok in sig
            for tok in ("timeout", "timed out", "readtimeout", "connecttimeout", "pooltimeout", "deadline_exceeded", "504", "408")
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _wait_for_spacing(self) -> None:
        if self._last_call_ts is not None:
            elapsed = time.monotonic() - self._last_call_ts
            remaining = self.min_spacing_seconds - elapsed
            if remaining > 0:
                logger.info("Respecting Gemini free-tier spacing: sleeping %.1fs...", remaining)
                time.sleep(remaining)
        self._last_call_ts = time.monotonic()

    def _build_meeting_prompt(
        self,
        meeting_name: str,
        weather: Dict[str, Any],
        meeting_bias: Dict[str, Any],
        races: List[Dict[str, Any]],
        youtube_transcript: str = "",
        news_intel: str = "",
    ) -> str:
        compact_races = []
        for race in races:
            runners_payload = []
            for r in race.get("scored_runners", []):
                audit_map = {a["key"]: a for a in r.get("audit_23pt", [])}
                raw_j = str(r.get("jockey") or "").strip()
                clean_j = "TBC" if (not raw_j or raw_j.lower() in ("unknown", "tba", "tbc", "not notified", "none", "n/a")) else raw_j
                runners_payload.append(
                    {
                        "runner_number": r["runner_number"],
                        "name": r["name"],
                        "barrier": r["barrier"],
                        "jockey": clean_j,
                        "trainer": r["trainer"],
                        "weight_carried": r["weight_carried"],
                        "gear": r.get("gear") or "",
                        "sire": r.get("sire") or "",
                        "dam": r.get("dam") or "",
                        "speedmap": r.get("speedmap_label") or "",
                        "last_twenty": r.get("last_twenty_starts") or "",
                        "fluc": r.get("market_fluc"),
                        "form_comment": r.get("form_comment") or None,
                        "race_preview_note": r.get("race_preview_note") or None,
                        "blog_notes": r.get("blog_notes") or [],
                        "form_indicators": _filter_runner_form_indicators(r),
                        "stewards_notes": r.get("stewards_notes") or [],
                        "vet_notes": r.get("vet_notes") or [],
                        "vet_clean_notes": r.get("vet_clean_notes") or [],
                        "trial_runs": r.get("trial_runs") or [],
                        "nsw_freefields_checked": bool(r.get("nsw_freefields_checked")),
                        "has_trials": audit_map.get("recent_trials", {}).get("has_data", False),
                        "baseline_score": r.get("composite_score"),
                    }
                )
            compact_races.append(
                {
                    "race_id": race["race_id"],
                    "race_number": race["race_number"],
                    "name": race["name"],
                    "distance": race["distance"],
                    "track_condition": race["track_condition"],
                    "rail_position": race["rail_position"],
                    "race_comment": (race.get("race_comment") or "")[:900],
                    "runners": runners_payload,
                }
            )

        transcript_excerpt = youtube_transcript[:5000] if youtube_transcript else "NONE PROVIDED"
        news_excerpt = news_intel[:4800] if news_intel else "NONE PROVIDED"

        return (
            "You are an Australian thoroughbred racing quantitative analyst.\n"
            "STRICT RULES (MANDATORY):\n"
            "1. NEVER fabricate stewards reports, jumpout/trial results, vet/injury history, turf press quotes, or trainer/jockey quotes.\n"
            "2. If a runner has NO stewards_notes, NO vet_notes, NO form_comment/race_comment mention, NO trials, NO YouTube preview context, and NO turf press RSS context, "
            "you MUST leave those factors at score 5.0 with reason 'No data available'.\n"
            "3. STRICT HORSE-NAME GROUNDING FOR YOUTUBE_TRANSCRIPT AND TURF_PRESS_RSS_INTEL:\n"
            "   - FORBID venue-only, race-level, or jockey/trainer-level smearing across unrelated runners.\n"
            "   - ONLY assign a non-5.0 score on `youtube_transcripts` or `turf_press_intel` when the SPECIFIC HORSE'S EXACT NAME is explicitly discussed for THIS EXACT RACE at THIS VENUE.\n"
            "   - NEVER attach feature-race commentary (e.g. Winterbottom Stakes Race 8) to horses running in a different race on the card (e.g. Race 9 or Race 10).\n"
            "   - NEVER attach a jockey's or trainer's quote (e.g. Rachel King) to a horse they are NOT riding or training! Any attributed person MUST match either this runner's actual booked `jockey`/`trainer` OR an explicit analyst/panelist speaking directly about this named horse.\n"
            "   - Reserve 5.0 ('No data available') for every runner not explicitly named and discussed for today's race.\n"
            "4. For non-NSW runners with neutral 5.0 gaps in recent_trials, gear_changes, or injury_history, if TURF_PRESS_RSS_INTEL or race_preview_note explicitly reports a grounded pre-race trial/jumpout, gear addition/removal, or vet/injury update, score that factor and cite the source. "
            "STRICT RSS TRIAL FRESHNESS GUARD: for `recent_trials`, ONLY cite a trial/jumpout that occurred within the last 60 days AND strictly AFTER the runner's most recent race start (NEVER cite stale >60-day or older-prep trials).\n"
            "5. ALTERNATE-RACE SCRATCHING GUARD: Every runner in this payload is ACTIVE in today's race. NEVER penalize an active runner (on stewards_comments, injury_history, trainer_jockey_commentary, or turf_press_intel) simply because form/news text mentions it was scratched from a different race or venue to run here instead.\n"
            "   HONEST FORM CONSISTENCY RULE: Never describe a runner with patchy recent form as 'consistent' in summary_note.\n"
            "6. Return valid JSON ONLY matching this exact schema (do NOT write `race_preview` here — race previews are generated in a separate pass strictly after final pricing locks the Top 4 order):\n"
            '{"races": [{"race_id": "string", "race_summary": "1-2 sentence synthesis", "runners": [{'
            '"runner_number": 1, "summary_note": "1 concise sentence", '
            '"factor_overrides": {"pedigree_suitability": {"score": 6.5, "reason": "..."}, '
            '"stewards_comments": {"score": 5.0, "reason": "No data available"}, '
            '"trainer_jockey_commentary": {"score": 5.0, "reason": "No data available"}, '
            '"injury_history": {"score": 5.0, "reason": "No data available"}, '
            '"recent_trials": {"score": 5.0, "reason": "No data available"}, '
            '"gear_changes": {"score": 5.5, "reason": "..."}, '
            '"target_race_prep": {"score": 6.0, "reason": "..."}, '
            '"youtube_transcripts": {"score": 5.0, "reason": "No data available"}, '
            '"turf_press_intel": {"score": 5.0, "reason": "No data available"}}}]}]}\n\n'
            f"MEETING: {meeting_name}\n"
            f"WEATHER: {json.dumps(weather)}\n"
            f"MEETING_BIAS: {json.dumps(meeting_bias)}\n"
            f"YOUTUBE_TRANSCRIPT: {transcript_excerpt}\n"
            f"TURF_PRESS_RSS_INTEL: {news_excerpt}\n"
            f"RACES_DATA: {json.dumps(compact_races)}"
        )

    def analyze_meeting_batch(
        self,
        meeting_name: str,
        weather: Dict[str, Any],
        meeting_bias: Dict[str, Any],
        races: List[Dict[str, Any]],
        youtube_transcript: str = "",
        news_intel: str = "",
    ) -> Dict[str, Any]:
        """Batch-analyze all provided races in a meeting via Gemini 3.1 Flash Lite (chunks of <=5 races to stay well under TPM)."""
        if not self.is_configured or not races:
            logger.info("Gemini API key not configured or no races to analyze; keeping deterministic 25-point scores.")
            return {"used_gemini": False, "model": None, "races_updated": 0}

        try:
            from google import genai
            from google.genai import types
        except ImportError:
            logger.warning("google-genai package not installed; falling back to deterministic scores.")
            return {"used_gemini": False, "model": None, "races_updated": 0}

        client = self._create_client(genai, types, timeout_ms=self.request_timeout_ms)
        chunk_size = 3
        updated_count = 0
        used_model = PRIMARY_MODEL

        def _apply_chunk(chunk_races: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            nonlocal updated_count, used_model
            prompt = self._build_meeting_prompt(
                meeting_name,
                weather,
                meeting_bias,
                chunk_races,
                youtube_transcript=youtube_transcript,
                news_intel=news_intel,
            )
            parsed = self._call_gemini_with_retry(client, types, prompt)
            if not parsed:
                return list(chunk_races)
            used_model = parsed.get("_model", PRIMARY_MODEL)
            ai_races = {str(r.get("race_id")): r for r in (parsed.get("races") or []) if isinstance(r, dict)}
            missing: List[Dict[str, Any]] = []
            for race in chunk_races:
                ai_r = ai_races.get(str(race["race_id"]))
                if not ai_r:
                    missing.append(race)
                    continue
                race["ai_summary"] = (ai_r.get("race_summary") or "").strip()
                race["ai_model"] = used_model
                self._apply_validated_overrides(race, ai_r, youtube_transcript, news_intel=news_intel)
                updated_count += 1
            return missing

        omitted_races: List[Dict[str, Any]] = []
        for i in range(0, len(races), chunk_size):
            chunk = races[i : i + chunk_size]
            omitted_races.extend(_apply_chunk(chunk))

        # Retry any races omitted by Gemini once in smaller chunks so morning cards achieve near-100% coverage
        if omitted_races and len(omitted_races) < len(races):
            logger.info("Retrying %d omitted race(s) for %s in Gemini batch", len(omitted_races), meeting_name)
            for i in range(0, len(omitted_races), chunk_size):
                _apply_chunk(omitted_races[i : i + chunk_size])

        return {"used_gemini": updated_count > 0, "model": used_model if updated_count else None, "races_updated": updated_count}

    @classmethod
    def get_race_preview_rejection_reasons(
        cls,
        preview_text: str,
        top4_runners: List[Dict[str, Any]],
        *,
        used_meeting_openers: Optional[set] = None,
        enforce_no_cliches: bool = True,
        extra_allowed_runner: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """
        Return structured rejection reason codes for a candidate `race_preview` (empty list = VALID).
        Checks:
          1. Length >= 40, no `#tab`, no `**` markdown bolding, no modelling jargon.
          2. Mentions EVERY locked Top 4 `#N` horse exactly once in strict `1 -> 2 -> 3 -> 4` order.
          3. Mentions ZERO 5th+ or scratched `#M` horses.
          4. Never attaches top-pick framing to any non-#1 horse.
          5. Rejects banned stock clichés (`sets the standard`, `main danger`, `next best`, `keep safe`, etc.).
          6. Rejects duplicated opening stems across the same meeting (including across chunks).
        """
        reasons: List[str] = []
        txt = re.sub(r"\s+", " ", (preview_text or "").strip())
        if len(txt) < 40:
            reasons.append("too_short")
        if "#tab" in txt.lower():
            reasons.append("literal_tab_token")
        if "**" in txt:
            reasons.append("markdown_bold")
        if _JARGON_BLOCK_RE.search(txt):
            reasons.append("modelling_jargon")
        if re.search(r"\b0\.0\s*L\b", txt, re.IGNORECASE):
            reasons.append("zero_margin_l_literal")

        top4_nums = [int(r["runner_number"]) for r in top4_runners[:4] if int(r.get("runner_number") or 0) > 0]
        if len(top4_nums) < 2:
            reasons.append("too_few_top4_runners")
            return reasons

        mentioned = [int(m.group(1)) for m in re.finditer(r"#(\d{1,2})\b", txt)]
        if not mentioned:
            reasons.append("no_runner_mentions")
            return reasons

        top4_set = set(top4_nums)
        extra_num = (
            int(extra_allowed_runner.get("runner_number") or 0)
            if isinstance(extra_allowed_runner, dict)
            else 0
        )
        has_extra = extra_num > 0 and extra_num not in top4_set
        allowed_set = top4_set | ({extra_num} if has_extra else set())
        extras = sorted({n for n in mentioned if n not in allowed_set})
        if extras:
            reasons.append(f"extra_non_top4_numbers:{extras}")

        missing = [n for n in top4_nums if n not in mentioned]
        if missing:
            reasons.append(f"missing_top4_numbers:{missing}")

        dups = sorted({n for n in mentioned if mentioned.count(n) > 1})
        if dups:
            reasons.append(f"duplicate_runner_mentions:{dups}")

        expected_orders = [top4_nums] + ([top4_nums + [extra_num]] if has_extra else [])
        if not extras and not missing and not dups and mentioned not in expected_orders:
            reasons.append(f"wrong_top4_order:{mentioned}!={top4_nums}")

        top1_num = top4_nums[0]
        top_pick_cue = re.compile(
            r"\b(?:one\s+to\s+beat|horse\s+to\s+beat|top\s+pick|sets\s+the\s+standard|clear\s+standout|hardest\s+to\s+beat)\b",
            re.IGNORECASE,
        )
        for sent in re.split(r"(?<=[.!?])\s+", txt):
            if top_pick_cue.search(sent):
                sent_nums = [int(m.group(1)) for m in re.finditer(r"#(\d{1,2})\b", sent)]
                if sent_nums and top1_num not in sent_nums:
                    reasons.append(f"top_pick_cue_on_non_top1:{sent_nums}")
                    break

        if enforce_no_cliches:
            for label, pat in _BANNED_PREVIEW_CLICHES:
                if pat.search(txt):
                    reasons.append(f"banned_cliche:{label}")

        # Programmatic per-runner checks: gender-pronoun parity (with human-jockey-cue exemption) & false "consistent" claims
        runner_by_num = {
            int(r["runner_number"]): r
            for r in top4_runners[:4]
            if int(r.get("runner_number") or 0) > 0
        }
        if has_extra and isinstance(extra_allowed_runner, dict):
            runner_by_num[extra_num] = extra_allowed_runner
        human_name_pats = _extract_human_name_tokens(list(runner_by_num.values()))
        for seg_num, seg_txt in _extract_runner_segments(txt):
            r_obj = runner_by_num.get(seg_num)
            if not r_obj:
                continue
            sx = str(r_obj.get("sex") or "").strip().upper()[:1]
            if sx in ("F", "M", "G", "C", "H", "E", "R"):
                for sent_piece in re.split(r"(?<=[.!?])\s+", seg_txt):
                    if not sent_piece.strip():
                        continue
                    has_human_cue = bool(_PREVIEW_HUMAN_CONTEXT_RE.search(sent_piece)) or any(
                        p.search(sent_piece) for p in human_name_pats
                    )
                    if has_human_cue:
                        continue
                    if sx in ("F", "M"):
                        bad_m = _GENDER_MALE_PRONOUN_RE.search(sent_piece)
                        if bad_m:
                            reasons.append(f"gender_pronoun_mismatch:#{seg_num}({sx}):{bad_m.group(0).lower()}")
                            break
                    else:
                        bad_f = _GENDER_FEMALE_PRONOUN_RE.search(sent_piece)
                        if bad_f:
                            reasons.append(f"gender_pronoun_mismatch:#{seg_num}({sx}):{bad_f.group(0).lower()}")
                            break

            if _CONSISTENT_CLAIM_RE.search(seg_txt) and _runner_has_unplaced_in_last4(r_obj):
                reasons.append(f"false_consistent_claim:#{seg_num}")

        if used_meeting_openers is not None:
            opener_stem = _extract_preview_opener_stem(txt)
            if opener_stem and opener_stem in used_meeting_openers:
                reasons.append(f"duplicate_meeting_opener:{opener_stem}")

        return reasons

    @classmethod
    def validate_race_preview_against_top4(
        cls,
        preview_text: str,
        top4_runners: List[Dict[str, Any]],
        *,
        used_meeting_openers: Optional[set] = None,
        enforce_no_cliches: bool = True,
        extra_allowed_runner: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Backwards-compatible boolean wrapper around `get_race_preview_rejection_reasons`."""
        return len(
            cls.get_race_preview_rejection_reasons(
                preview_text,
                top4_runners,
                used_meeting_openers=used_meeting_openers,
                enforce_no_cliches=enforce_no_cliches,
                extra_allowed_runner=extra_allowed_runner,
            )
        ) == 0

    @classmethod
    def normalize_race_preview_candidate(
        cls,
        preview_text: str,
        top4_runners: List[Dict[str, Any]],
    ) -> Tuple[str, List[str]]:
        """
        Apply ONLY unambiguous, meaning-preserving pre-validation normalization to a candidate
        `race_preview` BEFORE running the unchanged `get_race_preview_rejection_reasons()` guard:
          1. Safe grammatical cliché swap (`rounds out` -> `completes`).
          2. Per-segment horse gender-noun & pronoun parity (`debutant`/`debutante`, `he`/`she`,
             `his`/`her`, `him`/`her`) strictly skipping sentences with jockey/trainer/stable cues
             or booked human names so ambiguous human pronouns remain untouched for the validator.
        NEVER patches semantic/factual failures (`top_pick_cue_on_non_top1`, `false_consistent_claim`,
        wrong/missing/extra runner numbers, or other banned clichés).
        """
        txt = re.sub(r"\s+", " ", (preview_text or "").strip())
        if not txt:
            return txt, []

        repairs: List[str] = []

        # 1. Safe grammatical cliché swaps (only verified 1:1 grammatical substitutions)
        for tag, pat, repl in _SAFE_CLICHE_SWAPS:
            if pat.search(txt):
                txt = pat.sub(lambda m, r=repl: _match_replacement_case(m.group(0), r), txt)
                repairs.append(tag)

        # 2. Safe per-segment horse gender normalization (skipping ambiguous human/jockey sentences)
        top4_slice = [r for r in top4_runners[:4] if isinstance(r, dict) and int(r.get("runner_number") or 0) > 0]
        runner_by_num = {int(r["runner_number"]): r for r in top4_slice}
        human_name_pats = _extract_human_name_tokens(top4_slice)

        matches = list(re.finditer(r"#(\d{1,2})\b", txt))
        if matches and runner_by_num:
            out_parts: List[str] = [txt[: matches[0].start()]]
            for idx, m in enumerate(matches):
                r_num = int(m.group(1))
                seg_start = m.start()
                seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(txt)
                seg_txt = txt[seg_start:seg_end]
                r_obj = runner_by_num.get(r_num)
                sx = str((r_obj or {}).get("sex") or "").strip().upper()[:1]
                if sx not in ("F", "M", "G", "C", "H", "E", "R"):
                    out_parts.append(seg_txt)
                    continue

                def _is_opponent_clause(src_text: str, match_start: int) -> bool:
                    prefix = src_text[:match_start]
                    clause_prefix = _CLAUSE_SPLIT_RE.split(prefix)[-1]
                    return bool(_OPPONENT_CLAUSE_MARKER_RE.search(clause_prefix))

                sent_pieces = re.split(r"((?<=[.!?])\s+)", seg_txt)
                seg_changed = False
                rebuilt_pieces: List[str] = []
                for piece in sent_pieces:
                    if not piece or piece.isspace():
                        rebuilt_pieces.append(piece)
                        continue
                    orig_piece = piece
                    # Horse-only nouns (never refer to human jockeys/trainers; preserve possessives & opponent refs)
                    if sx in ("F", "M"):
                        fem_noun = "filly" if sx == "F" else "mare"
                        piece = re.sub(
                            r"\bdebutant\b",
                            lambda mm: _match_replacement_case(mm.group(0), "debutante"),
                            piece,
                            flags=re.IGNORECASE,
                        )
                        piece = re.sub(
                            r"\b(?:gelding|colt|stallion)\b(?!['’]s\b)",
                            lambda mm, fn=fem_noun, src=piece: (
                                mm.group(0)
                                if _is_opponent_clause(src, mm.start())
                                else _match_replacement_case(mm.group(0), fn)
                            ),
                            piece,
                            flags=re.IGNORECASE,
                        )
                    else:
                        male_noun = "colt" if sx == "C" else ("entire" if sx in ("H", "E") else "gelding")
                        piece = re.sub(
                            r"\bdebutante\b",
                            lambda mm: _match_replacement_case(mm.group(0), "debutant"),
                            piece,
                            flags=re.IGNORECASE,
                        )
                        piece = re.sub(
                            r"\b(?:filly|mare)\b(?!['’]s\b)(?!\s*(?:&|and)\s*(?:mares?|fillies)\b)",
                            lambda mm, mn=male_noun, src=piece: (
                                mm.group(0)
                                if _is_opponent_clause(src, mm.start())
                                else _match_replacement_case(mm.group(0), mn)
                            ),
                            piece,
                            flags=re.IGNORECASE,
                        )

                    # Personal pronouns ONLY when the sentence has zero jockey/trainer/stable ambiguity
                    has_human_cue = bool(_PREVIEW_HUMAN_CONTEXT_RE.search(piece)) or any(
                        p.search(piece) for p in human_name_pats
                    )
                    if not has_human_cue:
                        if sx in ("F", "M"):
                            piece = re.sub(
                                r"\bhimself\b",
                                lambda mm: _match_replacement_case(mm.group(0), "herself"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                            piece = re.sub(
                                r"\bhe\b",
                                lambda mm: _match_replacement_case(mm.group(0), "she"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                            piece = re.sub(
                                r"\bhim\b",
                                lambda mm: _match_replacement_case(mm.group(0), "her"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                            piece = re.sub(
                                r"\bhis\b(?=\s*[.,;!?])",
                                lambda mm: _match_replacement_case(mm.group(0), "hers"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                            piece = re.sub(
                                r"\bhis\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions|stable|yard|team)\b)",
                                lambda mm: _match_replacement_case(mm.group(0), "her"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                        else:
                            piece = re.sub(
                                r"\bherself\b",
                                lambda mm: _match_replacement_case(mm.group(0), "himself"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                            piece = re.sub(
                                r"\bshe\b",
                                lambda mm: _match_replacement_case(mm.group(0), "he"),
                                piece,
                                flags=re.IGNORECASE,
                            )
                            piece = re.sub(
                                r"\bhers\b",
                                lambda mm: _match_replacement_case(mm.group(0), "his"),
                                piece,
                                flags=re.IGNORECASE,
                            )

                            def _replace_her(mm: re.Match[str], src: str = piece) -> str:
                                before = src[: mm.start()]
                                after = src[mm.end() :]
                                if _OBJECT_HER_BEFORE_RE.search(before) or _OBJECT_HER_AFTER_RE.search(after):
                                    return _match_replacement_case(mm.group(0), "him")
                                return _match_replacement_case(mm.group(0), "his")

                            piece = re.sub(
                                r"\bher\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions|stable|yard|team)\b)",
                                _replace_her,
                                piece,
                                flags=re.IGNORECASE,
                            )

                    if piece != orig_piece:
                        seg_changed = True
                    rebuilt_pieces.append(piece)

                if seg_changed:
                    repairs.append(f"gender_pronoun_fix:#{r_num}({sx})")
                out_parts.append("".join(rebuilt_pieces))
            txt = re.sub(r"\s+", " ", "".join(out_parts)).strip()

        return txt, repairs

    @staticmethod
    def _build_post_pricing_preview_prompt(
        meeting_name: str,
        compact_payload: List[Dict[str, Any]],
        *,
        used_meeting_openers: Optional[List[str]] = None,
    ) -> str:
        avoid_openers_line = ""
        if used_meeting_openers:
            avoid_openers_line = (
                f"6. ALREADY USED OPENING PHRASES EARLIER ON THIS {meeting_name.upper()} CARD (DO NOT REUSE): "
                f"{', '.join(used_meeting_openers[:12])}.\n"
            )
        return (
            f"You are an experienced Australian thoroughbred form analyst writing race-by-race Top 4 previews for {meeting_name}.\n"
            "MANDATORY HARD RULES:\n"
            "1. Each race provides `locked_top4_in_order` (Rank 1 -> Rank 2 -> Rank 3 -> Rank 4) with factual form cards (`last_start`, `splits`, `barrier`, `weight_carried`, `apprentice_claim_kg`, `speedmap`, `market_move`, `verified_media`). Discuss ALL 4 horses in EXACT 1 -> 2 -> 3 -> 4 order. ONLY `pick_rank: 1` (`is_top_selection: true`, Top Pick) is the top selection — NEVER frame Rank 2, 3, or 4 as the top pick, horse to beat, or standout.\n"
            "2. ALWAYS write each horse using its exact `token` (e.g. `#11 Duomo`). NEVER write `#tab`, NEVER repeat any `#N` horse twice, and NEVER mention any horse outside `locked_top4_in_order` (unless `value_top_pick` is provided, in which case you may note `value_top_pick` briefly at the very end after the 4 Top-4 horses without framing it as Rank #1).\n"
            "3. ZERO STOCK CLICHÉS (HARD BAN): NEVER use 'sets the standard', 'main danger', 'next best', 'keep safe', 'rounds out', 'one to beat', 'horse to beat', 'clear standout', 'hard to beat', 'hardest to beat', 'in the mix', 'clearly on top', 'value play', 'is the top pick', 'gets the nod on top', or 'takes top billing'. Instead of 'one to beat', cite the top pick's form or map edge (e.g. 'brings the strongest recent form', 'maps ideally to strike'); instead of 'in the mix', write 'a genuine threat' or 'firmly in calculations'; for the 4th selection, write 'completes the quartet', 'fills out the top four', or 'holds place claims' (NEVER 'rounds out').\n"
            "4. GROUND EVERY CLAIM IN THE PROVIDED FACT CARD: Cite real last-start wins/close margins, track/distance/wet splits, weight/claim relief, map/barrier setup, prep stage, or genuine firming moves. Vary your opening verb and sentence structure on EVERY race across the card. If `do_not_praise_class_drop` is true, NEVER praise a class drop for a horse beaten out of sight. If `do_not_call_consistent` is true, NEVER use 'consistent', 'consistently', or 'consistency' for that runner (even if `form_comment` or `ai_note` does) — NEVER call a runner 'consistent' if any of its last 4 runs finished outside the top 4. NEVER claim a horse won, placed in, or contested a specific historic/named feature race (e.g. a past Cup, Derby, Oaks, Guineas, or Stakes from earlier seasons) unless that exact result is explicitly present in the provided runner fact card.\n"
            "5. Write 3-4 crisp, natural Australian racing sentences per race (NO markdown `**`, NO em-dash fragment stitching, NO modelling jargon like 'Rating X/100', 'Bayes', 'EV', 'no-vig', or 'rated $X'). Match each runner's `sex_pronouns` strictly (`G/C/H` = he/his/debutant; `F/M` = she/her/debutante).\n"
            f"{avoid_openers_line}"
            '7. Return valid JSON ONLY: {"previews": [{"race_id": "string", "race_preview": "..."}]}\n\n'
            f"RACES: {json.dumps(compact_payload)}"
        )

    def generate_post_pricing_previews(
        self,
        meeting_name: str,
        races: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Generate natural Australian racing `race_preview` prose strictly AFTER `price_and_generate_bets()`
        has locked each race's final Top 4 (`#1 -> #2 -> #3 -> #4`). Applies only unambiguous
        pre-validation normalization (safe `rounds out` -> `completes` swap and non-ambiguous
        horse gender-pronoun parity) before running the unchanged `get_race_preview_rejection_reasons`
        guard. Any preview failing validation is logged with exact reason(s) and discarded (`None`)
        so the deterministic renderer takes over.
        """
        if not self.is_configured or not races or self._daily_quota_exhausted:
            return {
                "used_gemini": False,
                "previews_valid": 0,
                "previews_repaired": 0,
                "previews_rejected": 0,
                "repair_reasons": {},
                "rejection_reasons": {},
            }
        try:
            from google import genai
            from google.genai import types
        except ImportError:
            return {
                "used_gemini": False,
                "previews_valid": 0,
                "previews_repaired": 0,
                "previews_rejected": 0,
                "repair_reasons": {},
                "rejection_reasons": {},
            }

        client = self._create_client(genai, types, timeout_ms=self.request_timeout_ms)
        valid_cnt = 0
        repaired_cnt = 0
        rejected_cnt = 0
        repair_summary: Dict[str, int] = {}
        rejection_summary: Dict[str, int] = {}
        used_meeting_openers: set = set()
        chunk_size = 6

        for i in range(0, len(races), chunk_size):
            if self._daily_quota_exhausted:
                break
            chunk = races[i : i + chunk_size]
            compact_payload = []
            top4_by_rid: Dict[str, List[Dict[str, Any]]] = {}
            extra_by_rid: Dict[str, Optional[Dict[str, Any]]] = {}
            for race in chunk:
                rid = str(race.get("race_id") or "")
                top4, ws_extra = build_preview_top4_runners(race)
                if not rid or len(top4) < 2:
                    continue
                top4_by_rid[rid] = top4
                extra_by_rid[rid] = ws_extra
                ws = race.get("win_selection") or {}
                ws_rn = int(ws.get("runner_number") or 0) if (isinstance(ws, dict) and not ws.get("skipped")) else 0
                top4_cards = []
                for idx, r in enumerate(top4):
                    card = _build_runner_preview_fact_card(r, idx + 1)
                    if idx == 0 and ws_rn > 0 and int(r.get("runner_number") or 0) == ws_rn:
                        card["role"] = "top_pick"
                    top4_cards.append(card)
                race_item: Dict[str, Any] = {
                    "race_id": rid,
                    "race_number": race.get("race_number"),
                    "name": race.get("name"),
                    "distance": race.get("distance"),
                    "track_condition": race.get("track_condition"),
                    "locked_top4_in_order": top4_cards,
                }
                if ws_extra is not None:
                    v_card = _build_runner_preview_fact_card(ws_extra, 0)
                    v_card["is_top_selection"] = False
                    v_card["role"] = "value_top_pick_outside_top4"
                    race_item["value_top_pick"] = v_card
                compact_payload.append(race_item)
            if not compact_payload:
                continue

            prompt = self._build_post_pricing_preview_prompt(
                meeting_name,
                compact_payload,
                used_meeting_openers=sorted(used_meeting_openers),
            )
            parsed = self._call_gemini_with_retry(client, types, prompt)
            if not parsed or not isinstance(parsed, dict):
                continue
            by_rid = {
                str(x.get("race_id") or ""): str(x.get("race_preview") or "").strip()
                for x in (parsed.get("previews") or [])
                if isinstance(x, dict) and x.get("race_id")
            }
            payload_by_rid = {str(item["race_id"]): item for item in compact_payload}
            retry_races: List[Tuple[Dict[str, Any], List[str]]] = []
            for race in chunk:
                rid = str(race.get("race_id") or "")
                cand = by_rid.get(rid, "")
                top4 = top4_by_rid.get(rid, [])
                ws_extra = extra_by_rid.get(rid)
                if not cand:
                    race["race_preview"] = None
                    continue
                norm_runners = top4 + ([ws_extra] if ws_extra is not None else [])
                normalized_cand, applied_repairs = self.normalize_race_preview_candidate(cand, norm_runners)
                reasons = self.get_race_preview_rejection_reasons(
                    normalized_cand,
                    top4,
                    used_meeting_openers=used_meeting_openers,
                    enforce_no_cliches=True,
                    extra_allowed_runner=ws_extra,
                )
                if not reasons:
                    race["race_preview"] = normalized_cand
                    opener_stem = _extract_preview_opener_stem(normalized_cand)
                    if opener_stem:
                        used_meeting_openers.add(opener_stem)
                    valid_cnt += 1
                    if applied_repairs:
                        repaired_cnt += 1
                        for rep in applied_repairs:
                            rep_key = rep.split(":#", 1)[0]
                            repair_summary[rep_key] = repair_summary.get(rep_key, 0) + 1
                        logger.info(
                            "Repaired Gemini race_preview [%s R%s] repairs=%s",
                            meeting_name,
                            race.get("race_number"),
                            applied_repairs,
                        )
                else:
                    retry_races.append((race, reasons))

            # Single bounded retry on rejected previews before falling back to deterministic renderer
            if retry_races and not self._daily_quota_exhausted:
                retry_payload = []
                for rr, prev_reasons in retry_races:
                    rr_id = str(rr.get("race_id") or "")
                    base_item = payload_by_rid.get(rr_id)
                    if base_item is not None:
                        retry_payload.append({**base_item, "fix_previous_rejection_reasons": prev_reasons[:4]})
                retry_by_rid: Dict[str, str] = {}
                if retry_payload:
                    retry_prompt = self._build_post_pricing_preview_prompt(
                        meeting_name,
                        retry_payload,
                        used_meeting_openers=sorted(used_meeting_openers),
                    )
                    retry_parsed = self._call_gemini_with_retry(client, types, retry_prompt)
                    if isinstance(retry_parsed, dict):
                        retry_by_rid = {
                            str(x.get("race_id") or ""): str(x.get("race_preview") or "").strip()
                            for x in (retry_parsed.get("previews") or [])
                            if isinstance(x, dict) and x.get("race_id")
                        }
                for race, orig_reasons in retry_races:
                    rid = str(race.get("race_id") or "")
                    top4 = top4_by_rid.get(rid, [])
                    ws_extra = extra_by_rid.get(rid)
                    cand2 = retry_by_rid.get(rid, "")
                    if cand2:
                        norm_runners = top4 + ([ws_extra] if ws_extra is not None else [])
                        norm2, reps2 = self.normalize_race_preview_candidate(cand2, norm_runners)
                        reasons2 = self.get_race_preview_rejection_reasons(
                            norm2,
                            top4,
                            used_meeting_openers=used_meeting_openers,
                            enforce_no_cliches=True,
                            extra_allowed_runner=ws_extra,
                        )
                        if not reasons2:
                            race["race_preview"] = norm2
                            opener_stem = _extract_preview_opener_stem(norm2)
                            if opener_stem:
                                used_meeting_openers.add(opener_stem)
                            valid_cnt += 1
                            if reps2:
                                repaired_cnt += 1
                                for rep in reps2:
                                    rep_key = rep.split(":#", 1)[0]
                                    repair_summary[rep_key] = repair_summary.get(rep_key, 0) + 1
                            continue
                        final_reasons = reasons2
                    else:
                        final_reasons = orig_reasons
                    race["race_preview"] = None
                    rejected_cnt += 1
                    for r_code in final_reasons:
                        key = r_code.split(":", 1)[0]
                        rejection_summary[key] = rejection_summary.get(key, 0) + 1
                    logger.warning(
                        "Rejected Gemini race_preview [%s R%s] after retry reasons=%s snippet=%r",
                        meeting_name,
                        race.get("race_number"),
                        final_reasons,
                        (cand2 or by_rid.get(rid, ""))[:160],
                    )
            elif retry_races:
                for race, reasons in retry_races:
                    race["race_preview"] = None
                    rejected_cnt += 1
                    for r_code in reasons:
                        key = r_code.split(":", 1)[0]
                        rejection_summary[key] = rejection_summary.get(key, 0) + 1

        return {
            "used_gemini": (valid_cnt > 0 or rejected_cnt > 0),
            "previews_valid": valid_cnt,
            "previews_repaired": repaired_cnt,
            "previews_rejected": rejected_cnt,
            "repair_reasons": repair_summary,
            "rejection_reasons": rejection_summary,
        }

    def extract_youtube_runner_sentiments(
        self,
        meeting_name: str,
        video_records: List[Dict[str, Any]],
        runner_names: List[str],
        already_extracted_ids: Optional[List[str]] = None,
        max_videos: int = 2,
    ) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
        """
        Pass verified pre-cutoff public YouTube watch URLs (`<= 30m`) directly to Gemini via
        `types.Part(file_data=types.FileData(file_uri=url))` ONCE per matched video per meeting
        to extract a grounded `{norm_horse_name: {name, score, note, channel, video_id, published_at}}`
        sentiment map for caching in Firestore `pre_race_intel`.
        """
        if not self.is_configured or not video_records or not runner_names:
            return {}, []

        try:
            from google import genai
            from google.genai import types
        except ImportError:
            logger.warning("google-genai not installed; skipping native Gemini YouTube audio/video extraction.")
            return {}, []

        extracted_set = {str(x).strip() for x in (already_extracted_ids or []) if str(x).strip()}
        norm_to_canonical: Dict[str, str] = {}
        for rname in runner_names:
            c = (rname or "").strip()
            nk = normalize_horse_name(c)
            if nk and nk not in norm_to_canonical:
                norm_to_canonical[nk] = c
        if not norm_to_canonical:
            return {}, []

        # Select up to `max_videos` eligible (<= 30m standard, <= 65m flagship), uncached public YouTube watch URLs
        eligible: List[Dict[str, Any]] = []
        seen_vids = set(extracted_set)
        for v in video_records:
            if len(eligible) >= max_videos:
                break
            if not isinstance(v, dict):
                continue
            vid = extract_video_id(v.get("video_id") or v.get("url") or "")
            if not vid or vid in seen_vids:
                continue
            if not is_eligible_preview_duration(
                v.get("duration_seconds"),
                title=str(v.get("title") or ""),
                channel=str(v.get("channel") or ""),
            ):
                continue
            watch_url = canonical_youtube_url(vid)
            if not watch_url:
                continue
            seen_vids.add(vid)
            eligible.append(dict(v, video_id=vid, url=watch_url))

        if not eligible:
            return {}, []

        client = self._create_client(genai, types, timeout_ms=self.media_timeout_ms)
        runner_list_str = ", ".join(list(norm_to_canonical.values())[:700])
        sentiments: Dict[str, Dict[str, Any]] = {}
        newly_extracted_ids: List[str] = []

        for v in eligible:
            watch_url = v["url"]
            vid = v["video_id"]
            channel = (v.get("channel") or "YouTube").strip()
            title = (v.get("title") or "").strip()
            pub_at = (v.get("published_at") or "").strip()

            prompt_text = (
                f"You are analyzing an Australian horse racing pre-race preview video for {meeting_name}.\n"
                f"VIDEO: [{channel}] {title}\n"
                f"RUNNERS RACING AT {meeting_name.upper()}: {runner_list_str}\n\n"
                "INSTRUCTIONS (STRICT ANTI-HALLUCINATION & MATCHING-MEETING ATTRIBUTION):\n"
                "1. Listen to the audio and watch any on-screen graphics/tips in this video.\n"
                "2. STRICT MEETING & RACE ATTRIBUTION: ONLY include horses from the RUNNERS list above whose EXACT HORSE NAME is explicitly discussed, tipped, praised, or knocked for their upcoming race at the MATCHING meeting/venue. "
                "NEVER smear a jockey's comment (e.g. Rachel King) onto horses she is not riding, NEVER attach feature-race chatter to a different race on the card, and IGNORE any horse mentioned solely as a scratching/withdrawal, a past-start opponent, or racing at a different venue.\n"
                "3. Assign each discussed horse a sentiment score from 1.5 to 9.5 (NOT 5.0):\n"
                "   - 7.5-9.0: Best bet, strong push, standout trial/trackwork praise\n"
                "   - 6.0-7.4: Positive mention, each-way/value hope, solid chance\n"
                "   - 2.0-4.2: Lay, knock, risk/query, negative fitness or map assessment\n"
                "4. Return valid JSON ONLY in this exact format (empty runners object {} if no listed runners are discussed for the matching meeting):\n"
                '{"runners": {"Exact Horse Name": {"score": 7.6, "note": "1 concise grounded sentence citing the venue/race and what the panelist said"}}}'
            )

            dur_s = int(v.get("duration_seconds") or 0)
            video_fps = 0.1 if dur_s > 1800 else 0.2
            try:
                video_part = types.Part(
                    file_data=types.FileData(file_uri=watch_url),
                    video_metadata=types.VideoMetadata(fps=video_fps),
                )
            except Exception as exc:
                logger.debug("Gemini VideoMetadata fallback for %s: %s", vid, exc)
                video_part = types.Part(file_data=types.FileData(file_uri=watch_url))

            parts = [
                video_part,
                types.Part.from_text(text=prompt_text),
            ]
            if self._daily_quota_exhausted:
                break
            parsed = self._call_gemini_with_retry(client, types, parts)
            if self._daily_quota_exhausted:
                break
            if dur_s > 1800 and parsed is not None:
                # Extra TPM breathing room after long flagship videos on free tier
                time.sleep(10.0)
            if not parsed or not isinstance(parsed, dict):
                continue
            newly_extracted_ids.append(vid)

            raw_runners = parsed.get("runners") if isinstance(parsed.get("runners"), dict) else parsed
            matched_here = 0
            for raw_name, info in (raw_runners or {}).items():
                if raw_name == "_model" or not isinstance(info, dict):
                    continue
                nk = normalize_horse_name(str(raw_name))
                if nk not in norm_to_canonical:
                    # Try substring fallback for minor punctuation/prefix differences
                    nk_match = next((k for k in norm_to_canonical if k == nk or (len(nk) >= 5 and (nk in k or k in nk))), None)
                    if not nk_match:
                        continue
                    nk = nk_match
                try:
                    sc = clamp(float(info.get("score", NEUTRAL_SCORE)), 1.5, 9.5)
                except (TypeError, ValueError):
                    continue
                note = str(info.get("note") or info.get("reason") or "").strip()
                if abs(sc - NEUTRAL_SCORE) <= 1e-6 or not note:
                    continue
                if nk in sentiments:
                    prev_sc = float(sentiments[nk]["score"])
                    sentiments[nk]["score"] = clamp(0.5 * prev_sc + 0.5 * sc, 1.5, 9.5)
                    if note.lower() not in sentiments[nk]["note"].lower():
                        sentiments[nk]["note"] = f"{sentiments[nk]['note']} | {note}"[:220]
                else:
                    sentiments[nk] = {
                        "name": norm_to_canonical[nk],
                        "score": sc,
                        "note": note[:220],
                        "channel": channel,
                        "video_id": vid,
                        "published_at": pub_at,
                    }
                matched_here += 1

            logger.info(
                "Native Gemini YouTube extraction [%s | %s] for %s: extracted %d runner sentiment(s)",
                channel,
                vid,
                meeting_name,
                matched_here,
            )

        return sentiments, newly_extracted_ids

    def extract_podcast_runner_sentiments(
        self,
        meeting_name: str,
        episode_records: List[Dict[str, Any]],
        runner_names: List[str],
        already_extracted_keys: Optional[List[str]] = None,
        max_episodes: int = 2,
        audio_cache_dir: Optional[str] = None,
    ) -> Tuple[Dict[str, Dict[str, Any]], List[str], Dict[str, Any]]:
        """
        Extract grounded per-runner sentiments from verified pre-cutoff Podcast RSS episodes:
          - Transcript-first: if `<podcast:transcript>` exists (SRT/VTT/HTML/JSON/TXT), send clean
            text directly to Gemini (minimal tokens, 0 MP3 download).
          - MP3 fallback: stream audio to a temp file under `audio_cache_dir`, upload via
            `client.files.upload`, extract via Gemini audio, and ALWAYS clean up both the uploaded
            Gemini file and the local temp MP3 in `finally:`.
        Returns `(sentiments_map, newly_extracted_cache_keys, stats_dict)`.
        """
        stats = {"transcript_calls": 0, "audio_calls": 0, "audio_seconds": 0, "est_tokens": 0}
        if not self.is_configured or not episode_records or not runner_names:
            return {}, [], stats

        try:
            from google import genai
            from google.genai import types
        except ImportError:
            logger.warning("google-genai not installed; skipping podcast extraction.")
            return {}, [], stats

        extracted_set = {str(x).strip() for x in (already_extracted_keys or []) if str(x).strip()}
        norm_to_canonical: Dict[str, str] = {}
        for rname in runner_names:
            c = (rname or "").strip()
            nk = normalize_horse_name(c)
            if nk and nk not in norm_to_canonical:
                norm_to_canonical[nk] = c
        if not norm_to_canonical:
            return {}, [], stats

        eligible: List[Dict[str, Any]] = []
        seen_keys = set(extracted_set)
        for ep in episode_records:
            if len(eligible) >= max_episodes:
                break
            if not isinstance(ep, dict):
                continue
            ckey = str(ep.get("cache_key") or "").strip()
            if not ckey or ckey in seen_keys:
                continue
            if not ep.get("transcript_url") and not ep.get("audio_url"):
                continue
            seen_keys.add(ckey)
            eligible.append(ep)

        if not eligible:
            return {}, [], stats

        client = self._create_client(genai, types, timeout_ms=self.media_timeout_ms)
        runner_list_str = ", ".join(list(norm_to_canonical.values())[:700])
        sentiments: Dict[str, Dict[str, Any]] = {}
        newly_extracted_keys: List[str] = []
        cache_dir = Path(audio_cache_dir) if audio_cache_dir else Path("/tmp/turfedge_podcast_tmp")

        for ep in eligible:
            if self._daily_quota_exhausted:
                break
            ckey = str(ep["cache_key"])
            channel = str(ep.get("channel") or ep.get("feed_name") or "Podcast").strip()
            title = str(ep.get("title") or "").strip()
            pub_at = str(ep.get("published_at") or "").strip()
            dur_s = int(ep.get("duration_seconds") or 0)

            base_instructions = (
                f"You are analyzing an Australian horse racing pre-race preview podcast episode for {meeting_name}.\n"
                f"PODCAST: [{channel}] {title}\n"
                f"RUNNERS RACING AT {meeting_name.upper()}: {runner_list_str}\n\n"
                "INSTRUCTIONS (STRICT ANTI-HALLUCINATION & MATCHING-MEETING ATTRIBUTION):\n"
                "1. ONLY include horses from the RUNNERS list above whose EXACT HORSE NAME is explicitly discussed, tipped, praised, or knocked for their upcoming race at the MATCHING meeting/venue. NEVER smear a jockey's or trainer's comment onto unrelated horses, and NEVER attach commentary from a feature race onto a different race on the card.\n"
                "2. IGNORE any horse mentioned solely as a scratching/withdrawal, a past-start opponent, or racing at a different venue.\n"
                "3. Assign each discussed horse a sentiment score from 1.5 to 9.5 (NOT 5.0):\n"
                "   - 7.5-9.0: Best bet, strong push, standout trial/trackwork praise\n"
                "   - 6.0-7.4: Positive mention, each-way/value hope, solid chance\n"
                "   - 2.0-4.2: Lay, knock, risk/query, negative fitness or map assessment\n"
                "4. Return valid JSON ONLY in this exact format (empty runners object {} if no listed runners are discussed for the matching meeting):\n"
                '{"runners": {"Exact Horse Name": {"score": 7.6, "note": "1 concise grounded sentence citing the show, venue/race, and what the panelist said"}}}'
            )

            parsed: Optional[Dict[str, Any]] = None
            transcript_text = ""
            if ep.get("transcript_url"):
                transcript_text = fetch_podcast_transcript_text(
                    str(ep["transcript_url"]),
                    content_type=str(ep.get("transcript_type") or ""),
                )

            if transcript_text:
                full_prompt = f"{base_instructions}\n\nEPISODE TRANSCRIPT:\n{transcript_text}"
                parsed = self._call_gemini_with_retry(client, types, full_prompt)
                if parsed is not None:
                    stats["transcript_calls"] += 1
                    stats["est_tokens"] += (len(full_prompt) // 4)
            elif ep.get("audio_url"):
                safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", ckey)[:80] + ".mp3"
                tmp_mp3 = cache_dir / safe_name
                uploaded_file = None
                try:
                    dl = download_podcast_audio(str(ep["audio_url"]), tmp_mp3)
                    if dl is None:
                        continue
                    uploaded_file = client.files.upload(file=str(dl))
                    # Poll briefly if file state is still PROCESSING
                    for _ in range(12):
                        state_name = getattr(getattr(uploaded_file, "state", None), "name", "") or str(getattr(uploaded_file, "state", ""))
                        if "ACTIVE" in state_name.upper() or not state_name:
                            break
                        if "FAILED" in state_name.upper():
                            uploaded_file = None
                            break
                        time.sleep(2.5)
                        uploaded_file = client.files.get(name=uploaded_file.name)
                    if uploaded_file is not None:
                        parsed = self._call_gemini_with_retry(client, types, [uploaded_file, base_instructions])
                        if parsed is not None:
                            stats["audio_calls"] += 1
                            stats["audio_seconds"] += dur_s or 1800
                            stats["est_tokens"] += (dur_s or 1800) * 32 + len(runner_list_str) // 4
                            if dur_s > 2400:
                                time.sleep(8.0)
                except Exception as exc:
                    logger.warning("Podcast audio extraction error [%s | %s]: %s", channel, ckey, exc)
                finally:
                    if uploaded_file is not None:
                        try:
                            client.files.delete(name=uploaded_file.name)
                        except Exception as exc:
                            logger.warning(
                                "Failed to delete uploaded Gemini file %s: %s",
                                getattr(uploaded_file, "name", "?"),
                                exc,
                            )
                    if tmp_mp3.exists():
                        try:
                            tmp_mp3.unlink()
                        except OSError:
                            pass

            if self._daily_quota_exhausted:
                break
            if not parsed or not isinstance(parsed, dict):
                continue

            newly_extracted_keys.append(ckey)
            raw_runners = parsed.get("runners") if isinstance(parsed.get("runners"), dict) else parsed
            matched_here = 0
            for raw_name, info in (raw_runners or {}).items():
                if raw_name == "_model" or not isinstance(info, dict):
                    continue
                nk = normalize_horse_name(str(raw_name))
                if nk not in norm_to_canonical:
                    nk_match = next((k for k in norm_to_canonical if k == nk or (len(nk) >= 5 and (nk in k or k in nk))), None)
                    if not nk_match:
                        continue
                    nk = nk_match
                try:
                    sc = clamp(float(info.get("score", NEUTRAL_SCORE)), 1.5, 9.5)
                except (TypeError, ValueError):
                    continue
                note = str(info.get("note") or info.get("reason") or "").strip()
                if abs(sc - NEUTRAL_SCORE) <= 1e-6 or not note:
                    continue
                if nk in sentiments:
                    prev_sc = float(sentiments[nk]["score"])
                    sentiments[nk]["score"] = clamp(0.5 * prev_sc + 0.5 * sc, 1.5, 9.5)
                    if note.lower() not in sentiments[nk]["note"].lower():
                        sentiments[nk]["note"] = f"{sentiments[nk]['note']} | {note}"[:220]
                else:
                    sentiments[nk] = {
                        "name": norm_to_canonical[nk],
                        "score": sc,
                        "note": note[:220],
                        "channel": channel,
                        "video_id": ckey,
                        "published_at": pub_at,
                    }
                matched_here += 1

            logger.info(
                "Podcast Gemini extraction [%s | %s | %s] for %s: extracted %d runner sentiment(s)",
                channel,
                ckey,
                "transcript" if transcript_text else "audio",
                meeting_name,
                matched_here,
            )

        return sentiments, newly_extracted_keys, stats

    def _call_gemini_with_retry(
        self,
        client: Any,
        types: Any,
        prompt: Any,
        *,
        timeout_ms: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        if self._daily_quota_exhausted:
            return None

        client_http_opts = getattr(getattr(client, "_api_client", None), "_http_options", None)
        client_timeout = getattr(client_http_opts, "timeout", None)
        eff_timeout_ms = int(timeout_ms or client_timeout or self.request_timeout_ms)
        cfg_kwargs: Dict[str, Any] = {
            "response_mime_type": "application/json",
            "temperature": 0.2,
        }
        afc_cls = getattr(types, "AutomaticFunctionCallingConfig", None)
        if afc_cls is not None:
            cfg_kwargs["automatic_function_calling"] = afc_cls(disable=True)
        http_opts = self._build_http_options(types, eff_timeout_ms)
        if http_opts is not None:
            cfg_kwargs["http_options"] = http_opts

        models_to_try = [PRIMARY_MODEL, FALLBACK_MODEL]
        saw_429 = False
        for model_id in models_to_try:
            for attempt in range(3):
                self._wait_for_spacing()
                try:
                    resp = client.models.generate_content(
                        model=model_id,
                        contents=prompt,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    )
                    text = (getattr(resp, "text", None) or "").strip()
                    if text:
                        data = json.loads(text)
                        if isinstance(data, dict):
                            self._consecutive_429_calls = 0
                            data["_model"] = model_id
                            return data
                except Exception as exc:
                    err_str = str(exc)
                    if "403" in err_str or "PERMISSION_DENIED" in err_str:
                        logger.warning(
                            "Gemini 403 PERMISSION_DENIED on %s (likely 18+ age-restricted or private YouTube URL); skipping without retry.",
                            model_id,
                        )
                        return None
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        logger.warning("Model %s not found; trying fallback model...", model_id)
                        break
                    if self._is_timeout_error(exc):
                        logger.warning(
                            "Gemini HTTP timeout on %s (attempt %d/2, timeout=%dms): %s",
                            model_id,
                            attempt + 1,
                            eff_timeout_ms,
                            exc,
                        )
                        if attempt >= 1:
                            logger.warning(
                                "Model %s timed out twice; failing over cleanly instead of stalling pipeline.",
                                model_id,
                            )
                            break
                        time.sleep(3.0)
                        continue
                    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                        saw_429 = True
                        if any(k in err_str for k in ("PerDay", "per_day", "RequestsPerDay", "daily")):
                            logger.warning(
                                "Gemini daily RPD quota exhausted on %s; switching remaining races to deterministic + cached pre_race_intel scores.",
                                model_id,
                            )
                            self._daily_quota_exhausted = True
                            return None
                        wait_s = 15.0 * (attempt + 1)
                        logger.warning("Gemini 429 rate limit on %s; sleeping %.0fs...", model_id, wait_s)
                        time.sleep(wait_s)
                        continue
                    logger.warning("Gemini call error on %s (attempt %d): %s", model_id, attempt + 1, exc)
                    time.sleep(10.0)

        if saw_429:
            self._consecutive_429_calls += 1
            if self._consecutive_429_calls >= 2:
                logger.warning(
                    "Gemini hit %d consecutive full-429 failures (likely daily RPD limit); switching remaining races to deterministic + cached pre_race_intel scores.",
                    self._consecutive_429_calls,
                )
                self._daily_quota_exhausted = True
        return None

    @staticmethod
    def is_horse_explicitly_named(source_text: str, horse_name: str) -> bool:
        """
        Strict horse-name match in source text:
        - Uses exact word-boundary regex so short names (e.g., 'Hy', 'Neo', 'Jet') NEVER match
          substrings like 'hybrid', 'why', or 'rhythm'.
        - Normalizes apostrophes/punctuation cleanly so e.g. `King's Drama` matches `Kings Drama`.
        """
        src = (source_text or "").strip()
        raw_name = (horse_name or "").strip()
        if not src or not raw_name:
            return False
        # Exact word-boundary match on raw name (case-insensitive)
        raw_pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(raw_name) + r"(?![A-Za-z0-9])", re.IGNORECASE)
        if raw_pat.search(src):
            return True
        # Punctuation-normalized word-boundary match (strips apostrophes/hyphens -> spaces)
        norm_name = re.sub(r"['’`]", "", raw_name)
        norm_name = re.sub(r"[^A-Za-z0-9]+", " ", norm_name).strip()
        if len(norm_name) < 3:
            return False
        norm_src = re.sub(r"['’`]", "", src)
        norm_src = re.sub(r"[^A-Za-z0-9]+", " ", norm_src)
        norm_pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(norm_name) + r"(?![A-Za-z0-9])", re.IGNORECASE)
        return bool(norm_pat.search(norm_src))

    @staticmethod
    def check_conflicting_jockey_in_note(
        note: str,
        runner: Dict[str, Any],
        race: Dict[str, Any],
    ) -> Optional[str]:
        """
        Reject cross-runner jockey bleed (e.g. 'Rachel King is confident in her chances' attached to
        #1 Hy ridden by Deon Le Roux when Rachel King is booked on another horse in Gosford R8).
        Returns the conflicting jockey's name if detected, else None.
        """
        txt = (note or "").strip()
        if not txt:
            return None
        own_jockey = re.sub(r"\s+", " ", str(runner.get("jockey") or "").strip()).lower()
        own_trainer = re.sub(r"\s+", " ", str(runner.get("trainer") or "").strip()).lower()
        txt_l = txt.lower()

        other_jockeys: List[str] = []
        for peer in (race.get("scored_runners") or race.get("runners") or []):
            if not isinstance(peer, dict):
                continue
            pj = re.sub(r"\s+", " ", str(peer.get("jockey") or "").strip())
            pj_l = pj.lower()
            if not pj_l or pj_l in ("unknown", "tba", "tbc") or len(pj_l.split()) < 2:
                continue
            if pj_l == own_jockey or (own_trainer and pj_l in own_trainer):
                continue
            if pj not in other_jockeys:
                other_jockeys.append(pj)

        for pj in other_jockeys:
            pat = re.compile(r"(?<![A-Za-z])" + re.escape(pj) + r"(?![A-Za-z])", re.IGNORECASE)
            if pat.search(txt):
                # Allow only if explicitly comparing against another rival ("ahead of ...", "beats ...")
                # Reject whenever the rival jockey is framed as speaking/confident/riding/highlighting this horse
                return pj
        return None

    @staticmethod
    def check_wrong_race_feature_in_note(
        note: str,
        race: Dict[str, Any],
    ) -> Optional[str]:
        """
        Reject wrong-race feature-race bleed (e.g., 'in the Winterbottom Stakes' on Ascot R9/R10
        handicaps, or 'in Race 8' attached to a Race 4 runner).
        """
        txt = (note or "").strip()
        if not txt:
            return None
        txt_l = txt.lower()
        race_name_l = str(race.get("name") or "").lower()
        race_num = int(race.get("race_number") or 0)

        # 1) Explicit wrong race number ("in Race 8", "for Race 3", "R8 at ...")
        if race_num > 0:
            for m in re.finditer(r"\b(?:in|for|of)\s+(?:race\s+|r)(\d{1,2})\b", txt_l):
                cited_rn = int(m.group(1))
                if 1 <= cited_rn <= 12 and cited_rn != race_num:
                    return f"Race {cited_rn} != Race {race_num}"

        # 2) Named feature-race titles mentioned in note that do NOT belong to this race's official title
        feature_titles = (
            "winterbottom stakes",
            "railway stakes",
            "northerly stakes",
            "kingston town classic",
            "melbourne cup",
            "cox plate",
            "caulfield cup",
            "caulfield guineas",
            "the everest",
            "golden slipper",
            "stradbroke handicap",
            "pakenham cup",
            "ballarat cup",
            "jericho cup",
            "wodonga gold cup",
            "the gong",
            "the hunter",
            "the ingham",
            "villiers stakes",
            "summer cup",
            "gosford guineas",
            "belle of the turf",
            "blue diamond",
            "newmarket handicap",
            "australian cup",
            "doncaster mile",
            "queen elizabeth stakes",
            "tj smith stakes",
            "all-star mile",
            "magic millions",
            "zipping classic",
            "cranbourne cup",
            "sandown guineas",
            "eclipse stakes",
            "moonee valley cup",
            "geelong cup",
            "bendigo cup",
            "newcastle cup",
            "wyong cup",
            "hawkesbury cup",
            "doomben cup",
            "queensland derby",
            "queensland oaks",
            "adelaide cup",
            "perth cup",
            "hobart cup",
            "launceston cup",
        )
        for ft in feature_titles:
            if ft in txt_l:
                # Token match against race_name (e.g. "Winterbottom" in "Crown Perth-Winterbottom Stks")
                key_word = ft.split()[0] if ft.split()[0] not in ("the", "queen") else ft.split()[1]
                if key_word not in race_name_l and ft not in race_name_l:
                    return ft
        return None

    @staticmethod
    def is_generic_panelist_clone(note: str) -> bool:
        """Detect fabricated generic boilerplate panelist clones with zero runner-specific substance."""
        txt_l = re.sub(r"\s+", " ", (note or "").strip().lower())
        if not txt_l:
            return False
        clone_patterns = (
            r"\bthe panelist (?:noted|mentioned|highlighted|indicated|expressed concern about) the horse'?s (?:potential|trial performance|recent performances)\b",
            r"\bpanelist (?:noted|mentioned) (?:potential|the horse is a strong chance|the horse has not shown enough|the horse lacks)\b",
            r"\bthe horse has not shown enough to be a factor in this race\b",
            r"\bthe horse lacks the (?:competitive edge|necessary form) (?:needed|to be a serious contender)\b",
            r"\bthe horse has struggled in recent outings and is not a recommended play\b",
            r"\bnoted (?:his|her|the horse'?s) potential and believes (?:it|he|she) is one to watch\b",
            r"\b(?:racing\.com|betfair hub) panelist noted potential\.?$",
            r"\b(?:racing\.com|betfair hub) panelist highlighted trial performance\.?$",
            r"\b(?:racing\.com|betfair hub) panelist identified (?:him|her) as a great chance\.?$",
        )
        return any(re.search(p, txt_l) for p in clone_patterns)

    @staticmethod
    def _is_grounded_in_media_context(
        source_text: str,
        runner: Dict[str, Any],
        race: Dict[str, Any],
        ov_reason: str,
    ) -> bool:
        """
        Strict runner-level grounding verifier for Gemini `#23 youtube_transcripts` and
        `#24 turf_press_intel` overrides:
        1) Requires EXPLICIT normalized horse-name match in `source_text` (NO venue-only or
           jockey/trainer-surname-only passes!).
        2) Rejects cross-runner conflicting jockey attribution (e.g., Rachel King on Deon Le Roux's ride).
        3) Rejects wrong-race feature-race bleed (e.g., Winterbottom Stakes on Ascot R9/R10).
        4) Rejects generic boilerplate panelist clones.
        """
        src = (source_text or "").strip()
        reason = (ov_reason or "").strip()
        reason_l = reason.lower()
        if not src or not reason_l:
            return False
        if reason_l in (NO_DATA_LABEL.lower(), "not mentioned", "unmentioned"):
            return False

        # 1) Explicit horse-name match in source text (word-boundary safe for short names like 'Hy')
        r_name = str(runner.get("name") or "").strip()
        if not GeminiBatchAnalyzer.is_horse_explicitly_named(src, r_name):
            return False

        # 2) Reject conflicting booked jockey attribution (e.g., Rachel King bleeding onto #1 Hy)
        if GeminiBatchAnalyzer.check_conflicting_jockey_in_note(reason, runner, race):
            return False

        # 3) Reject wrong feature-race / wrong race-number bleed
        if GeminiBatchAnalyzer.check_wrong_race_feature_in_note(reason, race):
            return False

        # 4) Reject generic boilerplate panelist clones
        if GeminiBatchAnalyzer.is_generic_panelist_clone(reason):
            return False

        return True

    @staticmethod
    def _is_rss_trial_fresh_and_post_run(
        reason: str,
        race_date_str: Optional[str],
        last_run_date_str: Optional[str],
        max_age_days: int = 60,
    ) -> bool:
        """
        Enforce `<= 60d` AND `trial_date > last_run_date` on Gemini RSS `#8 recent_trials` gap-fill
        so stale/older-prep trials (e.g. 'Won a trial at LFRD in October' cited on 27 Dec) are rejected.
        """
        from datetime import date as _date

        txt = (reason or "").strip()
        if not txt:
            return False

        race_d: Optional[_date] = None
        if race_date_str:
            try:
                race_d = _date.fromisoformat(str(race_date_str).strip()[:10])
            except ValueError:
                race_d = None

        last_run_d: Optional[_date] = None
        if last_run_date_str:
            try:
                last_run_d = _date.fromisoformat(str(last_run_date_str).strip()[:10])
            except ValueError:
                last_run_d = None

        trial_d: Optional[_date] = None
        # 1) Explicit ISO date YYYY-MM-DD
        m_iso = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", txt)
        if m_iso:
            try:
                trial_d = _date.fromisoformat(m_iso.group(1))
            except ValueError:
                pass
        # 2) Explicit AU date DD/MM/YYYY
        if trial_d is None:
            m_au = re.search(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})\b", txt)
            if m_au:
                try:
                    trial_d = _date(int(m_au.group(3)), int(m_au.group(2)), int(m_au.group(1)))
                except ValueError:
                    pass
        # 3) Explicit "Nd ago"
        if trial_d is None:
            m_ago = re.search(r"\b(\d{1,3})\s*d(?:ays?)?\s+ago\b", txt, re.IGNORECASE)
            if m_ago:
                age_d = int(m_ago.group(1))
                if age_d > max_age_days:
                    return False
                if race_d is not None:
                    from datetime import timedelta as _td
                    trial_d = race_d - _td(days=age_d)

        # 4) Month-name mention (e.g. "in October" on a Dec 27 race -> reject if > max_age_days before race_d)
        if trial_d is None and race_d is not None:
            month_map = {
                "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
                "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
                "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
                "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
            }
            m_mon = re.search(
                r"\b(?:in|on|from)\s+(?:early\s+|mid[- ]|late\s+)?([A-Za-z]{3,9})\b|\b(\d{1,2})\s+([A-Za-z]{3,9})\b",
                txt,
                re.IGNORECASE,
            )
            if m_mon:
                mon_tok = (m_mon.group(1) or m_mon.group(3) or "").lower()
                if mon_tok in month_map:
                    mon_num = month_map[mon_tok]
                    yr = race_d.year if mon_num <= race_d.month else race_d.year - 1
                    day_num = int(m_mon.group(2)) if m_mon.group(2) else 15
                    try:
                        # Use mid-month (15th) when only a month name is cited without an exact date
                        import calendar as _cal
                        max_day = _cal.monthrange(yr, mon_num)[1]
                        approx_d = _date(yr, mon_num, min(day_num, max_day))
                        if (race_d - approx_d).days > max_age_days:
                            return False
                        if last_run_d is not None and approx_d <= last_run_d:
                            return False
                    except ValueError:
                        pass

        if trial_d is not None:
            if race_d is not None:
                age = (race_d - trial_d).days
                if age <= 0 or age > max_age_days:
                    return False
            if last_run_d is not None and trial_d <= last_run_d:
                return False

        return True

    def _apply_validated_overrides(
        self,
        race: Dict[str, Any],
        ai_race: Dict[str, Any],
        youtube_transcript: str,
        news_intel: str = "",
    ) -> None:
        """
        Merge Gemini qualitative adjustments while strictly blocking fabricated data on missing text fields.
        Supports venue + race + stable-level matching for pre-cutoff YouTube and Turf Press RSS intel,
        plus grounded pre-race RSS gap filling for recent_trials (#8), gear_changes (#11), and injury_history (#20).
        """
        ai_runners = {int(r.get("runner_number") or 0): r for r in (ai_race.get("runners") or []) if isinstance(r, dict)}
        total_weight = sum(float(f["weight"]) for f in self.weights_cfg["factors"]) or 100.0
        allowed_override_keys = {
            "pedigree_suitability",
            "stewards_comments",
            "trainer_jockey_commentary",
            "injury_history",
            "recent_trials",
            "gear_changes",
            "target_race_prep",
            "youtube_transcripts",
            "turf_press_intel",
        }
        rss_gap_fill_keywords = {
            "recent_trials": ("trial", "jumpout", "jump-out", "gallop", "trackwork", "hitout", "hit-out"),
            "gear_changes": ("blinker", "visor", "winker", "gear", "tongue", "ear muff", "lugger", "gelded", "pacifier", "nose roll"),
            "injury_history": ("vet", "injury", "lame", "bleed", "surgery", "tendon", "sore", "cleared", "wind", "throat", "fitness", "spell", "recovery"),
        }
        news_lower = (news_intel or "").lower()

        for runner in race.get("scored_runners", []):
            ai_r = ai_runners.get(int(runner["runner_number"]))
            if not ai_r:
                continue
            raw_note = (ai_r.get("summary_note") or "").strip()
            runner["ai_note"] = normalize_runner_gender_pronouns(raw_note, runner.get("sex"))
            overrides = ai_r.get("factor_overrides") or {}
            if not isinstance(overrides, dict):
                continue

            runner_name_l = str(runner.get("name") or "").strip().lower()
            runner_in_news = bool(news_lower and runner_name_l and runner_name_l in news_lower)

            composite = 0.0
            for item in runner.get("audit_23pt", []):
                key = item["key"]
                ov = overrides.get(key) if isinstance(overrides.get(key), dict) else None
                ov_reason = str(ov.get("reason") or "").strip() if ov else ""

                # Grounded pre-race RSS gap filling for non-NSW neutral 5.0 gaps in trials, gear, and vet history
                can_rss_gap_fill = (
                    key in rss_gap_fill_keywords
                    and not item.get("has_data")
                    and ov is not None
                    and (runner_in_news or self._is_grounded_in_media_context(news_intel, runner, race, ov_reason))
                    and any(kw in news_lower for kw in rss_gap_fill_keywords[key])
                )
                if can_rss_gap_fill and key == "recent_trials":
                    if not self._is_rss_trial_fresh_and_post_run(ov_reason, race.get("date"), runner.get("last_run_date")):
                        can_rss_gap_fill = False

                # Anti-hallucination hard guard: never let Gemini override a missing text field without grounded source!
                if key in STRICT_TEXT_FACTORS and not item.get("has_data") and not can_rss_gap_fill:
                    item["score"] = NEUTRAL_SCORE
                    item["reason"] = NO_DATA_LABEL
                    item["populated"] = False
                elif can_rss_gap_fill and ov is not None:
                    if ov_reason and ov_reason.lower() != NO_DATA_LABEL.lower():
                        try:
                            new_sc = clamp(float(ov.get("score", item["score"])))
                            item["score"] = clamp(0.6 * new_sc + 0.4 * float(item["score"]))
                            item["has_data"] = True
                            item["populated"] = True
                            cleaned_reason = re.sub(r"\ba\s+(8\d{2,3}m)\b", r"an \1", ov_reason, flags=re.IGNORECASE)
                            item["reason"] = f"Turf Press RSS: {cleaned_reason[:145]}"
                        except (TypeError, ValueError):
                            pass
                elif key in allowed_override_keys and ov is not None:
                    if key == "youtube_transcripts":
                        has_prepopulated = bool(
                            item.get("populated") and abs(float(item.get("score", NEUTRAL_SCORE)) - NEUTRAL_SCORE) > 1e-6
                        )
                        if not youtube_transcript:
                            if not has_prepopulated:
                                item["score"] = NEUTRAL_SCORE
                                item["reason"] = NO_DATA_LABEL
                                item["populated"] = False
                        elif not self._is_grounded_in_media_context(youtube_transcript, runner, race, ov_reason):
                            if not has_prepopulated:
                                item["score"] = NEUTRAL_SCORE
                                item["populated"] = False
                        else:
                            try:
                                new_sc = clamp(float(ov.get("score", item["score"])))
                                if abs(new_sc - NEUTRAL_SCORE) > 1e-6:
                                    item["score"] = clamp(0.65 * new_sc + 0.35 * float(item["score"]))
                                    item["populated"] = True
                                    if ov_reason:
                                        item["reason"] = ov_reason[:160]
                                elif not has_prepopulated:
                                    item["score"] = NEUTRAL_SCORE
                                    if ov_reason:
                                        item["reason"] = ov_reason[:160]
                            except (TypeError, ValueError):
                                pass
                    elif key == "turf_press_intel":
                        has_prepopulated = bool(
                            item.get("populated") and abs(float(item.get("score", NEUTRAL_SCORE)) - NEUTRAL_SCORE) > 1e-6
                        )
                        if not news_intel:
                            if not has_prepopulated:
                                item["score"] = NEUTRAL_SCORE
                                item["reason"] = NO_DATA_LABEL
                                item["populated"] = False
                        elif not self._is_grounded_in_media_context(news_intel, runner, race, ov_reason):
                            if not has_prepopulated:
                                item["score"] = NEUTRAL_SCORE
                                item["populated"] = False
                        else:
                            try:
                                new_sc = clamp(float(ov.get("score", item["score"])))
                                if abs(new_sc - NEUTRAL_SCORE) > 1e-6:
                                    item["score"] = clamp(0.65 * new_sc + 0.35 * float(item["score"]))
                                    item["populated"] = True
                                    if ov_reason:
                                        item["reason"] = ov_reason[:160]
                                elif not has_prepopulated:
                                    item["score"] = NEUTRAL_SCORE
                                    if ov_reason:
                                        item["reason"] = ov_reason[:160]
                            except (TypeError, ValueError):
                                pass
                    else:
                        # CRITICAL GUARD: Never let Gemini's "No data available" / no-data placeholder
                        # blend into or overwrite a real deterministic has_data=True score/reason!
                        ov_reason_l = ov_reason.lower()
                        is_nodata_ov = (
                            not ov_reason_l
                            or ov_reason_l in (
                                NO_DATA_LABEL.lower(),
                                "neutral",
                                "neutral (no data)",
                                "none",
                                "n/a",
                                "no data",
                                "not available",
                                "unavailable",
                            )
                            or "no data available" in ov_reason_l
                            or "no data provided" in ov_reason_l
                        )
                        try:
                            new_sc = clamp(float(ov.get("score", item["score"])))
                        except (TypeError, ValueError):
                            new_sc = None
                        if is_nodata_ov:
                            pass
                        else:
                            if new_sc is not None:
                                item["score"] = clamp(0.6 * new_sc + 0.4 * float(item["score"]))
                                if item.get("has_data"):
                                    item["populated"] = True
                            if ov_reason:
                                item["reason"] = ov_reason[:160]

                item["weighted_points"] = round((float(item["score"]) / 10.0) * float(item["weight"]), 3)
                composite += item["weighted_points"]

            runner["composite_score"] = round((composite / total_weight) * 100.0, 2)

        race["scored_runners"].sort(key=lambda x: x["composite_score"], reverse=True)
