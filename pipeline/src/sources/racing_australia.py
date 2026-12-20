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

            rec_m = re.search(r"<b>\s*Record:\s*</b>\s*(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", chunk, re.I)
            career_starts = int(rec_m.group(1)) if rec_m else None

            past_runs: List[Dict[str, Any]] = []
            trial_runs: List[Dict[str, Any]] = []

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

                    pos_raw_html = pos_td_m.group(1)
                    pos_txt = _strip_tags(pos_raw_html).replace("\xa0", " ")
                    rem_txt = _strip_tags(rem_td_m.group(1)).replace("\xa0", " ")

                    # Extract date (DDMonYY) and venue code from remain text (e.g. 'BDGO 13May26', 'K GR 03Nov26')
                    dv_m = re.search(r"^([A-Z0-9][A-Z0-9\s]{1,12}?)\s+(\d{1,2}[A-Z][a-z]{2}\d{2})\b", rem_txt)
                    if not dv_m:
                        continue
                    venue_code = re.sub(r"\s+", " ", dv_m.group(1)).strip()
                    run_iso = _parse_ddmonyy_iso(dv_m.group(2))
                    if not run_iso:
                        continue

                    # STRICT ZERO-LOOKAHEAD GUARD: drop any run/trial dated >= race_date_str
                    try:
                        run_dt = datetime.strptime(run_iso, "%Y-%m-%d").date()
                    except ValueError:
                        continue
                    if run_dt >= cutoff_dt:
                        continue

                    # Determine whether row is a Barrier Trial ('T') or JumpOut ('J') vs official Race Start
                    rem_low = rem_txt.lower()
                    is_trial = bool(
                        re.search(r"(?:^|\b)[TJ]\s*\d+\s+of\s+\d+", pos_txt)
                        or re.search(r"<font[^>]*>\s*[TJ]\s*</font>", pos_raw_html, re.I)
                        or "-bt" in rem_low
                        or "barrier trial" in rem_low
                        or "jump out" in rem_low
                        or "jumpout" in rem_low
                    )
                    trial_kind = "JumpOut" if ("jump out" in rem_low or "jumpout" in rem_low or re.search(r">J<", pos_raw_html)) else "Barrier Trial"

                    pof_m = re.search(r"(\d+)\s+of\s+(\d+)", pos_txt, re.I)
                    finish_pos = int(pof_m.group(1)) if pof_m else 99
                    starters = int(pof_m.group(2)) if pof_m else 0

                    dist_m = re.search(r"\b(\d{3,4})m\b", rem_txt)
                    dist_val = int(dist_m.group(1)) if dist_m else 0

                    margin_m = re.search(r",\s*(\d+(?:\.\d+)?)L\b", rem_txt)
                    margin_val = float(margin_m.group(1)) if margin_m else 0.0

                    if is_trial:
                        trial_runs.append(
                            {
                                "date": run_iso,
                                "venue": venue_code,
                                "position": finish_pos,
                                "starters": starters,
                                "distance": dist_val,
                                "margin": round(margin_val, 2),
                                "kind": trial_kind,
                                "source": f"Racing Australia {trial_kind}",
                            }
                        )
                    else:
                        past_runs.append(
                            {
                                "start_date": run_iso,
                                "date": run_iso,
                                "venue": venue_code,
                                "position": finish_pos,
                                "starters": starters,
                                "distance": dist_val,
                                "margin": round(margin_val, 2),
                                "source": "Racing Australia Form",
                            }
                        )

            past_runs.sort(key=lambda x: x["date"], reverse=True)
            trial_runs.sort(key=lambda x: x["date"], reverse=True)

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
                "career_starts": career_starts,
                "is_debutant": is_debutant,
                "past_runs": past_runs,
                "trial_runs": trial_runs,
                "days_since_last_run": days_since_run,
                "days_since_last_trial": days_since_trial,
            }
            by_race_and_name[(rnum, norm_name)] = record
            by_name.setdefault(norm_name, record)
            runner_count += 1

    return {
        "by_race_and_name": by_race_and_name,
        "by_name": by_name,
        "race_count": len(sections) if race_markers else (1 if runner_count else 0),
        "runner_count": runner_count,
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
