from __future__ import annotations

import argparse
import copy
import json
import math
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from pipeline.src.engine.pricing import price_and_generate_bets
from pipeline.src.engine.scorer_23pt import (
    NEUTRAL_SCORE,
    load_factor_weights_v1,
    load_factor_weights_v1_2,
    rescore_runners_with_weights,
)
from pipeline.src.firestore_client import FirestoreStore
from pipeline.src.jobs.research_v12_audit import (
    TRAIN_END_DATE,
    VAL_START_DATE,
    _chi2_1df_p,
    _extract_runner_sp,
    _normal_two_sided_p,
    _softmax_stable,
    fit_clogit_newton,
)

CORE5_STATES = {"VIC", "NSW", "QLD", "WA", "SA"}
HIGH_COMM_STATES = {"NSW", "ACT"}
UNIT_LIABILITY = 10.0

LAY_ODDS_BANDS: Tuple[Tuple[str, float, float], ...] = (
    ("<$2.50", 0.0, 2.50),
    ("$2.50-$4.00", 2.50, 4.00),
    ("$4.00-$6.00", 4.00, 6.00),
    ("$6.00-$10.00", 6.00, 10.00),
    ("$10.00-$20.00", 10.00, 20.00),
    ("$20.00+", 20.00, 1e9),
)


# ---------------------------------------------------------------------------
# Exact Betfair Exchange Lay Math (Commission, EV, Dead-Heat Settlement, Stats)
# ---------------------------------------------------------------------------

def commission_for_state(state: str) -> float:
    """Exact AU Betfair MBR commission: 10% NSW/ACT, 8% all other states."""
    return 0.10 if str(state or "").strip().upper() in HIGH_COMM_STATES else 0.08


def compute_lay_ev(p_win: float, lay_odds: float, commission: float) -> float:
    """
    Expected value per $1 of liability on a fixed-liability lay at decimal odds O:
      backer_stake = 1 / (O - 1)
      E[net | L=1] = (1 - p) * (1 - c) / (O - 1) - p
                   = [(1 - p) * (1 - c) - p * (O - 1)] / (O - 1)
    """
    if lay_odds <= 1.0001:
        return -1.0
    p = max(0.0, min(1.0, float(p_win)))
    o_minus_1 = lay_odds - 1.0
    return ((1.0 - p) * (1.0 - commission) - p * o_minus_1) / o_minus_1


def settle_lay_bet(
    *,
    lay_odds: float,
    commission: float,
    is_winner: bool,
    n_winners: int,
    liability: float = UNIT_LIABILITY,
) -> Tuple[float, bool]:
    """
    Settle a single fixed-liability exchange lay bet (net winnings commission only):
      - backer_stake = liability / (O - 1)
      - Normal win (runner loses): net = backer_stake * (1 - c)
      - Normal loss (runner wins alone, n_winners == 1): net = -liability
      - Dead-heat win (k-way dead heat for 1st, k >= 2):
            raw = backer_stake * (1 - O / k)
            net = raw * (1 - c) if raw > 0 else raw
    Returns (net_profit, lay_won).
    """
    if lay_odds <= 1.0001:
        raise ValueError(f"Invalid lay_odds={lay_odds}; must exceed 1.0")
    backer_stake = liability / (lay_odds - 1.0)
    if not is_winner:
        return backer_stake * (1.0 - commission), True
    k = max(1, int(n_winners))
    if k == 1:
        return -liability, False
    raw = backer_stake * (1.0 - lay_odds / float(k))
    net = raw * (1.0 - commission) if raw > 0.0 else raw
    return net, bool(net > 0.0)


def compute_benter_probs_exact(
    p_nv_lv: Sequence[float],
    composites: Sequence[float],
    a: float,
    b: float,
    center: float = 50.0,
    scale: float = 10.0,
) -> List[float]:
    """Exact live v1.2 Benter log-pool softmax over active runners."""
    etas = [
        a * math.log(max(float(p), 1e-12)) + b * ((float(comp) - center) / scale)
        for p, comp in zip(p_nv_lv, composites)
    ]
    return _softmax_stable(etas)


