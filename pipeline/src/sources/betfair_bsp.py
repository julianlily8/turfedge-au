from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from pipeline.src.http_client import PoliteHttpClient

logger = logging.getLogger(__name__)

BETFAIR_BSP_BASE = "https://promo.betfair.com/betfairsp/prices"


def normalize_horse_name(name: str) -> str:
    """Normalize runner names across Ladbrokes and Betfair (strip country tags, runner numbers, punctuation)."""
    s = (name or "").lower().strip()
    s = re.sub(r"^\d+\.\s*", "", s)  # strip leading "5. "
    s = re.sub(r"\([a-z]{2,3}\)", "", s)  # strip "(nz)", "(gb)", etc.
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


_CDN_CHALLENGE_MARKERS = (
    "<html",
    "<!doctype html",
    "cloudflare",
    "cf-ray",
    "attention required",
    "just a moment",
    "access denied",
)


_CDN_403_STATUS_RE = re.compile(
    r"(?:\bhttp[^\s]*\s+403\b|\bstatus[^0-9]*403\b|\b403\s+client\s+error\b|\b403\s+forbidden\b)",
    re.IGNORECASE,
)


def _is_cdn_block_exception(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    if getattr(resp, "status_code", None) == 403:
        return True
    msg = str(exc).lower()
    return bool(_CDN_403_STATUS_RE.search(msg)) or "forbidden" in msg or "cloudflare" in msg or "access denied" in msg


def _is_cdn_challenge_html(text: Optional[str]) -> bool:
    if not text:
        return False
    first_line = text.lstrip("\ufeff \t\r\n").split("\n", 1)[0].lower()
    if "selection_name" in first_line and "bsp" in first_line:
        return False
    head = text[:800].lower()
    return any(marker in head for marker in _CDN_CHALLENGE_MARKERS)


class BetfairBspSource:
    """Downloads official zero-key Betfair daily Australian Win & Place BSP CSV promo files."""

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http
        self.cdn_blocked: bool = False
        self.cdn_block_reason: Optional[str] = None
        self.skipped_after_403: int = 0
        self.requests_made: int = 0
        self._block_logged: bool = False

    def telemetry_summary(self) -> Dict[str, Any]:
        return {
            "bsp_cdn_blocked": self.cdn_blocked,
            "bsp_skipped_after_403": self.skipped_after_403,
            "bsp_requests_made": self.requests_made,
            "bsp_block_reason": self.cdn_block_reason,
        }

    def _mark_cdn_blocked(self, date_str: str, url: str, reason: str, remaining_files: int) -> None:
        self.cdn_blocked = True
        if not self.cdn_block_reason:
            self.cdn_block_reason = reason
        if remaining_files > 0:
            self.skipped_after_403 += remaining_files
        if not self._block_logged:
            self._block_logged = True
            logger.info(
                "Betfair BSP CSV endpoint returned CDN 403/challenge for %s (%s): %s — "
                "short-circuiting remaining Betfair BSP fetches for this run (bsp_cdn_blocked=true).",
                date_str,
                url,
                reason,
            )

    @staticmethod
    def _expected_menu_date_tokens(dt: datetime) -> List[str]:
        """Return day/month tokens that appear in Betfair menu_hint (e.g. '25th Nov')."""
        day = dt.day
        suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
        mon = dt.strftime("%b")
        return [f"{day}{suffix} {mon}".lower(), f"{day} {mon}".lower()]

    @staticmethod
    def _row_matches_au_date(row: Dict[str, Any], target_dt: datetime, expected_tokens: List[str]) -> bool:
        """
        Return True when a Betfair CSV row belongs to `target_dt` in AU local date:
        checks `menu_hint` date token first (e.g. '12th Dec'), falling back to `event_dt` converted to Australia/Sydney.
        """
        hint = (row.get("menu_hint") or "").lower()
        if hint:
            if any(tok in hint for tok in expected_tokens):
                return True
            # If menu_hint carries another explicit day+month token (e.g. '13th Dec'), reject cleanly
            if re.search(r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b", hint):
                return False
        ev_dt_raw = (row.get("event_dt") or "").strip()
        if ev_dt_raw:
            from zoneinfo import ZoneInfo
            for fmt in ("%d-%m-%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M"):
                try:
                    dt_utc = datetime.strptime(ev_dt_raw[:19], fmt)
                    # Betfair event_dt is UTC -> convert to AU/Sydney local date
                    from datetime import timezone
                    dt_syd = dt_utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Australia/Sydney"))
                    return dt_syd.date() == target_dt.date()
                except ValueError:
                    continue
        return True

    def fetch_daily_bsp(self, date_str: str) -> Dict[str, Dict[str, Any]]:
        """
        Return lookup map keyed by normalized horse name -> {win_bsp, place_bsp, win_lose, ppwap, menu_hint}.
        Fetches and UNIONS both `DDMMYYYY` and `DDMMYYYY + 1 day` Betfair AU CSVs, filtering rows strictly
        by parsed AU race date (`menu_hint` / `event_dt`) so UTC-midnight splits (e.g. Gawler/WA twilight cards)
        are never missed. Tolerates Cloudflare 403 and unpublished 404 cleanly.
        """
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        expected_tokens = self._expected_menu_date_tokens(dt)
        candidate_dates = [dt, dt + timedelta(days=1)]
        planned_files = [("win", d) for d in candidate_dates] + [("place", d) for d in candidate_dates]

        if self.cdn_blocked:
            self.skipped_after_403 += len(planned_files)
            return {}

        lookup: Dict[str, Dict[str, Any]] = {}
        bf_headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/csv,text/plain,*/*",
        }

        win_files_loaded: List[str] = []
        place_hits = 0

        for idx, (kind, cand_dt) in enumerate(planned_files):
            remaining = len(planned_files) - idx - 1
            if self.cdn_blocked:
                self.skipped_after_403 += 1
                continue

            ddmmyyyy = cand_dt.strftime("%d%m%Y")
            url = f"{BETFAIR_BSP_BASE}/dwbfpricesaus{kind}{ddmmyyyy}.csv"
            self.requests_made += 1
            try:
                text = self.http.get_text(url, headers=bf_headers, allow_404=True)
            except Exception as exc:
                if _is_cdn_block_exception(exc):
                    self._mark_cdn_blocked(date_str, url, str(exc), remaining_files=remaining)
                    break
                logger.warning(
                    "Betfair %s BSP CSV skipped for %s (%s): %s",
                    kind.title(),
                    date_str,
                    url,
                    exc,
                )
                continue

            if not text:
                continue
            if _is_cdn_challenge_html(text):
                self._mark_cdn_blocked(date_str, url, "CDN HTML challenge response", remaining_files=remaining)
                break

            if kind == "win":
                file_hits = 0
                for row in csv.DictReader(io.StringIO(text)):
                    if not self._row_matches_au_date(row, dt, expected_tokens):
                        continue
                    sel_name = normalize_horse_name(row.get("selection_name") or "")
                    if not sel_name:
                        continue
                    try:
                        bsp = float(row.get("bsp") or 0)
                    except ValueError:
                        bsp = 0.0
                    if bsp <= 0:
                        continue
                    lookup[sel_name] = {
                        "selection_name": row.get("selection_name") or "",
                        "menu_hint": row.get("menu_hint") or "",
                        "event_name": row.get("event_name") or "",
                        "event_dt": row.get("event_dt") or "",
                        "win_bsp": round(bsp, 2),
                        "win_lose": int(row.get("win_lose") or 0),
                        "ppwap": round(float(row.get("ppwap") or 0), 2) if row.get("ppwap") else None,
                        "place_bsp": None,
                    }
                    file_hits += 1
                if file_hits > 0:
                    win_files_loaded.append(f"{ddmmyyyy}({file_hits})")
            else:
                for row in csv.DictReader(io.StringIO(text)):
                    if not self._row_matches_au_date(row, dt, expected_tokens):
                        continue
                    sel_name = normalize_horse_name(row.get("selection_name") or "")
                    if not sel_name:
                        continue
                    try:
                        pbsp = float(row.get("bsp") or 0)
                    except ValueError:
                        pbsp = 0.0
                    if pbsp <= 0:
                        continue
                    if sel_name in lookup:
                        lookup[sel_name]["place_bsp"] = round(pbsp, 2)
                    else:
                        lookup[sel_name] = {
                            "selection_name": row.get("selection_name") or "",
                            "menu_hint": row.get("menu_hint") or "",
                            "event_name": row.get("event_name") or "",
                            "event_dt": row.get("event_dt") or "",
                            "win_bsp": None,
                            "win_lose": 0,
                            "ppwap": None,
                            "place_bsp": round(pbsp, 2),
                        }
                    place_hits += 1

        if not self.cdn_blocked:
            if lookup:
                logger.info("Loaded %d Betfair Win BSP records for %s (files: %s)", len(lookup), date_str, ", ".join(win_files_loaded))
            else:
                logger.info("Betfair Win BSP CSV not yet published/accessible for %s", date_str)
            if place_hits:
                logger.info("Loaded %d Betfair Place BSP records for %s", place_hits, date_str)

        return lookup
