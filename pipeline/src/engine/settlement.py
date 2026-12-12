from __future__ import annotations

from typing import Any, Dict, List, Optional

from pipeline.src.engine.pricing import (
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


def settle_race(
    race: Dict[str, Any],
    results: List[Dict[str, Any]],
    dividends: Dict[str, Any],
    bsp_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
    scratched_numbers: Optional[set] = None,
    top_fluc_by_runner: Optional[Dict[int, float]] = None,
    compute_shadow_v1: bool = True,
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

    win_sel = race.get("win_selection")
    win_bet = None
    overlay_bet = None
    win_skipped_reason: Optional[str] = None
    top_runner_won: Optional[bool] = None

    if win_sel:
        rn = int(win_sel["runner_number"])
        finish_pos = pos_map.get(rn)
        is_scratched = rn in scratched_set
        is_void = is_scratched or (finish_pos is None) or (finish_pos <= 0)
        if not is_void:
            top_runner_won = finish_pos == 1

        live_price_pre = float(win_sel.get("live_price") or 0.0)
        win_is_skipped = bool(
            win_sel.get("skipped")
            or float(win_sel.get("unit_stake", UNIT_STAKE)) <= 0.0
            or (1.0 < live_price_pre < MIN_WIN_ODDS)
        )

        if win_is_skipped:
            win_skipped_reason = win_sel.get("skip_reason") or (
                f"Skipped: Live odds ${live_price_pre:.2f} < ${MIN_WIN_ODDS:.2f} min (heavy odds-on)"
            )
        else:
            tote_div = float(best_tote_win.get(str(rn)) or 0.0)
            sp_div = tote_div if tote_div > 1.0 else float(win_sel.get("live_price") or win_sel.get("opening_price") or 0.0)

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

            if is_void:
                won = False
                stake = 0.0
                ret = 0.0
                profit = 0.0
                bsp_ret = 0.0 if win_bsp else None
                bsp_profit = 0.0 if win_bsp else None
                tf_ret = 0.0 if top_fluc_val else None
                tf_profit = 0.0 if top_fluc_val else None
            else:
                won = finish_pos == 1
                stake = UNIT_STAKE
                ret = round(UNIT_STAKE * effective_odds, 2) if (won and effective_odds > 0) else 0.0
                profit = round(ret - UNIT_STAKE, 2)
                bsp_ret = round(UNIT_STAKE * win_bsp, 2) if (won and win_bsp) else (0.0 if win_bsp else None)
                bsp_profit = round(bsp_ret - UNIT_STAKE, 2) if bsp_ret is not None else None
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
                "tote_sp": round(tote_div, 2) if tote_div > 0 else None,
                "betfair_bsp": win_bsp,
                "top_fluc": top_fluc_val,
                "top_fluc_return": tf_ret,
                "top_fluc_profit": tf_profit,
                "actual_odds_override": None,
                "return": ret,
                "profit": profit,
                "bsp_return": bsp_ret,
                "bsp_profit": bsp_profit,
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
        leg_void = (not legs) or any(
            (int(leg["runner_number"]) in scratched_set)
            or (pos_map.get(int(leg["runner_number"])) is None)
            or (pos_map.get(int(leg["runner_number"])) <= 0)
            for leg in legs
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

    # Exacta ($10 flexi — never stake or count skipped low-payout/small-field exotics)
    ex = exotics.get("exacta")
    if ex and not ex.get("skipped") and float(ex.get("unit_stake", UNIT_STAKE)) > 0 and len(top4_order) >= 2:
        l1, l2 = ex["legs"][0], ex["legs"][1]
        won = (top4_order[0] in l1) and (top4_order[1] in l2)
        div = float(dividends.get("exacta") or 0.0)
        flexi = float(ex["flexi_pct"]) / 100.0
        ret = round(div * flexi, 2) if (won and div > 0) else 0.0
        exotic_settlements["exacta"] = {
            "category": "exacta",
            "display": ex["display"],
            "combinations": ex["combinations"],
            "flexi_pct": ex["flexi_pct"],
            "stake": UNIT_STAKE,
            "won": won,
            "dividend": div if div > 0 else None,
            "actual_odds_override": None,
            "return": ret,
            "profit": round(ret - UNIT_STAKE, 2),
        }

    # Trifecta ($10 flexi — skip if gated out)
    tri = exotics.get("trifecta")
    if tri and not tri.get("skipped") and float(tri.get("unit_stake", UNIT_STAKE)) > 0 and len(top4_order) >= 3:
        l1, l2, l3 = tri["legs"][0], tri["legs"][1], tri["legs"][2]
        won = (top4_order[0] in l1) and (top4_order[1] in l2) and (top4_order[2] in l3)
        div = float(dividends.get("trifecta") or 0.0)
        flexi = float(tri["flexi_pct"]) / 100.0
        ret = round(div * flexi, 2) if (won and div > 0) else 0.0
        exotic_settlements["trifecta"] = {
            "category": "trifecta",
            "display": tri["display"],
            "combinations": tri["combinations"],
            "flexi_pct": tri["flexi_pct"],
            "stake": UNIT_STAKE,
            "won": won,
            "dividend": div if div > 0 else None,
            "actual_odds_override": None,
            "return": ret,
            "profit": round(ret - UNIT_STAKE, 2),
        }

    # First 4 ($10 flexi — skip if gated out)
    f4 = exotics.get("first4")
    if f4 and not f4.get("skipped") and float(f4.get("unit_stake", UNIT_STAKE)) > 0 and len(top4_order) >= 4:
        l1, l2, l3, l4 = f4["legs"][0], f4["legs"][1], f4["legs"][2], f4["legs"][3]
        won = (
            (top4_order[0] in l1)
            and (top4_order[1] in l2)
            and (top4_order[2] in l3)
            and (top4_order[3] in l4)
        )
        div = float(dividends.get("first4") or 0.0)
        flexi = float(f4["flexi_pct"]) / 100.0
        ret = round(div * flexi, 2) if (won and div > 0) else 0.0
        exotic_settlements["first4"] = {
            "category": "first4",
            "display": f4["display"],
            "combinations": f4["combinations"],
            "flexi_pct": f4["flexi_pct"],
            "stake": UNIT_STAKE,
            "won": won,
            "dividend": div if div > 0 else None,
            "actual_odds_override": None,
            "return": ret,
            "profit": round(ret - UNIT_STAKE, 2),
        }

    # Capture top runner's 25-point factor scores & explicit `populated` booleans for Tab 2 Factor Attribution!
    weather_obj = race.get("weather") or {}
    weather_wind_valid = has_valid_weather_wind(weather_obj)
    raw_w_kph = weather_obj.get("wind_kph") if weather_obj.get("wind_kph") is not None else weather_obj.get("wind_speed_kmh")
    race_wind_kph = round(float(raw_w_kph), 1) if weather_wind_valid and raw_w_kph is not None else None

    top_runner = (race.get("scored_runners") or [None])[0]
    factor_scores: Dict[str, Any] = {}
    factor_populated: Dict[str, bool] = {}
    if top_runner:
        for a in top_runner.get("audit_23pt", []):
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
        "tier": race.get("tier", "Provincial"),
        "race_number": race.get("race_number"),
        "race_name": race.get("name"),
        "track_condition": race.get("track_condition"),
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
    }

    # Shadow v1.0 parallel tracking for every v1.1 race ($0 extra API cost using stored 25-point factor scores)
    if compute_shadow_v1 and model_version != "v1.0":
        scored_list = race.get("scored_runners") or []
        if scored_list and any(isinstance(r, dict) and r.get("audit_23pt") for r in scored_list):
            v1_cfg = load_factor_weights_v1()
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
    """Settle meeting-level $10 flexi Quaddie once all 4 official Quaddie legs are finalized."""
    ticket = meeting.get("quaddie_ticket")
    if not ticket:
        return None
    legs = ticket.get("legs") or []
    if len(legs) != 4:
        return None

    race_by_id = {r["race_id"]: r for r in meeting_races}
    leg_hits = []
    quaddie_div = None

    for leg in legs:
        r = race_by_id.get(leg["race_id"])
        if not r or not (r.get("results") or []):
            return None  # Not all 4 legs finished yet
        winner_num = int(r["results"][0]["runner_number"])
        leg_hits.append(winner_num in [int(x) for x in leg["runner_numbers"]])
        q_div = (r.get("dividends") or {}).get("quaddie")
        if q_div and float(q_div) > 0:
            quaddie_div = float(q_div)

    won = all(leg_hits)
    flexi = float(ticket["flexi_pct"]) / 100.0
    ret = round(quaddie_div * flexi, 2) if (won and quaddie_div) else 0.0

    model_version = str(meeting.get("model_version") or resolve_model_version_for_date(meeting.get("date")))
    quaddie_doc: Dict[str, Any] = {
        "settlement_id": f"quaddie_{meeting['date']}_{meeting['meeting_slug']}",
        "kind": "quaddie",
        "model_version": model_version,
        "date": meeting["date"],
        "meeting_slug": meeting["meeting_slug"],
        "meeting_name": meeting.get("display_name") or meeting.get("name"),
        "tier": meeting.get("tier", "Provincial"),
        "track_condition": meeting.get("track_condition"),
        "track_condition_band": meeting.get("track_condition_band", "Good"),
        "distance_band": "All",
        "fluc_direction": "All",
        "quaddie": {
            "category": "quaddie",
            "display": ticket["display"],
            "legs": [
                {
                    "race_number": leg["race_number"],
                    "runner_numbers": leg["runner_numbers"],
                    "runner_names": leg.get("runner_names") or [],
                }
                for leg in legs
            ],
            "combinations": ticket["combinations"],
            "flexi_pct": ticket["flexi_pct"],
            "legs_won": sum(1 for h in leg_hits if h),
            "stake": UNIT_STAKE,
            "won": won,
            "dividend": quaddie_div,
            "actual_odds_override": None,
            "return": ret,
            "profit": round(ret - UNIT_STAKE, 2),
        },
    }

    # Shadow v1.0 parallel Quaddie settlement for v1.1 meetings (2026-12-06+) at $0 extra API cost
    if model_version != "v1.0":
        v1_cfg = load_factor_weights_v1()
        shadow_races: List[Dict[str, Any]] = []
        for r in meeting_races:
            scored_list = r.get("scored_runners") or []
            if scored_list and any(isinstance(x, dict) and x.get("audit_23pt") for x in scored_list):
                s_runners = rescore_runners_with_weights(scored_list, v1_cfg)
                s_race = {**r, "scored_runners": s_runners}
                s_pricing = price_and_generate_bets(s_race, weights_cfg=v1_cfg)
                s_race.update(s_pricing)
                shadow_races.append(s_race)
            else:
                shadow_races.append(r)
        shadow_ticket = build_meeting_quaddie(meeting, shadow_races)
        if shadow_ticket and len(shadow_ticket.get("legs") or []) == 4:
            s_by_id = {sr["race_id"]: sr for sr in shadow_races}
            s_hits = []
            for s_leg in shadow_ticket["legs"]:
                sr = s_by_id.get(s_leg["race_id"])
                if sr and (sr.get("results") or []):
                    w_num = int(sr["results"][0]["runner_number"])
                    s_hits.append(w_num in [int(x) for x in s_leg["runner_numbers"]])
            if len(s_hits) == 4:
                s_won = all(s_hits)
                s_flexi = float(shadow_ticket["flexi_pct"]) / 100.0
                s_ret = round(quaddie_div * s_flexi, 2) if (s_won and quaddie_div) else 0.0
                quaddie_doc["shadow_v1_0"] = {
                    "model_version": "v1.0",
                    "quaddie": {
                        "category": "quaddie",
                        "display": shadow_ticket["display"],
                        "legs": [
                            {
                                "race_number": leg["race_number"],
                                "runner_numbers": leg["runner_numbers"],
                                "runner_names": leg.get("runner_names") or [],
                            }
                            for leg in shadow_ticket["legs"]
                        ],
                        "combinations": shadow_ticket["combinations"],
                        "flexi_pct": shadow_ticket["flexi_pct"],
                        "legs_won": sum(1 for h in s_hits if h),
                        "stake": UNIT_STAKE,
                        "won": s_won,
                        "dividend": quaddie_div,
                        "actual_odds_override": None,
                        "return": s_ret,
                        "profit": round(s_ret - UNIT_STAKE, 2),
                    },
                }

    return quaddie_doc
