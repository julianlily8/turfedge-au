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


class BetfairBspSource:
    """Downloads official zero-key Betfair daily Australian Win & Place BSP CSV promo files."""

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http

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

        lookup: Dict[str, Dict[str, Any]] = {}
        bf_headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/csv,text/plain,*/*",
        }

        win_files_loaded: List[str] = []
        for cand_dt in candidate_dates:
            ddmmyyyy = cand_dt.strftime("%d%m%Y")
            win_url = f"{BETFAIR_BSP_BASE}/dwbfpricesauswin{ddmmyyyy}.csv"
            try:
                text = self.http.get_text(win_url, headers=bf_headers, allow_404=True)
            except Exception as exc:
                logger.warning("Betfair Win BSP CSV skipped for %s (%s): %s", date_str, win_url, exc)
                continue
            if not text or "<html" in text[:400].lower():
                continue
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

        if lookup:
            logger.info("Loaded %d Betfair Win BSP records for %s (files: %s)", len(lookup), date_str, ", ".join(win_files_loaded))
        else:
            logger.info("Betfair Win BSP CSV not yet published/accessible for %s", date_str)

        place_hits = 0
        for cand_dt in candidate_dates:
            ddmmyyyy = cand_dt.strftime("%d%m%Y")
            place_url = f"{BETFAIR_BSP_BASE}/dwbfpricesausplace{ddmmyyyy}.csv"
            try:
                place_csv = self.http.get_text(place_url, headers=bf_headers, allow_404=True)
            except Exception as exc:
                logger.warning("Betfair Place BSP CSV skipped for %s (%s): %s", date_str, place_url, exc)
                continue
            if not place_csv or "<html" in place_csv[:400].lower():
                continue
            for row in csv.DictReader(io.StringIO(place_csv)):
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
        if place_hits:
            logger.info("Loaded %d Betfair Place BSP records for %s", place_hits, date_str)

        return lookup