def summarize_lay_bets(
    bets: Sequence[Dict[str, Any]],
    price_key: str,
    liability: float = UNIT_LIABILITY,
) -> Dict[str, Any]:
    """
    Grade a list of selected lay bets at `price_key` ('nv_lv', 'nv_lv_103', 'nv_sp', 'nv_sp_103').
    Skips bets where `bet[price_key]` is None or <= 1.0001.
    Returns bets, lay_wins, lay_win_pct, liability, net, pot_pct, se_pct, pot_drop1, avg_win_net, dh_hits.
    """
    nets: List[float] = []
    wins = 0
    win_nets: List[float] = []
    dh_hits = 0

    for bet in bets:
        odds = bet.get(price_key)
        if odds is None or float(odds) <= 1.0001:
            continue
        net, won = settle_lay_bet(
            lay_odds=float(odds),
            commission=float(bet["commission"]),
            is_winner=bool(bet["is_winner"]),
            n_winners=int(bet["n_winners"]),
            liability=liability,
        )
        nets.append(net)
        if won:
            wins += 1
            win_nets.append(net)
        if bool(bet["is_winner"]) and int(bet["n_winners"]) >= 2:
            dh_hits += 1

    n = len(nets)
    if n == 0:
        return {
            "bets": 0,
            "lay_wins": 0,
            "lay_win_pct": 0.0,
            "liability": 0.0,
            "net": 0.0,
            "pot_pct": 0.0,
            "se_pct": 0.0,
            "pot_drop1": 0.0,
            "avg_win_net": 0.0,
            "dh_hits": 0,
        }

    total_liab = n * liability
    net_sum = sum(nets)
    pot = (net_sum / total_liab) * 100.0
    if n > 1:
        mean_n = net_sum / n
        var_n = sum((x - mean_n) ** 2 for x in nets) / (n - 1)
        se_pct = (math.sqrt(n * var_n) / total_liab) * 100.0
    else:
        se_pct = 0.0

    # POT(-1): drop single largest winning lay return (shortest-priced losing fav)
    max_win_idx: Optional[int] = None
    max_win_val = 0.0
    for idx, val in enumerate(nets):
        if val > max_win_val:
            max_win_val = val
            max_win_idx = idx
    if max_win_idx is not None and n > 1:
        rem_net = net_sum - nets[max_win_idx]
        rem_liab = (n - 1) * liability
        pot_drop1 = (rem_net / rem_liab) * 100.0
    else:
        pot_drop1 = pot if n > 0 else 0.0

    return {
        "bets": n,
        "lay_wins": wins,
        "lay_win_pct": (wins / n) * 100.0,
        "liability": total_liab,
        "net": net_sum,
        "pot_pct": pot,
        "se_pct": se_pct,
        "pot_drop1": pot_drop1,
        "avg_win_net": (sum(win_nets) / len(win_nets)) if win_nets else 0.0,
        "dh_hits": dh_hits,
    }


def _odds_band_label(odds: float) -> str:
    for lbl, lo, hi in LAY_ODDS_BANDS:
        if lo <= odds < hi:
            return lbl
    return LAY_ODDS_BANDS[-1][0]


# ---------------------------------------------------------------------------
# Strictly Read-Only Data Loader & In-Memory Model Recomputation
# ---------------------------------------------------------------------------

