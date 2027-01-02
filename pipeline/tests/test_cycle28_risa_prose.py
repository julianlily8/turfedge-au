from __future__ import annotations

from pipeline.src.engine.gemini_batch import expand_risa_track_codes_in_prose, sanitize_race_preview
from pipeline.src.engine.settlement import settle_race


def test_risa_track_code_expansion_in_gemini_prose() -> None:
    assert expand_risa_track_codes_in_prose("Arrives off a sharp NHIL victory over 1150m.") == (
        "Arrives off a sharp Nhill victory over 1150m."
    )
    assert expand_risa_track_codes_in_prose("Ran well at MUBR before placing at MRPK and MORP.") == (
        "Ran well at Murray Bridge before placing at Morphettville Parks and Morphettville."
    )
    # Cycle 28.5: remaining SA/VIC/NSW/QLD RISA codes + Sandown Hillside/Lakeside preserved
    assert expand_risa_track_codes_in_prose(
        "Placed at OAKB, SBYN, BORD, NARA, CAUH, SAND, SANH, SANL, TWBI, DALB, MREE, KCOY and CHIN."
    ) == (
        "Placed at Oakbank, Strathalbyn, Bordertown, Naracoorte, Caulfield Heath, Sandown, "
        "Sandown Hillside, Sandown Lakeside, Toowoomba Inner, Dalby, Moree, Kilcoy and Chinchilla."
    )
    # sanitize_race_preview expands standalone RISA codes automatically
    cleaned = sanitize_race_preview(
        "#1 By Hand arrives off a crisp NHIL victory and drops in weight after placing at MUBR last month."
    )
    assert cleaned is not None
    assert "Nhill victory" in cleaned
    assert "Murray Bridge" in cleaned
    assert "NHIL" not in cleaned
    assert "MUBR" not in cleaned


def test_settlement_persists_win_silk_url_for_results_ledger() -> None:
    race = {
        "race_id": "2027-01-02_toowoomba_r7",
        "date": "2027-01-02",
        "model_version": "v2.0",
        "pricing_mode": "convex_log_pool",
        "meeting_slug": "toowoomba",
        "meeting_name": "Toowoomba",
        "state": "QLD",
        "tier": "Provincial",
        "race_number": 7,
        "name": "BM62 Handicap",
        "distance": 1300,
        "distance_band": "Middle",
        "track_condition": "Good 4",
        "track_condition_band": "Good",
        "scored_runners": [
            {
                "runner_number": 3,
                "name": "Silk Star",
                "silk_url": "https://cdn.example/silks/silk-star-3.png",
                "live_win": 3.5,
                "opening_win": 4.0,
                "rated_price": 3.0,
                "is_scratched": False,
                "audit_23pt": [],
            }
        ],
        "win_selection": {
            "runner_number": 3,
            "name": "Silk Star",
            "live_price": 3.5,
            "opening_price": 4.0,
            "rated_price": 3.0,
            "is_value_overlay": True,
        },
        "exotics": {},
    }
    settled = settle_race(
        race,
        results=[{"position": 1, "runner_number": 3, "name": "Silk Star", "margin_length": 0.5}],
        dividends={"best_tote_win": {"3": 3.6}},
        final_sp_by_runner={"3": 3.5},
        compute_shadow_v1=False,
    )
    assert settled["win_silk_url"] == "https://cdn.example/silks/silk-star-3.png"
    assert settled["win_all"]["silk_url"] == "https://cdn.example/silks/silk-star-3.png"

