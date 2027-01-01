"""Focused unit tests for Cycle 18 forward gear bracket sanitization in ladbrokes.py."""

from pipeline.src.sources.ladbrokes import sanitize_gear_label


def test_sanitize_gear_label_strips_brackets_and_quotes_cleanly():
    assert sanitize_gear_label("[Tongue Tie]") == "Tongue Tie"
    assert sanitize_gear_label("[Blinkers, Tongue Tie]") == "Blinkers, Tongue Tie"
    assert sanitize_gear_label("['Blinkers', 'Tongue Tie']") == "Blinkers, Tongue Tie"
    assert sanitize_gear_label('["Ear Muffs", "Nose Roll"]') == "Ear Muffs, Nose Roll"
    assert sanitize_gear_label("[Tongue Tie], [Blinkers FIRST TIME]") == "Tongue Tie, Blinkers FIRST TIME"


def test_sanitize_gear_label_handles_lists_clean_strings_and_empty_inputs():
    assert sanitize_gear_label(["Blinkers", "Tongue Tie"]) == "Blinkers, Tongue Tie"
    assert sanitize_gear_label(["[Tongue Tie]", "Blinkers FIRST TIME"]) == "Tongue Tie, Blinkers FIRST TIME"
    assert sanitize_gear_label("Blinkers FIRST TIME") == "Blinkers FIRST TIME"
    assert sanitize_gear_label("  Tongue Tie, Norton Bit  ") == "Tongue Tie, Norton Bit"
    assert sanitize_gear_label(None) == ""
    assert sanitize_gear_label("") == ""
    assert sanitize_gear_label("[]") == ""
    assert sanitize_gear_label([]) == ""
    assert sanitize_gear_label({}) == ""
