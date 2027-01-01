from __future__ import annotations

import itertools
import math
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.src.engine.pricing import (
    MAX_WIN_ODDS_V1_2,
    MIN_SRM_FIELD_SIZE,
    MIN_SRM_TOP4_FIELD_SIZE,
    MIN_WIN_ODDS,
    UNIT_STAKE,
    build_meeting_quaddie,
    get_srm_haircut,
    get_srm_min_odds,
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

# Published 2026 Betfair Australia thoroughbred Market Base Rates (MBR):
# - NSW & ACT: 10% (0.90 net winning profit multiplier)
# - VIC, QLD, SA, WA, TAS, NT: 8% (0.92 net winning profit multiplier)
# - NZ / International: 6% (0.94 net winning profit multiplier)
BETFAIR_MBR_NSW_ACT = 0.10
BETFAIR_MBR_AU_OTHER = 0.08
BETFAIR_MBR_INTL = 0.06
_AU_STATES_8PCT = {"VIC", "QLD", "SA", "WA", "TAS", "NT"}
_AU_STATES_10PCT = {"NSW", "ACT"}


def get_betfair_commission_rate(state: Optional[str]) -> float:
    """Return the published 2026 Betfair Australia thoroughbred MBR for a race state."""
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
) -> Tuple[Optional[float], float]:
    """
    Compute Betfair BSP net profit after 2026 state-based Market Base Rate commission.
    Returns `(bsp_profit_net, commission_rate)`. Losing bets remain `-stake`.
    """
    comm_rate = get_betfair_commission_rate(state)
    if win_bsp is None or float(win_bsp) <= 1.0:
        return None, comm_rate
    if is_void:
        return 0.0, comm_rate
    if won:
        return round((float(win_bsp) - 1.0) * float(stake) * (1.0 - comm_rate), 2), comm_rate
    return round(-float(stake), 2), comm_rate


def _finish_position_map(results: List[Dict[str, Any]]) -> Dict[int, int]:
    return {int(r["runner_number"]): int(r["position"]) for r in results if int(r.get("position") or 0) > 0}


def _srm_leg_won(pos: Optional[int], market: str) -> bool:
    if pos is None or pos <= 0:
        return False
    m = (market or "").lower()
    if "top 2" in m:
        return pos <= 2
    if "top 3" in m:
        return pos <= 3
    if "top 4" in m:
        return pos <= 4
    if "top 10" in m:
        return pos <= 10
    return pos == 1


def expand_exotic_combos(legs: List[List[int]]) -> List[Tuple[int, ...]]:
    """
    Expand any exotic leg structure (boxed, standout, banker, or mixed positional legs)
    into all valid distinct ordered runner tuples of length len(legs).
    """
    if not legs:
        return []
    k = len(legs)
    cleaned_legs = [list(dict.fromkeys(int(rn) for rn in leg if int(rn) > 0)) for leg in legs]
    if any(not leg for leg in cleaned_legs):
        return []
    return [combo for combo in itertools.product(*cleaned_legs) if len(set(combo)) == k]


