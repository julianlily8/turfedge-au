from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Set, Tuple

from pipeline.src.engine.pricing import build_meeting_quaddie, price_and_generate_bets
from pipeline.src.engine.scorer_23pt import (
    compute_wind_impact_audit,
    load_factor_weights,
    load_factor_weights_v1,
    rescore_runners_with_weights,
    resolve_model_version_for_date,
)
from pipeline.src.engine.settlement import (
    _extract_locked_scored_runners,
    settle_meeting_quaddie,
    settle_race,
)
from pipeline.src.sources.betfair_bsp import normalize_horse_name
from pipeline.src.sources.weather import has_valid_weather_wind


def _bet_summary(bet: Optional[Dict[str, Any]], kind: str) -> str:
    if not isinstance(bet, dict):
        return "None"
    if kind in ("win_all", "win_overlay"):
        status = "VOID" if bet.get("void") else ("W" if bet.get("won") else "L")
        rn = bet.get("runner_number")
        name = bet.get("runner_name") or ""
        stake = float(bet.get("stake") or 0.0)
        ret = float(bet.get("return") or 0.0)
        net = float(bet.get("profit") or 0.0)
        odds = bet.get("settled_odds")
        return f"#{rn} {name} {status} (${odds}, stake=${stake:.2f}, ret=${ret:.2f}, net={net:+.2f})"
    if kind == "srm":
        status = "VOID" if bet.get("void") else ("W" if bet.get("won") else "L")
        legs_txt = "/".join(f"#{l.get('runner_number')}:{l.get('market')}" for l in (bet.get("legs") or []))
        return f"{bet.get('category')} [{legs_txt}] {status} (${bet.get('settled_odds')}, net={float(bet.get('profit') or 0.0):+.2f})"
    if kind in ("exacta", "trifecta", "first4", "quaddie"):
        status = str(bet.get("status") or ("VOID" if bet.get("void") else ("W" if bet.get("won") else "L")))
        disp = bet.get("display") or ""
        stake = float(bet.get("effective_stake") if bet.get("effective_stake") is not None else (bet.get("stake") or 0.0))
        ret = float(bet.get("return") or 0.0)
        net = float(bet.get("profit") or 0.0)
        return f"{disp} {status} (stake=${stake:.2f}, ret=${ret:.2f}, net={net:+.2f})"
    return str(bet)


def _diff_settlement_bets(
    old_s: Optional[Dict[str, Any]],
    new_s: Optional[Dict[str, Any]],
    prefix: str = "",
) -> List[Dict[str, Any]]:
    """Return structured before/after diffs for every bet type whose ticket or outcome changed."""
    diffs: List[Dict[str, Any]] = []
    old_d = old_s if isinstance(old_s, dict) else {}
    new_d = new_s if isinstance(new_s, dict) else {}

    for k in ("win_all", "win_overlay", "exacta", "trifecta", "first4"):
        o_str = _bet_summary(old_d.get(k), k)
        n_str = _bet_summary(new_d.get(k), k)
        if o_str != n_str:
            o_net = float((old_d.get(k) or {}).get("profit") or 0.0) if isinstance(old_d.get(k), dict) else 0.0
            n_net = float((new_d.get(k) or {}).get("profit") or 0.0) if isinstance(new_d.get(k), dict) else 0.0
            diffs.append(
                {
                    "bet_type": f"{prefix}{k}",
                    "before": o_str,
                    "after": n_str,
                    "net_delta": round(n_net - o_net, 2),
                }
            )

    old_srms = {str(x.get("category")): x for x in (old_d.get("srm") or []) if isinstance(x, dict)}
    new_srms = {str(x.get("category")): x for x in (new_d.get("srm") or []) if isinstance(x, dict)}
    for cat in sorted(set(old_srms.keys()) | set(new_srms.keys())):
        o_str = _bet_summary(old_srms.get(cat), "srm")
        n_str = _bet_summary(new_srms.get(cat), "srm")
        if o_str != n_str:
            o_net = float((old_srms.get(cat) or {}).get("profit") or 0.0)
            n_net = float((new_srms.get(cat) or {}).get("profit") or 0.0)
            diffs.append(
                {
                    "bet_type": f"{prefix}{cat}",
                    "before": o_str,
                    "after": n_str,
                    "net_delta": round(n_net - o_net, 2),
                }
            )
    return diffs


