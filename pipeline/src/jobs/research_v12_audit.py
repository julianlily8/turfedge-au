from __future__ import annotations

import argparse
import copy
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pipeline.src.engine.pricing import (
    _build_exotics,
    _harville_top_k_probs,
    build_meeting_quaddie,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import (
    NEUTRAL_SCORE,
    load_factor_weights_v1,
    rescore_runners_with_weights,
)
from pipeline.src.engine.settlement import settle_race
from pipeline.src.firestore_client import FirestoreStore

CORE_STATES = {"VIC", "NSW", "SA"}
ALL_STATES = ("VIC", "NSW", "QLD", "WA", "SA", "TAS", "NT", "ACT")
TRAIN_END_DATE = "2026-12-12"
VAL_START_DATE = "2026-12-13"

FACTOR_GROUPS: Dict[str, List[str]] = {
    "Market_Fluc": ["market_fluc"],
    "Speed_Pace_Class": ["adjusted_sectionals", "speedmap_pace", "class_track_distance"],
    "Fitness_Trials_Prep": ["days_since_run", "recent_trials", "target_race_prep", "gear_changes", "weight_claims", "pedigree_suitability"],
    "Connections": ["jockey_form", "jockey_horse_affinity", "jockey_course_record", "trainer_form"],
    "Track_Bias_Weather": ["weather_ground", "rail_placement", "wind_impact", "current_meeting_bias", "historical_track_bias", "barrier_geometry"],
    "Qualitative_Intel": ["injury_history", "stewards_comments", "trainer_jockey_commentary", "youtube_transcripts", "turf_press_intel"],
}

ODDS_BUCKETS = (
    ("<$2.50", 0.0, 2.50),
    ("$2.50-$4.00", 2.50, 4.00),
    ("$4.00-$6.00", 4.00, 6.00),
    ("$6.00-$10.00", 6.00, 10.00),
    ("$10.00-$20.00", 10.00, 20.00),
    ("$20.00+", 20.00, 1e9),
)

ODDS_BUCKETS_STAGE4 = (
    ("<$1.50 (skip)", 0.0, 1.50),
    ("$1.50-$2.50", 1.50, 2.50),
    ("$2.50-$4.00", 2.50, 4.00),
    ("$4.00-$6.00", 4.00, 6.00),
    ("$6.00-$10.00", 6.00, 10.00),
    ("$10.00-$20.00", 10.00, 20.00),
    ("$20.00+", 20.00, 1e9),
)


# ---------------------------------------------------------------------------
# Pure-Python Numerical Linear Algebra & Conditional Logistic Regression
# ---------------------------------------------------------------------------

def _normal_two_sided_p(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2.0))


def _chi2_1df_p(stat: float) -> float:
    if stat <= 0.0:
        return 1.0
    return math.erfc(math.sqrt(stat / 2.0))


def _invert_matrix(mat: List[List[float]]) -> Optional[List[List[float]]]:
    """Gauss-Jordan matrix inversion with partial pivoting."""
    n = len(mat)
    if n == 0:
        return []
    aug = [list(map(float, row)) + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            return None
        if piv != col:
            aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        row_c = aug[col]
        for j in range(2 * n):
            row_c[j] /= div
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor == 0.0:
                continue
            row_r = aug[r]
            for j in range(2 * n):
                row_r[j] -= factor * row_c[j]
    return [row[n:] for row in aug]


def _solve_linear(mat: List[List[float]], rhs: List[float]) -> Optional[List[float]]:
    """Solve Ax = b via Gaussian elimination with partial pivoting."""
    n = len(mat)
    if n == 0:
        return []
    aug = [list(map(float, mat[i])) + [float(rhs[i])] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            return None
        if piv != col:
            aug[col], aug[piv] = aug[piv], aug[col]
        piv_val = aug[col][col]
        for r in range(col + 1, n):
            fac = aug[r][col] / piv_val
            if fac == 0.0:
                continue
            row_r = aug[r]
            row_c = aug[col]
            for j in range(col, n + 1):
                row_r[j] -= fac * row_c[j]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = aug[i][n]
        row_i = aug[i]
        for j in range(i + 1, n):
            s -= row_i[j] * x[j]
        x[i] = s / row_i[i]
    return x


def _softmax_stable(etas: List[float]) -> List[float]:
    m = max(etas)
    exps = [math.exp(max(-500.0, min(500.0, e - m))) for e in etas]
    s = sum(exps) or 1.0
    return [e / s for e in exps]


def _eval_clogit(
    races_data: List[Tuple[List[List[float]], List[float]]],
    beta: List[float],
    l2: float = 0.0,
    unpenalized_indices: Optional[set] = None,
) -> Tuple[float, List[float], List[List[float]]]:
    """
    Evaluate regularized conditional logit NLL, gradient, and exact Fisher Information Hessian.
    races_data: list of (X_race [m x p], y_race [m], where sum(y_race) == 1.0).
    """
    p = len(beta)
    unpen = unpenalized_indices or set()
    nll = 0.0
    grad = [0.0] * p
    hess = [[0.0] * p for _ in range(p)]

    for X_r, y_r in races_data:
        etas = [sum(x_i[k] * beta[k] for k in range(p)) for x_i in X_r]
        probs = _softmax_stable(etas)
        mean_x = [0.0] * p
        for idx, (x_i, pi, yi) in enumerate(zip(X_r, probs, y_r)):
            if yi > 0.0:
                nll -= yi * math.log(max(pi, 1e-15))
            diff = pi - yi
            for k in range(p):
                xk = x_i[k]
                grad[k] += diff * xk
                mean_x[k] += pi * xk
        for x_i, pi in zip(X_r, probs):
            for j in range(p):
                dxj = x_i[j] - mean_x[j]
                pj = pi * dxj
                hj = hess[j]
                for k in range(j, p):
                    hj[k] += pj * (x_i[k] - mean_x[k])

    for j in range(p):
        for k in range(j + 1, p):
            hess[k][j] = hess[j][k]

    if l2 > 0.0:
        for k in range(p):
            if k not in unpen:
                nll += 0.5 * l2 * beta[k] * beta[k]
                grad[k] += l2 * beta[k]
                hess[k][k] += l2

    return nll, grad, hess


def _eval_clogit_nll_grad(
    races_data: List[Tuple[List[List[float]], List[float]]],
    beta: List[float],
    l2: float = 0.0,
    unpenalized_indices: Optional[set] = None,
) -> Tuple[float, List[float]]:
    p = len(beta)
    unpen = unpenalized_indices or set()
    nll = 0.0
    grad = [0.0] * p
    for X_r, y_r in races_data:
        etas = [sum(x_i[k] * beta[k] for k in range(p)) for x_i in X_r]
        probs = _softmax_stable(etas)
        for x_i, pi, yi in zip(X_r, probs, y_r):
            if yi > 0.0:
                nll -= yi * math.log(max(pi, 1e-15))
            diff = pi - yi
            for k in range(p):
                grad[k] += diff * x_i[k]
    if l2 > 0.0:
        for k in range(p):
            if k not in unpen:
                nll += 0.5 * l2 * beta[k] * beta[k]
                grad[k] += l2 * beta[k]
    return nll, grad


def fit_clogit_newton(
    races_data: List[Tuple[List[List[float]], List[float]]],
    p: int,
    l2: float = 0.0,
    unpenalized_indices: Optional[set] = None,
    max_iter: int = 30,
    tol: float = 1e-8,
) -> Dict[str, Any]:
    """Fit exact (or L2-penalized) McFadden conditional logit via damped Newton-Raphson."""
    beta = [0.0] * p
    unpen = unpenalized_indices or set()
    nll = 0.0
    hess = [[0.0] * p for _ in range(p)]

    for _ in range(max_iter):
        nll, grad, hess = _eval_clogit(races_data, beta, l2=l2, unpenalized_indices=unpen)
        # Tiny ridge jitter only if singular
        step = _solve_linear(hess, [-g for g in grad])
        if step is None:
            reg_h = [list(row) for row in hess]
            for k in range(p):
                reg_h[k][k] += 1e-6
            step = _solve_linear(reg_h, [-g for g in grad])
            if step is None:
                break
        max_step = max((abs(s) for s in step), default=0.0)
        # Backtracking line search
        alpha = 1.0
        dir_deriv = sum(g * s for g, s in zip(grad, step))
        while alpha > 1e-6:
            cand = [b + alpha * s for b, s in zip(beta, step)]
            cand_nll, _ = _eval_clogit_nll_grad(races_data, cand, l2=l2, unpenalized_indices=unpen)
            if cand_nll <= nll + 1e-4 * alpha * dir_deriv + 1e-12:
                beta = cand
                nll = cand_nll
                break
            alpha *= 0.5
        if max_step * alpha < tol:
            break

    raw_nll, _, final_hess = _eval_clogit(races_data, beta, l2=l2, unpenalized_indices=unpen)
    unpen_nll, _ = _eval_clogit_nll_grad(races_data, beta, l2=0.0)
    cov = _invert_matrix(final_hess)
    se = [math.sqrt(max(cov[k][k], 0.0)) if cov is not None else float("nan") for k in range(p)]
    z_stats = [beta[k] / se[k] if se[k] and not math.isnan(se[k]) and se[k] > 0 else 0.0 for k in range(p)]
    return {
        "beta": beta,
        "se": se,
        "z": z_stats,
        "nll": unpen_nll,
        "pen_nll": raw_nll,
    }


def fit_clogit_lasso(
    races_data: List[Tuple[List[List[float]], List[float]]],
    p: int,
    l1: float,
    unpenalized_indices: Optional[set] = None,
    max_iter: int = 250,
    tol: float = 1e-6,
) -> Dict[str, Any]:
    """Fit L1-penalized conditional logit via accelerated proximal gradient (FISTA) with backtracking."""
    unpen = unpenalized_indices or set()
    x = [0.0] * p
    y_pt = [0.0] * p
    t = 1.0
    step_size = 1.0 / max(1.0, len(races_data) * 0.25)

    def _prox(v: List[float], thresh: float) -> List[float]:
        out = []
        for k, vk in enumerate(v):
            if k in unpen:
                out.append(vk)
            elif vk > thresh:
                out.append(vk - thresh)
            elif vk < -thresh:
                out.append(vk + thresh)
            else:
                out.append(0.0)
        return out

    for _ in range(max_iter):
        fy, gy = _eval_clogit_nll_grad(races_data, y_pt, l2=0.0)
        # Backtracking for Lipschitz bound
        s = min(step_size * 1.25, 1.0)
        x_new = x
        while s > 1e-9:
            cand = _prox([y_pt[k] - s * gy[k] for k in range(p)], s * l1)
            fc, _ = _eval_clogit_nll_grad(races_data, cand, l2=0.0)
            diff = [cand[k] - y_pt[k] for k in range(p)]
            quad = fy + sum(gy[k] * diff[k] for k in range(p)) + (0.5 / s) * sum(d * d for d in diff)
            if fc <= quad + 1e-10:
                x_new = cand
                step_size = s
                break
            s *= 0.5
        max_diff = max((abs(x_new[k] - x[k]) for k in range(p)), default=0.0)
        t_new = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t * t))
        # Adaptive restart if momentum overshoots
        if sum((y_pt[k] - x_new[k]) * (x_new[k] - x[k]) for k in range(p)) > 0:
            t_new = 1.0
            y_pt = list(x_new)
        else:
            mom = (t - 1.0) / t_new
            y_pt = [x_new[k] + mom * (x_new[k] - x[k]) for k in range(p)]
        x = x_new
        t = t_new
        if max_diff < tol:
            break

    unpen_nll, _ = _eval_clogit_nll_grad(races_data, x, l2=0.0)
    return {"beta": x, "nll": unpen_nll}


def evaluate_probs_metrics(
    race_prob_pairs: List[Tuple[List[float], List[float]]],
) -> Dict[str, float]:
    """Compute Race Log-Loss, Per-Runner BCE Log-Loss, Per-Runner Brier, Race Brier, and Top-1 Accuracy."""
    n_races = len(race_prob_pairs)
    if n_races == 0:
        return {"races": 0, "runners": 0, "race_ll": 0.0, "runner_bce": 0.0, "runner_brier": 0.0, "race_brier": 0.0, "top1_acc": 0.0}
    race_ll = 0.0
    runner_bce = 0.0
    runner_brier = 0.0
    n_runners = 0
    top1_hits = 0.0
    for probs, ys in race_prob_pairs:
        s = sum(probs) or 1.0
        ps = [max(1e-12, min(1.0 - 1e-12, p / s)) for p in probs]
        for p, y in zip(ps, ys):
            if y > 0.0:
                race_ll -= y * math.log(p)
            runner_bce -= (y * math.log(p) + (1.0 - y) * math.log(1.0 - p))
            runner_brier += (p - y) ** 2
            n_runners += 1
        best_i = max(range(len(ps)), key=lambda i: ps[i])
        top1_hits += ys[best_i]
    return {
        "races": n_races,
        "runners": n_runners,
        "race_ll": race_ll / n_races,
        "runner_bce": runner_bce / max(1, n_runners),
        "runner_brier": runner_brier / max(1, n_runners),
        "race_brier": runner_brier / n_races,
        "top1_acc": (top1_hits / n_races) * 100.0,
    }


def predict_clogit_probs(
    races_data: List[Tuple[List[List[float]], List[float]]],
    beta: List[float],
) -> List[Tuple[List[float], List[float]]]:
    p = len(beta)
    out = []
    for X_r, y_r in races_data:
        etas = [sum(x_i[k] * beta[k] for k in range(p)) for x_i in X_r]
        out.append((_softmax_stable(etas), y_r))
    return out


# ---------------------------------------------------------------------------
# Data Loading & Bet Statistics Helpers
# ---------------------------------------------------------------------------

def _eff_stake(bet: Optional[Dict[str, Any]], exotic: bool = False) -> float:
    if not isinstance(bet, dict):
        return 0.0
    if bet.get("void") or str(bet.get("status") or "").upper() == "VOID":
        return 0.0
    if exotic:
        if bet.get("combos_live") is not None and int(bet["combos_live"]) == 0:
            return 0.0
        if bet.get("effective_stake") is not None:
            return float(bet["effective_stake"])
    elif bet.get("scratched"):
        return 0.0
    return float(bet.get("stake") if bet.get("stake") is not None else 10.0)


