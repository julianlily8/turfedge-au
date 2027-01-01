from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest

from pipeline.src.engine.pricing import (
    DEFAULT_BENTER_A,
    DEFAULT_BENTER_B,
    DEFAULT_BENTER_COMPOSITE_CENTER,
    DEFAULT_BENTER_COMPOSITE_SCALE,
    MAX_WIN_ODDS_V1_2,
    MIN_WIN_ODDS,
    price_and_generate_bets,
)
from pipeline.src.engine.scorer_23pt import load_factor_weights

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_FIXTURE_PATH = REPO_ROOT / "pipeline" / "tests" / "fixtures" / "pricing_parity_golden.json"
WEIGHTS_JSON_PATH = REPO_ROOT / "pipeline" / "config" / "factor_weights.json"
TS_SCORER_PATH = REPO_ROOT / "web" / "src" / "lib" / "localScorer23pt.ts"


def _load_golden() -> Dict[str, Any]:
    return json.loads(GOLDEN_FIXTURE_PATH.read_text(encoding="utf-8"))


def test_factor_weights_sum_and_exact_python_ts_parity():
    """Verify pipeline/config/factor_weights.json sums to 100.00 and matches localScorer23pt.ts key-for-key."""
    wcfg = json.loads(WEIGHTS_JSON_PATH.read_text(encoding="utf-8"))
    py_factors = [(f["key"], float(f["weight"])) for f in wcfg["factors"]]
    assert len(py_factors) == 25
    assert abs(sum(w for _, w in py_factors) - 100.0) < 1e-6

    ts_src = TS_SCORER_PATH.read_text(encoding="utf-8")
    m = re.search(r"export const FACTOR_DEFINITIONS[\s\S]*?=\s*\[([\s\S]*?)\];", ts_src)
    assert m is not None, "Could not locate FACTOR_DEFINITIONS in localScorer23pt.ts"
    ts_factors = [
        (km.group(1), float(km.group(2)))
        for km in re.finditer(r"key:\s*'([^']+)'[^}]*?weight:\s*([0-9]+(?:\.[0-9]+)?)", m.group(1))
    ]
    assert ts_factors == py_factors
    assert abs(sum(w for _, w in ts_factors) - 100.0) < 1e-6

    # Also verify Benter & win-odds constants match factor_weights.json & pricing.py
    assert float(wcfg["benter_a"]) == DEFAULT_BENTER_A
    assert float(wcfg["benter_b"]) == DEFAULT_BENTER_B
    assert float(wcfg["benter_composite_center"]) == DEFAULT_BENTER_COMPOSITE_CENTER
    assert float(wcfg["benter_composite_scale"]) == DEFAULT_BENTER_COMPOSITE_SCALE
    assert float(wcfg["min_win_odds"]) == MIN_WIN_ODDS
    assert float(wcfg["max_win_odds"]) == MAX_WIN_ODDS_V1_2


@pytest.mark.parametrize("scenario", _load_golden()["scenarios"], ids=lambda s: s["id"])
def test_pricing_py_matches_golden_parity_fixture(scenario: Dict[str, Any]):
    """Python pricing.py must reproduce every scenario in the shared golden fixture exactly."""
    wcfg = load_factor_weights()
    active_runners: List[Dict[str, Any]] = [
        {
            "runner_number": r["runner_number"],
            "name": r["name"],
            "barrier": r["runner_number"],
            "jockey": f"J{r['runner_number']}",
            "trainer": f"T{r['runner_number']}",
            "composite_score": r["composite_score"],
            "live_win": r["live_win"],
            "opening_win": r["opening_win"],
            "is_scratched": False,
            "market_fluc": {"direction": "Steady", "fluc_pct": 0.0},
        }
        for r in scenario["input_runners"]
        if not r.get("is_scratched")
    ]
    race = {"race_id": scenario["id"], "scored_runners": active_runners}
    priced = price_and_generate_bets(race, weights_cfg=wcfg)

    expected = scenario["expected"]
    actual_runners = race["scored_runners"]
    assert len(actual_runners) == len(expected["runners"])

    for act, exp in zip(actual_runners, expected["runners"]):
        assert act["rank"] == exp["rank"]
        assert act["runner_number"] == exp["runner_number"]
        assert act["rated_price"] == exp["rated_price"]
        assert act["is_value_overlay"] is exp["is_value_overlay"]
        assert act["edge_pct"] == exp["edge_pct"]
        for k in ("win", "top2", "top3", "top4", "top10"):
            assert abs(act["probabilities"][k] - exp["probabilities"][k]) <= 1e-4

    ws = priced["win_selection"]
    assert bool(ws["skipped"]) is expected["win_selection_skipped"]
    assert ws["skip_badge"] == expected["win_selection_skip_badge"]
    assert bool(ws["is_value_overlay"]) is expected["win_selection_is_value_overlay"]
