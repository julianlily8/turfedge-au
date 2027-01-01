from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.ladbrokes import _parse_run_iso_date, filter_runs_before_date
from pipeline.src.sources.weather import has_valid_weather_wind

WEIGHTS_PATH = Path(__file__).resolve().parents[2] / "config" / "factor_weights.json"
WEIGHTS_V1_PATH = Path(__file__).resolve().parents[2] / "config" / "factor_weights_v1.json"
WEIGHTS_V1_2_PATH = Path(__file__).resolve().parents[2] / "config" / "factor_weights_v1_2.json"
BET_VISIBILITY_PATH = Path(__file__).resolve().parents[2] / "config" / "bet_visibility.json"
V1_1_START_DATE = "2026-12-06"
V1_2_START_DATE = "2026-12-23"
V2_0_START_DATE = "2027-01-01"
NEUTRAL_SCORE = 5.0
NO_DATA_LABEL = "No data available"

# Factors where missing raw text MUST strictly remain 5.0 / "No data available"
STRICT_TEXT_FACTORS = {
    "recent_trials",
    "injury_history",
    "stewards_comments",
    "trainer_jockey_commentary",
    "youtube_transcripts",
    "turf_press_intel",
}

WET_SIRES = {
    "so you think", "savabeel", "proisir", "ocean park", "d'argento", "shamus award",
    "dundeel", "reliable man", "shocking", "tarzino", "almanzor", "pierro", "street boss",
    "toronado", "hellbent", "all too hard", "starspangledbanner", "written tycoon",
}
STAYING_SIRES = {
    "savabeel", "so you think", "camelot", "frankel", "galileo", "teofilo", "tarzino",
    "shocking", "reliable man", "dundeel", "ocean park", "almanzor", "pierro", "tosen stardom",
}
SPRINT_SIRES = {
    "i am invincible", "snitzel", "exceed and excel", "extreme choice", "capitalist",
    "written tycoon", "zoustar", "spirit of boom", "russian revolution", "better than ready",
    "hellbent", "deep field", "star witness", "flying artie", "harry angel",
}

ELITE_JOCKEYS = {
    "james mcdonald", "jamie kah", "craig williams", "blake shinn", "damian lane",
    "nash rawiller", "tim clark", "jason collett", "tyler schiller", "tommy berry",
    "kerrin mcevoy", "mark zahra", "ethan brown", "ben melham", "luke nolen",
    "william pike", "chris parnham", "ryan maloney", "angela jones", "james orman",
    "jake toeroek", "lachlan neindorf", "jye mcneil", "daniel stackhouse",
}

ELITE_TRAINERS = {
    "chris waller", "ciaron maher", "gai waterhouse", "adrian bott", "peter moody",
    "katherine coleman", "james cummings", "ben, will & jd hayes", "hayes", "bjorn baker",
    "annabel", "tony gollan", "mick price", "michael kent", "anthony & sam freedman",
    "graham begg", "john o'shea", "michael freedman", "grant & alana williams",
    "joe pride", "kris lees", "robert heathcote", "richard & chantelle jolly",
}


def load_factor_weights() -> Dict[str, Any]:
    return json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))


def load_factor_weights_v1() -> Dict[str, Any]:
    if WEIGHTS_V1_PATH.exists():
        return json.loads(WEIGHTS_V1_PATH.read_text(encoding="utf-8"))
    return load_factor_weights()


def load_factor_weights_v1_2() -> Dict[str, Any]:
    if WEIGHTS_V1_2_PATH.exists():
        return json.loads(WEIGHTS_V1_2_PATH.read_text(encoding="utf-8"))
    return load_factor_weights()


def load_bet_visibility() -> Dict[str, Any]:
    if BET_VISIBILITY_PATH.exists():
        return json.loads(BET_VISIBILITY_PATH.read_text(encoding="utf-8"))
    return {
        "schema_version": 1,
        "model_version": get_active_model_version(),
        "prominent": ["win", "trifecta", "first4"],
        "silent": ["place", "each_way", "quinella", "exacta", "quaddie", "early_quaddie", "running_double"],
        "removed": ["srm", "duet"],
    }


def get_active_model_version() -> str:
    cfg = load_factor_weights()
    return str(cfg.get("model_version") or "v2.0")


def resolve_model_version_for_date(date_str: Optional[str]) -> str:
    """
    Canonical AU meeting-date -> model-version router:
      - `< 2026-12-23` -> 'v1.0' (legacy / pre-v1.2 Live baseline)
      - `2026-12-23..2026-12-31` -> 'v1.2' (archived v1.2 Live era — never mis-tagged as v2.0!)
      - `>= 2027-01-01` -> active version ('v2.0')
    """
    d = (date_str or "").strip()[:10]
    if d and d < V1_2_START_DATE:
        return "v1.0"
    if d and d < V2_0_START_DATE:
        return "v1.2"
    return get_active_model_version()


def extract_pre_jump_top_fluc(
    scored_runner: Optional[Dict[str, Any]] = None,
    post_race_runner: Optional[Dict[str, Any]] = None,
    scratched_runners: Optional[List[Dict[str, Any]]] = None,
) -> Optional[float]:
    """
    Compute strictly pre-jump Top Fluc (highest valid bookmaker win price > 1.0 offered before jump).
    When inspecting post-race Ladbrokes `flucs`, strictly excludes the final SP element (`flucs[-1]`)
    whenever >= 2 fluctuations exist so no post-jump price can ever leak in.
    When `scratched_runners` carry official win deductions (> 0c), applies AU Tattersalls
    profit-only Rule-4 deduction: `max(1.01, 1 + (raw_top - 1) * (1 - min(0.90, total_ded_cents / 100)))`.
    """
    candidates: List[float] = []
    if isinstance(scored_runner, dict):
        for k in ("top_fluc", "opening_win", "live_win"):
            try:
                v = float(scored_runner.get(k) or 0.0)
                if v > 1.0:
                    candidates.append(v)
            except (TypeError, ValueError):
                pass
        for x in (scored_runner.get("flucs") or []):
            try:
                fx = float(x)
                if fx > 1.0:
                    candidates.append(fx)
            except (TypeError, ValueError):
                pass
    if isinstance(post_race_runner, dict):
        raw_flucs: List[float] = []
        for x in (post_race_runner.get("flucs") or []):
            try:
                fx = float(x)
                if fx > 1.0:
                    raw_flucs.append(fx)
            except (TypeError, ValueError):
                pass
        pre_jump_flucs = raw_flucs[:-1] if len(raw_flucs) >= 2 else raw_flucs
        candidates.extend(pre_jump_flucs)
    if not candidates:
        return None
    raw_top = max(candidates)
    total_ded_cents = 0.0
    for sr in scratched_runners or []:
        if not isinstance(sr, dict):
            continue
        if str(sr.get("deduction_status") or "").strip().lower() == "pre_market":
            continue
        raw_c = sr.get("win_deduction_cents")
        if raw_c is None:
            raw_c = sr.get("deduction_win_cents")
        try:
            c_val = float(raw_c or 0.0)
            if c_val > 0.0:
                total_ded_cents += c_val
        except (TypeError, ValueError):
            pass
    if total_ded_cents > 0.0:
        d_eff = min(0.90, total_ded_cents / 100.0)
        adj_top = max(1.01, 1.0 + (raw_top - 1.0) * (1.0 - d_eff))
        return round(adj_top, 2)
    return round(raw_top, 2)


