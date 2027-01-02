from __future__ import annotations

import html as html_lib
import logging
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote

from pipeline.src.http_client import PoliteHttpClient
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.ladbrokes import normalize_person_name
from pipeline.src.utils.venues import is_known_track_code

logger = logging.getLogger(__name__)

RA_FREEFIELDS_BASE = "https://racingaustralia.horse/FreeFields"
RA_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_ORIGIN_TAG_RE = re.compile(
    r"\s*\((?:NZ|GB|IRE|FR|USA|JPN|GER|SAF|ARG|CHI|ITY|CAN|HK|SIN|MY|AUS|BRZ|URU|BLKS|VIS|PC|WK)\)",
    re.IGNORECASE,
)
_ANTI_BOT_CHALLENGE_RE = re.compile(
    r"are\s+you\s+human|verify\s+you\s+are\s+human|captcha|cloudflare\s+turnstile|hcaptcha|recaptcha",
    re.IGNORECASE,
)
_SPONSOR_PREFIX_RE = re.compile(
    r"\b(?:sportsbet|ladbrokes|tab\s+park|tab|bet365|thomas\s+farms\s+rc|thomas\s+farms|"
    r"southside|palmerbet|aquis\s+park|aquis|canadian\s+club|pioneer|the\s+valley|"
    r"racecourse|racing\s+club|park|beaumont|royal|turf\s+club)\b",
    re.IGNORECASE,
)
_VENUE_ALIAS_MAP = {
    "illawarra grange": ["kembla grange"],
    "kembla grange": ["illawarra grange"],
    "randwick": ["royal randwick"],
    "royal randwick": ["randwick"],
    "canterbury": ["canterbury park"],
    "canterbury park": ["canterbury"],
    "sandown": ["sandown hillside", "sandown lakeside", "sportsbet sandown hillside", "sportsbet sandown lakeside"],
    "murray bridge": ["murray bridge gh", "thomas farms rc murray bridge"],
    "gold coast": ["tab park gold coast", "aquis park gold coast", "gold coast poly"],
    "moonee valley": ["the valley"],
    "pinjarra": ["pinjarra park"],
    "pinjarra park": ["pinjarra"],
    "newcastle": ["beaumont newcastle"],
    "pakenham": ["southside pakenham", "pakenham synthetic"],
    "sunshine coast": ["sunshine coast poly"],
    "doomben": ["doomben"],
    "eagle farm": ["eagle farm"],
    "morphettville": ["morphettville parks"],
    "gawler": ["sportsbet gawler"],
    "belmont": ["belmont park"],
    "belmont park": ["belmont"],
}


def normalize_ra_horse_name(name: str) -> str:
    """Normalize horse name by stripping origin/gear tags like (NZ), (GB), (IRE), (Blks) and punctuation."""
    if not name:
        return ""
    cleaned = _ORIGIN_TAG_RE.sub("", html_lib.unescape(str(name)))
    # Also strip any remaining trailing parenthetical country/gear markers
    cleaned = re.sub(r"\([^)]*\)", "", cleaned)
    return normalize_horse_name(cleaned)


