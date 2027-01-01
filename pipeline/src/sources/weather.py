from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pipeline.src.http_client import PoliteHttpClient

logger = logging.getLogger(__name__)

SYDNEY_TZ = ZoneInfo("Australia/Sydney")

STATE_TIMEZONES: Dict[str, str] = {
    "NSW": "Australia/Sydney",
    "ACT": "Australia/Sydney",
    "VIC": "Australia/Melbourne",
    "TAS": "Australia/Hobart",
    "QLD": "Australia/Brisbane",
    "SA": "Australia/Adelaide",
    "WA": "Australia/Perth",
    "NT": "Australia/Darwin",
}


def resolve_venue_timezone(
    state: Optional[str] = None,
    track_meta: Optional[Dict[str, Any]] = None,
) -> str:
    """Resolve IANA timezone for an AU racing venue from state or track metadata."""
    meta = track_meta or {}
    explicit_tz = str(meta.get("timezone") or "").strip()
    if explicit_tz:
        try:
            ZoneInfo(explicit_tz)
            return explicit_tz
        except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
            logger.debug("Invalid explicit venue timezone %r; falling back to state lookup: %s", explicit_tz, exc)
    st = str(state or meta.get("state") or "").strip().upper()
    return STATE_TIMEZONES.get(st, "Australia/Sydney")


def compute_median_local_jump_hour(
    race_start_times: Optional[List[str]],
    tz_name: str,
    default_hour: int = 14,
) -> int:
    """Compute rounded median local jump hour (0..23) across a meeting's race start timestamps."""
    if not race_start_times:
        return default_hour
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        tz = SYDNEY_TZ
    local_hours: List[float] = []
    for raw in race_start_times:
        if not raw or not isinstance(raw, str):
            continue
        s = raw.strip()
        if s.endswith(" UTC"):
            s = s[:-4].strip().replace(" ", "T").replace(" +0000", "Z")
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            loc = dt.astimezone(tz)
            local_hours.append(loc.hour + loc.minute / 60.0)
        except ValueError:
            continue
    if not local_hours:
        return default_hour
    local_hours.sort()
    mid = len(local_hours) // 2
    med = local_hours[mid] if len(local_hours) % 2 == 1 else (local_hours[mid - 1] + local_hours[mid]) / 2.0
    return max(0, min(23, int(round(med))))

COMPASS_TO_DEG = {
    "N": 0, "NNE": 22.5, "NE": 45, "ENE": 67.5,
    "E": 90, "ESE": 112.5, "SE": 135, "SSE": 157.5,
    "S": 180, "SSW": 202.5, "SW": 225, "WSW": 247.5,
    "W": 270, "WNW": 292.5, "NW": 315, "NNW": 337.5,
}


def deg_to_compass(deg: float) -> str:
    dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    idx = int(((deg % 360) / 22.5) + 0.5) % 16
    return dirs[idx]


def has_valid_weather_wind(weather: Optional[Dict[str, Any]]) -> bool:
    """
    Return True iff `weather` contains a real numeric wind observation from a valid provider
    (including calm winds like 0-9 km/h that score a valid neutral 5.0), and False for genuine
    fetch failures ('Unavailable' / 'No data available' / missing wind_speed_kmh).
    """
    if not isinstance(weather, dict) or not weather:
        return False
    source = str(weather.get("source") or "").strip().lower()
    if not source or source == "unavailable":
        return False
    effect = str(weather.get("effect") or "").strip().lower()
    if effect in ("no data available", "unavailable"):
        return False
    raw_ws = weather.get("wind_kph") if weather.get("wind_kph") is not None else weather.get("wind_speed_kmh")
    if raw_ws is None:
        return False
    try:
        val = float(raw_ws)
        return not math.isnan(val) and val >= 0.0
    except (TypeError, ValueError):
        return False


