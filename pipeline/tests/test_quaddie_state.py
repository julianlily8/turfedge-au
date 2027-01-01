"""Focused pytest suite for OPP-14: additive `state` field on `quaddie_doc`."""

from pipeline.src.engine.settlement import settle_meeting_quaddie


def _make_leg_races(state=None):
    races = []
    for i in range(4):
        r = {
            "race_id": f"2026-12-31_flem_r{i + 5}",
            "date": "2026-12-31",
            "meeting_slug": "flemington",
            "meeting_name": "Flemington",
            "race_number": i + 5,
            "status": "Final",
            "results": [{"runner_number": 1, "position": 1}],
            "dividends": {"quaddie": 42.5} if i == 3 else {},
            "scored_runners": [{"runner_number": 1, "name": f"Winner {i+1}", "is_scratched": False}],
        }
        if state is not None:
            r["state"] = state
        races.append(r)
    return races


def _make_meeting(state=None):
    m = {
        "date": "2026-12-31",
        "meeting_slug": "flemington",
        "name": "Flemington",
        "display_name": "Flemington",
        "model_version": "v1.2",
        "tier": "Metro",
        "track_condition": "Good 4",
        "track_condition_band": "Good",
        "quaddie_ticket": {
            "unit_stake": 10.0,
            "combinations": 1,
            "flexi_pct": 1000.0,
            "display": "1 / 1 / 1 / 1",
            "legs": [
                {"race_id": f"2026-12-31_flem_r{i + 5}", "race_number": i + 5, "runner_numbers": [1]}
                for i in range(4)
            ],
        },
    }
    if state is not None:
        m["state"] = state
    return m


def test_quaddie_doc_persists_meeting_state_without_altering_payout():
    q_doc = settle_meeting_quaddie(_make_meeting(state="vic"), _make_leg_races(state="VIC"))
    assert q_doc is not None
    assert q_doc["kind"] == "meeting_multis"
    assert q_doc["state"] == "VIC"
    assert q_doc["quaddie"]["won"] is True
    assert q_doc["quaddie"]["return"] == 425.0
    assert q_doc["quaddie"]["profit"] == 415.0


def test_quaddie_doc_falls_back_to_race_state_and_handles_missing_state_cleanly():
    q_from_race = settle_meeting_quaddie(_make_meeting(state=None), _make_leg_races(state="nsw"))
    assert q_from_race is not None
    assert q_from_race["state"] == "NSW"
    assert q_from_race["quaddie"]["profit"] == 415.0

    q_missing = settle_meeting_quaddie(_make_meeting(state=None), _make_leg_races(state=None))
    assert q_missing is not None
    assert q_missing["state"] == ""
    assert q_missing["quaddie"]["profit"] == 415.0