def _strip_tags(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    txt = html_lib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _format_ra_date(date_str: str) -> str:
    dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
    return dt.strftime("%Y%b%d")


def _parse_ddmonyy_iso(token: str) -> Optional[str]:
    s = (token or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%d%b%y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _venue_tokens(name: str) -> List[str]:
    s = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    s = _SPONSOR_PREFIX_RE.sub(" ", s)
    toks = [t for t in s.split() if len(t) >= 2 and t not in ("rc", "tc", "jc", "gh", "nsw", "vic", "qld", "sa", "wa", "tas", "act", "nt")]
    return toks


def parse_ra_calendar_keys(html_text: str) -> List[str]:
    """Extract unique official FreeFields Key=<DATE,STATE,VENUE> strings from Racing Australia calendar HTML."""
    if not html_text:
        return []
    raw = re.findall(r"(?:Form|Results|Acceptances|Nominations)\.aspx\?Key=([^'\"&<>\r\n]+)", html_text, re.I)
    seen = set()
    out: List[str] = []
    for k in raw:
        decoded = unquote(html_lib.unescape(k)).strip()
        if not decoded or decoded in seen:
            continue
        parts = decoded.split(",")
        if len(parts) < 3:
            continue
        # Skip trial / jumpout / picnic meetings when resolving main race meetings
        if len(parts) >= 4 and parts[3].strip().lower() in ("trial", "jumpout", "picnic"):
            continue
        seen.add(decoded)
        out.append(decoded)
    return out


def match_ra_meeting_key(
    calendar_keys: List[str],
    date_str: str,
    state: str,
    meeting_name: str,
    aliases: Optional[List[str]] = None,
) -> Optional[str]:
    """Match the exact official Racing Australia Key=<DATE,STATE,VENUE> for a meeting."""
    ff_date = _format_ra_date(date_str)
    st_up = (state or "").strip().upper()
    prefix = f"{ff_date},{st_up},"
    day_keys = [k for k in calendar_keys if k.lower().startswith(prefix.lower())]
    if not day_keys:
        return None

    # Build candidate venue names including alias expansions
    cand_names: List[str] = []
    for raw_n in [meeting_name] + list(aliases or []):
        c = (raw_n or "").strip()
        if not c:
            continue
        cand_names.append(c)
        for exp in _VENUE_ALIAS_MAP.get(c.lower(), []):
            cand_names.append(exp)

    cand_lowers = [c.lower() for c in dict.fromkeys(cand_names)]
    cand_token_sets = [set(_venue_tokens(c)) for c in cand_lowers if _venue_tokens(c)]

    best_key: Optional[str] = None
    best_score = 0.0
    for k in day_keys:
        parts = k.split(",")
        venue = parts[2].strip() if len(parts) >= 3 else ""
        v_low = venue.lower()
        if v_low in cand_lowers:
            return k
        v_toks = set(_venue_tokens(venue))
        score = 0.0
        for cl in cand_lowers:
            if cl in v_low or v_low in cl:
                score = max(score, 0.9)
        for cts in cand_token_sets:
            if cts and v_toks:
                inter = len(cts & v_toks)
                if inter > 0:
                    jaccard = inter / len(cts | v_toks)
                    coverage = inter / min(len(cts), len(v_toks))
                    score = max(score, 0.5 * jaccard + 0.5 * coverage)
        if score > best_score:
            best_score = score
            best_key = k

    return best_key if best_score >= 0.55 else None


_TRACK_COND_RE = re.compile(
    r"\b(Good\s*[1-4]|Soft\s*[5-7]|Heavy\s*(?:10|[89])|Firm\s*[12]|Synth(?:etic)?|Poly(?:track)?|Fast|Dead\s*[45]|Slow\s*[67])\b",
    re.IGNORECASE,
)
_BARE_TRACK_COND_AT_START_RE = re.compile(
    r"^\s*(Good|Soft|Heavy|Firm|Dead|Slow|Sand|Dirt|Wet\s*Fast)\b(?!\s+Friday\b)",
    re.IGNORECASE,
)
_LEADING_COND_BLEED_RE = re.compile(
    r"^(?:Good|Soft|Heavy|Firm|Dead|Slow)(?:\s*\d{1,2})?\s+(?!Friday\b)",
    re.IGNORECASE,
)
_CLASS_LABEL_RE = re.compile(
    r"\b(SUPER\s*MDN|BM\s*\d+|0\s*-\s*\d+|RST\s*\d+|RTG\s*\d+\+?|CL\s*[1-6]|Class\s*[1-6]|MDN-?SW|MDN|Maiden|G[123]|Group\s*[123]|LR|Listed|RL|WFA|SWP|SW&P|QLTY|Quality|OPEN|HCP|Handicap|RS[012]MW|[012]MWLY|[012]MW|NMW|SW)\b",
    re.IGNORECASE,
)

# Independent structured class / age / sex / qualifier extractors (Batch B)
_MULTI_AGE_RESTR_RE = re.compile(
    r"(?:(?<![A-Za-z0-9])|(?<=MM))([2-5])\s*(?:Y[O0]|Y)?\s*&\s*([2-5])\s*(?:Y[O0]|Y)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_AGE_RESTR_RE = re.compile(
    r"(?<![A-Za-z0-9])([2-5])\s*(?:Y[O0]|Y|UP)\s*(\+)?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_GLUED_AGE_SEX_RE = re.compile(
    r"(?<![A-Za-z0-9])([2-5])Y(CG|C&G|F|M)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_GLUED_AGE_MDN_RE = re.compile(
    r"(?<![A-Za-z0-9])([2-5])MDN(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_SEX_RESTR_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![A-Za-z])F\s*&\s*M(?![A-Za-z])", re.I), "F&M"),
    (re.compile(r"(?<![A-Za-z])C\s*,?\s*G\s*&\s*E(?![A-Za-z])", re.I), "C&G"),
    (re.compile(r"(?<![A-Za-z])C\s*&\s*G(?![A-Za-z])", re.I), "C&G"),
    (re.compile(r"\bFillies\s*(?:&|and)\s*Mares\b", re.I), "F&M"),
    (re.compile(r"\bColts?,?\s*Geldings?\s*(?:&|and)\s*Entires?\b", re.I), "C&G"),
    (re.compile(r"\bMares\b", re.I), "Mares"),
    (re.compile(r"\bFillies\b", re.I), "Fillies"),
)
_QUALIFIER_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![A-Za-z])PROVMID(?![A-Za-z])", re.I), "PROVMID"),
    (re.compile(r"(?<![A-Za-z])MID(?![A-Za-z])", re.I), "MID"),
    (re.compile(r"(?<![A-Za-z])PROV(?![A-Za-z])", re.I), "PROV"),
    (re.compile(r"(?<![A-Za-z])CTRY(?![A-Za-z])", re.I), "CTRY"),
    (re.compile(r"(?<![A-Za-z])(?:HWY|H['’]?WAY|HIGHWAY)(?![A-Za-z])", re.I), "HWY"),
    (re.compile(r"(?<![A-Za-z])QTIS(?![A-Za-z])", re.I), "QTIS"),
    (re.compile(r"(?<![A-Za-z])VOBIS(?![A-Za-z])", re.I), "VOBIS"),
    (re.compile(r"(?<![A-Za-z])(?:WESTSPEED|W\s*/\s*SPEED)(?![A-Za-z])", re.I), "WESTSPEED"),
    (re.compile(r"(?<![A-Za-z])MM(?![A-Za-z])", re.I), "MM"),
    (re.compile(r"(?<![A-Za-z0-9])BMNT\s*\d{2,3}(?![A-Za-z0-9])", re.I), "NT"),
    (re.compile(r"Apprentices?\b", re.I), "APP"),
    (re.compile(r"(?<![A-Za-z])HEAT(?![A-Za-z])", re.I), "HEAT"),
    (re.compile(r"(?<![A-Za-z])(?:FINAL|FNL)(?![A-Za-z])", re.I), "FINAL"),
    (re.compile(r"(?<![A-Za-z])PREL(?:UDE)?(?![A-Za-z])", re.I), "PREL"),
    (re.compile(r"(?<![A-Za-z])CHAMP(?:IONSHIPS?)?(?![A-Za-z])", re.I), "CHAMP"),
    (re.compile(r"(?<![A-Za-z0-9])(?:RS)?1MW(?![A-Za-z0-9])", re.I), "1MW"),
    (re.compile(r"(?<![A-Za-z0-9])(?:RS)?2MW(?![A-Za-z0-9])", re.I), "2MW"),
)
_CLASS_CODE_PATTERNS: Tuple[Tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"(?<![A-Za-z0-9])(?:G1|Group\s*1)(?![A-Za-z0-9])", re.I), lambda _m: "G1"),
    (re.compile(r"(?<![A-Za-z0-9])(?:G2|Group\s*2)(?![A-Za-z0-9])", re.I), lambda _m: "G2"),
    (re.compile(r"(?<![A-Za-z0-9])(?:G3|Group\s*3)(?![A-Za-z0-9])", re.I), lambda _m: "G3"),
    (re.compile(r"(?<![A-Za-z0-9])(?:LR|Listed)(?![A-Za-z0-9])", re.I), lambda _m: "Listed"),
    # Restricted Listed (keep strictly distinct from open Listed / LR)
    (re.compile(r"(?<![A-Za-z0-9])RL(?![A-Za-z0-9])", re.I), lambda _m: "RL"),
    # Preserve SUPER MDN even when age/sex sits between SUPER and MDN (e.g. "SUPER 3Y MDN", "SUPER 3Y MDN-SW")
    (re.compile(r"\bSUPER\b.*\b(?:MDN|Maiden)(?:\s*-?\s*SW)?\b", re.I), lambda _m: "SUPER MDN"),
    (re.compile(r"\b(?:MDN|Maiden)\s*-?\s*SW\b", re.I), lambda _m: "MDN-SW"),
    (re.compile(r"(?<![A-Za-z0-9])[2-5]MDN\s*-?\s*SW(?![A-Za-z0-9])", re.I), lambda _m: "MDN-SW"),
    (re.compile(r"\b(?:MDN|Maiden)\b", re.I), lambda _m: "MDN"),
    (re.compile(r"(?<![A-Za-z0-9])[2-5]MDN(?![A-Za-z0-9])", re.I), lambda _m: "MDN"),
    # NT Benchmark (e.g. "BMNT 74"), glued benchmarks (e.g. "BM66Apprentices", "COUNTRYMILEBM80")
    # Strictly exclude MBM\d{2} country-cup shorthand (e.g. "BATH CUP MBM78") via (?<![Mm0-9])
    (re.compile(r"(?<![A-Za-z0-9])BMNT\s*(\d{2,3})(?![A-Za-z0-9])", re.I), lambda m: f"BM{int(m.group(1))}"),
    (
        re.compile(r"(?<![Mm0-9])BM\s*(\d{2,3})(?:(?![A-Za-z0-9])|(?=Apprentices?\b|App\b))", re.I),
        lambda m: f"BM{int(m.group(1))}",
    ),
    # Distinct max-rating band: keep 0-55 / 0-58 / 0-78 distinct from BM55 (NEVER collapse into BM!)
    (re.compile(r"(?<![A-Za-z0-9])0\s*-\s*(\d{2})(?![A-Za-z0-9])", re.I), lambda m: f"0-{int(m.group(1))}"),
    (re.compile(r"(?<![A-Za-z0-9])RST\s*(\d{2})(?![A-Za-z0-9])", re.I), lambda m: f"RST{int(m.group(1))}"),
    (re.compile(r"(?<![A-Za-z0-9])RTG\s*(\d{2,3})(\+)?(?![A-Za-z0-9])", re.I), lambda m: f"RTG{int(m.group(1))}{m.group(2) or ''}"),
    # WA ratings handicap (e.g. "64+", "MOORA CUP 64+")
    (re.compile(r"(?<![A-Za-z0-9])([4-9]\d|1[01]\d)\+(?![A-Za-z0-9])"), lambda m: f"RTG{int(m.group(1))}+"),
    # NZ / overseas Rating classes (e.g. "RATING 75", "RATING 100")
    (re.compile(r"(?<![A-Za-z0-9])RATING\s*(\d{2,3})(?![A-Za-z0-9])", re.I), lambda m: f"Rating {int(m.group(1))}"),
    # Picnic classes (PIC CL3T, PIC-TRPY1, PIC-TRPY3)
    (re.compile(r"(?<![A-Za-z0-9])PIC\s*-?\s*TRPY\s*([1-6])(?![A-Za-z0-9])", re.I), lambda m: f"PIC TRPY{m.group(1)}"),
    (re.compile(r"(?<![A-Za-z0-9])PIC\s*-?\s*TRPY(?![A-Za-z0-9])", re.I), lambda _m: "PIC TRPY"),
    (re.compile(r"(?<![A-Za-z0-9])PIC\s+CL\s*([1-6])T(?![A-Za-z0-9])", re.I), lambda m: f"PIC CL{m.group(1)}T"),
    # Class 1-6 (including CL3SW / CL3-SW Highway Set Weights and CL3T Trophy)
    (
        re.compile(r"(?<![A-Za-z0-9])(?:CL|Class)\s*([1-6])\s*-?\s*SW(?![A-Za-z0-9])", re.I),
        lambda m: f"CL{m.group(1)}-SW",
    ),
    (re.compile(r"(?<![A-Za-z0-9])(?:CL|Class)\s*([1-6])T(?![A-Za-z0-9])", re.I), lambda m: f"CL{m.group(1)}T"),
    (re.compile(r"(?<![A-Za-z0-9])(?:CL|Class)\s*([1-6])(?![A-Za-z0-9])", re.I), lambda m: f"CL{m.group(1)}"),
    (re.compile(r"(?<![A-Za-z0-9])(?:CLB|Class\s*B)(?![A-Za-z0-9])", re.I), lambda _m: "CLB"),
    (re.compile(r"(?<![A-Za-z0-9])(?:HWY-)?C([1-6])(?![A-Za-z0-9])", re.I), lambda m: f"CL{m.group(1)}"),
    (re.compile(r"(?<![A-Za-z0-9])(?:HDLE|HURDLE)(?![A-Za-z0-9])", re.I), lambda _m: "HDLE"),
    (re.compile(r"(?<![A-Za-z0-9])(?:STPL|STEEPLE(?:CHASE)?)(?![A-Za-z0-9])", re.I), lambda _m: "STPL"),
    # WA 0MWLY (Zero Metro Wins Last Year — MUST precede 0MW)
    (re.compile(r"(?<![A-Za-z0-9])(?:RS)?0MWLY(?![A-Za-z0-9])", re.I), lambda _m: "0MWLY"),
    (re.compile(r"(?<![A-Za-z0-9])WFA(?![A-Za-z0-9])", re.I), lambda _m: "WFA"),
    (re.compile(r"(?<![A-Za-z0-9])SW(?:&|\s*&\s*)?P(?![A-Za-z0-9])", re.I), lambda _m: "SWP"),
    (re.compile(r"(?<![A-Za-z0-9])(?:QLTY|Quality)(?![A-Za-z0-9])", re.I), lambda _m: "QLTY"),
    (re.compile(r"(?<![A-Za-z0-9])OPEN(?![A-Za-z0-9])", re.I), lambda _m: "OPEN"),
    (re.compile(r"(?<![A-Za-z0-9])(?:HCP|Handicap)(?![A-Za-z0-9])", re.I), lambda _m: "HCP"),
    (re.compile(r"(?<![A-Za-z0-9])(?:RS)?0MW(?![A-Za-z0-9])", re.I), lambda _m: "0MW"),
    (re.compile(r"(?<![A-Za-z0-9])NMW(?![A-Za-z0-9])", re.I), lambda _m: "NMW"),
    (re.compile(r"(?<![A-Za-z0-9])(?:RS)?1MW(?![A-Za-z0-9])", re.I), lambda _m: "1MW"),
    (re.compile(r"(?<![A-Za-z0-9])(?:RS)?2MW(?![A-Za-z0-9])", re.I), lambda _m: "2MW"),
    # WA Westspeed Platinum abbreviated as "Westspeed Plat" / "W/SPEED PLAT" (keep distinct from 2YO/3YO Plate)
    (re.compile(r"(?<![A-Za-z0-9])(?:WESTSPEED|W\s*/\s*SPEED)\s+PLAT(?:INUM)?(?![A-Za-z0-9])", re.I), lambda _m: "WESTSPEED PLAT"),
    (re.compile(r"(?<![A-Za-z0-9])(?:PLATE|PLAT)(?![A-Za-z0-9])", re.I), lambda _m: "PLATE"),
    (re.compile(r"(?<![A-Za-z0-9])SW(?![A-Za-z0-9])", re.I), lambda _m: "SW"),
    (re.compile(r"\bRESTRICTED\s+QTIS\b", re.I), lambda _m: "RST QTIS"),
)
_BARE_SHORT_BM_RE = re.compile(r"(?<![A-Za-z0-9])B([4-9]\d)(?![A-Za-z0-9])")