def compute_wind_straight_impact(
    wind_from_deg: float,
    wind_speed_kmh: float,
    home_straight_bearing: float,
) -> Dict[str, Any]:
    """
    Compute headwind / tailwind / crosswind component along the track's home straight.
    wind_from_deg is meteorological direction the wind blows FROM (e.g. 180 = Southerly blowing toward N).
    home_straight_bearing is the compass direction runners travel toward the finish post.
    """
    # Wind blows TOWARD (wind_from_deg + 180) % 360.
    # If wind blows FROM the same bearing runners travel toward, it is a direct HEADWIND.
    diff_rad = math.radians(wind_from_deg - home_straight_bearing)
    headwind_component = wind_speed_kmh * math.cos(diff_rad)  # >0 = headwind, <0 = tailwind
    crosswind_component = abs(wind_speed_kmh * math.sin(diff_rad))

    if wind_speed_kmh < 10:
        effect = "Calm"
        pace_bias = "Neutral"
    elif headwind_component >= 12:
        effect = "Strong Headwind"
        pace_bias = "Favours off-pace sitters & cover; punishes exposed leaders"
    elif headwind_component >= 6:
        effect = "Moderate Headwind"
        pace_bias = "Slight edge to horses with cover over exposed leaders"
    elif headwind_component <= -12:
        effect = "Strong Tailwind"
        pace_bias = "Favours leaders & on-pace runners carrying momentum"
    elif headwind_component <= -6:
        effect = "Moderate Tailwind"
        pace_bias = "Mild advantage to on-pace runners"
    elif crosswind_component >= 14:
        effect = "Strong Crosswind"
        pace_bias = "Favours runners with shelter on the protected rail"
    else:
        effect = "Light Breeze"
        pace_bias = "Minimal wind bias"

    speed_rounded = round(wind_speed_kmh, 1)
    return {
        "wind_speed_kmh": speed_rounded,
        "wind_kph": speed_rounded,
        "wind_from_deg": round(wind_from_deg % 360, 1),
        "wind_compass": deg_to_compass(wind_from_deg),
        "home_straight_bearing": home_straight_bearing,
        "headwind_kmh": round(headwind_component, 1),
        "crosswind_kmh": round(crosswind_component, 1),
        "effect": effect,
        "pace_bias": pace_bias,
    }