def _load_readonly_data(
    snapshot_json: Optional[str],
    start_date: str,
    end_date: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Strictly READ-ONLY data loader (never writes to Firestore)."""
    if snapshot_json:
        snap = json.loads(Path(snapshot_json).read_text(encoding="utf-8"))
        meetings = list(snap.get("meetings") or [])
        races = list(snap.get("races") or [])
        settlements = list(snap.get("settlements") or [])
    else:
        store = FirestoreStore(dry_run=False)
        meetings = store.list_collection("meetings", limit=5000)
        races = store.list_collection("races", limit=5000)
        settlements = store.list_collection("settlements", limit=5000)

    def _in_range(doc: Dict[str, Any]) -> bool:
        d = str(doc.get("date") or "")[:10]
        return bool(d) and start_date <= d <= end_date

    return (
        [m for m in meetings if _in_range(m)],
        [r for r in races if _in_range(r)],
        [s for s in settlements if _in_range(s)],
    )


def build_lay_dataset(
    meetings: List[Dict[str, Any]],
    races: List[Dict[str, Any]],
    settlements: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Build in-memory race/runner dataset with:
      - Exact v1.2A composite recomputed from locked_audit_23pt (or audit_23pt) using factor_weights.json
      - v1.2A Live (a=1.03, b=0.24) Benter probabilities & rated_price
      - v1.2A Train-only (a=1.05, b=0.19) Benter probabilities & rated_price
      - Frozen v1.0 (72/28 stored rated_price; recomputed cleanly for >=2026-12-06 via factor_weights_v1.json)
      - Exact no-vig entry odds (nv_lv), no-vig closing SP (nv_sp), and +3% spread proxies
    """
    v12_cfg = load_factor_weights_v1_2()
    v10_cfg = load_factor_weights_v1()
    factor_defs_v12 = list(v12_cfg.get("factors") or [])
    factor_keys = [str(f["key"]) for f in factor_defs_v12]
    w_v12 = {str(f["key"]): float(f["weight"]) for f in factor_defs_v12}

    benter_a_live = float(v12_cfg.get("benter_a", 1.03))
    benter_b_live = float(v12_cfg.get("benter_b", 0.24))
    comp_center = float(v12_cfg.get("benter_composite_center", 50.0))
    comp_scale = float(v12_cfg.get("benter_composite_scale", 10.0))

    meeting_state_map: Dict[Tuple[str, str], str] = {}
    for m in meetings:
        d = str(m.get("date") or "")[:10]
        slug = str(m.get("slug") or "")
        st = str(m.get("state") or "").upper()
        if d and slug and st:
            meeting_state_map[(d, slug)] = st
    for r in races:
        d = str(r.get("date") or "")[:10]
        slug = str(r.get("meeting_slug") or "")
        st = str(r.get("state") or "").upper()
        if d and slug and st and (d, slug) not in meeting_state_map:
            meeting_state_map[(d, slug)] = st

    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    race_settlements = [s for s in settlements if s.get("kind") == "race"]

    full_races: List[Dict[str, Any]] = []
    dead_heat_races: List[str] = []
    skipped_low_nv_lv = 0
    locked_audit_races = 0

    for s in sorted(
        race_settlements,
        key=lambda x: (str(x.get("date") or ""), str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    ):
        rid = str(s.get("race_id") or s.get("settlement_id") or s.get("_doc_id") or "")
        race = race_by_id.get(rid)
        if not race or str(race.get("status") or "").upper() == "ABANDONED":
            continue
        d = str(race.get("date") or s.get("date") or "")[:10]
        slug = str(race.get("meeting_slug") or s.get("meeting_slug") or "")
        st = str(race.get("state") or s.get("state") or meeting_state_map.get((d, slug)) or "UNK").upper()
        rnum = int(race.get("race_number") or s.get("race_number") or 0)
        comm = commission_for_state(st)

        results = race.get("results") or []
        win_nums = {
            int(x["runner_number"])
            for x in results
            if int(x.get("position") or 0) == 1 and x.get("runner_number") is not None
        }
        if not win_nums:
            t4 = s.get("top4_order") or []
            if t4:
                win_nums = {int(t4[0])}
        if not win_nums:
            continue

        scr_set = {int(x) for x in (race.get("scratched_numbers") or []) if x is not None}
        active_raw = [
            sr
            for sr in (race.get("scored_runners") or [])
            if isinstance(sr, dict)
            and not sr.get("is_scratched")
            and int(sr.get("runner_number") or 0) not in scr_set
        ]
        if len(active_raw) < 2:
            continue

        has_locked = all(bool(sr.get("locked_audit_23pt")) for sr in active_raw)
        if has_locked:
            locked_audit_races += 1

        # Frozen v1.0 (72/28 stored rated_price)
        if d >= "2026-12-06":
            v10_in = []
            for sr in active_raw:
                c = copy.deepcopy(sr)
                if has_locked:
                    c["audit_23pt"] = copy.deepcopy(c["locked_audit_23pt"])
                v10_in.append(c)
            v10_scored = rescore_runners_with_weights(v10_in, v10_cfg)
            v10_race_tmp = {**race, "scored_runners": v10_scored, "model_version": "v1.0"}
            v10_priced = price_and_generate_bets(v10_race_tmp, weights_cfg=v10_cfg)
            v10_by_rn = {int(x.get("runner_number") or 0): x for x in (v10_priced.get("scored_runners") or v10_scored)}
        else:
            v10_by_rn = {int(x.get("runner_number") or 0): x for x in active_raw}

        runners_clean: List[Dict[str, Any]] = []
        for sr in active_raw:
            rn = int(sr.get("runner_number") or 0)
            lv = float(sr.get("live_win") or 0.0)
            if lv <= 1.0:
                continue
            aud_list = (sr.get("locked_audit_23pt") if has_locked else sr.get("audit_23pt")) or []
            aud_map = {str(a.get("key")): a for a in aud_list if isinstance(a, dict) and a.get("key")}

            comp_v12a = 0.0
            for fk in factor_keys:
                it = aud_map.get(fk) or {}
                sc = float(it.get("score", NEUTRAL_SCORE))
                comp_v12a += (sc / 10.0) * w_v12[fk]

            mf_item = aud_map.get("market_fluc") or {}
            mf_score = float(mf_item.get("score", NEUTRAL_SCORE))
            mf_pop = bool(mf_item.get("populated", mf_item.get("has_data", abs(mf_score - NEUTRAL_SCORE) > 1e-6)))

            v10_sr = v10_by_rn.get(rn, sr)
            v10_rp = float(v10_sr.get("rated_price") or 0.0)
            if v10_rp <= 1.0:
                p_v10_fallback = float((v10_sr.get("probabilities") or {}).get("win") or 0.0)
                v10_rp = (1.0 / p_v10_fallback) if p_v10_fallback > 1e-6 else lv
            p_v10 = min(0.9999, max(1e-6, 1.0 / v10_rp))

            sp_val = _extract_runner_sp(race, sr)
            runners_clean.append(
                {
                    "rid": rid,
                    "date": d,
                    "slug": slug,
                    "race_number": rnum,
                    "state": st,
                    "commission": comm,
                    "rn": rn,
                    "name": str(sr.get("name") or ""),
                    "is_winner": rn in win_nums,
                    "live_win": lv,
                    "sp": sp_val,
                    "comp_v12a": comp_v12a,
                    "mf_score": mf_score,
                    "mf_pop": mf_pop,
                    "p_v10": p_v10,
                    "rp_v10": v10_rp,
                }
            )

        n_win = sum(1 for x in runners_clean if x["is_winner"])
        if len(runners_clean) < 2 or n_win == 0:
            continue
        if n_win >= 2:
            dead_heat_races.append(f"{d} {slug} R{rnum} ({n_win}-way DH)")

        s_lv = sum(1.0 / x["live_win"] for x in runners_clean)
        has_all_sp = all(x["sp"] is not None and x["sp"] > 1.0 for x in runners_clean)
        s_sp = sum(1.0 / x["sp"] for x in runners_clean) if has_all_sp else 0.0

        p_nv_lv_list = [(1.0 / x["live_win"]) / s_lv for x in runners_clean]
        comp_list = [x["comp_v12a"] for x in runners_clean]

        p_live_list = compute_benter_probs_exact(
            p_nv_lv_list, comp_list, a=benter_a_live, b=benter_b_live, center=comp_center, scale=comp_scale
        )
        p_train_list = compute_benter_probs_exact(
            p_nv_lv_list, comp_list, a=1.05, b=0.19, center=comp_center, scale=comp_scale
        )

        for x, p_nv_lv, p_live, p_train in zip(runners_clean, p_nv_lv_list, p_live_list, p_train_list):
            nv_lv = 1.0 / max(p_nv_lv, 1e-12)
            if nv_lv <= 1.0001:
                skipped_low_nv_lv += 1
            p_nv_sp = ((1.0 / x["sp"]) / s_sp) if has_all_sp else None
            nv_sp = (1.0 / max(p_nv_sp, 1e-12)) if p_nv_sp is not None else None

            x["n_winners"] = n_win
            x["y"] = (1.0 / n_win) if x["is_winner"] else 0.0
            x["p_nv_lv"] = p_nv_lv
            x["nv_lv"] = nv_lv
            x["nv_lv_103"] = nv_lv * 1.03
            x["p_nv_sp"] = p_nv_sp
            x["nv_sp"] = nv_sp
            x["nv_sp_103"] = (nv_sp * 1.03) if nv_sp is not None else None

            x["p_v12a_live"] = p_live
            x["rp_v12a_live"] = 1.0 / max(p_live, 1e-12)
            x["p_v12a_train"] = p_train
            x["rp_v12a_train"] = 1.0 / max(p_train, 1e-12)

            # Pre-compute lay EV & ratio at entry price nv_lv for all 3 models
            for mkey, p_key, rp_key in (
                ("v12a_live", "p_v12a_live", "rp_v12a_live"),
                ("v12a_train", "p_v12a_train", "rp_v12a_train"),
                ("v10", "p_v10", "rp_v10"),
            ):
                x[f"ev_{mkey}"] = compute_lay_ev(x[p_key], nv_lv, comm)
                x[f"ratio_{mkey}"] = x[rp_key] / nv_lv

        full_races.append(
            {
                "rid": rid,
                "date": d,
                "slug": slug,
                "state": st,
                "commission": comm,
                "race_number": rnum,
                "is_train": d <= TRAIN_END_DATE,
                "is_holdout": d >= VAL_START_DATE,
                "is_core5": st in CORE5_STATES,
                "is_high_comm": st in HIGH_COMM_STATES,
                "is_v11_live": d >= "2026-12-06" and not bool(race.get("recovered_post_jump")),
                "has_all_sp": has_all_sp,
                "n_winners": n_win,
                "runners": runners_clean,
            }
        )

    meta = {
        "n_races": len(full_races),
        "n_runners": sum(len(r["runners"]) for r in full_races),
        "n_winners": sum(1 for r in full_races for x in r["runners"] if x["is_winner"]),
        "dead_heat_races": dead_heat_races,
        "n_sp_races": sum(1 for r in full_races if r["has_all_sp"]),
        "n_train_races": sum(1 for r in full_races if r["is_train"]),
        "n_train_sp_races": sum(1 for r in full_races if r["is_train"] and r["has_all_sp"]),
        "n_holdout_races": sum(1 for r in full_races if r["is_holdout"]),
        "n_holdout_sp_races": sum(1 for r in full_races if r["is_holdout"] and r["has_all_sp"]),
        "n_live_era_races": sum(1 for r in full_races if r["is_v11_live"]),
        "n_live_era_sp_races": sum(1 for r in full_races if r["is_v11_live"] and r["has_all_sp"]),
        "locked_audit_races": locked_audit_races,
        "skipped_low_nv_lv": skipped_low_nv_lv,
        "w_v12_sum": round(sum(w_v12.values()), 2),
        "benter_a_live": benter_a_live,
        "benter_b_live": benter_b_live,
    }
    return full_races, meta


# ---------------------------------------------------------------------------
# Selection & Formatting Helpers
# ---------------------------------------------------------------------------

def select_lays(
    races: Sequence[Dict[str, Any]],
    *,
    predicate: Callable[[Dict[str, Any]], bool],
    rank_key: Callable[[Dict[str, Any]], float],
    mode: str,
) -> List[Dict[str, Any]]:
    """
    Select qualifying lay bets strictly on pre-jump entry criteria:
      - mode == 'top1': single highest `rank_key` qualifying runner per race
      - mode == 'all': all qualifying runners across each race
    """
    out: List[Dict[str, Any]] = []
    for r in races:
        cands = [x for x in r["runners"] if x["nv_lv"] > 1.0001 and predicate(x)]
        if not cands:
            continue
        if mode == "top1":
            best = max(cands, key=rank_key)
            out.append(best)
        else:
            out.extend(cands)
    return out


def _fmt_pct(val: float, bets: int, show_plus: bool = True) -> str:
    if bets == 0:
        return "—"
    return f"{val:+.2f}%" if show_plus else f"{val:.1f}%"


def _eval_row(bets: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    s_lv = summarize_lay_bets(bets, "nv_lv")
    s_lv3 = summarize_lay_bets(bets, "nv_lv_103")
    s_sp = summarize_lay_bets(bets, "nv_sp")
    s_sp3 = summarize_lay_bets(bets, "nv_sp_103")
    return {"lv": s_lv, "lv3": s_lv3, "sp": s_sp, "sp3": s_sp3}


def _print_md_row(label: str, ev: Dict[str, Any], include_avg_win: bool = False) -> None:
    lv, lv3, sp, sp3 = ev["lv"], ev["lv3"], ev["sp"], ev["sp3"]
    b = lv["bets"]
    b_sp = sp["bets"]
    avg_col = f" | ${lv['avg_win_net']:.2f}" if include_avg_win else ""
    print(
        f"| {label} | {b} | {_fmt_pct(lv['lay_win_pct'], b, False)} | "
        f"${lv['liability']:,.0f} | ${lv['net']:+,.2f} | "
        f"{_fmt_pct(lv['pot_pct'], b)} | {_fmt_pct(lv3['pot_pct'], b)} | "
        f"{_fmt_pct(lv['se_pct'], b, False)} | {_fmt_pct(lv['pot_drop1'], b)}{avg_col} | "
        f"{b_sp} | {_fmt_pct(sp['pot_pct'], b_sp)} | {_fmt_pct(sp3['pot_pct'], b_sp)} |"
    )


def _print_md_header(first_col: str, include_avg_win: bool = False) -> None:
    avg_hdr = " | AvgWin$" if include_avg_win else ""
    avg_sep = "|---:" if include_avg_win else ""
    print(
        f"| {first_col} | Bets | Lay W% | Liab | Net@nv_lv | POT@nv_lv | POT@lv+3% | SE% | POT(-1){avg_hdr} | SP Bets | POT@nv_sp | POT@sp+3% |"
    )
    print(f"|---|---:|---:|---:|---:|---:|---:|---:|---:{avg_sep}|---:|---:|---:|")


# ---------------------------------------------------------------------------
# Main Backtest Runner
# ---------------------------------------------------------------------------

def run_lay_backtest(
    start_date: str = "2026-11-25",
    end_date: str = "2026-12-20",
    snapshot_json: Optional[str] = None,
) -> None:
    t0 = time.monotonic()
    meetings, races, settlements = _load_readonly_data(snapshot_json, start_date, end_date)
    full_races, meta = build_lay_dataset(meetings, races, settlements)

    print("=" * 116)
    print(f"TURFEDGE AU — STRICTLY READ-ONLY LAY-BETTING FEASIBILITY BACKTEST ({start_date} -> {end_date})")
    print("Guardrails: 0 Firestore writes | 0 config/weight edits | 0 public artifacts | Fixed $10.00 liability/lay")
    print("=" * 116)
    print(
        f"Dataset      : {meta['n_races']} settled races | {meta['n_runners']:,} active runners | "
        f"{meta['n_winners']} winners (dead heats: {len(meta['dead_heat_races'])} -> {', '.join(meta['dead_heat_races']) or 'None'})"
    )
    print(
        f"SP & Splits  : {meta['n_sp_races']} Closing-SP races | "
        f"Train (<={TRAIN_END_DATE}): {meta['n_train_races']} races ({meta['n_train_sp_races']} SP) | "
        f"Holdout (>={VAL_START_DATE}): {meta['n_holdout_races']} races ({meta['n_holdout_sp_races']} SP)"
    )
    print(
        f"Live Pre-Jump: {meta['n_live_era_races']} races ({meta['n_live_era_sp_races']} SP) on >=2026-12-06 (!recovered_post_jump) | "
        f"locked_audit_23pt={meta['locked_audit_races']}/{meta['n_races']} | skipped_nv_lv<=1.0={meta['skipped_low_nv_lv']}"
    )
    print(
        f"Models       : v1.2A Live (w_sum={meta['w_v12_sum']}%, a={meta['benter_a_live']}, b={meta['benter_b_live']}) | "
        f"v1.2A Train-only (a=1.05, b=0.19) | Frozen v1.0 (72/28 stored rated_price)"
    )
    print(
        "Commission   : AU Betfair MBR 10% (NSW, ACT) / 8% (VIC, QLD, SA, WA, TAS, NT) on net winnings only. "
        "Note: Betfair SP requires $30 min liability per BSP lay (vs $1 min stake regular Exchange) — execution constraint only, POT% unchanged."
    )

    models: Tuple[Tuple[str, str], ...] = (
        ("v1.2A Live (1.03, 0.24)", "v12a_live"),
        ("v1.2A Train-only (1.05, 0.19)", "v12a_train"),
        ("v1.0 Frozen (72/28)", "v10"),
    )

    thresholds: Tuple[Tuple[str, Callable[[str], Callable[[Dict[str, Any]], bool]], Callable[[str], Callable[[Dict[str, Any]], float]]], ...] = (
        ("EV > 0%", lambda m: (lambda x: x[f"ev_{m}"] > 0.0), lambda m: (lambda x: x[f"ev_{m}"])),
        ("EV > 2%", lambda m: (lambda x: x[f"ev_{m}"] > 0.02), lambda m: (lambda x: x[f"ev_{m}"])),
        ("EV > 5%", lambda m: (lambda x: x[f"ev_{m}"] > 0.05), lambda m: (lambda x: x[f"ev_{m}"])),
        ("EV > 8%", lambda m: (lambda x: x[f"ev_{m}"] > 0.08), lambda m: (lambda x: x[f"ev_{m}"])),
        ("Ratio >= 1.15x", lambda m: (lambda x: x[f"ratio_{m}"] >= 1.15), lambda m: (lambda x: x[f"ev_{m}"])),
        ("Ratio >= 1.25x", lambda m: (lambda x: x[f"ratio_{m}"] >= 1.25), lambda m: (lambda x: x[f"ev_{m}"])),
    )

    # =========================================================================
    # SECTION 1: FULL-SAMPLE MODEL COMPARISON x SELECTION MODE x THRESHOLD
    # =========================================================================
    for mode, mode_title in (
        ("top1", "1A. FULL LEDGER — TOP-1 LAY PER RACE (Highest Positive Lay EV; Ratio Rows Ranked by Lay EV)"),
        ("all", "1B. FULL LEDGER — ALL QUALIFYING RUNNERS"),
    ):
        print(f"\n### {mode_title}")
        _print_md_header("Model · Threshold")
        for m_label, m_key in models:
            for t_label, pred_factory, rank_factory in thresholds:
                bets = select_lays(full_races, predicate=pred_factory(m_key), rank_key=rank_factory(m_key), mode=mode)
                _print_md_row(f"{m_label} · {t_label}", _eval_row(bets))

    # =========================================================================
    # SECTION 2: ODDS BAND BREAKDOWN (v1.2A Live & Train-only at EV>0% & EV>2%)
    # =========================================================================
    print("\n### 2. ODDS BAND BREAKDOWN (nv_lv Bands — Flagging $20+ Low-Margin Lays)")
    for m_label, m_key in (("v1.2A Live", "v12a_live"), ("v1.2A Train-only", "v12a_train")):
        for mode, m_short in (("top1", "Top-1"), ("all", "All")):
            for ev_lbl, ev_cut in (("EV > 0%", 0.0), ("EV > 2%", 0.02)):
                bets = select_lays(
                    full_races,
                    predicate=lambda x, mk=m_key, c=ev_cut: x[f"ev_{mk}"] > c,
                    rank_key=lambda x, mk=m_key: x[f"ev_{mk}"],
                    mode=mode,
                )
                print(f"\n#### {m_label} · {m_short} · {ev_lbl}")
                _print_md_header("nv_lv Band", include_avg_win=True)
                for band_lbl, _, _ in LAY_ODDS_BANDS:
                    sub = [b for b in bets if _odds_band_label(b["nv_lv"]) == band_lbl]
                    tag = f"{band_lbl} [LOW-MARGIN]" if band_lbl == "$20.00+" else band_lbl
                    _print_md_row(tag, _eval_row(sub), include_avg_win=True)
                sub_lt10 = [b for b in bets if b["nv_lv"] < 10.0]
                sub_lt20 = [b for b in bets if b["nv_lv"] < 20.0]
                _print_md_row("Subtotal <$10.00", _eval_row(sub_lt10), include_avg_win=True)
                _print_md_row("Subtotal <$20.00", _eval_row(sub_lt20), include_avg_win=True)

    # =========================================================================
    # SECTION 3: SCOPE & COMMISSION BREAKDOWN
    # =========================================================================
    print("\n### 3. SCOPE & COMMISSION BREAKDOWN (Core 5 vs All 8; NSW/ACT 10% vs Other 8%)")
    scope_slices = (
        ("All 8 States", full_races),
        ("Core 5 (VIC/NSW/QLD/WA/SA)", [r for r in full_races if r["is_core5"]]),
        ("Non-Core (TAS/ACT/NT)", [r for r in full_races if not r["is_core5"]]),
        ("NSW/ACT (10% MBR)", [r for r in full_races if r["is_high_comm"]]),
        ("Other 6 States (8% MBR)", [r for r in full_races if not r["is_high_comm"]]),
    )
    for m_label, m_key in (("v1.2A Live", "v12a_live"), ("v1.2A Train-only", "v12a_train")):
        for mode, m_short in (("top1", "Top-1"), ("all", "All")):
            print(f"\n#### {m_label} · {m_short}")
            _print_md_header("Threshold · Scope")
            for ev_lbl, ev_cut in (("EV > 0%", 0.0), ("EV > 2%", 0.02)):
                for s_lbl, r_sub in scope_slices:
                    bets = select_lays(
                        r_sub,
                        predicate=lambda x, mk=m_key, c=ev_cut: x[f"ev_{mk}"] > c,
                        rank_key=lambda x, mk=m_key: x[f"ev_{mk}"],
                        mode=mode,
                    )
                    _print_md_row(f"{ev_lbl} · {s_lbl}", _eval_row(bets))

    # =========================================================================
    # SECTION 4: CHRONOLOGICAL SPLIT — TRAIN (11-25..12-12) vs HOLDOUT (12-13..12-20)
    # =========================================================================
    print("\n### 4. CHRONOLOGICAL SPLIT — TRAIN (11-25..12-12) vs HOLDOUT (12-13..12-20)")
    train_races = [r for r in full_races if r["is_train"]]
    holdout_races = [r for r in full_races if r["is_holdout"]]
    for mode, m_short in (("top1", "Top-1 Lay/Race"), ("all", "All Qualifying")):
        print(f"\n#### Chronological Split · {m_short}")
        _print_md_header("Model · Threshold · Period")
        for m_label, m_key in models:
            for ev_lbl, ev_cut in (("EV > 0%", 0.0), ("EV > 2%", 0.02)):
                for p_lbl, r_sub in (("Train (11-25..12-12)", train_races), ("Holdout (12-13..12-20)", holdout_races)):
                    bets = select_lays(
                        r_sub,
                        predicate=lambda x, mk=m_key, c=ev_cut: x[f"ev_{mk}"] > c,
                        rank_key=lambda x, mk=m_key: x[f"ev_{mk}"],
                        mode=mode,
                    )
                    _print_md_row(f"{m_label} · {ev_lbl} · {p_lbl}", _eval_row(bets))

    # =========================================================================
    # SECTION 5: DRIFTER-ONLY #25 MARKET_FLUC SLICE (LIVE PRE-JUMP >= 2026-12-06)
    # =========================================================================
    live_races = [r for r in full_races if r["is_v11_live"]]
    live_sp_races = [r for r in live_races if r["has_all_sp"]]
    print("\n### 5. DRIFTER-ONLY #25 MARKET_FLUC SLICE (Strictly Live Pre-Jump >= 2026-12-06, 0 Rebuilt/Recovered Docs)")
    print(f"Live era subset: {len(live_races)} races ({len(live_sp_races)} with full-field Closing SP)")

    # 5A. Conditional-Logit Steam vs Drift Asymmetry Test against Closing SP & Entry Odds
    if len(live_sp_races) >= 20:
        def _xy(rlist, fn):
            return [([fn(x) for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in rlist]

        print("\n#### 5A. #25 Steam vs Drift Symmetry Check (Conditional Logit on Live Pre-Jump SP Subset)")
        print("| Baseline Market | Linear b(mf-5) (z, p) | Steam b(max(0,mf-5)) (z, p) | Drift b(min(0,mf-5)) (z, p) | Joint LR p vs Mkt |")
        print("|---|---|---|---|---|")
        for mkt_lbl, p_field in (("No-vig Closing SP (nv_sp)", "p_nv_sp"), ("No-vig Entry Live (nv_lv)", "p_nv_lv")):
            f0 = fit_clogit_newton(_xy(live_sp_races, lambda x, pf=p_field: [math.log(max(x[pf], 1e-12))]), 1)
            f_lin = fit_clogit_newton(
                _xy(live_sp_races, lambda x, pf=p_field: [math.log(max(x[pf], 1e-12)), x["mf_score"] - 5.0]), 2
            )
            p_lin = _chi2_1df_p(2.0 * (f0["nll"] - f_lin["nll"]))
            f_asym = fit_clogit_newton(
                _xy(
                    live_sp_races,
                    lambda x, pf=p_field: [
                        math.log(max(x[pf], 1e-12)),
                        max(0.0, x["mf_score"] - 5.0),
                        min(0.0, x["mf_score"] - 5.0),
                    ],
                ),
                3,
            )
            p_steam = _normal_two_sided_p(f_asym["z"][1])
            p_drift = _normal_two_sided_p(f_asym["z"][2])
            # 2-df chi2 p-value for joint LR stat: exp(-stat/2)
            lr_joint = max(0.0, 2.0 * (f0["nll"] - f_asym["nll"]))
            p_joint = math.exp(-0.5 * lr_joint)
            print(
                f"| {mkt_lbl} | {f_lin['beta'][1]:+.3f} (z={f_lin['z'][1]:+.2f}, p={p_lin:.4f}) | "
                f"{f_asym['beta'][1]:+.3f} (z={f_asym['z'][1]:+.2f}, p={p_steam:.4f}) | "
                f"{f_asym['beta'][2]:+.3f} (z={f_asym['z'][2]:+.2f}, p={p_drift:.4f}) | p={p_joint:.4f} |"
            )

    # 5B. Drifter Lay Backtest Table (reporting SP-side SE% and POT(-1) as well!)
    drifter_specs: Tuple[Tuple[str, Callable[[Dict[str, Any]], bool], Callable[[Dict[str, Any]], float]], ...] = (
        ("mf < 5.0 (All drifters)", lambda x: x["mf_score"] < 5.0, lambda x: -x["mf_score"]),
        ("mf <= 4.0 (Moderate+ drifters)", lambda x: x["mf_score"] <= 4.0, lambda x: -x["mf_score"]),
        ("mf <= 3.5 (Strong drifters)", lambda x: x["mf_score"] <= 3.5, lambda x: -x["mf_score"]),
        ("mf <= 3.0 (Heavy drifters)", lambda x: x["mf_score"] <= 3.0, lambda x: -x["mf_score"]),
        ("mf < 5.0 & nv_lv < $10", lambda x: x["mf_score"] < 5.0 and x["nv_lv"] < 10.0, lambda x: -x["mf_score"]),
        ("mf <= 3.5 & nv_lv < $10", lambda x: x["mf_score"] <= 3.5 and x["nv_lv"] < 10.0, lambda x: -x["mf_score"]),
        ("v1.2A Live EV > 0% & mf < 5.0", lambda x: x["ev_v12a_live"] > 0.0 and x["mf_score"] < 5.0, lambda x: x["ev_v12a_live"]),
        ("v1.2A Live EV > 2% & mf < 5.0", lambda x: x["ev_v12a_live"] > 0.02 and x["mf_score"] < 5.0, lambda x: x["ev_v12a_live"]),
        ("v1.2A Live EV > 0% & mf <= 3.5", lambda x: x["ev_v12a_live"] > 0.0 and x["mf_score"] <= 3.5, lambda x: x["ev_v12a_live"]),
        ("v1.2A Train EV > 0% & mf < 5.0", lambda x: x["ev_v12a_train"] > 0.0 and x["mf_score"] < 5.0, lambda x: x["ev_v12a_train"]),
    )

    for mode, m_short in (("top1", "Top-1 per Race"), ("all", "All Qualifying")):
        print(f"\n#### 5B. Drifter Lay Slice · {m_short} (Live Pre-Jump >= 2026-12-06)")
        print(
            "| Drifter Filter | Bets | Lay W% | Liab | POT@nv_lv | POT@lv+3% | SP Bets | SP Lay W% | Net@nv_sp | POT@nv_sp | POT@sp+3% | SP SE% | SP POT(-1) |"
        )
        print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for lbl, pred, rkey in drifter_specs:
            bets = select_lays(live_races, predicate=pred, rank_key=rkey, mode=mode)
            ev = _eval_row(bets)
            lv, lv3, sp, sp3 = ev["lv"], ev["lv3"], ev["sp"], ev["sp3"]
            b, b_sp = lv["bets"], sp["bets"]
            print(
                f"| {lbl} | {b} | {_fmt_pct(lv['lay_win_pct'], b, False)} | ${lv['liability']:,.0f} | "
                f"{_fmt_pct(lv['pot_pct'], b)} | {_fmt_pct(lv3['pot_pct'], b)} | "
                f"{b_sp} | {_fmt_pct(sp['lay_win_pct'], b_sp, False)} | ${sp['net']:+,.2f} | "
                f"{_fmt_pct(sp['pot_pct'], b_sp)} | {_fmt_pct(sp3['pot_pct'], b_sp)} | "
                f"{_fmt_pct(sp['se_pct'], b_sp, False)} | {_fmt_pct(sp['pot_drop1'], b_sp)} |"
            )

    # Dead-heat check across primary v1.2A Live EV>0% All
    all_v12_ev0 = select_lays(
        full_races, predicate=lambda x: x["ev_v12a_live"] > 0.0, rank_key=lambda x: x["ev_v12a_live"], mode="all"
    )
    dh_sum = summarize_lay_bets(all_v12_ev0, "nv_lv")
    print(
        f"\nDiagnostics: dead-heat winners laid in v1.2A Live EV>0% (All) = {dh_sum['dh_hits']} | "
        f"elapsed = {time.monotonic() - t0:.2f}s | 0 Firestore writes."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Strictly read-only lay-betting feasibility backtest.")
    parser.add_argument("--start-date", default="2026-11-25")
    parser.add_argument("--end-date", default="2026-12-20")
    parser.add_argument("--snapshot-json", default=None, help="Optional local JSON snapshot for offline tests")
    args = parser.parse_args()
    run_lay_backtest(start_date=args.start_date, end_date=args.end_date, snapshot_json=args.snapshot_json)


if __name__ == "__main__":
    main()