def _strip_condition_bleed(raw: str) -> str:
    """Strip leaked leading unnumbered track-condition word (Good/Soft/Heavy/Firm) when followed by class text."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    if not s:
        return ""
    stripped = _LEADING_COND_BLEED_RE.sub("", s, count=1).strip()
    return stripped if stripped else s


def _extract_ra_class_raw(rem_txt: str, after_date_pos: int, cond_end_pos: Optional[int], dist_end_pos: Optional[int]) -> str:
    """
    Extract the raw race class / race-name block from a Racing Australia `remain` row,
    which sits cleanly between `{track_cond}` (or `{dist}m`) and `${prize_money}`.
    """
    start_pos = cond_end_pos if cond_end_pos is not None else (dist_end_pos if dist_end_pos is not None else after_date_pos)
    tail = rem_txt[start_pos:].strip()
    if not tail:
        return ""
    # Stop right before the first dollar prize/odds token or jockey/weight/barrier marker
    cut_m = re.search(r"\$\s*\d|\b(?:Barrier|Bar\.?|1st|2nd)\b", tail, re.I)
    raw = tail[: cut_m.start()].strip(" ,;-:/") if cut_m else tail[:60].strip(" ,;-:/")
    raw = _strip_condition_bleed(raw)
    return raw[:80]


def parse_ra_class_fields(class_raw: str) -> Dict[str, Any]:
    """
    Independently parse an RA race class/name string into structured fields:
      - `class_code`: normalized class (`MDN`, `SUPER MDN`, `BM64`, `0-55`, `CL1`, `0MWLY`, `RL`, `HCP`, `OPEN`, `SW`, `QLTY`, `G1`, etc.)
                      NEVER an age-only (`3YO`) or sex-only (`F&M`, `C&G`) token!
      - `age_restriction`: `2YO`, `3YO`, `2&3YO`, `3&4YO`, `3YO+`, `4YO+`, etc. only when explicitly present.
      - `sex_restriction`: `F&M`, `C&G`, `Mares`, `Fillies` only when explicitly present.
      - `qualifiers`: list of explicit region/series qualifiers (`MID`, `PROV`, `CTRY`, `HWY`, `QTIS`, `VOBIS`, `WESTSPEED`, `MM`, `NT`, `APP`, `HEAT`, `FINAL`, `1MW`, `2MW`).
      - `class_label`: backwards-compatible compact label (e.g. `3YO HCP`, `3YO SUPER MDN`, `F&M BM64`, `0-55`, `MID BM64`).
      - `class_raw_clean`: `class_raw` with any leaked leading track-condition word stripped.
    """
    raw = _strip_condition_bleed(class_raw)
    if not raw:
        return {
            "class_code": "",
            "age_restriction": "",
            "sex_restriction": "",
            "qualifiers": [],
            "class_label": "",
            "class_raw_clean": "",
        }

    # 1. Age restriction (multi-age 2YO & 3YO / MM3&4YO first, then single 3Y -> 3YO, 3UP -> 3YO+, glued 2YCG/2YF/2MDN)
    age_restriction = ""
    glued_sex_fallback = ""
    multi_age_m = _MULTI_AGE_RESTR_RE.search(raw)
    if multi_age_m:
        age_restriction = f"{multi_age_m.group(1)}&{multi_age_m.group(2)}YO"
    else:
        age_m = _AGE_RESTR_RE.search(raw)
        if age_m:
            num = age_m.group(1)
            tok_full = age_m.group(0).upper()
            has_plus = bool(age_m.group(2)) or ("UP" in tok_full)
            age_restriction = f"{num}YO+" if has_plus else f"{num}YO"
        else:
            glued_as_m = _GLUED_AGE_SEX_RE.search(raw)
            if glued_as_m:
                age_restriction = f"{glued_as_m.group(1)}YO"
                sx_tok = glued_as_m.group(2).upper()
                glued_sex_fallback = "C&G" if sx_tok in ("CG", "C&G") else ("Fillies" if sx_tok == "F" else "Mares")
            else:
                glued_mdn_m = _GLUED_AGE_MDN_RE.search(raw)
                if glued_mdn_m:
                    age_restriction = f"{glued_mdn_m.group(1)}YO"

    # 2. Sex restriction
    sex_restriction = ""
    for pat, canon in _SEX_RESTR_PATTERNS:
        if pat.search(raw):
            sex_restriction = canon
            break
    if not sex_restriction and glued_sex_fallback:
        sex_restriction = glued_sex_fallback

    # 3. Normalized class_code (NEVER age-only or sex-only!)
    class_code = ""
    for pat, fn in _CLASS_CODE_PATTERNS:
        m = pat.search(raw)
        if m:
            class_code = fn(m)
            break

    # Short country benchmark shorthand (e.g. "B45" -> "BM45"), strictly excluding named Cup codes (e.g. "NAROOMA CUP B86")
    if not class_code and "CUP" not in raw.upper():
        b_m = _BARE_SHORT_BM_RE.search(raw)
        if b_m:
            class_code = f"BM{int(b_m.group(1))}"

    # 4. Qualifiers (omit a qualifier if it is already the primary class_code, e.g. 1MW or RST QTIS)
    qualifiers: List[str] = []
    for pat, q_canon in _QUALIFIER_PATTERNS:
        if pat.search(raw) and q_canon != class_code and q_canon not in class_code.split() and q_canon not in qualifiers:
            qualifiers.append(q_canon)

    # 5. Compose clean backwards-compatible `class_label` (without spaces in `0-55`)
    parts: List[str] = []
    for q in qualifiers:
        if q in ("MID", "PROV", "CTRY", "HWY"):
            parts.append(q)
            break
    if age_restriction:
        parts.append(age_restriction)
    if sex_restriction:
        parts.append(sex_restriction)
    if class_code:
        parts.append(class_code)
    class_label = " ".join(parts).strip() if class_code else ""

    return {
        "class_code": class_code,
        "age_restriction": age_restriction,
        "sex_restriction": sex_restriction,
        "qualifiers": qualifiers,
        "class_label": class_label,
        "class_raw_clean": raw,
    }


def _normalize_track_cond_token(raw: str) -> str:
    s = re.sub(r"\s+", "", (raw or "").strip())
    if not s:
        return ""
    low = s.lower()
    if low.startswith("synth") or low.startswith("poly"):
        return "Synthetic"
    return s[0].upper() + s[1:].lower()


_PRIZE_MONEY_RE = re.compile(r"\(\s*\$\d[\d,]*(?:\.\d+)?\s*\)|\$\d{1,3}(?:,\d{3})+(?:\.\d+)?|\$0{2,}\b")
_SP_CHAIN_RE = re.compile(r"\$(\d+(?:\.\d+)?)(?:F|EF)?(?:\s*/\s*\$?(\d+(?:\.\d+)?)(?:F|EF)?)+", re.IGNORECASE)
_SP_SINGLE_TAIL_RE = re.compile(r"\$(\d+(?:\.\d+)?)(?:F|EF)?\s*$", re.IGNORECASE)


def parse_ra_starting_price(rem_txt: str) -> Optional[float]:
    """
    Extract the official Starting Price (SP) from a Racing Australia Form.aspx row,
    NEVER matching prize money (e.g. '$150,000', '($5,400)', '$000').
    RA rows end with odds chains like '$11/$9.50/$9/$9.50' (final price = SP) or
    a trailing single price like '$15.20', '$2.20F', '$101', '$17.50F'.
    """
    if not rem_txt:
        return None
    cleaned = _PRIZE_MONEY_RE.sub(" ", rem_txt).strip()
    # 1. Prefer RA's slash-delimited market chain ($open/$mid/$mid/$sp) -> take the LAST valid price
    chains = list(_SP_CHAIN_RE.finditer(cleaned))
    if chains:
        raw_chain = chains[-1].group(0)
        parts = re.findall(r"(\d+(?:\.\d+)?)", raw_chain)
        if parts:
            try:
                val = round(float(parts[-1]), 2)
                if val > 1.0:
                    return val
            except ValueError:
                pass
    # 2. Fallback: trailing single SP token at end of row (e.g. "$15.20", "$2.20F", "$101", "$17.50F")
    tail_m = _SP_SINGLE_TAIL_RE.search(cleaned)
    if tail_m:
        try:
            val = round(float(tail_m.group(1)), 2)
            if val > 1.0:
                return val
        except ValueError:
            pass
    return None


_FORM_STAT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("career", re.compile(r"\b(?:Record|Career)\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("track_distance", re.compile(r"\b(?:Trk\s*/\s*Dist|Track\s*/\s*Dist|T&D)\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("track", re.compile(r"\bTrack(?!\s*/\s*Dist)\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("distance", re.compile(r"(?<!/)\bDist(?:ance)?\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("firm", re.compile(r"\bFirm\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("good", re.compile(r"\bGood\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("soft", re.compile(r"\bSoft\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("heavy", re.compile(r"\bHeavy\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("synthetic", re.compile(r"\bSynth(?:etic)?\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("first_up", re.compile(r"\b(?:1st|First)\s*Up\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("second_up", re.compile(r"\b(?:2nd|Second)\s*Up\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("third_up", re.compile(r"\b(?:3rd|Third)\s*Up\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("fourth_up", re.compile(r"\b(?:4th|Fourth)\s*Up\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
    ("jumps_record", re.compile(r"\b(?:Jumps?|Hurdle\s*/\s*Steeple)\s*:?\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", re.I)),
)


def parse_ra_form_stats(header_html: str) -> Dict[str, str]:
    """
    Extract compact `S:W-2-3` career/track/distance/surface/prep splits from a runner's
    Racing Australia `horse-form-table` summary block (excluding `horse-last-start` rows).
    Only includes fields actually present in HTML (`third_up` / `fourth_up` omitted when absent).
    """
    if not header_html:
        return {}
    txt = _strip_tags(header_html).replace("\xa0", " ")
    stats: Dict[str, str] = {}
    for key, pat in _FORM_STAT_PATTERNS:
        m = pat.search(txt)
        if m:
            stats[key] = f"{int(m.group(1))}:{int(m.group(2))}-{int(m.group(3))}-{int(m.group(4))}"
    return stats


_RACE_PRIZE_RE = re.compile(r"(?<!\()\$\s*(\d{1,3}(?:,\d{3})+|\d{4,})\b")
_CLAIM_KG_RE = re.compile(
    r"\(\s*(?:a\s*(\d+(?:\.\d+)?)(?:\s*/\s*\d+(?:\.\d+)?\s*kg)?|-(\d+(?:\.\d+)?)\s*kg)\s*\)",
    re.I,
)
_CARRIED_WEIGHT_DIFF_RE = re.compile(
    r"\b(\d{2}(?:\.\d)?)\s*kg\s*\(\s*cd\s*(\d{2}(?:\.\d)?)\s*kg\s*\)",
    re.I,
)
_RACE_TIME_RE = re.compile(r"\b(\d:\d{2}\.\d{2})\b")
_LAST_600M_RE = re.compile(r"(?:\(\s*600m\s+|\b600m\s*:?\s*)(\d{2}\.\d{2})\b", re.I)
_POS_800M_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*@\s*800m\b|\b800m\s*:?\s*(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
_POS_400M_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*@\s*400m\b|\b400m\s*:?\s*(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
_PLACED_RUNNER_1ST_RE = re.compile(
    r"\b1st\s+([A-Za-z0-9][A-Za-z0-9'\-\s\(\)]{1,42}?)\s+(\d{2}(?:\.\d)?)\s*kg\b",
    re.I,
)
_PLACED_RUNNER_2ND_RE = re.compile(
    r"\b2nd\s+([A-Za-z0-9][A-Za-z0-9'\-\s\(\)]{1,42}?)\s+(\d{2}(?:\.\d)?)\s*kg\b",
    re.I,
)
_JOCKEY_BEFORE_WT_RE = re.compile(
    r"(?:(?:\(\s*\$[\d,]+\s*\))|(?:\$[\d,]+)|(?:Good\s*[1-4]|Soft\s*[5-7]|Heavy\s*(?:10|[89])|Firm\s*[12]|Synth(?:etic)?)|(?:MDN(?:-?SW)?|BM\s*\d+|CL[1-6]|OPEN|HCP|WFA|SWP|0\s*-\s*\d+|G[123]|LR|BT|JumpOut|TRL|[234]Y(?:O)?\+?|F&M|C&G|RST\s*\d+|PROV|MID))\s+"
    r"((?:(?:Ms|Mr|Mrs|Miss)\.?\s+)?(?:[A-Z][A-Za-z'\-]*\.?\s+){1,3}[A-Z][A-Za-z'\-]+)"
    r"(?:\s*\(\s*(?:Jnr|Snr|Jr|Sr)\.?\s*\))?"
    r"(?:\s*\(\s*(?:a(?:\s*\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?\s*kg)?)?|-\d+(?:\.\d+)?\s*kg)\s*\))?\s+"
    r"(\d{1,2}(?:\.\d)?)\s*kg\b"
)
_JOCKEY_FALLBACK_TAIL_RE = re.compile(
    r"(?:(?:\(\s*\$[\d,]+\s*\))|(?:\$[\d,]+))\s+"
    r"((?:(?:Ms|Mr|Mrs|Miss)\.?\s+)?(?:[A-Z][A-Za-z'\-]*\.?\s+){1,4}[A-Z][A-Za-z'\-]+)"
    r"(?:\s*\(\s*(?:Jnr|Snr|Jr|Sr)\.?\s*\))?"
    r"(?:\s*\(\s*(?:a(?:\s*\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?\s*kg)?)?|-\d+(?:\.\d+)?\s*kg)\s*\))?\s+"
    r"(\d{1,2}(?:\.\d)?)\s*kg\b"
)
_JOCKEY_BAD_TOKENS = {
    "good", "soft", "heavy", "firm", "synth", "synthetic", "fast", "dead", "slow",
    "maiden", "mdn", "open", "hcp", "barrier", "trial", "jumpout", "jump", "out",
    "future", "run", "class", "listed", "group", "stakes", "plate", "cup",
}


def _clean_placed_horse_name(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip(" ,;-:"))
    if not cleaned or len(cleaned) < 2:
        return ""
    if cleaned.lower().startswith(("barrier ", "bar ", "br ")):
        return ""
    return cleaned


def _extract_ra_row_details(rem_txt: str, is_trial: bool) -> Dict[str, Any]:
    """
    Defensively extract extended Sportsbet-style details from RA `horse-last-start` `<td class="remain">`.
    Any field not reliably present is omitted (treated as null by callers) and never raises.
    """
    out: Dict[str, Any] = {}
    if not rem_txt:
        return out

    try:
        # 1. Race prizemoney (e.g. "$55,000", skipping horse share in parens "($4,950)" and "$000")
        if not is_trial:
            pm_m = _RACE_PRIZE_RE.search(rem_txt)
            if pm_m:
                pm_val = int(pm_m.group(1).replace(",", ""))
                if pm_val > 0:
                    out["prize_money"] = pm_val

        # 2. Apprentice claim kg: supports "(a3/51.5kg)", "(a1.5)", "(-2kg)", AND RA's "59.5kg (cd 56.5kg)"!
        cl_val: Optional[float] = None
        cl_m = _CLAIM_KG_RE.search(rem_txt)
        if cl_m:
            raw_cl = cl_m.group(1) or cl_m.group(2)
            if raw_cl:
                cl_val = round(float(raw_cl), 1)
        if cl_val is None:
            cd_m = _CARRIED_WEIGHT_DIFF_RE.search(rem_txt)
            if cd_m:
                allotted = float(cd_m.group(1))
                carried = float(cd_m.group(2))
                diff = round(allotted - carried, 1)
                if 0.0 < diff <= 4.0:
                    cl_val = diff
        if cl_val is not None and 0.0 < cl_val <= 4.0:
            out["claim_kg"] = cl_val

        # 3. Jockey name (appears directly before horse's weight_kg, optional bare "(a)" or "(aN)" apprentice tag)
        # Strip everything from "Barrier"/"1st"/"2nd" onward so we never match a placed horse name as jockey
        prefix_cut = re.split(r"\b(?:Barrier|Bar\.?|1st|2nd)\b", rem_txt, maxsplit=1, flags=re.I)[0]
        jk_m = _JOCKEY_BEFORE_WT_RE.search(prefix_cut) or _JOCKEY_FALLBACK_TAIL_RE.search(prefix_cut)
        if jk_m:
            cand_jk = re.sub(r"^(?:Ms|Mr|Mrs|Miss)\.?\s+", "", jk_m.group(1).strip(), flags=re.I)
            toks = [t.lower() for t in cand_jk.split()]
            if toks and not any(t in _JOCKEY_BAD_TOKENS for t in toks):
                norm_jk = normalize_person_name(cand_jk)
                if norm_jk:
                    out["jockey"] = norm_jk

        # 4. 1st / 2nd placed horse name & weight
        w1_m = _PLACED_RUNNER_1ST_RE.search(rem_txt)
        if w1_m:
            w1_name = _clean_placed_horse_name(w1_m.group(1))
            w1_wt = round(float(w1_m.group(2)), 1)
            if w1_name:
                out["winner_name"] = w1_name
                if 40.0 <= w1_wt <= 80.0:
                    out["winner_weight_kg"] = w1_wt

        w2_m = _PLACED_RUNNER_2ND_RE.search(rem_txt)
        if w2_m:
            w2_name = _clean_placed_horse_name(w2_m.group(1))
            w2_wt = round(float(w2_m.group(2)), 1)
            if w2_name:
                out["second_place_name"] = w2_name
                if 40.0 <= w2_wt <= 80.0:
                    out["second_weight_kg"] = w2_wt

        # 5. Race time & last 600m sectional
        rt_m = _RACE_TIME_RE.search(rem_txt)
        if rt_m:
            out["race_time"] = rt_m.group(1)

        s6_m = _LAST_600M_RE.search(rem_txt)
        if s6_m:
            out["last_600m"] = s6_m.group(1)

        # 6. In-running 800m & 400m positions
        p8_m = _POS_800M_RE.search(rem_txt)
        if p8_m:
            p8_val = int(p8_m.group(1) or p8_m.group(2))
            if 1 <= p8_val <= 30:
                out["pos_800m"] = p8_val

        p4_m = _POS_400M_RE.search(rem_txt)
        if p4_m:
            p4_val = int(p4_m.group(1) or p4_m.group(2))
            if 1 <= p4_val <= 30:
                out["pos_400m"] = p4_val
    except Exception as exc:
        logger.debug("RA row detail parse fallback (is_trial=%s): %s", is_trial, exc)

    return out


def _parse_ra_start_row(pos_raw_html: str, rem_raw_html: str, cutoff_dt: Any) -> Optional[Tuple[bool, Dict[str, Any], Dict[str, Any]]]:
    """
    Parse one <tr class="OddRow|EvenRow"> from RA FreeFields `horse-last-start` or `HorseFullForm.aspx`.
    Returns `(is_trial, legacy_run_dict, recent_history_entry)` or `None` if invalid / `date >= cutoff_dt`.
    """
    pos_txt = _strip_tags(pos_raw_html).replace("\xa0", " ")
    rem_txt = _strip_tags(rem_raw_html).replace("\xa0", " ")

    dv_m = re.search(r"^([A-Z0-9][A-Z0-9\s]{1,12}?)\s+(\d{1,2}[A-Z][a-z]{2}\d{2})\b", rem_txt)
    if not dv_m:
        return None
    venue_code = re.sub(r"\s+", " ", dv_m.group(1)).strip()
    run_iso = _parse_ddmonyy_iso(dv_m.group(2))
    if not run_iso:
        return None

    try:
        run_dt = datetime.strptime(run_iso, "%Y-%m-%d").date()
    except ValueError:
        return None
    if run_dt >= cutoff_dt:
        return None

    rem_low = rem_txt.lower()
    is_trial = bool(
        re.search(r"(?:^|\b)[TJ]\s*\d+\s+of\s+\d+", pos_txt)
        or re.search(r"<font[^>]*>\s*[TJ]\s*</font>", pos_raw_html, re.I)
        or "-bt" in rem_low
        or re.search(r"(?:-|\b)trl\b", rem_low)
        or "barrier trial" in rem_low
        or "jump out" in rem_low
        or "jumpout" in rem_low
    )
    is_jumpout = bool(
        "jump out" in rem_low or "jumpout" in rem_low or re.search(r">J<", pos_raw_html) or re.search(r"(?:^|\b)J\s*\d+\s+of\s+\d+", pos_txt)
    )
    trial_kind = "JumpOut" if is_jumpout else "Barrier Trial"

    pof_m = re.search(r"(\d+)\s+of\s+(\d+)", pos_txt, re.I)
    finish_pos = int(pof_m.group(1)) if pof_m else 99
    starters = int(pof_m.group(2)) if pof_m else 0

    dist_m = re.search(r"\b(\d{3,4})m\b", rem_txt)
    dist_val = int(dist_m.group(1)) if dist_m else 0

    # Scope track-condition match before the first prize/odds token so horse names never false-match
    pre_prize_cut = re.search(r"\$\s*\d|\b(?:Barrier|Bar\.?|1st|2nd)\b", rem_txt[dv_m.end():], re.I)
    cond_window = rem_txt[dv_m.end() : dv_m.end() + pre_prize_cut.start()] if pre_prize_cut else rem_txt[dv_m.end() :]
    cond_m = _TRACK_COND_RE.search(cond_window)
    if cond_m:
        track_cond = _normalize_track_cond_token(cond_m.group(1))
        cond_end_abs: Optional[int] = dv_m.end() + cond_m.end()
    else:
        track_cond = ""
        cond_end_abs = None
        if dist_m:
            bare_m = _BARE_TRACK_COND_AT_START_RE.match(rem_txt[dist_m.end():])
            if bare_m:
                track_cond = _normalize_track_cond_token(bare_m.group(1))
                cond_end_abs = dist_m.end() + bare_m.end()
    dist_end_abs = dist_m.end() if dist_m else None

    class_raw = "" if is_trial else _extract_ra_class_raw(rem_txt, dv_m.end(), cond_end_abs, dist_end_abs)
    cls_parsed = parse_ra_class_fields(class_raw) if not is_trial else {
        "class_code": "",
        "age_restriction": "",
        "sex_restriction": "",
        "qualifiers": [],
        "class_label": "",
        "class_raw_clean": "",
    }
    if not is_trial and cls_parsed.get("class_raw_clean"):
        class_raw = cls_parsed["class_raw_clean"]
    class_code = cls_parsed["class_code"]
    age_restr = cls_parsed["age_restriction"]
    sex_restr = cls_parsed["sex_restriction"]
    qualifiers = cls_parsed["qualifiers"]
    class_lbl = cls_parsed["class_label"]

    # Margin: never default to 0.0L for non-winning runs/trials (finish_pos > 1)
    margin_m = re.search(r"(?:,|\s)(\d+(?:\.\d+)?)L\b", rem_txt)
    margin_val: Optional[float] = round(float(margin_m.group(1)), 2) if margin_m else (0.0 if finish_pos == 1 else None)
    if margin_val == 0.0 and finish_pos > 1:
        margin_val = None

    sp_val = None if is_trial else parse_ra_starting_price(rem_txt)

    wt_m = re.search(r"\b(\d{2}(?:\.\d)?)kg\b", rem_txt, re.I)
    wt_raw = round(float(wt_m.group(1)), 1) if wt_m else None
    wt_val = wt_raw if (wt_raw is not None and wt_raw >= 40.0) else None

    bar_m = re.search(r"\b(?:Barrier|Bar|Br)\.?\s*(\d{1,2})\b", rem_txt, re.I)
    bar_val = int(bar_m.group(1)) if bar_m else None

    rh_entry: Dict[str, Any] = {
        "type": ("jumpout" if is_jumpout else "trial") if is_trial else "race",
        "date": run_iso,
        "track": venue_code,
    }
    if dist_val > 0:
        rh_entry["distance_m"] = dist_val
    if track_cond:
        rh_entry["track_condition"] = track_cond
    if not is_trial:
        if class_lbl:
            rh_entry["class_label"] = class_lbl
        if class_code:
            rh_entry["class_code"] = class_code
        if class_raw:
            rh_entry["class_raw"] = class_raw
        if age_restr:
            rh_entry["age_restriction"] = age_restr
        if sex_restr:
            rh_entry["sex_restriction"] = sex_restr
        if qualifiers:
            rh_entry["qualifiers"] = qualifiers
    if 0 < finish_pos < 99:
        rh_entry["finish_pos"] = finish_pos
    if starters > 0:
        rh_entry["field_size"] = starters
    if margin_val is not None:
        rh_entry["margin_l"] = margin_val
        if finish_pos > 1 and margin_val > 50.0:
            rh_entry["tailed_off"] = True
    if bar_val is not None and bar_val > 0:
        rh_entry["barrier"] = bar_val
    if wt_val is not None and wt_val > 0:
        rh_entry["weight_kg"] = wt_val
    if sp_val is not None and not is_trial:
        rh_entry["starting_price"] = sp_val

    row_details = _extract_ra_row_details(rem_txt, is_trial=is_trial)
    for dk, dv in row_details.items():
        if dv is not None and dv != "" and dk not in rh_entry:
            rh_entry[dk] = dv

    if is_trial:
        legacy: Dict[str, Any] = {
            "date": run_iso,
            "venue": venue_code,
            "position": finish_pos,
            "starters": starters,
            "distance": dist_val,
            "kind": trial_kind,
            "source": f"Racing Australia {trial_kind}",
        }
        if margin_val is not None:
            legacy["margin"] = margin_val
        if track_cond:
            legacy["track_condition"] = track_cond
    else:
        legacy = {
            "start_date": run_iso,
            "date": run_iso,
            "venue": venue_code,
            "position": finish_pos,
            "starters": starters,
            "distance": dist_val,
            "source": "Racing Australia Form",
        }
        if margin_val is not None:
            legacy["margin"] = margin_val
        if track_cond:
            legacy["track_condition"] = track_cond
        if class_lbl:
            legacy["class_label"] = class_lbl

    return is_trial, legacy, rh_entry


def parse_ra_horse_full_form_html(html_text: str, race_date_str: str, max_items: int = 10) -> List[Dict[str, Any]]:
    """Parse up to `max_items` pre-race `recent_history` rows from RA `HorseFullForm.aspx` (strict date < race_date)."""
    if not html_text:
        return []
    cutoff_dt = datetime.strptime(race_date_str[:10], "%Y-%m-%d").date()
    rows_html = re.findall(r"<tr[^>]*class=['\"](?:Odd|Even)Row['\"][^>]*>(.*?)</tr>", html_text, re.I | re.S)
    entries: List[Dict[str, Any]] = []
    seen = set()
    for row_html in rows_html:
        pos_td_m = re.search(r"<td[^>]*class=['\"]Pos['\"][^>]*>(.*?)</td>", row_html, re.I | re.S)
        rem_td_m = re.search(r"<td[^>]*class=['\"]remain['\"][^>]*>(.*?)</td>", row_html, re.I | re.S)
        if not pos_td_m or not rem_td_m:
            continue
        parsed = _parse_ra_start_row(pos_td_m.group(1), rem_td_m.group(1), cutoff_dt)
        if not parsed:
            continue
        _, _, rh = parsed
        key = (rh["type"], rh["date"], rh["track"], rh.get("finish_pos"))
        if key not in seen:
            seen.add(key)
            entries.append(rh)
    entries.sort(key=lambda x: x["date"], reverse=True)
    return entries[:max_items]


def parse_ra_form_html(html_text: str, race_date_str: str) -> Dict[str, Any]:
    """
    Parse Racing Australia FreeFields Form.aspx HTML into structured per-runner form records:
      - `by_race_and_name`: {(race_number, norm_name): runner_record}
      - `by_name`: {norm_name: runner_record}
      - `race_count`: number of races parsed
      - `runner_count`: total runner blocks parsed

    HARD ZERO-LOOKAHEAD GUARD:
      Every past run and inline T/J barrier trial/jumpout MUST have an explicit date
      strictly `< race_date_str`. Any row dated `>= race_date_str` is dropped.
    """
    if not html_text or "horse-form-table" not in html_text:
        return {"by_race_and_name": {}, "by_name": {}, "race_count": 0, "runner_count": 0}

    cutoff_dt = datetime.strptime(race_date_str[:10], "%Y-%m-%d").date()

    # Locate each Race N header anchor so every runner block maps cleanly to its exact race_number
    race_markers = list(
        re.finditer(r"<span[^>]*class=['\"]raceNum['\"][^>]*>\s*Race\s+(\d+)\s*</span>", html_text, re.I)
    )
    sections: List[Tuple[int, str]] = []
    if race_markers:
        for idx, m in enumerate(race_markers):
            rnum = int(m.group(1))
            start = m.end()
            end = race_markers[idx + 1].start() if idx + 1 < len(race_markers) else len(html_text)
            sections.append((rnum, html_text[start:end]))
    else:
        sections.append((0, html_text))

    by_race_and_name: Dict[Tuple[int, str], Dict[str, Any]] = {}
    by_name: Dict[str, Dict[str, Any]] = {}
    runner_count = 0
    missing_class_label_count = 0
    missing_class_label_samples: List[Dict[str, Any]] = []
    seen_missing_class_sigs = set()
    unmapped_track_codes_set = set()

    for rnum, sec_html in sections:
        # Split section by each horse-form-table opening tag (cannot match </table> directly because inner tables nest)
        chunks = re.split(r"<table[^>]*class=['\"]horse-form-table['\"][^>]*>", sec_html, flags=re.I)
        for chunk in chunks[1:]:
            num_m = re.search(r"<span[^>]*class=['\"]horse-number['\"][^>]*>\s*(\d+)\s*</span>", chunk, re.I)
            name_m = re.search(r"<span[^>]*class=['\"]horse-name['\"][^>]*>(.*?)</span>", chunk, re.I | re.S)
            if not name_m:
                continue
            raw_name = _strip_tags(name_m.group(1))
            norm_name = normalize_ra_horse_name(raw_name)
            if not norm_name:
                continue
            runner_num = int(num_m.group(1)) if num_m else 0

            hc_m = re.search(r"horsecode=([^&'\"\s]+)", chunk, re.I)
            horsecode = unquote(hc_m.group(1)) if hc_m else ""

            header_part = re.split(r"<table[^>]*class=['\"]horse-last-start['\"][^>]*>", chunk, maxsplit=1, flags=re.I)[0]
            form_stats = parse_ra_form_stats(header_part)

            rec_m = re.search(r"<b>\s*Record:\s*</b>\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", chunk, re.I)
            career_starts = int(rec_m.group(1)) if rec_m else None
            if career_starts is None and form_stats.get("career"):
                try:
                    career_starts = int(form_stats["career"].split(":", 1)[0])
                except (ValueError, IndexError):
                    pass

            past_runs: List[Dict[str, Any]] = []
            trial_runs: List[Dict[str, Any]] = []
            recent_history: List[Dict[str, Any]] = []

            last_start_m = re.search(
                r"<table[^>]*class=['\"]horse-last-start['\"][^>]*>(.*?)</table>", chunk, re.I | re.S
            )
            if last_start_m:
                rows_html = re.findall(r"<tr[^>]*class=['\"](?:Odd|Even)Row['\"][^>]*>(.*?)</tr>", last_start_m.group(1), re.I | re.S)
                for row_html in rows_html:
                    pos_td_m = re.search(r"<td[^>]*class=['\"]Pos['\"][^>]*>(.*?)</td>", row_html, re.I | re.S)
                    rem_td_m = re.search(r"<td[^>]*class=['\"]remain['\"][^>]*>(.*?)</td>", row_html, re.I | re.S)
                    if not pos_td_m or not rem_td_m:
                        continue
                    parsed_row = _parse_ra_start_row(pos_td_m.group(1), rem_td_m.group(1), cutoff_dt)
                    if not parsed_row:
                        continue
                    is_trial, legacy_rec, rh_rec = parsed_row
                    recent_history.append(rh_rec)
                    trk_code = str(rh_rec.get("track") or "").strip()
                    if trk_code and not is_known_track_code(trk_code):
                        unmapped_track_codes_set.add(trk_code)
                    if is_trial:
                        trial_runs.append(legacy_rec)
                    else:
                        past_runs.append(legacy_rec)
                        if not rh_rec.get("class_code"):
                            missing_class_label_count += 1
                            sig = (rh_rec.get("date"), rh_rec.get("track"), rh_rec.get("distance_m"), rh_rec.get("class_raw") or "")
                            if len(missing_class_label_samples) < 10 and sig not in seen_missing_class_sigs:
                                seen_missing_class_sigs.add(sig)
                                missing_class_label_samples.append(
                                    {
                                        "date": rh_rec.get("date"),
                                        "track": rh_rec.get("track"),
                                        "distance_m": rh_rec.get("distance_m"),
                                        "class_raw": rh_rec.get("class_raw") or "",
                                    }
                                )

            past_runs.sort(key=lambda x: x["date"], reverse=True)
            trial_runs.sort(key=lambda x: x["date"], reverse=True)
            recent_history.sort(key=lambda x: x["date"], reverse=True)
            recent_history = recent_history[:10]

            days_since_run: Optional[int] = None
            if past_runs:
                last_dt = datetime.strptime(past_runs[0]["date"], "%Y-%m-%d").date()
                delta = (cutoff_dt - last_dt).days
                if delta > 0:
                    days_since_run = delta

            days_since_trial: Optional[int] = None
            if trial_runs:
                last_t_dt = datetime.strptime(trial_runs[0]["date"], "%Y-%m-%d").date()
                t_delta = (cutoff_dt - last_t_dt).days
                if t_delta > 0:
                    days_since_trial = t_delta

            is_debutant = (career_starts == 0) if career_starts is not None else (len(past_runs) == 0)

            record = {
                "race_number": rnum,
                "runner_number": runner_num,
                "name": raw_name,
                "norm_name": norm_name,
                "horsecode": horsecode,
                **({"ra_horsecode": horsecode} if horsecode else {}),
                **({"form_stats": form_stats} if form_stats else {}),
                "career_starts": career_starts,
                "is_debutant": is_debutant,
                "past_runs": past_runs,
                "trial_runs": trial_runs,
                "recent_history": recent_history,
                "days_since_last_run": days_since_run,
                "days_since_last_trial": days_since_trial,
            }
            by_race_and_name[(rnum, norm_name)] = record
            by_name.setdefault(norm_name, record)
            runner_count += 1

    if missing_class_label_count > 0:
        logger.warning(
            "RA Form.aspx (%s): missing_class_label_count=%d (unclassified named races preserved via class_raw); samples=%s",
            race_date_str,
            missing_class_label_count,
            missing_class_label_samples[:5],
        )

    unmapped_track_codes = sorted(unmapped_track_codes_set)
    if unmapped_track_codes:
        logger.warning(
            "RA Form.aspx (%s): unmapped_track_codes=%d codes=%s",
            race_date_str,
            len(unmapped_track_codes),
            unmapped_track_codes[:25],
        )

    return {
        "by_race_and_name": by_race_and_name,
        "by_name": by_name,
        "race_count": len(sections) if race_markers else (1 if runner_count else 0),
        "runner_count": runner_count,
        "missing_class_label_count": missing_class_label_count,
        "missing_class_label_samples": missing_class_label_samples,
        "unmapped_track_codes": unmapped_track_codes,
    }


class RacingAustraliaFormSource:
    """
    Zero-cost nationwide Racing Australia FreeFields client (VIC, NSW, SA, QLD, WA, TAS, ACT, NT).
    - Resolves exact official meeting keys via `Calendar_Results.aspx` + `Calendar.aspx` (cached per state).
    - Fetches `Form.aspx?Key=...` (1 HTTP request per meeting) extracting dated past runs (`start_date < race_date`)
      and inline T/J barrier trials & jumpouts (`trial_date < race_date`) for all runners on the card.
    """

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http
        self._cal_lock = threading.Lock()
        self._calendar_cache: Dict[str, List[str]] = {}
        self._challenge_hit = False

    @property
    def challenge_hit(self) -> bool:
        return self._challenge_hit

    def get_state_calendar_keys(self, state: str, include_upcoming: bool = True) -> List[str]:
        st = (state or "").strip().upper()
        if not st:
            return []
        with self._cal_lock:
            if st in self._calendar_cache:
                return list(self._calendar_cache[st])

        keys: List[str] = []
        seen = set()
        pages = ("Calendar_Results.aspx", "Calendar.aspx") if include_upcoming else ("Calendar_Results.aspx",)
        for page in pages:
            url = f"{RA_FREEFIELDS_BASE}/{page}?State={quote(st)}"
            try:
                html_text = self.http.get_text(url, headers=RA_BROWSER_HEADERS, allow_404=True)
                if html_text:
                    for k in parse_ra_calendar_keys(html_text):
                        if k not in seen:
                            seen.add(k)
                            keys.append(k)
            except Exception as exc:
                logger.warning("Racing Australia %s?State=%s failed: %s", page, st, exc)

        with self._cal_lock:
            self._calendar_cache[st] = keys
        return list(keys)

    def resolve_meeting_key(
        self,
        date_str: str,
        state: str,
        meeting_name: str,
        aliases: Optional[List[str]] = None,
    ) -> Optional[str]:
        cal_keys = self.get_state_calendar_keys(state)
        matched = match_ra_meeting_key(cal_keys, date_str, state, meeting_name, aliases=aliases)
        if matched:
            return matched
        # Fallback direct key if meeting is slightly outside the rolling calendar window
        ff_date = _format_ra_date(date_str)
        st_up = (state or "").strip().upper()
        return f"{ff_date},{st_up},{meeting_name.strip()}"

    def fetch_meeting_form(
        self,
        date_str: str,
        state: str,
        meeting_name: str,
        aliases: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Fetch and parse Racing Australia Form.aspx for an entire meeting (1 HTTP request)."""
        st_up = (state or "").strip().upper()
        cal_keys = self.get_state_calendar_keys(st_up)
        primary_key = match_ra_meeting_key(cal_keys, date_str, st_up, meeting_name, aliases=aliases)

        ff_date = _format_ra_date(date_str)
        candidate_keys: List[str] = []
        if primary_key:
            candidate_keys.append(primary_key)
        for cand_name in [meeting_name] + list(aliases or []):
            c = (cand_name or "").strip()
            if not c:
                continue
            candidate_keys.append(f"{ff_date},{st_up},{c}")
            for exp in _VENUE_ALIAS_MAP.get(c.lower(), []):
                candidate_keys.append(f"{ff_date},{st_up},{exp.title()}")
        unique_keys = list(dict.fromkeys(candidate_keys))

        if self._challenge_hit:
            return {"by_race_and_name": {}, "by_name": {}, "race_count": 0, "runner_count": 0, "key": primary_key, "http_ok": False, "challenge_blocked": True}

        for key in unique_keys:
            url = f"{RA_FREEFIELDS_BASE}/Form.aspx?Key={quote(key, safe=',')}"
            max_tries = 2 if key == primary_key else 1
            for attempt in range(max_tries):
                if self._challenge_hit:
                    break
                try:
                    html_text = self.http.get_text(url, headers=RA_BROWSER_HEADERS, allow_404=True)
                    if html_text and _ANTI_BOT_CHALLENGE_RE.search(html_text[:4000]):
                        self._challenge_hit = True
                        logger.warning(
                            "Racing Australia Form.aspx [%s] returned an anti-bot challenge; aborting further RA requests immediately.",
                            key,
                        )
                        return {"by_race_and_name": {}, "by_name": {}, "race_count": 0, "runner_count": 0, "key": primary_key, "http_ok": False, "challenge_blocked": True}
                    if html_text and "horse-form-table" in html_text:
                        parsed = parse_ra_form_html(html_text, race_date_str=date_str)
                        if parsed["runner_count"] > 0:
                            logger.info(
                                "Racing Australia Form.aspx [%s]: parsed %d runner(s) across %d race(s).",
                                key,
                                parsed["runner_count"],
                                parsed["race_count"],
                            )
                            return {**parsed, "key": key, "http_ok": True}
                    snippet = _strip_tags((html_text or "")[:400])[:120]
                    logger.warning(
                        "Racing Australia Form.aspx [%s] attempt %d/%d returned no horse-form-table (len=%d, snippet=%r)",
                        key,
                        attempt + 1,
                        max_tries,
                        len(html_text or ""),
                        snippet,
                    )
                    if attempt + 1 < max_tries:
                        time.sleep(8.0)
                except Exception as exc:
                    logger.warning(
                        "Racing Australia Form.aspx failed for %s (attempt %d/%d): %s",
                        key,
                        attempt + 1,
                        max_tries,
                        exc,
                    )
                    if attempt + 1 < max_tries:
                        time.sleep(8.0)
            if key == primary_key:
                break

        return {"by_race_and_name": {}, "by_name": {}, "race_count": 0, "runner_count": 0, "key": primary_key, "http_ok": False}

    def fetch_horse_full_form(self, horsecode: str, race_date_str: str, max_items: int = 10) -> List[Dict[str, Any]]:
        """Fetch up to `max_items` pre-race `recent_history` rows via RA `HorseFullForm.aspx` (respects challenge abort)."""
        if not horsecode or self._challenge_hit:
            return []
        url = f"{RA_FREEFIELDS_BASE}/HorseFullForm.aspx?horsecode={quote(horsecode)}"
        try:
            html_text = self.http.get_text(url, headers=RA_BROWSER_HEADERS, allow_404=True)
            if html_text and _ANTI_BOT_CHALLENGE_RE.search(html_text[:4000]):
                self._challenge_hit = True
                logger.warning("RA HorseFullForm.aspx returned anti-bot challenge; aborting further RA requests.")
                return []
            return parse_ra_horse_full_form_html(html_text or "", race_date_str=race_date_str, max_items=max_items)
        except Exception as exc:
            logger.debug("RA HorseFullForm.aspx failed for %s: %s", horsecode, exc)
            return []