def _safe_float_or_none(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _extract_open_meteo_slot(
    hourly: Dict[str, Any],
    bearing: float,
    source_label: str,
    target_date: Optional[str] = None,
    preferred_hour: int = 14,
) -> Optional[Dict[str, Any]]:
    """
    Safely extract an afternoon racing-window weather slot from an Open-Meteo `hourly` payload.
    Returns None (never crashes on NoneType or fabricates wind) if no valid wind observation exists.
    """
    if not isinstance(hourly, dict) or not hourly:
        return None
    times: List[str] = hourly.get("time") or []
    temps: List[Any] = hourly.get("temperature_2m") or []
    precs: List[Any] = hourly.get("precipitation") or []
    probs: List[Any] = hourly.get("precipitation_probability") or []
    speeds: List[Any] = hourly.get("wind_speed_10m") or []
    dirs: List[Any] = hourly.get("wind_direction_10m") or []
    gusts: List[Any] = hourly.get("wind_gusts_10m") or []

    n = min(len(speeds), len(dirs))
    if n == 0:
        return None

    # Restrict candidate indices to target_date when provided and `time` strings are present
    day_indices: List[int] = []
    if target_date and times:
        prefix = str(target_date).strip()[:10]
        day_indices = [i for i, t in enumerate(times[:n]) if isinstance(t, str) and t.startswith(prefix)]
    if not day_indices:
        day_indices = list(range(n))

    # Order indices closest to preferred_hour (14:00 local racing afternoon)
    def _hour_of(i: int) -> int:
        if i < len(times) and isinstance(times[i], str) and "T" in times[i]:
            try:
                return int(times[i].split("T", 1)[1][:2])
            except (TypeError, ValueError):
                pass
        return i % 24

    ordered = sorted(day_indices, key=lambda i: (abs(_hour_of(i) - preferred_hour), i))
    chosen_idx: Optional[int] = None
    speed_val: Optional[float] = None
    dir_val: Optional[float] = None
    for idx in ordered:
        sp = _safe_float_or_none(speeds[idx])
        wd = _safe_float_or_none(dirs[idx])
        if sp is not None and wd is not None:
            chosen_idx = idx
            speed_val = sp
            dir_val = wd
            break

    if chosen_idx is None or speed_val is None or dir_val is None:
        return None

    # Temperature: use chosen slot or nearest non-null temperature on that day
    temp_val = _safe_float_or_none(temps[chosen_idx]) if chosen_idx < len(temps) else None
    if temp_val is None:
        for idx in ordered:
            if idx < len(temps):
                tv = _safe_float_or_none(temps[idx])
                if tv is not None:
                    temp_val = tv
                    break
    temp_round = round(temp_val, 1) if temp_val is not None else None

    # Racing-window (08:00..18:00) precipitation & probability
    racing_indices = [i for i in day_indices if 8 <= _hour_of(i) <= 18] or day_indices
    prec_vals = [_safe_float_or_none(precs[i]) for i in racing_indices if i < len(precs)]
    rain_mm = round(sum(v for v in prec_vals if v is not None), 1)
    prob_vals = [_safe_float_or_none(probs[i]) for i in racing_indices if i < len(probs)]
    valid_probs = [v for v in prob_vals if v is not None]
    rain_chance = int(max(valid_probs)) if valid_probs else (60 if rain_mm >= 1.0 else 10)

    gust_val = _safe_float_or_none(gusts[chosen_idx]) if chosen_idx < len(gusts) else None
    gust_round = round(gust_val, 1) if gust_val is not None else None

    wind_impact = compute_wind_straight_impact(dir_val, speed_val, bearing)
    temp_str = f"{temp_round:.0f}°C" if temp_round is not None else "N/A°C"
    gust_suffix = f" (gusts {gust_round:.0f} km/h)" if gust_round is not None else ""
    return {
        "source": source_label,
        "temperature_c": temp_round,
        "rain_chance_pct": rain_chance,
        "rain_expected_mm": rain_mm,
        "wind_gusts_kmh": gust_round,
        "wind_gusts_10m": gust_round,
        "summary": f"{temp_str}, {rain_mm:.1f}mm forecast, {speed_val:.0f} km/h {wind_impact['wind_compass']}{gust_suffix}",
        **wind_impact,
    }


def _unavailable_weather(bearing: float) -> Dict[str, Any]:
    return {
        "source": "Unavailable",
        "temperature_c": None,
        "rain_chance_pct": 0,
        "rain_expected_mm": 0.0,
        "wind_speed_kmh": None,
        "wind_kph": None,
        "wind_from_deg": None,
        "wind_compass": "N/A",
        "home_straight_bearing": bearing,
        "headwind_kmh": 0.0,
        "crosswind_kmh": 0.0,
        "effect": "No data available",
        "pace_bias": "Neutral",
        "summary": "No weather data available",
    }


class WeatherSource:
    """Fetches BOM hourly forecast with automatic Open-Meteo Best-Match & Archive fallbacks."""

    def __init__(self, http: PoliteHttpClient) -> None:
        self.http = http

    def fetch_track_weather(
        self,
        track_meta: Dict[str, Any],
        target_date: Optional[str] = None,
        *,
        state: Optional[str] = None,
        race_start_times: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        tz_name = resolve_venue_timezone(state=state, track_meta=track_meta)
        try:
            venue_tz = ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            venue_tz = SYDNEY_TZ
        today_local = datetime.now(venue_tz).strftime("%Y-%m-%d")
        eff_date = (target_date or "").strip()[:10]
        if eff_date and eff_date < today_local:
            return self.fetch_historical_track_weather(
                track_meta,
                eff_date,
                state=state,
                race_start_times=race_start_times,
            )

        lat = float(track_meta.get("lat", -33.8688))
        lon = float(track_meta.get("lon", 151.2093))
        bearing = float(track_meta.get("home_straight_bearing", 0))
        pref_hour = compute_median_local_jump_hour(race_start_times, tz_name, default_hour=14)

        # Primary: Open-Meteo Best-Match directly (BOM native hourly endpoint consistently returns HTTP 403 on cloud runners)
        om_url = "https://api.open-meteo.com/v1/forecast"
        attempts = [
            (
                "Open-Meteo (Best Match)",
                {
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": "temperature_2m,precipitation,precipitation_probability,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
                    "forecast_days": 2,
                    "timezone": tz_name,
                },
            ),
        ]
        for label, params in attempts:
            try:
                data = self.http.get_json(om_url, params=params) or {}
                parsed = _extract_open_meteo_slot(
                    data.get("hourly") or {},
                    bearing=bearing,
                    source_label=label,
                    target_date=eff_date or today_local,
                    preferred_hour=pref_hour,
                )
                if parsed is not None:
                    parsed["timezone"] = tz_name
                    parsed["preferred_hour"] = pref_hour
                    return parsed
                logger.warning("%s returned null wind slots for lat=%s lon=%s; trying next provider.", label, lat, lon)
            except Exception as exc:
                logger.warning("%s fetch failed for lat=%s lon=%s: %s", label, lat, lon, exc)

        logger.error("All weather providers failed for lat=%s lon=%s", lat, lon)
        return _unavailable_weather(bearing)

    def fetch_historical_track_weather(
        self,
        track_meta: Dict[str, Any],
        date_str: str,
        *,
        state: Optional[str] = None,
        race_start_times: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Fetch historical race-afternoon weather for a specific past YYYY-MM-DD via Open-Meteo Archive / Forecast past_days."""
        lat = float(track_meta.get("lat", -33.8688))
        lon = float(track_meta.get("lon", 151.2093))
        bearing = float(track_meta.get("home_straight_bearing", 0))
        d_clean = str(date_str).strip()[:10]
        tz_name = resolve_venue_timezone(state=state, track_meta=track_meta)
        pref_hour = compute_median_local_jump_hour(race_start_times, tz_name, default_hour=14)

        hist_attempts = [
            (
                "Open-Meteo Archive",
                "https://archive-api.open-meteo.com/v1/archive",
                {
                    "latitude": lat,
                    "longitude": lon,
                    "start_date": d_clean,
                    "end_date": d_clean,
                    "hourly": "temperature_2m,precipitation,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
                    "timezone": tz_name,
                },
            ),
            (
                "Open-Meteo (Best Match)",
                "https://api.open-meteo.com/v1/forecast",
                {
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": "temperature_2m,precipitation,precipitation_probability,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
                    "past_days": 14,
                    "forecast_days": 1,
                    "timezone": tz_name,
                },
            ),
        ]
        for label, url, params in hist_attempts:
            try:
                data = self.http.get_json(url, params=params) or {}
                parsed = _extract_open_meteo_slot(
                    data.get("hourly") or {},
                    bearing=bearing,
                    source_label=label,
                    target_date=d_clean,
                    preferred_hour=pref_hour,
                )
                if parsed is not None:
                    parsed["timezone"] = tz_name
                    parsed["preferred_hour"] = pref_hour
                    return parsed
                logger.warning("%s returned null wind slots for %s (lat=%s lon=%s)", label, d_clean, lat, lon)
            except Exception as exc:
                logger.warning("%s fetch failed for %s (lat=%s lon=%s): %s", label, d_clean, lat, lon, exc)

        logger.error("Historical weather unavailable for %s (lat=%s lon=%s)", d_clean, lat, lon)
        return _unavailable_weather(bearing)
