from __future__ import annotations

from typing import Any, Dict, List

from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, build_preview_top4_runners


def _make_runner(rn: int, name: str, p_win: float, live_win: float) -> Dict[str, Any]:
    return {
        "runner_number": rn,
        "name": name,
        "barrier": rn,
        "sex": "G",
        "live_win": live_win,
        "opening_win": live_win,
        "rated_price": round(1.0 / p_win, 2),
        "probabilities": {"win": p_win},
        "composite_score": 55.0,
        "is_scratched": False,
        "audit_23pt": [],
    }


def test_build_preview_top4_runners_aligns_v20_top_pick_first_and_preserves_v12() -> None:
    # MB R1 shape: p_model order is 6-11-7-4-1, win_selection is #1 By Hand -> v2.0 Top 4 becomes 1-6-11-7
    mb_r1_runners: List[Dict[str, Any]] = [
        _make_runner(6, "Short Fav", 0.30, 2.8),
        _make_runner(11, "Second Model", 0.20, 4.5),
        _make_runner(7, "Third Model", 0.14, 6.5),
        _make_runner(4, "Fourth Model", 0.11, 8.5),
        _make_runner(1, "By Hand", 0.09, 10.0),
    ]
    v20_race = {
        "race_id": "2027-01-01_murray-bridge_r1",
        "date": "2027-01-01",
        "model_version": "v2.0",
        "pricing_mode": "convex_log_pool",
        "scored_runners": mb_r1_runners,
        "win_selection": {"runner_number": 1, "name": "By Hand", "skipped": False, "unit_stake": 10.0},
    }
    top4_v20, extra_v20 = build_preview_top4_runners(v20_race)
    assert [r["runner_number"] for r in top4_v20] == [1, 6, 11, 7]
    assert extra_v20 is None

    # Archived v1.2 race MUST remain pure p_model order (6-11-7-4) with outside win_selection as extra
    v12_race = {
        "race_id": "2026-12-31_flemington_r1",
        "date": "2026-12-31",
        "model_version": "v1.2",
        "pricing_mode": "benter_log_pool",
        "scored_runners": mb_r1_runners,
        "win_selection": {"runner_number": 1, "name": "By Hand", "skipped": False, "unit_stake": 10.0},
    }
    top4_v12, extra_v12 = build_preview_top4_runners(v12_race)
    assert [r["runner_number"] for r in top4_v12] == [6, 11, 7, 4]
    assert extra_v12 is not None and extra_v12["runner_number"] == 1


def test_generate_post_pricing_previews_places_v20_top_pick_in_slot1_without_redundant_extra(monkeypatch) -> None:
    captured_payloads: List[List[Dict[str, Any]]] = []

    analyzer = GeminiBatchAnalyzer(api_key="test-key")
    monkeypatch.setattr(analyzer, "_create_client", lambda genai, types, timeout_ms=None: object())

    def _fake_prompt(meeting_name, compact_payload, used_meeting_openers=None):
        captured_payloads.append(compact_payload)
        return "PROMPT"

    monkeypatch.setattr(analyzer, "_build_post_pricing_preview_prompt", _fake_prompt)
    monkeypatch.setattr(
        analyzer,
        "_call_gemini_with_retry",
        lambda client, types, prompt: {
            "previews": [
                {
                    "race_id": "2027-01-01_murray-bridge_r1",
                    "race_preview": (
                        "#1 By Hand maps ideally to strike from barrier 1. "
                        "#6 Short Fav chases closely off a last-start placing. "
                        "#11 Second Model stays firmly in calculations, while #7 Third Model completes the quartet."
                    ),
                }
            ]
        },
    )

    race = {
        "race_id": "2027-01-01_murray-bridge_r1",
        "date": "2027-01-01",
        "race_number": 1,
        "name": "Maiden",
        "distance": 1200,
        "track_condition": "Good 4",
        "model_version": "v2.0",
        "pricing_mode": "convex_log_pool",
        "scored_runners": [
            _make_runner(6, "Short Fav", 0.30, 2.8),
            _make_runner(11, "Second Model", 0.20, 4.5),
            _make_runner(7, "Third Model", 0.14, 6.5),
            _make_runner(4, "Fourth Model", 0.11, 8.5),
            _make_runner(1, "By Hand", 0.09, 10.0),
        ],
        "win_selection": {"runner_number": 1, "name": "By Hand", "skipped": False, "unit_stake": 10.0},
    }
    res = analyzer.generate_post_pricing_previews("Murray Bridge", [race])
    assert res["previews_valid"] == 1
    assert race["race_preview"].startswith("#1 By Hand")
    assert len(captured_payloads) == 1
    item = captured_payloads[0][0]
    assert "value_top_pick" not in item
    assert [c["token"] for c in item["locked_top4_in_order"]] == [
        "#1 By Hand",
        "#6 Short Fav",
        "#11 Second Model",
        "#7 Third Model",
    ]
    assert item["locked_top4_in_order"][0]["is_top_selection"] is True
    assert item["locked_top4_in_order"][0]["role"] == "top_pick"