def _summarize_bet_list(bets: List[Tuple[float, float, float, bool]]) -> Dict[str, Any]:
    """
    bets: list of (stake, return_amt, net_profit, won)
    Computes POT%, SE(POT%), 95% CI, median return, and trimmed POT dropping Top 1 / Top 3 wins.
    """
    n = len(bets)
    if n == 0:
        return {
            "bets": 0, "wins": 0, "sr_pct": 0.0, "staked": 0.0, "ret": 0.0, "net": 0.0,
            "pot_pct": 0.0, "se_pot_pct": 0.0, "ci_lo": 0.0, "ci_hi": 0.0,
            "med_ret_all": 0.0, "med_ret_win": 0.0, "pot_drop1": 0.0, "pot_drop3": 0.0,
        }
    staked = sum(b[0] for b in bets)
    ret = sum(b[1] for b in bets)
    net = sum(b[2] for b in bets)
    wins = sum(1 for b in bets if b[3])
    pot = (net / staked * 100.0) if staked > 0 else 0.0

    # Exact sample SE of POT% = sqrt(n * s^2(net_i)) / total_staked * 100
    nets = [b[2] for b in bets]
    if n > 1 and staked > 0:
        mean_n = net / n
        var_n = sum((x - mean_n) ** 2 for x in nets) / (n - 1)
        se_pot = (math.sqrt(n * var_n) / staked) * 100.0
    else:
        se_pot = 0.0

    rets_all = sorted(b[1] for b in bets)
    rets_win = sorted(b[1] for b in bets if b[3])
    med_all = statistics.median(rets_all)
    med_win = statistics.median(rets_win) if rets_win else 0.0

    # Trimmed POT dropping top 1 and top 3 winning tickets by net profit
    by_net_desc = sorted(bets, key=lambda b: b[2], reverse=True)
    def _trimmed_pot(drop_k: int) -> float:
        rem = []
        dropped = 0
        for b in by_net_desc:
            if b[3] and dropped < drop_k:
                dropped += 1
                continue
            rem.append(b)
        st_r = sum(x[0] for x in rem)
        nt_r = sum(x[2] for x in rem)
        return (nt_r / st_r * 100.0) if st_r > 0 else 0.0

    return {
        "bets": n,
        "wins": wins,
        "sr_pct": wins / n * 100.0,
        "staked": staked,
        "ret": ret,
        "net": net,
        "pot_pct": pot,
        "se_pot_pct": se_pot,
        "ci_lo": pot - 1.96 * se_pot,
        "ci_hi": pot + 1.96 * se_pot,
        "med_ret_all": med_all,
        "med_ret_win": med_win,
        "pot_drop1": _trimmed_pot(1),
        "pot_drop3": _trimmed_pot(3),
    }