def _build_winning_exotic_combos(
    top4_order: List[int],
    results: Optional[List[Dict[str, Any]]],
    required_order_len: int,
) -> List[Tuple[int, ...]]:
    """
    Build all valid ordered winning combinations of length `required_order_len`, accounting for
    official dead heats in any position 1..required_order_len (e.g., 4th-place dead heat between #1 and #9
    yields both (11,3,8,1) and (11,3,8,9); 1st-place dead heat between #2 and #9 yields both (2,9,...) and (9,2,...)).
    """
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
            valid = [c for c in dict.fromkeys(prefixes) if len(c) == required_order_len and len(set(c)) == required_order_len]
            if valid:
                return valid
    if len(top4_order) >= required_order_len:
        return [tuple(int(x) for x in top4_order[:required_order_len])]
    return []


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
) -> Optional[Dict[str, Any]]:
    """
    Settle an Exacta (len=2), Trifecta (len=3), or First 4 (len=4) ticket under the
    exact combination-level partial-refund scratching model & dead-heat combo dividend matching:
      - combos_live == 0 -> VOID (effective_stake=0.0, refund=10.0, return=0.0, profit=0.0)
      - 0 < combos_live < combos_orig -> PARTIAL (effective_stake=round(10 * live/orig, 2),
        refund=round(10 - effective_stake, 2), winning return uses original flexi share 10/combos_orig)
      - combos_live == combos_orig -> standard $10.00 flexi stake unchanged.
      - Dead-heat matches look up exact `dividends[f"{ex_key}_by_combo"]["a-b-..."]` and sum all matched combos.
    """
    if (
        not ticket
        or ticket.get("skipped")
        or float(ticket.get("unit_stake", UNIT_STAKE)) <= 0.0
        or len(top4_order) < required_order_len
    ):
        return None

    raw_legs = ticket.get("legs") or []
    if len(raw_legs) != required_order_len:
        return None

    orig_combos = expand_exotic_combos(raw_legs)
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
            "actual_odds_override": None,
            "return": 0.0,
            "profit": 0.0,
        }

    is_partial = combos_live < combos_orig
    effective_stake = round(UNIT_STAKE * combos_live / combos_orig, 2) if is_partial else UNIT_STAKE
    refund = round(UNIT_STAKE - effective_stake, 2) if is_partial else 0.0

    winning_combos = _build_winning_exotic_combos(top4_order, results, required_order_len)
    live_set = set(live_combos)
    matched_combos = [c for c in winning_combos if c in live_set]
    won = bool(matched_combos)

    matched_divs: List[float] = []
    if won:
        for mc in matched_combos:
            ck = "-".join(str(x) for x in mc)
            d_val = float(by_combo_map.get(ck) or 0.0) if isinstance(by_combo_map, dict) else 0.0
            if d_val <= 0.0:
                d_val = fallback_div
            if d_val > 0.0:
                matched_divs.append(d_val)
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
    Determine the official AU Tote substitute runner for a Quaddie leg:
      1) Official feed substitute (`official_substitute` / `substitute`) if non-scratched.
      2) Lowest non-scratched final win SP / odds (`final_sp_by_runner`, then `scored_runners` `live_win` / `flucs[-1]`),
         breaking exact ties by `favourite=True` first and then lowest saddlecloth number (standard AU TAB rule).
      3) If neither official sub nor valid non-scratched odds exist, return (None, '', 'unresolved') — never guess.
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

    # 1) Explicit official substitute from feed
    for sub_key in ("official_substitute", "substitute", "tote_substitute"):
        raw_sub = race.get(sub_key)
        if raw_sub is not None:
            try:
                sub_i = int(raw_sub)
                if sub_i > 0 and sub_i not in scratched_set:
                    return sub_i, _name_of(sub_i), "official_feed"
            except (TypeError, ValueError):
                pass

    # 2) Lowest non-scratched final SP / live win odds
    final_sp_map = race.get("final_sp_by_runner") or {}
    candidates: List[Tuple[float, int, int]] = []  # (odds, fav_tiebreak 0=fav/1=non, runner_number)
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