def rescore_runners_with_weights(
    scored_runners: List[Dict[str, Any]],
    weights_cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Re-weight already-scored runners purely from their stored 25-point factor scores (`audit_23pt`)
    under an alternative weight table (e.g., archived `v1.0` shadow tracking at $0 extra API cost).
    Does NOT mutate input runner dicts.
    """
    if not scored_runners:
        return []
    factors_meta = weights_cfg.get("factors") or []
    weight_map = {str(f["key"]): float(f["weight"]) for f in factors_meta if f.get("key")}
    total_weight = sum(weight_map.values()) or 100.0

    rescored: List[Dict[str, Any]] = []
    for r in scored_runners:
        if not isinstance(r, dict):
            continue
        clone = json.loads(json.dumps(r))
        audit_list = clone.get("locked_audit_23pt") or clone.get("audit_23pt") or []
        if audit_list:
            composite = 0.0
            for item in audit_list:
                key = str(item.get("key") or "")
                w = float(weight_map.get(key, item.get("weight", 0.0)))
                sc = float(item.get("score", NEUTRAL_SCORE))
                wp = round((sc / 10.0) * w, 3)
                item["weight"] = w
                item["weighted_points"] = wp
                composite += wp
            clone["composite_score"] = round((composite / total_weight) * 100.0, 2)
        rescored.append(clone)

    rescored.sort(key=lambda x: float(x.get("composite_score") or 0.0), reverse=True)
    return rescored


AU_TRACK_CODE_NAMES: Dict[str, str] = {
    # QLD
    "DEAG": "Deagon", "DOOM": "Doomben", "E FM": "Eagle Farm", "EFM": "Eagle Farm",
    "GCST": "Gold Coast", "GCPT": "Gold Coast Poly", "SCSI": "Sunshine Coast", "SCST": "Sunshine Coast",
    "SCPT": "Sunshine Coast Poly", "IPSW": "Ipswich", "TWBA": "Toowoomba", "TWBI": "Toowoomba",
    "WARW": "Warwick", "BDST": "Beaudesert", "DALB": "Dalby", "GATT": "Gatton", "KCOY": "Kilcoy",
    "ROCK": "Rockhampton", "MKAY": "Mackay", "TOWN": "Townsville", "CRNS": "Cairns", "ROMA": "Roma",
    "GOON": "Goondiwindi", "GYMP": "Gympie", "BBRG": "Bundaberg", "EMER": "Emerald", "BARC": "Barcaldine",
    "CHAR": "Charleville", "CHIN": "Chinchilla", "CLER": "Clermont", "CUNN": "Cunnamulla", "ESK": "Esk",
    "JAND": "Jandowae", "KUMB": "Kumbia", "LRCH": "Longreach", "MORV": "Morven", "NNGO": "Nanango",
    "STAN": "Stanthorpe", "TARA": "Tara", "TEXS": "Texas", "THAN": "Thangool", "WOND": "Wondai",
    "YEPP": "Yeppoon", "AUGA": "Augathella", "DING": "Dingo", "JUND": "Jundah",
    # NSW / ACT
    "RHIL": "Rosehill", "RAND": "Randwick", "KENS": "Kensington", "CANT": "Canterbury",
    "W FM": "Warwick Farm", "WFM": "Warwick Farm", "HAWK": "Hawkesbury", "GOSF": "Gosford",
    "WYNG": "Wyong", "WYONG": "Wyong", "K GR": "Kembla Grange", "KGR": "Kembla Grange", "ILGR": "Kembla Grange", "NCLE": "Newcastle",
    "BEAU": "Beaumont Newcastle", "CANB": "Canberra", "QBYN": "Queanbeyan", "GOUL": "Goulburn",
    "WAGG": "Wagga", "WAGR": "Wagga Riverside", "ALB": "Albury", "BATH": "Bathurst", "ORAN": "Orange",
    "DUBB": "Dubbo", "TAMW": "Tamworth", "SCNE": "Scone", "MWBK": "Muswellbrook", "COFF": "Coffs Harbour",
    "GRAF": "Grafton", "P MQ": "Port Macquarie", "PMQ": "Port Macquarie", "TAR": "Taree",
    "NOWR": "Nowra", "SAPH": "Sapphire Coast", "MRYA": "Moruya", "LISM": "Lismore", "BLNA": "Ballina",
    "MWBH": "Murwillumbah", "ARMD": "Armidale", "INVL": "Inverell", "MREE": "Moree", "GUNN": "Gunnedah",
    "GUND": "Gundagai", "COR": "Corowa", "DEN": "Deniliquin", "LEET": "Leeton", "MDGE": "Mudgee",
    "NMNE": "Narromine", "CBLE": "Coonamble", "CBBN": "Coonabarabran", "BGRA": "Bingara", "TUNC": "Tuncurry",
    "KEMP": "Kempsey", "BERR": "Berrigan", "NARR": "Narrandera", "QUIR": "Quirindi", "TOC": "Tocumwal", "WCPE": "Wauchope",
    # VIC
    "FLEM": "Flemington", "CAUL": "Caulfield", "CAUH": "Caulfield Heath", "SANH": "Sandown",
    "SANL": "Sandown", "M V": "Moonee Valley", "MORN": "Mornington", "PAKM": "Pakenham", "PAKS": "Pakenham Synthetic",
    "CRAN": "Cranbourne", "CTRN": "Cranbourne", "BRAT": "Ballarat", "BRTS": "Ballarat Synthetic",
    "MOE": "Moe", "WNBL": "Warrnambool", "BDGO": "Bendigo", "GEEL": "Geelong", "SALE": "Sale",
    "SEYM": "Seymour", "KILM": "Kilmore", "WANG": "Wangaratta", "WOD": "Wodonga", "KYNE": "Kyneton",
    "ECHA": "Echuca", "ARAT": "Ararat", "STAW": "Stawell", "HSHM": "Horsham", "HTON": "Hamilton",
    "MILD": "Mildura", "SW H": "Swan Hill", "SWH": "Swan Hill", "WERR": "Werribee",
    "Y VL": "Yarra Valley", "YVL": "Yarra Valley", "TRAR": "Traralgon", "BDLE": "Bairnsdale",
    "S CK": "Stony Creek", "SCK": "Stony Creek", "MORT": "Mortlake", "MURT": "Murtoa", "BALN": "Balnarring",
    "AVOC": "Avoca", "CAMP": "Camperdown", "CAST": "Casterton", "CLAC": "Colac", "DON": "Donald",
    "DUNK": "Dunkeld", "EHPE": "Edenhope", "TAT": "Tatura", "TER": "Terang", "WKBL": "Warracknabeal",
    "WYCH": "Wycheproof", "MTNG": "Manangatang", "BBT": "Burrumbeet", "RIPN": "Ripon",
    "BLLA": "Benalla", "KRNG": "Kerang",
    # SA
    "MORP": "Morphettville", "MRPK": "Morphettville", "GAWL": "Gawler", "MUBR": "Murray Bridge",
    "BKVA": "Balaklava", "OAKB": "Oakbank", "SBYN": "Strathalbyn", "PT L": "Port Lincoln",
    "PT A": "Port Augusta", "MT G": "Mount Gambier", "BORD": "Bordertown", "CLRE": "Clare",
    "NARA": "Naracoorte", "PNLA": "Penola", "HDON": "Halidon", "ROXB": "Roxby Downs",
    # WA
    "ASCT": "Ascot", "BLMT": "Belmont", "PINJ": "Pinjarra", "PINS": "Pinjarra", "BUNB": "Bunbury",
    "NTHM": "Northam", "ABNY": "Albany", "GTON": "Geraldton", "KALG": "Kalgoorlie", "LARK": "Lark Hill",
    "CARN": "Carnarvon", "COLI": "Collie", "JUNC": "Junction", "LEIN": "Leinster", "LEON": "Leonora",
    "MT B": "Mount Barker", "NGIN": "Narrogin", "RBRN": "Roebourne", "YORK": "York", "MOOR": "Moora",
    "BRME": "Broome", "MNEW": "Mingenew", "NMAN": "Newman", "DONG": "Dongara", "DRBY": "Derby",
    # TAS & NT
    "HOB": "Hobart", "HOBT": "Hobart", "LAUN": "Launceston", "DEVS": "Devonport", "LFRD": "Longford",
    "DRWN": "Darwin", "ALSP": "Alice Springs",
    # NZ & INTL
    "ELLS": "Ellerslie", "MATA": "Matamata", "TAUR": "Tauranga", "RHAM": "Riccarton",
    "TE R": "Te Rapa", "WDVL": "Woodville", "GDWD": "Goodwood",
}


def expand_track_code(code: Optional[str]) -> str:
    raw = (code or "").strip()
    if not raw:
        return "AUS"
    return AU_TRACK_CODE_NAMES.get(raw.upper(), raw)


def normalize_person_name(raw: Optional[str]) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"\b(O['’])([a-z])", lambda m: f"{m.group(1)}{m.group(2).upper()}", s)
    s = re.sub(r"\b(Mc)([a-z])([a-z]{2,})", lambda m: f"{m.group(1)}{m.group(2).upper()}{m.group(3)}", s)
    s = re.sub(r"\bMacredmond\b", "MacRedmond", s)
    return s


def clamp(val: float, lo: float = 0.5, hi: float = 10.0) -> float:
    return round(max(lo, min(hi, val)), 2)


LADBROKES_PRICE_CAP = 151.0


def compute_race_market_deduction_context(
    active_runners: Sequence[Dict[str, Any]],
    scratched_runners: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Single source of truth for race-level scratching deduction adjustment on opening prices.

    Empirical benchmark across 195 pre-scratching races with >=10c official win deductions:
      - Raw (no adjustment):          MAE 0.2787 (median 0.2192)
      - AU Tattersalls Profit-Only:   MAE 0.0875 (median 0.0716)  <-- BEST (3.2x improvement)
      - Sequential Profit-Only:       MAE 0.0911 (median 0.0686)

    Official AU Tattersalls rule adjusts fixed-odds win profit by `total_win_deduction` cents
    (sum of `win_deduction_cents` sorted chronologically by `scratch_time_utc`, capped at 90c):
        `opening_win_adj = 1 + (opening_win_raw - 1) * (1 - d_eff)`

    Anti-double-deduction guard: on ~18% of scratched races (e.g. 2026-12-27 Newcastle R4),
    Ladbrokes already re-framed `opening_win` AFTER early-morning scratchings (`sum(1/open) >= 1.12`
    and `sum(1/live)/sum(1/open) < 1.10`). On those races `deduction_already_in_open=True` so we do
    NOT apply official deductions a second time.
    """
    scrs = [s for s in (scratched_runners or []) if isinstance(s, dict)]
    scrs_sorted = sorted(scrs, key=lambda z: str(z.get("scratch_time_utc") or ""))
    raw_ded_cents = sum(
        min(90, max(0, int(s.get("win_deduction_cents") or 0)))
        for s in scrs_sorted
        if (s.get("win_deduction_cents") or 0) > 0
    )
    total_win_deduction = min(90, raw_ded_cents)

    # Compute non-capped active-field book overrounds (fall back to all active if <4 non-capped)
    open_sum = 0.0
    live_sum = 0.0
    pair_cnt = 0
    for ar in active_runners or []:
        if not isinstance(ar, dict) or ar.get("is_scratched"):
            continue
        ow = float(ar.get("opening_win") or 0.0)
        lw = float(ar.get("live_win") or 0.0)
        if 1.0 < ow < LADBROKES_PRICE_CAP and 1.0 < lw < LADBROKES_PRICE_CAP:
            open_sum += 1.0 / ow
            live_sum += 1.0 / lw
            pair_cnt += 1
    if pair_cnt < 4:
        open_sum = 0.0
        live_sum = 0.0
        pair_cnt = 0
        for ar in active_runners or []:
            if not isinstance(ar, dict) or ar.get("is_scratched"):
                continue
            ow = float(ar.get("opening_win") or 0.0)
            lw = float(ar.get("live_win") or 0.0)
            if ow > 1.0 and lw > 1.0:
                open_sum += 1.0 / ow
                live_sum += 1.0 / lw
                pair_cnt += 1

    book_ratio = (live_sum / open_sum) if (pair_cnt >= 4 and open_sum > 0.2) else 1.0
    already_reframed = bool(total_win_deduction > 0 and pair_cnt >= 4 and open_sum >= 1.12 and book_ratio < 1.10)
    effective_deduction_cents = 0 if already_reframed else total_win_deduction

    return {
        "total_win_deduction": int(total_win_deduction),
        "effective_deduction_cents": int(effective_deduction_cents),
        "deduction_already_in_open": already_reframed,
        "book_ratio": round(book_ratio, 4),
        "open_book_sum": round(open_sum, 4),
        "live_book_sum": round(live_sum, 4),
        "pair_count": pair_cnt,
    }


def _round_half_up_2(val: float) -> float:
    """Round to 2 decimal places using half-up (matches JS Math.round(x*100)/100 & AU odds)."""
    return math.floor(float(val) * 100.0 + 0.5 + 1e-9) / 100.0


def compute_market_fluc(
    opening_win: float,
    live_win: float,
    deduction_ratio: float = 1.0,
    total_win_deduction_cents: int = 0,
    effective_deduction_cents: Optional[int] = None,
    deduction_already_in_open: bool = False,
) -> Dict[str, Any]:
    """
    Compute real market firming/drifting % excluding scratching deductions and $151 price-cap noise.
    Single source of truth mirrored 1:1 in `web/src/lib/plainLabels.ts:classifyRunnerMarketMove()`.

    Unified AU Tattersalls Profit-Only Additive Formula:
      1. `$151 -> $151` price-capped roughie (`is_price_capped=True`): neutral `0.0%` (`Steady`).
      2. Determine `eff_ded` (cents, capped at 90c):
         - Official `effective_deduction_cents` (sum of `win_deduction_cents` when not already re-framed).
         - Legacy fallback when `total_win_deduction_cents == 0`, not already re-framed, and
           `1.05 < deduction_ratio <= 3.50`: implied `eff_ded = round((1 - 1 / deduction_ratio) * 100)`.
      3. Apply unified Profit-Only Additive adjustment whenever `eff_ded > 0`:
         `opening_win_adj = max(1.01, 1 + (opening_win_raw - 1) * (1 - eff_ded / 100))`
    """
    tot_ded = max(0, min(90, int(total_win_deduction_cents or 0)))
    eff_ded = (
        0
        if deduction_already_in_open
        else (tot_ded if effective_deduction_cents is None else max(0, min(90, int(effective_deduction_cents))))
    )
    is_price_capped = bool(opening_win >= LADBROKES_PRICE_CAP or live_win >= LADBROKES_PRICE_CAP)

    if opening_win <= 1.0 or live_win <= 1.0:
        return {
            "opening_win": opening_win,
            "opening_win_raw": opening_win,
            "opening_win_adj": opening_win,
            "live_win": live_win,
            "opening_implied_prob": 0.0,
            "live_implied_prob": 0.0,
            "implied_prob_delta_pct": 0.0,
            "fluc_pct": 0.0,
            "real_move_pct": 0.0,
            "direction": "Steady",
            "total_win_deduction": tot_ded,
            "effective_deduction_cents": eff_ded,
            "is_price_capped": is_price_capped,
            "deduction_ratio": 1.0,
        }

    opening_raw = _round_half_up_2(float(opening_win))
    live_val = _round_half_up_2(float(live_win))
    p_open_raw = 1.0 / opening_raw
    p_live = 1.0 / live_val

    # Legacy fallback: derive implied deduction cents when official win_deduction_cents weren't stored
    if eff_ded == 0 and tot_ded == 0 and not deduction_already_in_open and (1.05 < float(deduction_ratio) <= 3.50):
        eff_ded = min(90, max(1, int(math.floor((1.0 - 1.0 / float(deduction_ratio)) * 100.0 + 0.5 + 1e-9))))

    # Unified AU Tattersalls Profit-Only Additive adjustment
    if eff_ded > 0:
        d_eff = eff_ded / 100.0
        opening_adj = _round_half_up_2(max(1.01, 1.0 + (opening_raw - 1.0) * (1.0 - d_eff)))
        eff_ratio = (1.0 / opening_adj) / p_open_raw
    else:
        eff_ratio = 1.0
        opening_adj = opening_raw

    # Price-capped roughie stuck at $151 -> $151 cannot drift higher on Ladbrokes fixed odds: keep neutral!
    if opening_raw >= LADBROKES_PRICE_CAP and live_val >= LADBROKES_PRICE_CAP:
        return {
            "opening_win": opening_raw,
            "opening_win_raw": opening_raw,
            "opening_win_adj": opening_adj,
            "live_win": live_val,
            "opening_implied_prob": round(p_open_raw * 100.0, 2),
            "live_implied_prob": round(p_live * 100.0, 2),
            "implied_prob_delta_pct": 0.0,
            "fluc_pct": 0.0,
            "real_move_pct": 0.0,
            "direction": "Steady",
            "total_win_deduction": tot_ded,
            "effective_deduction_cents": eff_ded,
            "is_price_capped": True,
            "deduction_ratio": round(eff_ratio, 3),
        }

    p_open_adj = 1.0 / opening_adj
    delta_pp = (p_live - p_open_adj) * 100.0
    rel_pct = ((p_live - p_open_adj) / p_open_adj) * 100.0

    if rel_pct >= 6.0 or delta_pp >= 1.8:
        direction = "Firmer"
    elif rel_pct <= -6.0 or delta_pp <= -1.8:
        direction = "Drifter"
    else:
        direction = "Steady"

    return {
        "opening_win": opening_raw,
        "opening_win_raw": opening_raw,
        "opening_win_adj": opening_adj,
        "live_win": live_val,
        "opening_implied_prob": round(p_open_raw * 100.0, 2),
        "live_implied_prob": round(p_live * 100.0, 2),
        "implied_prob_delta_pct": round(delta_pp, 2),
        "fluc_pct": round(rel_pct, 1),
        "real_move_pct": round(rel_pct, 1),
        "direction": direction,
        "total_win_deduction": tot_ded,
        "effective_deduction_cents": eff_ded,
        "is_price_capped": is_price_capped,
        "deduction_ratio": round(eff_ratio, 3),
    }


def _extract_runner_speedmap_fields(runner: Dict[str, Any]) -> Tuple[str, Optional[float]]:
    """Read running-style label and numeric settling_position across all Ladbrokes speedmap keys."""
    if not isinstance(runner, dict):
        return "", None

    label = ""
    settling_pos: Optional[float] = None

    nested_sm = runner.get("speedmap")
    if isinstance(nested_sm, dict):
        label = str(nested_sm.get("label") or nested_sm.get("pace_style") or nested_sm.get("running_style") or "").strip()
        raw_sp = nested_sm.get("settling_position") or nested_sm.get("position")
        if raw_sp is not None and raw_sp != "":
            try:
                val = float(raw_sp)
                if val > 0:
                    settling_pos = val
            except (TypeError, ValueError):
                pass
    elif isinstance(nested_sm, str) and nested_sm.strip():
        label = nested_sm.strip()

    for key in ("speedmap_label", "pace_style", "running_style"):
        val = runner.get(key)
        if isinstance(val, str) and val.strip():
            label = val.strip()
            break

    if settling_pos is None:
        raw_sp = runner.get("settling_position")
        if raw_sp is not None and raw_sp != "":
            try:
                val = float(raw_sp)
                if val > 0:
                    settling_pos = val
            except (TypeError, ValueError):
                pass

    return label, settling_pos


def classify_runner_pace_style(runner: Dict[str, Any]) -> str:
    """
    Normalize Ladbrokes running-style labels and numeric settling_position into:
      - 'on_pace': leader, pace, on pace, on-pace, off pace, off-pace, handy, front, mid-front (or settling_position <= 3)
      - 'closer':  backmarker, off midfield, off-midfield, closer, rear, tail, back (or settling_position >= 6)
      - 'neutral': midfield (or unknown / settling_position 4..5)
    """
    label, settling_pos = _extract_runner_speedmap_fields(runner)
    norm = re.sub(r"\s+", " ", label.lower().strip())

    if norm:
        # Check 'off midfield' / 'off-midfield' BEFORE 'midfield' so it classifies as closer
        if norm in ("backmarker", "off midfield", "off-midfield", "closer", "rear", "tail", "back") or any(
            k in norm for k in ("backmarker", "off midfield", "off-midfield", "closer", "rear", "tail", "back")
        ):
            return "closer"
        if norm in ("leader", "pace", "on pace", "on-pace", "off pace", "off-pace", "handy", "front", "mid-front") or any(
            k in norm for k in ("lead", "pace", "handy", "front")
        ):
            return "on_pace"
        if "midfield" in norm or norm == "mid":
            return "neutral"

    if settling_pos is not None:
        if settling_pos <= 3:
            return "on_pace"
        if settling_pos >= 6:
            return "closer"

    return "neutral"


def _is_leader_runner(runner: Dict[str, Any]) -> bool:
    label, settling_pos = _extract_runner_speedmap_fields(runner)
    norm = label.lower().strip()
    if any(k in norm for k in ("lead", "front")):
        return True
    if not norm and settling_pos is not None and settling_pos <= 1.5:
        return True
    return False


def compute_wind_impact_audit(runner: Dict[str, Any], weather: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute Factor #3 (wind_impact) score, populated flag, wind_kph, and reason for a single runner."""
    w = weather or {}
    pace_bucket = classify_runner_pace_style(runner)
    is_leader = _is_leader_runner(runner)
    is_on_pace = pace_bucket == "on_pace"
    is_closer = pace_bucket == "closer"
    headwind_kmh = float(w.get("headwind_kmh") or 0.0)

    wind_populated = has_valid_weather_wind(w)
    raw_wind_kph = w.get("wind_kph") if w.get("wind_kph") is not None else w.get("wind_speed_kmh")
    wind_kph_val = round(float(raw_wind_kph), 1) if wind_populated and raw_wind_kph is not None else None
    if not wind_populated:
        wind_score = NEUTRAL_SCORE
        wind_reason = "No weather data available"
    elif abs(headwind_kmh) < 6.0:
        wind_score = 5.0
        wind_reason = f"{w.get('effect', 'Calm')} ({wind_kph_val} km/h); negligible pace bias."
    elif headwind_kmh >= 6.0:
        if is_leader:
            wind_score = clamp(5.0 - min(2.2, headwind_kmh / 10.0))
            wind_reason = f"{w.get('effect')} ({headwind_kmh:.0f} km/h headwind) penalises exposed leaders."
        elif is_closer or not is_on_pace:
            wind_score = clamp(5.0 + min(2.0, headwind_kmh / 10.0))
            wind_reason = f"{w.get('effect')} ({headwind_kmh:.0f} km/h headwind) aids horses with cover."
        else:
            wind_score = 5.6
            wind_reason = f"Can take cover into {str(w.get('effect') or 'headwind').lower()}."
    else:
        tw = abs(headwind_kmh)
        if is_on_pace:
            wind_score = clamp(5.0 + min(2.0, tw / 10.0))
            wind_reason = f"{w.get('effect')} ({tw:.0f} km/h tailwind) helps leaders sustain speed."
        else:
            wind_score = clamp(5.0 - min(1.5, tw / 12.0))
            wind_reason = f"{w.get('effect')} makes reeling in leaders harder."

    return {
        "score": clamp(wind_score),
        "has_data": wind_populated,
        "populated": wind_populated,
        "wind_kph": wind_kph_val,
        "reason": wind_reason,
    }


def _resolve_race_winner(race: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], int]:
    """
    Resolve (winner_result_meta, winner_runner_obj, active_field_size) from a finished race document,
    handling both pre-score (`runners`) and Firestore persisted (`scored_runners`) layouts.
    """
    all_runners = race.get("scored_runners") or race.get("runners") or []
    active_runners = [r for r in all_runners if isinstance(r, dict) and not r.get("is_scratched")]
    field_sz = max(len(active_runners), len(all_runners), 1)

    results = race.get("results") or []
    winner_meta: Optional[Dict[str, Any]] = None
    win_num: Optional[int] = None
    win_entrant_id = ""

    if results:
        winner_meta = next((res for res in results if isinstance(res, dict) and int(res.get("position") or 0) == 1), None)
        if winner_meta is None and isinstance(results[0], dict):
            winner_meta = results[0]
        if winner_meta:
            raw_num = winner_meta.get("runner_number")
            if raw_num is not None and str(raw_num).strip() != "":
                try:
                    win_num = int(raw_num)
                except (TypeError, ValueError):
                    win_num = None
            win_entrant_id = str(winner_meta.get("entrant_id") or "").strip()

    if win_num is None:
        top4 = race.get("official_top4") or []
        if top4:
            first = top4[0]
            if isinstance(first, dict):
                winner_meta = winner_meta or first
                raw_num = first.get("runner_number")
                if raw_num is not None:
                    try:
                        win_num = int(raw_num)
                    except (TypeError, ValueError):
                        win_num = None
            else:
                try:
                    win_num = int(first)
                except (TypeError, ValueError):
                    win_num = None

    win_runner: Optional[Dict[str, Any]] = None
    if win_num is not None:
        win_runner = next((r for r in all_runners if isinstance(r, dict) and int(r.get("runner_number") or 0) == win_num), None)
    if win_runner is None and win_entrant_id:
        win_runner = next((r for r in all_runners if isinstance(r, dict) and str(r.get("entrant_id") or "").strip() == win_entrant_id), None)
    if win_runner is None:
        win_runner = next(
            (r for r in all_runners if isinstance(r, dict) and int(r.get("finishing_position") or r.get("position") or 0) == 1),
            None,
        )

    if winner_meta is None and win_runner is not None:
        winner_meta = {
            "runner_number": win_runner.get("runner_number"),
            "barrier": win_runner.get("barrier"),
            "position": 1,
        }

    return winner_meta, win_runner, field_sz


def _classify_surface_regime(track_condition: Optional[str], track_condition_band: Optional[str] = None) -> str:
    """
    Classify track surface into 'dry' (Good 1-4 / Firm), 'wet' (Soft 5-7 / Heavy 8-10),
    or 'synthetic', returning '' if unknown.
    """
    raw = f"{track_condition or ''} {track_condition_band or ''}".strip().lower()
    if not raw:
        return ""
    if "synth" in raw or "poly" in raw:
        return "synthetic"
    if "soft" in raw or "heavy" in raw:
        return "wet"
    if "good" in raw or "firm" in raw or "fast" in raw or "dead" in raw:
        return "dry"
    m = re.search(r"\b(10|[1-9])\b", raw)
    if m:
        rating = int(m.group(1))
        return "wet" if rating >= 5 else "dry"
    return ""


def compute_meeting_bias(
    settled_races: List[Dict[str, Any]],
    current_track_condition: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Infer live current-meeting track bias from earlier finalized races at the same venue.
    Detects Dry (Good 1-4) <-> Wet (Soft 5-7 / Heavy 8-10) mid-meeting transitions and
    resets the intraday bias sample counter at the transition boundary so pre-rain dry bias
    never distorts wet-track races (or vice versa on drying tracks).
    """
    target_regime = _classify_surface_regime(current_track_condition)
    if not settled_races:
        return {
            "sample_size": 0,
            "pace_bias": "Neutral",
            "barrier_bias": "Neutral",
            "on_pace_wins": 0,
            "closer_wins": 0,
            "neutral_wins": 0,
            "inside_wins": 0,
            "outside_wins": 0,
            "surface_regime": target_regime or "unknown",
            "track_transition_reset": False,
            "summary": "No earlier settled races yet today.",
        }

    ordered = sorted(settled_races, key=lambda r: int(r.get("race_number") or 0))

    on_pace_wins = 0
    closer_wins = 0
    neutral_wins = 0
    inside_wins = 0
    outside_wins = 0
    valid_races = 0
    active_regime = ""
    transition_reset = False
    transition_note = ""

    for race in ordered:
        winner_meta, win_runner, field_sz = _resolve_race_winner(race)
        if winner_meta is None and win_runner is None:
            continue

        race_regime = _classify_surface_regime(
            race.get("track_condition"),
            race.get("track_condition_band"),
        )
        # Detect mid-meeting Dry <-> Wet transition and reset counters at boundary
        if (
            active_regime in ("dry", "wet")
            and race_regime in ("dry", "wet")
            and race_regime != active_regime
        ):
            on_pace_wins = 0
            closer_wins = 0
            neutral_wins = 0
            inside_wins = 0
            outside_wins = 0
            valid_races = 0
            transition_reset = True
            transition_note = f"Track shift ({active_regime.title()} -> {race_regime.title()}) reset at R{race.get('race_number') or '?'}; "
        if race_regime:
            active_regime = race_regime

        valid_races += 1

        win_bar = int((winner_meta or {}).get("barrier") or (win_runner or {}).get("barrier") or 0)
        if win_bar > 0:
            if win_bar <= max(3, field_sz // 3):
                inside_wins += 1
            elif win_bar >= max(6, int(field_sz * 0.65)):
                outside_wins += 1

        style_source = win_runner if win_runner is not None else (winner_meta or {})
        pace_bucket = classify_runner_pace_style(style_source)
        if pace_bucket == "on_pace":
            on_pace_wins += 1
        elif pace_bucket == "closer":
            closer_wins += 1
        else:
            neutral_wins += 1

    # If the upcoming race itself crossed a Dry <-> Wet boundary relative to the latest settled race, reset sample to 0
    if (
        valid_races > 0
        and active_regime in ("dry", "wet")
        and target_regime in ("dry", "wet")
        and target_regime != active_regime
    ):
        return {
            "sample_size": 0,
            "pace_bias": "Neutral",
            "barrier_bias": "Neutral",
            "on_pace_wins": 0,
            "closer_wins": 0,
            "neutral_wins": 0,
            "inside_wins": 0,
            "outside_wins": 0,
            "surface_regime": target_regime,
            "track_transition_reset": True,
            "summary": (
                f"Track surface shifted ({active_regime.title()} -> {target_regime.title()}: "
                f"{current_track_condition}); intraday bias sample reset to neutral."
            ),
        }

    if valid_races == 0:
        return {
            "sample_size": 0,
            "pace_bias": "Neutral",
            "barrier_bias": "Neutral",
            "on_pace_wins": 0,
            "closer_wins": 0,
            "neutral_wins": 0,
            "inside_wins": 0,
            "outside_wins": 0,
            "surface_regime": target_regime or active_regime or "unknown",
            "track_transition_reset": transition_reset,
            "summary": "No earlier settled races yet today.",
        }

    n = valid_races
    bias_min_wins = max(2, math.ceil(n * 0.6))
    if on_pace_wins >= bias_min_wins:
        pace_bias = "On-Pace"
    elif closer_wins >= bias_min_wins:
        pace_bias = "Swoopers"
    else:
        pace_bias = "Neutral"

    if inside_wins >= bias_min_wins:
        barrier_bias = "Inside"
    elif outside_wins >= bias_min_wins:
        barrier_bias = "Outside"
    else:
        barrier_bias = "Neutral"

    summary = (
        f"{transition_note}From {n} race(s): Pace={pace_bias} ({on_pace_wins} on-pace / {closer_wins} closers), "
        f"Rail/Draw={barrier_bias} ({inside_wins} inside / {outside_wins} wide)."
    )
    return {
        "sample_size": n,
        "pace_bias": pace_bias,
        "barrier_bias": barrier_bias,
        "on_pace_wins": on_pace_wins,
        "closer_wins": closer_wins,
        "neutral_wins": neutral_wins,
        "inside_wins": inside_wins,
        "outside_wins": outside_wins,
        "surface_regime": target_regime or active_regime or "unknown",
        "track_transition_reset": transition_reset,
        "summary": summary,
    }


def apply_progressive_meeting_bias(
    race: Dict[str, Any],
    earlier_finished_races: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Compute race's progressive intraday `meeting_bias` and update factor #4 (`current_meeting_bias`)
    on every scored runner strictly from earlier finished races (`race_number < current_race_number`),
    resetting across Dry <-> Wet mid-meeting transitions.
    Race 1 (or any race with 0 earlier finished races in the current surface regime) stays strictly neutral 5.0 / has_data=False.
    Does NOT alter pre-race win_selection / pricing / bets (display & factor attribution only).
    """
    curr_num = int(race.get("race_number") or 0)
    strictly_earlier = [
        r
        for r in earlier_finished_races
        if int(r.get("race_number") or 0) < curr_num
        and (
            bool(r.get("results"))
            or bool(r.get("official_top4"))
            or any(
                int(run.get("finishing_position") or 0) == 1
                for run in (r.get("scored_runners") or r.get("runners") or [])
                if isinstance(run, dict)
            )
        )
    ]
    curr_cond = race.get("track_condition") or race.get("track_condition_band")
    bias = compute_meeting_bias(strictly_earlier, current_track_condition=curr_cond)
    race["meeting_bias"] = bias

    scored_runners = race.get("scored_runners") or []
    field_size = max(len(scored_runners), 1)

    for runner in scored_runners:
        barrier = int(runner.get("barrier") or 0)
        barrier_pct = (barrier / field_size) if barrier > 0 else 0.5
        pace_bucket = classify_runner_pace_style(runner)
        is_leader = _is_leader_runner(runner)
        is_on_pace = pace_bucket == "on_pace"
        is_closer = pace_bucket == "closer"

        if bias["sample_size"] == 0:
            mb_score = NEUTRAL_SCORE
            mb_has_data = False
            mb_reason = (
                bias["summary"]
                if bias.get("track_transition_reset")
                else "No earlier settled races at this meeting yet."
            )
        else:
            sc = 5.0
            if bias["pace_bias"] == "On-Pace":
                sc += 2.0 if is_on_pace else (-1.4 if is_closer else 0.0)
            elif bias["pace_bias"] == "Swoopers":
                sc += 2.0 if is_closer else (-1.4 if is_leader else 0.0)
            if bias["barrier_bias"] == "Inside" and barrier_pct <= 0.4:
                sc += 1.0
            elif bias["barrier_bias"] == "Outside" and barrier_pct >= 0.6:
                sc += 1.0
            mb_score = clamp(sc)
            mb_has_data = True
            mb_reason = bias["summary"]

        for factor in runner.get("audit_23pt") or []:
            if factor.get("key") == "current_meeting_bias":
                factor["score"] = round(mb_score, 2)
                factor["has_data"] = mb_has_data
                factor["populated"] = mb_has_data
                factor["reason"] = mb_reason
                factor["weighted_points"] = round((mb_score / 10.0) * float(factor.get("weight") or 5.0), 3)
                break

    return bias


def _parse_rail_meters(rail_position: str) -> float:
    s = (rail_position or "").strip().lower()
    if not s or re.match(r"^true\b", s):
        return 0.0
    m = re.search(r"(?:\+\s*|out\s*\+?\s*)(\d+(?:\.\d+)?)\s*m\b", s)
    if not m:
        return 0.0
    val = float(m.group(1))
    return val if val <= 25.0 else 0.0


BAYESIAN_SR_PRIOR = 0.12
BAYESIAN_PR_PRIOR = 0.32
BAYESIAN_PRIOR_STARTS = 25.0
PICNIC_PRIZE_THRESHOLD = 15000.0


def bayesian_strike_rate(
    wins: int,
    starts: int,
    prior_sr: float = BAYESIAN_SR_PRIOR,
    k: float = BAYESIAN_PRIOR_STARTS,
) -> float:
    """Apply Empirical Bayes shrinkage toward prior_sr with pseudo-count k."""
    w = max(0.0, float(wins))
    s = max(0.0, float(starts))
    return (w + prior_sr * k) / (s + k)


def _extract_structured_runs(runner: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extract structured past-start dicts from `last_twenty_starts` (if list) first,
    then fall back to `past_performances` (if list of dicts).
    """
    raw_l20 = runner.get("last_twenty_starts")
    if isinstance(raw_l20, list):
        runs = [x for x in raw_l20 if isinstance(x, dict)]
        if runs:
            return runs
    raw_pp = runner.get("past_performances")
    if isinstance(raw_pp, list):
        runs = [x for x in raw_pp if isinstance(x, dict)]
        if runs:
            return runs
    return []


def _last_twenty_string(runner: Dict[str, Any]) -> str:
    raw_l20 = runner.get("last_twenty_starts")
    if isinstance(raw_l20, str):
        return raw_l20.strip()
    if isinstance(raw_l20, list):
        chars: List[str] = []
        for entry in raw_l20:
            if isinstance(entry, dict):
                pos = entry.get("position") or entry.get("finishing_position") or entry.get("finish_position")
                try:
                    p = int(pos)
                    if p > 0:
                        chars.append("0" if p >= 10 else str(p))
                except (TypeError, ValueError):
                    pass
            elif isinstance(entry, str) and entry.strip():
                chars.append(entry.strip()[0])
        return "".join(chars)
    return ""


def _parse_run_float(run: Dict[str, Any], *keys: str) -> Optional[float]:
    for k in keys:
        val = run.get(k)
        if val is not None and val != "":
            try:
                return float(val)
            except (TypeError, ValueError):
                pass
    return None


def _is_picnic_or_non_tab_run(run: Dict[str, Any]) -> bool:
    if run.get("is_picnic") or run.get("non_tab") or run.get("is_non_tab"):
        return True
    prize = _parse_run_float(run, "prize_money", "purse", "prizemoney", "total_prize_money")
    if prize is not None and 0.0 < prize < PICNIC_PRIZE_THRESHOLD:
        return True
    text_blob = " ".join(
        str(run.get(k) or "") for k in ("venue", "track", "race_name", "race_class", "class", "meeting_type")
    ).lower()
    if "picnic" in text_blob or "non-tab" in text_blob or "non tab" in text_blob:
        return True
    return False


def _score_structured_sectionals(runs: List[Dict[str, Any]]) -> Tuple[float, str]:
    """
    Score Adjusted Sectionals (#7) from structured past-run dicts, heavily penalizing:
      - beaten margins > 10.0L (and severe > 20.0L tail-offs)
      - last-place finishes in small fields (field_size <= 8)
      - non-TAB / picnic races (prize_money < $15,000)
    """
    recent = runs[:4]
    if not recent:
        return NEUTRAL_SCORE, "No prior starts recorded (debutant)."

    # Weight most-recent runs highest (index 0 = most recent if dated desc or default API order)
    dated = [r for r in recent if r.get("date") or r.get("meeting_date") or r.get("start_time")]
    if len(dated) == len(recent):
        recent = sorted(
            recent,
            key=lambda x: str(x.get("date") or x.get("meeting_date") or x.get("start_time") or ""),
            reverse=True,
        )

    weights = [1.5, 1.1, 0.8, 0.6][: len(recent)]
    pts = 0.0
    close_runs = 0
    severe_tail_offs = 0
    heavy_margin_runs = 0
    picnic_runs = 0
    small_field_lasts = 0
    worst_margin = 0.0

    for run, w in zip(recent, weights):
        pos_f = _parse_run_float(run, "position", "finishing_position", "finish_position")
        pos = int(pos_f) if pos_f is not None and pos_f > 0 else 6
        margin = _parse_run_float(run, "margin", "margin_length", "beaten_margin")
        field_sz_f = _parse_run_float(run, "field_size", "starters", "runners_count", "field_count")
        field_sz = int(field_sz_f) if field_sz_f is not None and field_sz_f > 0 else 0
        is_picnic = _is_picnic_or_non_tab_run(run)

        if pos == 1:
            run_sc = 9.5
        elif pos == 2:
            run_sc = 8.0
        elif pos == 3:
            run_sc = 7.0
        elif pos <= 5:
            run_sc = 5.5
        else:
            run_sc = max(2.0, 5.0 - (pos - 5) * 0.5)

        if pos > 1 and margin is not None:
            worst_margin = max(worst_margin, margin)
            if margin > 20.0:
                severe_tail_offs += 1
                run_sc = min(2.2, run_sc - 4.2)
            elif margin > 10.0:
                heavy_margin_runs += 1
                run_sc = min(3.6, run_sc - 2.5)
            elif margin <= 2.0:
                close_runs += 1
                run_sc = min(9.8, run_sc + 0.6)

        if field_sz > 0 and field_sz <= 8 and pos >= field_sz:
            small_field_lasts += 1
            run_sc = max(1.2, run_sc - 1.5)

        if is_picnic:
            picnic_runs += 1
            run_sc = min(4.4, run_sc - 1.2)

        pts += clamp(run_sc) * w

    score = clamp(pts / sum(weights))
    if close_runs >= 2 and severe_tail_offs == 0 and picnic_runs == 0:
        score = clamp(score + 0.7)

    # Strict anti-inflation cap: a >20L tail-off or picnic heavy defeat cannot score above neutral 5.0
    if severe_tail_offs > 0 or (picnic_runs > 0 and (heavy_margin_runs > 0 or small_field_lasts > 0)):
        score = min(score, 4.2)
    elif picnic_runs == len(recent):
        score = min(score, 4.5)

    flags: List[str] = []
    if severe_tail_offs > 0:
        flags.append(f"tail-off beaten {worst_margin:.1f}L")
    elif heavy_margin_runs > 0:
        flags.append(f"beaten >10L ({worst_margin:.1f}L)")
    if small_field_lasts > 0:
        flags.append(f"last in small field ({small_field_lasts}x)")
    if picnic_runs > 0:
        flags.append(f"picnic/non-TAB (<$15k) x{picnic_runs}")
    if close_runs >= 2 and not flags:
        flags.append(f"tight margins in {close_runs} of last {len(recent)} runs")

    suffix = f" ({'; '.join(flags)})." if flags else "."
    start_lbl = "start" if len(recent) == 1 else "starts"
    return score, f"Form ({len(recent)} recent {start_lbl}) rated {score:.1f}/10{suffix}"


def _score_structured_ctd(runs: List[Dict[str, Any]]) -> Tuple[float, str]:
    """
    Score Class, Track & Distance (#19) from structured runs with discounts for non-TAB/picnic
    purses (< $15,000), beaten margins > 10L / > 20L, and last-place finishes in small fields.
    """
    if not runs:
        return NEUTRAL_SCORE, "Unraced debutant — neutral class/distance baseline."

    eff_wins = 0.0
    eff_places = 0.0
    raw_wins = 0
    raw_places = 0
    starts = 0
    picnic_count = 0
    tail_off_penalty = 0.0
    has_recent_severe_tail_off = False

    for idx, run in enumerate(runs):
        pos_f = _parse_run_float(run, "position", "finishing_position", "finish_position")
        if pos_f is None or pos_f <= 0:
            continue
        pos = int(pos_f)
        starts += 1
        is_picnic = _is_picnic_or_non_tab_run(run)
        if is_picnic:
            picnic_count += 1
        class_weight = 0.25 if is_picnic else 1.0

        if pos == 1:
            raw_wins += 1
            raw_places += 1
            eff_wins += class_weight
            eff_places += class_weight
        elif pos in (2, 3):
            raw_places += 1
            eff_places += class_weight

        margin = _parse_run_float(run, "margin", "margin_length", "beaten_margin")
        field_sz_f = _parse_run_float(run, "field_size", "starters", "runners_count", "field_count")
        field_sz = int(field_sz_f) if field_sz_f is not None and field_sz_f > 0 else 0

        if pos > 1 and margin is not None:
            if margin > 20.0:
                tail_off_penalty += 1.4 if idx < 3 else 0.6
                if idx < 3:
                    has_recent_severe_tail_off = True
            elif margin > 10.0:
                tail_off_penalty += 0.6 if idx < 3 else 0.3
        if field_sz > 0 and field_sz <= 8 and pos >= field_sz:
            tail_off_penalty += 0.7 if idx < 3 else 0.3

    if starts == 0:
        return NEUTRAL_SCORE, "Unraced debutant — neutral class/distance baseline."

    win_rate = eff_wins / starts
    place_rate = eff_places / starts
    score = clamp(4.2 + win_rate * 10.0 + place_rate * 3.5 - min(3.0, tail_off_penalty))
    if has_recent_severe_tail_off or (picnic_count > 0 and picnic_count >= starts / 2.0):
        score = min(score, 4.5)

    notes: List[str] = []
    if picnic_count > 0:
        notes.append(f"{picnic_count} picnic/non-TAB")
    if tail_off_penalty > 0:
        notes.append("margin/small-field penalty")
    extra = f" [{', '.join(notes)}]" if notes else ""
    start_lbl = "start" if starts == 1 else "starts"
    return score, f"{raw_wins}W-{raw_places - raw_wins}P from {starts} recent {start_lbl}{extra}."


def _recent_form_score(last_twenty: str) -> Tuple[float, str]:
    """Score finishing string like '06x516x551' (rightmost = most recent)."""
    cleaned = re.sub(r"[^0-9xX]", "", last_twenty or "")
    runs = [ch for ch in cleaned if ch.isdigit()]
    if not runs:
        return NEUTRAL_SCORE, "No prior starts recorded (debutant)."
    recent = runs[-4:]
    pts = 0.0
    weights = [0.6, 0.8, 1.1, 1.5][-len(recent):]
    for ch, w in zip(recent, weights):
        pos = 10 if ch == "0" else int(ch)
        if pos == 1:
            pts += 9.5 * w
        elif pos == 2:
            pts += 8.0 * w
        elif pos == 3:
            pts += 7.0 * w
        elif pos <= 5:
            pts += 5.5 * w
        else:
            pts += max(2.0, 5.0 - (pos - 5) * 0.5) * w
    score = clamp(pts / sum(weights))
    return score, f"Recent starts '{last_twenty[-6:]}' rated {score:.1f}/10."


def _days_between_iso(older_iso: Optional[str], race_date_str: str) -> Optional[int]:
    if not older_iso or not race_date_str:
        return None
    try:
        d1 = datetime.strptime(older_iso[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        d2 = datetime.strptime(race_date_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        delta = (d2 - d1).days
        return delta if delta > 0 else None
    except Exception:
        return None


def _last_run_info(past_perfs: List[Dict[str, Any]], race_date_str: str) -> Tuple[Optional[int], Optional[str]]:
    """Return (days_since_last_run, last_run_iso_date) from official non-trial pre-race runs."""
    if not past_perfs:
        return None, None
    min_delta: Optional[int] = None
    best_date: Optional[str] = None
    for pp in past_perfs:
        if not isinstance(pp, dict):
            continue
        # Skip trial runs when measuring days since last official race start
        cls = " ".join(str(pp.get(k) or "") for k in ("race_type", "type", "class", "race_class", "name")).lower()
        if "trial" in cls or "jumpout" in cls or "jump-out" in cls or bool(pp.get("is_trial")):
            continue
        rd = _parse_run_iso_date(pp)
        delta = _days_between_iso(rd, race_date_str)
        if delta is not None and (min_delta is None or delta < min_delta):
            min_delta = delta
            best_date = rd
    return min_delta, best_date


def _days_since_last_run(past_perfs: List[Dict[str, Any]], race_date_str: str) -> Optional[int]:
    return _last_run_info(past_perfs, race_date_str)[0]


def _days_since_last_trial(trials: List[Dict[str, Any]], race_date_str: str) -> Optional[int]:
    """Return days since the most recent pre-race barrier trial / jumpout (strictly < race_date_str)."""
    if not trials:
        return None
    min_delta: Optional[int] = None
    for tr in trials:
        if not isinstance(tr, dict):
            continue
        rd = _parse_run_iso_date(tr)
        delta = _days_between_iso(rd, race_date_str)
        if delta is not None and (min_delta is None or delta < min_delta):
            min_delta = delta
    return min_delta


def _extract_rss_trial_snippet(news_intel: str, runner_name: str) -> Optional[str]:
    """Extract a pre-cutoff RSS jumpout/trial mention specifically tied to runner_name."""
    text = (news_intel or "").strip()
    name = (runner_name or "").strip()
    if not text or len(name) < 3:
        return None
    name_pat = re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE)
    if not name_pat.search(text):
        return None
    trial_pat = re.compile(r"\b(?:jumpout|jump-out|jumpouts|trial|trials|trialled|trialing|barrier trial|hitout|hit-out)\b", re.IGNORECASE)
    # Inspect individual lines/articles first, then sentences around runner_name
    for line in re.split(r"[\r\n]+", text):
        if name_pat.search(line) and trial_pat.search(line):
            for sent in re.split(r"(?<=[.!?])\s+", line.strip()):
                if name_pat.search(sent) and trial_pat.search(sent):
                    return sent.strip()[:160]
            return line.strip()[:160]
    return None


def _venue_tier_priors(tier: str) -> Tuple[float, float]:
    """Return (prior_sr, prior_pr) calibrated by Australian meeting tier for Empirical Bayes shrinkage."""
    t = (tier or "").strip().lower()
    if "metro" in t:
        return 0.11, 0.30
    if "country" in t:
        return 0.13, 0.34
    return BAYESIAN_SR_PRIOR, BAYESIAN_PR_PRIOR


def _extract_jockey_tier_stats(
    runner: Dict[str, Any],
    j_stats: Dict[str, Any],
    jockey_perfs: List[Dict[str, Any]],
    tier_lbl: str,
) -> Optional[Tuple[int, int, int, str]]:
    """
    Extract (starts, wins, places, source_label) for a jockey's venue-tier strike rate fallback
    when they have < 5 starts at the specific course.
    """
    tier_key = (tier_lbl or "Provincial").strip().lower()
    tier_aliases = (
        ("metro", "metropolitan", "city")
        if "metro" in tier_key
        else (("country", "country_feature", "regional") if "country" in tier_key else ("provincial", "prov"))
    )

    def _unpack_stat_dict(d: Any) -> Optional[Tuple[int, int, int]]:
        if not isinstance(d, dict):
            return None
        s = int(d.get("number_of_starts") or d.get("starts") or 0)
        if s <= 0:
            return None
        w = int(d.get("number_of_wins") or d.get("wins") or 0)
        p_exp = int(d.get("number_of_placings") or d.get("places") or 0)
        p_parts = w + int(d.get("number_of_seconds") or 0) + int(d.get("number_of_thirds") or 0)
        p = max(p_parts, p_exp, w)
        return s, w, p

    # 1) Explicit runner-level jockey_tier_stats or j_stats[tier]
    explicit_tier = runner.get("jockey_tier_stats")
    if isinstance(explicit_tier, dict):
        # Could be directly {starts, wins, ...} or nested by tier name
        direct = _unpack_stat_dict(explicit_tier)
        if direct:
            return direct[0], direct[1], direct[2], f"{tier_lbl}-tier"
        for tk in tier_aliases:
            for k, v in explicit_tier.items():
                if tk in str(k).lower():
                    unpacked = _unpack_stat_dict(v)
                    if unpacked:
                        return unpacked[0], unpacked[1], unpacked[2], f"{tier_lbl}-tier"

    if isinstance(j_stats, dict):
        for tk in tier_aliases:
            for k, v in j_stats.items():
                if tk in str(k).lower():
                    unpacked = _unpack_stat_dict(v)
                    if unpacked:
                        return unpacked[0], unpacked[1], unpacked[2], f"{tier_lbl}-tier"

    # 2) Tier-filtered rides in jockey_past_performances
    tier_rides = [
        jp
        for jp in (jockey_perfs or [])
        if isinstance(jp, dict)
        and any(tk in str(jp.get("tier") or jp.get("meeting_tier") or jp.get("track_tier") or "").lower() for tk in tier_aliases)
    ]
    if tier_rides:
        ts = len(tier_rides)
        tw = sum(1 for jp in tier_rides if int(jp.get("position") or 99) == 1)
        tp = sum(1 for jp in tier_rides if int(jp.get("position") or 99) <= 3)
        return ts, tw, tp, f"{tier_lbl}-tier"

    # 3) Ladbrokes jockey last_50_starts / season / career fallback calibrated with tier-specific Bayesian prior
    if isinstance(j_stats, dict):
        for key, lbl in (("last_50_starts", f"{tier_lbl}-tier L50"), ("season", f"{tier_lbl}-tier season"), ("career", f"{tier_lbl}-tier career"), ("overall", f"{tier_lbl}-tier overall")):
            unpacked = _unpack_stat_dict(j_stats.get(key))
            if unpacked:
                return unpacked[0], unpacked[1], unpacked[2], lbl

    return None


def _count_recent_starts_in_window(past_perfs: List[Dict[str, Any]], race_date_str: str, window_days: int = 45) -> int:
    """Count official pre-race starts occurring strictly within (0, window_days] days before race_date_str."""
    count = 0
    for pp in past_perfs:
        if not isinstance(pp, dict):
            continue
        cls = " ".join(str(pp.get(k) or "") for k in ("race_type", "type", "class", "race_class", "name")).lower()
        if "trial" in cls or "jumpout" in cls or "jump-out" in cls or bool(pp.get("is_trial")):
            continue
        rd = _parse_run_iso_date(pp)
        delta = _days_between_iso(rd, race_date_str)
        if delta is not None and 1 <= delta <= window_days:
            count += 1
    return count


def _trailing_runs_since_spell(last_twenty: str) -> int:
    """Count consecutive recent starts since the most recent spell ('x') in last_twenty_starts string."""
    cleaned = re.sub(r"[^0-9xX]", "", last_twenty or "").lower()
    if not cleaned:
        return 0
    if cleaned.endswith("x"):
        return 0
    tail = cleaned.rsplit("x", 1)[-1]
    return sum(1 for ch in tail if ch.isdigit())


def attach_enrichment_to_runners(
    runners: List[Dict[str, Any]],
    trials_by_horse: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    pre_stewards_by_horse: Optional[Dict[str, Dict[str, List[str]]]] = None,
    blog_notes_by_horse: Optional[Dict[str, List[str]]] = None,
    nsw_freefields_checked: bool = False,
) -> None:
    """Attach zero-key NSW FreeFields trials, Pre-Stewards/vet notes, and Ladbrokes blog notes to runners."""
    trials_by_horse = trials_by_horse or {}
    pre_stewards_by_horse = pre_stewards_by_horse or {}
    blog_notes_by_horse = blog_notes_by_horse or {}

    for r in runners:
        norm = normalize_horse_name(r.get("name") or "")
        if not norm:
            continue
        if nsw_freefields_checked:
            r["nsw_freefields_checked"] = True

        if norm in trials_by_horse:
            existing_t = list(r.get("trial_runs") or [])
            r["trial_runs"] = trials_by_horse[norm][:3] + existing_t

        ps = pre_stewards_by_horse.get(norm)
        if ps:
            r["stewards_notes"] = list(dict.fromkeys((r.get("stewards_notes") or []) + (ps.get("stewards_notes") or [])))[:4]
            r["vet_notes"] = list(dict.fromkeys((r.get("vet_notes") or []) + (ps.get("vet_notes") or [])))[:3]
            r["vet_clean_notes"] = list(dict.fromkeys((r.get("vet_clean_notes") or []) + (ps.get("vet_clean_notes") or [])))[:3]
            if ps.get("trial_notes"):
                r["stewards_trial_notes"] = ps["trial_notes"][:2]

        bn = blog_notes_by_horse.get(norm)
        if bn:
            r["blog_notes"] = bn[:2]


def score_race_23pt(
    race: Dict[str, Any],
    track_meta: Dict[str, Any],
    weather: Dict[str, Any],
    meeting_bias: Optional[Dict[str, Any]] = None,
    youtube_transcript: str = "",
    weights_cfg: Optional[Dict[str, Any]] = None,
    news_intel: str = "",
    youtube_runner_sentiments: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Score every non-scratched runner across all 25 factors deterministically.
    Missing text fields (stewards, trials, injury/vet, commentary, YouTube, turf press) strictly get 5.0 / 'No data available'.
    """
    weights_cfg = weights_cfg or load_factor_weights()
    factors_meta = weights_cfg["factors"]
    total_weight = sum(f["weight"] for f in factors_meta) or 100.0

    meeting_bias = meeting_bias or {"sample_size": 0, "pace_bias": "Neutral", "barrier_bias": "Neutral"}
    active_runners = [r for r in (race.get("runners") or []) if not r.get("is_scratched")]
    if not active_runners:
        return []

    field_size = len(active_runners)
    avg_weight = sum(float(r.get("weight_carried") or 57.0) for r in active_runners) / field_size
    rail_m = _parse_rail_meters(race.get("rail_position") or "True")
    track_cond_band = race.get("track_condition_band") or "Good"
    distance = int(race.get("distance") or 1200)
    home_straight = int(race.get("track_home_straight") or track_meta.get("home_straight_m") or 350)
    headwind_kmh = float(weather.get("headwind_kmh") or 0.0)
    rain_mm = float(weather.get("rain_expected_mm") or 0.0)
    race_date = race.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    race_comment = (race.get("race_comment") or "").strip()

    # Count leaders to gauge expected race tempo
    leader_count = sum(
        1 for r in active_runners if any(k in (r.get("speedmap_label") or "").lower() for k in ("lead", "front"))
    )

    # Race-level scratching deduction context (official Tattersalls win deductions + book-ratio cross-check)
    ded_ctx = compute_race_market_deduction_context(
        active_runners,
        race.get("scratched_runners") or [],
    )
    field_deduction_ratio = float(ded_ctx["book_ratio"])

    scored_runners: List[Dict[str, Any]] = []
    for r in active_runners:
        barrier = int(r.get("barrier") or 0)
        barrier_pct = (barrier / max(field_size, 1)) if barrier > 0 else 0.5
        sm_label = (r.get("speedmap_label") or "").lower()
        pace_bucket = classify_runner_pace_style(r)
        is_leader = _is_leader_runner(r)
        is_on_pace = pace_bucket == "on_pace"
        is_closer = pace_bucket == "closer"
        sire_l = (r.get("sire") or "").lower()
        jockey_l = (r.get("jockey") or "").lower()
        trainer_l = (r.get("trainer") or "").lower()
        gear = (r.get("gear") or "").strip()
        # Strict historical lookahead guard: drop any structured past run or trial with start_date >= race_date
        raw_past_perfs = r.get("past_performances") or []
        past_perfs = filter_runs_before_date(raw_past_perfs, race_date) if isinstance(raw_past_perfs, list) else []
        raw_l20_field = r.get("last_twenty_starts")
        filtered_l20_list = filter_runs_before_date(raw_l20_field, race_date) if isinstance(raw_l20_field, list) else []
        r_filtered = dict(r)
        r_filtered["past_performances"] = past_perfs
        if isinstance(raw_l20_field, list):
            r_filtered["last_twenty_starts"] = filtered_l20_list

        all_pre_race_structured = _extract_structured_runs(r_filtered)
        # Separate barrier trials/jumpouts from official race starts for sectionals vs trial scoring
        detected_trials_from_runs = [
            run for run in all_pre_race_structured
            if any(
                kw in " ".join(str(run.get(k) or "") for k in ("race_type", "type", "class", "race_class", "name", "description")).lower()
                for kw in ("trial", "jumpout", "jump-out", "barrier")
            )
            or bool(run.get("is_trial"))
        ]
        structured_runs = [run for run in all_pre_race_structured if run not in detected_trials_from_runs]
        last_twenty = _last_twenty_string(r_filtered)
        jockey_perfs = r.get("jockey_past_performances") or []

        fluc = compute_market_fluc(
            float(r.get("opening_win") or 0.0),
            float(r.get("live_win") or 0.0),
            deduction_ratio=field_deduction_ratio,
            total_win_deduction_cents=ded_ctx["total_win_deduction"],
            effective_deduction_cents=ded_ctx["effective_deduction_cents"],
            deduction_already_in_open=ded_ctx["deduction_already_in_open"],
        )

        audit: Dict[str, Dict[str, Any]] = {}

        # 1. Weather & Ground Forecast
        wet_track = track_cond_band in ("Soft", "Heavy") or rain_mm >= 4.0
        wet_sire_match = any(s in sire_l for s in WET_SIRES)
        if wet_track:
            w_score = 7.2 if wet_sire_match else 5.2
            w_reason = (
                f"{track_cond_band} ground ({rain_mm:.1f}mm forecast) suits wet-track sire {r.get('sire') or 'profile'}."
                if wet_sire_match
                else f"{track_cond_band} surface ({rain_mm:.1f}mm forecast); neutral wet-ground baseline."
            )
        else:
            w_score = 5.8 if track_cond_band == "Good" else 5.4
            w_reason = f"{track_cond_band} conditions ({weather.get('summary') or 'dry'})."
        audit["weather_ground"] = {"score": clamp(w_score), "has_data": True, "reason": w_reason}

        # 2. Rail Placement
        if rail_m >= 5.0:
            if is_on_pace and barrier_pct <= 0.5:
                rail_score = 7.4
                rail_reason = f"Rail out +{rail_m:.0f}m favours handy profile from barrier {barrier}."
            elif is_closer and barrier_pct > 0.65:
                rail_score = 3.8
                rail_reason = f"Rail out +{rail_m:.0f}m makes wide backmarker pattern tougher."
            else:
                rail_score = 5.2
                rail_reason = f"Rail out +{rail_m:.0f}m; moderate inside/on-pace lean."
        else:
            rail_score = 5.6 if barrier_pct <= 0.45 else 5.0
            rail_reason = f"Rail {race.get('rail_position') or 'True'} provides fair surface."
        audit["rail_placement"] = {"score": clamp(rail_score), "has_data": True, "reason": rail_reason}

        # 3. Wind Speed & Direction Impact
        audit["wind_impact"] = compute_wind_impact_audit(r, weather)

        # 4. Current Meeting Track Bias
        if meeting_bias.get("sample_size", 0) == 0:
            audit["current_meeting_bias"] = {"score": NEUTRAL_SCORE, "has_data": False, "reason": "No earlier settled races at this meeting yet."}
        else:
            mb_score = 5.0
            if meeting_bias.get("pace_bias") == "On-Pace":
                mb_score += 2.0 if is_on_pace else (-1.4 if is_closer else 0.0)
            elif meeting_bias.get("pace_bias") == "Swoopers":
                mb_score += 2.0 if is_closer else (-1.4 if is_leader else 0.0)
            if meeting_bias.get("barrier_bias") == "Inside" and barrier_pct <= 0.4:
                mb_score += 1.0
            elif meeting_bias.get("barrier_bias") == "Outside" and barrier_pct >= 0.6:
                mb_score += 1.0
            audit["current_meeting_bias"] = {"score": clamp(mb_score), "has_data": True, "reason": meeting_bias.get("summary", "")}

        # 5. Historical Race & Track Bias
        if home_straight <= 300:
            hb_score = 7.0 if is_on_pace else (3.8 if is_closer else 5.2)
            hb_reason = f"Tight {home_straight}m straight favours on-pace profiles."
        elif home_straight >= 410:
            hb_score = 6.2 if not is_leader else 5.3
            hb_reason = f"Long {home_straight}m straight gives all runners a fair chance."
        else:
            hb_score = 5.6 if is_on_pace else 5.1
            hb_reason = track_meta.get("historical_bias", "Standard fair Australian circuit.")
        audit["historical_track_bias"] = {"score": clamp(hb_score), "has_data": True, "reason": hb_reason}

        # 7. Adjusted Sectionals (structured last_twenty_starts / past_performances first, then string fallback)
        if structured_runs:
            sec_score, sec_reason = _score_structured_sectionals(structured_runs)
            sec_has_data = True
        else:
            sec_score, sec_reason = _recent_form_score(last_twenty)
            sec_has_data = bool(last_twenty)
        audit["adjusted_sectionals"] = {"score": sec_score, "has_data": sec_has_data, "reason": sec_reason}

        # Pre-compute last official race date & days_since BEFORE #8 recent_trials so trials strictly
        # filter to post-last-race & <= 60d recency (never scoring stale trials from a previous prep!).
        days_since, last_run_date = _last_run_info(structured_runs or past_perfs, race_date)
        if days_since is None:
            stored_lrd = str(r.get("last_run_date") or "").strip()[:10]
            if stored_lrd:
                stored_delta = _days_between_iso(stored_lrd, race_date)
                if stored_delta is not None and stored_delta > 0:
                    days_since = stored_delta
                    last_run_date = stored_lrd
        if days_since is None and isinstance(r.get("recent_history"), list):
            for _rh in r["recent_history"]:
                if isinstance(_rh, dict) and _rh.get("type") == "race" and _rh.get("date"):
                    _rh_d = str(_rh["date"]).strip()[:10]
                    _rh_delta = _days_between_iso(_rh_d, race_date)
                    if _rh_delta is not None and _rh_delta > 0:
                        days_since = _rh_delta
                        last_run_date = _rh_d
                        break
        if days_since is None and r.get("days_since_last_run") is not None:
            try:
                stored_ds = int(r["days_since_last_run"])
                if stored_ds > 0:
                    days_since = stored_ds
            except (TypeError, ValueError):
                pass
        if not last_run_date and r.get("last_run_date"):
            last_run_date = str(r.get("last_run_date") or "").strip()[:10] or None

        # 8. Recent Trials & Jumpouts (strictly post-last-race & <= 60d recency; real jumpout vs trial wording)
        raw_trials = filter_runs_before_date(r.get("trial_runs") or [], race_date)
        all_trials = list(raw_trials)
        for dt_run in detected_trials_from_runs:
            if dt_run not in all_trials:
                all_trials.append(dt_run)
        # Sort trials newest-first when dates exist
        all_trials.sort(key=lambda tr: _parse_run_iso_date(tr) or "", reverse=True)

        trials: List[Dict[str, Any]] = []
        had_older_or_pre_race_trial = False
        for tr in all_trials:
            tr_iso = _parse_run_iso_date(tr)
            tr_days = _days_between_iso(tr_iso, race_date) if tr_iso else None
            if tr_days is not None and tr_days > 60:
                had_older_or_pre_race_trial = True
                continue
            if tr_iso and last_run_date and tr_iso <= last_run_date:
                had_older_or_pre_race_trial = True
                continue
            if tr_days is not None and days_since is not None and tr_days >= days_since:
                had_older_or_pre_race_trial = True
                continue
            trials.append(tr)

        blog_notes = r.get("blog_notes") or []
        blog_trial_hit = next((b for b in blog_notes if "trial" in b.lower() or "jumpout" in b.lower() or "jump-out" in b.lower()), None)
        form_comment_text = (r.get("form_comment") or "").strip()
        race_preview_text = (r.get("race_preview_note") or "").strip()
        combined_preview_text = f"{form_comment_text} {race_preview_text}".strip()
        preview_trial_hit = bool(
            combined_preview_text
            and re.search(r"\b(?:trial|trials|trialled|jumpout|jump-out|jumpouts)\b", combined_preview_text, re.IGNORECASE)
        )
        stewards_trial_notes = r.get("stewards_trial_notes") or []
        rss_trial_hit = _extract_rss_trial_snippet(news_intel, r.get("name") or "")
        nsw_checked = bool(r.get("nsw_freefields_checked"))
        has_recent_cleared_trial = False

        if trials:
            t0 = trials[0]
            t_pos = int(t0.get("position") or t0.get("finishing_position") or t0.get("finish_position") or 5)
            t_margin_raw = t0.get("margin") if t0.get("margin") is not None else t0.get("margin_length")
            t_margin: Optional[float] = None
            if t_margin_raw is not None:
                try:
                    mv = float(t_margin_raw)
                    # Never treat defaulted 0.0L as a real margin for non-winning trials/jumpouts (finish_pos > 1)
                    if mv > 0.0 or t_pos == 1:
                        t_margin = mv
                except (TypeError, ValueError):
                    t_margin = None
            t_venue_raw = t0.get("venue") or t0.get("track") or r.get("state") or "AUS"
            t_venue = expand_track_code(t_venue_raw)
            t_kind_str = f"{t0.get('kind') or ''} {t0.get('source') or ''}".lower()
            is_jumpout = "jump" in t_kind_str
            trial_lbl = "jumpout" if is_jumpout else "barrier trial"
            trial_plural = "jumpout(s)" if is_jumpout else "trial(s)"
            t_iso = _parse_run_iso_date(t0)
            t_days = _days_between_iso(t_iso, race_date)
            t_date = t_iso or t0.get("date") or "recent"
            recency_adj = 0.3 if (t_days is not None and t_days <= 28) else 0.0
            has_recent_cleared_trial = True
            recency_lbl = f", {t_days}d ago" if t_days is not None else ""
            margin_lbl = f", {t_margin:.1f}L margin" if t_margin is not None else ""

            if t_pos == 1:
                t_score = 8.4 + recency_adj
                t_reason = f"Won {t_venue} {trial_lbl} ({t_date}{recency_lbl}) cleanly ({len(trials)} recent {trial_plural})."
            elif t_pos == 2:
                t_score = ((7.4 if t_margin <= 1.5 else 6.8) if t_margin is not None else 7.1) + recency_adj
                t_reason = f"2nd in {t_venue} {trial_lbl} ({t_date}{recency_lbl}{margin_lbl})."
            elif t_pos == 3:
                t_score = ((6.4 if t_margin <= 2.5 else 5.8) if t_margin is not None else 6.1) + recency_adj
                t_reason = f"3rd in {t_venue} {trial_lbl} ({t_date}{recency_lbl}{margin_lbl})."
            else:
                t_score = ((4.9 if t_margin <= 4.0 else 4.3) if t_margin is not None else 4.7) + recency_adj
                t_margin_short = f", {t_margin:.1f}L" if t_margin is not None else ""
                t_reason = f"Finished {t_pos}th in {t_venue} {trial_lbl} ({t_date}{recency_lbl}{t_margin_short})."
            audit["recent_trials"] = {"score": clamp(t_score), "has_data": True, "populated": True, "reason": t_reason}
        elif had_older_or_pre_race_trial:
            audit["recent_trials"] = {
                "score": NEUTRAL_SCORE,
                "has_data": False,
                "populated": False,
                "reason": "No trial/jumpout since last race.",
            }
        elif preview_trial_hit:
            has_recent_cleared_trial = True
            pt_l = combined_preview_text.lower()
            if any(k in pt_l for k in ("won a", "won the", "winning a", "trial win", "jumpout win", "winning trial", "winning jumpout", "sharp trial", "impressive trial", "impressed", "won recent trial", "won a jumpout", "sharp jumpout")):
                pt_sc = 7.8
            elif any(k in pt_l for k in ("second", "2nd", "third", "3rd", "placed", "better in the latest trial", "trialled well", "good trial", "nice trial", "solid trial", "sticks from the trial")):
                pt_sc = 7.0
            elif any(k in pt_l for k in ("quiet trial", "soft trial", "unplaced")):
                pt_sc = 5.3
            else:
                pt_sc = 6.3
            audit["recent_trials"] = {
                "score": clamp(pt_sc),
                "has_data": True,
                "populated": True,
                "reason": f"Pre-race trial/jumpout note: {combined_preview_text[:130]}",
            }
        elif rss_trial_hit:
            has_recent_cleared_trial = True
            rt_l = rss_trial_hit.lower()
            if any(k in rt_l for k in ("won", "win", "flies", "sharp", "impressive", "impressed", "dominant", "bolt", "brilliant")):
                rt_sc = 7.5
            elif any(k in rt_l for k in ("second", "2nd", "third", "3rd", "placed", "good", "nice", "solid", "well")):
                rt_sc = 6.8
            elif any(k in rt_l for k in ("quiet", "soft", "unplaced", "plain")):
                rt_sc = 5.3
            else:
                rt_sc = 6.4
            audit["recent_trials"] = {
                "score": clamp(rt_sc),
                "has_data": True,
                "populated": True,
                "reason": f"Pre-race Turf Press trial/jumpout: {rss_trial_hit[:120]}",
            }
        elif blog_trial_hit:
            has_recent_cleared_trial = True
            audit["recent_trials"] = {
                "score": 6.8,
                "has_data": True,
                "populated": True,
                "reason": f"Ladbrokes preview trial note: {blog_trial_hit[:120]}",
            }
        elif stewards_trial_notes:
            st_t = stewards_trial_notes[0]
            has_recent_cleared_trial = "has trial" in st_t.lower()
            sc = 5.6 if has_recent_cleared_trial else 4.4
            audit["recent_trials"] = {"score": sc, "has_data": True, "populated": True, "reason": st_t[:130]}
        elif nsw_checked:
            audit["recent_trials"] = {
                "score": NEUTRAL_SCORE,
                "has_data": True,
                "populated": False,
                "reason": "Checked Racing NSW FreeFields (21d): no recent barrier trial (neutral 5.0).",
            }
        else:
            audit["recent_trials"] = {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}

        # 17. Pedigree & Sire/Dam Suitability
        if not sire_l:
            audit["pedigree_suitability"] = {"score": NEUTRAL_SCORE, "has_data": False, "reason": NO_DATA_LABEL}
        else:
            ped_score = 5.4
            ped_notes = []
            if distance <= 1200 and any(s in sire_l for s in SPRINT_SIRES):
                ped_score += 2.0
                ped_notes.append("proven sprint sire")
            elif distance >= 1600 and any(s in sire_l for s in STAYING_SIRES):
                ped_score += 2.2
                ped_notes.append("proven staying sire")
            if wet_track and wet_sire_match:
                ped_score += 1.2
                ped_notes.append("wet-track progeny affinity")
            reason = f"{r.get('sire')} x {r.get('dam') or 'Dam'}" + (f" ({', '.join(ped_notes)})." if ped_notes else " — neutral distance/ground fit.")
            audit["pedigree_suitability"] = {"score": clamp(ped_score), "has_data": True, "reason": reason}

        # 13. Jockey Recent Form (Bayesian shrinkage: 12% prior, k=25 pseudo-starts; centered at 5.0 prior intercept)
        j_stats = r.get("jockey_stats") or {}
        last50 = j_stats.get("last_50_starts") if isinstance(j_stats, dict) else None
        j_score = NEUTRAL_SCORE
        raw_j_disp = normalize_person_name(str(r.get("jockey") or "").strip())
        is_unknown_jockey = (not raw_j_disp) or raw_j_disp.lower() in ("unknown", "tba", "tbc", "not notified", "none", "n/a")
        j_reason = f"Jockey: {raw_j_disp}" if not is_unknown_jockey else "Rider not yet declared (neutral 5.0)."
        if is_unknown_jockey:
            j_score = NEUTRAL_SCORE
        elif isinstance(last50, dict) and int(last50.get("number_of_starts") or 0) > 0:
            st = int(last50["number_of_starts"])
            w = int(last50.get("number_of_wins") or 0)
            p = w + int(last50.get("number_of_seconds") or 0) + int(last50.get("number_of_thirds") or 0)
            raw_sr = w / st
            bayes_sr = bayesian_strike_rate(w, st)
            bayes_pr = bayesian_strike_rate(p, st, prior_sr=BAYESIAN_PR_PRIOR)
            j_score = clamp(
                NEUTRAL_SCORE
                + (bayes_sr - BAYESIAN_SR_PRIOR) * 18.0
                + (bayes_pr - BAYESIAN_PR_PRIOR) * 3.5
                + (0.6 if any(ej in jockey_l for ej in ELITE_JOCKEYS) else 0.0)
            )
            j_reason += f" ({w}W/{p}P from {st} rides, {raw_sr*100:.0f}% raw → {bayes_sr*100:.1f}% Bayes SR)."
        elif any(ej in jockey_l for ej in ELITE_JOCKEYS):
            j_score = clamp(NEUTRAL_SCORE + 1.4)
            j_reason += " (top metro strike-rate rider)."
        elif jockey_perfs:
            st = len(jockey_perfs)
            wins = sum(1 for jp in jockey_perfs if isinstance(jp, dict) and int(jp.get("position") or 99) == 1)
            places = sum(1 for jp in jockey_perfs if isinstance(jp, dict) and int(jp.get("position") or 99) <= 3)
            bayes_sr = bayesian_strike_rate(wins, st)
            bayes_pr = bayesian_strike_rate(places, st, prior_sr=BAYESIAN_PR_PRIOR)
            j_score = clamp(
                NEUTRAL_SCORE
                + (bayes_sr - BAYESIAN_SR_PRIOR) * 12.0
                + (bayes_pr - BAYESIAN_PR_PRIOR) * 2.0
            )
            j_reason += f" ({wins}W/{places}P in {st} tracked rides, {bayes_sr*100:.1f}% Bayes SR)."
        else:
            j_reason += " (standard riding profile)."
        audit["jockey_form"] = {"score": clamp(j_score), "has_data": not is_unknown_jockey, "reason": j_reason}

        # 16. Trainer / Jockey-Trainer Partnership Form (Bayesian shrinkage: 12% prior, k=25; centered at 5.0 prior intercept)
        # Note: Ladbrokes `jockey_stats.trainer` measures booked jockey–trainer combo starts (not trainer overall L50).
        tr_combo = j_stats.get("trainer") if isinstance(j_stats, dict) else None
        t_score = NEUTRAL_SCORE
        if is_unknown_jockey:
            t_score = NEUTRAL_SCORE
            t_reason = (
                f"Stable: {r.get('trainer')} (rider not yet declared; neutral 5.0)."
                if r.get("trainer")
                else "Rider and trainer partnership pending (neutral 5.0)."
            )
        elif isinstance(tr_combo, dict) and int(tr_combo.get("number_of_starts") or 0) >= 5:
            tst = int(tr_combo["number_of_starts"])
            tw = int(tr_combo.get("number_of_wins") or 0)
            tp_minor = int(tr_combo.get("number_of_seconds") or 0) + int(tr_combo.get("number_of_thirds") or 0)
            raw_tsr = tw / tst
            bayes_tsr = bayesian_strike_rate(tw, tst)
            t_score = clamp(
                NEUTRAL_SCORE
                + (bayes_tsr - BAYESIAN_SR_PRIOR) * 16.0
                + (0.8 if any(et in trainer_l for et in ELITE_TRAINERS) else 0.0)
            )
            w_lbl = "win" if tw == 1 else "wins"
            p_lbl = "placing" if tp_minor == 1 else "placings"
            t_reason = (
                f"Jockey-trainer combo ({r.get('trainer')}): {tw} {w_lbl}, {tp_minor} {p_lbl} from {tst} rides "
                f"({raw_tsr*100:.0f}% raw → {bayes_tsr*100:.1f}% Bayes SR)."
            )
        elif any(et in trainer_l for et in ELITE_TRAINERS):
            t_score = clamp(NEUTRAL_SCORE + 0.8)
            t_reason = f"Leading stable ({r.get('trainer')}; jockey-trainer sample < 5 rides)."
        else:
            t_reason = f"Stable: {r.get('trainer')} (jockey-trainer sample < 5 rides; baseline)."
        audit["trainer_form"] = {
            "score": clamp(t_score),
            "has_data": bool(r.get("trainer")) and (not is_unknown_jockey),
            "reason": t_reason,
        }

        # 12. Weight & Apprentice Claims
        carried = float(r.get("weight_carried") or 57.0)
        claim = float(r.get("apprentice_claim_kg") or 0.0)
        w_diff = avg_weight - carried  # positive = lighter than field avg
        wt_score = clamp(5.2 + w_diff * 0.45 + min(1.2, claim * 0.35))
        wt_reason = f"Carries {carried:.1f}kg (field avg {avg_weight:.1f}kg" + (f", -{claim:.1f}kg claim)." if claim > 0 else ").")
        audit["weight_claims"] = {"score": wt_score, "has_data": True, "reason": wt_reason}

        # 14. Jockey–Horse Affinity (booked jockey's historical record on this specific horse; Bayes prior=12%, k=6)
        pp_stats = r.get("past_performance_stats") or {}
        hj_stat = r.get("jockey_horse_stats") or (pp_stats.get("jockey") if isinstance(pp_stats, dict) else None)
        if isinstance(hj_stat, dict) and int(hj_stat.get("number_of_starts") or hj_stat.get("starts") or 0) > 0:
            hs = int(hj_stat.get("number_of_starts") or hj_stat.get("starts") or 0)
            hw = int(hj_stat.get("number_of_wins") or hj_stat.get("wins") or 0)
            hp_explicit = int(hj_stat.get("number_of_placings") or hj_stat.get("places") or 0)
            hp_parts = hw + int(hj_stat.get("number_of_seconds") or 0) + int(hj_stat.get("number_of_thirds") or 0)
            hp = max(hp_parts, hp_explicit, hw)
            raw_hsr = hw / hs
            bayes_hsr = bayesian_strike_rate(hw, hs, prior_sr=BAYESIAN_SR_PRIOR, k=6.0)
            bayes_hpr = bayesian_strike_rate(hp, hs, prior_sr=BAYESIAN_PR_PRIOR, k=6.0)
            jha_score = clamp(3.0 + bayes_hsr * 15.0 + bayes_hpr * 3.0)
            jha_reason = (
                f"{r.get('jockey')} on {r.get('name')}: {hw}W-{max(0, hp - hw)}P from {hs} ride(s) "
                f"({raw_hsr*100:.0f}% raw → {bayes_hsr*100:.1f}% Bayes SR, k=6)."
            )
            audit["jockey_horse_affinity"] = {"score": jha_score, "has_data": True, "reason": jha_reason}
        else:
            audit["jockey_horse_affinity"] = {
                "score": NEUTRAL_SCORE,
                "has_data": False,
                "reason": "0 prior rides for booked jockey on this runner (neutral 5.0).",
            }

        # 15. Jockey Course & Track Record (strictly genuine course-specific starts; NEVER inject trainer combo or L50 fallback)
        venue_name = (race.get("meeting_name") or track_meta.get("name") or "").strip()
        venue_lower = venue_name.lower()
        venue_aliases = [venue_lower] + [str(a).strip().lower() for a in (track_meta.get("aliases") or []) if str(a).strip()]
        is_elite_jockey = any(ej in jockey_l for ej in ELITE_JOCKEYS)
        course_stat = (
            r.get("jockey_course_stats")
            or (j_stats.get("track") if isinstance(j_stats, dict) else None)
            or (j_stats.get("course") if isinstance(j_stats, dict) else None)
            or (j_stats.get("venue") if isinstance(j_stats, dict) else None)
        )
        venue_rides = [
            jp
            for jp in jockey_perfs
            if isinstance(jp, dict)
            and any(va and va in str(jp.get("track") or jp.get("meeting") or jp.get("venue") or "").lower() for va in venue_aliases)
        ]

        cs = 0
        cw = 0
        cp = 0
        course_src = ""
        if isinstance(course_stat, dict) and int(course_stat.get("number_of_starts") or course_stat.get("starts") or 0) > 0:
            cs = int(course_stat.get("number_of_starts") or course_stat.get("starts") or 0)
            cw = int(course_stat.get("number_of_wins") or course_stat.get("wins") or 0)
            cp_explicit = int(course_stat.get("number_of_placings") or course_stat.get("places") or 0)
            cp_parts = cw + int(course_stat.get("number_of_seconds") or 0) + int(course_stat.get("number_of_thirds") or 0)
            cp = max(cp_parts, cp_explicit, cw)
            course_src = "course"
        elif venue_rides:
            cs = len(venue_rides)
            cw = sum(1 for jp in venue_rides if int(jp.get("position") or 99) == 1)
            cp = sum(1 for jp in venue_rides if int(jp.get("position") or 99) <= 3)
            course_src = "recent"

        if cs > 0:
            raw_csr = cw / cs
            bayes_csr = bayesian_strike_rate(cw, cs, prior_sr=BAYESIAN_SR_PRIOR, k=BAYESIAN_PRIOR_STARTS)
            bayes_cpr = bayesian_strike_rate(cp, cs, prior_sr=BAYESIAN_PR_PRIOR, k=BAYESIAN_PRIOR_STARTS)
            jcr_score = clamp(3.2 + bayes_csr * 18.0 + bayes_cpr * 3.0 + (0.4 if (cs >= 5 and is_elite_jockey) else 0.0))
            ride_lbl = "ride" if cs == 1 else "rides"
            jcr_reason = (
                f"{r.get('jockey')} at {venue_name}: {cw}W-{max(0, cp - cw)}P from {cs} {course_src} {ride_lbl} "
                f"({raw_csr*100:.0f}% raw → {bayes_csr*100:.1f}% Bayes SR, k=25)."
            )
            audit["jockey_course_record"] = {"score": jcr_score, "has_data": True, "populated": True, "reason": jcr_reason}
        else:
            audit["jockey_course_record"] = {
                "score": NEUTRAL_SCORE,
                "has_data": False,
                "populated": False,
                "reason": "Course-specific jockey sample unavailable.",
            }

        # 9. Speedmap & Pace Position
        if not sm_label:
            sm_score = NEUTRAL_SCORE
            sm_reason = "No speedmap settling position available."
        else:
            if leader_count <= 1 and is_leader:
                sm_score = 8.2
                sm_reason = f"Sole/soft leader ({r.get('speedmap_label')}); likely to control tempo."
            elif leader_count >= 3 and is_leader:
                sm_score = 4.6
                sm_reason = f"High early speed pressure ({leader_count} leaders); risk of over-racing."
            elif leader_count >= 3 and (is_closer or not is_on_pace):
                sm_score = 7.4
                sm_reason = f"Hot tempo ({leader_count} leaders) sets race up for {r.get('speedmap_label')}."
            elif is_on_pace:
                sm_score = 6.8
                sm_reason = f"Ideal handy map ({r.get('speedmap_label')}, {r.get('settling_lengths')}L)."
            else:
                sm_score = 5.4
                sm_reason = f"Maps {r.get('speedmap_label')}."
        audit["speedmap_pace"] = {"score": clamp(sm_score), "has_data": bool(sm_label), "reason": sm_reason}

        # 10. Days Since Last Run / Trial (days_since & last_run_date pre-computed above; debutant / resuming trial fallback)
        career_starts_raw = r.get("career_starts")
        career_starts_val: Optional[int] = None
        if career_starts_raw is not None:
            try:
                career_starts_val = int(career_starts_raw)
            except (TypeError, ValueError):
                career_starts_val = None
        if isinstance(r.get("is_debutant"), bool):
            is_debutant_flag = bool(r["is_debutant"])
        elif career_starts_val is not None:
            is_debutant_flag = career_starts_val == 0
        else:
            is_debutant_flag = (days_since is None) and (not bool(re.search(r"[0-9]", last_twenty)))

        days_since_trial = _days_since_last_trial(trials, race_date)
        starts_last_45d = _count_recent_starts_in_window(structured_runs or past_perfs, race_date, window_days=45)
        trailing_runs = _trailing_runs_since_spell(last_twenty)

        # Allow trial-recency scoring ONLY for genuine debutants OR resuming-from-spell horses whose
        # trial is strictly newer than their last official race date (never overwrite raced horses like '31x27'!).
        use_trial_recency = False
        if days_since_trial is not None:
            if days_since is None and is_debutant_flag:
                use_trial_recency = True
            elif days_since is not None and (days_since > 90 or last_twenty.lower().endswith("x")) and days_since_trial < days_since:
                use_trial_recency = True

        if use_trial_recency and days_since_trial is not None:
            ds_has = True
            ds_populated = True
            if 7 <= days_since_trial <= 21:
                ds_score, ds_reason = 7.0, f"Peak trial recency ({days_since_trial} days since last pre-race trial)."
            elif 1 <= days_since_trial < 7:
                ds_score, ds_reason = 6.0, f"Quick {days_since_trial}-day turnaround off pre-race trial."
            elif 22 <= days_since_trial <= 42:
                ds_score, ds_reason = 5.8, f"Fresh {days_since_trial}-day spacing off pre-race trial."
            else:
                ds_score, ds_reason = 5.2, f"{days_since_trial} days since last pre-race trial."
        elif days_since is None:
            if last_twenty.lower().endswith("x"):
                ds_score, ds_reason = 5.8, "Resuming fresh from spell."
                ds_has, ds_populated = True, True
            elif len(last_twenty) >= 2 and last_twenty[-2].lower() == "x":
                ds_score, ds_reason = 6.8, "Second-up fitness profile."
                ds_has, ds_populated = True, True
            else:
                ds_score, ds_reason = NEUTRAL_SCORE, "Days since last run unavailable."
                ds_has = bool(last_twenty)
                ds_populated = False
        else:
            ds_has = True
            ds_populated = True
            if 10 <= days_since <= 24:
                ds_score, ds_reason = 7.2, f"Peak spacing ({days_since} days since last run)."
            elif 6 <= days_since < 10:
                ds_score, ds_reason = 6.2, f"Quick {days_since}-day backup."
            elif 25 <= days_since <= 42:
                ds_score, ds_reason = 5.8, f"Fresh {days_since}-day spacing."
            elif days_since > 90:
                ds_score, ds_reason = 5.4, f"Resuming off {days_since}-day spell."
            else:
                ds_score, ds_reason = 5.0, f"{days_since} days since last start."
        audit["days_since_run"] = {"score": clamp(ds_score), "has_data": ds_has, "populated": ds_populated, "reason": ds_reason}

        # 11. Gear Changes
        if not gear:
            audit["gear_changes"] = {"score": NEUTRAL_SCORE, "has_data": False, "reason": "No gear listed."}
        else:
            gl = gear.lower()
            if "first time" in gl or "1st" in gl:
                g_score = 7.0 if "blinker" in gl else 6.2
                g_reason = f"Key gear addition: {gear}."
            else:
                g_score = 5.2
                g_reason = f"Standard gear: {gear}."
            audit["gear_changes"] = {"score": clamp(g_score), "has_data": True, "reason": g_reason}

        # 20. Injury & Vet History (Active vet/stewards warnings + Nationwide spell & soundness cadence)
        vet_notes = list(r.get("vet_notes") or [])
        vet_clean_notes = list(r.get("vet_clean_notes") or [])
        stewards_notes = list(r.get("stewards_notes") or [])
        winning_run_stewards_notes: set = set()
        last_run_was_win = False
        # Scan ALL filtered pre-race starts (start_date < race_date) across both structured_runs and past_perfs
        all_pre_race_for_stewards = list(structured_runs) + [pp for pp in past_perfs if pp not in structured_runs]
        for run_idx, run in enumerate(all_pre_race_for_stewards):
            if not isinstance(run, dict):
                continue
            raw_pos = run.get("finish_pos")
            if raw_pos is None:
                raw_pos = run.get("position")
            try:
                run_pos = int(raw_pos) if raw_pos is not None else 0
            except (TypeError, ValueError):
                run_pos = 0
            if run_idx == 0 and run_pos == 1:
                last_run_was_win = True
            rc_txt = " ".join(
                str(run.get(k) or "")
                for k in (
                    "stewards_comment",
                    "stewards_report",
                    "stewards",
                    "in_running_comment",
                    "in_running",
                    "run_comment",
                    "comment",
                    "notes",
                    "summary",
                )
            ).strip()
            if rc_txt:
                if run_pos == 1:
                    winning_run_stewards_notes.add(rc_txt)
                if rc_txt not in stewards_notes:
                    stewards_notes.append(rc_txt)
        # Separate genuine vet/soundness warnings from clean post-race vet checks ("no abnormalities")
        _clean_vet_re = re.compile(
            r"no\s+(?:obvious\s+|significant\s+)?abnormalit|revealed\s+no\b|passed\s+fit|cleared\s+to\s+race|satisfactorily\s+trialled",
            re.IGNORECASE,
        )
        non_clean_stewards = [sn for sn in stewards_notes if not _clean_vet_re.search(sn)]
        clean_from_stewards = [sn for sn in stewards_notes if _clean_vet_re.search(sn) and "vet" in sn.lower()]
        for csn in clean_from_stewards:
            if csn not in vet_clean_notes:
                vet_clean_notes.append(csn)

        vet_text_blob = " ".join(vet_notes + non_clean_stewards + [combined_preview_text]).lower()
        has_bleed_warn = any(kw in vet_text_blob for kw in ("bleed", "bleeder", "epistaxis"))
        has_severe_vet = any(kw in vet_text_blob for kw in ("lame", "tendon", "surgery", "cardiac", "respiratory"))
        has_general_vet = bool(vet_notes) or any(
            kw in vet_text_blob for kw in ("vet exam", "veterinary", "tied up", "sore", "stand-down", "vet clearance")
        )
        # If the ONLY vet note explicitly states the horse has since satisfactorily trialled/been cleared, soften to neutral-clean
        if has_general_vet and not has_bleed_warn and not has_severe_vet and vet_notes:
            if all(_clean_vet_re.search(vn) for vn in vet_notes):
                has_general_vet = False
                for vn in vet_notes:
                    if vn not in vet_clean_notes:
                        vet_clean_notes.append(vn)

        if has_bleed_warn or has_severe_vet or has_general_vet:
            if has_bleed_warn:
                v_score = 2.6
                v_prefix = "Bleeding/epistaxis warning: "
            elif has_severe_vet:
                v_score = 3.0
                v_prefix = "Severe vet/soundness flag: "
            else:
                v_score = 3.5
                v_prefix = "Vet/stand-down flag: "
            v_src = (vet_notes[0] if vet_notes else (non_clean_stewards[0] if non_clean_stewards else combined_preview_text))[:125]
            audit["injury_history"] = {"score": clamp(v_score), "has_data": True, "reason": f"{v_prefix}{v_src}"}
        elif vet_clean_notes:
            audit["injury_history"] = {
                "score": 5.5,
                "has_data": True,
                "reason": f"Vet check cleared: {vet_clean_notes[0][:125]}",
            }
        elif days_since is not None:
            if days_since > 150 and not has_recent_cleared_trial:
                sp_score = 3.8 if days_since > 240 else 4.2
                audit["injury_history"] = {
                    "score": sp_score,
                    "has_data": True,
                    "reason": f"Extended {days_since}d spell without recorded public trial — fitness/soundness query.",
                }
            elif days_since > 120 and has_recent_cleared_trial:
                audit["injury_history"] = {
                    "score": 5.8,
                    "has_data": True,
                    "reason": f"Resuming off {days_since}d spell with cleared recent trial/jumpout.",
                }
            elif starts_last_45d >= 2:
                audit["injury_history"] = {
                    "score": 5.4,
                    "has_data": True,
                    "reason": f"Active injury-free cadence ({starts_last_45d} starts in last 45d, zero vet flags).",
                }
            elif days_since <= 45:
                audit["injury_history"] = {
                    "score": 5.3,
                    "has_data": True,
                    "reason": f"Recent race-fit outing ({days_since}d ago, zero vet flags).",
                }
            else:
                audit["injury_history"] = {
                    "score": 4.7,
                    "has_data": True,
                    "reason": f"Mid-range break ({days_since}d since last start, zero vet flags).",
                }
        else:
            # Nationwide string/preview cadence fallback when Ladbrokes omits run dates
            prev_l = combined_preview_text.lower()
            is_spell_resuming = bool(
                last_twenty.lower().endswith("x")
                or any(kw in prev_l for kw in ("first up", "first-up", "resuming", "off a spell", "fresh off"))
            )
            has_fit_cadence_cue = trailing_runs >= 2 or any(
                kw in prev_l for kw in ("third up", "third-up", "fourth up", "fourth-up", "turns around quickly", "quick backup", "rock hard fit", "race-fit")
            )
            if is_spell_resuming and (last_twenty or prev_l):
                if has_recent_cleared_trial:
                    audit["injury_history"] = {
                        "score": 5.8,
                        "has_data": True,
                        "reason": "Resuming off spell with cleared recent trial/jumpout.",
                    }
                else:
                    audit["injury_history"] = {
                        "score": 4.2,
                        "has_data": True,
                        "reason": "Resuming off spell without recorded public trial — fitness/soundness query.",
                    }
            elif has_fit_cadence_cue:
                cad_lbl = f"{trailing_runs} consecutive runs this prep" if trailing_runs >= 2 else "race-fit prep cadence"
                audit["injury_history"] = {
                    "score": 5.4,
                    "has_data": True,
                    "reason": f"Active injury-free cadence ({cad_lbl}, zero vet flags).",
                }
            elif nsw_checked:
                audit["injury_history"] = {
                    "score": NEUTRAL_SCORE,
                    "has_data": True,
                    "populated": False,
                    "reason": "Checked Racing NSW Pre-Stewards: clean vet/injury record (neutral 5.0).",
                }
            else:
                audit["injury_history"] = {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}

        # 21. Stewards Comments (Nationwide Ladbrokes comments/runs + NSW Pre-Stewards excuses & warnings)
        if combined_preview_text and not any(combined_preview_text[:60] in sn for sn in stewards_notes):
            # Include preview blurb if it contains explicit in-running stewards/excuse/vet cues
            st_check_l = combined_preview_text.lower()
            nationwide_st_cues = (
                "checked", "held up", "blocked", "wide throughout", "wide without cover", "raced wide",
                "wide gate", "no cover", "slow to begin", "slow away", "missed the start", "awkwardly away",
                "hampered", "eased", "bumped", "interference", "restricted room", "traffic", "crowded",
                "squeezed", "unlucky", "no luck", "pocketed", "too far back", "vet exam", "lame",
                "bleed", "bleeder", "overraced", "raced keenly", "hung out", "hung in", "failed to respond",
                "weakened", "tailed off",
            )
            if any(kw in st_check_l for kw in nationwide_st_cues):
                stewards_notes.append(combined_preview_text[:200])

        if stewards_notes:
            st_text = " ".join(stewards_notes).lower()
            severe_excuse_kws = (
                "checked", "held up", "blocked", "wide throughout", "wide without cover",
                "hampered", "interference", "restricted room", "badly held up", "pocketed",
            )
            moderate_excuse_kws = (
                "raced wide", "wide gate", "no cover", "slow to begin", "slow away", "missed the start",
                "awkwardly away", "eased", "bumped", "traffic", "crowded", "squeezed", "unlucky",
                "no luck", "too far back", "shifted out on jumping",
            )
            vet_st_kws = ("bleed", "bleeder", "epistaxis", "lame", "vet exam", "veterinary", "tied up")
            adverse_kws = ("weakened", "disappointing", "overraced", "raced keenly", "failed to respond", "hung out", "hung in", "tailed off")

            severe_hits = sum(1 for kw in severe_excuse_kws if kw in st_text)
            mod_hits = sum(1 for kw in moderate_excuse_kws if kw in st_text)
            has_vet_st = any(kw in st_text for kw in vet_st_kws)
            has_adverse = any(kw in st_text for kw in adverse_kws)

            if has_vet_st:
                st_score = 2.6 if ("bleed" in st_text or "epistaxis" in st_text) else (3.0 if "lame" in st_text else 3.5)
                st_prefix = "Stewards vet/bleeding warning: "
            elif (severe_hits + mod_hits) > 0 and not has_adverse:
                # v2.0 fix: never award a "forgive/excuse" bump when the cited run was a win (position == 1)
                non_win_notes = [sn for sn in stewards_notes if sn not in winning_run_stewards_notes]
                non_win_blob = " ".join(non_win_notes).lower()
                non_win_severe = sum(1 for kw in severe_excuse_kws if kw in non_win_blob)
                non_win_mod = sum(1 for kw in moderate_excuse_kws if kw in non_win_blob)
                all_from_wins = (not non_win_notes) or (
                    last_run_was_win and not any(
                        isinstance(run, dict) and int(run.get("finish_pos") or run.get("position") or 0) > 1
                        for run in all_pre_race_for_stewards[:1]
                    ) and len(stewards_notes) == len(winning_run_stewards_notes)
                )
                if all_from_wins or (non_win_severe + non_win_mod) == 0:
                    st_score = NEUTRAL_SCORE
                    st_prefix = "Stewards note on winning run (no excuse bump): "
                elif non_win_severe >= 2 or (non_win_severe >= 1 and non_win_mod >= 1):
                    st_score = 7.6
                    st_prefix = "Stewards forgive/excuse: "
                elif non_win_severe >= 1:
                    st_score = 7.2
                    st_prefix = "Stewards forgive/excuse: "
                elif non_win_mod >= 2:
                    st_score = 6.9
                    st_prefix = "Stewards forgive/excuse: "
                else:
                    st_score = 6.4
                    st_prefix = "Stewards forgive/excuse: "
            elif has_adverse and (severe_hits + mod_hits) == 0:
                st_score = 4.2
                st_prefix = "Stewards caution: "
            elif (severe_hits + mod_hits) > 0 and has_adverse:
                st_score = 5.6
                st_prefix = "Mixed stewards note: "
            else:
                st_score = 5.4
                st_prefix = "Stewards note: "
            audit["stewards_comments"] = {
                "score": clamp(st_score),
                "has_data": True,
                "reason": f"{st_prefix}{stewards_notes[0][:125]}",
            }
        elif nsw_checked:
            audit["stewards_comments"] = {
                "score": NEUTRAL_SCORE,
                "has_data": True,
                "populated": False,
                "reason": "Checked Racing NSW Pre-Stewards: clean stewards record (neutral 5.0).",
            }
        else:
            audit["stewards_comments"] = {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}

        # 22. Trainer & Jockey Commentary (Ladbrokes daily tips blog + race preview + form indicators)
        form_comment = (r.get("form_comment") or "").strip()
        runner_in_race_comment = bool(race_comment and r.get("name") and r["name"].lower() in race_comment.lower())
        form_indicators = r.get("form_indicators") or []
        pos_indicators = [fi["name"] for fi in form_indicators if not fi.get("negative")]
        if blog_notes:
            audit["trainer_jockey_commentary"] = {
                "score": 6.6,
                "has_data": True,
                "reason": f"Ladbrokes Daily Tips: {blog_notes[0][:130]}",
            }
        elif form_comment:
            audit["trainer_jockey_commentary"] = {"score": 6.1, "has_data": True, "reason": form_comment[:130]}
        elif runner_in_race_comment:
            audit["trainer_jockey_commentary"] = {
                "score": 6.0,
                "has_data": True,
                "reason": f"Highlighted in official race preview for {r.get('name')}.",
            }
        elif pos_indicators:
            audit["trainer_jockey_commentary"] = {
                "score": 5.8,
                "has_data": True,
                "reason": f"Form indicator: {', '.join(pos_indicators[:2])}.",
            }
        else:
            audit["trainer_jockey_commentary"] = {"score": NEUTRAL_SCORE, "has_data": False, "reason": NO_DATA_LABEL}

        # 18. Target-Race Preparation Weighting
        prize = float(r.get("prize_money") or 0.0)
        race_prize = float(race.get("prize_money") or 50000.0)
        if prize > 0 and race_prize > 0:
            ratio = prize / max(race_prize, 10000.0)
            prep_score = clamp(5.0 + min(2.5, math.log1p(ratio) * 1.1))
            prep_reason = f"Career earnings ${prize:,.0f} targeting ${race_prize:,.0f} event."
        else:
            prep_score = NEUTRAL_SCORE
            prep_reason = "Standard preparation weighting."
        audit["target_race_prep"] = {"score": prep_score, "has_data": prize > 0, "reason": prep_reason}

        # 23. YouTube Preview Transcripts (Native Gemini audio/video sentiment cache + Data API/XML metadata; STRICT neutral fallback if absent)
        norm_r_name = normalize_horse_name(r.get("name") or "")
        yt_cached = (youtube_runner_sentiments or {}).get(norm_r_name) if norm_r_name else None
        if isinstance(yt_cached, dict) and yt_cached.get("score") is not None:
            yt_ch = (yt_cached.get("channel") or "YouTube").strip()
            yt_note = (yt_cached.get("note") or "Discussed in pre-race YouTube preview.").strip()
            audit["youtube_transcripts"] = {
                "score": clamp(float(yt_cached["score"])),
                "has_data": True,
                "populated": True,
                "reason": f"YouTube ({yt_ch}): {yt_note[:135]}",
            }
        elif youtube_transcript and r.get("name") and r["name"].lower() in youtube_transcript.lower():
            audit["youtube_transcripts"] = {
                "score": 6.4,
                "has_data": True,
                "populated": True,
                "reason": "Mentioned in YouTube preview description/transcript (ready for Gemini sentiment).",
            }
        elif youtube_transcript:
            audit["youtube_transcripts"] = {
                "score": NEUTRAL_SCORE,
                "has_data": True,
                "populated": False,
                "reason": "YouTube XML preview checked for meeting; runner not singled out (neutral).",
            }
        else:
            audit["youtube_transcripts"] = {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}

        # 24. Reputable Turf Press & Trackwork Intel (Allowlisted AU RSS feeds; STRICT pre-race cutoff & neutral fallback)
        if news_intel and r.get("name") and r["name"].lower() in news_intel.lower():
            audit["turf_press_intel"] = {
                "score": 6.3,
                "has_data": True,
                "populated": True,
                "reason": "Mentioned in pre-race allowlisted AU turf press RSS (ready for Gemini intel synthesis).",
            }
        elif news_intel:
            audit["turf_press_intel"] = {
                "score": NEUTRAL_SCORE,
                "has_data": True,
                "populated": False,
                "reason": "Allowlisted AU turf press RSS checked for meeting; runner not singled out (neutral).",
            }
        else:
            audit["turf_press_intel"] = {"score": NEUTRAL_SCORE, "has_data": False, "populated": False, "reason": NO_DATA_LABEL}

        # 25. Live Market Firming / Drifting % (strictly real_move_pct excluding scratching deductions & $151 cap)
        if fluc["opening_win"] > 1.0 and fluc["live_win"] > 1.0:
            if fluc.get("opening_win_raw", fluc["opening_win"]) >= LADBROKES_PRICE_CAP and fluc["live_win"] >= LADBROKES_PRICE_CAP:
                mf_score = NEUTRAL_SCORE
                mf_reason = f"Price-capped roughie (${fluc['opening_win']:.2f} → ${fluc['live_win']:.2f}); neutral market signal."
            else:
                # Map deduction-adjusted real market move into score: +20% firmer -> ~8.0, -20% drifter -> ~3.0
                real_mv = float(fluc.get("real_move_pct", fluc["fluc_pct"]))
                mf_score = clamp(5.5 + (real_mv / 8.0))
                eff_ded = int(fluc.get("effective_deduction_cents") or 0)
                open_raw = float(fluc.get("opening_win_raw", fluc["opening_win"]))
                open_adj = float(fluc.get("opening_win_adj", fluc["opening_win"]))
                if eff_ded > 0 and abs(open_raw - open_adj) >= 0.02:
                    mf_reason = (
                        f"{fluc['direction']} ({real_mv:+.1f}% real, {eff_ded}¢ scr. ded. removed): "
                        f"${open_raw:.2f} (adj. ${open_adj:.2f}) → ${fluc['live_win']:.2f}."
                    )
                else:
                    mf_reason = (
                        f"{fluc['direction']} ({real_mv:+.1f}% rel, {fluc['implied_prob_delta_pct']:+.1f}pp implied): "
                        f"${open_raw:.2f} → ${fluc['live_win']:.2f}."
                    )
            audit["market_fluc"] = {"score": mf_score, "has_data": True, "reason": mf_reason}
        else:
            audit["market_fluc"] = {"score": NEUTRAL_SCORE, "has_data": False, "reason": "Opening/live odds not yet available."}

        # 6. Barrier Draw & Track Geometry
        if barrier <= 0:
            bar_score, bar_reason = NEUTRAL_SCORE, "Barrier not assigned."
        elif barrier_pct <= 0.35:
            bar_score = 7.2 if distance <= 1400 else 6.4
            bar_reason = f"Inside draw (Barrier {barrier}/{field_size}) saves ground around {track_meta.get('turning', 'circuit')} turn."
        elif barrier_pct <= 0.7:
            bar_score = 5.8
            bar_reason = f"Mid-draw (Barrier {barrier}/{field_size}) offers tactical options."
        else:
            bar_score = 3.8 if (distance <= 1300 and home_straight <= 340) else 4.5
            bar_reason = f"Wide gate (Barrier {barrier}/{field_size}) risks covering extra ground."
        audit["barrier_geometry"] = {"score": clamp(bar_score), "has_data": barrier > 0, "reason": bar_reason}

        # 19. Class, Track & Distance Record (structured starts first, then string fallback)
        if structured_runs:
            ctd_score, ctd_reason = _score_structured_ctd(structured_runs)
            ctd_has_data = True
        else:
            wins_total = last_twenty.count("1")
            places_total = wins_total + last_twenty.count("2") + last_twenty.count("3")
            starts_total = sum(1 for c in last_twenty if c.isdigit())
            if starts_total > 0:
                win_rate = wins_total / starts_total
                place_rate = places_total / starts_total
                ctd_score = clamp(4.2 + win_rate * 10.0 + place_rate * 3.5)
                start_noun = "start" if starts_total == 1 else "starts"
                scope_lbl = (
                    f"career {start_noun}"
                    if (career_starts_val is not None and career_starts_val == starts_total)
                    else f"recent {start_noun}"
                )
                ctd_reason = f"{wins_total}W-{places_total - wins_total}P from last {starts_total} {scope_lbl} (Win {win_rate*100:.0f}%)."
            else:
                ctd_score = NEUTRAL_SCORE
                ctd_reason = "Unraced debutant — neutral class/distance baseline."
            ctd_has_data = starts_total > 0
        audit["class_track_distance"] = {"score": ctd_score, "has_data": ctd_has_data, "reason": ctd_reason}

        # Assemble ordered 23-point audit list & composite score
        audit_list = []
        composite = 0.0
        for fm in factors_meta:
            key = fm["key"]
            w = float(fm["weight"])
            entry = audit[key]
            sc = float(entry["score"])
            weighted_pts = round((sc / 10.0) * w, 3)
            composite += weighted_pts
            audit_item: Dict[str, Any] = {
                "key": key,
                "label": fm["label"],
                "category": fm["category"],
                "weight": w,
                "score": round(sc, 2),
                "weighted_points": weighted_pts,
                "has_data": bool(entry["has_data"]),
                "populated": bool(entry.get("populated", entry["has_data"])),
                "reason": entry["reason"],
            }
            if "wind_kph" in entry:
                audit_item["wind_kph"] = entry["wind_kph"]
            audit_list.append(audit_item)

        composite_100 = round((composite / total_weight) * 100.0, 2)

        enriched = dict(r)
        enriched["last_twenty_starts"] = last_twenty
        enriched["market_fluc"] = fluc
        enriched["top_fluc"] = extract_pre_jump_top_fluc(
            enriched,
            scratched_runners=race.get("scratched_runners"),
        )
        enriched["last_run_date"] = last_run_date
        enriched["days_since_last_run"] = days_since
        enriched["career_starts"] = career_starts_val
        enriched["is_debutant"] = is_debutant_flag
        # Persist additive compact recent_history (strictly < race_date, max 10 items, zero null placeholders)
        existing_rh = r.get("recent_history")
        if isinstance(existing_rh, list) and existing_rh:
            clean_rh = []
            for item in existing_rh:
                if not isinstance(item, dict):
                    continue
                d_str = str(item.get("date") or "").strip()[:10]
                if not d_str or (race_date and d_str >= race_date):
                    continue
                clean_item = {k: v for k, v in item.items() if v is not None and v != "" and v != []}
                if clean_item.get("type") in ("race", "trial", "jumpout") and clean_item.get("track"):
                    clean_rh.append(clean_item)
            clean_rh.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
            if clean_rh:
                enriched["recent_history"] = clean_rh[:10]
        enriched["audit_23pt"] = audit_list
        enriched["composite_score"] = composite_100
        # Drop heavyweight raw arrays before persisting to Firestore (keeps docs lean on Spark tier!)
        enriched.pop("past_performances", None)
        enriched.pop("jockey_past_performances", None)
        scored_runners.append(enriched)

    scored_runners.sort(key=lambda x: x["composite_score"], reverse=True)
    return scored_runners


# Aliases for the expanded 24-Point / 25-Point Rating Engine
score_race_24pt = score_race_23pt
score_race_25pt = score_race_23pt
