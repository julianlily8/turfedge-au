from __future__ import annotations

import itertools
import math
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.src.engine.pricing import (
    MAX_WIN_ODDS_V1_2,
    MAX_WIN_ODDS_V2_0,
    MIN_WIN_ODDS,
    UNIT_STAKE,
    build_meeting_early_quaddie,
    build_meeting_quaddie,
    build_meeting_running_doubles,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import (
    extract_pre_jump_top_fluc,
    load_factor_weights_v1,
    rescore_runners_with_weights,
    resolve_model_version_for_date,
)
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.weather import has_valid_weather_wind

# Published 2026/2027 Betfair Australia thoroughbred Market Base Rates (MBR):
# - NSW & ACT: 10% (0.90 net winning profit multiplier)
# - VIC, QLD, SA, WA, TAS, NT: 8% (0.92 net winning profit multiplier)
# - NZ / International: 6% (0.94 net winning profit multiplier)
BETFAIR_MBR_NSW_ACT = 0.10
ABANDONED_STATUSES = frozenset({"abandoned", "postponed", "cancelled"})


def is_abandoned_status(status: Any) -> bool:
    """Return True when a race/meeting status denotes abandonment, postponement, or cancellation."""
    return str(status or "").strip().lower() in ABANDONED_STATUSES
BETFAIR_MBR_AU_OTHER = 0.08
BETFAIR_MBR_INTL = 0.06
_AU_STATES_8PCT = {"VIC", "QLD", "SA", "WA", "TAS", "NT"}
_AU_STATES_10PCT = {"NSW", "ACT"}
EACH_WAY_WIN_STAKE = 5.0
EACH_WAY_PLACE_STAKE = 5.0


def get_betfair_commission_rate(state: Optional[str]) -> float:
    """Return the published Betfair Australia thoroughbred MBR for a race state."""
    st = (state or "").strip().upper()
    if st in _AU_STATES_10PCT:
        return BETFAIR_MBR_NSW_ACT
    if st in _AU_STATES_8PCT or not st:
        return BETFAIR_MBR_AU_OTHER
    return BETFAIR_MBR_INTL


def compute_bsp_profit_net(
    win_bsp: Optional[float],
    won: bool,
    state: Optional[str],
    stake: float = UNIT_STAKE,
    is_void: bool = False,
    dead_heat_multiplier: float = 1.0,
) -> Tuple[Optional[float], float]:
    """
    Compute Betfair BSP net profit after state-based Market Base Rate commission,
    honoring AU dead-heat division (`dead_heat_multiplier = slots / n_tied`).
    Gross payout on a dead-heat win is `stake * bsp * dead_heat_multiplier`;
    commission applies only to positive net profit (`gross_return - stake`).
    """
    comm_rate = get_betfair_commission_rate(state)
    if win_bsp is None or float(win_bsp) <= 1.0:
        return None, comm_rate
    if is_void:
        return 0.0, comm_rate
    if won:
        dh_mult = max(0.0, min(1.0, float(dead_heat_multiplier)))
        gross_ret = float(stake) * float(win_bsp) * dh_mult
        gross_profit = gross_ret - float(stake)
        if gross_profit > 0.0:
            return round(gross_profit * (1.0 - comm_rate), 2), comm_rate
        return round(gross_profit, 2), comm_rate
    return round(-float(stake), 2), comm_rate


def compute_clv_pct(taken_odds: Optional[float], closing_odds: Optional[float]) -> Optional[float]:
    """Compute Closing Line Value % (`(taken_odds / closing_odds - 1) * 100`)."""
    try:
        t = float(taken_odds or 0.0)
        c = float(closing_odds or 0.0)
    except (TypeError, ValueError):
        return None
    if t <= 1.0 or c <= 1.0:
        return None
    return round(((t / c) - 1.0) * 100.0, 2)


def _finish_position_map(results: List[Dict[str, Any]]) -> Dict[int, int]:
    return {int(r["runner_number"]): int(r["position"]) for r in results if int(r.get("position") or 0) > 0}


def _compute_win_dead_heat_count(results: List[Dict[str, Any]]) -> int:
    """Count distinct runners officially tied for 1st place."""
    winners = {int(r["runner_number"]) for r in results if int(r.get("position") or 0) == 1 and int(r.get("runner_number") or 0) > 0}
    return max(1, len(winners))


def _compute_places_paid(race: Dict[str, Any], active_runners_count: int) -> int:
    """
    AU standard TAB place eligibility:
      - <= 4 active runners -> 0 (Win-only; skip Place/Each-Way)
      - 5..7 active runners -> 2 place dividends, EXCEPT when official `positions_paid == 3`
        (AU TAB still pays 3 places when 8+ declared starters are reduced to 5..7 by late scratchings)
      - >= 8 active runners -> 3 place dividends (honoring official `positions_paid` if explicitly 2)
    """
    if active_runners_count <= 4:
        return 0
    raw_pp = int(race.get("positions_paid") or 0)
    if active_runners_count <= 7:
        if raw_pp in (1, 2, 3):
            return raw_pp
        return 2
    if raw_pp in (2, 3):
        return raw_pp
    return 3


def _compute_place_dead_heat_multiplier(
    results: List[Dict[str, Any]],
    finish_pos: Optional[int],
    places_paid: int,
) -> Tuple[bool, float, int]:
    """
    Determine whether `finish_pos` placed and its AU dead-heat payout multiplier for fixed/BSP place bets:
      - Returns `(placed, multiplier, n_tied_in_slot)`
      - If `finish_pos` is strictly inside `places_paid` with enough slots for all tied runners, `multiplier = 1.0`.
      - If runners tied at `finish_pos` overflow `places_paid`, `remaining_slots = max(1, places_paid - runners_strictly_ahead)`
        and `multiplier = remaining_slots / n_tied_in_slot`.
    """
    if finish_pos is None or finish_pos <= 0 or places_paid <= 0 or finish_pos > places_paid:
        return False, 0.0, 0
    pos_by_runner: Dict[int, int] = {}
    anon_pos: List[int] = []
    for r in results:
        pos = int(r.get("position") or 0)
        if pos <= 0:
            continue
        rn = int(r.get("runner_number") or 0)
        if rn > 0:
            if rn not in pos_by_runner or pos < pos_by_runner[rn]:
                pos_by_runner[rn] = pos
        else:
            anon_pos.append(pos)
    valid_pos = list(pos_by_runner.values()) + anon_pos
    strictly_ahead = sum(1 for p in valid_pos if p < finish_pos)
    n_tied = max(1, sum(1 for p in valid_pos if p == finish_pos))
    if strictly_ahead >= places_paid:
        return False, 0.0, 0
    remaining_slots = places_paid - strictly_ahead
    if n_tied <= remaining_slots:
        return True, 1.0, n_tied
    return True, remaining_slots / float(n_tied), n_tied


def expand_exotic_combos(legs: List[List[int]], unordered_pair: bool = False) -> List[Tuple[int, ...]]:
    """
    Expand any exotic leg structure into all valid distinct runner tuples.
    When `unordered_pair=True` (Quinella), returns canonical sorted `(min, max)` distinct pairs.
    """
    if not legs:
        return []
    cleaned_legs = [list(dict.fromkeys(int(rn) for rn in leg if int(rn) > 0)) for leg in legs]
    if any(not leg for leg in cleaned_legs):
        return []
    if unordered_pair:
        pairs: List[Tuple[int, int]] = []
        if len(cleaned_legs) == 1:
            for a, b in itertools.combinations(cleaned_legs[0], 2):
                pair = (min(a, b), max(a, b))
                if pair not in pairs:
                    pairs.append(pair)
        elif len(cleaned_legs) == 2:
            for a in cleaned_legs[0]:
                for b in cleaned_legs[1]:
                    if a == b:
                        continue
                    pair = (min(a, b), max(a, b))
                    if pair not in pairs:
                        pairs.append(pair)
        return pairs
    k = len(cleaned_legs)
    return [combo for combo in itertools.product(*cleaned_legs) if len(set(combo)) == k]


def _build_winning_exotic_combos(
    top4_order: List[int],
    results: Optional[List[Dict[str, Any]]],
    required_order_len: int,
    unordered_pair: bool = False,
) -> List[Tuple[int, ...]]:
    """
    Build all valid winning combinations of length `required_order_len`, accounting for
    official dead heats in any position 1..required_order_len (including skipped-rank numbering
    like `1st, 2nd, 2nd, 4th` and 3-way or multi-position ties).
    When `unordered_pair=True` (Quinella), deduplicates to canonical `(min, max)` pairs.
    """
    ordered_valid: List[Tuple[int, ...]] = []
    if results:
        by_pos: Dict[int, List[int]] = {}
        for r in results:
            try:
                pos = int(r.get("position") or 0)
                rn = int(r.get("runner_number") or 0)
            except (TypeError, ValueError):
                continue
            if 1 <= pos <= required_order_len and rn > 0:
                if rn not in by_pos.setdefault(pos, []):
                    by_pos[pos].append(rn)
        if by_pos:
            prefixes: List[Tuple[int, ...]] = [()]
            for pos in sorted(by_pos.keys()):
                group = by_pos[pos]
                next_prefixes: List[Tuple[int, ...]] = []
                for pref in prefixes:
                    rem = required_order_len - len(pref)
                    if rem <= 0:
                        next_prefixes.append(pref)
                        continue
                    take = min(len(group), rem)
                    for perm in itertools.permutations(group, take):
                        next_prefixes.append(pref + perm)
                prefixes = next_prefixes
            ordered_valid = [
                c for c in dict.fromkeys(prefixes) if len(c) == required_order_len and len(set(c)) == required_order_len
            ]
    if not ordered_valid and len(top4_order) >= required_order_len:
        ordered_valid = [tuple(int(x) for x in top4_order[:required_order_len])]

    if unordered_pair and required_order_len == 2:
        return list(dict.fromkeys((min(c[0], c[1]), max(c[0], c[1])) for c in ordered_valid))
    return ordered_valid


def _extract_locked_scored_runners(scored_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return a copy of scored_list using immutable `locked_audit_23pt` whenever present."""
    out: List[Dict[str, Any]] = []
    for r in scored_list:
        if not isinstance(r, dict):
            continue
        locked_aud = r.get("locked_audit_23pt")
        if locked_aud:
            out.append({**r, "audit_23pt": locked_aud})
        else:
            out.append(r)
    return out


def settle_single_exotic(
    ex_key: str,
    ticket: Optional[Dict[str, Any]],
    top4_order: List[int],
    dividends: Dict[str, Any],
    scratched_set: Set[int],
    required_order_len: int,
    results: Optional[List[Dict[str, Any]]] = None,
    unordered_pair: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Settle a Quinella (unordered len=2), Exacta (len=2), Trifecta (len=3), or First 4 (len=4)
    under the combination-level partial-refund scratching model & dead-heat combo dividend summing.
    Emits `matched_combos: [{"combo": str, "dividend": float}]` for clean multi-combo DH UI display.
    """
    if (
        not ticket
        or ticket.get("skipped")
        or float(ticket.get("unit_stake", UNIT_STAKE)) <= 0.0
        or len(top4_order) < required_order_len
    ):
        return None

    raw_legs = ticket.get("legs") or []
    if unordered_pair:
        if len(raw_legs) not in (1, 2):
            return None
    elif len(raw_legs) != required_order_len:
        return None

    orig_combos = expand_exotic_combos(raw_legs, unordered_pair=unordered_pair)
    combos_orig = len(orig_combos)
    if combos_orig <= 0:
        return None

    live_combos = [c for c in orig_combos if not any(rn in scratched_set for rn in c)]
    combos_live = len(live_combos)
    ticket_runners = {int(rn) for leg in raw_legs for rn in leg}
    hit_scratched = sorted(ticket_runners & scratched_set)
    orig_flexi_share = UNIT_STAKE / combos_orig
    orig_flexi_pct = round(orig_flexi_share * 100.0, 2)
    fallback_div = float(dividends.get(ex_key) or 0.0)
    by_combo_map = dividends.get(f"{ex_key}_by_combo") or {}

    if combos_live == 0:
        return {
            "category": ex_key,
            "display": ticket["display"],
            "legs": [[int(x) for x in leg] for leg in raw_legs],
            "structure": ticket.get("structure"),
            "combinations": combos_orig,
            "combos_orig": combos_orig,
            "combos_live": 0,
            "flexi_pct": orig_flexi_pct,
            "stake": 0.0,
            "effective_stake": 0.0,
            "original_stake": UNIT_STAKE,
            "refund": UNIT_STAKE,
            "status": "VOID",
            "partial_refund": False,
            "scratched_runners": hit_scratched,
            "void": True,
            "won": False,
            "dividend": fallback_div if fallback_div > 0 else None,
            "matched_combos": [],
            "actual_odds_override": None,
            "return": 0.0,
            "profit": 0.0,
        }

    is_partial = combos_live < combos_orig
    effective_stake = round(UNIT_STAKE * combos_live / combos_orig, 2) if is_partial else UNIT_STAKE
    refund = round(UNIT_STAKE - effective_stake, 2) if is_partial else 0.0

    winning_combos = _build_winning_exotic_combos(
        top4_order, results, required_order_len, unordered_pair=unordered_pair
    )
    live_set = set(live_combos)
    matched_combos = [c for c in winning_combos if c in live_set]
    won = bool(matched_combos)

    matched_combo_entries: List[Dict[str, Any]] = []
    matched_divs: List[float] = []
    is_dh_exotic = len(winning_combos) > 1
    has_by_combo_map = isinstance(by_combo_map, dict) and any(
        float(v or 0.0) > 0.0 for v in by_combo_map.values()
    )
    if won:
        for mc in matched_combos:
            ck = "-".join(str(x) for x in mc)
            d_val = 0.0
            if isinstance(by_combo_map, dict):
                d_val = float(by_combo_map.get(ck) or 0.0)
                if d_val <= 0.0 and unordered_pair and len(mc) == 2:
                    rev_ck = f"{mc[1]}-{mc[0]}"
                    d_val = float(by_combo_map.get(rev_ck) or 0.0)
            if d_val <= 0.0:
                if not is_dh_exotic:
                    d_val = fallback_div
                elif not has_by_combo_map and fallback_div > 0.0:
                    # Dead heat with only a single scalar dividend (no *_by_combo):
                    # split conservatively across winning DH combos rather than crediting
                    # the full unsplit max(exotics) to every matched combo.
                    d_val = fallback_div / float(len(winning_combos))
            if d_val > 0.0:
                d_rounded = round(d_val, 2)
                matched_divs.append(d_rounded)
                matched_combo_entries.append({"combo": ck, "dividend": d_rounded})
        ret = round(sum(d_val * orig_flexi_share for d_val in matched_divs), 2) if matched_divs else 0.0
        reported_div = round(sum(matched_divs), 2) if matched_divs else (fallback_div if fallback_div > 0 else None)
    else:
        ret = 0.0
        reported_div = fallback_div if fallback_div > 0 else None
    profit = round(ret - effective_stake, 2)

    return {
        "category": ex_key,
        "display": ticket["display"],
        "legs": [[int(x) for x in leg] for leg in raw_legs],
        "structure": ticket.get("structure"),
        "combinations": combos_orig,
        "combos_orig": combos_orig,
        "combos_live": combos_live,
        "flexi_pct": orig_flexi_pct,
        "stake": effective_stake,
        "effective_stake": effective_stake,
        "original_stake": UNIT_STAKE,
        "refund": refund,
        "status": "PARTIAL" if is_partial else "SETTLED",
        "partial_refund": is_partial,
        "scratched_runners": hit_scratched,
        "void": False,
        "won": won,
        "dividend": reported_div,
        "matched_combos": matched_combo_entries,
        "actual_odds_override": None,
        "return": ret,
        "profit": profit,
    }


def _collect_race_scratched_set(race: Dict[str, Any]) -> Set[int]:
    """Collect all scratched runner numbers from stored race metadata, scored_runners, and settlement."""
    scratched: Set[int] = set()
    for rn in race.get("scratched_numbers") or []:
        try:
            rni = int(rn)
            if rni > 0:
                scratched.add(rni)
        except (TypeError, ValueError):
            pass
    for r in race.get("scored_runners") or []:
        if isinstance(r, dict) and r.get("is_scratched"):
            rni = int(r.get("runner_number") or 0)
            if rni > 0:
                scratched.add(rni)
    s_doc = race.get("settlement")
    if isinstance(s_doc, dict):
        wa = s_doc.get("win_all")
        if isinstance(wa, dict) and wa.get("scratched") and wa.get("runner_number"):
            scratched.add(int(wa["runner_number"]))
    return scratched


def resolve_quaddie_leg_substitute(
    race: Dict[str, Any],
    scratched_set: Set[int],
) -> Tuple[Optional[int], str, str]:
    """
    Determine the official AU Tote substitute runner for a multi-leg race:
      1) Official feed substitute (`official_substitute` / `substitute`) if non-scratched.
      2) Lowest non-scratched final win SP / odds, breaking ties by `favourite=True` then lowest saddlecloth.
      3) Otherwise `(None, '', 'unresolved')`.
    """
    runners_by_num: Dict[int, Dict[str, Any]] = {}
    for r in race.get("scored_runners") or []:
        if isinstance(r, dict) and r.get("runner_number"):
            runners_by_num[int(r["runner_number"])] = r
    for res in race.get("results") or []:
        if isinstance(res, dict) and res.get("runner_number"):
            rn_i = int(res["runner_number"])
            runners_by_num.setdefault(rn_i, {"runner_number": rn_i, "name": res.get("name") or f"#{rn_i}"})

    def _name_of(rn: int) -> str:
        return str((runners_by_num.get(rn) or {}).get("name") or f"#{rn}")

    for sub_key in ("official_substitute", "substitute", "tote_substitute"):
        raw_sub = race.get(sub_key)
        if raw_sub is not None:
            try:
                sub_i = int(raw_sub)
                if sub_i > 0 and sub_i not in scratched_set:
                    return sub_i, _name_of(sub_i), "official_feed"
            except (TypeError, ValueError):
                pass

    final_sp_map = race.get("final_sp_by_runner") or {}
    candidates: List[Tuple[float, int, int]] = []
    if isinstance(final_sp_map, dict) and final_sp_map:
        for k, raw_sp in final_sp_map.items():
            try:
                rn_i = int(k)
                sp_val = float(raw_sp)
            except (TypeError, ValueError):
                continue
            if rn_i <= 0 or rn_i in scratched_set or sp_val <= 1.0:
                continue
            is_fav = bool((runners_by_num.get(rn_i) or {}).get("favourite"))
            candidates.append((sp_val, 0 if is_fav else 1, rn_i))

    if not candidates:
        for rn_i, r in runners_by_num.items():
            if rn_i <= 0 or rn_i in scratched_set or r.get("is_scratched"):
                continue
            odds_val = 0.0
            for ok in ("final_sp", "live_win", "opening_win"):
                try:
                    v = float(r.get(ok) or 0.0)
                    if v > 1.0:
                        odds_val = v
                        break
                except (TypeError, ValueError):
                    pass
            if odds_val <= 1.0:
                flucs = [float(x) for x in (r.get("flucs") or []) if x is not None and float(x) > 1.0]
                if flucs:
                    odds_val = flucs[-1]
            if odds_val > 1.0:
                is_fav = bool(r.get("favourite"))
                candidates.append((odds_val, 0 if is_fav else 1, rn_i))

    if candidates:
        candidates.sort()
        sub_rn = candidates[0][2]
        return sub_rn, _name_of(sub_rn), "sp_favourite"

    return None, "", "unresolved"


def _settle_multi_leg_ticket(
    ticket: Dict[str, Any],
    race_by_id: Dict[str, Dict[str, Any]],
    *,
    category: str = "quaddie",
    div_key: Optional[str] = None,
    meeting_abandoned: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Generalized multi-leg settlement for Quaddie (4 legs), Early Quaddie (4 legs),
    and Running Double (2 legs) under AU Tote rules:
      - Post-Leg-1 / any-leg scratching tote-favourite substitution (preserving duplicate slots)
      - Abandoned-leg handling (run pool with official dividend -> all selections win; else VOID)
      - Dead Heat for 1st in any leg -> `itertools.product` summing across all matched combos
      - Emits `matched_combos: [{"combo": str, "dividend": float}]` for UI display.
    """
    legs = ticket.get("legs") or []
    expected_len = 2 if category == "running_double" else 4
    if len(legs) != expected_len:
        return None

    dk = div_key or category
    multi_div: Optional[float] = None
    abandoned_leg_nums: List[int] = []
    leg_races: List[Dict[str, Any]] = []

    for leg in legs:
        r = race_by_id.get(leg["race_id"])
        if not r:
            return None
        r_status = (r.get("status") or "").strip().lower()
        is_abandoned_leg = is_abandoned_status(r_status) or meeting_abandoned
        has_results = bool(r.get("results") or [])
        if not has_results and not is_abandoned_leg:
            return None
        if is_abandoned_leg and not has_results:
            abandoned_leg_nums.append(int(leg["race_number"]))
        leg_races.append(r)

    # Prefer final leg's dividend & per-combo map first
    by_combo: Dict[str, float] = {}
    for r in reversed(leg_races):
        r_divs = r.get("dividends") or {}
        if multi_div is None:
            raw_d = r_divs.get(dk)
            if raw_d and float(raw_d) > 0:
                multi_div = float(raw_d)
        raw_map = r_divs.get(f"{dk}_by_combo")
        if not by_combo and isinstance(raw_map, dict) and raw_map:
            by_combo = {str(k): float(v) for k, v in raw_map.items() if float(v or 0) > 0}
        if multi_div is not None and by_combo:
            break

    combos_orig = int(ticket.get("combinations") or 0)
    if combos_orig <= 0:
        combos_orig = 1
        for leg in legs:
            combos_orig *= max(1, len(leg.get("runner_numbers") or []))
    orig_flexi_share = UNIT_STAKE / combos_orig
    orig_flexi_pct = round(orig_flexi_share * 100.0, 2)

    if abandoned_leg_nums and not (multi_div and multi_div > 0 and len(abandoned_leg_nums) < expected_len):
        out_void: Dict[str, Any] = {
            "category": category,
            "display": ticket["display"],
            "legs": [
                {
                    "race_number": leg["race_number"],
                    "runner_numbers": [int(x) for x in leg["runner_numbers"]],
                    "runner_names": leg.get("runner_names") or [],
                }
                for leg in legs
            ],
            "effective_legs": [[int(x) for x in leg["runner_numbers"]] for leg in legs],
            "combinations": combos_orig,
            "combos_orig": combos_orig,
            "flexi_pct": orig_flexi_pct,
            "legs_won": 0,
            "hit_count": 0,
            "substitutions": [],
            "has_substitutions": False,
            "unresolved_substitutions": False,
            "abandoned_legs": abandoned_leg_nums,
            "stake": 0.0,
            "effective_stake": 0.0,
            "original_stake": UNIT_STAKE,
            "refund": UNIT_STAKE,
            "status": "VOID",
            "void": True,
            "won": False,
            "dividend": None,
            "matched_combos": [],
            "actual_odds_override": None,
            "return": 0.0,
            "profit": 0.0,
        }
        if ticket.get("pair_key"):
            out_void["pair_key"] = ticket["pair_key"]
        return out_void

    substitutions: List[Dict[str, Any]] = []
    effective_legs: List[List[int]] = []
    leg_match_counts: List[int] = []
    leg_winner_mults: List[Dict[Optional[int], int]] = []
    unresolved_any = False

    for leg_idx, (leg, r) in enumerate(zip(legs, leg_races), start=1):
        orig_runners = [int(x) for x in (leg.get("runner_numbers") or [])]
        rnum = int(leg["race_number"])
        r_status = (r.get("status") or "").strip().lower()
        results = r.get("results") or []

        if is_abandoned_status(r_status) and not results:
            effective_legs.append(list(orig_runners))
            leg_match_counts.append(len(orig_runners))
            leg_winner_mults.append({None: len(orig_runners)})
            continue

        scratched_set = _collect_race_scratched_set(r)
        eff_runners: List[int] = []
        sub_cache: Optional[Tuple[Optional[int], str, str]] = None
        for rn in orig_runners:
            if rn in scratched_set:
                if sub_cache is None:
                    sub_cache = resolve_quaddie_leg_substitute(r, scratched_set)
                sub_rn, sub_name, sub_src = sub_cache
                if sub_rn is None:
                    unresolved_any = True
                    eff_runners.append(rn)
                    substitutions.append(
                        {
                            "leg": leg_idx,
                            "race_number": rnum,
                            "scratched": rn,
                            "sub": None,
                            "sub_name": "",
                            "sub_source": "unresolved",
                            "duplicate_share": False,
                        }
                    )
                else:
                    eff_runners.append(sub_rn)
                    substitutions.append(
                        {
                            "leg": leg_idx,
                            "race_number": rnum,
                            "scratched": rn,
                            "sub": sub_rn,
                            "sub_name": sub_name,
                            "sub_source": sub_src,
                            "duplicate_share": False,
                        }
                    )
            else:
                eff_runners.append(rn)

        for sub_entry in substitutions:
            if sub_entry["leg"] == leg_idx and sub_entry["sub"] is not None:
                sub_entry["duplicate_share"] = eff_runners.count(int(sub_entry["sub"])) >= 2

        effective_legs.append(eff_runners)
        winner_nums = sorted({int(res["runner_number"]) for res in results if int(res.get("position") or 0) == 1})
        if not winner_nums and results:
            winner_nums = [int(results[0]["runner_number"])]
        w_mults: Dict[Optional[int], int] = {}
        for wn in winner_nums:
            cnt = eff_runners.count(wn)
            if cnt > 0:
                w_mults[wn] = cnt
        leg_winner_mults.append(w_mults)
        leg_match_counts.append(sum(w_mults.values()))

    legs_won = sum(1 for c in leg_match_counts if c > 0)
    hit_count = math.prod(leg_match_counts) if all(c > 0 for c in leg_match_counts) else 0
    won = hit_count > 0

    if unresolved_any and not won:
        out_unresolved: Dict[str, Any] = {
            "category": category,
            "display": ticket["display"],
            "legs": [
                {
                    "race_number": leg["race_number"],
                    "runner_numbers": [int(x) for x in leg["runner_numbers"]],
                    "runner_names": leg.get("runner_names") or [],
                }
                for leg in legs
            ],
            "effective_legs": effective_legs,
            "combinations": combos_orig,
            "combos_orig": combos_orig,
            "flexi_pct": orig_flexi_pct,
            "legs_won": legs_won,
            "hit_count": 0,
            "substitutions": substitutions,
            "has_substitutions": bool(substitutions),
            "unresolved_substitutions": True,
            "abandoned_legs": abandoned_leg_nums,
            "stake": 0.0,
            "effective_stake": 0.0,
            "original_stake": UNIT_STAKE,
            "refund": UNIT_STAKE,
            "status": "VOID",
            "void": True,
            "won": False,
            "dividend": None,
            "matched_combos": [],
            "actual_odds_override": None,
            "return": 0.0,
            "profit": 0.0,
        }
        if ticket.get("pair_key"):
            out_unresolved["pair_key"] = ticket["pair_key"]
        return out_unresolved

    reported_div = multi_div
    matched_combo_entries: List[Dict[str, Any]] = []
    if won:
        total_ret = 0.0
        matched_combo_divs: List[float] = []
        for combo_items in itertools.product(*(d.items() for d in leg_winner_mults)):
            w_runners = [w for w, _ in combo_items]
            mult = math.prod(m for _, m in combo_items)
            combo_div = 0.0
            ck = "-".join(str(w) if w is not None else "*" for w in w_runners)
            if by_combo and all(w is not None for w in w_runners):
                combo_div = float(by_combo.get(ck) or 0.0)
            if combo_div <= 0.0 and multi_div:
                combo_div = float(multi_div)
            if combo_div > 0.0:
                d_rounded = round(combo_div, 2)
                total_ret += d_rounded * orig_flexi_share * mult
                matched_combo_divs.append(d_rounded)
                matched_combo_entries.append({"combo": ck, "dividend": d_rounded})
        ret = round(total_ret, 2)
        if len(matched_combo_divs) == 1:
            reported_div = round(matched_combo_divs[0], 2)
        elif matched_combo_divs:
            reported_div = round(ret / (orig_flexi_share * max(1, hit_count)), 2)
    else:
        ret = 0.0

    out: Dict[str, Any] = {
        "category": category,
        "display": ticket["display"],
        "legs": [
            {
                "race_number": leg["race_number"],
                "runner_numbers": [int(x) for x in leg["runner_numbers"]],
                "runner_names": leg.get("runner_names") or [],
            }
            for leg in legs
        ],
        "effective_legs": effective_legs,
        "combinations": combos_orig,
        "combos_orig": combos_orig,
        "flexi_pct": orig_flexi_pct,
        "legs_won": legs_won,
        "hit_count": hit_count,
        "substitutions": substitutions,
        "has_substitutions": bool(substitutions),
        "unresolved_substitutions": unresolved_any,
        "abandoned_legs": abandoned_leg_nums,
        "stake": UNIT_STAKE,
        "effective_stake": UNIT_STAKE,
        "original_stake": UNIT_STAKE,
        "refund": 0.0,
        "status": "SETTLED",
        "void": False,
        "won": won,
        "dividend": reported_div,
        "matched_combos": matched_combo_entries,
        "actual_odds_override": None,
        "return": ret,
        "profit": round(ret - UNIT_STAKE, 2),
    }
    if ticket.get("pair_key"):
        out["pair_key"] = ticket["pair_key"]
    return out


def _settle_quaddie_ticket(
    ticket: Dict[str, Any],
    race_by_id: Dict[str, Dict[str, Any]],
    meeting_abandoned: bool = False,
) -> Optional[Dict[str, Any]]:
    """Backward-compatible wrapper around `_settle_multi_leg_ticket` for main Quaddie."""
    return _settle_multi_leg_ticket(
        ticket,
        race_by_id,
        category="quaddie",
        div_key="quaddie",
        meeting_abandoned=meeting_abandoned,
    )


def settle_race(
    race: Dict[str, Any],
    results: List[Dict[str, Any]],
    dividends: Dict[str, Any],
    bsp_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
    scratched_numbers: Optional[set] = None,
    top_fluc_by_runner: Optional[Dict[int, float]] = None,
    compute_shadow_v1: bool = True,
    final_sp_by_runner: Optional[Dict[str, Any]] = None,
    final_place_sp_by_runner: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Settle all pre-race recommendations on standardized $10 unit stakes (v2.0):
      - Win (`win_all` / `win_overlay`) with AU dead-heat divisor on Fixed SP / live / Top Fluc / Betfair BSP
        (Tote dividends are already operator-divided) + CLV (`clv_sp_pct`, `clv_bsp_pct`) + `minutes_to_jump`.
      - Place (`place_all`) & Each-Way (`each_way`, $5 Win + $5 Place = $10) respecting AU small-field rules
        (`<= 4` skip, `5-7` 2 places, `>= 8` 3 places) + dead-heat final-slot divisor + Place CLV.
      - Exotics (`quinella`, `exacta`, `trifecta`, `first4`) with partial scratching refunds, dead-heat
        multi-combo summing, and `matched_combos[]`.
      - Complete removal of SRM generation/settlement (`shadow_v1_0` ONLY — no `shadow_v1_2`).
    """
    pos_map = _finish_position_map(results)
    bsp_lookup = bsp_lookup or {}
    top_fluc_map = top_fluc_by_runner or {}
    scratched_set = set(scratched_numbers or set())
    runner_by_num: Dict[int, Dict[str, Any]] = {}
    for r in race.get("scored_runners") or []:
        rn_i = int(r.get("runner_number") or 0)
        if rn_i > 0:
            runner_by_num[rn_i] = r
        if r.get("is_scratched"):
            scratched_set.add(rn_i)

    active_runners_count = sum(
        1
        for r in (race.get("scored_runners") or [])
        if not r.get("is_scratched") and int(r.get("runner_number") or 0) not in scratched_set
    )
    if active_runners_count == 0 and results:
        active_runners_count = len({int(res.get("runner_number") or 0) for res in results if int(res.get("runner_number") or 0) > 0})
    places_paid = _compute_places_paid(race, active_runners_count)
    n_tied_1st = _compute_win_dead_heat_count(results)
    win_dh_mult = 1.0 / float(n_tied_1st)

    model_version = str(race.get("model_version") or resolve_model_version_for_date(race.get("date")))

    top4_order = [r["runner_number"] for r in sorted(results, key=lambda x: x["position"])[:4]]
    best_tote_win = dividends.get("best_tote_win") or {}
    best_tote_place = dividends.get("best_tote_place") or {}

    final_sp_map: Dict[str, Any] = dict(race.get("final_sp_by_runner") or {})
    if isinstance(final_sp_by_runner, dict):
        for k_sp, v_sp in final_sp_by_runner.items():
            if v_sp is not None:
                final_sp_map[str(k_sp)] = v_sp

    final_place_sp_map: Dict[str, Any] = dict(race.get("final_place_sp_by_runner") or {})
    if isinstance(final_place_sp_by_runner, dict):
        for k_psp, v_psp in final_place_sp_by_runner.items():
            if v_psp is not None:
                final_place_sp_map[str(k_psp)] = v_psp

    minutes_to_jump = race.get("minutes_to_jump")
    win_sel = race.get("win_selection")
    win_bet = None
    overlay_bet = None
    place_bet = None
    each_way_bet = None
    win_skipped_reason: Optional[str] = None
    win_silk_url: Optional[str] = None
    top_runner_won: Optional[bool] = None
    race_abandoned = is_abandoned_status(race.get("status"))
    has_official_results = bool(results)

    if win_sel:
        rn = int(win_sel["runner_number"])
        sr_win = runner_by_num.get(rn) or {}
        raw_silk = win_sel.get("silk_url") or sr_win.get("silk_url")
        win_silk_url = str(raw_silk).strip() if isinstance(raw_silk, str) and raw_silk.strip() else None
        finish_pos = pos_map.get(rn)
        is_scratched = rn in scratched_set
        is_void = is_scratched or race_abandoned or (not has_official_results)
        if not is_void:
            top_runner_won = finish_pos == 1

        live_price_pre = float(win_sel.get("live_price") or 0.0)
        max_cap = MAX_WIN_ODDS_V2_0 if model_version in ("v1.2", "v2.0") else None
        exceeds_max = bool(max_cap is not None and live_price_pre > max_cap)
        win_is_skipped = bool(
            win_sel.get("skipped")
            or float(win_sel.get("unit_stake", UNIT_STAKE)) <= 0.0
            or (1.0 < live_price_pre < MIN_WIN_ODDS)
            or exceeds_max
        )

        if win_is_skipped:
            if win_sel.get("skip_reason"):
                win_skipped_reason = win_sel.get("skip_reason")
            elif exceeds_max:
                win_skipped_reason = (
                    f"Skipped: Live odds ${live_price_pre:.2f} > ${MAX_WIN_ODDS_V1_2:.2f} max cap (longshot excluded)"
                )
            else:
                win_skipped_reason = (
                    f"Skipped: Live odds ${live_price_pre:.2f} < ${MIN_WIN_ODDS:.2f} min (heavy odds-on)"
                )
        else:
            tote_div = float(best_tote_win.get(str(rn)) or 0.0)
            closing_sp_val = float(final_sp_map.get(str(rn)) or 0.0)
            if closing_sp_val > 1.0:
                recorded_tote_sp = closing_sp_val
                tote_sp_source = "fixed_sp"
            elif tote_div > 1.0:
                recorded_tote_sp = tote_div
                tote_sp_source = "one_pool_win_div"
            else:
                recorded_tote_sp = 0.0
                tote_sp_source = None

            # Settle primary win_all on Fixed SP (matching tote_sp & clv_sp_pct), falling back to
            # One-Pool Tote (best_tote_win) only when Fixed SP is absent.
            used_tote_div = (closing_sp_val <= 1.0) and (tote_div > 1.0)
            sp_div = (
                closing_sp_val
                if closing_sp_val > 1.0
                else (tote_div if tote_div > 1.0 else float(win_sel.get("live_price") or win_sel.get("opening_price") or 0.0))
            )

            bsp_entry = bsp_lookup.get(normalize_horse_name(win_sel.get("name") or ""))
            win_bsp = bsp_entry.get("win_bsp") if bsp_entry else None
            place_bsp = bsp_entry.get("place_bsp") if bsp_entry else None
            effective_odds = sp_div if sp_div > 1.0 else (win_bsp or 0.0)

            top_fluc_val = top_fluc_map.get(rn)
            if not top_fluc_val:
                top_fluc_val = extract_pre_jump_top_fluc(
                    runner_by_num.get(rn),
                    scratched_runners=race.get("scratched_runners"),
                )
            if not top_fluc_val:
                tf_cands = [
                    float(v)
                    for v in (win_sel.get("top_fluc"), win_sel.get("opening_price"), win_sel.get("live_price"))
                    if v is not None and float(v) > 1.0
                ]
                top_fluc_val = round(max(tf_cands), 2) if tf_cands else None
            else:
                top_fluc_val = round(float(top_fluc_val), 2)

            race_state = str(race.get("state") or "").strip().upper()
            is_dead_heat_win = bool((not is_void) and finish_pos == 1 and n_tied_1st > 1)
            # AU dead-heat rule: Tote dividend (`best_tote_win`) is already operator-divided;
            # Fixed SP / live_price / Top Fluc / Betfair BSP must divide by `n_tied_1st`.
            win_settle_mult = 1.0 if used_tote_div else win_dh_mult

            if is_void:
                won = False
                stake = 0.0
                ret = 0.0
                profit = 0.0
                bsp_ret = 0.0 if win_bsp else None
                bsp_profit = 0.0 if win_bsp else None
                bsp_profit_net, bsp_comm_rate = compute_bsp_profit_net(
                    win_bsp, won=False, state=race_state, stake=UNIT_STAKE, is_void=True
                )
                tf_ret = 0.0 if top_fluc_val else None
                tf_profit = 0.0 if top_fluc_val else None
            else:
                won = finish_pos == 1
                stake = UNIT_STAKE
                ret = round(UNIT_STAKE * effective_odds * win_settle_mult, 2) if (won and effective_odds > 0) else 0.0
                profit = round(ret - UNIT_STAKE, 2)
                bsp_ret = round(UNIT_STAKE * win_bsp * win_dh_mult, 2) if (won and win_bsp) else (0.0 if win_bsp else None)
                bsp_profit = round(bsp_ret - UNIT_STAKE, 2) if bsp_ret is not None else None
                bsp_profit_net, bsp_comm_rate = compute_bsp_profit_net(
                    win_bsp,
                    won=won,
                    state=race_state,
                    stake=UNIT_STAKE,
                    is_void=False,
                    dead_heat_multiplier=win_dh_mult,
                )
                tf_ret = (
                    round(UNIT_STAKE * top_fluc_val * win_dh_mult, 2)
                    if (won and top_fluc_val and top_fluc_val > 1.0)
                    else (0.0 if top_fluc_val else None)
                )
                tf_profit = round(tf_ret - UNIT_STAKE, 2) if tf_ret is not None else None

            clv_sp_pct = compute_clv_pct(live_price_pre, recorded_tote_sp if recorded_tote_sp > 1.0 else None)
            clv_bsp_pct = compute_clv_pct(live_price_pre, win_bsp)

            win_bet = {
                "category": "win_all",
                "runner_number": rn,
                "runner_name": win_sel["name"],
                "silk_url": win_silk_url,
                "stake": stake,
                "won": won,
                "void": is_void,
                "scratched": is_scratched,
                "finish_position": finish_pos,
                "is_dead_heat": is_dead_heat_win,
                "dead_heat_count": n_tied_1st if is_dead_heat_win else 1,
                "settled_odds": round(effective_odds, 2),
                "tote_sp": round(recorded_tote_sp, 2) if recorded_tote_sp > 1.0 else None,
                "tote_sp_source": tote_sp_source,
                "one_pool_win_div": round(tote_div, 2) if tote_div > 1.0 else None,
                "betfair_bsp": win_bsp,
                "top_fluc": top_fluc_val,
                "top_fluc_return": tf_ret,
                "top_fluc_profit": tf_profit,
                "clv_sp_pct": clv_sp_pct,
                "clv_bsp_pct": clv_bsp_pct,
                "minutes_to_jump": minutes_to_jump,
                "actual_odds_override": None,
                "return": ret,
                "profit": profit,
                "bsp_return": bsp_ret,
                "bsp_profit": bsp_profit,
                "bsp_profit_net": bsp_profit_net,
                "bsp_commission_rate": bsp_comm_rate,
                "is_value_overlay": bool(win_sel.get("is_value_overlay")),
                "rated_price": win_sel.get("rated_price"),
                "live_price": win_sel.get("live_price"),
                "no_vig_edge_pct": win_sel.get("no_vig_edge_pct"),
                "selection_rule": win_sel.get("selection_rule"),
                "fluc_direction": (win_sel.get("market_fluc") or {}).get("direction", "Steady"),
                "fluc_pct": (win_sel.get("market_fluc") or {}).get("fluc_pct", 0.0),
            }

            if win_sel.get("is_value_overlay"):
                overlay_bet = dict(win_bet, category="win_overlay")

            # Place ($10) & Each-Way ($5 Win + $5 Place = $10) respecting AU small-field rules (>= 5 active)
            if places_paid >= 2:
                sr_obj = runner_by_num.get(rn) or {}
                live_place_pre = float(win_sel.get("live_place") or sr_obj.get("live_place") or 0.0)
                tote_place_div = float(best_tote_place.get(str(rn)) or 0.0)
                closing_place_sp = float(final_place_sp_map.get(str(rn)) or 0.0)
                used_tote_place = tote_place_div > 1.0
                eff_place_odds = (
                    tote_place_div
                    if used_tote_place
                    else (closing_place_sp if closing_place_sp > 1.0 else (live_place_pre if live_place_pre > 1.0 else (place_bsp or 0.0)))
                )
                placed, place_dh_mult, n_tied_place = _compute_place_dead_heat_multiplier(
                    results, finish_pos, places_paid
                )
                place_settle_mult = 1.0 if used_tote_place else place_dh_mult
                is_dh_place = bool((not is_void) and placed and place_dh_mult < 1.0)
                place_clv_sp = compute_clv_pct(
                    live_place_pre if live_place_pre > 1.0 else None,
                    closing_place_sp if closing_place_sp > 1.0 else None,
                )
                place_clv_bsp = compute_clv_pct(
                    live_place_pre if live_place_pre > 1.0 else None,
                    place_bsp,
                )

                if is_void:
                    p_stake = 0.0
                    p_ret = 0.0
                    p_profit = 0.0
                    p_won = False
                    p_bsp_ret = 0.0 if place_bsp else None
                    p_bsp_profit = 0.0 if place_bsp else None
                    p_bsp_net, _ = compute_bsp_profit_net(
                        place_bsp, won=False, state=race_state, stake=UNIT_STAKE, is_void=True
                    )
                    ew_stake = 0.0
                    ew_ret = 0.0
                    ew_profit = 0.0
                else:
                    p_won = placed
                    p_stake = UNIT_STAKE
                    p_ret = (
                        round(UNIT_STAKE * eff_place_odds * place_settle_mult, 2)
                        if (p_won and eff_place_odds > 0)
                        else 0.0
                    )
                    p_profit = round(p_ret - UNIT_STAKE, 2)
                    p_bsp_ret = (
                        round(UNIT_STAKE * place_bsp * place_dh_mult, 2)
                        if (p_won and place_bsp)
                        else (0.0 if place_bsp else None)
                    )
                    p_bsp_profit = round(p_bsp_ret - UNIT_STAKE, 2) if p_bsp_ret is not None else None
                    p_bsp_net, _ = compute_bsp_profit_net(
                        place_bsp,
                        won=p_won,
                        state=race_state,
                        stake=UNIT_STAKE,
                        is_void=False,
                        dead_heat_multiplier=place_dh_mult,
                    )
                    ew_stake = round(EACH_WAY_WIN_STAKE + EACH_WAY_PLACE_STAKE, 2)
                    ew_win_ret = (
                        round(EACH_WAY_WIN_STAKE * effective_odds * win_settle_mult, 2)
                        if (won and effective_odds > 0)
                        else 0.0
                    )
                    ew_place_ret = (
                        round(EACH_WAY_PLACE_STAKE * eff_place_odds * place_settle_mult, 2)
                        if (p_won and eff_place_odds > 0)
                        else 0.0
                    )
                    ew_ret = round(ew_win_ret + ew_place_ret, 2)
                    ew_profit = round(ew_ret - ew_stake, 2)

                place_bet = {
                    "category": "place_all",
                    "runner_number": rn,
                    "runner_name": win_sel["name"],
                    "stake": p_stake,
                    "won": p_won,
                    "void": is_void,
                    "scratched": is_scratched,
                    "finish_position": finish_pos,
                    "places_paid": places_paid,
                    "is_dead_heat": is_dh_place,
                    "dead_heat_multiplier": round(place_dh_mult, 4) if p_won else 0.0,
                    "dead_heat_count": n_tied_place if is_dh_place else 1,
                    "live_place": round(live_place_pre, 2) if live_place_pre > 1.0 else None,
                    "sp_place": round(closing_place_sp, 2) if closing_place_sp > 1.0 else None,
                    "one_pool_place_div": round(tote_place_div, 2) if tote_place_div > 1.0 else None,
                    "betfair_place_bsp": place_bsp,
                    "settled_odds": round(eff_place_odds, 2) if eff_place_odds > 0 else 0.0,
                    "place_clv_sp_pct": place_clv_sp,
                    "place_clv_bsp_pct": place_clv_bsp,
                    "return": p_ret,
                    "profit": p_profit,
                    "bsp_return": p_bsp_ret,
                    "bsp_profit": p_bsp_profit,
                    "bsp_profit_net": p_bsp_net,
                }

                each_way_bet = {
                    "category": "each_way",
                    "runner_number": rn,
                    "runner_name": win_sel["name"],
                    "stake": ew_stake,
                    "win_stake": 0.0 if is_void else EACH_WAY_WIN_STAKE,
                    "place_stake": 0.0 if is_void else EACH_WAY_PLACE_STAKE,
                    "won": bool((not is_void) and (won or p_won)),
                    "win_won": bool((not is_void) and won),
                    "place_won": bool((not is_void) and p_won),
                    "void": is_void,
                    "scratched": is_scratched,
                    "finish_position": finish_pos,
                    "places_paid": places_paid,
                    "return": ew_ret,
                    "profit": ew_profit,
                }

    exotics = race.get("exotics") or {}
    exotic_settlements: Dict[str, Any] = {}

    for ex_key, req_len, is_unord in (
        ("quinella", 2, True),
        ("exacta", 2, False),
        ("trifecta", 3, False),
        ("first4", 4, False),
    ):
        settled_ex = settle_single_exotic(
            ex_key=ex_key,
            ticket=exotics.get(ex_key),
            top4_order=top4_order,
            dividends=dividends,
            scratched_set=scratched_set,
            required_order_len=req_len,
            results=results,
            unordered_pair=is_unord,
        )
        if settled_ex is not None:
            exotic_settlements[ex_key] = settled_ex

    weather_obj = race.get("weather") or {}
    weather_wind_valid = has_valid_weather_wind(weather_obj)
    raw_w_kph = weather_obj.get("wind_kph") if weather_obj.get("wind_kph") is not None else weather_obj.get("wind_speed_kmh")
    race_wind_kph = round(float(raw_w_kph), 1) if weather_wind_valid and raw_w_kph is not None else None

    top_runner = (race.get("scored_runners") or [None])[0]
    factor_scores: Dict[str, Any] = {}
    factor_populated: Dict[str, bool] = {}
    if top_runner:
        for a in (top_runner.get("locked_audit_23pt") or top_runner.get("audit_23pt") or []):
            fk = a.get("key")
            if not fk:
                continue
            is_pop = bool(a.get("populated", a.get("has_data", False)))
            if fk == "wind_impact":
                is_pop = is_pop or weather_wind_valid
                if race_wind_kph is None and is_pop and a.get("wind_kph") is not None:
                    race_wind_kph = round(float(a["wind_kph"]), 1)
            factor_populated[fk] = is_pop
            if is_pop or a.get("has_data"):
                factor_scores[fk] = a["score"]
    fluc_dir = (
        (win_bet or {}).get("fluc_direction")
        or ((win_sel or {}).get("market_fluc") or {}).get("direction")
        or "Steady"
    )

    pricing_mode = str(
        race.get("pricing_mode")
        or (
            "convex_log_pool"
            if model_version == "v2.0"
            else ("benter_log_pool" if model_version == "v1.2" else "legacy_72_28")
        )
    )

    settlement_doc: Dict[str, Any] = {
        "settlement_id": race["race_id"],
        "kind": "race",
        "model_version": model_version,
        "pricing_mode": pricing_mode,
        "race_id": race["race_id"],
        "date": race.get("date"),
        "meeting_slug": race.get("meeting_slug"),
        "meeting_name": race.get("meeting_name"),
        "state": race.get("state"),
        "tier": race.get("tier", "Provincial"),
        "race_number": race.get("race_number"),
        "race_name": race.get("name"),
        "track_condition": race.get("track_condition"),
        "final_track_condition": race.get("final_track_condition"),
        "track_condition_band": race.get("track_condition_band", "Good"),
        "distance": race.get("distance", 0),
        "distance_band": race.get("distance_band", "Sprint"),
        "fluc_direction": fluc_dir,
        "wind_kph": race_wind_kph,
        "minutes_to_jump": minutes_to_jump,
        "protest_lodged": bool(race.get("protest_lodged")),
        "protest_upheld": bool(race.get("protest_upheld")),
        "protest_summary": race.get("protest_summary") or "",
        "top4_order": top4_order,
        "win_silk_url": win_silk_url,
        "win_all": win_bet,
        "win_overlay": overlay_bet,
        "place_all": place_bet,
        "each_way": each_way_bet,
        "win_skipped_reason": win_skipped_reason,
        "top_runner_won": top_runner_won,
        "quinella": exotic_settlements.get("quinella"),
        "exacta": exotic_settlements.get("exacta"),
        "trifecta": exotic_settlements.get("trifecta"),
        "first4": exotic_settlements.get("first4"),
        "quaddie": None,
        "top_runner_factor_scores": factor_scores,
        "top_runner_factor_populated": factor_populated,
        "bsp_reconciled": bool(win_bet and win_bet.get("betfair_bsp") is not None),
        "bsp_commission_rate": get_betfair_commission_rate(race.get("state")),
    }

    # Shadow v1.0 ONLY (never add shadow_v1_2; v1.2 is archived read-only for 2026-12-23..2026-12-31)
    if compute_shadow_v1 and model_version != "v1.0":
        scored_list = _extract_locked_scored_runners(race.get("scored_runners") or [])
        if scored_list and any(isinstance(r, dict) and r.get("audit_23pt") for r in scored_list):
            v1_cfg = {
                **load_factor_weights_v1(),
                "pricing_mode": "legacy_72_28",
                "selection_rule": "p_model",
                "max_win_odds": None,
                "passive_exotics": False,
            }
            shadow_runners = rescore_runners_with_weights(scored_list, v1_cfg)
            shadow_race = {
                **race,
                "model_version": "v1.0",
                "scored_runners": shadow_runners,
            }
            shadow_pricing = price_and_generate_bets(shadow_race, weights_cfg=v1_cfg)
            shadow_race.update(shadow_pricing)
            shadow_settled = settle_race(
                shadow_race,
                results=results,
                dividends=dividends,
                bsp_lookup=bsp_lookup,
                scratched_numbers=scratched_set,
                top_fluc_by_runner=top_fluc_map,
                compute_shadow_v1=False,
                final_sp_by_runner=final_sp_map,
                final_place_sp_by_runner=final_place_sp_map,
            )
            curr_top_num = int((win_sel or {}).get("runner_number") or 0)
            v10_sel = shadow_pricing.get("win_selection") or {}
            v10_top_num = int(v10_sel.get("runner_number") or 0)
            settlement_doc["shadow_v1_0"] = {
                "model_version": "v1.0",
                "top_runner_number": v10_top_num or None,
                "top_runner_name": v10_sel.get("name"),
                "rank_changed": bool(curr_top_num and v10_top_num and curr_top_num != v10_top_num),
                "fluc_direction": shadow_settled.get("fluc_direction", "Steady"),
                "win_all": shadow_settled.get("win_all"),
                "win_overlay": shadow_settled.get("win_overlay"),
                "place_all": shadow_settled.get("place_all"),
                "each_way": shadow_settled.get("each_way"),
                "win_skipped_reason": shadow_settled.get("win_skipped_reason"),
                "top_runner_won": shadow_settled.get("top_runner_won"),
                "quinella": shadow_settled.get("quinella"),
                "exacta": shadow_settled.get("exacta"),
                "trifecta": shadow_settled.get("trifecta"),
                "first4": shadow_settled.get("first4"),
                "top_runner_factor_scores": shadow_settled.get("top_runner_factor_scores") or {},
                "top_runner_factor_populated": shadow_settled.get("top_runner_factor_populated") or {},
            }

    return settlement_doc


def settle_meeting_multis(
    meeting: Dict[str, Any],
    meeting_races: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Pack all meeting-level multi-leg bets (`quaddie`, `early_quaddie`, `running_doubles[]`)
    into ONE single `settlements` doc per meeting (`settlement_id: quaddie_{date}_{slug}`,
    `kind: "meeting_multis"` — read-cost neutral, zero new Firestore collections, and backward-
    compatible with legacy `kind: "quaddie"` readers because top-level `quaddie` is preserved!).
    """
    race_by_id = {r["race_id"]: r for r in meeting_races if r.get("race_id")}
    meeting_abandoned = is_abandoned_status(meeting.get("status"))

    q_ticket = meeting.get("quaddie_ticket")
    eq_ticket = meeting.get("early_quaddie_ticket")
    rd_tickets = meeting.get("running_double_tickets") or []

    quaddie_settled = (
        _settle_multi_leg_ticket(q_ticket, race_by_id, category="quaddie", div_key="quaddie", meeting_abandoned=meeting_abandoned)
        if q_ticket
        else None
    )
    eq_settled = (
        _settle_multi_leg_ticket(eq_ticket, race_by_id, category="early_quaddie", div_key="early_quaddie", meeting_abandoned=meeting_abandoned)
        if eq_ticket
        else None
    )
    rd_settled_list: List[Dict[str, Any]] = []
    for rdt in rd_tickets:
        res_rd = _settle_multi_leg_ticket(
            rdt, race_by_id, category="running_double", div_key="running_double", meeting_abandoned=meeting_abandoned
        )
        if res_rd is not None:
            rd_settled_list.append(res_rd)

    if quaddie_settled is None and eq_settled is None and not rd_settled_list:
        return None

    model_version = str(meeting.get("model_version") or resolve_model_version_for_date(meeting.get("date")))
    meeting_state = str(meeting.get("state") or "").strip().upper()
    if not meeting_state:
        for r in meeting_races:
            st = str(r.get("state") or "").strip().upper()
            if st:
                meeting_state = st
                break

    multis_doc: Dict[str, Any] = {
        "settlement_id": f"quaddie_{meeting['date']}_{meeting['meeting_slug']}",
        "kind": "meeting_multis",
        "model_version": model_version,
        "date": meeting["date"],
        "meeting_slug": meeting["meeting_slug"],
        "meeting_name": meeting.get("display_name") or meeting.get("name"),
        "state": meeting_state,
        "tier": meeting.get("tier", "Provincial"),
        "track_condition": meeting.get("track_condition"),
        "track_condition_band": meeting.get("track_condition_band", "Good"),
        "distance_band": "All",
        "fluc_direction": "All",
        "quaddie": quaddie_settled,
        "early_quaddie": eq_settled,
        "running_doubles": rd_settled_list,
    }

    # Shadow v1.0 parallel multi-leg settlement (shadow_v1_0 ONLY)
    if model_version != "v1.0":
        v1_cfg = {
            **load_factor_weights_v1(),
            "pricing_mode": "legacy_72_28",
            "selection_rule": "p_model",
            "max_win_odds": None,
            "passive_exotics": False,
        }
        shadow_races: List[Dict[str, Any]] = []
        for r in meeting_races:
            scored_list = _extract_locked_scored_runners(r.get("scored_runners") or [])
            if scored_list and any(isinstance(x, dict) and x.get("audit_23pt") for x in scored_list):
                s_runners = rescore_runners_with_weights(scored_list, v1_cfg)
                s_race = {**r, "model_version": "v1.0", "scored_runners": s_runners}
                s_pricing = price_and_generate_bets(s_race, weights_cfg=v1_cfg)
                s_race.update(s_pricing)
                shadow_races.append(s_race)
            else:
                shadow_races.append(r)

        s_by_id = {sr["race_id"]: sr for sr in shadow_races if sr.get("race_id")}
        sh_q_ticket = build_meeting_quaddie(meeting, shadow_races)
        sh_q_settled = (
            _settle_multi_leg_ticket(sh_q_ticket, s_by_id, category="quaddie", div_key="quaddie", meeting_abandoned=meeting_abandoned)
            if sh_q_ticket
            else None
        )
        sh_eq_ticket = build_meeting_early_quaddie(meeting, shadow_races)
        sh_eq_settled = (
            _settle_multi_leg_ticket(sh_eq_ticket, s_by_id, category="early_quaddie", div_key="early_quaddie", meeting_abandoned=meeting_abandoned)
            if sh_eq_ticket
            else None
        )
        sh_rd_tickets = build_meeting_running_doubles(meeting, shadow_races)
        sh_rd_settled = [
            x
            for x in (
                _settle_multi_leg_ticket(
                    t, s_by_id, category="running_double", div_key="running_double", meeting_abandoned=meeting_abandoned
                )
                for t in sh_rd_tickets
            )
            if x is not None
        ]
        if sh_q_settled is not None or sh_eq_settled is not None or sh_rd_settled:
            multis_doc["shadow_v1_0"] = {
                "model_version": "v1.0",
                "quaddie": sh_q_settled,
                "early_quaddie": sh_eq_settled,
                "running_doubles": sh_rd_settled,
            }

    return multis_doc


def settle_meeting_quaddie(
    meeting: Dict[str, Any],
    meeting_races: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Backward-compatible meeting Quaddie entry point.
    Delegates to `settle_meeting_multis()` so all meeting-level multis share 1 doc/meeting.
    """
    doc = settle_meeting_multis(meeting, meeting_races)
    if doc is None or doc.get("quaddie") is None:
        return doc
    return doc
