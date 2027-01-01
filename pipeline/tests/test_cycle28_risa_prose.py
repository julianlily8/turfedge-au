from __future__ import annotations

from pipeline.src.engine.gemini_batch import expand_risa_track_codes_in_prose, sanitize_race_preview


def test_risa_track_code_expansion_in_gemini_prose() -> None:
    assert expand_risa_track_codes_in_prose("Arrives off a sharp NHIL victory over 1150m.") == (
        "Arrives off a sharp Nhill victory over 1150m."
    )
    assert expand_risa_track_codes_in_prose("Ran well at MUBR before placing at MRPK and MORP.") == (
        "Ran well at Murray Bridge before placing at Morphettville Parks and Morphettville."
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
