"""
Canonical AU + International track-code resolver powered by `pipeline/config/track_codes.json`.

Design guarantees:
- Single JSON source of truth synced with `web/src/lib/trackCodes.json` (parity tested in CI).
- Collision-safe: AU codes ALWAYS win when no explicit overseas country is supplied (e.g. `ASCT` -> Ascot WA,
  `KEMP` -> Kempsey, `BORD` -> Bordertown, `WANG` -> Wangaratta), while explicit overseas suffixes or
  `country` arguments (e.g. `resolve_track_name("KEMP", "GB")` or `resolve_track_name("BORD (FR)")`)
  resolve to the exact overseas track.
- Prose expansion (`expand_track_codes_in_prose`) ONLY expands unambiguous uppercase RISA/track codes
  (never 1–2 letter codes or common English words).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "track_codes.json"

with _CONFIG_PATH.open("r", encoding="utf-8") as _fh:
    _RAW_DATA = json.load(_fh)

AU_TRACK_CODES: Dict[str, str] = {
    str(k).upper().strip(): str(v).strip() for k, v in (_RAW_DATA.get("au") or {}).items()
}
INTL_TRACK_CODES: Dict[str, Dict[str, str]] = {
    str(cc).upper().strip(): {
        str(k).upper().strip(): str(v).strip() for k, v in (cmap or {}).items()
    }
    for cc, cmap in (_RAW_DATA.get("intl") or {}).items()
}
INTL_COUNTRY_ALIASES: Dict[str, str] = {
    str(k).upper().strip(): str(v).upper().strip()
    for k, v in (_RAW_DATA.get("intl_country_aliases") or {}).items()
}

# Precompute unambiguous international fallback codes (len >= 3, not in AU, unique name across intl countries)
_intl_candidates: Dict[str, Set[str]] = {}
for _cc, _cmap in INTL_TRACK_CODES.items():
    for _code, _name in _cmap.items():
        if len(_code) < 3 or _code in AU_TRACK_CODES:
            continue
        _intl_candidates.setdefault(_code, set()).add(_name)

UNAMBIGUOUS_INTL_CODES: Dict[str, str] = {
    code: next(iter(names))
    for code, names in _intl_candidates.items()
    if len(names) == 1
}

# Known full venue names (lowercase) so is_known_track_code never flags already-expanded names like "Flemington"
_KNOWN_VENUE_NAMES_LOWER: Set[str] = {
    v.lower() for v in AU_TRACK_CODES.values()
} | {
    v.lower() for cmap in INTL_TRACK_CODES.values() for v in cmap.values()
}

# Common English/non-track uppercase words that must NEVER be blindly expanded standalone in prose
_PROSE_STANDALONE_STOPWORDS: Set[str] = {
    "ACT", "ALEX", "ARM", "ASC", "BALL", "BATH", "BOMB", "CAMP", "CHAR", "COR", "CORK", "DEN", "DING",
    "DON", "DOWN", "ESK", "FAIR", "FONT", "GOOD", "GREY", "HAY", "HOB", "HOME",
    "JEB", "KENT", "KILL", "KING", "LIME", "LIST", "LONG", "LOCK", "MOE", "NAN",
    "PAU", "PENS", "ROMA", "SALE", "SCOT", "STAN", "TARA", "TAR", "TAT",
    "TER", "TOC", "TOWN", "TURF", "WELL", "WIND", "WOD", "WOOD", "WOOL", "YEA",
    "YORK", "MACK", "MILS", "MORT", "AVON", "COMP", "SA", "ST", "HV", "OI", "MV",
}

# Prose expansion map: unambiguous 4+ char AU/intl codes + safe 3-char RISA codes (case-sensitive ALL-CAPS)
_PROSE_CODE_MAP: Dict[str, str] = {}
for _k, _v in AU_TRACK_CODES.items():
    if _k in _PROSE_STANDALONE_STOPWORDS:
        continue
    if len(_k) >= 4 or (len(_k) == 3 and " " not in _k and _k not in _PROSE_STANDALONE_STOPWORDS):
        _PROSE_CODE_MAP[_k] = _v
for _k, _v in UNAMBIGUOUS_INTL_CODES.items():
    if _k in _PROSE_STANDALONE_STOPWORDS or _k in _PROSE_CODE_MAP:
        continue
    if len(_k) >= 4:
        _PROSE_CODE_MAP[_k] = _v

_PROSE_CODE_ALT = "|".join(
    re.escape(k) for k in sorted(_PROSE_CODE_MAP.keys(), key=len, reverse=True)
)
_PROSE_CODE_RE = re.compile(rf"(?<![A-Za-z0-9])({_PROSE_CODE_ALT})(?![A-Za-z0-9])")

_COUNTRY_SUFFIX_RE = re.compile(r"^(.*?)\s*\(\s*([A-Za-z]{2,3})\s*\)\s*$")


def _normalize_country(country: Optional[str]) -> Optional[str]:
    if not country:
        return None
    cc = str(country).strip().upper()
    if not cc:
        return None
    if cc in ("AU", "AUS"):
        return "AU"
    return INTL_COUNTRY_ALIASES.get(cc, cc)


def _split_code_and_country(raw_code: str, country: Optional[str]) -> Tuple[str, Optional[str]]:
    cleaned = re.sub(r"\s+", " ", (raw_code or "").strip())
    norm_cc = _normalize_country(country)
    m = _COUNTRY_SUFFIX_RE.match(cleaned)
    if m:
        base = m.group(1).strip()
        parsed_cc = _normalize_country(m.group(2))
        return base, norm_cc or parsed_cc
    return cleaned, norm_cc


def resolve_track_name(code: Optional[str], country: Optional[str] = None) -> str:
    """
    Resolve a Racing Australia / international track code to a readable venue name.

    - Explicit non-AU `country` (argument or suffix like `"KEMP (GB)"`) checks `intl[country]` first.
    - Otherwise AU codes take strict precedence so overseas venues never overwrite AU codes.
    - Unrecognised codes pass through cleanly as stripped input.
    """
    raw = (code or "").strip()
    if not raw:
        return ""
    base, norm_cc = _split_code_and_country(raw, country)
    key = base.upper()

    if norm_cc and norm_cc != "AU":
        intl_map = INTL_TRACK_CODES.get(norm_cc)
        if intl_map and key in intl_map:
            return intl_map[key]
        return base or raw

    if key in AU_TRACK_CODES:
        return AU_TRACK_CODES[key]

    if key in UNAMBIGUOUS_INTL_CODES:
        return UNAMBIGUOUS_INTL_CODES[key]

    return raw


def is_known_track_code(code: Optional[str], country: Optional[str] = None) -> bool:
    """Return True if `code` resolves via the canonical AU/intl map or is already a known full venue name."""
    raw = (code or "").strip()
    if not raw:
        return True
    base, norm_cc = _split_code_and_country(raw, country)
    key = base.upper()
    if base.lower() in _KNOWN_VENUE_NAMES_LOWER or raw.lower() in _KNOWN_VENUE_NAMES_LOWER:
        return True
    if norm_cc and norm_cc != "AU":
        return key in (INTL_TRACK_CODES.get(norm_cc) or {})
    if key in AU_TRACK_CODES:
        return True
    if key in UNAMBIGUOUS_INTL_CODES:
        return True
    # Already-multi-word readable venue names (e.g., "Rosehill Gardens", "Royal Randwick", "Murray Bridge GH")
    if " " in base and any(ch.islower() for ch in base):
        return True
    return False


def expand_track_codes_in_prose(text: Optional[str]) -> str:
    """Replace unambiguous standalone ALL-CAPS RISA/international track codes in prose."""
    if not text:
        return ""
    return _PROSE_CODE_RE.sub(lambda m: _PROSE_CODE_MAP.get(m.group(1), m.group(1)), text)