def apply_factor_updates_and_recalculate_race(
    race: Dict[str, Any],
    existing_settlement: Optional[Dict[str, Any]],
    factor_updates_by_runner: Dict[int, Dict[str, Dict[str, Any]]],
    *,
    weather: Optional[Dict[str, Any]] = None,
    results: Optional[List[Dict[str, Any]]] = None,
    dividends: Optional[Dict[str, Any]] = None,
    scratched_numbers: Optional[Set[int]] = None,
    bsp_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Apply backfilled factor audit entries to a race's pre-jump locked baseline and enforce the
    Conditional Recalculation Rule:
      - If no runner's factor score changed (metadata-only, e.g., calm 5.0 wind): preserve
        composite_score, rated_price, rankings, bets, and settlement P/L untouched, updating
        only weather/wind/populated metadata.
      - If ANY runner's factor score changed: re-score from the pre-jump locked baseline,
        regenerate rated_price / rankings / Win / Overlay / SRM / Exotics, and (if settled)
        re-settle BOTH the active model and shadow_v1_0 (for >= 2026-12-06) using finalized
        official dividends, *_by_combo dead-heat matching, partial scratching refunds, and
        non-false-void logic.
    """
    updated_race = copy.deepcopy(race)
    base_runners = copy.deepcopy(_extract_locked_scored_runners(updated_race.get("scored_runners") or []))
    if not base_runners:
        return {
            "score_changed": False,
            "metadata_changed": False,
            "ranking_changed": False,
            "bets_changed": False,
            "updated_race": updated_race,
            "updated_settlement": copy.deepcopy(existing_settlement) if existing_settlement else None,
            "bet_diffs": [],
            "top5_before": [],
            "top5_after": [],
        }

    top5_before = [int(r.get("runner_number") or 0) for r in base_runners[:5]]
    old_composites = {int(r.get("runner_number") or 0): float(r.get("composite_score") or 0.0) for r in base_runners}
    old_rated = {int(r.get("runner_number") or 0): float(r.get("rated_price") or 0.0) for r in base_runners}

    wind_kph_val: Optional[float] = None
    if weather is not None and has_valid_weather_wind(weather):
        raw_wk = weather.get("wind_kph") if weather.get("wind_kph") is not None else weather.get("wind_speed_kmh")
        wind_kph_val = round(float(raw_wk), 1) if raw_wk is not None else None
        updated_race["weather"] = copy.deepcopy(weather)
        updated_race["wind_kph"] = wind_kph_val

    score_changed = False
    metadata_changed = False
    model_version = str(updated_race.get("model_version") or resolve_model_version_for_date(updated_race.get("date")))
    weights_cfg = load_factor_weights_v1() if model_version == "v1.0" else load_factor_weights()
    weight_map = {str(f["key"]): float(f["weight"]) for f in weights_cfg.get("factors", [])}
    total_weight = sum(weight_map.values()) or 100.0
    delta_wp_by_runner: Dict[int, float] = {}

    for r in base_runners:
        rn = int(r.get("runner_number") or 0)
        updates = factor_updates_by_runner.get(rn) or {}
        if not updates:
            continue
        audit_list = r.get("audit_23pt") or []
        by_key = {str(a.get("key")): a for a in audit_list if isinstance(a, dict) and a.get("key")}
        r_delta_wp = 0.0
        for fk, new_vals in updates.items():
            item = by_key.get(fk)
            if item is None:
                continue
            old_sc = float(item.get("score", 5.0))
            new_sc = float(new_vals.get("score", old_sc))
            w = float(weight_map.get(fk, item.get("weight", 0.0)))
            if abs(new_sc - old_sc) > 1e-6:
                score_changed = True
                old_wp = round((old_sc / 10.0) * w, 3)
                new_wp = round((new_sc / 10.0) * w, 3)
                r_delta_wp += (new_wp - old_wp)
                item["weighted_points"] = new_wp
            for field_k, field_v in new_vals.items():
                if item.get(field_k) != field_v:
                    item[field_k] = field_v
                    metadata_changed = True
        delta_wp_by_runner[rn] = r_delta_wp

    # Metadata-only fast path: zero score changes -> do NOT touch composite_score, rated_price, picks, or P/L
    if not score_changed:
        for r in base_runners:
            if "locked_audit_23pt" in r and r.get("audit_23pt"):
                r["locked_audit_23pt"] = copy.deepcopy(r["audit_23pt"])
        updated_race["scored_runners"] = base_runners

        updated_settlement = copy.deepcopy(existing_settlement) if isinstance(existing_settlement, dict) else None
        if updated_settlement is not None:
            if wind_kph_val is not None:
                updated_settlement["wind_kph"] = wind_kph_val
            top_rn = int((updated_settlement.get("win_all") or {}).get("runner_number") or (base_runners[0].get("runner_number") or 0))
            top_r = next((x for x in base_runners if int(x.get("runner_number") or 0) == top_rn), base_runners[0])
            top_pop = dict(updated_settlement.get("top_runner_factor_populated") or {})
            top_sc = dict(updated_settlement.get("top_runner_factor_scores") or {})
            for item in top_r.get("audit_23pt") or []:
                fk = item.get("key")
                if fk and fk in (factor_updates_by_runner.get(int(top_r.get("runner_number") or 0)) or {}):
                    top_pop[fk] = bool(item.get("populated", item.get("has_data", False)))
                    top_sc[fk] = float(item.get("score", 5.0))
            updated_settlement["top_runner_factor_populated"] = top_pop
            updated_settlement["top_runner_factor_scores"] = top_sc
            if isinstance(updated_settlement.get("shadow_v1_0"), dict):
                sh = updated_settlement["shadow_v1_0"]
                sh_rn = int(sh.get("top_runner_number") or top_rn)
                sh_r = next((x for x in base_runners if int(x.get("runner_number") or 0) == sh_rn), base_runners[0])
                sh_pop = dict(sh.get("top_runner_factor_populated") or {})
                sh_sc = dict(sh.get("top_runner_factor_scores") or {})
                for item in sh_r.get("audit_23pt") or []:
                    fk = item.get("key")
                    if fk and fk in (factor_updates_by_runner.get(int(sh_r.get("runner_number") or 0)) or {}):
                        sh_pop[fk] = bool(item.get("populated", item.get("has_data", False)))
                        sh_sc[fk] = float(item.get("score", 5.0))
                sh["top_runner_factor_populated"] = sh_pop
                sh["top_runner_factor_scores"] = sh_sc
            if isinstance(updated_race.get("settlement"), dict):
                updated_race["settlement"] = copy.deepcopy(updated_settlement)

        return {
            "score_changed": False,
            "metadata_changed": metadata_changed,
            "ranking_changed": False,
            "bets_changed": False,
            "updated_race": updated_race,
            "updated_settlement": updated_settlement,
            "bet_diffs": [],
            "top5_before": top5_before,
            "top5_after": top5_before,
        }

    # Score changed -> full deterministic recalculation from pre-jump locked baseline!
    # If every runner has an immutable `locked_audit_23pt`, re-sum cleanly via `rescore_runners_with_weights`.
    # Otherwise (legacy races predating `locked_audit_23pt`), apply ONLY the exact weighted-points delta
    # of the backfilled factor(s) directly onto each runner's locked pre-jump `composite_score` so post-race
    # progressive `current_meeting_bias` mutations can NEVER leak into historical recalculations.
    has_locked_audit = all(bool(r.get("locked_audit_23pt")) for r in base_runners)
    if has_locked_audit:
        rescored = rescore_runners_with_weights(base_runners, weights_cfg)
    else:
        rescored = []
        for r in base_runners:
            rn = int(r.get("runner_number") or 0)
            clone = copy.deepcopy(r)
            old_comp = float(clone.get("locked_composite_score") if clone.get("locked_composite_score") is not None else (clone.get("composite_score") or 0.0))
            d_wp = float(delta_wp_by_runner.get(rn, 0.0))
            new_comp = round(old_comp + (d_wp / total_weight) * 100.0, 2)
            clone["composite_score"] = new_comp
            # For >= 2026-12-06 legacy races without `locked_audit_23pt`, also remove any post-lock
            # `current_meeting_bias` drift from `audit_23pt` so shadow_v1_0 rescoring stays bias-free.
            if model_version != "v1.0":
                aud = clone.get("audit_23pt") or []
                sum_wp = sum(float(a.get("weighted_points") or 0.0) for a in aud if isinstance(a, dict))
                expected_wp = (new_comp / 100.0) * total_weight
                residual_wp = expected_wp - sum_wp
                if abs(residual_wp) > 0.02:
                    for a in aud:
                        if isinstance(a, dict) and a.get("key") == "current_meeting_bias":
                            cw = float(weight_map.get("current_meeting_bias", a.get("weight", 5.0))) or 5.0
                            adj_wp = max(0.0, float(a.get("weighted_points") or 0.0) + residual_wp)
                            a["weighted_points"] = round(adj_wp, 3)
                            a["score"] = round(max(0.5, min(10.0, (adj_wp / cw) * 10.0)), 2)
                            break
            rescored.append(clone)
        rescored.sort(key=lambda x: float(x.get("composite_score") or 0.0), reverse=True)

    for idx, sr in enumerate(rescored, start=1):
        sr["rank"] = idx
        if has_locked_audit or updated_race.get("pre_jump_analyzed"):
            sr["locked_audit_23pt"] = copy.deepcopy(sr.get("audit_23pt") or [])
            sr["locked_composite_score"] = sr.get("composite_score")

    updated_race["model_version"] = model_version
    updated_race["scored_runners"] = rescored
    new_pricing = price_and_generate_bets(updated_race, weights_cfg=weights_cfg)
    updated_race.update(new_pricing)

    after_runners = updated_race.get("scored_runners") or []
    top5_after = [int(r.get("runner_number") or 0) for r in after_runners[:5]]
    ranking_changed = top5_after != top5_before
    composite_changed = any(
        abs(float(r.get("composite_score") or 0.0) - old_composites.get(int(r.get("runner_number") or 0), 0.0)) > 1e-6
        for r in after_runners
    )
    rated_price_changed = any(
        abs(float(r.get("rated_price") or 0.0) - old_rated.get(int(r.get("runner_number") or 0), 0.0)) > 1e-6
        for r in after_runners
    )

    eff_results = results if results is not None else (updated_race.get("results") or [])
    eff_dividends = dividends if dividends is not None else (updated_race.get("dividends") or {})
    if eff_dividends and eff_dividends != updated_race.get("dividends"):
        updated_race["dividends"] = copy.deepcopy(eff_dividends)
    if eff_results and eff_results != updated_race.get("results"):
        updated_race["results"] = copy.deepcopy(eff_results)

    eff_scratched: Set[int] = set(scratched_numbers or set())
    for sn in updated_race.get("scratched_numbers") or []:
        try:
            eff_scratched.add(int(sn))
        except (TypeError, ValueError):
            pass
    for r in after_runners:
        if r.get("is_scratched"):
            try:
                eff_scratched.add(int(r.get("runner_number") or 0))
            except (TypeError, ValueError):
                pass

    eff_bsp = dict(bsp_lookup or {})
    if isinstance(existing_settlement, dict):
        old_win = existing_settlement.get("win_all") or {}
        if isinstance(old_win, dict) and old_win.get("betfair_bsp") is not None and old_win.get("runner_name"):
            norm_n = normalize_horse_name(str(old_win["runner_name"]))
            if norm_n and norm_n not in eff_bsp:
                eff_bsp[norm_n] = {"win_bsp": float(old_win["betfair_bsp"])}

    updated_settlement: Optional[Dict[str, Any]] = None
    bet_diffs: List[Dict[str, Any]] = []
    if eff_results or existing_settlement is not None:
        updated_settlement = settle_race(
            updated_race,
            results=eff_results,
            dividends=eff_dividends,
            bsp_lookup=eff_bsp,
            scratched_numbers=eff_scratched,
            compute_shadow_v1=(model_version != "v1.0"),
        )
        updated_race["settlement"] = copy.deepcopy(updated_settlement)
        bet_diffs.extend(_diff_settlement_bets(existing_settlement, updated_settlement, prefix=""))
        if model_version != "v1.0":
            old_sh = (existing_settlement or {}).get("shadow_v1_0") if isinstance(existing_settlement, dict) else None
            new_sh = updated_settlement.get("shadow_v1_0")
            bet_diffs.extend(_diff_settlement_bets(old_sh, new_sh, prefix="shadow_v1_0."))

    return {
        "score_changed": True,
        "metadata_changed": True,
        "composite_changed": composite_changed,
        "rated_price_changed": rated_price_changed,
        "ranking_changed": ranking_changed,
        "bets_changed": bool(bet_diffs),
        "updated_race": updated_race,
        "updated_settlement": updated_settlement,
        "bet_diffs": bet_diffs,
        "top5_before": top5_before,
        "top5_after": top5_after,
    }


def build_wind_updates_for_race(
    race: Dict[str, Any],
    weather: Dict[str, Any],
) -> Dict[int, Dict[str, Dict[str, Any]]]:
    """Build per-runner `wind_impact` factor update map using the canonical scorer_23pt wind formula."""
    updates: Dict[int, Dict[str, Dict[str, Any]]] = {}
    for r in race.get("scored_runners") or []:
        if not isinstance(r, dict):
            continue
        rn = int(r.get("runner_number") or 0)
        if rn <= 0:
            continue
        updates[rn] = {"wind_impact": compute_wind_impact_audit(r, weather)}
    return updates


def recalculate_meeting_quaddie_if_needed(
    meeting: Dict[str, Any],
    updated_meeting_races: List[Dict[str, Any]],
    existing_quaddie_settlement: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Rebuild a meeting's Quaddie ticket from updated race rankings and re-settle BOTH active model
    and shadow_v1_0 (for >= 2026-12-06) if the ticket or settled outcome changed.
    """
    old_ticket = meeting.get("quaddie_ticket")
    new_ticket = build_meeting_quaddie(meeting, updated_meeting_races)
    updated_meeting = copy.deepcopy(meeting)
    if new_ticket:
        updated_meeting["quaddie_ticket"] = new_ticket

    new_q_settlement = settle_meeting_quaddie(updated_meeting, updated_meeting_races) if new_ticket else None

    old_disp = (old_ticket or {}).get("display") if isinstance(old_ticket, dict) else None
    new_disp = (new_ticket or {}).get("display") if isinstance(new_ticket, dict) else None

    diffs: List[Dict[str, Any]] = []
    old_q = (existing_quaddie_settlement or {}).get("quaddie") if isinstance(existing_quaddie_settlement, dict) else None
    new_q = (new_q_settlement or {}).get("quaddie") if isinstance(new_q_settlement, dict) else None
    o_str = _bet_summary(old_q, "quaddie")
    n_str = _bet_summary(new_q, "quaddie")
    if o_str != n_str or old_disp != new_disp:
        o_net = float((old_q or {}).get("profit") or 0.0) if isinstance(old_q, dict) else 0.0
        n_net = float((new_q or {}).get("profit") or 0.0) if isinstance(new_q, dict) else 0.0
        diffs.append(
            {
                "bet_type": "quaddie",
                "before": o_str,
                "after": n_str,
                "net_delta": round(n_net - o_net, 2),
            }
        )

    old_sh_q = ((existing_quaddie_settlement or {}).get("shadow_v1_0") or {}).get("quaddie") if isinstance(existing_quaddie_settlement, dict) else None
    new_sh_q = ((new_q_settlement or {}).get("shadow_v1_0") or {}).get("quaddie") if isinstance(new_q_settlement, dict) else None
    if old_sh_q is not None or new_sh_q is not None:
        os_str = _bet_summary(old_sh_q, "quaddie")
        ns_str = _bet_summary(new_sh_q, "quaddie")
        if os_str != ns_str:
            o_net = float((old_sh_q or {}).get("profit") or 0.0) if isinstance(old_sh_q, dict) else 0.0
            n_net = float((new_sh_q or {}).get("profit") or 0.0) if isinstance(new_sh_q, dict) else 0.0
            diffs.append(
                {
                    "bet_type": "shadow_v1_0.quaddie",
                    "before": os_str,
                    "after": ns_str,
                    "net_delta": round(n_net - o_net, 2),
                }
            )

    return {
        "changed": bool(diffs),
        "updated_meeting": updated_meeting,
        "new_ticket": new_ticket,
        "new_quaddie_settlement": new_q_settlement,
        "diffs": diffs,
    }