def _load_readonly_data(
    snapshot_json: Optional[str],
    start_date: str,
    end_date: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Strictly READ-ONLY data loader (never invokes set_doc/delete_doc/batch)."""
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


def _extract_runner_sp(race: Dict[str, Any], sr: Dict[str, Any]) -> Optional[float]:
    rn = int(sr.get("runner_number") or 0)
    sp_map = race.get("final_sp_by_runner") or {}
    val = sp_map.get(str(rn))
    if val is None:
        val = sp_map.get(rn)
    if val is None:
        val = sr.get("starting_price") or sr.get("sp")
    try:
        f = float(val) if val is not None else 0.0
        return f if f > 1.0 else None
    except (TypeError, ValueError):
        return None


def _extract_runner_top_fluc(sr: Dict[str, Any]) -> Optional[float]:
    val = sr.get("top_fluc")
    try:
        f = float(val) if val is not None else 0.0
        if f > 1.0:
            return f
    except (TypeError, ValueError):
        pass
    return None


def _bucket_label(odds: float, buckets: Sequence[Tuple[str, float, float]]) -> str:
    for lbl, lo, hi in buckets:
        if lo <= odds < hi:
            return lbl
    return buckets[-1][0]


# ---------------------------------------------------------------------------
# Main Audit Pipeline (Stages 1 - 4)
# ---------------------------------------------------------------------------

def run_research_audit(
    start_date: str = "2026-11-25",
    end_date: str = "2026-12-20",
    snapshot_json: Optional[str] = None,
) -> None:
    t0 = time.monotonic()
    meetings, races, settlements = _load_readonly_data(snapshot_json, start_date, end_date)
    v10_cfg = load_factor_weights_v1()
    factor_defs = list(v10_cfg.get("factors") or [])
    factor_keys = [str(f["key"]) for f in factor_defs]
    factor_labels = {str(f["key"]): str(f["label"]) for f in factor_defs}
    factor_w_v10 = {str(f["key"]): float(f["weight"]) for f in factor_defs}
    P = len(factor_keys)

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
    quaddie_settlements = [s for s in settlements if s.get("kind") == "quaddie"]
    other_settlements = [s for s in settlements if s.get("kind") not in ("race", "quaddie")]

    print("=" * 108)
    print(f"TURFEDGE AU — STRICTLY READ-ONLY v1.2 RESEARCH AUDIT ({start_date} -> {end_date})")
    print(f"Source: {'LOCAL SNAPSHOT ' + snapshot_json if snapshot_json else 'LIVE FIRESTORE (READ-ONLY)'} | Weights frozen: factor_weights_v1.json ({P} factors)")
    print("=" * 108)

    # =========================================================================
    # SECTION 1: SAMPLE RECONCILIATION
    # =========================================================================
    r_status_counts = Counter(str(r.get("status") or "UNKNOWN") for r in races)
    v10_era_races = [s for s in race_settlements if str(s.get("date") or "") < "2026-12-06"]
    v11_era_races = [s for s in race_settlements if str(s.get("date") or "") >= "2026-12-06"]
    v10_era_q = [s for s in quaddie_settlements if str(s.get("date") or "") < "2026-12-06"]
    v11_era_q = [s for s in quaddie_settlements if str(s.get("date") or "") >= "2026-12-06"]

    # Reconcile v1.0 Global win bets / skips / voids
    win_bet_cnt = 0
    win_wins_cnt = 0
    win_void_scr = 0
    win_skip_odds = 0
    win_missing = 0
    v11_win_bet_cnt = 0
    v11_win_void_scr = 0
    v11_win_skip_odds = 0
    v11_rank_flips = 0
    for s in race_settlements:
        is_v11 = str(s.get("date") or "") >= "2026-12-06"
        src = (s.get("shadow_v1_0") or {}) if is_v11 else s
        w = src.get("win_all")
        if isinstance(w, dict):
            if w.get("void") or w.get("scratched"):
                win_void_scr += 1
            elif _eff_stake(w) > 0:
                win_bet_cnt += 1
                if w.get("won"):
                    win_wins_cnt += 1
            else:
                win_missing += 1
        else:
            if src.get("win_skipped_reason") or s.get("win_skipped_reason"):
                win_skip_odds += 1
            else:
                win_missing += 1

        if is_v11:
            sh = s.get("shadow_v1_0") or {}
            if sh.get("rank_changed"):
                v11_rank_flips += 1
            w11 = s.get("win_all")
            if isinstance(w11, dict):
                if w11.get("void") or w11.get("scratched"):
                    v11_win_void_scr += 1
                elif _eff_stake(w11) > 0:
                    v11_win_bet_cnt += 1
            elif s.get("win_skipped_reason"):
                v11_win_skip_odds += 1

    print("\n### 1. SAMPLE RECONCILIATION")
    print(f"Meetings in range           : {len(meetings)}")
    print(f"Race docs in range          : {len(races)} -> {dict(r_status_counts)}")
    print(f"Settlement docs (Tab 2 '899'): {len(settlements)} = {len(race_settlements)} race settlements + {len(quaddie_settlements)} quaddie settlements + {len(other_settlements)} other")
    print(f"  v1.0 era (< 2026-12-06)   : {len(v10_era_races)} settled races + {len(v10_era_q)} quaddies")
    print(f"  v1.1 era (>= 2026-12-06)  : {len(v11_era_races)} settled races + {len(v11_era_q)} quaddies (v1.1 vs shadow_v1_0 #1 flips = {v11_rank_flips})")
    print(f"  v1.1 era Win breakdown    : {len(v11_era_races)} settled = {v11_win_bet_cnt} Win bets + {v11_win_skip_odds} skipped (<$1.50 odds-on) + {v11_win_void_scr} SCR/void (#1 scratched)")
    print(f"  v1.1 non-void cov denom   : {len(v11_era_races) - v11_win_void_scr} races (explains '405' = {len(v11_era_races)} settled minus {v11_win_void_scr} #1-scratched void races)")
    print(f"  v1.0 Global Win breakdown : {len(race_settlements)} settled = {win_bet_cnt} Win bets ({win_wins_cnt}W) + {win_skip_odds} skipped (<$1.50) + {win_void_scr} SCR/void + {win_missing} missing")

    # =========================================================================
    # SECTION 2: STAGE 1 — STRUCTURAL PRUNING (v1.0 GLOBAL BET TYPE x STATE)
    # =========================================================================
    print("\n### 2. STAGE 1 — STRUCTURAL PRUNING (v1.0 Global Bet Type x State Matrix)")
    bet_types = ("win_all", "win_overlay", "srm_2leg", "srm_3leg", "srm_4leg", "exacta", "trifecta", "first4", "quaddie")
    bt_labels = {
        "win_all": "Win (All)",
        "win_overlay": "Win (Overlays)",
        "srm_2leg": "2-Leg SRM",
        "srm_3leg": "3-Leg SRM",
        "srm_4leg": "4-Leg SRM",
        "exacta": "Exacta",
        "trifecta": "Trifecta",
        "first4": "First 4",
        "quaddie": "Quaddie",
    }
    # bets_grid[bt][state] -> list of (stake, ret, net, won)
    bets_grid: Dict[str, Dict[str, List[Tuple[float, float, float, bool]]]] = {
        bt: defaultdict(list) for bt in bet_types
    }

    def _record_bet(bt: str, st: str, b: Optional[Dict[str, Any]], exotic: bool = False) -> None:
        if not isinstance(b, dict):
            return
        stake = _eff_stake(b, exotic=exotic)
        if stake <= 0.0:
            return
        ret = float(b.get("return") or 0.0)
        net = float(b.get("profit") or 0.0)
        won = bool(b.get("won"))
        bets_grid[bt][st].append((stake, ret, net, won))
        bets_grid[bt]["ALL"].append((stake, ret, net, won))

    for s in race_settlements:
        d = str(s.get("date") or "")[:10]
        slug = str(s.get("meeting_slug") or "")
        st = str(s.get("state") or meeting_state_map.get((d, slug)) or "UNK").upper()
        src = (s.get("shadow_v1_0") or {}) if d >= "2026-12-06" else s
        if not isinstance(src, dict):
            continue
        _record_bet("win_all", st, src.get("win_all"), exotic=False)
        _record_bet("win_overlay", st, src.get("win_overlay"), exotic=False)
        _record_bet("exacta", st, src.get("exacta"), exotic=True)
        _record_bet("trifecta", st, src.get("trifecta"), exotic=True)
        _record_bet("first4", st, src.get("first4"), exotic=True)
        for item in (src.get("srm") or []):
            if isinstance(item, dict):
                cat = str(item.get("category") or "")
                if cat in ("srm_2leg", "srm_3leg", "srm_4leg"):
                    _record_bet(cat, st, item, exotic=False)

    for s in quaddie_settlements:
        d = str(s.get("date") or "")[:10]
        slug = str(s.get("meeting_slug") or "")
        st = str(s.get("state") or meeting_state_map.get((d, slug)) or "UNK").upper()
        q = ((s.get("shadow_v1_0") or {}).get("quaddie")) if d >= "2026-12-06" else s.get("quaddie")
        _record_bet("quaddie", st, q, exotic=True)

    print("\n--- 2A. Overall v1.0 Global Summary by Bet Type ---")
    hdr = f"{'Bet Type':<15} | {'Bets':>4} | {'Wins':>4} | {'SR%':>5} | {'Staked':>8} | {'Net P/L':>9} | {'POT%':>7} | {'SE%':>6} | {'95% CI':>17} | {'MedW':>6} | {'POT(-1)':>8} | {'POT(-3)':>8}"
    print(hdr)
    print("-" * len(hdr))
    for bt in bet_types:
        st_m = _summarize_bet_list(bets_grid[bt]["ALL"])
        ci_str = f"[{st_m['ci_lo']:+5.1f}%,{st_m['ci_hi']:+5.1f}%]"
        print(
            f"{bt_labels[bt]:<15} | {st_m['bets']:>4} | {st_m['wins']:>4} | {st_m['sr_pct']:>4.1f}% | "
            f"${st_m['staked']:>7.1f} | ${st_m['net']:>+8.2f} | {st_m['pot_pct']:>+6.2f}% | "
            f"{st_m['se_pot_pct']:>5.1f}% | {ci_str:>17} | ${st_m['med_ret_win']:>5.1f} | "
            f"{st_m['pot_drop1']:>+7.2f}% | {st_m['pot_drop3']:>+7.2f}%"
        )

    print("\n--- 2B. v1.0 Global Bet Type x State Matrix (All 8 States) ---")
    win_wins_by_state = {st: _summarize_bet_list(bets_grid["win_all"][st])["wins"] for st in ALL_STATES}
    print("State power check (Win All wins; <100W flagged UNDERPOWERED for P/L pruning):")
    print("  " + " | ".join(f"{st}: {win_wins_by_state[st]}W{' [UNDERPOWERED]' if win_wins_by_state[st] < 100 else ''}" for st in ALL_STATES))

    for bt in bet_types:
        print(f"\n[{bt_labels[bt]}]")
        shdr = f"  {'State':<5} | {'Bets':>4} | {'Wins':>4} | {'SR%':>5} | {'Staked':>8} | {'Net P/L':>9} | {'POT%':>7} | {'SE%':>6} | {'95% CI':>17} | {'MedW':>6} | {'POT(-1)':>8} | {'POT(-3)':>8} | Power"
        print(shdr)
        for st in ALL_STATES:
            m = _summarize_bet_list(bets_grid[bt][st])
            if m["bets"] == 0:
                print(f"  {st:<5} |    0 |    0 |  0.0% |     $0.0 |    +$0.00 |  +0.00% |   0.0% |     [+0.0%,+0.0%] |   $0.0 |   +0.00% |   +0.00% | NO_BETS")
                continue
            ci_str = f"[{m['ci_lo']:+5.1f}%,{m['ci_hi']:+5.1f}%]"
            pwr = "UNDERPOWERED(<100W)" if m["wins"] < 100 else "OK"
            print(
                f"  {st:<5} | {m['bets']:>4} | {m['wins']:>4} | {m['sr_pct']:>4.1f}% | "
                f"${m['staked']:>7.1f} | ${m['net']:>+8.2f} | {m['pot_pct']:>+6.2f}% | "
                f"{m['se_pot_pct']:>5.1f}% | {ci_str:>17} | ${m['med_ret_win']:>5.1f} | "
                f"{m['pot_drop1']:>+7.2f}% | {m['pot_drop3']:>+7.2f}% | {pwr}"
            )

    # =========================================================================
    # BUILD FULL-FIELD RUNNER DATASET (ALL SETTLED NON-ABANDONED RACES)
    # =========================================================================
    # Each race record holds active non-scratched runners with exact v1.0 factor scores,
    # v1.0 composite score, v1.0 rated_price, live_win, closing SP, top_fluc, and winner weight y_i.
    full_races: List[Dict[str, Any]] = []
    state_runner_cov: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    state_race_cnt: Counter = Counter()
    locked_audit_races = 0
    drift_check_diffs: List[float] = []

    for s in sorted(race_settlements, key=lambda x: (str(x.get("date") or ""), str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0))):
        rid = str(s.get("race_id") or s.get("settlement_id") or s.get("_doc_id") or "")
        race = race_by_id.get(rid)
        if not race or str(race.get("status") or "").upper() == "ABANDONED":
            continue
        d = str(race.get("date") or s.get("date") or "")[:10]
        slug = str(race.get("meeting_slug") or s.get("meeting_slug") or "")
        st = str(race.get("state") or s.get("state") or meeting_state_map.get((d, slug)) or "UNK").upper()
        rnum = int(race.get("race_number") or s.get("race_number") or 0)

        results = race.get("results") or []
        win_nums = {int(x["runner_number"]) for x in results if int(x.get("position") or 0) == 1 and x.get("runner_number") is not None}
        if not win_nums:
            t4 = s.get("top4_order") or []
            if t4:
                win_nums = {int(t4[0])}
        if not win_nums:
            continue

        scr_set = {int(x) for x in (race.get("scratched_numbers") or []) if x is not None}
        raw_runners = race.get("scored_runners") or []
        active_raw = [
            sr for sr in raw_runners
            if isinstance(sr, dict) and not sr.get("is_scratched") and int(sr.get("runner_number") or 0) not in scr_set
        ]
        if len(active_raw) < 2:
            continue

        # Check whether locked_audit_23pt exists
        has_locked = all(bool(sr.get("locked_audit_23pt")) for sr in active_raw)
        if has_locked:
            locked_audit_races += 1

        # Compute exact v1.0 composite & v1.0 rated_price for every runner cleanly
        v10_runners_in = []
        for sr in active_raw:
            c = copy.deepcopy(sr)
            if has_locked:
                c["audit_23pt"] = copy.deepcopy(c["locked_audit_23pt"])
            v10_runners_in.append(c)
        if d >= "2026-12-06":
            v10_scored = rescore_runners_with_weights(v10_runners_in, v10_cfg)
            v10_race_tmp = {**race, "scored_runners": v10_scored, "model_version": "v1.0"}
            v10_priced = price_and_generate_bets(v10_race_tmp, weights_cfg=v10_cfg)
            v10_by_rn = {int(x.get("runner_number") or 0): x for x in (v10_priced.get("scored_runners") or v10_scored)}
        else:
            v10_by_rn = {int(x.get("runner_number") or 0): x for x in active_raw}

        # Filter to runners with valid live_win > 1.0
        runners_clean = []
        for sr in active_raw:
            rn = int(sr.get("runner_number") or 0)
            lv = float(sr.get("live_win") or 0.0)
            if lv <= 1.0:
                continue
            v10_sr = v10_by_rn.get(rn, sr)
            aud_list = (sr.get("locked_audit_23pt") if has_locked else sr.get("audit_23pt")) or []
            aud_map = {str(a.get("key")): a for a in aud_list if isinstance(a, dict) and a.get("key")}

            f_scores = {}
            f_pop = {}
            wp_sum = 0.0
            for fk in factor_keys:
                it = aud_map.get(fk) or {}
                sc = float(it.get("score", NEUTRAL_SCORE))
                pop = bool(it.get("populated", it.get("has_data", abs(sc - NEUTRAL_SCORE) > 1e-6)))
                f_scores[fk] = sc
                f_pop[fk] = pop
                wp_sum += (sc / 10.0) * factor_w_v10[fk]

            stored_v10_comp = float(v10_sr.get("composite_score") or wp_sum)
            drift_check_diffs.append(abs(stored_v10_comp - wp_sum))
            rated_p = float(v10_sr.get("rated_price") or sr.get("rated_price") or 0.0)
            sp_val = _extract_runner_sp(race, sr)
            tf_val = _extract_runner_top_fluc(sr)
            # Composite score excluding market_fluc (#25)
            w_ex_fluc = 100.0 - factor_w_v10["market_fluc"]
            comp_ex_fluc = sum((f_scores[fk] / 10.0) * factor_w_v10[fk] for fk in factor_keys if fk != "market_fluc") / w_ex_fluc * 100.0

            runners_clean.append({
                "rn": rn,
                "name": str(sr.get("name") or ""),
                "is_winner": rn in win_nums,
                "live_win": lv,
                "sp": sp_val,
                "top_fluc": tf_val,
                "rated_price": rated_p if rated_p > 1.0 else None,
                "v10_comp": stored_v10_comp,
                "v10_comp_from_audit": wp_sum,
                "v10_comp_ex_fluc": comp_ex_fluc,
                "v10_rank": int(v10_sr.get("rank") or 99),
                "f_scores": f_scores,
                "f_pop": f_pop,
            })

        n_win_present = sum(1 for x in runners_clean if x["is_winner"])
        if len(runners_clean) < 2 or n_win_present == 0:
            continue

        # Compute no-vig probabilities within race
        inv_lv = [1.0 / x["live_win"] for x in runners_clean]
        s_lv = sum(inv_lv)
        has_all_sp = all(x["sp"] is not None and x["sp"] > 1.0 for x in runners_clean)
        s_sp = sum(1.0 / x["sp"] for x in runners_clean) if has_all_sp else 0.0
        has_all_rated = all(x["rated_price"] is not None and x["rated_price"] > 1.0 for x in runners_clean)
        s_rt = sum(1.0 / x["rated_price"] for x in runners_clean) if has_all_rated else 0.0

        # Re-rank v1.0 strictly by v10_comp descending
        runners_clean.sort(key=lambda x: x["v10_comp"], reverse=True)
        for idx, x in enumerate(runners_clean, start=1):
            x["v10_rank_calc"] = idx
            x["y"] = (1.0 / n_win_present) if x["is_winner"] else 0.0
            x["p_mkt"] = (1.0 / x["live_win"]) / s_lv
            x["no_vig_live"] = 1.0 / x["p_mkt"]
            if has_all_sp:
                x["p_sp"] = (1.0 / x["sp"]) / s_sp
                x["no_vig_sp"] = 1.0 / x["p_sp"]
            else:
                x["p_sp"] = None
                x["no_vig_sp"] = None
            x["p_rated"] = ((1.0 / x["rated_price"]) / s_rt) if has_all_rated else None

            # Update per-state runner data availability
            state_runner_cov[st]["runners"] += 1
            state_runner_cov["ALL"]["runners"] += 1
            for fk in ("days_since_run", "recent_trials", "stewards_comments", "youtube_transcripts", "turf_press_intel"):
                if x["f_pop"][fk]:
                    state_runner_cov[st][fk] += 1
                    state_runner_cov["ALL"][fk] += 1
            state_runner_cov[st]["live_win"] += 1
            state_runner_cov["ALL"]["live_win"] += 1
            if x["sp"] is not None:
                state_runner_cov[st]["sp"] += 1
                state_runner_cov["ALL"]["sp"] += 1
            if x["top_fluc"] is not None:
                state_runner_cov[st]["top_fluc"] += 1
                state_runner_cov["ALL"]["top_fluc"] += 1

        state_race_cnt[st] += 1
        state_race_cnt["ALL"] += 1
        full_races.append({
            "rid": rid,
            "date": d,
            "slug": slug,
            "state": st,
            "race_number": rnum,
            "is_train": d <= TRAIN_END_DATE,
            "has_all_sp": has_all_sp,
            "has_all_rated": has_all_rated,
            "overround_live": s_lv,
            "overround_sp": s_sp if has_all_sp else None,
            "runners": runners_clean,
            "settlement": s,
        })

    print("\n--- 2C. Data-Availability Profile by State (Full-Field Active Runners) ---")
    dhdr = f"{'State':<5} | {'Races':>5} | {'Runners':>7} | {'#10 Days':>8} | {'#8 Trial':>8} | {'#21 Stew':>8} | {'#23 YT/P':>8} | {'#24 News':>8} | {'live_win':>8} | {'close SP':>8} | {'top_fluc':>8}"
    print(dhdr)
    print("-" * len(dhdr))
    for st in (*ALL_STATES, "ALL"):
        n_r = state_runner_cov[st]["runners"]
        if n_r == 0:
            continue
        def _pct(k: str) -> str:
            return f"{state_runner_cov[st][k] / n_r * 100.0:6.1f}%"
        print(
            f"{st:<5} | {state_race_cnt[st]:>5} | {n_r:>7} | {_pct('days_since_run'):>8} | {_pct('recent_trials'):>8} | "
            f"{_pct('stewards_comments'):>8} | {_pct('youtube_transcripts'):>8} | {_pct('turf_press_intel'):>8} | "
            f"{_pct('live_win'):>8} | {_pct('sp'):>8} | {_pct('top_fluc'):>8}"
        )

    # =========================================================================
    # SECTION 3: STAGE 2 — CALIBRATION, CLV & BENTER-STYLE MARKET LIFT
    # =========================================================================
    print("\n### 3. STAGE 2 — CALIBRATION, CLV & BENTER-STYLE MARKET LIFT (FULL FIELDS)")
    n_tot_races = len(full_races)
    n_tot_runners = sum(len(r["runners"]) for r in full_races)
    sp_races = [r for r in full_races if r["has_all_sp"]]
    n_sp_runners = sum(len(r["runners"]) for r in sp_races)
    train_races = [r for r in full_races if r["is_train"]]
    val_races = [r for r in full_races if not r["is_train"]]
    mean_drift = sum(drift_check_diffs) / max(1, len(drift_check_diffs))
    max_drift = max(drift_check_diffs) if drift_check_diffs else 0.0
    print(f"Active full-field sample    : {n_tot_races} races / {n_tot_runners} runners (Train 11-25..12-12: {len(train_races)}R/{sum(len(r['runners']) for r in train_races)} runners | Holdout 12-13..12-20: {len(val_races)}R/{sum(len(r['runners']) for r in val_races)} runners)")
    print(f"Closing SP complete subset  : {len(sp_races)} races / {n_sp_runners} runners (mean live overround={sum(r['overround_live'] for r in full_races)/n_tot_races:.3f}, mean SP overround={sum(r['overround_sp'] for r in sp_races)/max(1,len(sp_races)):.3f})")
    print(f"Audit-vs-composite parity   : locked_audit_races={locked_audit_races}/{n_tot_races} | mean |comp - sum(w*s)|={mean_drift:.3f}, max={max_drift:.3f}")

    # Helper to build clogit datasets
    def _build_xy(race_list: List[Dict[str, Any]], feat_fn) -> List[Tuple[List[List[float]], List[float]]]:
        out = []
        for r in race_list:
            X_r = [feat_fn(x, r) for x in r["runners"]]
            y_r = [x["y"] for x in r["runners"]]
            out.append((X_r, y_r))
        return out

    # Standardize v10_comp within each race (z-score or centered / 10) for numerical stability
    # Note: in conditional logit, subtracting race mean does not change likelihood; scaling by 1/10 keeps beta O(1).
    xy_mkt_all = _build_xy(full_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))])
    xy_comp_all = _build_xy(full_races, lambda x, r: [(x["v10_comp"] - 50.0) / 10.0])
    xy_benter_all = _build_xy(full_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), (x["v10_comp"] - 50.0) / 10.0])
    xy_benter_exfluc_all = _build_xy(full_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), (x["v10_comp_ex_fluc"] - 50.0) / 10.0])

    fit_mkt_all = fit_clogit_newton(xy_mkt_all, 1)
    fit_comp_all = fit_clogit_newton(xy_comp_all, 1)
    fit_benter_all = fit_clogit_newton(xy_benter_all, 2)
    fit_benter_exfluc_all = fit_clogit_newton(xy_benter_exfluc_all, 2)

    lr_benter = 2.0 * (fit_mkt_all["nll"] - fit_benter_all["nll"])
    p_lr_benter = _chi2_1df_p(lr_benter)
    lr_exfluc = 2.0 * (fit_mkt_all["nll"] - fit_benter_exfluc_all["nll"])
    p_lr_exfluc = _chi2_1df_p(lr_exfluc)

    # Also fit on SP subset against closing SP
    xy_sp_sub = _build_xy(sp_races, lambda x, r: [math.log(max(x["p_sp"], 1e-12))])
    xy_sp_benter = _build_xy(sp_races, lambda x, r: [math.log(max(x["p_sp"], 1e-12)), (x["v10_comp"] - 50.0) / 10.0])
    xy_sp_exfluc = _build_xy(sp_races, lambda x, r: [math.log(max(x["p_sp"], 1e-12)), (x["v10_comp_ex_fluc"] - 50.0) / 10.0])
    fit_sp_only = fit_clogit_newton(xy_sp_sub, 1)
    fit_sp_benter = fit_clogit_newton(xy_sp_benter, 2)
    fit_sp_exfluc = fit_clogit_newton(xy_sp_exfluc, 2)
    lr_sp_benter = 2.0 * (fit_sp_only["nll"] - fit_sp_benter["nll"])
    lr_sp_exfluc = 2.0 * (fit_sp_only["nll"] - fit_sp_exfluc["nll"])

    # Compute probabilities for each baseline across full_races
    unif_pairs = [([1.0 / len(r["runners"])] * len(r["runners"]), [x["y"] for x in r["runners"]]) for r in full_races]
    mkt_raw_pairs = [([x["p_mkt"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in full_races]
    rated_pairs = [([x["p_rated"] if x["p_rated"] is not None else x["p_mkt"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in full_races]
    # Pure v1.0 softmax (temperature 0.95 as in pricing.py)
    pure_sm_pairs = []
    eq_blend_pairs = []
    for r in full_races:
        scores = [x["v10_comp"] for x in r["runners"]]
        ms = sum(scores) / len(scores)
        sd = math.sqrt(sum((sc - ms) ** 2 for sc in scores) / len(scores))
        scale = max(sd, 4.0) * 0.95
        p_sm = _softmax_stable([(sc - ms) / scale for sc in scores])
        p_mk = [x["p_mkt"] for x in r["runners"]]
        p_eq = _softmax_stable([0.5 * math.log(max(a, 1e-12)) + 0.5 * math.log(max(b, 1e-12)) for a, b in zip(p_mk, p_sm)])
        ys = [x["y"] for x in r["runners"]]
        pure_sm_pairs.append((p_sm, ys))
        eq_blend_pairs.append((p_eq, ys))

    mkt_cal_pairs = predict_clogit_probs(xy_mkt_all, fit_mkt_all["beta"])
    comp_cal_pairs = predict_clogit_probs(xy_comp_all, fit_comp_all["beta"])
    benter_pairs = predict_clogit_probs(xy_benter_all, fit_benter_all["beta"])
    benter_exfluc_pairs = predict_clogit_probs(xy_benter_exfluc_all, fit_benter_exfluc_all["beta"])

    # Strict OOS Benter check (train 11-25..12-12 -> val 12-13..12-20)
    xy_mkt_tr = _build_xy(train_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))])
    xy_mkt_va = _build_xy(val_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))])
    xy_ben_tr = _build_xy(train_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), (x["v10_comp"] - 50.0) / 10.0])
    xy_ben_va = _build_xy(val_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), (x["v10_comp"] - 50.0) / 10.0])
    xy_exf_tr = _build_xy(train_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), (x["v10_comp_ex_fluc"] - 50.0) / 10.0])
    xy_exf_va = _build_xy(val_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), (x["v10_comp_ex_fluc"] - 50.0) / 10.0])
    f_mkt_tr = fit_clogit_newton(xy_mkt_tr, 1)
    f_ben_tr = fit_clogit_newton(xy_ben_tr, 2)
    f_exf_tr = fit_clogit_newton(xy_exf_tr, 2)

    print("\n--- 3A. Full-Field Log Loss, Brier Score & Benter Market-Lift Tests (All 799 Races) ---")
    mhdr = f"{'Model / Baseline':<44} | {'Race LL':>8} | {'Run BCE':>8} | {'RunBrier':>8} | {'Top1%':>6} | Notes"
    print(mhdr)
    print("-" * len(mhdr))
    rows_3a = [
        ("Uniform (1 / field_size)", evaluate_probs_metrics(unif_pairs), "Zero-info baseline"),
        ("Pure v1.0 Softmax (temp=0.95, 0% mkt)", evaluate_probs_metrics(pure_sm_pairs), "Raw 25-factor softmax"),
        ("Pure v1.0 Composite (calibrated clogit)", evaluate_probs_metrics(comp_cal_pairs), f"b={fit_comp_all['beta'][0]:+.3f} (z={fit_comp_all['z'][0]:+.2f})"),
        ("TurfEdge v1.0 rated_price (current 72/28)", evaluate_probs_metrics(rated_pairs), "Current production pricing"),
        ("Equal 50/50 Log-Pool (mkt + v1.0 softmax)", evaluate_probs_metrics(eq_blend_pairs), "Unweighted geometric blend"),
        ("Raw No-Vig live_win Market", evaluate_probs_metrics(mkt_raw_pairs), "a=1.000 fixed"),
        ("Calibrated live_win Market (a*log p_mkt)", evaluate_probs_metrics(mkt_cal_pairs), f"a={fit_mkt_all['beta'][0]:.3f} +/- {fit_mkt_all['se'][0]:.3f}"),
        ("Benter: a*log(p_mkt) + b*v10_comp", evaluate_probs_metrics(benter_pairs), f"a={fit_benter_all['beta'][0]:.3f}, b={fit_benter_all['beta'][1]:+.3f} (z={fit_benter_all['z'][1]:+.2f}, LR={lr_benter:.2f}, p={p_lr_benter:.4f})"),
        ("Benter (24 non-fluc): a*log(p_mkt)+b*exFluc", evaluate_probs_metrics(benter_exfluc_pairs), f"a={fit_benter_exfluc_all['beta'][0]:.3f}, b={fit_benter_exfluc_all['beta'][1]:+.3f} (z={fit_benter_exfluc_all['z'][1]:+.2f}, LR={lr_exfluc:.2f}, p={p_lr_exfluc:.4f})"),
    ]
    for name, met, note in rows_3a:
        print(f"{name:<44} | {met['race_ll']:>8.4f} | {met['runner_bce']:>8.4f} | {met['runner_brier']:>8.5f} | {met['top1_acc']:>5.1f}% | {note}")

    # Closing SP subset comparison
    sp_raw_pairs = [([x["p_sp"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in sp_races]
    lv_sub_pairs = [([x["p_mkt"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in sp_races]
    rt_sub_pairs = [([x["p_rated"] if x["p_rated"] is not None else x["p_mkt"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in sp_races]
    sp_ben_pairs = predict_clogit_probs(xy_sp_benter, fit_sp_benter["beta"])
    print(f"\n--- 3B. Closing SP Subset Comparison ({len(sp_races)} races / {n_sp_runners} runners) ---")
    for name, met, note in [
        ("Raw No-Vig live_win (SP subset)", evaluate_probs_metrics(lv_sub_pairs), "Pre-jump live_win"),
        ("Raw No-Vig Closing SP (SP subset)", evaluate_probs_metrics(sp_raw_pairs), "Official closing SP"),
        ("TurfEdge v1.0 rated_price (SP subset)", evaluate_probs_metrics(rt_sub_pairs), "Current 72/28 blend"),
        ("Benter vs Closing SP (+ v10_comp)", evaluate_probs_metrics(sp_ben_pairs), f"a={fit_sp_benter['beta'][0]:.3f}, b={fit_sp_benter['beta'][1]:+.3f} (z={fit_sp_benter['z'][1]:+.2f}, LR={lr_sp_benter:.2f}, p={_chi2_1df_p(lr_sp_benter):.4f})"),
        ("Benter vs Closing SP (+ 24 non-fluc)", evaluate_probs_metrics(predict_clogit_probs(xy_sp_exfluc, fit_sp_exfluc["beta"])), f"a={fit_sp_exfluc['beta'][0]:.3f}, b={fit_sp_exfluc['beta'][1]:+.3f} (z={fit_sp_exfluc['z'][1]:+.2f}, LR={lr_sp_exfluc:.2f}, p={_chi2_1df_p(lr_sp_exfluc):.4f})"),
    ]:
        print(f"{name:<44} | {met['race_ll']:>8.4f} | {met['runner_bce']:>8.4f} | {met['runner_brier']:>8.5f} | {met['top1_acc']:>5.1f}% | {note}")

    print(f"\n--- 3C. Strict Out-of-Sample Benter Lift (Train 11-25..12-12 -> Holdout 12-13..12-20, {len(val_races)} races) ---")
    val_mkt_raw = evaluate_probs_metrics([([x["p_mkt"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in val_races])
    val_rated = evaluate_probs_metrics([([x["p_rated"] if x["p_rated"] is not None else x["p_mkt"] for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in val_races])
    val_mkt_cal = evaluate_probs_metrics(predict_clogit_probs(xy_mkt_va, f_mkt_tr["beta"]))
    val_ben = evaluate_probs_metrics(predict_clogit_probs(xy_ben_va, f_ben_tr["beta"]))
    val_exf = evaluate_probs_metrics(predict_clogit_probs(xy_exf_va, f_exf_tr["beta"]))
    for name, met, note in [
        ("OOS Raw No-Vig live_win", val_mkt_raw, "Baseline"),
        ("OOS Calibrated live_win", val_mkt_cal, f"train a={f_mkt_tr['beta'][0]:.3f}"),
        ("OOS TurfEdge v1.0 rated_price (72/28)", val_rated, f"dLL vs mkt={val_rated['race_ll']-val_mkt_raw['race_ll']:+.4f}"),
        ("OOS Benter (a*log p_mkt + b*v10_comp)", val_ben, f"train a={f_ben_tr['beta'][0]:.3f}, b={f_ben_tr['beta'][1]:+.3f} | dLL vs mkt_cal={val_ben['race_ll']-val_mkt_cal['race_ll']:+.4f}"),
        ("OOS Benter (24 non-fluc factors)", val_exf, f"train a={f_exf_tr['beta'][0]:.3f}, b={f_exf_tr['beta'][1]:+.3f} | dLL vs mkt_cal={val_exf['race_ll']-val_mkt_cal['race_ll']:+.4f}"),
    ]:
        print(f"{name:<44} | {met['race_ll']:>8.4f} | {met['runner_bce']:>8.4f} | {met['runner_brier']:>8.5f} | {met['top1_acc']:>5.1f}% | {note}")

    # Reliability / Calibration Table by live_win Odds Bucket
    print("\n--- 3D. Reliability / Calibration Table by live_win Odds Bucket (All Runners) ---")
    bkt_stats = {lbl: {"n": 0, "y": 0.0, "p_mkt": 0.0, "p_rated": 0.0, "p_benter": 0.0} for lbl, _, _ in ODDS_BUCKETS}
    for r, (p_ben_r, _) in zip(full_races, benter_pairs):
        for x, pb in zip(r["runners"], p_ben_r):
            lbl = _bucket_label(x["live_win"], ODDS_BUCKETS)
            bs = bkt_stats[lbl]
            bs["n"] += 1
            bs["y"] += x["y"]
            bs["p_mkt"] += x["p_mkt"]
            bs["p_rated"] += (x["p_rated"] if x["p_rated"] is not None else x["p_mkt"])
            bs["p_benter"] += pb
    chdr = f"{'Odds Bucket':<14} | {'Runners':>7} | {'Wins':>5} | {'Actual%':>7} | {'MktNV%':>7} | {'v1.0Rt%':>7} | {'Benter%':>7} | {'Rt-Act':>7} | {'Mkt-Act':>7}"
    print(chdr)
    print("-" * len(chdr))
    for lbl, _, _ in ODDS_BUCKETS:
        bs = bkt_stats[lbl]
        n = bs["n"]
        if n == 0:
            continue
        act = bs["y"] / n * 100.0
        pm = bs["p_mkt"] / n * 100.0
        pr = bs["p_rated"] / n * 100.0
        pb = bs["p_benter"] / n * 100.0
        print(f"{lbl:<14} | {n:>7} | {bs['y']:>5.1f} | {act:>6.2f}% | {pm:>6.2f}% | {pr:>6.2f}% | {pb:>6.2f}% | {pr-act:>+6.2f}% | {pm-act:>+6.2f}%")

    # Closing Line Value (CLV) Analysis
    print("\n--- 3E. Closing Line Value (CLV) & Execution Timing Diagnostics (SP Subset) ---")
    clv_groups: Dict[str, List[Dict[str, Any]]] = {"All Active Runners": [], "#1 Picks (Win All >=$1.50)": [], "#1 Value Overlays": []}
    for r in sp_races:
        for x in r["runners"]:
            clv_groups["All Active Runners"].append(x)
            if x["v10_rank_calc"] == 1 and x["live_win"] >= 1.50:
                clv_groups["#1 Picks (Win All >=$1.50)"].append(x)
                if x["rated_price"] and x["live_win"] > x["rated_price"]:
                    clv_groups["#1 Value Overlays"].append(x)

    clvhdr = f"{'Group':<26} | {'N':>5} | {'lv/nvSP':>7} | {'Med':>6} | {'%>nvSP':>7} | {'lv/SP':>6} | {'tf/nvSP(N)':>14} | {'tf/SP':>6} | {'tf%>nvSP':>8} | {'POT@lv':>7} | {'POT@SP':>7} | {'POT@tf':>7}"
    print(clvhdr)
    print("-" * len(clvhdr))
    for gname, items in clv_groups.items():
        if not items:
            continue
        lv_nv = [x["live_win"] / x["no_vig_sp"] for x in items]
        lv_sp = [x["live_win"] / x["sp"] for x in items]
        beat_lv = sum(1 for v in lv_nv if v > 1.0) / len(lv_nv) * 100.0
        tf_items = [x for x in items if x["top_fluc"] is not None]
        tf_nv = [x["top_fluc"] / x["no_vig_sp"] for x in tf_items]
        tf_sp = [x["top_fluc"] / x["sp"] for x in tf_items]
        beat_tf = (sum(1 for v in tf_nv if v > 1.0) / len(tf_nv) * 100.0) if tf_nv else 0.0
        pot_lv = (sum((x["live_win"] * x["y"] - 1.0) for x in items) / len(items)) * 100.0
        pot_sp = (sum((x["sp"] * x["y"] - 1.0) for x in items) / len(items)) * 100.0
        pot_tf = (sum((x["top_fluc"] * x["y"] - 1.0) for x in tf_items) / len(tf_items) * 100.0) if tf_items else 0.0
        tf_str = f"{(sum(tf_nv)/len(tf_nv)):.3f} ({len(tf_items):>4})" if tf_nv else "  N/A (   0)"
        tf_sp_s = f"{(sum(tf_sp)/len(tf_sp)):.3f}" if tf_sp else "  N/A"
        print(
            f"{gname:<26} | {len(items):>5} | {sum(lv_nv)/len(lv_nv):>7.3f} | {statistics.median(lv_nv):>6.3f} | "
            f"{beat_lv:>6.1f}% | {sum(lv_sp)/len(lv_sp):>6.3f} | {tf_str:>14} | {tf_sp_s:>6} | {beat_tf:>7.1f}% | "
            f"{pot_lv:>+6.2f}% | {pot_sp:>+6.2f}% | {pot_tf:>+6.2f}%"
        )

    # =========================================================================
    # SECTION 4: STAGE 3 — REGULARIZED FULL-FIELD FACTOR SIGNAL AUDIT (25 FACTORS)
    # =========================================================================
    print("\n### 4. STAGE 3 — REGULARIZED FULL-FIELD FACTOR SIGNAL AUDIT (25 FACTORS)")
    all_runners_flat = [x for r in full_races for x in r["runners"]]
    N_flat = len(all_runners_flat)

    # Pairwise correlation matrix & VIF across 25 centered factors (score - 5.0)
    cols = [[x["f_scores"][fk] - 5.0 for x in all_runners_flat] for fk in factor_keys]
    means = [sum(c) / N_flat for c in cols]
    stds = [math.sqrt(sum((v - m) ** 2 for v in c) / max(1, N_flat - 1)) for c, m in zip(cols, means)]
    corr = [[0.0] * P for _ in range(P)]
    for i in range(P):
        corr[i][i] = 1.0
        for j in range(i + 1, P):
            if stds[i] > 1e-9 and stds[j] > 1e-9:
                cov_ij = sum((cols[i][n] - means[i]) * (cols[j][n] - means[j]) for n in range(N_flat)) / max(1, N_flat - 1)
                r_ij = cov_ij / (stds[i] * stds[j])
            else:
                r_ij = 0.0
            corr[i][j] = r_ij
            corr[j][i] = r_ij
    corr_inv = _invert_matrix(corr)
    vifs = [corr_inv[k][k] if corr_inv is not None else float("nan") for k in range(P)]

    # Collinear pairs |r| >= 0.20
    high_pairs = []
    for i in range(P):
        for j in range(i + 1, P):
            if abs(corr[i][j]) >= 0.20:
                high_pairs.append((abs(corr[i][j]), corr[i][j], factor_keys[i], factor_keys[j]))
    high_pairs.sort(reverse=True)
    print(f"\n--- 4A. Collinear Factor Pairs (|r| >= 0.20 across {N_flat} runners) ---")
    if high_pairs:
        for _, rv, ka, kb in high_pairs[:20]:
            print(f"  r = {rv:+.3f} | {ka:<26} <-> {kb:<26}")
    else:
        print("  None with |r| >= 0.20")

    # Per-factor univariate, populated-only, and marginal-over-market conditional logit
    print("\n--- 4B. Per-Factor Signal Table (Centered score - 5.0; All Runners, Populated-Only, Marginal Over Market) ---")
    fhdr = (
        f"{'#':>2} {'Factor Key':<26} | {'v1.0W':>5} | {'Pop%':>5} | {'Std':>5} | {'VIF':>5} | "
        f"{'Uni b':>7} {'Uni z':>6} | {'Pop b':>7} {'Pop z':>6} {'PopR':>4} | {'Mkt+ b':>7} {'Mkt+ z':>6} {'dLL':>7}"
    )
    print(fhdr)
    print("-" * len(fhdr))
    uni_stats = {}
    mkt_plus_stats = {}
    for idx, fk in enumerate(factor_keys):
        pop_cnt = sum(1 for x in all_runners_flat if x["f_pop"][fk])
        pop_pct = pop_cnt / N_flat * 100.0

        # 1) Univariate all runners
        xy_u = _build_xy(full_races, lambda x, r, k=fk: [x["f_scores"][k] - 5.0])
        fu = fit_clogit_newton(xy_u, 1)

        # 2) Populated-only: keep races where >= 2 populated runners have variation (or >= 1 populated runner & >= 2 active)
        pop_races_xy = []
        for r in full_races:
            # Evaluate signal strictly on races where at least 2 runners are populated on this factor AND scores vary
            pruns = [x for x in r["runners"] if x["f_pop"][fk]]
            if len(pruns) < 2:
                continue
            vals = [x["f_scores"][fk] for x in pruns]
            if max(vals) - min(vals) < 1e-6:
                continue
            # Only races where winner is among populated runners
            w_sum = sum(x["y"] for x in pruns)
            if w_sum <= 0.0:
                continue
            pop_races_xy.append(([[x["f_scores"][fk] - 5.0] for x in pruns], [x["y"] / w_sum for x in pruns]))
        if len(pop_races_xy) >= 10:
            fp = fit_clogit_newton(pop_races_xy, 1)
            pb, pz = fp["beta"][0], fp["z"][0]
        else:
            pb, pz = 0.0, 0.0

        # 3) Marginal lift over live_win market: a * log(p_mkt) + b * (score_k - 5.0)
        xy_m = _build_xy(full_races, lambda x, r, k=fk: [math.log(max(x["p_mkt"], 1e-12)), x["f_scores"][k] - 5.0])
        fm = fit_clogit_newton(xy_m, 2)
        dll = (fit_mkt_all["nll"] - fm["nll"]) / len(full_races)  # positive = improves race LL
        uni_stats[fk] = (fu["beta"][0], fu["z"][0])
        mkt_plus_stats[fk] = (fm["beta"][1], fm["z"][1], dll)
        print(
            f"{idx+1:>2} {fk:<26} | {factor_w_v10[fk]:>5.1f} | {pop_pct:>4.1f}% | {stds[idx]:>5.2f} | {vifs[idx]:>5.2f} | "
            f"{fu['beta'][0]:>+7.3f} {fu['z'][0]:>+6.2f} | {pb:>+7.3f} {pz:>+6.2f} {len(pop_races_xy):>4} | "
            f"{fm['beta'][1]:>+7.3f} {fm['z'][1]:>+6.2f} {dll:>+7.5f}"
        )

    # Strict Chronological Split: Ridge, LASSO, and Factor-Group Collapsed Models
    print(f"\n--- 4C. Regularized Full-Field Models — Strict Chronological Split (Train 11-25..12-12: {len(train_races)}R -> Holdout 12-13..12-20: {len(val_races)}R) ---")
    # Standardize each factor on TRAIN ONLY (using train std of centered scores, keeping zero-center at 5.0!)
    tr_flat = [x for r in train_races for x in r["runners"]]
    tr_stds = []
    for fk in factor_keys:
        vals = [x["f_scores"][fk] - 5.0 for x in tr_flat]
        s_fk = math.sqrt(sum(v * v for v in vals) / max(1, len(vals)))
        tr_stds.append(s_fk if s_fk > 1e-6 else 1.0)

    def _feat_25_std(x, r):
        return [(x["f_scores"][fk] - 5.0) / tr_stds[k] for k, fk in enumerate(factor_keys)]

    def _feat_mkt_25_std(x, r):
        return [math.log(max(x["p_mkt"], 1e-12))] + _feat_25_std(x, r)

    # Collapsed 6-group features (weighted average of centered factor scores within each group, standardized on train)
    group_names = list(FACTOR_GROUPS.keys())
    tr_group_raw = {g: [] for g in group_names}
    for x in tr_flat:
        for g, fks in FACTOR_GROUPS.items():
            w_tot = sum(factor_w_v10[fk] for fk in fks) or 1.0
            val = sum((x["f_scores"][fk] - 5.0) * factor_w_v10[fk] for fk in fks) / w_tot
            tr_group_raw[g].append(val)
    tr_group_stds = {
        g: max(1e-6, math.sqrt(sum(v * v for v in vals) / max(1, len(vals))))
        for g, vals in tr_group_raw.items()
    }

    def _feat_mkt_groups(x, r):
        out = [math.log(max(x["p_mkt"], 1e-12))]
        for g in group_names:
            fks = FACTOR_GROUPS[g]
            w_tot = sum(factor_w_v10[fk] for fk in fks) or 1.0
            val = sum((x["f_scores"][fk] - 5.0) * factor_w_v10[fk] for fk in fks) / w_tot
            out.append(val / tr_group_stds[g])
        return out

    xy_25_tr = _build_xy(train_races, _feat_25_std)
    xy_25_va = _build_xy(val_races, _feat_25_std)
    xy_m25_tr = _build_xy(train_races, _feat_mkt_25_std)
    xy_m25_va = _build_xy(val_races, _feat_mkt_25_std)
    xy_mgrp_tr = _build_xy(train_races, _feat_mkt_groups)
    xy_mgrp_va = _build_xy(val_races, _feat_mkt_groups)

    # 4-fold chronological CV inside TRAIN ONLY to pick lambda_2 (Ridge) and lambda_1 (LASSO)
    n_tr = len(train_races)
    fold_bounds = [int(round(i * n_tr / 4)) for i in range(5)]

    def _cv_tune_ridge(xy_tr, p_dim: int, unpen: set, grid: List[float]) -> float:
        best_l2, best_ll = grid[0], 1e9
        for lam in grid:
            tot_ll = 0.0
            tot_r = 0
            for f in range(4):
                lo, hi = fold_bounds[f], fold_bounds[f + 1]
                tr_f = xy_tr[:lo] + xy_tr[hi:]
                va_f = xy_tr[lo:hi]
                fit = fit_clogit_newton(tr_f, p_dim, l2=lam, unpenalized_indices=unpen)
                m = evaluate_probs_metrics(predict_clogit_probs(va_f, fit["beta"]))
                tot_ll += m["race_ll"] * len(va_f)
                tot_r += len(va_f)
            avg_ll = tot_ll / max(1, tot_r)
            if avg_ll < best_ll:
                best_ll = avg_ll
                best_l2 = lam
        return best_l2

    def _cv_tune_lasso(xy_tr, p_dim: int, unpen: set, grid: List[float]) -> float:
        best_l1, best_ll = grid[0], 1e9
        for lam in grid:
            tot_ll = 0.0
            tot_r = 0
            for f in range(4):
                lo, hi = fold_bounds[f], fold_bounds[f + 1]
                tr_f = xy_tr[:lo] + xy_tr[hi:]
                va_f = xy_tr[lo:hi]
                fit = fit_clogit_lasso(tr_f, p_dim, l1=lam, unpenalized_indices=unpen)
                m = evaluate_probs_metrics(predict_clogit_probs(va_f, fit["beta"]))
                tot_ll += m["race_ll"] * len(va_f)
                tot_r += len(va_f)
            avg_ll = tot_ll / max(1, tot_r)
            if avg_ll < best_ll:
                best_ll = avg_ll
                best_l1 = lam
        return best_l1

    l2_grid = [5.0, 20.0, 50.0, 150.0, 400.0, 1000.0, 2500.0]
    l1_grid = [2.0, 5.0, 10.0, 20.0, 40.0, 80.0]

    best_l2_pure = _cv_tune_ridge(xy_25_tr, P, set(), l2_grid)
    best_l2_benter = _cv_tune_ridge(xy_m25_tr, P + 1, {0}, l2_grid)
    best_l1_benter = _cv_tune_lasso(xy_m25_tr, P + 1, {0}, l1_grid)
    best_l2_grp = _cv_tune_ridge(xy_mgrp_tr, len(group_names) + 1, {0}, [1.0, 5.0, 20.0, 50.0, 150.0, 500.0])

    fit_ridge_pure = fit_clogit_newton(xy_25_tr, P, l2=best_l2_pure)
    fit_ridge_benter = fit_clogit_newton(xy_m25_tr, P + 1, l2=best_l2_benter, unpenalized_indices={0})
    fit_lasso_benter = fit_clogit_lasso(xy_m25_tr, P + 1, l1=best_l1_benter, unpenalized_indices={0})
    fit_ridge_grp = fit_clogit_newton(xy_mgrp_tr, len(group_names) + 1, l2=best_l2_grp, unpenalized_indices={0})

    # Also fit pure-25 Ridge on FULL dataset (for diagnostic shrunk weights comparison alongside train-only!)
    xy_25_all_std = _build_xy(full_races, _feat_25_std)
    xy_m25_all_std = _build_xy(full_races, _feat_mkt_25_std)
    fit_ridge_pure_full = fit_clogit_newton(xy_25_all_std, P, l2=best_l2_pure)
    fit_ridge_benter_full = fit_clogit_newton(xy_m25_all_std, P + 1, l2=best_l2_benter, unpenalized_indices={0})

    # Out-of-sample evaluation table
    oos_rows = [
        ("Market-Only (raw no-vig live_win)", val_mkt_raw, "a=1.000"),
        ("Market-Only Calibrated (a*log p_mkt)", val_mkt_cal, f"a={f_mkt_tr['beta'][0]:.3f}"),
        ("Frozen v1.0 rated_price (72/28)", val_rated, "Current production"),
        ("Frozen v1.0 Benter (a*mkt + b*v10)", val_ben, f"a={f_ben_tr['beta'][0]:.3f}, b={f_ben_tr['beta'][1]:+.3f}"),
        ("Pure 25-Factor Ridge (no market)", evaluate_probs_metrics(predict_clogit_probs(xy_25_va, fit_ridge_pure["beta"])), f"CV l2={best_l2_pure:g}"),
        ("Benter + 25-Factor Ridge", evaluate_probs_metrics(predict_clogit_probs(xy_m25_va, fit_ridge_benter["beta"])), f"CV l2={best_l2_benter:g}, a={fit_ridge_benter['beta'][0]:.3f}"),
        ("Benter + 25-Factor LASSO", evaluate_probs_metrics(predict_clogit_probs(xy_m25_va, fit_lasso_benter["beta"])), f"CV l1={best_l1_benter:g}, a={fit_lasso_benter['beta'][0]:.3f}, nnz={sum(1 for b in fit_lasso_benter['beta'][1:] if abs(b)>1e-5)}/25"),
        ("Benter + 6-Group Collapsed Ridge", evaluate_probs_metrics(predict_clogit_probs(xy_mgrp_va, fit_ridge_grp["beta"])), f"CV l2={best_l2_grp:g}, a={fit_ridge_grp['beta'][0]:.3f}"),
    ]
    ohdr = f"{'Model (Evaluated OOS on 2026-12-13..20)':<40} | {'OOS LL':>8} | {'dLL/Mkt':>8} | {'RunBrier':>8} | {'Top1%':>6} | Details"
    print(ohdr)
    print("-" * len(ohdr))
    base_oos_ll = val_mkt_cal["race_ll"]
    for name, met, det in oos_rows:
        print(f"{name:<40} | {met['race_ll']:>8.4f} | {met['race_ll']-base_oos_ll:>+8.4f} | {met['runner_brier']:>8.5f} | {met['top1_acc']:>5.1f}% | {det}")

    print("\n--- 4D. Collapsed 6-Group Benter Ridge Coefficients (Train 11-25..12-12) ---")
    print(f"  log(p_mkt) anchor : {fit_ridge_grp['beta'][0]:+.4f} (SE={fit_ridge_grp['se'][0]:.4f}, z={fit_ridge_grp['z'][0]:+.2f})")
    for i, g in enumerate(group_names, start=1):
        print(f"  {g:<22} : {fit_ridge_grp['beta'][i]:+.4f} (SE={fit_ridge_grp['se'][i]:.4f}, z={fit_ridge_grp['z'][i]:+.2f})")

    # Proposed shrunk weights side-by-side with v1.0
    # Raw-scale empirical weights (matching scorer_23pt's linear sum(w_k * score_k / 10)) AND std-scale signal shares
    pure_raw_b = [fit_ridge_pure_full["beta"][k] / tr_stds[k] for k in range(P)]
    pos_pure = [max(0.0, b) for b in pure_raw_b]
    s_pos = sum(pos_pure) or 1.0
    emp_w = [100.0 * v / s_pos for v in pos_pure]
    pos_std = [max(0.0, fit_ridge_pure_full["beta"][k]) for k in range(P)]
    s_std = sum(pos_std) or 1.0
    std_share = [100.0 * v / s_std for v in pos_std]
    shrunk_w = [0.5 * factor_w_v10[factor_keys[k]] + 0.5 * emp_w[k] for k in range(P)]
    s_sh = sum(shrunk_w) or 1.0
    shrunk_w = [100.0 * v / s_sh for v in shrunk_w]

    print("\n--- 4E. Regularized Coefficients & Proposed Shrunk Weights vs. Frozen v1.0 ---")
    whdr = f"{'#':>2} {'Factor Key':<26} | {'v1.0W':>5} | {'PureRdg(z)':>11} | {'BenRdg(z)':>11} | {'BenLASSO':>9} | {'SigShr%':>7} | {'RawEmp%':>7} | {'50/50W%':>7}"
    print(whdr)
    print("-" * len(whdr))
    for k, fk in enumerate(factor_keys):
        pr_str = f"{fit_ridge_pure_full['beta'][k]:+.3f}({fit_ridge_pure_full['z'][k]:+.1f})"
        br_str = f"{fit_ridge_benter_full['beta'][k+1]:+.3f}({fit_ridge_benter_full['z'][k+1]:+.1f})"
        la_val = fit_lasso_benter["beta"][k + 1]
        print(
            f"{k+1:>2} {fk:<26} | {factor_w_v10[fk]:>5.1f} | {pr_str:>11} | {br_str:>11} | "
            f"{la_val:>+9.4f} | {std_share[k]:>6.1f}% | {emp_w[k]:>6.1f}% | {shrunk_w[k]:>6.2f}%"
        )

    # =========================================================================
    # SECTION 5: STAGE 4 — ODDS BANDS, OVERLAY CUTOFFS & PASSIVE FILL DIAGNOSTICS
    # =========================================================================
    print("\n### 5. STAGE 4 — ODDS BANDS, OVERLAY CUTOFFS & PASSIVE FILL DIAGNOSTICS")

    # 5A. #1 Picks by Odds Band (Realistic Fills: live_win, SP, live_win - 5%, plus diagnostic top_fluc)
    print("\n--- 5A. #1 Picks Performance, Calibration & CLV Across Odds Bands (All 799 Races) ---")
    b4_rows = {lbl: [] for lbl, _, _ in ODDS_BUCKETS_STAGE4}
    for r in full_races:
        top1 = r["runners"][0]
        lbl = _bucket_label(top1["live_win"], ODDS_BUCKETS_STAGE4)
        b4_rows[lbl].append((top1, r))

    bhdr = (
        f"{'Odds Band':<15} | {'N':>4} | {'Wins':>5} | {'Act%':>5} | {'Mkt%':>5} | {'Rt%':>5} | "
        f"{'lv/nvSP':>7} | {'POT@lv':>7} | {'POT@-5%':>8} | {'POT@SP':>7} | {'POT@tf*':>8}"
    )
    print(bhdr)
    print("-" * len(bhdr))
    for lbl, _, _ in ODDS_BUCKETS_STAGE4:
        items = b4_rows[lbl]
        if not items:
            continue
        n = len(items)
        wins = sum(x["y"] for x, _ in items)
        act = wins / n * 100.0
        mkt = sum(x["p_mkt"] for x, _ in items) / n * 100.0
        rt = sum((x["p_rated"] if x["p_rated"] is not None else x["p_mkt"]) for x, _ in items) / n * 100.0
        pot_lv = sum(x["live_win"] * x["y"] - 1.0 for x, _ in items) / n * 100.0
        # 5% realistic slippage on profit portion or decimal price (price_net = 1 + 0.95*(lv-1) vs 0.95*lv -> use 0.95*lv strictly conservative)
        pot_slip = sum((max(1.01, x["live_win"] * 0.95) * x["y"] - 1.0) for x, _ in items) / n * 100.0
        sp_it = [x for x, _ in items if x["no_vig_sp"] is not None and x["sp"] is not None]
        clv_s = f"{sum(x['live_win']/x['no_vig_sp'] for x in sp_it)/len(sp_it):.3f}" if sp_it else "  N/A"
        pot_sp_s = f"{sum(x['sp']*x['y']-1.0 for x in sp_it)/len(sp_it)*100.0:+6.1f}%" if sp_it else "    N/A"
        tf_it = [x for x, _ in items if x["top_fluc"] is not None]
        pot_tf_s = f"{sum(x['top_fluc']*x['y']-1.0 for x in tf_it)/len(tf_it)*100.0:+7.1f}%" if tf_it else "     N/A"
        print(
            f"{lbl:<15} | {n:>4} | {wins:>5.1f} | {act:>4.1f}% | {mkt:>4.1f}% | {rt:>4.1f}% | "
            f"{clv_s:>7} | {pot_lv:>+6.1f}% | {pot_slip:>+7.1f}% | {pot_sp_s:>7} | {pot_tf_s:>8}"
        )
    print("  (*POT@tf is an upper-bound diagnostic on the subset with stored top_fluc; POT@-5% applies 0.95x decimal slippage.)")

    # 5B. Grid Check: Overlay Ratio x Max Odds Cap on Train (11-25..12-12) vs Holdout (12-13..12-20)
    print("\n--- 5B. Overlay Ratio (live_win / rated_price) x Max Odds Cap Grid (Min Odds >= $1.50) ---")
    ratios = (1.00, 1.05, 1.10, 1.15, 1.20, 1.30)
    caps = (10.0, 15.0, 20.0, 1e9)
    cap_lbls = {10.0: "<=$10", 15.0: "<=$15", 20.0: "<=$20", 1e9: "Uncap"}
    ghdr = f"{'MinRatio':<8} {'MaxCap':<6} | {'TrBets':>6} {'TrW':>5} {'TrPOT@lv':>9} {'Tr@-5%':>8} | {'VaBets':>6} {'VaW':>5} {'VaPOT@lv':>9} {'Va@-5%':>8} | {'AllPOT@lv':>9}"
    print(ghdr)
    print("-" * len(ghdr))

    def _eval_grid_cell(race_list: List[Dict[str, Any]], min_ratio: float, max_cap: float):
        picks = []
        for r in race_list:
            top1 = r["runners"][0]
            lv = top1["live_win"]
            rp = top1["rated_price"]
            if lv < 1.50 or lv > max_cap or not rp or rp <= 1.0:
                continue
            if (lv / rp) >= min_ratio:
                picks.append(top1)
        if not picks:
            return 0, 0.0, 0.0, 0.0
        n = len(picks)
        w = sum(x["y"] for x in picks)
        pot_lv = sum(x["live_win"] * x["y"] - 1.0 for x in picks) / n * 100.0
        pot_sl = sum(max(1.01, x["live_win"] * 0.95) * x["y"] - 1.0 for x in picks) / n * 100.0
        return n, w, pot_lv, pot_sl

    for mr in ratios:
        for mc in caps:
            tn, tw, tp, ts = _eval_grid_cell(train_races, mr, mc)
            vn, vw, vp, vs = _eval_grid_cell(val_races, mr, mc)
            an, aw, ap, _ = _eval_grid_cell(full_races, mr, mc)
            print(
                f"{mr:>6.2f}x  {cap_lbls[mc]:<6} | {tn:>6} {tw:>5.1f} {tp:>+8.2f}% {ts:>+7.2f}% | "
                f"{vn:>6} {vw:>5.1f} {vp:>+8.2f}% {vs:>+7.2f}% | {ap:>+8.2f}%"
            )

    # 5C. Passive top_fluc Logging Coverage Audit across settlements & runners
    print("\n--- 5C. Passive top_fluc Logging Coverage Audit ---")
    tf_era = {
        "v1.0 (<2026-12-06)": {"s_win": 0, "s_win_tf": 0, "s_ov": 0, "s_ov_tf": 0, "sh_win": 0, "sh_win_tf": 0, "run": 0, "run_tf": 0},
        "v1.1 (>=2026-12-06)": {"s_win": 0, "s_win_tf": 0, "s_ov": 0, "s_ov_tf": 0, "sh_win": 0, "sh_win_tf": 0, "run": 0, "run_tf": 0},
    }
    missing_v11_tf_dates: Counter = Counter()
    for s in race_settlements:
        d = str(s.get("date") or "")[:10]
        ek = "v1.1 (>=2026-12-06)" if d >= "2026-12-06" else "v1.0 (<2026-12-06)"
        w = s.get("win_all")
        if isinstance(w, dict) and not w.get("void") and not w.get("scratched"):
            tf_era[ek]["s_win"] += 1
            if w.get("top_fluc") is not None and float(w.get("top_fluc") or 0) > 1.0:
                tf_era[ek]["s_win_tf"] += 1
            elif d >= "2026-12-06":
                missing_v11_tf_dates[d] += 1
        ov = s.get("win_overlay")
        if isinstance(ov, dict) and not ov.get("void") and not ov.get("scratched"):
            tf_era[ek]["s_ov"] += 1
            if ov.get("top_fluc") is not None and float(ov.get("top_fluc") or 0) > 1.0:
                tf_era[ek]["s_ov_tf"] += 1
        sh = s.get("shadow_v1_0")
        if isinstance(sh, dict):
            sw = sh.get("win_all")
            if isinstance(sw, dict) and not sw.get("void") and not sw.get("scratched"):
                tf_era[ek]["sh_win"] += 1
                if sw.get("top_fluc") is not None and float(sw.get("top_fluc") or 0) > 1.0:
                    tf_era[ek]["sh_win_tf"] += 1

    for r in full_races:
        ek = "v1.1 (>=2026-12-06)" if r["date"] >= "2026-12-06" else "v1.0 (<2026-12-06)"
        for x in r["runners"]:
            tf_era[ek]["run"] += 1
            if x["top_fluc"] is not None:
                tf_era[ek]["run_tf"] += 1

    for ek, c in tf_era.items():
        print(
            f"  {ek:<20} | win_all.top_fluc={c['s_win_tf']}/{c['s_win']} ({c['s_win_tf']/max(1,c['s_win'])*100:.1f}%) | "
            f"win_overlay.top_fluc={c['s_ov_tf']}/{c['s_ov']} ({c['s_ov_tf']/max(1,c['s_ov'])*100:.1f}%) | "
            f"shadow.win_all.top_fluc={c['sh_win_tf']}/{c['sh_win']} | runner.top_fluc={c['run_tf']}/{c['run']} ({c['run_tf']/max(1,c['run'])*100:.1f}%)"
        )
    if missing_v11_tf_dates:
        print(f"  v1.1-era dates missing win_all.top_fluc: {dict(sorted(missing_v11_tf_dates.items()))}")
    else:
        print("  v1.1-era dates missing win_all.top_fluc: NONE (100% populated!)")

    print(f"\nAUDIT COMPLETE | runtime={time.monotonic() - t0:.2f}s | firestore_writes=0 | weights_modified=0")


def _make_v12_weights_candidates(v10_cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Build clean offline v1.2 candidate weight configs from frozen v1.0 (zero writes to config files)."""
    base_factors = copy.deepcopy(v10_cfg.get("factors") or [])

    # Candidate A (Surgical): zero #11, #12, #22; trim #13+#15 (r=+0.866) to 4.5% (2.0% + 2.5%); renormalize cleanly.
    raw_a: Dict[str, float] = {}
    for f in base_factors:
        k = str(f["key"])
        w = float(f["weight"])
        if k in ("gear_changes", "weight_claims", "trainer_jockey_commentary"):
            raw_a[k] = 0.0
        elif k == "jockey_form":
            raw_a[k] = 2.0
        elif k == "jockey_course_record":
            raw_a[k] = 2.5
        else:
            raw_a[k] = w
    # Renormalize all non-zero factors except fixed #13/#15 (4.5%) so remaining sum to 95.5%
    rem_sum_a = sum(v for k, v in raw_a.items() if k not in ("jockey_form", "jockey_course_record") and v > 0)
    scale_a = 95.5 / max(rem_sum_a, 1e-9)
    w_a: Dict[str, float] = {}
    for k, v in raw_a.items():
        if k in ("jockey_form", "jockey_course_record") or v == 0.0:
            w_a[k] = round(v, 2)
        else:
            w_a[k] = round(v * scale_a, 2)
    # Fix 0.01 rounding drift on largest weight (market_fluc)
    drift_a = round(100.0 - sum(w_a.values()), 2)
    w_a["market_fluc"] = round(w_a["market_fluc"] + drift_a, 2)

    # Candidate B (Surgical + Gentle Track-Noise Trim): also trim negative-margin #2 rail (3.5->2.0) & #4 bias (5.0->2.5)
    raw_b = dict(raw_a)
    raw_b["rail_placement"] = 2.0
    raw_b["current_meeting_bias"] = 2.5
    fixed_b = {"jockey_form", "jockey_course_record", "rail_placement", "current_meeting_bias"}
    fixed_sum_b = sum(raw_b[k] for k in fixed_b)  # 9.0
    rem_sum_b = sum(v for k, v in raw_b.items() if k not in fixed_b and v > 0)
    scale_b = (100.0 - fixed_sum_b) / max(rem_sum_b, 1e-9)
    w_b: Dict[str, float] = {}
    for k, v in raw_b.items():
        if k in fixed_b or v == 0.0:
            w_b[k] = round(v, 2)
        else:
            w_b[k] = round(v * scale_b, 2)
    drift_b = round(100.0 - sum(w_b.values()), 2)
    w_b["market_fluc"] = round(w_b["market_fluc"] + drift_b, 2)

    def _pack(name: str, wmap: Dict[str, float]) -> Dict[str, Any]:
        cfg = copy.deepcopy(v10_cfg)
        cfg["model_version"] = name
        for f in cfg["factors"]:
            f["weight"] = wmap[str(f["key"])]
        return cfg

    return {
        "v1.2A_Surgical": _pack("v1.2A", w_a),
        "v1.2B_TrimTrack": _pack("v1.2B", w_b),
    }


def _benter_price_and_settle_exotics(
    race_rec: Dict[str, Any],
    benter_probs: List[float],
    v12_comps: List[float],
    weights_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Simulate exact price_and_generate_bets + settle_race exotics using Benter-calibrated
    probabilities & v1.2 rankings (reusing stored results, dividends & scratchings).
    """
    orig_race = copy.deepcopy(race_rec["raw_race"])
    runners_clean = race_rec["runners"]
    prob_by_rn = {x["rn"]: p for x, p in zip(runners_clean, benter_probs)}
    comp_by_rn = {x["rn"]: c for x, c in zip(runners_clean, v12_comps)}

    # Update active runners' composite_score & build priced race with Benter probabilities directly
    scr_set = {int(x) for x in (orig_race.get("scratched_numbers") or []) if x is not None}
    active = []
    for sr in orig_race.get("scored_runners") or []:
        if not isinstance(sr, dict):
            continue
        rn = int(sr.get("runner_number") or 0)
        if sr.get("is_scratched") or rn in scr_set or rn not in prob_by_rn:
            continue
        c = copy.deepcopy(sr)
        c["composite_score"] = round(comp_by_rn[rn], 2)
        # Keep ranking aligned to Benter win probability (which is how v1.2 picks #1-#5!)
        c["_benter_p"] = prob_by_rn[rn]
        active.append(c)

    active.sort(key=lambda x: x["_benter_p"], reverse=True)
    sorted_probs = [max(1e-6, float(sr["_benter_p"])) for sr in active]
    harv = _harville_top_k_probs(sorted_probs)
    for idx, (sr, h_probs) in enumerate(zip(active, harv), start=1):
        sr["rank"] = idx
        sr["probabilities"] = h_probs
        p = sorted_probs[idx - 1]
        sr["rated_price"] = round(1.0 / p, 2)
        lv = float(sr.get("live_win") or 0.0)
        sr["edge_pct"] = round(((lv / sr["rated_price"]) - 1.0) * 100.0, 1) if lv > 1.0 else 0.0
        sr["is_value_overlay"] = bool(lv > sr["rated_price"])

    race_for_ex = copy.deepcopy(orig_race)
    race_for_ex["scored_runners"] = active
    race_for_ex["win_selection"] = active[0] if active else None
    race_for_ex["exotics"] = _build_exotics(active)
    race_for_ex["srm_combos"] = []

    settled = settle_race(
        race_for_ex,
        results=orig_race.get("results") or [],
        dividends=orig_race.get("dividends") or {},
        scratched_numbers=scr_set,
        compute_shadow_v1=False,
    )
    return settled


def run_v12_preflight(
    start_date: str = "2026-11-25",
    end_date: str = "2026-12-20",
    snapshot_json: Optional[str] = None,
) -> None:
    """Strictly read-only pre-flight leakage/inversion audit + v1.2 Benter/overlay/exotic simulation."""
    t0 = time.monotonic()
    meetings, races, settlements = _load_readonly_data(snapshot_json, start_date, end_date)
    v10_cfg = load_factor_weights_v1()
    factor_defs = list(v10_cfg.get("factors") or [])
    factor_keys = [str(f["key"]) for f in factor_defs]
    factor_w_v10 = {str(f["key"]): float(f["weight"]) for f in factor_defs}
    candidates = _make_v12_weights_candidates(v10_cfg)

    meeting_state_map: Dict[Tuple[str, str], str] = {}
    for m in meetings:
        d, slug, st = str(m.get("date") or "")[:10], str(m.get("slug") or ""), str(m.get("state") or "").upper()
        if d and slug and st:
            meeting_state_map[(d, slug)] = st
    for r in races:
        d, slug, st = str(r.get("date") or "")[:10], str(r.get("meeting_slug") or ""), str(r.get("state") or "").upper()
        if d and slug and st and (d, slug) not in meeting_state_map:
            meeting_state_map[(d, slug)] = st

    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    race_settlements = [s for s in settlements if s.get("kind") == "race"]

    print("=" * 112)
    print(f"TURFEDGE AU — READ-ONLY v1.2 PRE-FLIGHT LEAKAGE AUDIT & SIMULATION ({start_date} -> {end_date})")
    print(f"Source: {'LOCAL SNAPSHOT ' + snapshot_json if snapshot_json else 'LIVE FIRESTORE (READ-ONLY)'} | 0 writes | 0 config edits")
    print("=" * 112)

    # Build full-field race list preserving raw_race, era, recovered_post_jump, and full audit reasons
    full_races: List[Dict[str, Any]] = []
    for s in sorted(race_settlements, key=lambda x: (str(x.get("date") or ""), str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0))):
        rid = str(s.get("race_id") or s.get("settlement_id") or s.get("_doc_id") or "")
        race = race_by_id.get(rid)
        if not race or str(race.get("status") or "").upper() == "ABANDONED":
            continue
        d = str(race.get("date") or s.get("date") or "")[:10]
        slug = str(race.get("meeting_slug") or s.get("meeting_slug") or "")
        st = str(race.get("state") or s.get("state") or meeting_state_map.get((d, slug)) or "UNK").upper()
        results = race.get("results") or []
        win_nums = {int(x["runner_number"]) for x in results if int(x.get("position") or 0) == 1 and x.get("runner_number") is not None}
        if not win_nums:
            t4 = s.get("top4_order") or []
            if t4:
                win_nums = {int(t4[0])}
        if not win_nums:
            continue

        scr_set = {int(x) for x in (race.get("scratched_numbers") or []) if x is not None}
        active_raw = [
            sr for sr in (race.get("scored_runners") or [])
            if isinstance(sr, dict) and not sr.get("is_scratched") and int(sr.get("runner_number") or 0) not in scr_set
        ]
        if len(active_raw) < 2:
            continue
        has_locked = all(bool(sr.get("locked_audit_23pt")) for sr in active_raw)

        runners_clean = []
        for sr in active_raw:
            rn = int(sr.get("runner_number") or 0)
            lv = float(sr.get("live_win") or 0.0)
            if lv <= 1.0:
                continue
            aud_list = (sr.get("locked_audit_23pt") if has_locked else sr.get("audit_23pt")) or []
            aud_map = {str(a.get("key")): a for a in aud_list if isinstance(a, dict) and a.get("key")}
            f_scores, f_pop, f_reason = {}, {}, {}
            for fk in factor_keys:
                it = aud_map.get(fk) or {}
                sc = float(it.get("score", NEUTRAL_SCORE))
                f_scores[fk] = sc
                f_pop[fk] = bool(it.get("populated", it.get("has_data", abs(sc - NEUTRAL_SCORE) > 1e-6)))
                f_reason[fk] = str(it.get("reason") or "")
            sp_val = _extract_runner_sp(race, sr)
            tf_val = _extract_runner_top_fluc(sr)
            fluc_obj = sr.get("market_fluc") or {}
            open_w = float(fluc_obj.get("opening_win") or sr.get("opening_win") or 0.0)
            fluc_pct = float(fluc_obj.get("fluc_pct") or 0.0)
            v10_comp = sum((f_scores[fk] / 10.0) * factor_w_v10[fk] for fk in factor_keys)
            runners_clean.append({
                "rn": rn,
                "name": str(sr.get("name") or ""),
                "is_winner": rn in win_nums,
                "live_win": lv,
                "opening_win": open_w,
                "fluc_pct": fluc_pct,
                "sp": sp_val,
                "top_fluc": tf_val,
                "v10_comp": v10_comp,
                "f_scores": f_scores,
                "f_pop": f_pop,
                "f_reason": f_reason,
            })

        n_win = sum(1 for x in runners_clean if x["is_winner"])
        if len(runners_clean) < 2 or n_win == 0:
            continue
        s_lv = sum(1.0 / x["live_win"] for x in runners_clean)
        has_all_sp = all(x["sp"] is not None and x["sp"] > 1.0 for x in runners_clean)
        s_sp = sum(1.0 / x["sp"] for x in runners_clean) if has_all_sp else 0.0
        for x in runners_clean:
            x["y"] = (1.0 / n_win) if x["is_winner"] else 0.0
            x["p_mkt"] = (1.0 / x["live_win"]) / s_lv
            x["p_sp"] = ((1.0 / x["sp"]) / s_sp) if has_all_sp else None

        full_races.append({
            "rid": rid,
            "date": d,
            "slug": slug,
            "state": st,
            "race_number": int(race.get("race_number") or 0),
            "is_train": d <= TRAIN_END_DATE,
            "is_v11_live": d >= "2026-12-06" and not bool(race.get("recovered_post_jump")),
            "recovered_post_jump": bool(race.get("recovered_post_jump")),
            "pre_jump_analyzed": bool(race.get("pre_jump_analyzed")),
            "has_all_sp": has_all_sp,
            "runners": runners_clean,
            "raw_race": race,
            "settlement": s,
        })

    def _build_xy(rlist, feat_fn):
        return [([feat_fn(x, r) for x in r["runners"]], [x["y"] for x in r["runners"]]) for r in rlist]

    # =========================================================================
    # PART 1: #25 MARKET FLUC LEAKAGE CHECK + #22/#12/#11/#21 HISTOGRAMS
    # =========================================================================
    print("\n### 1A. #25 MARKET_FLUC LEAKAGE AUDIT (Live Pre-Jump vs. Rebuilt vs. Recovered)")
    sp_races = [r for r in full_races if r["has_all_sp"]]
    groups_leak = {
        "All SP races (2026-11-25..12-20)": sp_races,
        "v1.0 era (<2026-12-06, rebuilt)": [r for r in sp_races if r["date"] < "2026-12-06"],
        "v1.1 LIVE pre-jump (>=12-06, !rec)": [r for r in sp_races if r["is_v11_live"]],
        "v1.1 recovered_post_jump (if any)": [r for r in sp_races if r["date"] >= "2026-12-06" and r["recovered_post_jump"]],
    }
    lhdr = f"{'Subset':<36} | {'Races':>5} | {'Run':>5} | {'lv==SP%':>7} | {'corr(mf,SP/lv)':>14} | {'Benter vs SP: b(mf) (z, p)':>28} | {'vs live_win: b(mf) (z, p)':>28}"
    print(lhdr)
    print("-" * len(lhdr))
    for gname, rlist in groups_leak.items():
        if len(rlist) < 5:
            print(f"{gname:<36} | {len(rlist):>5} | {sum(len(r['runners']) for r in rlist):>5} | (too few races)")
            continue
        flat = [x for r in rlist for x in r["runners"]]
        eq_sp = sum(1 for x in flat if abs(x["live_win"] - x["sp"]) < 1e-6) / len(flat) * 100.0
        # Correlation between #25 score and subsequent firming into SP: log(live_win / sp) > 0 means firmed AFTER lock!
        mf_v = [x["f_scores"]["market_fluc"] - 5.0 for x in flat]
        post_move = [math.log(x["live_win"] / x["sp"]) for x in flat]
        mm, mp = sum(mf_v) / len(flat), sum(post_move) / len(flat)
        sm = math.sqrt(sum((v - mm) ** 2 for v in mf_v)) or 1.0
        sp_sd = math.sqrt(sum((v - mp) ** 2 for v in post_move)) or 1.0
        r_corr = sum((a - mm) * (b - mp) for a, b in zip(mf_v, post_move)) / (sm * sp_sd)

        f_sp0 = fit_clogit_newton(_build_xy(rlist, lambda x, r: [math.log(max(x["p_sp"], 1e-12))]), 1)
        f_sp1 = fit_clogit_newton(_build_xy(rlist, lambda x, r: [math.log(max(x["p_sp"], 1e-12)), x["f_scores"]["market_fluc"] - 5.0]), 2)
        p_sp1 = _chi2_1df_p(2.0 * (f_sp0["nll"] - f_sp1["nll"]))

        f_lv0 = fit_clogit_newton(_build_xy(rlist, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))]), 1)
        f_lv1 = fit_clogit_newton(_build_xy(rlist, lambda x, r: [math.log(max(x["p_mkt"], 1e-12)), x["f_scores"]["market_fluc"] - 5.0]), 2)
        p_lv1 = _chi2_1df_p(2.0 * (f_lv0["nll"] - f_lv1["nll"]))
        print(
            f"{gname:<36} | {len(rlist):>5} | {len(flat):>5} | {eq_sp:>6.1f}% | {r_corr:>+14.3f} | "
            f"{f_sp1['beta'][1]:>+6.3f} (z={f_sp1['z'][1]:+.2f}, p={p_sp1:.4f}) | "
            f"{f_lv1['beta'][1]:>+6.3f} (z={f_lv1['z'][1]:+.2f}, p={p_lv1:.4f})"
        )

    # Also check how many races overall have recovered_post_jump=True or pre_jump_analyzed=False
    rec_cnt = sum(1 for r in full_races if r["recovered_post_jump"])
    pre_cnt = sum(1 for r in full_races if r["pre_jump_analyzed"])
    print(f"  Flags across all 799 races: pre_jump_analyzed=True: {pre_cnt} | recovered_post_jump=True: {rec_cnt}")

    # 1B. Factor Score Histograms & Win Rates for #22, #12, #11, #21
    all_flat = [x for r in full_races for x in r["runners"]]
    print("\n### 1B. Score Histogram & Win Rate Audit for Inverted/Negative-Slope Factors")
    hist_specs = [
        ("trainer_jockey_commentary", [
            ("Unpop (5.0)", lambda x: not x["f_pop"]["trainer_jockey_commentary"]),
            ("Pop < 5.0", lambda x: x["f_pop"]["trainer_jockey_commentary"] and x["f_scores"]["trainer_jockey_commentary"] < 5.0),
            ("Pop == 5.0", lambda x: x["f_pop"]["trainer_jockey_commentary"] and abs(x["f_scores"]["trainer_jockey_commentary"] - 5.0) < 1e-6),
            ("Pop (5.0, 5.9] [pos_ind=5.8]", lambda x: x["f_pop"]["trainer_jockey_commentary"] and 5.0 < x["f_scores"]["trainer_jockey_commentary"] <= 5.9),
            ("Pop (5.9, 6.05] [race_cmt=6.0]", lambda x: x["f_pop"]["trainer_jockey_commentary"] and 5.9 < x["f_scores"]["trainer_jockey_commentary"] <= 6.05),
            ("Pop (6.05, 6.3] [form_cmt=6.1]", lambda x: x["f_pop"]["trainer_jockey_commentary"] and 6.05 < x["f_scores"]["trainer_jockey_commentary"] <= 6.3),
            ("Pop > 6.3 [blog=6.6/AI]", lambda x: x["f_pop"]["trainer_jockey_commentary"] and x["f_scores"]["trainer_jockey_commentary"] > 6.3),
        ]),
        ("weight_claims", [
            ("Score < 4.5 (heavy topwt)", lambda x: x["f_scores"]["weight_claims"] < 4.5),
            ("Score [4.5, 5.2) (above avg)", lambda x: 4.5 <= x["f_scores"]["weight_claims"] < 5.2),
            ("Score [5.2, 6.0) (light)", lambda x: 5.2 <= x["f_scores"]["weight_claims"] < 6.0),
            ("Score >= 6.0 (very light/claim)", lambda x: x["f_scores"]["weight_claims"] >= 6.0),
        ]),
        ("gear_changes", [
            ("Unpop (5.0, no gear)", lambda x: not x["f_pop"]["gear_changes"]),
            ("Pop <= 5.3 (standard=5.2)", lambda x: x["f_pop"]["gear_changes"] and x["f_scores"]["gear_changes"] <= 5.3),
            ("Pop (5.3, 6.5] (1st gear=6.2)", lambda x: x["f_pop"]["gear_changes"] and 5.3 < x["f_scores"]["gear_changes"] <= 6.5),
            ("Pop > 6.5 (1st blinkers=7.0)", lambda x: x["f_pop"]["gear_changes"] and x["f_scores"]["gear_changes"] > 6.5),
        ]),
        ("stewards_comments", [
            ("Unpop (5.0)", lambda x: not x["f_pop"]["stewards_comments"]),
            ("Pop < 5.0 (vet/adverse)", lambda x: x["f_pop"]["stewards_comments"] and x["f_scores"]["stewards_comments"] < 5.0),
            ("Pop [5.0, 6.0] (note/mixed)", lambda x: x["f_pop"]["stewards_comments"] and 5.0 <= x["f_scores"]["stewards_comments"] <= 6.0),
            ("Pop (6.0, 7.0] (mod excuse)", lambda x: x["f_pop"]["stewards_comments"] and 6.0 < x["f_scores"]["stewards_comments"] <= 7.0),
            ("Pop > 7.0 (severe excuse)", lambda x: x["f_pop"]["stewards_comments"] and x["f_scores"]["stewards_comments"] > 7.0),
        ]),
    ]
    for fk, buckets in hist_specs:
        print(f"\n  [{fk}]")
        print(f"    {'Bucket':<34} | {'N':>5} | {'Wins':>5} | {'Act%':>6} | {'MktNV%':>6} | {'Act-Mkt':>7} | {'POT@lv':>7} | Sample Reason")
        for blbl, pred in buckets:
            sub = [x for x in all_flat if pred(x)]
            if not sub:
                continue
            n = len(sub)
            w = sum(x["y"] for x in sub)
            act = w / n * 100.0
            mkt = sum(x["p_mkt"] for x in sub) / n * 100.0
            pot = sum(x["live_win"] * x["y"] - 1.0 for x in sub) / n * 100.0
            samp = next((x["f_reason"][fk][:52].replace("\n", " ") for x in sub if x["f_reason"][fk]), "")
            print(f"    {blbl:<34} | {n:>5} | {w:>5.1f} | {act:>5.2f}% | {mkt:>5.2f}% | {act-mkt:>+6.2f}% | {pot:>+6.1f}% | {samp}")

    # =========================================================================
    # PART 2: CLEAN v1.2 CANDIDATE EVALUATION + BENTER / OVERLAY / EXOTIC SIM
    # =========================================================================
    print("\n### 2. CLEAN v1.2 CANDIDATES — WEIGHT DIFFS, BENTER LIFT & OOS SIMULATION")
    print("\n--- 2A. Candidate Weight Diffs vs. Frozen factor_weights_v1.json ---")
    wdhdr = f"{'#':>2} {'Factor Key':<26} | {'v1.0':>6} | {'v1.2A (Surg)':>12} | {'DiffA':>6} | {'v1.2B (Trim)':>12} | {'DiffB':>6}"
    print(wdhdr)
    print("-" * len(wdhdr))
    wa_map = {str(f["key"]): float(f["weight"]) for f in candidates["v1.2A_Surgical"]["factors"]}
    wb_map = {str(f["key"]): float(f["weight"]) for f in candidates["v1.2B_TrimTrack"]["factors"]}
    for idx, fk in enumerate(factor_keys, start=1):
        w0, wa, wb = factor_w_v10[fk], wa_map[fk], wb_map[fk]
        print(f"{idx:>2} {fk:<26} | {w0:>5.2f}% | {wa:>11.2f}% | {wa-w0:>+5.2f} | {wb:>11.2f}% | {wb-w0:>+5.2f}")
    print(f"   {'TOTAL':<26} | {sum(factor_w_v10.values()):>5.2f}% | {sum(wa_map.values()):>11.2f}% |        | {sum(wb_map.values()):>11.2f}% |")

    train_races = [r for r in full_races if r["is_train"]]
    val_races = [r for r in full_races if not r["is_train"]]
    core5 = {"VIC", "NSW", "QLD", "WA", "SA"}

    # Precompute composite scores (full AND ex-#25 non-fluc) for v1.0, v1.2A, v1.2B on every runner
    model_cfgs = {"v1.0_Frozen": v10_cfg, **candidates}
    for mname, cfg in model_cfgs.items():
        wmap = {str(f["key"]): float(f["weight"]) for f in cfg["factors"]}
        w_ex = sum(v for k, v in wmap.items() if k != "market_fluc") or 100.0
        for r in full_races:
            for x in r["runners"]:
                x[f"comp_{mname}"] = sum((x["f_scores"][fk] / 10.0) * wmap[fk] for fk in factor_keys)
                x[f"comp_exf_{mname}"] = sum((x["f_scores"][fk] / 10.0) * wmap[fk] for fk in factor_keys if fk != "market_fluc") / w_ex * 100.0

    print("\n--- 2B. Benter Conditional Logit Lift: Full (with #25) vs. Non-Fluc Only (ex #25) ---")
    bhdr = f"{'Model & Variant':<34} | {'Subset':<8} | {'a':>6} | {'b':>7} | {'z(b)':>6} | {'LR':>6} | {'p-val':>7} | {'OOS LL':>7} | {'OOS Brier':>9} | {'OOS Top1':>8}"
    print(bhdr)
    print("-" * len(bhdr))

    # Baselines on OOS
    f_mkt_tr = fit_clogit_newton(_build_xy(train_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))]), 1)
    oos_mkt = evaluate_probs_metrics(predict_clogit_probs(_build_xy(val_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))]), f_mkt_tr["beta"]))
    print(f"{'Calibrated Market Only (baseline)':<34} | {'live_win':<8} | {f_mkt_tr['beta'][0]:>6.3f} | {'0.000':>7} | {'--':>6} | {'--':>6} | {'--':>7} | {oos_mkt['race_ll']:>7.4f} | {oos_mkt['runner_brier']:>9.5f} | {oos_mkt['top1_acc']:>7.1f}%")

    f_lv_null = fit_clogit_newton(_build_xy(full_races, lambda x, r: [math.log(max(x["p_mkt"], 1e-12))]), 1)
    f_sp_null = fit_clogit_newton(_build_xy(sp_races, lambda x, r: [math.log(max(x["p_sp"], 1e-12))]), 1)

    train_benter_fits: Dict[str, Dict[str, Any]] = {}
    for mname in model_cfgs:
        for variant, key_prefix in (("Full (with #25)", f"comp_{mname}"), ("Non-Fluc (ex #25)", f"comp_exf_{mname}")):
            # 1) Full-field live_win LRT + strict OOS
            f_all = fit_clogit_newton(_build_xy(full_races, lambda x, r, kp=key_prefix: [math.log(max(x["p_mkt"], 1e-12)), (x[kp] - 50.0) / 10.0]), 2)
            lr_lv = 2.0 * (f_lv_null["nll"] - f_all["nll"])
            f_tr = fit_clogit_newton(_build_xy(train_races, lambda x, r, kp=key_prefix: [math.log(max(x["p_mkt"], 1e-12)), (x[kp] - 50.0) / 10.0]), 2)
            if variant.startswith("Full"):
                train_benter_fits[mname] = f_tr
            oos_m = evaluate_probs_metrics(predict_clogit_probs(_build_xy(val_races, lambda x, r, kp=key_prefix: [math.log(max(x["p_mkt"], 1e-12)), (x[kp] - 50.0) / 10.0]), f_tr["beta"]))
            print(
                f"{mname + ' ' + variant:<34} | {'live_win':<8} | {f_all['beta'][0]:>6.3f} | {f_all['beta'][1]:>+7.3f} | "
                f"{f_all['z'][1]:>+6.2f} | {lr_lv:>6.2f} | {_chi2_1df_p(lr_lv):>7.4f} | {oos_m['race_ll']:>7.4f} | {oos_m['runner_brier']:>9.5f} | {oos_m['top1_acc']:>7.1f}%"
            )
            # 2) Closing SP subset LRT
            f_sp = fit_clogit_newton(_build_xy(sp_races, lambda x, r, kp=key_prefix: [math.log(max(x["p_sp"], 1e-12)), (x[kp] - 50.0) / 10.0]), 2)
            lr_sp = 2.0 * (f_sp_null["nll"] - f_sp["nll"])
            print(
                f"{mname + ' ' + variant:<34} | {'CloseSP':<8} | {f_sp['beta'][0]:>6.3f} | {f_sp['beta'][1]:>+7.3f} | "
                f"{f_sp['z'][1]:>+6.2f} | {lr_sp:>6.2f} | {_chi2_1df_p(lr_sp):>7.4f} | {'(SPsub)':>7} | {'--':>9} | {'--':>8}"
            )

    # =========================================================================
    # PART 2C: OVERLAY VOLUME & P/L SIMULATION ($1.50 min, <= $15 cap, flat $10)
    # =========================================================================
    print("\n--- 2C. Benter v1.2 Win & Overlay Volume + P/L Simulation ($1.50 <= live_win <= $15.00, flat $10) ---")
    print("  Testing Train-fitted MLE (a, b) AND mild fundamental-tilt variants (b=0.40, b=0.60) on v1.2A & v1.2B")

    def _sim_win_and_overlays(rlist: List[Dict[str, Any]], mname: str, a_val: float, b_val: float, states_filter: Optional[set] = None):
        kp = f"comp_{mname}"
        buckets = {k: [] for k in ("Win_All", "Ov_1.00x", "Ov_1.02x", "Ov_1.05x", "AnyOv1.0")}
        for r in rlist:
            if states_filter is not None and r["state"] not in states_filter:
                continue
            etas = [a_val * math.log(max(x["p_mkt"], 1e-12)) + b_val * ((x[kp] - 50.0) / 10.0) for x in r["runners"]]
            probs = _softmax_stable(etas)
            best_i = max(range(len(probs)), key=lambda i: probs[i])
            top1 = r["runners"][best_i]
            p1 = probs[best_i]
            rp1 = 1.0 / max(p1, 1e-9)
            lv = top1["live_win"]
            if 1.50 <= lv <= 15.0:
                rec = (top1["y"], lv, top1["sp"])
                buckets["Win_All"].append(rec)
                ratio = lv / rp1
                if ratio >= 1.00:
                    buckets["Ov_1.00x"].append(rec)
                if ratio >= 1.02:
                    buckets["Ov_1.02x"].append(rec)
                if ratio >= 1.05:
                    buckets["Ov_1.05x"].append(rec)
            # Best-edge any-runner overlay in race ($1.50 <= lv <= $15.00, live_win / rated_price >= 1.00)
            best_ov = None
            best_rat = 1.00
            for x, p in zip(r["runners"], probs):
                xlv = x["live_win"]
                if 1.50 <= xlv <= 15.0 and p > 1e-6:
                    rat = xlv * p
                    if rat >= best_rat:
                        best_rat = rat
                        best_ov = (x["y"], xlv, x["sp"])
            if best_ov is not None:
                buckets["AnyOv1.0"].append(best_ov)
        return buckets

    def _fmt_sim(recs):
        if not recs:
            return "  0b   0W   N/A     N/A"
        n = len(recs)
        w = sum(x[0] for x in recs)
        pot_lv = sum(x[1] * x[0] - 1.0 for x in recs) / n * 100.0
        sp_sub = [x for x in recs if x[2] is not None and x[2] > 1.0]
        pot_sp = f"{sum(x[2]*x[0]-1.0 for x in sp_sub)/len(sp_sub)*100.0:+6.1f}%" if sp_sub else "    N/A"
        return f"{n:>3}b {w:>4.1f}W {pot_lv:>+6.1f}% {pot_sp:>7}"

    sim_configs = [
        ("v1.2A MLE", "v1.2A_Surgical", train_benter_fits["v1.2A_Surgical"]["beta"][0], train_benter_fits["v1.2A_Surgical"]["beta"][1]),
        ("v1.2A b=0.40", "v1.2A_Surgical", 1.00, 0.40),
        ("v1.2A b=0.60", "v1.2A_Surgical", 0.95, 0.60),
        ("v1.2B MLE", "v1.2B_TrimTrack", train_benter_fits["v1.2B_TrimTrack"]["beta"][0], train_benter_fits["v1.2B_TrimTrack"]["beta"][1]),
        ("v1.2B b=0.40", "v1.2B_TrimTrack", 1.00, 0.40),
    ]
    shdr = f"{'Config (a, b)':<25} {'Scope':<6} {'Strat':<9} | {'Train (11-25..12-12) [lv, SP]':<29} | {'Holdout (12-13..12-20) [lv, SP]':<31}"
    print(shdr)
    print("-" * len(shdr))
    for lbl, mname, av, bv in sim_configs:
        for sc_name, st_f in (("All8", None), ("Core5", core5)):
            tr_b = _sim_win_and_overlays(train_races, mname, av, bv, st_f)
            va_b = _sim_win_and_overlays(val_races, mname, av, bv, st_f)
            for strat in ("Win_All", "Ov_1.00x", "Ov_1.02x", "Ov_1.05x", "AnyOv1.0"):
                tag = f"{lbl} ({av:.2f},{bv:.2f})" if (sc_name == "All8" and strat == "Win_All") else ""
                print(f"{tag:<25} {sc_name:<6} {strat:<9} | {_fmt_sim(tr_b[strat]):<29} | {_fmt_sim(va_b[strat]):<31}")

    # =========================================================================
    # PART 2D: EXOTICS SIMULATION (Exacta / Trifecta / First 4) — v1.0 vs Benter v1.2A
    # =========================================================================
    print("\n--- 2D. Exotics Simulation (Exacta / Trifecta / First 4): Frozen v1.0 vs. Benter v1.2A MLE ---")
    a12, b12 = train_benter_fits["v1.2A_Surgical"]["beta"]
    cfg12 = candidates["v1.2A_Surgical"]
    ex_v10: Dict[str, Dict[str, List[Tuple[float, float, float, bool]]]] = {k: defaultdict(list) for k in ("exacta", "trifecta", "first4")}
    ex_v12: Dict[str, Dict[str, List[Tuple[float, float, float, bool]]]] = {k: defaultdict(list) for k in ("exacta", "trifecta", "first4")}

    for r in full_races:
        split_k = "Train" if r["is_train"] else "Holdout"
        # Frozen v1.0 settled exotics directly from live settlements
        s_doc = r["settlement"]
        src_v10 = (s_doc.get("shadow_v1_0") or {}) if r["date"] >= "2026-12-06" else s_doc
        for ek in ("exacta", "trifecta", "first4"):
            b0 = src_v10.get(ek) if isinstance(src_v10, dict) else None
            st0 = _eff_stake(b0, exotic=True)
            if st0 > 0:
                tup = (st0, float(b0.get("return") or 0.0), float(b0.get("profit") or 0.0), bool(b0.get("won")))
                ex_v10[ek]["All"].append(tup)
                ex_v10[ek][split_k].append(tup)
                if r["state"] in core5:
                    ex_v10[ek]["Core5"].append(tup)

        # Benter v1.2A exotics using real results, dividends & scratchings
        etas = [a12 * math.log(max(x["p_mkt"], 1e-12)) + b12 * ((x["comp_v1.2A_Surgical"] - 50.0) / 10.0) for x in r["runners"]]
        probs = _softmax_stable(etas)
        comps = [x["comp_v1.2A_Surgical"] for x in r["runners"]]
        s12 = _benter_price_and_settle_exotics(r, probs, comps, cfg12)
        for ek in ("exacta", "trifecta", "first4"):
            b12_o = s12.get(ek)
            st12 = _eff_stake(b12_o, exotic=True)
            if st12 > 0:
                tup = (st12, float(b12_o.get("return") or 0.0), float(b12_o.get("profit") or 0.0), bool(b12_o.get("won")))
                ex_v12[ek]["All"].append(tup)
                ex_v12[ek][split_k].append(tup)
                if r["state"] in core5:
                    ex_v12[ek]["Core5"].append(tup)

    ehdr = f"{'Exotic':<9} {'Scope':<8} | {'v1.0: Bets  W   Net       POT%    POT(-1)':<43} | {'Benter v1.2A: Bets  W   Net       POT%    POT(-1)'}"
    print(ehdr)
    print("-" * len(ehdr))
    for ek in ("exacta", "trifecta", "first4"):
        for sc in ("All", "Core5", "Train", "Holdout"):
            m0 = _summarize_bet_list(ex_v10[ek][sc])
            m1 = _summarize_bet_list(ex_v12[ek][sc])
            s0 = f"{m0['bets']:>4} {m0['wins']:>3} ${m0['net']:>+8.2f} {m0['pot_pct']:>+7.2f}% {m0['pot_drop1']:>+7.2f}%"
            s1 = f"{m1['bets']:>4} {m1['wins']:>3} ${m1['net']:>+8.2f} {m1['pot_pct']:>+7.2f}% {m1['pot_drop1']:>+7.2f}%"
            print(f"{ek:<9} {sc:<8} | {s0:<43} | {s1}")

    print(f"\nPRE-FLIGHT COMPLETE | runtime={time.monotonic() - t0:.2f}s | firestore_writes=0 | weights_modified=0")


def main() -> None:
    parser = argparse.ArgumentParser(description="Strictly read-only v1.2 diagnostic & statistical audit.")
    parser.add_argument("--mode", choices=("audit", "preflight"), default="audit")
    parser.add_argument("--start-date", default="2026-11-25")
    parser.add_argument("--end-date", default="2026-12-20")
    parser.add_argument("--snapshot-json", default=None, help="Optional local snapshot JSON for offline testing.")
    args = parser.parse_args()
    if args.mode == "preflight":
        run_v12_preflight(
            start_date=args.start_date,
            end_date=args.end_date,
            snapshot_json=args.snapshot_json,
        )
    else:
        run_research_audit(
            start_date=args.start_date,
            end_date=args.end_date,
            snapshot_json=args.snapshot_json,
        )


if __name__ == "__main__":
    main()