def _settle_quaddie_ticket(
    ticket: Dict[str, Any],
    race_by_id: Dict[str, Dict[str, Any]],
    meeting_abandoned: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Settle a 4-leg $10 flexi Quaddie under standard Australian Tote substitute & abandoned-leg rules:
      - Keeps effective_stake = $10.00 and combos_orig unchanged for individual runner scratchings.
      - Replaces every scratched runner in any leg with the leg's official substitute / SP favourite,
        PRESERVING duplicate slots (no deduplication, e.g. [8, 5] with #8 SCR & sub #5 -> [5, 5]).
      - Computes hit_count as the product of matching occurrences of the leg winner(s) across all 4 legs,
        paying dividend * (10.0 / combos_orig) * hit_count.
      - Handles abandoned legs: if official quaddie dividend > 0 was declared on a run pool, all selections
        in the abandoned leg count as live winners; otherwise VOIDs the Quaddie with $10.00 refund.
    """
    legs = ticket.get("legs") or []
    if len(legs) != 4:
        return None

    quaddie_div: Optional[float] = None
    abandoned_leg_nums: List[int] = []
    leg_races: List[Dict[str, Any]] = []

    for leg in legs:
        r = race_by_id.get(leg["race_id"])
        if not r:
            return None
        r_status = (r.get("status") or "").strip().lower()
        is_abandoned_leg = r_status == "abandoned" or meeting_abandoned
        has_results = bool(r.get("results") or [])
        if not has_results and not is_abandoned_leg:
            return None  # Not all 4 legs finalized yet
        if is_abandoned_leg and not has_results:
            abandoned_leg_nums.append(int(leg["race_number"]))
        leg_races.append(r)

    # Prefer final leg's main Quaddie dividend & per-combo map first so an Early Quaddie on R4 never overrides R7/R8
    quaddie_by_combo: Dict[str, float] = {}
    for r in reversed(leg_races):
        r_divs = r.get("dividends") or {}
        if quaddie_div is None:
            q_div = r_divs.get("quaddie")
            if q_div and float(q_div) > 0:
                quaddie_div = float(q_div)
        if not quaddie_by_combo and isinstance(r_divs.get("quaddie_by_combo"), dict) and r_divs["quaddie_by_combo"]:
            quaddie_by_combo = {str(k): float(v) for k, v in r_divs["quaddie_by_combo"].items() if float(v or 0) > 0}
        if quaddie_div is not None and quaddie_by_combo:
            break

    combos_orig = int(ticket.get("combinations") or 0)
    if combos_orig <= 0:
        combos_orig = 1
        for leg in legs:
            combos_orig *= max(1, len(leg.get("runner_numbers") or []))
    orig_flexi_share = UNIT_STAKE / combos_orig
    orig_flexi_pct = round(orig_flexi_share * 100.0, 2)

    # Abandoned Quaddie check: if any leg is abandoned and no official run-pool dividend was declared -> VOID
    if abandoned_leg_nums and not (quaddie_div and quaddie_div > 0 and len(abandoned_leg_nums) < 4):
        return {
            "category": "quaddie",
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
            "actual_odds_override": None,
            "return": 0.0,
            "profit": 0.0,
        }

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

        # Abandoned leg inside a run pool with official dividend -> all selections in this leg are winners
        if r_status == "abandoned" and not results:
            effective_legs.append(list(orig_runners))
            leg_match_counts.append(len(orig_runners))
            leg_winner_mults.append({None: len(orig_runners)})
            continue

        scratched_set = _collect_race_scratched_set(r)
        # Preserve duplicates strictly as a list (NO set deduplication!)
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
                            "duplicate_share": False,  # updated right below once full eff_runners is built
                        }
                    )
            else:
                eff_runners.append(rn)

        # Mark duplicate_share=True whenever the substitute appears >= 2 times in this leg's effective slots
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

    reported_div = quaddie_div
    if won:
        total_ret = 0.0
        matched_combo_divs: List[float] = []
        for combo_items in itertools.product(*(d.items() for d in leg_winner_mults)):
            w_runners = [w for w, _ in combo_items]
            mult = math.prod(m for _, m in combo_items)
            combo_div = 0.0
            if quaddie_by_combo and all(w is not None for w in w_runners):
                ck = "-".join(str(w) for w in w_runners)
                combo_div = float(quaddie_by_combo.get(ck) or 0.0)
            if combo_div <= 0.0 and quaddie_div:
                combo_div = float(quaddie_div)
            if combo_div > 0.0:
                total_ret += combo_div * orig_flexi_share * mult
                matched_combo_divs.append(combo_div)
        ret = round(total_ret, 2)
        if len(matched_combo_divs) == 1:
            reported_div = round(matched_combo_divs[0], 2)
        elif matched_combo_divs:
            # Effective per-unit dividend across multiple matched dead-heat combos
            reported_div = round(ret / (orig_flexi_share * max(1, hit_count)), 2)
    else:
        ret = 0.0

    return {
        "category": "quaddie",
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
        "actual_odds_override": None,
        "return": ret,
        "profit": round(ret - UNIT_STAKE, 2),
    }


def settle_race(
    race: Dict[str, Any],
    results: List[Dict[str, Any]],
    dividends: Dict[str, Any],
    bsp_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
    scratched_numbers: Optional[set] = None,
    top_fluc_by_runner: Optional[Dict[int, float]] = None,
    compute_shadow_v1: bool = True,
    final_sp_by_runner: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Settle all pre-race recommendations on standardized $10 unit stakes.
    - Voids bets ($0 stake / $0 return) when the selection or any SRM leg is scratched or lacks a valid finishing position.
    - Applies progressive correlation haircuts (0.75x / 0.68x / 0.62x) on SRM Harville odds.
    - Preserves actual_odds_override hook for manual settlement edits in Tab 2.
    - Attaches Betfair BSP Win/Place prices and passive pre-jump Top Fluc execution benchmark.
    - For v1.1 races (2026-12-06+), attaches `shadow_v1_0` re-ranked & settled from stored 25-point factor scores at $0 API cost.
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

    model_version = str(race.get("model_version") or resolve_model_version_for_date(race.get("date")))

    top4_order = [r["runner_number"] for r in sorted(results, key=lambda x: x["position"])[:4]]
    best_tote_win = dividends.get("best_tote_win") or {}
    final_sp_map: Dict[str, Any] = dict(race.get("final_sp_by_runner") or {})
    if isinstance(final_sp_by_runner, dict):
        for k_sp, v_sp in final_sp_by_runner.items():
            if v_sp is not None:
                final_sp_map[str(k_sp)] = v_sp

    win_sel = race.get("win_selection")
    win_bet = None
    overlay_bet = None
    win_skipped_reason: Optional[str] = None
    top_runner_won: Optional[bool] = None
    race_abandoned = str(race.get("status") or "").strip().lower() == "abandoned"
    has_official_results = bool(results)

    if win_sel:
        rn = int(win_sel["runner_number"])
        finish_pos = pos_map.get(rn)
        is_scratched = rn in scratched_set
        # Only void if explicitly scratched in official feed or race is abandoned / lacks official results.
        # Non-scratched unplaced runners outside an initial Top-4-only result are graded as unplaced losses.
        is_void = is_scratched or race_abandoned or (not has_official_results)
        if not is_void:
            top_runner_won = finish_pos == 1

        live_price_pre = float(win_sel.get("live_price") or 0.0)
        exceeds_v12_max = bool(model_version == "v1.2" and live_price_pre > MAX_WIN_ODDS_V1_2)
        win_is_skipped = bool(
            win_sel.get("skipped")
            or float(win_sel.get("unit_stake", UNIT_STAKE)) <= 0.0
            or (1.0 < live_price_pre < MIN_WIN_ODDS)
            or exceeds_v12_max
        )

        if win_is_skipped:
            if win_sel.get("skip_reason"):
                win_skipped_reason = win_sel.get("skip_reason")
            elif exceeds_v12_max:
                win_skipped_reason = (
                    f"Skipped: Live odds ${live_price_pre:.2f} > ${MAX_WIN_ODDS_V1_2:.2f} max cap (longshot excluded)"
                )
            else:
                win_skipped_reason = (
                    f"Skipped: Live odds ${live_price_pre:.2f} < ${MIN_WIN_ODDS:.2f} min (heavy odds-on)"
                )
        else:
            tote_div = float(best_tote_win.get(str(rn)) or 0.0)
            # Same-pool CLV rule: `tote_sp` stores Fixed SP (`final_sp_by_runner`) consistently across
            # BOTH winners and losers wherever available (falling back to One Pool `best_tote_win` only
            # when Fixed SP is absent), while `one_pool_win_div` preserves the One Pool win dividend and
            # `effective_odds` continues settling winning bets on `tote_div` (zero P/L drift).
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
            sp_div = (
                tote_div
                if tote_div > 1.0
                else (closing_sp_val if closing_sp_val > 1.0 else float(win_sel.get("live_price") or win_sel.get("opening_price") or 0.0))
            )

            bsp_entry = bsp_lookup.get(normalize_horse_name(win_sel.get("name") or ""))
            win_bsp = bsp_entry.get("win_bsp") if bsp_entry else None
            effective_odds = sp_div if sp_div > 1.0 else (win_bsp or 0.0)

            # Strictly pre-jump Top Fluc (passive execution benchmark only; never alters picks or $10 flat stake)
            top_fluc_val = top_fluc_map.get(rn)
            if not top_fluc_val:
                top_fluc_val = extract_pre_jump_top_fluc(runner_by_num.get(rn))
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
                ret = round(UNIT_STAKE * effective_odds, 2) if (won and effective_odds > 0) else 0.0
                profit = round(ret - UNIT_STAKE, 2)
                bsp_ret = round(UNIT_STAKE * win_bsp, 2) if (won and win_bsp) else (0.0 if win_bsp else None)
                bsp_profit = round(bsp_ret - UNIT_STAKE, 2) if bsp_ret is not None else None
                bsp_profit_net, bsp_comm_rate = compute_bsp_profit_net(
                    win_bsp, won=won, state=race_state, stake=UNIT_STAKE, is_void=False
                )
                tf_ret = round(UNIT_STAKE * top_fluc_val, 2) if (won and top_fluc_val and top_fluc_val > 1.0) else (0.0 if top_fluc_val else None)
                tf_profit = round(tf_ret - UNIT_STAKE, 2) if tf_ret is not None else None

            win_bet = {
                "category": "win_all",
                "runner_number": rn,
                "runner_name": win_sel["name"],
                "stake": stake,
                "won": won,
                "void": is_void,
                "scratched": is_scratched,
                "finish_position": finish_pos,
                "settled_odds": round(effective_odds, 2),
                "tote_sp": round(recorded_tote_sp, 2) if recorded_tote_sp > 1.0 else None,
                "tote_sp_source": tote_sp_source,
                "one_pool_win_div": round(tote_div, 2) if tote_div > 1.0 else None,
                "betfair_bsp": win_bsp,
                "top_fluc": top_fluc_val,
                "top_fluc_return": tf_ret,
                "top_fluc_profit": tf_profit,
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
                "fluc_direction": (win_sel.get("market_fluc") or {}).get("direction", "Steady"),
                "fluc_pct": (win_sel.get("market_fluc") or {}).get("fluc_pct", 0.0),
            }

            if win_sel.get("is_value_overlay"):
                overlay_bet = dict(win_bet, category="win_overlay")

    # Same Race Multi settlement (Sportsbet field-size gates -> tiered min odds gate -> progressive haircuts & voiding)
    active_runners_count = sum(
        1
        for r in (race.get("scored_runners") or [])
        if not r.get("is_scratched") and int(r.get("runner_number") or 0) not in scratched_set
    )
    srm_settlements: List[Dict[str, Any]] = []
    for combo in race.get("srm_combos") or []:
        leg_count = int(combo.get("leg_count") or len(combo.get("legs") or []))
        raw_harville = float(combo.get("raw_harville_odds") or combo.get("estimated_odds") or 1.0)
        haircut = float(combo.get("haircut_factor") or get_srm_haircut(leg_count))
        min_odds_gate = float(combo.get("min_odds_gate") or get_srm_min_odds(leg_count))
        est_odds = round(float(combo.get("estimated_odds") or max(1.25, raw_harville * haircut)), 2)

        # Never stake or count skipped SRMs (field size < 5, 5-runner Top 4 cap, or < tiered min odds)
        field_gated = (active_runners_count > 0 and active_runners_count < MIN_SRM_FIELD_SIZE) or (
            active_runners_count > 0 and active_runners_count < MIN_SRM_TOP4_FIELD_SIZE and leg_count >= 3
        )
        if combo.get("skipped") or float(combo.get("unit_stake", UNIT_STAKE)) <= 0.0 or field_gated or est_odds < min_odds_gate:
            continue

        legs = combo.get("legs") or []
        leg_void = (
            (not legs)
            or race_abandoned
            or (not has_official_results)
            or any(int(leg["runner_number"]) in scratched_set for leg in legs)
        )

        if leg_void:
            all_won = False
            stake = 0.0
            ret = 0.0
            profit = 0.0
        else:
            all_won = all(_srm_leg_won(pos_map.get(int(leg["runner_number"])), leg["market"]) for leg in legs)
            stake = UNIT_STAKE
            ret = round(UNIT_STAKE * est_odds, 2) if all_won else 0.0
            profit = round(ret - UNIT_STAKE, 2)

        srm_settlements.append(
            {
                "category": f"srm_{combo['leg_count']}leg",
                "leg_count": int(combo["leg_count"]),
                "label": combo.get("label") or f"{combo['leg_count']}-Leg SRM",
                "legs": legs,
                "stake": stake,
                "won": all_won,
                "void": leg_void,
                "raw_harville_odds": round(raw_harville, 2),
                "haircut_factor": haircut,
                "settled_odds": est_odds,
                "actual_odds_override": None,
                "return": ret,
                "profit": profit,
            }
        )

    exotics = race.get("exotics") or {}
    exotic_settlements: Dict[str, Any] = {}

    for ex_key, req_len in (("exacta", 2), ("trifecta", 3), ("first4", 4)):
        settled_ex = settle_single_exotic(
            ex_key=ex_key,
            ticket=exotics.get(ex_key),
            top4_order=top4_order,
            dividends=dividends,
            scratched_set=scratched_set,
            required_order_len=req_len,
            results=results,
        )
        if settled_ex is not None:
            exotic_settlements[ex_key] = settled_ex

    # Capture top runner's 25-point factor scores & explicit `populated` booleans for Tab 2 Factor Attribution!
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

    settlement_doc: Dict[str, Any] = {
        "settlement_id": race["race_id"],
        "kind": "race",
        "model_version": model_version,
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
        "top4_order": top4_order,
        "win_all": win_bet,
        "win_overlay": overlay_bet,
        "win_skipped_reason": win_skipped_reason,
        "top_runner_won": top_runner_won,
        "srm": srm_settlements,
        "exacta": exotic_settlements.get("exacta"),
        "trifecta": exotic_settlements.get("trifecta"),
        "first4": exotic_settlements.get("first4"),
        "quaddie": None,
        "top_runner_factor_scores": factor_scores,
        "top_runner_factor_populated": factor_populated,
        "bsp_reconciled": bool(win_bet and win_bet.get("betfair_bsp") is not None),
        "bsp_commission_rate": get_betfair_commission_rate(race.get("state")),
    }

    # Shadow v1.0 parallel tracking for every v1.1 / v1.2 race ($0 extra API cost using immutable pre-jump locked audit)
    if compute_shadow_v1 and model_version != "v1.0":
        scored_list = _extract_locked_scored_runners(race.get("scored_runners") or [])
        if scored_list and any(isinstance(r, dict) and r.get("audit_23pt") for r in scored_list):
            v1_cfg = {
                **load_factor_weights_v1(),
                "pricing_mode": "legacy_72_28",
                "max_win_odds": None,
                "retire_srms": False,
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
            )
            v11_top_num = int((win_sel or {}).get("runner_number") or 0)
            v10_sel = shadow_pricing.get("win_selection") or {}
            v10_top_num = int(v10_sel.get("runner_number") or 0)
            settlement_doc["shadow_v1_0"] = {
                "model_version": "v1.0",
                "top_runner_number": v10_top_num or None,
                "top_runner_name": v10_sel.get("name"),
                "rank_changed": bool(v11_top_num and v10_top_num and v11_top_num != v10_top_num),
                "fluc_direction": shadow_settled.get("fluc_direction", "Steady"),
                "win_all": shadow_settled.get("win_all"),
                "win_overlay": shadow_settled.get("win_overlay"),
                "win_skipped_reason": shadow_settled.get("win_skipped_reason"),
                "top_runner_won": shadow_settled.get("top_runner_won"),
                "srm": shadow_settled.get("srm") or [],
                "exacta": shadow_settled.get("exacta"),
                "trifecta": shadow_settled.get("trifecta"),
                "first4": shadow_settled.get("first4"),
                "top_runner_factor_scores": shadow_settled.get("top_runner_factor_scores") or {},
                "top_runner_factor_populated": shadow_settled.get("top_runner_factor_populated") or {},
            }

    return settlement_doc


def settle_meeting_quaddie(
    meeting: Dict[str, Any],
    meeting_races: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Settle meeting-level $10 flexi Quaddie once all 4 official Quaddie legs are finalized
    (including standard AU Tote substitute-runner rules with duplicate share preservation,
    abandoned-leg handling, and parallel shadow_v1_0 Quaddie settlement).
    """
    ticket = meeting.get("quaddie_ticket")
    if not ticket:
        return None
    legs = ticket.get("legs") or []
    if len(legs) != 4:
        return None

    race_by_id = {r["race_id"]: r for r in meeting_races if r.get("race_id")}
    meeting_abandoned = (meeting.get("status") or "").strip().lower() == "abandoned"
    quaddie_settled = _settle_quaddie_ticket(ticket, race_by_id, meeting_abandoned=meeting_abandoned)
    if quaddie_settled is None:
        return None

    model_version = str(meeting.get("model_version") or resolve_model_version_for_date(meeting.get("date")))
    meeting_state = str(meeting.get("state") or "").strip().upper()
    if not meeting_state:
        for r in meeting_races:
            st = str(r.get("state") or "").strip().upper()
            if st:
                meeting_state = st
                break
    quaddie_doc: Dict[str, Any] = {
        "settlement_id": f"quaddie_{meeting['date']}_{meeting['meeting_slug']}",
        "kind": "quaddie",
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
    }

    # Shadow v1.0 parallel Quaddie settlement for v1.1 / v1.2 meetings (2026-12-06+) at $0 extra API cost
    if model_version != "v1.0":
        v1_cfg = {
            **load_factor_weights_v1(),
            "pricing_mode": "legacy_72_28",
            "max_win_odds": None,
            "retire_srms": False,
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
        shadow_ticket = build_meeting_quaddie(meeting, shadow_races)
        if shadow_ticket and len(shadow_ticket.get("legs") or []) == 4:
            s_by_id = {sr["race_id"]: sr for sr in shadow_races if sr.get("race_id")}
            shadow_q_settled = _settle_quaddie_ticket(shadow_ticket, s_by_id, meeting_abandoned=meeting_abandoned)
            if shadow_q_settled is not None:
                quaddie_doc["shadow_v1_0"] = {
                    "model_version": "v1.0",
                    "quaddie": shadow_q_settled,
                }

    return quaddie_doc
