from __future__ import annotations

from unittest.mock import MagicMock, patch

from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.engine.pricing import SRM_CORRELATION_HAIRCUT, build_meeting_quaddie, price_and_generate_bets
from pipeline.src.engine.scorer_23pt import NEUTRAL_SCORE, NO_DATA_LABEL, compute_market_fluc, score_race_23pt
from pipeline.src.engine.settlement import settle_race
from pipeline.src.http_client import PoliteHttpClient


def _sample_race(field_size: int = 9):
    runners = []
    for i in range(1, field_size + 1):
        runners.append(
            {
                "runner_number": i,
                "name": f"Runner {i}",
                "barrier": i,
                "is_scratched": False,
                "jockey": "James McDonald" if i == 1 else f"Jockey {i}",
                "trainer": "Chris Waller" if i == 1 else f"Trainer {i}",
                "apprentice_claim_kg": 2.0 if i == 2 else 0.0,
                "weight_allocated": 58.0,
                "weight_carried": 56.0 if i == 2 else 58.0,
                "gear": "Blinkers First Time" if i == 1 else "",
                "sire": "I Am Invincible" if i == 1 else "Savabeel",
                "dam": "Test Dam",
                "prize_money": 250000 if i == 1 else 40000,
                "last_twenty_starts": "x1121" if i == 1 else "54678",
                "opening_win": 5.0 if i == 1 else 10.0 + i,
                "live_win": 4.2 if i == 1 else 12.0 + i,
                "live_place": 1.8 if i == 1 else 3.5,
                "speedmap_label": "On-Pace" if i <= 2 else "Backmarker",
                "settling_lengths": 2.0 if i <= 2 else 8.0,
                "form_comment": "",
                "stewards_notes": [],
                "vet_notes": [],
                "trial_runs": [],
                "past_performances": [],
                "jockey_past_performances": [],
            }
        )
    return {
        "race_id": "test-race-1",
        "date": "2026-11-25",
        "meeting_slug": "randwick",
        "meeting_name": "Royal Randwick",
        "tier": "Metro",
        "race_number": 1,
        "name": "Test Sprint 1200m",
        "distance": 1200,
        "distance_band": "Sprint",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "rail_position": "True",
        "race_comment": "",
        "prize_money": 120000,
        "runners": runners,
    }


def test_ladbrokes_headers_and_min_delay():
    client = PoliteHttpClient(min_delay_seconds=1.0)  # enforced floor is 3.0s
    assert client.min_delay_seconds == 3.0
    headers = client._build_headers("https://api.ladbrokes.com.au/affiliates/v1/racing/meetings")
    assert "From" in headers and "@" in headers["From"]
    assert "X-Partner" in headers
    assert "TurfEdgeAU" in headers["User-Agent"]


def test_market_fluc_calculation():
    firmer = compute_market_fluc(opening_win=5.0, live_win=3.5)
    assert firmer["direction"] == "Firmer"
    assert firmer["implied_prob_delta_pct"] > 0
    assert firmer["fluc_pct"] > 0

    drifter = compute_market_fluc(opening_win=3.0, live_win=5.0)
    assert drifter["direction"] == "Drifter"
    assert drifter["implied_prob_delta_pct"] < 0


def test_strict_neutral_fallback_and_anti_hallucination_guard():
    race = _sample_race()
    # Set Runner 1 as an unraced debutant with zero starts/cadence to test strict 5.0 lock on all 6 qualitative/text factors
    race["runners"][0]["last_twenty_starts"] = ""
    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    scored = score_race_23pt(race, track_meta, weather)
    assert len(scored) == 9
    assert len(scored[0]["audit_23pt"]) == 25

    # Verify missing text fields on debutant Runner 1 are strictly 5.0 / "No data available"
    r1_init = next(r for r in scored if r["runner_number"] == 1)
    audit_map = {a["key"]: a for a in r1_init["audit_23pt"]}
    for key in ("recent_trials", "injury_history", "stewards_comments", "trainer_jockey_commentary", "youtube_transcripts", "turf_press_intel"):
        assert audit_map[key]["score"] == NEUTRAL_SCORE
        assert audit_map[key]["reason"] == NO_DATA_LABEL
        assert audit_map[key]["has_data"] is False

    # Verify Gemini anti-hallucination guard blocks fabricated overrides on missing fields
    race["scored_runners"] = scored
    analyzer = GeminiBatchAnalyzer(api_key="dummy")
    hallucinated_ai = {
        "race_id": "test-race-1",
        "runners": [
            {
                "runner_number": 1,
                "summary_note": "Strong sprint profile",
                "factor_overrides": {
                    "stewards_comments": {"score": 9.5, "reason": "Fabricated stewards quote"},
                    "injury_history": {"score": 1.0, "reason": "Fabricated tendon tear"},
                    "trainer_jockey_commentary": {"score": 9.0, "reason": "Fabricated trainer quote"},
                },
            }
        ],
    }
    analyzer._apply_validated_overrides(race, hallucinated_ai, youtube_transcript="")
    r1 = next(r for r in race["scored_runners"] if r["runner_number"] == 1)
    r1_map = {a["key"]: a for a in r1["audit_23pt"]}
    assert r1_map["stewards_comments"]["score"] == NEUTRAL_SCORE
    assert r1_map["stewards_comments"]["reason"] == NO_DATA_LABEL
    assert r1_map["injury_history"]["score"] == NEUTRAL_SCORE
    assert r1_map["trainer_jockey_commentary"]["reason"] == NO_DATA_LABEL


def test_pricing_overlay_harville_and_srm_haircut():
    race = _sample_race()
    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race["scored_runners"] = score_race_23pt(race, track_meta, weather)

    # Set live_win artificially high on top runner to verify strict Value Overlay trigger (legacy v1.0 pricing + SRMs)
    from pipeline.src.engine.scorer_23pt import load_factor_weights_v1

    race["scored_runners"][0]["live_win"] = 8.0
    pricing = price_and_generate_bets(race, weights_cfg=load_factor_weights_v1())

    ws = pricing["win_selection"]
    assert ws["is_value_overlay"] is (ws["live_price"] > ws["rated_price"])
    assert ws["is_value_overlay"] is True

    # Monotonicity of Harville probabilities: win <= top2 <= top3 <= top4 <= top10
    for entry in pricing["top_10"]:
        p = entry["probabilities"]
        assert p["win"] <= p["top2"] <= p["top3"] <= p["top4"] <= p["top10"]

    # Verify progressive SRM correlation haircuts (2L: 0.75x, 3L: 0.68x, 4L: 0.62x)
    from pipeline.src.engine.pricing import SRM_HAIRCUT_BY_LEGS

    assert len(pricing["srm_combos"]) == 3
    for srm in pricing["srm_combos"]:
        assert srm["haircut_factor"] == SRM_HAIRCUT_BY_LEGS[srm["leg_count"]]
        assert srm["estimated_odds"] <= srm["raw_harville_odds"]


def test_settlement_math_and_srm_haircut():
    race = _sample_race()
    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race["scored_runners"] = score_race_23pt(race, track_meta, weather)
    race["scored_runners"][0]["live_win"] = 6.0
    pricing = price_and_generate_bets(race)
    race.update(pricing)

    top_nums = [r["runner_number"] for r in race["top_10"][:4]]
    results = [
        {"position": 1, "runner_number": top_nums[0], "name": f"Runner {top_nums[0]}", "barrier": 1, "margin_length": 0.0},
        {"position": 2, "runner_number": top_nums[1], "name": f"Runner {top_nums[1]}", "barrier": 2, "margin_length": 0.5},
        {"position": 3, "runner_number": top_nums[2], "name": f"Runner {top_nums[2]}", "barrier": 3, "margin_length": 1.0},
        {"position": 4, "runner_number": top_nums[3], "name": f"Runner {top_nums[3]}", "barrier": 4, "margin_length": 1.5},
    ]
    dividends = {
        "best_tote_win": {str(top_nums[0]): 5.5},
        "exacta": 18.0,
        "trifecta": 85.0,
        "first4": 240.0,
    }
    bsp = {f"runner{top_nums[0]}": {"win_bsp": 6.2, "place_bsp": 2.1}}
    settled = settle_race(race, results, dividends, bsp_lookup=bsp)

    assert settled["win_all"]["won"] is True
    assert settled["win_all"]["return"] == 55.0
    assert settled["win_all"]["profit"] == 45.0
    assert settled["win_all"]["betfair_bsp"] == 6.2
    assert settled["win_overlay"]["won"] is True
    assert settled["exacta"]["won"] is True
    assert settled["trifecta"]["won"] is True
    assert settled["first4"]["won"] is True
    assert all(s["won"] is True for s in settled["srm"])
    expected_hc = {2: 0.75, 3: 0.68, 4: 0.62}
    assert all(s["haircut_factor"] == expected_hc[s["leg_count"]] for s in settled["srm"])


def test_go_timestamp_parsing_and_betfair_403_resilience():
    from datetime import datetime, timezone
    import requests
    from pipeline.src.jobs.pre_jump_analyze import _minutes_until_jump
    from pipeline.src.jobs.post_race_settle import _race_has_jumped
    from pipeline.src.sources.betfair_bsp import BetfairBspSource

    now = datetime(2026, 11, 25, 3, 40, 0, tzinfo=timezone.utc)
    # Ladbrokes Go-formatted UTC string
    mins = _minutes_until_jump("2026-11-25 04:05:00 +0000 UTC", now)
    assert mins == 25.0
    assert _race_has_jumped("2026-11-25 03:30:00 +0000 UTC", now) is True
    assert _race_has_jumped("2026-11-25 04:05:00 +0000 UTC", now) is False

    # Betfair 403 Forbidden (unpublished CSV or geo-block) must degrade gracefully to {}
    mock_http = MagicMock()
    mock_http.get_text.side_effect = requests.HTTPError("403 Client Error: Forbidden")
    bf = BetfairBspSource(mock_http)
    assert bf.fetch_daily_bsp("2026-11-25") == {}


def test_first_four_dividend_parsing_and_scratched_voiding():
    from pipeline.src.sources.ladbrokes import LadbrokesSource

    # Verify all First 4 / First Four / Superfecta dividend naming variants
    divs = LadbrokesSource._parse_dividends(
        [
            {"product_name": "First Four", "dividend": 148.1},
            {"product_name": "FIRST_4", "dividend": 152.5},
            {"product_name": "SUPERFECTA", "dividend": 140.0},
            {"product_name": "Exacta", "dividend": 20.3},
            {"product_name": "Trifecta", "dividend": 51.4},
            {"product_name": "Quadrella", "dividend": 420.0},
        ]
    )
    assert divs["first4"] == 152.5
    assert divs["exacta"] == 20.3
    assert divs["trifecta"] == 51.4
    assert divs["quaddie"] == 420.0

    # Verify scratched / missing-position runner voids Win + affected SRM legs ($0 stake / $0 return)
    race = _sample_race()
    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race["scored_runners"] = score_race_23pt(race, track_meta, weather)
    race.update(price_and_generate_bets(race))

    top_num = race["win_selection"]["runner_number"]
    other_nums = [r["runner_number"] for r in race["scored_runners"] if r["runner_number"] != top_num]
    # Top selection scratched (absent from results)
    results = [
        {"position": idx + 1, "runner_number": rn, "name": f"Runner {rn}", "barrier": idx + 1, "margin_length": idx * 0.5}
        for idx, rn in enumerate(other_nums)
    ]
    settled = settle_race(race, results, divs, scratched_numbers={top_num})
    assert settled["win_all"]["void"] is True
    assert settled["win_all"]["scratched"] is True
    assert settled["win_all"]["stake"] == 0.0
    assert settled["win_all"]["return"] == 0.0
    assert settled["win_all"]["profit"] == 0.0
    # Every SRM combo includes top_num as leg 1, so all must be voided
    assert all(s["void"] is True and s["stake"] == 0.0 and s["profit"] == 0.0 for s in settled["srm"])


def test_exotic_field_size_short_fav_and_harville_return_gates():
    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    # 1) Small 5-runner field -> all 3 exotics skipped by field-size gate
    small_race = _sample_race(field_size=5)
    small_race["scored_runners"] = score_race_23pt(small_race, track_meta, weather)
    p_small = price_and_generate_bets(small_race)
    assert p_small["exotics"]["exacta"]["skipped"] is True
    assert p_small["exotics"]["trifecta"]["skipped"] is True
    assert p_small["exotics"]["first4"]["skipped"] is True

    # 2) Standard 9-runner field (fav >= $2.30) -> 4 / 18 / 24 combos
    std_race = _sample_race(field_size=9)
    std_race["scored_runners"] = score_race_23pt(std_race, track_meta, weather)
    p_std = price_and_generate_bets(std_race)
    assert p_std["exotics"]["exacta"]["combinations"] == 4
    assert p_std["exotics"]["trifecta"]["combinations"] == 18
    assert p_std["exotics"]["first4"]["combinations"] == 24
    assert p_std["exotics"]["exacta"]["skipped"] is False

    # 3) Dominant short-priced favourite (< $2.30) in 9-runner field -> 2 / 6 / 8 banker combos
    short_race = _sample_race(field_size=9)
    short_race["runners"][0]["live_win"] = 1.20
    short_race["runners"][0]["opening_win"] = 1.40
    short_race["runners"][1]["live_win"] = 2.40
    short_race["runners"][1]["opening_win"] = 2.60
    for r in short_race["runners"][2:]:
        r["live_win"] = 41.0
        r["opening_win"] = 41.0
    short_race["scored_runners"] = score_race_23pt(short_race, track_meta, weather)
    p_short = price_and_generate_bets(short_race)
    assert p_short["exotics"]["exacta"]["combinations"] == 2
    assert p_short["exotics"]["trifecta"]["combinations"] == 6
    assert p_short["exotics"]["first4"]["combinations"] == 8
    # Exacta on $1.20 -> $2.40 against $41 outsiders has est $1 official div < $10.00 -> must be skipped!
    assert p_short["exotics"]["exacta"]["skipped"] is True
    assert p_short["exotics"]["exacta"]["est_anchor_div"] < 10.00
    assert "Est. $1 div" in p_short["exotics"]["exacta"]["skip_reason"]

    # Skipped exacta must NOT be staked or settled in settlement.py
    short_race.update(p_short)
    top_nums = [r["runner_number"] for r in short_race["top_10"][:4]]
    results = [
        {"position": idx + 1, "runner_number": rn, "name": f"Runner {rn}", "barrier": idx + 1, "margin_length": idx * 0.5}
        for idx, rn in enumerate(top_nums)
    ]
    settled = settle_race(short_race, results, {"best_tote_win": {str(top_nums[0]): 1.4}, "exacta": 3.2})
    assert settled["exacta"] is None


def test_youtube_xml_feed_discovery_and_runner_snippet_extraction():
    from datetime import datetime, timezone
    from pipeline.src.sources.youtube_feed import (
        extract_runner_relevant_snippets,
        match_videos_to_meeting,
        parse_youtube_atom_feed,
    )

    sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <yt:videoId>vidFreshHaw1</yt:videoId>
        <title>Hawkesbury Full Preview &amp; Best Bets | Thursday Racing</title>
        <published>2026-11-25T22:00:00+00:00</published>
      </entry>
      <entry>
        <yt:videoId>vidStaleHaw2</yt:videoId>
        <title>Hawkesbury Old Preview From Last Week</title>
        <published>2026-11-20T05:00:00+00:00</published>
      </entry>
      <entry>
        <yt:videoId>vidFreshFlem</yt:videoId>
        <title>Flemington Track Walk and Quaddie Tips</title>
        <published>2026-11-25T18:30:00+00:00</published>
      </entry>
    </feed>"""

    now = datetime(2026, 11, 26, 0, 0, 0, tzinfo=timezone.utc)
    recent = parse_youtube_atom_feed(sample_xml, "Racing.com", now_utc=now, lookback_hours=36)
    assert len(recent) == 2
    assert {v["video_id"] for v in recent} == {"vidFreshHaw1", "vidFreshFlem"}

    matched = match_videos_to_meeting(recent, "Hawkesbury", aliases=["Hawkesbury"])
    assert len(matched) == 1
    assert matched[0]["video_id"] == "vidFreshHaw1"

    long_transcript = ("intro chatter " * 200) + "In Race 3 we really love Harbour Sovereign off a sharp trial. " + ("outro filler " * 200)
    snippet = extract_runner_relevant_snippets(long_transcript, ["Harbour Sovereign"], max_total_chars=400)
    assert "Harbour Sovereign" in snippet
    assert len(snippet) <= 400

    # Strict upper_bound_utc cutoff must exclude videos published after Race 1 cutoff
    from pipeline.src.jobs.rebuild_date_blind import scrub_event_blind

    cutoff = datetime(2026, 11, 25, 1, 0, 0, tzinfo=timezone.utc)
    pre_cutoff = parse_youtube_atom_feed(sample_xml, "Racing.com", lookback_hours=60, upper_bound_utc=cutoff)
    assert pre_cutoff == []  # All entries in sample_xml were after 2026-11-25T01:00:00Z or >60h old

    dirty_ev = {
        "status": "Final",
        "results": [{"position": 1, "runner_number": 1}],
        "dividends": {"exacta": 12.5},
        "race_comment": "Runner 1 won easily.",
        "runners": [
            {"runner_number": 1, "name": "Test Horse", "finishing_position": 1, "margin": 0.0, "form_comment": "Won by 2L"}
        ],
    }
    clean = scrub_event_blind(dirty_ev)
    assert clean["status"] == "Open"
    assert clean["results"] == []
    assert clean["dividends"] == {}
    assert clean["race_comment"] == ""
    assert "finishing_position" not in clean["runners"][0]
    assert "margin" not in clean["runners"][0]
    assert clean["runners"][0]["form_comment"] == ""


def test_progressive_bias_free_current_meeting_bias():
    from pipeline.src.engine.scorer_23pt import apply_progressive_meeting_bias

    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    r1 = _sample_race(field_size=8)
    r1["race_number"] = 1
    r1["scored_runners"] = score_race_23pt(r1, track_meta, weather)
    r1["results"] = [{"position": 1, "runner_number": 1, "barrier": 1, "name": "Runner 1"}]

    r2 = _sample_race(field_size=8)
    r2["race_number"] = 2
    r2["scored_runners"] = score_race_23pt(r2, track_meta, weather)
    r2["results"] = [{"position": 1, "runner_number": 2, "barrier": 2, "name": "Runner 2"}]

    r3 = _sample_race(field_size=8)
    r3["race_number"] = 3
    r3["scored_runners"] = score_race_23pt(r3, track_meta, weather)
    r3["results"] = [{"position": 1, "runner_number": 8, "barrier": 8, "name": "Runner 8"}]

    # Race 1 must ignore R1, R2, R3 -> stays neutral 5.0 (sample_size=0)
    b1 = apply_progressive_meeting_bias(r1, [r1, r2, r3])
    assert b1["sample_size"] == 0
    f4_r1 = next(a for a in r1["scored_runners"][0]["audit_23pt"] if a["key"] == "current_meeting_bias")
    assert f4_r1["score"] == NEUTRAL_SCORE
    assert f4_r1["has_data"] is False

    # Race 2 must ONLY use Race 1 (sample_size=1)
    b2 = apply_progressive_meeting_bias(r2, [r1, r2, r3])
    assert b2["sample_size"] == 1

    # Race 3 must ONLY use Race 1 & Race 2 (sample_size=2, never Race 3's own result!)
    b3 = apply_progressive_meeting_bias(r3, [r1, r2, r3])
    assert b3["sample_size"] == 2
    assert b3["pace_bias"] == "On-Pace"
    assert b3["barrier_bias"] == "Inside"
    f4_r3_onpace = next(
        a for r in r3["scored_runners"] if r["runner_number"] == 1
        for a in r["audit_23pt"] if a["key"] == "current_meeting_bias"
    )
    assert f4_r3_onpace["has_data"] is True
    assert f4_r3_onpace["score"] > 5.0


def test_nsw_freefields_parsers_and_general_youtube_matching():
    from pipeline.src.engine.scorer_23pt import attach_enrichment_to_runners
    from pipeline.src.sources.nsw_freefields import (
        parse_ladbrokes_blog_notes,
        parse_pre_stewards_html,
        parse_trial_results_html,
    )
    from pipeline.src.sources.youtube_feed import count_runner_mentions, match_general_preview_videos

    pre_stew_html = """
    <table>
      <tr><td>1</td><td>RUNNER 1</td><td>14/11/2026</td><td>Gosford</td><td>Held up at the 300m and raced wide without cover.</td></tr>
      <tr><td>2</td><td>RUNNER 2</td><td>10/11/2026</td><td>Wyong</td><td>Post-race vet exam revealed lame in near foreleg; veterinary clearance required.</td></tr>
      <tr><td>3</td><td>RUNNER 3</td><td>26/11/2026</td><td>Hawkesbury</td><td>Post-race incident on target date should be filtered by cutoff.</td></tr>
    </table>
    """
    stew_map = parse_pre_stewards_html(pre_stew_html, cutoff_date_str="2026-11-26")
    assert "runner1" in stew_map and len(stew_map["runner1"]["stewards_notes"]) == 1
    assert "runner2" in stew_map and len(stew_map["runner2"]["vet_notes"]) == 1
    assert "runner3" not in stew_map  # Strictly filtered out by cutoff date

    trial_html = """
    <table>
      <tr><td></td><td>1</td><td>4</td><td>RUNNER 1</td><td>Chris Waller</td><td>James McDonald</td><td>0</td><td>0</td></tr>
      <tr><td></td><td>2</td><td>6</td><td>RUNNER 2</td><td>Ciaron Maher</td><td>Tyler Schiller</td><td>1.25</td><td>0</td></tr>
    </table>
    """
    trials_map = parse_trial_results_html(trial_html, venue="Warwick Farm", trial_date_str="2026-11-24")
    assert trials_map["runner1"][0]["position"] == 1
    assert trials_map["runner2"][0]["margin"] == 1.25

    blog_html = "<p>Runner 1 trialled up sharply at Warwick Farm and looks ready to fire first-up.</p>"
    blog_map = parse_ladbrokes_blog_notes(blog_html, ["Runner 1", "Runner 2"])
    assert "runner1" in blog_map and "runner2" not in blog_map

    # Attach to sample race and confirm recent_trials, stewards_comments, and injury_history flip LIVE
    race = _sample_race(field_size=8)
    attach_enrichment_to_runners(
        race["runners"],
        trials_by_horse=trials_map,
        pre_stewards_by_horse=stew_map,
        blog_notes_by_horse=blog_map,
        nsw_freefields_checked=True,
    )
    track_meta = {"name": "Royal Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    scored = score_race_23pt(race, track_meta, weather)
    r1 = next(r for r in scored if r["runner_number"] == 1)
    r2 = next(r for r in scored if r["runner_number"] == 2)
    r1_aud = {a["key"]: a for a in r1["audit_23pt"]}
    r2_aud = {a["key"]: a for a in r2["audit_23pt"]}

    assert r1_aud["recent_trials"]["has_data"] is True and r1_aud["recent_trials"]["score"] > 7.5
    assert r1_aud["stewards_comments"]["has_data"] is True and r1_aud["stewards_comments"]["score"] > 6.5
    assert r1_aud["injury_history"]["has_data"] is True and r1_aud["injury_history"]["score"] == 5.4
    assert r2_aud["injury_history"]["has_data"] is True and r2_aud["injury_history"]["score"] < 4.0

    # General YouTube preview matching
    vids = [{"video_id": "g1", "title": "Thursday Best Bets & Racing Preview", "channel": "Punters"}]
    cands = match_general_preview_videos(vids, ["best bets", "racing preview"])
    assert len(cands) == 1
    assert count_runner_mentions("We love Stonecrest in R1 and Outta Line in R2.", ["Stonecrest", "Outta Line", "Other"]) == 2


def test_youtube_media_description_fallback_when_captions_ip_blocked(monkeypatch):
    from datetime import datetime, timezone
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.http_client import PoliteHttpClient
    from pipeline.src.sources import youtube_feed
    from pipeline.src.sources.youtube_feed import YouTubeFeedDiscovery, parse_youtube_atom_feed

    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
          xmlns:media="http://search.yahoo.com/mrss/"
          xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <yt:videoId>vidDescGeel</yt:videoId>
        <title>Midweek Best Bets &amp; Form Preview (25/11)</title>
        <published>2026-11-24T21:00:00+00:00</published>
        <media:group>
          <media:description>
            00:00 Intro
            02:15 Geelong R1 - Runner 1 looks super sharp off a recent trial.
            05:30 Geelong R2 - Runner 2 gets the perfect gun run from barrier 2.
            Subscribe to our channel: https://youtube.com/example
            Instagram: https://instagram.com/example
          </media:description>
        </media:group>
      </entry>
      <entry>
        <yt:videoId>vidPostRace</yt:videoId>
        <title>Geelong Post-Race Wrap &amp; Winners</title>
        <published>2026-11-25T07:30:00+00:00</published>
        <media:group>
          <media:description>Runner 1 won easily at Geelong.</media:description>
        </media:group>
      </entry>
    </feed>"""

    cutoff = datetime(2026, 11, 25, 1, 0, 0, tzinfo=timezone.utc)
    recent = parse_youtube_atom_feed(atom_xml, "Racenet", lookback_hours=60, upper_bound_utc=cutoff)
    assert len(recent) == 1
    assert recent[0]["video_id"] == "vidDescGeel"
    assert "Runner 1 looks super sharp" in recent[0]["description"]
    assert "Subscribe to our channel" not in recent[0]["description"]

    # Simulate Azure / GitHub Actions YouTube caption IP block
    def _raise_ip_block(urls, max_chars_per_video=8000):
        raise RuntimeError("YouTube is blocking requests from your IP (cloud provider)")

    monkeypatch.setattr(youtube_feed, "fetch_transcripts_for_urls", _raise_ip_block)

    disc = YouTubeFeedDiscovery(PoliteHttpClient())
    # 1) Venue match in <media:description> succeeds despite IP block
    urls, text = disc.fetch_meeting_transcript(
        recent_videos=recent,
        meeting_name="Geelong",
        aliases=["Ladbrokes Geelong"],
        runner_names=["Runner 1", "Runner 2", "Runner 3"],
    )
    assert urls == ["https://www.youtube.com/watch?v=vidDescGeel"]
    assert "Runner 1 looks super sharp" in text

    # 2) Runner-mention match (>=2 runners in <media:description>) succeeds even when venue name differs
    urls_gen, text_gen = disc.fetch_meeting_transcript(
        recent_videos=recent,
        meeting_name="Hawkesbury",
        aliases=[],
        runner_names=["Runner 1", "Runner 2", "Runner 3"],
    )
    assert urls_gen == ["https://www.youtube.com/watch?v=vidDescGeel"]
    assert "Runner 2 gets the perfect gun run" in text_gen

    # 3) #23 youtube_transcripts flips LIVE for mentioned runners & stays anti-hallucination locked at 5.0 for unmentioned
    race = _sample_race(field_size=8)
    track_meta = {"name": "Geelong", "home_straight_m": 350, "turning": "Anti-clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race["scored_runners"] = score_race_23pt(race, track_meta, weather, youtube_transcript=text)

    r1 = next(r for r in race["scored_runners"] if r["runner_number"] == 1)
    r3 = next(r for r in race["scored_runners"] if r["runner_number"] == 3)
    f23_r1 = next(a for a in r1["audit_23pt"] if a["key"] == "youtube_transcripts")
    f23_r3 = next(a for a in r3["audit_23pt"] if a["key"] == "youtube_transcripts")
    assert f23_r1["has_data"] is True and f23_r1["score"] == 6.4
    assert f23_r3["has_data"] is True and f23_r3["score"] == NEUTRAL_SCORE

    # Gemini must NOT be able to override unmentioned runner #3 away from 5.0, while runner #1 can be refined
    analyzer = GeminiBatchAnalyzer(api_key="")
    ai_race = {
        "race_id": race["race_id"],
        "runners": [
            {"runner_number": 1, "factor_overrides": {"youtube_transcripts": {"score": 8.0, "reason": "Praised in YouTube preview."}}},
            {"runner_number": 3, "factor_overrides": {"youtube_transcripts": {"score": 9.0, "reason": "Hallucinated praise."}}},
        ],
    }
    analyzer._apply_validated_overrides(race, ai_race, youtube_transcript=text)
    f23_r1_after = next(a for r in race["scored_runners"] if r["runner_number"] == 1 for a in r["audit_23pt"] if a["key"] == "youtube_transcripts")
    f23_r3_after = next(a for r in race["scored_runners"] if r["runner_number"] == 3 for a in r["audit_23pt"] if a["key"] == "youtube_transcripts")
    assert f23_r1_after["score"] > 7.0
    assert f23_r3_after["score"] == NEUTRAL_SCORE


def test_meeting_bias_pace_style_normalization_and_progressive_shifts():
    from pipeline.src.engine.scorer_23pt import (
        apply_progressive_meeting_bias,
        classify_runner_pace_style,
        compute_meeting_bias,
    )

    # Verify all 6 Ladbrokes labels + nested speedmap + numeric settling_position
    assert classify_runner_pace_style({"speedmap_label": "Leader"}) == "on_pace"
    assert classify_runner_pace_style({"speedmap_label": "Pace"}) == "on_pace"
    assert classify_runner_pace_style({"speedmap_label": "Off Pace"}) == "on_pace"
    assert classify_runner_pace_style({"speedmap_label": "Midfield"}) == "neutral"
    assert classify_runner_pace_style({"speedmap_label": "Off Midfield"}) == "closer"
    assert classify_runner_pace_style({"speedmap_label": "Backmarker"}) == "closer"
    assert classify_runner_pace_style({"speedmap": {"label": "Off-Midfield"}}) == "closer"
    assert classify_runner_pace_style({"pace_style": "On-Pace"}) == "on_pace"
    assert classify_runner_pace_style({"settling_position": 2}) == "on_pace"
    assert classify_runner_pace_style({"settling_position": 7}) == "closer"
    assert classify_runner_pace_style({"settling_position": 5}) == "neutral"

    # Build 5 Firestore-style settled races (using `scored_runners` only, NO `runners` key!)
    def _mk_settled_race(rnum: int, win_label: str, win_bar: int, mode: str = "results"):
        runners = [
            {"runner_number": i, "barrier": i, "name": f"H{rnum}_{i}", "speedmap_label": win_label if i == 1 else "Midfield", "is_scratched": False}
            for i in range(1, 10)
        ]
        runners[0]["barrier"] = win_bar
        doc = {"race_number": rnum, "scored_runners": runners}
        if mode == "results":
            doc["results"] = [{"position": 1, "runner_number": 1, "barrier": win_bar, "name": f"H{rnum}_1"}]
        elif mode == "official_top4":
            doc["official_top4"] = [1, 2, 3, 4]
        elif mode == "finishing_position":
            runners[0]["finishing_position"] = 1
        return doc

    r1 = _mk_settled_race(1, "Leader", 1, mode="results")
    r2 = _mk_settled_race(2, "Off Pace", 2, mode="official_top4")
    r3 = _mk_settled_race(3, "Midfield", 5, mode="finishing_position")
    r4 = _mk_settled_race(4, "Off Midfield", 8, mode="results")
    r5 = _mk_settled_race(5, "Backmarker", 9, mode="results")

    mixed_bias = compute_meeting_bias([r1, r2, r3, r4, r5])
    assert mixed_bias["sample_size"] == 5
    assert mixed_bias["on_pace_wins"] == 2
    assert mixed_bias["closer_wins"] == 2
    assert mixed_bias["neutral_wins"] == 1
    assert "(2 on-pace / 2 closers)" in mixed_bias["summary"]
    assert "(2 inside / 2 wide)" in mixed_bias["summary"]

    # After 2 on-pace inside winners (Leader + Off Pace), R3 must detect On-Pace + Inside bias
    on_pace_bias = compute_meeting_bias([r1, r2])
    assert on_pace_bias["pace_bias"] == "On-Pace"
    assert on_pace_bias["barrier_bias"] == "Inside"
    assert "(2 on-pace / 0 closers)" in on_pace_bias["summary"]

    # Verify progressive Factor #4 score shifts on R3 runners (Off Pace boosted, Off Midfield penalized)
    track_meta = {"name": "Hawkesbury", "home_straight_m": 380, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    next_race = _sample_race(field_size=8)
    next_race["race_number"] = 3
    next_race["runners"][0]["speedmap_label"] = "Off Pace"
    next_race["runners"][0]["barrier"] = 1
    next_race["runners"][1]["speedmap_label"] = "Off Midfield"
    next_race["runners"][1]["barrier"] = 7
    next_race["runners"][2]["speedmap_label"] = "Midfield"
    next_race["runners"][2]["barrier"] = 5

    next_race["scored_runners"] = score_race_23pt(next_race, track_meta, weather, meeting_bias=on_pace_bias)
    f4_off_pace = next(a for r in next_race["scored_runners"] if r["runner_number"] == 1 for a in r["audit_23pt"] if a["key"] == "current_meeting_bias")
    f4_off_mid = next(a for r in next_race["scored_runners"] if r["runner_number"] == 2 for a in r["audit_23pt"] if a["key"] == "current_meeting_bias")
    f4_mid = next(a for r in next_race["scored_runners"] if r["runner_number"] == 3 for a in r["audit_23pt"] if a["key"] == "current_meeting_bias")
    assert f4_off_pace["has_data"] is True and f4_off_pace["score"] == 8.0  # +2.0 On-Pace +1.0 Inside
    assert f4_off_mid["has_data"] is True and f4_off_mid["score"] == 3.6   # -1.4 Closer penalty
    assert f4_mid["has_data"] is True and f4_mid["score"] == 5.0           # Neutral Midfield

    # Verify Swoopers bias (Off Midfield + Backmarker) boosts Off Midfield and penalizes Leader
    r_sw1 = _mk_settled_race(1, "Off Midfield", 8)
    r_sw2 = _mk_settled_race(2, "Backmarker", 9)
    next_race["runners"][0]["speedmap_label"] = "Leader"
    next_race["scored_runners"] = score_race_23pt(next_race, track_meta, weather)
    sw_bias = apply_progressive_meeting_bias(next_race, [r_sw1, r_sw2])
    assert sw_bias["pace_bias"] == "Swoopers"
    assert sw_bias["closer_wins"] == 2
    f4_lead_sw = next(a for r in next_race["scored_runners"] if r["runner_number"] == 1 for a in r["audit_23pt"] if a["key"] == "current_meeting_bias")
    f4_close_sw = next(a for r in next_race["scored_runners"] if r["runner_number"] == 2 for a in r["audit_23pt"] if a["key"] == "current_meeting_bias")
    assert f4_close_sw["score"] == 8.0  # +2.0 Swoopers +1.0 Outside
    assert f4_lead_sw["score"] == 3.6   # -1.4 Leader penalty


def test_srm_min_odds_gate_picnic_margin_bayesian_and_two_tier_outsider_ceiling():
    from pipeline.src.engine.pricing import MIN_SRM_ODDS
    from pipeline.src.engine.scorer_23pt import bayesian_strike_rate

    # 1) Bayesian shrinkage: 3/10 (30% raw) -> 17.1%, while 23/124 (18.5% raw) -> 17.4% (higher!)
    sr_small = bayesian_strike_rate(3, 10)
    sr_estab = bayesian_strike_rate(23, 124)
    assert abs(sr_small - (6.0 / 35.0)) < 1e-6
    assert abs(sr_estab - (26.0 / 149.0)) < 1e-6
    assert sr_estab > sr_small

    # 2) Structured last_twenty_starts picnic / beaten-margin / small-field last-place penalties
    track_meta = {"name": "Mornington", "home_straight_m": 250, "turning": "Anti-clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race = _sample_race(field_size=8)
    # Runner 4 mimics Fulhamzedge: Balranald picnic tail-off (39.92L, 6th of 6, $7,000 purse) + small-sample 3/10 trainer
    race["runners"][3]["last_twenty_starts"] = [
        {"date": "2026-11-18", "venue": "Balranald", "position": 6, "field_size": 6, "margin": 39.92, "prize_money": 7000},
        {"date": "2026-11-05", "venue": "Balranald Picnic", "position": 2, "field_size": 5, "margin": 3.5, "prize_money": 6000},
    ]
    race["runners"][3]["jockey_stats"] = {
        "last_50_starts": {"number_of_starts": 50, "number_of_wins": 7, "number_of_seconds": 6, "number_of_thirds": 8},
        "trainer": {"number_of_starts": 10, "number_of_wins": 3, "number_of_seconds": 0, "number_of_thirds": 0},
    }
    # Runner 8 mimics established yard 23/124
    race["runners"][7]["jockey_stats"] = {
        "last_50_starts": {"number_of_starts": 50, "number_of_wins": 9, "number_of_seconds": 4, "number_of_thirds": 7},
        "trainer": {"number_of_starts": 124, "number_of_wins": 23, "number_of_seconds": 9, "number_of_thirds": 10},
    }

    scored = score_race_23pt(race, track_meta, weather)
    r4 = next(r for r in scored if r["runner_number"] == 4)
    r8 = next(r for r in scored if r["runner_number"] == 8)
    r4_aud = {a["key"]: a for a in r4["audit_23pt"]}
    r8_aud = {a["key"]: a for a in r8["audit_23pt"]}

    assert r4_aud["adjusted_sectionals"]["score"] < NEUTRAL_SCORE
    assert r4_aud["class_track_distance"]["score"] < NEUTRAL_SCORE
    assert "39.9L" in r4_aud["adjusted_sectionals"]["reason"]
    assert "17.1% Bayes SR" in r4_aud["trainer_form"]["reason"]
    assert r8_aud["trainer_form"]["score"] >= r4_aud["trainer_form"]["score"]

    # 3) Two-tier $31+ market ceiling: Tier 1 ($61 non-firmer) capped at 2.5x; Tier 2 ($91 sharp firmer) allowed up to 8.5x with >=$10 floor
    pricing_race = {
        "race_id": "race-ceiling-test",
        "scored_runners": [
            {"runner_number": 1, "name": "Fav One", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 59.0, "opening_win": 3.0, "live_win": 2.4, "market_fluc": {"direction": "Firmer", "fluc_pct": 25.0}},
            {"runner_number": 2, "name": "Sec Fav", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 56.5, "opening_win": 3.5, "live_win": 3.0, "market_fluc": {"direction": "Firmer", "fluc_pct": 16.7}},
            {"runner_number": 3, "name": "Mid Chance", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 54.0, "opening_win": 7.0, "live_win": 7.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 5, "name": "Fourth Chance", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 53.0, "opening_win": 10.0, "live_win": 10.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 4, "name": "Fulhamzedge", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 58.0, "opening_win": 67.0, "live_win": 61.0, "market_fluc": {"direction": "Firmer", "fluc_pct": 9.8}},
            {"runner_number": 8, "name": "Just Jean", "barrier": 8, "jockey": "J8", "trainer": "T8", "composite_score": 57.6, "opening_win": 126.0, "live_win": 91.0, "market_fluc": {"direction": "Firmer", "fluc_pct": 38.5}},
            {"runner_number": 6, "name": "No Hope", "barrier": 6, "jockey": "J6", "trainer": "T6", "composite_score": 48.0, "opening_win": 51.0, "live_win": 51.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
        ],
    }
    from pipeline.src.engine.scorer_23pt import load_factor_weights_v1

    v1_cfg = load_factor_weights_v1()
    priced = price_and_generate_bets(pricing_race, weights_cfg=v1_cfg)
    top_by_num = {r["runner_number"]: r for r in pricing_race["scored_runners"]}
    # Tier 1 $61 non-firmer (#4 Fulhamzedge) must drop out of Top 4
    assert top_by_num[4]["rank"] > 4
    assert top_by_num[4]["rated_price"] > 20.0
    # Tier 2 $91 sharp firmer (#8 Just Jean) gets 8.5x allowance (>= $10.00 Rated Price floor) & beats Tier 1 outsider
    assert top_by_num[8]["rated_price"] >= 10.00
    assert top_by_num[8]["probabilities"]["win"] > top_by_num[4]["probabilities"]["win"]

    # 4) Tiered SRM minimum odds gate ($2.20 2-Leg / $3.20 3-Leg / $5.50 4-Leg)
    low_srm_race = {
        "race_id": "race-low-srm",
        "date": "2026-11-26",
        "meeting_slug": "hawkesbury",
        "meeting_name": "Hawkesbury",
        "race_number": 1,
        "name": "Low Odds SRM Test",
        "scored_runners": [
            {"runner_number": 5, "name": "Odds On A", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 76.0, "opening_win": 1.35, "live_win": 1.25, "market_fluc": {"direction": "Firmer", "fluc_pct": 8.0}},
            {"runner_number": 4, "name": "Odds On B", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 71.0, "opening_win": 2.40, "live_win": 2.20, "market_fluc": {"direction": "Firmer", "fluc_pct": 9.1}},
            {"runner_number": 6, "name": "Third Fav", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 55.0, "opening_win": 9.0, "live_win": 10.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -10.0}},
            {"runner_number": 1, "name": "Fourth", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 50.0, "opening_win": 15.0, "live_win": 18.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -16.7}},
            {"runner_number": 2, "name": "Fifth", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 44.0, "opening_win": 31.0, "live_win": 41.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -24.4}},
        ],
    }
    p_low = price_and_generate_bets(low_srm_race, weights_cfg=v1_cfg)
    srm2 = next(s for s in p_low["srm_combos"] if s["leg_count"] == 2)
    assert srm2["estimated_odds"] < MIN_SRM_ODDS
    assert srm2["skipped"] is True
    assert srm2["unit_stake"] == 0.0
    assert srm2["skip_reason"] == f"Skipped: Est. odds ${srm2['estimated_odds']:.2f} < $2.20 min (low payout)"

    # Excluded from settle_race so it is never staked or counted as a loss in Tab 2
    low_srm_race.update(p_low)
    results = [
        {"position": 1, "runner_number": 1, "name": "Fourth", "barrier": 4, "margin_length": 0.0},
        {"position": 2, "runner_number": 2, "name": "Fifth", "barrier": 5, "margin_length": 1.0},
        {"position": 3, "runner_number": 6, "name": "Third Fav", "barrier": 3, "margin_length": 2.0},
        {"position": 4, "runner_number": 4, "name": "Odds On B", "barrier": 2, "margin_length": 3.0},
        {"position": 5, "runner_number": 5, "name": "Odds On A", "barrier": 1, "margin_length": 4.0},
    ]
    settled = settle_race(low_srm_race, results, {"best_tote_win": {"1": 18.0}})
    settled_srm_legs = {s["leg_count"] for s in settled["srm"]}
    assert 2 not in settled_srm_legs


def test_24pt_weights_jockey_split_and_srm_field_size_precedence():
    from pipeline.src.engine.scorer_24pt import load_factor_weights, load_factor_weights_v1, score_race_25pt

    # 1) Verify archived v1.0 & active v1.1 both have exact 25 factors summing to 100.0%
    cfg_v1 = load_factor_weights_v1()
    factors_v1 = cfg_v1["factors"]
    assert len(factors_v1) == 25
    assert round(sum(float(f["weight"]) for f in factors_v1), 4) == 100.0
    w_v1 = {f["key"]: float(f["weight"]) for f in factors_v1}
    assert w_v1["jockey_horse_affinity"] == 2.5
    assert w_v1["jockey_course_record"] == 2.5
    assert w_v1["turf_press_intel"] == 2.5
    assert w_v1["youtube_transcripts"] == 2.5
    assert w_v1["market_fluc"] == 8.0
    assert w_v1["adjusted_sectionals"] == 7.5
    assert w_v1["speedmap_pace"] == 6.5
    assert w_v1["jockey_form"] == 4.5
    assert w_v1["trainer_form"] == 4.5

    cfg = load_factor_weights()
    factors = cfg["factors"]
    assert len(factors) == 25
    assert round(sum(float(f["weight"]) for f in factors), 4) == 100.0
    assert cfg.get("model_version") == "v1.2"
    w_map = {f["key"]: float(f["weight"]) for f in factors}
    assert "jockey_track_familiarity" not in w_map
    assert w_map["gear_changes"] == 0.0 and w_map["weight_claims"] == 0.0 and w_map["trainer_jockey_commentary"] == 0.0
    assert round(w_map["jockey_form"] + w_map["jockey_course_record"], 2) == 4.5

    # 2) Verify Jockey-Horse Affinity (k=6) vs Bayesian Jockey Course Record (k=25)
    track_meta = {"name": "Mornington", "home_straight_m": 250, "turning": "Anti-clockwise", "aliases": ["Mornington"]}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race = _sample_race(field_size=6)
    race["meeting_name"] = "Mornington"
    # Runner 1: 0 prior jockey-horse rides -> neutral 5.0; established course specialist 18W/75 at Mornington
    race["runners"][0]["past_performance_stats"] = {"jockey": {"number_of_starts": 0, "number_of_wins": 0}}
    race["runners"][0]["jockey_stats"] = {"track": {"number_of_starts": 75, "number_of_wins": 18, "number_of_seconds": 10, "number_of_thirds": 8}}
    # Runner 2: 3W/6 rides on this horse (strong affinity); low-sample course record 1W/2 (50% raw -> 14.8% Bayes SR)
    race["runners"][1]["jockey"] = "Apprentice Two"
    race["runners"][1]["past_performance_stats"] = {"jockey": {"number_of_starts": 6, "number_of_wins": 3, "number_of_seconds": 1, "number_of_thirds": 0}}
    race["runners"][1]["jockey_stats"] = {"track": {"number_of_starts": 2, "number_of_wins": 1, "number_of_seconds": 0, "number_of_thirds": 0}}
    # Runner 3: 1W/1 ride on this horse (100% raw -> 24.6% Bayes SR, moderated below 3W/6 = 31.0% Bayes SR!)
    race["runners"][2]["jockey"] = "Jockey Three"
    race["runners"][2]["past_performance_stats"] = {"jockey": {"number_of_starts": 1, "number_of_wins": 1, "number_of_seconds": 0, "number_of_thirds": 0}}
    race["runners"][2]["jockey_stats"] = {}

    scored = score_race_25pt(race, track_meta, weather)
    aud = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in scored}

    # Jockey-Horse Affinity checks
    assert aud[1]["jockey_horse_affinity"]["score"] == NEUTRAL_SCORE
    assert aud[1]["jockey_horse_affinity"]["has_data"] is False
    assert aud[2]["jockey_horse_affinity"]["has_data"] is True
    assert aud[3]["jockey_horse_affinity"]["has_data"] is True
    assert aud[2]["jockey_horse_affinity"]["score"] > aud[3]["jockey_horse_affinity"]["score"]

    # Jockey Course Record checks: established 18/75 (21.0% Bayes SR) MUST beat low-sample 1/2 (14.8% Bayes SR)
    assert aud[1]["jockey_course_record"]["has_data"] is True
    assert aud[2]["jockey_course_record"]["has_data"] is True
    assert "14.8% Bayes SR" in aud[2]["jockey_course_record"]["reason"]
    assert aud[1]["jockey_course_record"]["score"] > aud[2]["jockey_course_record"]["score"]
    assert aud[3]["jockey_course_record"]["score"] == NEUTRAL_SCORE
    assert aud[3]["jockey_course_record"]["has_data"] is False

    # 3) SRM Field-Size Skip Precedence strictly BEFORE $1.80 minimum odds gate
    # Case A: 4-runner field with ultra-short odds (< $1.80) -> ALL SRMs must show MIN FIELD 5 (not LOW ODDS!)
    four_runner_race = {
        "race_id": "race-4-runners",
        "date": "2026-11-27",
        "meeting_slug": "flemington",
        "meeting_name": "Flemington",
        "race_number": 1,
        "name": "Small 4-Runner Sprint",
        "scored_runners": [
            {"runner_number": 1, "name": "Short A", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 76.0, "opening_win": 1.3, "live_win": 1.2, "market_fluc": {"direction": "Firmer", "fluc_pct": 8.3}},
            {"runner_number": 2, "name": "Short B", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 70.0, "opening_win": 2.4, "live_win": 2.2, "market_fluc": {"direction": "Firmer", "fluc_pct": 9.1}},
            {"runner_number": 3, "name": "Mid C", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 55.0, "opening_win": 10.0, "live_win": 12.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -16.7}},
            {"runner_number": 4, "name": "Long D", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 48.0, "opening_win": 21.0, "live_win": 31.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -32.3}},
        ],
    }
    p4 = price_and_generate_bets(four_runner_race, weights_cfg=cfg_v1)
    for combo in p4["srm_combos"]:
        assert combo["skipped"] is True
        assert combo["unit_stake"] == 0.0
        assert combo["skip_reason"] == "Skipped: Field size < 5 min for SRM"
        assert combo["skip_badge"] == "SKIP · MIN FIELD 5"

    # Case B: 5-runner field -> 2-Leg evaluated by $1.80 gate, while 3-Leg & 4-Leg get MIN FIELD 6 (even if < $1.80!)
    five_runner_race = {
        "race_id": "race-5-runners",
        "date": "2026-11-27",
        "meeting_slug": "flemington",
        "meeting_name": "Flemington",
        "race_number": 2,
        "name": "5-Runner Handicap",
        "scored_runners": [
            {"runner_number": 1, "name": "Even A", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 60.0, "opening_win": 3.5, "live_win": 3.5, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 2, "name": "Even B", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 58.0, "opening_win": 4.0, "live_win": 4.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 3, "name": "Even C", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 56.0, "opening_win": 5.0, "live_win": 5.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 4, "name": "Even D", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 54.0, "opening_win": 6.0, "live_win": 6.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 5, "name": "Even E", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 52.0, "opening_win": 7.0, "live_win": 7.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
        ],
    }
    p5 = price_and_generate_bets(five_runner_race, weights_cfg=cfg_v1)
    s5_map = {c["leg_count"]: c for c in p5["srm_combos"]}
    # 3-Leg & 4-Leg must ALWAYS be skipped with MIN FIELD 6 in a 5-runner field (even when est_odds < $1.80)
    assert s5_map[3]["skipped"] is True
    assert s5_map[3]["skip_reason"] == "Skipped: Top 4 SRM requires 6+ runners"
    assert s5_map[3]["skip_badge"] == "SKIP · MIN FIELD 6"
    assert s5_map[4]["skipped"] is True
    assert s5_map[4]["skip_reason"] == "Skipped: Top 4 SRM requires 6+ runners"
    assert s5_map[4]["skip_badge"] == "SKIP · MIN FIELD 6"
    # 2-Leg in a 5-runner field passes Steps 1-2 and is judged only by Step 3 ($2.20 gate)
    if s5_map[2]["estimated_odds"] < 2.20:
        assert s5_map[2]["skip_badge"] == "SKIP · LOW ODDS"
    else:
        assert s5_map[2]["skipped"] is False

    # Confirm settle_race excludes all field-gated SRMs
    five_runner_race.update(p5)
    results5 = [
        {"position": i, "runner_number": i, "name": f"Even {i}", "barrier": i, "margin_length": i * 0.5}
        for i in range(1, 6)
    ]
    settled5 = settle_race(five_runner_race, results5, {"best_tote_win": {"1": 3.5}})
    settled5_legs = {s["leg_count"] for s in settled5["srm"]}
    assert 3 not in settled5_legs and 4 not in settled5_legs


def test_relative_tier2_maiden_threshold_and_tiered_exotic_return_floors():
    from pipeline.src.engine.pricing import MIN_EXOTIC_RETURN, _build_single_exotic

    # 1) Relative-to-field Tier-2 threshold in a compressed maiden field (median ~52.5 -> threshold max(53.5, 53.5) = 53.5)
    maiden_race = {
        "race_id": "maiden-compressed",
        "scored_runners": [
            {"runner_number": 1, "name": "Fav A", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 55.8, "opening_win": 3.0, "live_win": 2.6, "market_fluc": {"direction": "Firmer", "fluc_pct": 15.4}},
            {"runner_number": 2, "name": "Sec B", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 53.2, "opening_win": 3.5, "live_win": 3.2, "market_fluc": {"direction": "Firmer", "fluc_pct": 9.4}},
            {"runner_number": 3, "name": "Mid C", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 52.6, "opening_win": 6.0, "live_win": 6.5, "market_fluc": {"direction": "Drifter", "fluc_pct": -7.7}},
            {"runner_number": 4, "name": "Mid D", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 52.4, "opening_win": 9.0, "live_win": 10.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -10.0}},
            # Sharp $91 firmer with 54.2 composite (< old 55.0 cliff, but >= max(53.5, 52.5+1.0) = 53.5!) -> qualifies for Tier 2 (8.5x, >=$10 floor)
            {"runner_number": 8, "name": "Maiden Firmer", "barrier": 8, "jockey": "J8", "trainer": "T8", "composite_score": 54.2, "opening_win": 126.0, "live_win": 91.0, "market_fluc": {"direction": "Firmer", "fluc_pct": 38.5}},
            # Non-firming $61 outsider with same 54.2 composite (fluc +8.0% < +25%) -> stays capped at Tier 1 (2.5x)
            {"runner_number": 6, "name": "Maiden NonFirmer", "barrier": 6, "jockey": "J6", "trainer": "T6", "composite_score": 54.2, "opening_win": 67.0, "live_win": 61.0, "market_fluc": {"direction": "Firmer", "fluc_pct": 9.8}},
            # Below-threshold $91 firmer (53.0 < 53.5) -> stays capped at Tier 1 (2.5x)
            {"runner_number": 7, "name": "Weak Firmer", "barrier": 7, "jockey": "J7", "trainer": "T7", "composite_score": 53.0, "opening_win": 126.0, "live_win": 91.0, "market_fluc": {"direction": "Firmer", "fluc_pct": 38.5}},
            {"runner_number": 5, "name": "Tail E", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 50.5, "opening_win": 21.0, "live_win": 26.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -19.2}},
        ],
    }
    from pipeline.src.engine.scorer_23pt import load_factor_weights_v1

    price_and_generate_bets(maiden_race, weights_cfg=load_factor_weights_v1())
    by_num = {r["runner_number"]: r for r in maiden_race["scored_runners"]}
    # Runner 8 qualified for Tier 2 (8.5x allowance) despite composite 54.2 < 55.0
    assert by_num[8]["rated_price"] >= 10.00
    assert by_num[8]["probabilities"]["win"] > by_num[6]["probabilities"]["win"] * 1.5
    assert by_num[8]["probabilities"]["win"] > by_num[7]["probabilities"]["win"] * 2.0

    # 2) Exotic minimum official $1 dividend gates ($10.00 Exacta / $35.00 Trifecta / $80.00 First 4)
    from pipeline.src.engine.pricing import MIN_EXOTIC_DIVIDEND

    assert MIN_EXOTIC_DIVIDEND == {"exacta": 10.00, "trifecta": 35.00, "first4": 80.00}

    # Top-heavy field: Exacta $1 div ~4.36 (< $10 -> SKIP), Trifecta $1 div ~10.29 (< $35 -> SKIP), First4 $1 div ~24.2 (< $80 -> SKIP)
    mkt_heavy = {1: 0.42, 2: 0.25, 3: 0.14, 4: 0.09, 5: 0.04, 6: 0.03, 7: 0.02, 8: 0.01}
    ex_skip = _build_single_exotic("exacta", "Exacta", [[1, 2], [1, 2, 3]], 4, [1, 2], 8, False, mkt_heavy)
    assert ex_skip["skipped"] is True and "$10.00 min" in ex_skip["skip_reason"]
    tri_skip = _build_single_exotic("trifecta", "Trifecta", [[1, 2], [1, 2, 3, 4], [1, 2, 3, 4, 5]], 18, [1, 2, 3], 8, False, mkt_heavy)
    assert tri_skip["skipped"] is True and "$35.00 min" in tri_skip["skip_reason"]
    f4_skip = _build_single_exotic("first4", "First 4", [[1, 2], [1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 4, 5]], 24, [1, 2, 3, 4], 8, False, mkt_heavy)
    assert f4_skip["skipped"] is True and "$80.00 min" in f4_skip["skip_reason"]

    # Competitive field: Exacta div >= $10, Trifecta div >= $35, First4 div >= $80 -> ALL ACTIVE
    mkt_open = {1: 0.22, 2: 0.18, 3: 0.14, 4: 0.12, 5: 0.10, 6: 0.09, 7: 0.08, 8: 0.07}
    ex_ok = _build_single_exotic("exacta", "Exacta", [[1, 2], [1, 2, 3]], 4, [1, 2], 8, False, mkt_open)
    tri_ok = _build_single_exotic("trifecta", "Trifecta", [[1, 2], [1, 2, 3, 4], [1, 2, 3, 4, 5]], 18, [1, 2, 3], 8, False, mkt_open)
    f4_ok = _build_single_exotic("first4", "First 4", [[1, 2], [1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 4, 5]], 24, [1, 2, 3, 4], 8, False, mkt_open)
    assert ex_ok["skipped"] is False and ex_ok["est_anchor_div"] >= 10.00
    assert tri_ok["skipped"] is False and tri_ok["est_anchor_div"] >= 35.00
    assert f4_ok["skipped"] is False and f4_ok["est_anchor_div"] >= 80.00


def test_track_transition_bias_reset_news_rss_gap_fill_and_country_feature():
    from datetime import datetime, timezone
    from pipeline.src.engine.scorer_24pt import compute_meeting_bias, score_race_25pt
    from pipeline.src.jobs.rebuild_date_blind import scrub_event_blind
    from pipeline.src.sources.ladbrokes import qualifies_as_country_feature
    from pipeline.src.sources.news_rss import is_allowed_news_url, is_post_race_headline, parse_racing_rss_feed

    # 1) Mid-meeting Dry (Good 4) -> Wet (Soft 6) transition MUST reset intraday bias counters
    def _mk_r(num: int, cond: str, label: str, bar: int):
        runners = [
            {"runner_number": i, "barrier": i, "name": f"R{num}_{i}", "speedmap_label": label if i == 1 else "Midfield", "is_scratched": False}
            for i in range(1, 9)
        ]
        runners[0]["barrier"] = bar
        return {
            "race_number": num,
            "track_condition": cond,
            "scored_runners": runners,
            "results": [{"position": 1, "runner_number": 1, "barrier": bar, "name": f"R{num}_1"}],
        }

    r1_dry = _mk_r(1, "Good4", "Leader", 1)
    r2_dry = _mk_r(2, "Good4", "On Pace", 2)
    # R3 still dry -> sees strong On-Pace + Inside bias from R1-R2
    bias_dry = compute_meeting_bias([r1_dry, r2_dry], current_track_condition="Good4")
    assert bias_dry["sample_size"] == 2 and bias_dry["pace_bias"] == "On-Pace" and bias_dry["track_transition_reset"] is False

    # Rain arrives before R3 -> R3 is Soft6 -> bias MUST reset to neutral 0 sample!
    bias_rain_reset = compute_meeting_bias([r1_dry, r2_dry], current_track_condition="Soft6")
    assert bias_rain_reset["sample_size"] == 0
    assert bias_rain_reset["pace_bias"] == "Neutral"
    assert bias_rain_reset["track_transition_reset"] is True

    # R3 runs on Soft6 (Closer wins wide), R4 runs on Soft6 (Closer wins wide) -> R5 sees ONLY wet races (sample=2, Swoopers!)
    r3_wet = _mk_r(3, "Soft6", "Backmarker", 8)
    r4_wet = _mk_r(4, "Soft6", "Off Midfield", 7)
    bias_wet = compute_meeting_bias([r1_dry, r2_dry, r3_wet, r4_wet], current_track_condition="Soft6")
    assert bias_wet["sample_size"] == 2
    assert bias_wet["pace_bias"] == "Swoopers"
    assert bias_wet["on_pace_wins"] == 0
    assert bias_wet["closer_wins"] == 2
    assert bias_wet["track_transition_reset"] is True

    # 2) Allowlisted AU turf press RSS: domain allowlist, strict pubDate < cutoff_utc, post-race headline block
    assert is_allowed_news_url("https://www.racing.com/news/2026-11-29/jericho-cup-preview") is True
    assert is_allowed_news_url("https://www.smh.com.au/sport/racing/randwick-tips-2026.html") is True
    assert is_allowed_news_url("https://www.smh.com.au/sport/nrl/finals-2026.html") is False
    assert is_allowed_news_url("https://www.random-tipster-blog.com/tips") is False
    assert is_post_race_headline("Sister Shay wins the Wodonga Gold Cup") is True
    assert is_post_race_headline("Wodonga Cup results and replays") is True
    assert is_post_race_headline("Randwick Stewards Report 28 Nov") is True
    assert is_post_race_headline("Warrnambool Jericho Cup Preview & Trackwork Notes") is False

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Warrnambool Jericho Cup Preview: Runner 1 flies in jumpout with blinkers on</title>
        <link>https://www.racenet.com.au/news/warrnambool-jericho-preview</link>
        <pubDate>Sat, 28 Nov 2026 22:00:00 GMT</pubDate>
        <description>Runner 1 won a sharp jumpout and adds blinkers first time after vet cleared a minor hoof bruise.</description>
        <source url="https://www.racenet.com.au">Racenet</source>
      </item>
      <item>
        <title>Runner 1 wins the Jericho Cup at Warrnambool</title>
        <link>https://www.racenet.com.au/news/warrnambool-wrap</link>
        <pubDate>Sat, 28 Nov 2026 23:00:00 GMT</pubDate>
        <source url="https://www.racenet.com.au">Racenet</source>
      </item>
      <item>
        <title>Post-cutoff preview published after jump</title>
        <link>https://www.punters.com.au/news/late-preview</link>
        <pubDate>Sun, 29 Nov 2026 02:30:00 GMT</pubDate>
        <source url="https://www.punters.com.au">Punters</source>
      </item>
      <item>
        <title>Unverified blog tips for Warrnambool</title>
        <link>https://www.untrustedblog.com/warrnambool</link>
        <pubDate>Sat, 28 Nov 2026 21:00:00 GMT</pubDate>
        <source url="https://www.untrustedblog.com">Untrusted</source>
      </item>
    </channel></rss>"""

    cutoff = datetime(2026, 11, 29, 1, 0, 0, tzinfo=timezone.utc)
    arts = parse_racing_rss_feed(rss_xml, "TestRSS", cutoff_utc=cutoff, lookback_hours=72.0)
    assert len(arts) == 1
    assert "jumpout" in arts[0]["title"].lower()

    # 3) Factor #25 turf_press_intel + Gemini grounded non-NSW gap filling for recent_trials / injury_history
    race = _sample_race(field_size=8)
    race["state"] = "VIC"
    race["runners"][0]["gear"] = ""  # create a gear gap to verify RSS gap fill
    track_meta = {"name": "Warrnambool", "home_straight_m": 305, "turning": "Anti-clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    news_text = f"[Racenet]: {arts[0]['title']} — {arts[0]['description']}"
    race["scored_runners"] = score_race_25pt(race, track_meta, weather, news_intel=news_text)

    r1_aud = {a["key"]: a for a in next(r for r in race["scored_runners"] if r["runner_number"] == 1)["audit_23pt"]}
    r2_aud = {a["key"]: a for a in next(r for r in race["scored_runners"] if r["runner_number"] == 2)["audit_23pt"]}
    assert r1_aud["turf_press_intel"]["has_data"] is True and r1_aud["turf_press_intel"]["score"] == 6.3
    assert r2_aud["turf_press_intel"]["has_data"] is True and r2_aud["turf_press_intel"]["score"] == NEUTRAL_SCORE
    assert r1_aud["recent_trials"]["has_data"] is True and r1_aud["recent_trials"]["score"] > 6.0  # deterministic RSS jumpout parse
    assert r1_aud["gear_changes"]["has_data"] is False  # before Gemini RSS gap fill

    analyzer = GeminiBatchAnalyzer(api_key="")
    ai_race = {
        "race_id": race["race_id"],
        "runners": [
            {
                "runner_number": 1,
                "factor_overrides": {
                    "turf_press_intel": {"score": 7.8, "reason": "Highlighted by Racenet pre-race preview."},
                    "recent_trials": {"score": 7.5, "reason": "Won sharp jumpout per Racenet preview."},
                    "gear_changes": {"score": 7.0, "reason": "Blinkers added per Racenet preview."},
                    "injury_history": {"score": 5.5, "reason": "Vet cleared minor hoof bruise per Racenet."},
                },
            },
            {
                "runner_number": 2,
                "factor_overrides": {
                    "turf_press_intel": {"score": 9.0, "reason": "Hallucinated press praise."},
                    "recent_trials": {"score": 8.5, "reason": "Hallucinated trial."},
                },
            },
        ],
    }
    analyzer._apply_validated_overrides(race, ai_race, youtube_transcript="", news_intel=news_text)
    r1_after = {a["key"]: a for a in next(r for r in race["scored_runners"] if r["runner_number"] == 1)["audit_23pt"]}
    r2_after = {a["key"]: a for a in next(r for r in race["scored_runners"] if r["runner_number"] == 2)["audit_23pt"]}
    # Runner 1 (grounded in pre-race RSS) gets gap-filled cleanly
    assert r1_after["recent_trials"]["has_data"] is True and r1_after["recent_trials"]["score"] > 6.0
    assert r1_after["gear_changes"]["has_data"] is True and r1_after["gear_changes"]["score"] > 6.0
    assert r1_after["injury_history"]["has_data"] is True
    assert r1_after["turf_press_intel"]["score"] > 7.0
    # Runner 2 (NOT mentioned in RSS) stays strictly locked at neutral 5.0!
    assert r2_after["turf_press_intel"]["score"] == NEUTRAL_SCORE
    assert r2_after["recent_trials"]["score"] == NEUTRAL_SCORE and r2_after["recent_trials"]["has_data"] is False

    # 4) Country Feature prize money gate & pre-jump flucs odds reconstruction (no final SP leakage)
    assert qualifies_as_country_feature(total_prize_money=666500, max_race_prize_money=304000) is True   # Warrnambool Jericho Cup
    assert qualifies_as_country_feature(total_prize_money=372500, max_race_prize_money=100000) is True   # Wodonga Gold Cup
    assert qualifies_as_country_feature(total_prize_money=289000, max_race_prize_money=80000) is True    # Traralgon Cup >= $75k
    assert qualifies_as_country_feature(total_prize_money=334000, max_race_prize_money=65000) is True    # Queanbeyan Showcase >= $300k
    assert qualifies_as_country_feature(total_prize_money=180000, max_race_prize_money=27000) is False   # Standard bush card

    hist_ev = {
        "status": "Final",
        "results": [{"position": 1, "runner_number": 1}],
        "dividends": {"exacta": 14.0},
        "runners": [
            {"runner_number": 1, "name": "Bourne Legacy", "opening_win": 2.3, "live_win": 1.55, "flucs": [2.3, 1.65, 1.55]},
            {"runner_number": 2, "name": "Two Fluc", "opening_win": 4.0, "live_win": 3.2, "flucs": [4.0, 3.2]},
        ],
    }
    scrubbed = scrub_event_blind(hist_ev)
    assert scrubbed["runners"][0]["opening_win"] == 2.3
    assert scrubbed["runners"][0]["live_win"] == 1.65  # strictly pre-jump flucs[-2], NOT final SP 1.55!
    assert scrubbed["runners"][0]["flucs"] == [2.3, 1.65]
    assert scrubbed["runners"][1]["live_win"] == 4.0   # 2-element flucs uses opening, never final SP 3.2!


def test_nationwide_extraction_lookahead_guard_venue_rss_and_pre_race_intel_archive(tmp_path):
    from datetime import datetime, timezone
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.jobs.rebuild_date_blind import scrub_event_blind
    from pipeline.src.sources.ladbrokes import extract_runner_preview_comments, filter_runs_before_date
    from pipeline.src.sources.news_rss import (
        archive_pre_race_intel,
        is_post_race_headline,
        load_archived_pre_race_intel,
        parse_racing_rss_feed,
    )
    from pipeline.src.sources.youtube_feed import is_post_race_youtube_title

    # 1) Strict start_date < race_date lookahead filtering on past_performances & trials
    raw_runs = [
        {"start_date": "2026-11-29", "position": 1, "venue": "Warrnambool", "class": "Future Same-Day Run"},
        {"start_date": "2026-12-03", "position": 1, "venue": "Geelong", "class": "Future Run"},
        {"start_date": "2026-11-18", "position": 1, "venue": "Cranbourne", "race_type": "Barrier Trial", "margin": 0.0},
        {"start_date": "2026-11-10", "position": 3, "venue": "Pakenham", "class": "BM64", "margin": 1.2},
        {"start_date": "2026-10-28", "position": 2, "venue": "Mornington", "class": "BM64", "margin": 0.4},
    ]
    pre_only = filter_runs_before_date(raw_runs, "2026-11-29")
    assert len(pre_only) == 3
    assert all(r["start_date"] < "2026-11-29" for r in pre_only)

    # 2) Nationwide Ladbrokes preview comment parsing + trials, stewards excuses, bleeder warning, and spell/cadence scoring
    race = _sample_race(field_size=6)
    race["date"] = "2026-11-29"
    race["state"] = "VIC"
    race["meeting_name"] = "Warrnambool"
    race["race_comment"] = (
        "RUNNER 1 (1) looks well placed after being checked and held up in the straight at Geelong last start. "
        "RUNNER 2 (2) was reported as a bleeder following a post-race vet exam two starts ago. "
        "RUNNER 3 (3) impressed when winning a recent jumpout at Cranbourne."
    )
    previews = extract_runner_preview_comments(race["race_comment"], race["runners"])
    for r in race["runners"]:
        r["race_preview_note"] = previews.get(r["runner_number"], "")
        r["form_comment"] = r["race_preview_note"]

    # Runner 1: 2+ starts in last 45d (active injury-free cadence = 5.4) + recent trial <= 28d (8.7) + hard-luck stewards excuse (7.6)
    race["runners"][0]["past_performances"] = raw_runs
    # Runner 2: bleeder vet warning (2.5-4.0)
    race["runners"][1]["past_performances"] = [{"start_date": "2026-11-12", "position": 8, "comment": "Slow to begin; bleeder vet exam"}]
    # Runner 4: >150d spell without a trial -> 3.8-4.4 soundness/fitness query
    race["runners"][3]["last_twenty_starts"] = ""
    race["runners"][3]["past_performances"] = [{"start_date": "2026-05-01", "position": 4, "venue": "Bendigo"}]
    # Runner 5: >120d spell WITH a cleared recent trial -> 5.8
    race["runners"][4]["last_twenty_starts"] = ""
    race["runners"][4]["past_performances"] = [
        {"start_date": "2026-11-20", "position": 2, "venue": "Ballarat", "race_type": "Jumpout", "margin": 0.5},
        {"start_date": "2026-06-15", "position": 3, "venue": "Ballarat", "class": "BM64"},
    ]
    # Scrub blind preserves pre-race preview & strips future runs >= 2026-11-29
    clean_race = scrub_event_blind(race, race_date_str="2026-11-29")
    assert len(clean_race["runners"][0]["past_performances"]) == 3

    track_meta = {"name": "Warrnambool", "home_straight_m": 305, "turning": "Anti-clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    scored = score_race_25pt(clean_race, track_meta, weather)
    aud = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in scored}

    # Verify #8 Recent Trials extracted nationwide (VIC) with <=28d recency boost & jumpout preview note
    assert aud[1]["recent_trials"]["has_data"] is True and aud[1]["recent_trials"]["score"] >= 8.4
    assert aud[3]["recent_trials"]["has_data"] is True and aud[3]["recent_trials"]["score"] >= 7.0
    # Verify #21 Stewards Comments nationwide: hard-luck excuse (6.0-7.8) vs bleeder warning (2.5-4.0)
    assert 6.0 <= aud[1]["stewards_comments"]["score"] <= 7.8
    assert 2.5 <= aud[2]["stewards_comments"]["score"] <= 4.0
    # Verify #20 Injury & Vet History nationwide: active cadence (5.4), bleeder (2.5-4.0), >150d no trial (3.8-4.4), >120d w/ trial (5.8)
    assert aud[1]["injury_history"]["score"] == 5.4
    assert 2.5 <= aud[2]["injury_history"]["score"] <= 4.0
    assert 3.8 <= aud[4]["injury_history"]["score"] <= 4.4
    assert aud[5]["injury_history"]["score"] == 5.8

    # 3) Venue/race/stable-level matching in GeminiBatchAnalyzer + post-race "review" headline block
    assert is_post_race_headline("Sandown Stakes post-race review") is True
    assert is_post_race_youtube_title("Flemington Saturday Racing Review & Replays") is True

    cutoff = datetime(2026, 11, 29, 1, 0, 0, tzinfo=timezone.utc)
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Warrnambool Tips &amp; Trackwork: Chris Waller stable brings sharp R1 contender</title>
        <link>https://www.racenet.com.au/news/warrnambool-tips-trackwork</link>
        <pubDate>Sat, 28 Nov 2026 21:30:00 GMT</pubDate>
        <description>Warrnambool R1 preview highlights the Waller stable and James McDonald booking.</description>
        <source url="https://www.racenet.com.au">Racenet</source>
      </item>
      <item>
        <title>Warrnambool Post-Race Review</title>
        <link>https://www.racenet.com.au/news/warrnambool-review</link>
        <pubDate>Sat, 28 Nov 2026 22:00:00 GMT</pubDate>
        <source url="https://www.racenet.com.au">Racenet</source>
      </item>
    </channel></rss>"""
    parsed_rss = parse_racing_rss_feed(rss_xml, "Racenet", cutoff_utc=cutoff, lookback_hours=72.0)
    assert len(parsed_rss) == 1

    # Archive to pre_race_intel & reload strictly < cutoff_utc (post-cutoff item must be rejected!)
    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))
    yt_items = [
        {"channel": "Racing.com", "video_id": "ytPre1", "title": "Warrnambool Jericho Cup Preview & Tips", "description": "R1 trackwork strong for Waller camp.", "published_at": "2026-11-28T20:00:00+00:00"},
        {"channel": "Racing.com", "video_id": "ytPost1", "title": "Warrnambool Late Post-Jump Clip", "description": "After cutoff", "published_at": "2026-11-29T04:00:00+00:00"},
    ]
    counts = archive_pre_race_intel(store, "2026-11-29", "warrnambool", "Warrnambool", cutoff_utc=cutoff, rss_articles=parsed_rss, yt_videos=yt_items)
    assert counts == {"rss": 1, "youtube": 1}
    loaded_rss, loaded_yt = load_archived_pre_race_intel(store, "2026-11-29", "warrnambool", cutoff_utc=cutoff)
    assert len(loaded_rss) == 1 and len(loaded_yt) == 1 and loaded_yt[0]["video_id"] == "ytPre1"

    # Strict horse-name grounding: Runner 1 explicitly named in RSS & YouTube passes (!= 5.0),
    # while venue/stable-only smearing (Runner 2) and fabricated text (Runner 6) stay strictly neutral 5.0!
    news_ctx = f"[Racenet]: {loaded_rss[0]['title']} — Runner 1 stands out in {loaded_rss[0]['description']}"
    yt_ctx = f"[YouTube Racing.com | {loaded_yt[0]['title']}]: Runner 1 impressed in {loaded_yt[0]['description']}"
    clean_race["scored_runners"] = score_race_25pt(clean_race, track_meta, weather, youtube_transcript=yt_ctx, news_intel=news_ctx)
    analyzer = GeminiBatchAnalyzer(api_key="")
    ai_race = {
        "race_id": clean_race["race_id"],
        "runners": [
            {
                "runner_number": 1,
                "factor_overrides": {
                    "turf_press_intel": {"score": 7.6, "reason": "Racenet Warrnambool R1 preview highlights Runner 1 trackwork."},
                    "youtube_transcripts": {"score": 7.2, "reason": "Racing.com Warrnambool preview notes strong trackwork for Runner 1 in R1."},
                },
            },
            {
                "runner_number": 2,
                "factor_overrides": {
                    "turf_press_intel": {"score": 7.4, "reason": "Racenet Warrnambool R1 preview highlights Chris Waller stable."},
                    "youtube_transcripts": {"score": 7.4, "reason": "Racing.com Warrnambool preview notes Waller camp trackwork."},
                },
            },
            {
                "runner_number": 6,
                "factor_overrides": {
                    "turf_press_intel": {"score": 8.5, "reason": "Fabricated praise without grounding."},
                    "youtube_transcripts": {"score": 8.5, "reason": "Fabricated video quote."},
                },
            },
        ],
    }
    analyzer._apply_validated_overrides(clean_race, ai_race, youtube_transcript=yt_ctx, news_intel=news_ctx)
    aud_after = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in clean_race["scored_runners"]}
    assert aud_after[1]["turf_press_intel"]["score"] > 6.5
    assert aud_after[1]["youtube_transcripts"]["score"] > 6.0
    assert aud_after[2]["turf_press_intel"]["score"] == NEUTRAL_SCORE
    assert aud_after[2]["youtube_transcripts"]["score"] == NEUTRAL_SCORE
    assert aud_after[6]["turf_press_intel"]["score"] == NEUTRAL_SCORE
    assert aud_after[6]["youtube_transcripts"]["score"] == NEUTRAL_SCORE


def test_min_win_odds_floor_and_market_priced_exotic_anchor_gate():
    from pipeline.src.engine.pricing import MIN_EXOTIC_ANCHOR_ODDS, MIN_WIN_ODDS

    assert MIN_WIN_ODDS == 1.50
    assert MIN_EXOTIC_ANCHOR_ODDS == 1.40

    track_meta = {"name": "Sunshine Coast", "home_straight_m": 400, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 5.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    # 1) Heavy $1.10 odds-on favourite -> Win (All) skipped (< $1.50) AND all Exotics skipped (anchor < $1.40)
    odds_on_race = _sample_race(field_size=9)
    odds_on_race["runners"][0]["opening_win"] = 1.15
    odds_on_race["runners"][0]["live_win"] = 1.10
    odds_on_race["runners"][1]["opening_win"] = 6.0
    odds_on_race["runners"][1]["live_win"] = 6.0
    odds_on_race["scored_runners"] = score_race_23pt(odds_on_race, track_meta, weather)
    priced = price_and_generate_bets(odds_on_race)

    ws = priced["win_selection"]
    assert ws["skipped"] is True
    assert ws["unit_stake"] == 0.0
    assert ws["skip_badge"] == "SKIP · ODDS-ON < $1.50"
    assert "$1.50 min" in ws["skip_reason"]

    for ek in ("exacta", "trifecta", "first4"):
        assert priced["exotics"][ek]["skipped"] is True
        assert priced["exotics"][ek]["unit_stake"] == 0.0
        assert priced["exotics"][ek]["skip_badge"] == "SKIP · ODDS-ON ANCHOR"
        assert "$1.40 min" in priced["exotics"][ek]["skip_reason"]

    # Settlement must exclude skipped Win & Exotics while preserving top_runner_factor_populated & top_runner_won
    odds_on_race.update(priced)
    top_nums = [r["runner_number"] for r in odds_on_race["top_10"][:4]]
    results = [
        {"position": idx + 1, "runner_number": rn, "name": f"Runner {rn}", "barrier": idx + 1, "margin_length": idx * 0.5}
        for idx, rn in enumerate(top_nums)
    ]
    settled = settle_race(odds_on_race, results, {"best_tote_win": {str(top_nums[0]): 1.10}, "exacta": 2.00})
    assert settled["win_all"] is None
    assert settled["win_overlay"] is None
    assert settled["win_skipped_reason"] is not None
    assert settled["top_runner_won"] is True
    assert settled["exacta"] is None
    assert isinstance(settled["top_runner_factor_populated"], dict)
    assert len(settled["top_runner_factor_populated"]) == 25

    # 2) $1.60 anchor (passes $1.50 Win & $1.40 anchor floor) where model #3 is market 2nd fav ($2.20):
    # Even if model #2 is $21 (so [1,2] alone looks like $18), covered combo [1,3] has live-market $1 div < $10 -> Exacta MUST skip!
    hidden_short_ex = {
        "race_id": "race-market-priced-exotic",
        "scored_runners": [
            {"runner_number": 1, "name": "Fav A", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 68.0, "opening_win": 1.65, "live_win": 1.60, "market_fluc": {"direction": "Steady", "fluc_pct": 3.1}},
            {"runner_number": 2, "name": "Model 2nd Longie", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 63.0, "opening_win": 21.0, "live_win": 21.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 3, "name": "Mkt 2nd Fav", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 59.0, "opening_win": 2.30, "live_win": 2.20, "market_fluc": {"direction": "Steady", "fluc_pct": 4.5}},
            {"runner_number": 4, "name": "R4", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 52.0, "opening_win": 31.0, "live_win": 31.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 5, "name": "R5", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 51.0, "opening_win": 41.0, "live_win": 41.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 6, "name": "R6", "barrier": 6, "jockey": "J6", "trainer": "T6", "composite_score": 50.0, "opening_win": 51.0, "live_win": 51.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 7, "name": "R7", "barrier": 7, "jockey": "J7", "trainer": "T7", "composite_score": 49.0, "opening_win": 61.0, "live_win": 61.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
        ],
    }
    p_mkt = price_and_generate_bets(hidden_short_ex)
    assert p_mkt["win_selection"]["skipped"] is False  # $1.60 >= $1.50
    assert p_mkt["exotics"]["exacta"]["skipped"] is True
    assert p_mkt["exotics"]["exacta"]["est_anchor_div"] < 10.00


def test_first_starter_trial_recency_jockey_tier_fallback_multistart_stewards_and_populated_flags():
    from datetime import datetime, timezone
    from pipeline.src.engine.scorer_23pt import compute_meeting_bias
    from pipeline.src.sources.youtube import _parse_timedtext_xml
    from pipeline.src.sources.youtube_feed import parse_venue_youtube_google_rss

    track_meta = {"name": "Bendigo", "home_straight_m": 420, "turning": "Anti-clockwise", "tier": "Provincial"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    race = _sample_race(field_size=8)
    race["date"] = "2026-12-01"
    race["meeting_name"] = "Bendigo"
    race["tier"] = "Provincial"

    # Runner 1: First starter (no race starts) WITH pre-race trial 14 days prior -> #10 trial recency fallback (7.0, populated=True)
    race["runners"][0]["last_twenty_starts"] = ""
    race["runners"][0]["past_performances"] = []
    race["runners"][0]["trial_runs"] = [
        {"start_date": "2026-11-17", "venue": "Cranbourne", "position": 1, "margin": 0.0, "is_trial": True},
        {"start_date": "2026-12-05", "venue": "Future", "position": 1, "margin": 0.0, "is_trial": True},  # filtered out
    ]

    # Runner 2: Jockey has 0 course starts at Bendigo, but has Provincial last_50_starts -> #15 venue-tier Bayes fallback (not 5.0!)
    race["runners"][1]["jockey"] = "Provincial Rider"
    race["runners"][1]["jockey_stats"] = {
        "last_50_starts": {"number_of_starts": 50, "number_of_wins": 10, "number_of_seconds": 7, "number_of_thirds": 5},
    }

    # Runner 3: Jockey has 2 course starts (< 5) AND explicit Provincial tier stats -> blends course + tier with Bayes shrinkage
    race["runners"][2]["jockey"] = "Apprentice Rider"
    race["runners"][2]["jockey_stats"] = {
        "track": {"number_of_starts": 2, "number_of_wins": 0, "number_of_seconds": 0, "number_of_thirds": 0},
        "provincial": {"number_of_starts": 40, "number_of_wins": 8, "number_of_seconds": 6, "number_of_thirds": 4},
    }

    # Runner 4: Multi-start stewards excuse buried in start #8 (not last start) -> MUST still be captured!
    race["runners"][3]["past_performances"] = [
        {"start_date": f"2026-11-{20 - idx:02d}", "position": 4, "venue": "Geelong"}
        for idx in range(7)
    ] + [
        {"start_date": "2026-09-10", "position": 5, "venue": "Sandown", "in_running_comment": "Badly held up and checked at the 300m."},
    ]

    # Runner 5: Dated run 55 days ago -> valid neutral 5.0 reading on #10 days_since_run MUST still have populated=True!
    race["runners"][4]["past_performances"] = [{"start_date": "2026-10-07", "position": 3, "venue": "Geelong"}]

    # Fair-track meeting bias (1 earlier race -> Neutral bias, score=5.0, MUST have populated=True!)
    fair_bias = {
        "sample_size": 1,
        "pace_bias": "Neutral",
        "barrier_bias": "Neutral",
        "summary": "From 1 race(s): Pace=Neutral (0 on-pace / 0 closers), Rail/Draw=Neutral (0 inside / 0 wide).",
    }

    scored = score_race_23pt(race, track_meta, weather, meeting_bias=fair_bias)
    aud = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in scored}

    # 1) First-starter trial recency fallback (#10)
    assert aud[1]["days_since_run"]["has_data"] is True
    assert aud[1]["days_since_run"]["populated"] is True
    assert aud[1]["days_since_run"]["score"] == 7.0
    assert "14 days since last pre-race trial" in aud[1]["days_since_run"]["reason"]

    # 2) Honest #15 jockey_course_record: NEVER inject L50/tier fallback when 0 course starts;
    #    genuine course starts (e.g. Runner 3 has 2 real course starts) shrink cleanly via Bayes k=25!
    assert aud[2]["jockey_course_record"]["populated"] is False
    assert aud[2]["jockey_course_record"]["has_data"] is False
    assert aud[2]["jockey_course_record"]["score"] == NEUTRAL_SCORE
    assert aud[2]["jockey_course_record"]["reason"] == "Course-specific jockey sample unavailable."
    assert aud[3]["jockey_course_record"]["populated"] is True
    assert "from 2 course rides" in aud[3]["jockey_course_record"]["reason"]

    # 3) Multi-start stewards capture from start #8 (#21)
    assert aud[4]["stewards_comments"]["populated"] is True
    assert aud[4]["stewards_comments"]["score"] >= 7.0
    assert "checked" in aud[4]["stewards_comments"]["reason"].lower()

    # 4) Valid neutral 5.0 readings tracked as populated=True (fair track #4, calm wind #3, 55d spacing #10)
    assert aud[5]["days_since_run"]["score"] == NEUTRAL_SCORE
    assert aud[5]["days_since_run"]["populated"] is True
    assert aud[5]["current_meeting_bias"]["score"] == NEUTRAL_SCORE
    assert aud[5]["current_meeting_bias"]["populated"] is True
    assert aud[5]["wind_impact"]["score"] == NEUTRAL_SCORE
    assert aud[5]["wind_impact"]["populated"] is True
    # Missing text factor remains populated=False
    assert aud[5]["youtube_transcripts"]["populated"] is False

    # 5) YouTube timedtext XML parser & venue Google/YouTube RSS strict < cutoff_utc filter
    tt_xml = """<?xml version="1.0" encoding="utf-8" ?><transcript>
      <text start="1.2" dur="3.5">Bendigo Race 1 preview &amp; best bets.</text>
      <text start="5.0" dur="4.0">Runner 1 flies off a sharp Cranbourne jumpout.</text>
    </transcript>"""
    parsed_tt = _parse_timedtext_xml(tt_xml)
    assert "Bendigo Race 1 preview & best bets." in parsed_tt
    assert "Runner 1 flies off a sharp Cranbourne jumpout." in parsed_tt

    g_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Bendigo Racing Tips &amp; Preview | Get On Extra - YouTube</title>
        <link>https://www.youtube.com/watch?v=abcDEF12345</link>
        <pubDate>Mon, 30 Nov 2026 21:00:00 GMT</pubDate>
        <description>Racing.com Bendigo Tuesday thoroughbred preview and best bets.</description>
      </item>
      <item>
        <title>Bendigo Post-Race Replay &amp; Results - YouTube</title>
        <link>https://www.youtube.com/watch?v=postRACE999</link>
        <pubDate>Mon, 30 Nov 2026 22:00:00 GMT</pubDate>
        <description>Full race replay</description>
      </item>
      <item>
        <title>Bendigo Late Tips After Jump - YouTube</title>
        <link>https://www.youtube.com/watch?v=lateVID8888</link>
        <pubDate>Tue, 01 Dec 2026 03:00:00 GMT</pubDate>
        <description>Bendigo tips</description>
      </item>
    </channel></rss>"""
    cutoff = datetime(2026, 12, 1, 1, 0, 0, tzinfo=timezone.utc)
    vids = parse_venue_youtube_google_rss(g_rss, "Bendigo", cutoff_utc=cutoff, lookback_hours=72.0)
    assert len(vids) == 1
    assert vids[0]["video_id"] == "abcDEF12345"


def test_afternoon_ingest_preserves_locked_races_and_recovers_uningested_started_races(tmp_path, monkeypatch):
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.jobs import morning_ingest

    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))

    # Pre-seed R1 as an already-locked morning race that has since finished/jumped
    locked_r1 = {
        "race_id": "wf-r1",
        "date": "2026-12-02",
        "meeting_slug": "warwick-farm",
        "meeting_name": "Warwick Farm",
        "state": "NSW",
        "tier": "Metro",
        "race_number": 1,
        "name": "Race 1 Locked",
        "status": "Final",
        "advertised_start": "2026-12-02T01:30:00Z",
        "baseline_analyzed": True,
        "pre_jump_analyzed": True,
        "settled": False,
        "win_selection": {"runner_number": 1, "name": "Locked Pick", "live_price": 3.2},
        "scored_runners": [{"runner_number": 1, "name": "Locked Pick", "composite_score": 71.5}],
        "top_10": [{"runner_number": 1, "name": "Locked Pick", "probabilities": {"win": 0.35}}],
    }
    store.set_doc("races", "wf-r1", locked_r1, merge=False)

    fake_meeting = {
        "meeting_id": "m-wf",
        "meeting_slug": "warwick-farm",
        "date": "2026-12-02",
        "name": "Warwick Farm",
        "display_name": "Warwick Farm",
        "state": "NSW",
        "tier": "Metro",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "quaddie_races": [],
        "track_meta": {"name": "Warwick Farm", "state": "NSW", "tier": "Metro", "home_straight_m": 326, "turning": "Clockwise", "aliases": ["Warwick Farm"]},
        "races": [
            {"race_id": "wf-r1", "race_number": 1, "name": "Race 1 Locked", "start_time": "2026-12-02T01:30:00Z", "status": "Final"},
            {"race_id": "wf-r2", "race_number": 2, "name": "Race 2 Missed Morning", "start_time": "2026-12-02T02:05:00Z", "status": "Final"},
            {"race_id": "wf-r3", "race_number": 3, "name": "Race 3 Upcoming Night", "start_time": "2099-12-02T10:00:00Z", "status": "Open"},
        ],
    }

    def _mk_event(rid: str, rnum: int, status: str):
        base = _sample_race(field_size=7)
        base["race_id"] = rid
        base["race_number"] = rnum
        base["status"] = status
        base["advertised_start"] = "2026-12-02T02:05:00Z" if rnum == 2 else "2099-12-02T10:00:00Z"
        base["results"] = [{"position": 1, "runner_number": 1, "name": "Runner 1", "barrier": 1, "margin_length": 0.0}] if status == "Final" else []
        base["dividends"] = {"exacta": 14.0} if status == "Final" else {}
        base["runners"][0]["flucs"] = [4.0, 3.3, 2.8]  # final SP 2.8 must NOT leak when recovering R2!
        base["runners"][0]["opening_win"] = 4.0
        base["runners"][0]["live_win"] = 2.8
        return base

    fetched_ids = []

    class _FakeLadbrokes:
        def __init__(self, http): pass
        def fetch_aus_meetings(self, date_str, include_country=False, include_country_features=True):
            return [fake_meeting]
        def fetch_race_event(self, race_id, use_cache=True):
            fetched_ids.append(race_id)
            if race_id == "wf-r2":
                return _mk_event("wf-r2", 2, "Final")
            return _mk_event("wf-r3", 3, "Open")

    class _FakeWeather:
        def __init__(self, http): pass
        def fetch_track_weather(self, meta):
            return {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    class _FakeYt:
        def __init__(self, http): self.last_matched_videos = []
        def fetch_recent_channel_videos(self, **kwargs): return []
        def fetch_meeting_transcript(self, **kwargs): return [], ""

    class _FakeNews:
        def __init__(self, http): self.last_matched_articles = []
        def fetch_daily_articles(self, **kwargs): return []
        def fetch_meeting_news(self, **kwargs): return [], ""

    class _FakeNsw:
        def __init__(self, http): pass
        def fetch_recent_trials(self, *args, **kwargs): return {}
        def fetch_ladbrokes_daily_blog_html(self, *args, **kwargs): return ""
        def fetch_meeting_pre_stewards(self, *args, **kwargs): return False, {}

    monkeypatch.setattr(morning_ingest, "FirestoreStore", lambda dry_run=False: store)
    monkeypatch.setattr(morning_ingest, "LadbrokesSource", _FakeLadbrokes)
    monkeypatch.setattr(morning_ingest, "WeatherSource", _FakeWeather)
    monkeypatch.setattr(morning_ingest, "YouTubeFeedDiscovery", _FakeYt)
    monkeypatch.setattr(morning_ingest, "NewsRssSource", _FakeNews)
    monkeypatch.setattr(morning_ingest, "NswFreeFieldsSource", _FakeNsw)
    monkeypatch.setattr(morning_ingest, "GeminiBatchAnalyzer", lambda: GeminiBatchAnalyzer(api_key=""))

    morning_ingest.run_morning_ingest(date_str="2026-12-02", dry_run=True, force=False, evening_refresh=True)

    # 1) R1 (already locked & started) was NEVER refetched or overwritten!
    assert "wf-r1" not in fetched_ids
    r1_saved = store.get_doc("races", "wf-r1")
    assert r1_saved["win_selection"]["name"] == "Locked Pick"
    assert r1_saved["scored_runners"][0]["composite_score"] == 71.5

    # 2) R2 (uningested & already Final) was RECOVERED blind (pre-jump flucs[-2] = 3.3, NOT final SP 2.8, results scrubbed)
    r2_saved = store.get_doc("races", "wf-r2")
    assert r2_saved is not None
    assert r2_saved["baseline_analyzed"] is True
    assert r2_saved["recovered_post_jump"] is True
    assert r2_saved["results"] == []
    r2_runner1 = next(r for r in r2_saved["scored_runners"] if r["runner_number"] == 1)
    assert r2_runner1["opening_win"] == 4.0
    assert r2_runner1["live_win"] == 3.3

    # 3) R3 (upcoming Open) was ingested normally & meeting doc retains ALL 3 races (never drops to 0R)
    assert store.get_doc("races", "wf-r3") is not None
    m_doc = store.get_doc("meetings", "2026-12-02_warwick-farm")
    assert m_doc["race_count"] == 3
    assert set(m_doc["race_ids"]) == {"wf-r1", "wf-r2", "wf-r3"}


def test_youtube_data_api_playlist_duration_filter_and_native_gemini_file_uri_cache(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.sources.news_rss import archive_pre_race_intel, load_archived_youtube_sentiments
    from pipeline.src.sources.youtube import parse_iso8601_duration_seconds
    from pipeline.src.sources.youtube_feed import (
        YouTubeFeedDiscovery,
        channel_id_to_uploads_playlist,
        format_youtube_sentiments_text,
    )

    assert channel_id_to_uploads_playlist("UCn0dCf3kt0tGfU9_yXayY7Q") == "UUn0dCf3kt0tGfU9_yXayY7Q"
    assert parse_iso8601_duration_seconds("PT18M45S") == 1125
    assert parse_iso8601_duration_seconds("PT1H5M0S") == 3900
    assert parse_iso8601_duration_seconds("PT30M0S") == 1800

    # Mock YouTube Data API v3 playlistItems.list (UU...) + batched videos.list (duration <= 30m + strict < cutoff_utc)
    cutoff = datetime(2026, 12, 2, 1, 0, 0, tzinfo=timezone.utc)
    api_calls = []

    def _fake_yt_api_get(self, endpoint, params):
        api_calls.append((endpoint, dict(params)))
        if endpoint == "playlistItems":
            return {
                "items": [
                    {
                        "snippet": {"title": "Warwick Farm Wednesday Preview & Best Bets", "description": "Full tips for Warwick Farm"},
                        "contentDetails": {"videoId": "vidGood1234", "videoPublishedAt": "2026-12-01T21:00:00Z"},
                    },
                    {
                        "snippet": {"title": "Warwick Farm 45-Minute Deep Dive Podcast", "description": "Long show"},
                        "contentDetails": {"videoId": "vidLong5678", "videoPublishedAt": "2026-12-01T20:00:00Z"},
                    },
                    {
                        "snippet": {"title": "Warwick Farm Post-Cutoff Late Video", "description": "After race 1"},
                        "contentDetails": {"videoId": "vidPost9999", "videoPublishedAt": "2026-12-02T03:00:00Z"},
                    },
                    {
                        "snippet": {"title": "Warwick Farm Full Race Replays & Results", "description": "Post race"},
                        "contentDetails": {"videoId": "vidRply1111", "videoPublishedAt": "2026-12-01T22:00:00Z"},
                    },
                ]
            }
        if endpoint == "videos":
            return {
                "items": [
                    {"id": "vidGood1234", "contentDetails": {"duration": "PT16M20S"}, "snippet": {"liveBroadcastContent": "none", "description": "Warwick Farm tips"}},
                    {"id": "vidLong5678", "contentDetails": {"duration": "PT46M10S"}, "snippet": {"liveBroadcastContent": "none", "description": "Long podcast"}},
                ]
            }
        return {}

    disc = YouTubeFeedDiscovery(PoliteHttpClient(), api_key="fake-yt-key")
    disc.cfg = {"lookback_hours": 72, "max_videos_per_meeting": 3, "channels": [{"name": "Racing.com", "channel_id": "UCn0dCf3kt0tGfU9_yXayY7Q"}]}
    monkeypatch.setattr(YouTubeFeedDiscovery, "_yt_api_get", _fake_yt_api_get)

    vids = disc.fetch_recent_channel_videos(lookback_hours=72.0, upper_bound_utc=cutoff, historical=True)
    # Only vidGood1234 survives (vidLong5678 > 30m, vidPost9999 >= cutoff, vidRply1111 post-race replay!)
    assert len(vids) == 1
    assert vids[0]["video_id"] == "vidGood1234"
    assert vids[0]["duration_seconds"] == 980
    assert api_calls[0][0] == "playlistItems" and api_calls[0][1]["playlistId"] == "UUn0dCf3kt0tGfU9_yXayY7Q"
    assert api_calls[1][0] == "videos" and "vidGood1234" in api_calls[1][1]["id"]

    # Native Gemini FileData(file_uri=watch_url) extraction once per meeting + Firestore pre_race_intel caching
    captured_parts = []
    analyzer = GeminiBatchAnalyzer(api_key="fake-gemini-key")

    def _fake_gemini_call(self, client, types_mod, prompt):
        captured_parts.append(prompt)
        return {
            "runners": {
                "Runner 1": {"score": 8.1, "note": "Racing.com panelist best bet off sharp Warwick Farm trial."},
                "Runner 2": {"score": 3.4, "note": "Knocked for tricky wide gate."},
            }
        }

    monkeypatch.setattr(GeminiBatchAnalyzer, "_call_gemini_with_retry", _fake_gemini_call)
    sentiments, extracted_ids = analyzer.extract_youtube_runner_sentiments(
        meeting_name="Warwick Farm",
        video_records=vids,
        runner_names=["Runner 1", "Runner 2", "Runner 3"],
    )
    assert extracted_ids == ["vidGood1234"]
    assert "runner1" in sentiments and sentiments["runner1"]["score"] == 8.1
    assert "runner2" in sentiments and sentiments["runner2"]["score"] == 3.4
    # Verify native FileData(file_uri=https://www.youtube.com/watch?v=vidGood1234) part was passed!
    assert len(captured_parts) == 1
    assert captured_parts[0][0].file_data.file_uri == "https://www.youtube.com/watch?v=vidGood1234"

    # Persist in Firestore pre_race_intel and verify zero re-extraction on cached reload
    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))
    archive_pre_race_intel(
        store=store,
        date_str="2026-12-02",
        meeting_slug="warwick-farm",
        meeting_name="Warwick Farm",
        cutoff_utc=cutoff,
        yt_videos=vids,
        yt_runner_sentiments=sentiments,
        yt_extracted_video_ids=extracted_ids,
    )
    loaded_sent, loaded_ids = load_archived_youtube_sentiments(store, "2026-12-02", "warwick-farm", cutoff_utc=cutoff)
    assert loaded_ids == ["vidGood1234"]
    assert loaded_sent["runner1"]["score"] == 8.1

    # Re-calling extraction with already_extracted_ids skips Gemini completely (0 extra video calls!)
    new_s, new_ids = analyzer.extract_youtube_runner_sentiments(
        meeting_name="Warwick Farm",
        video_records=vids,
        runner_names=["Runner 1", "Runner 2"],
        already_extracted_ids=loaded_ids,
    )
    assert new_s == {} and new_ids == [] and len(captured_parts) == 1

    # Inject cached YouTube sentiments into score_race_23pt -> #23 youtube_transcripts flips POPULATED & non-neutral!
    race = _sample_race(field_size=7)
    track_meta = {"name": "Warwick Farm", "home_straight_m": 326, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    scored = score_race_23pt(
        race,
        track_meta,
        weather,
        youtube_transcript=format_youtube_sentiments_text(loaded_sent),
        youtube_runner_sentiments=loaded_sent,
    )
    aud = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in scored}
    assert aud[1]["youtube_transcripts"]["populated"] is True and aud[1]["youtube_transcripts"]["score"] == 8.1
    assert aud[2]["youtube_transcripts"]["populated"] is True and aud[2]["youtube_transcripts"]["score"] == 3.4
    assert aud[3]["youtube_transcripts"]["populated"] is False and aud[3]["youtube_transcripts"]["score"] == NEUTRAL_SCORE

    # Regression guard: per-race Gemini returning "No data available" MUST NOT wipe already-populated native YouTube sentiments!
    race["scored_runners"] = scored
    stub_ai_race = {
        "race_id": race["race_id"],
        "runners": [
            {
                "runner_number": 1,
                "factor_overrides": {
                    "youtube_transcripts": {"score": 5.0, "reason": "No data available"},
                },
            },
            {
                "runner_number": 3,
                "factor_overrides": {
                    "youtube_transcripts": {"score": 8.9, "reason": "Hallucinated video tip"},
                },
            },
        ],
    }
    analyzer._apply_validated_overrides(race, stub_ai_race, youtube_transcript=format_youtube_sentiments_text(loaded_sent))
    aud_after = {r["runner_number"]: {a["key"]: a for a in r["audit_23pt"]} for r in race["scored_runners"]}
    assert aud_after[1]["youtube_transcripts"]["populated"] is True and aud_after[1]["youtube_transcripts"]["score"] == 8.1
    assert aud_after[3]["youtube_transcripts"]["populated"] is False and aud_after[3]["youtube_transcripts"]["score"] == NEUTRAL_SCORE


def test_morning_ingest_cron_jitter_guard_and_recovered_race_auto_settlement(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.jobs import morning_ingest, post_race_settle

    syd = ZoneInfo("Australia/Sydney")

    # 1) Delayed morning GitHub cron firing at 10:10 AM or 11:12 AM AEDT must NEVER skip
    monkeypatch.setenv("EVENT_SCHEDULE", "15 21 * * *")
    delayed_1010 = datetime(2026, 12, 3, 10, 10, tzinfo=syd)
    delayed_1112 = datetime(2026, 12, 3, 11, 12, tzinfo=syd)
    assert morning_ingest.should_run_morning_window(force=False, now_syd=delayed_1010) is True
    assert morning_ingest.should_run_morning_window(force=False, now_syd=delayed_1112) is True
    assert morning_ingest.is_evening_refresh_run(force=False, now_syd=delayed_1010) is False
    assert morning_ingest.is_evening_refresh_run(force=False, now_syd=delayed_1112) is False

    # 2) Pre-evening refresh cron always runs as evening_refresh=True (even if delayed to 18:45 AEDT)
    monkeypatch.setenv("EVENT_SCHEDULE", morning_ingest.EVENING_REFRESH_CRON)
    delayed_1845 = datetime(2026, 12, 3, 18, 45, tzinfo=syd)
    assert morning_ingest.should_run_morning_window(force=False, now_syd=delayed_1845) is True
    assert morning_ingest.is_evening_refresh_run(force=False, now_syd=delayed_1845) is True

    # 3) Local run without EVENT_SCHEDULE allows 06..20 Sydney and rejects 03 AM
    monkeypatch.delenv("EVENT_SCHEDULE", raising=False)
    assert morning_ingest.should_run_morning_window(force=False, now_syd=delayed_1010) is True
    assert morning_ingest.should_run_morning_window(force=False, now_syd=datetime(2026, 12, 3, 3, 0, tzinfo=syd)) is False

    # 4) post_race_settle settles recovered_post_jump=True races automatically (even if advertised_start were unparsed/future)
    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))
    race = _sample_race(field_size=7)
    race["race_id"] = "gosford-r1-rec"
    race["date"] = "2026-12-03"
    race["meeting_slug"] = "gosford"
    race["meeting_name"] = "Gosford"
    race["state"] = "NSW"
    race["tier"] = "Provincial"
    race["status"] = "Open"
    race["advertised_start"] = "2099-12-03T02:00:00Z"  # intentionally future to prove recovered_post_jump forces fetch!
    race["baseline_analyzed"] = True
    race["pre_jump_analyzed"] = False
    race["settled"] = False
    race["recovered_post_jump"] = True
    track_meta = {"name": "Gosford", "home_straight_m": 262, "turning": "Clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race["scored_runners"] = score_race_23pt(race, track_meta, weather)
    race.update(price_and_generate_bets(race))
    store.set_doc("races", race["race_id"], race, merge=False)
    store.set_doc("meetings", "2026-12-03_gosford", {"meeting_slug": "gosford", "date": "2026-12-03", "display_name": "Gosford", "quaddie_races": []}, merge=False)

    top_num = race["win_selection"]["runner_number"]
    fake_results = [
        {"position": 1, "runner_number": top_num, "name": f"Runner {top_num}", "barrier": 1, "margin_length": 0.0},
        {"position": 2, "runner_number": 2 if top_num != 2 else 3, "name": "Second", "barrier": 2, "margin_length": 1.0},
        {"position": 3, "runner_number": 4, "name": "Third", "barrier": 4, "margin_length": 2.0},
        {"position": 4, "runner_number": 5, "name": "Fourth", "barrier": 5, "margin_length": 3.0},
    ]

    class _FakeSettleLadbrokes:
        def __init__(self, http): pass
        def fetch_race_event(self, race_id, use_cache=True):
            return {
                "race_id": race_id,
                "status": "Final",
                "results": fake_results,
                "dividends": {"best_tote_win": {str(top_num): 4.20}, "exacta": 18.50},
                "runners": [{"runner_number": i, "is_scratched": False} for i in range(1, 8)],
            }

    class _FakeBetfair:
        def __init__(self, http): pass
        def fetch_daily_bsp(self, date_str): return {}

    monkeypatch.setattr(post_race_settle, "LadbrokesSource", _FakeSettleLadbrokes)
    monkeypatch.setattr(post_race_settle, "BetfairBspSource", _FakeBetfair)

    post_race_settle.run_settlement_for_date("2026-12-03", store=store, http=PoliteHttpClient())

    saved_race = store.get_doc("races", "gosford-r1-rec")
    saved_settlement = store.get_doc("settlements", "gosford-r1-rec")
    assert saved_race["settled"] is True
    assert saved_race["status"] == "Settled"
    assert saved_settlement is not None
    assert saved_settlement["win_all"]["won"] is True
    assert saved_settlement["win_all"]["return"] == 42.0
    assert saved_settlement["win_all"]["profit"] == 32.0

    # 5) Verify morning_ingest automatically triggers run_settlement_for_date when auto_settle_recovered=True
    settled_dates = []
    monkeypatch.setattr(morning_ingest, "run_settlement_for_date", lambda d, store, http: settled_dates.append(d))
    fake_m = {
        "meeting_id": "m-gos",
        "meeting_slug": "gosford",
        "date": "2026-12-03",
        "name": "Gosford",
        "display_name": "Gosford",
        "state": "NSW",
        "tier": "Provincial",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "quaddie_races": [],
        "track_meta": {"name": "Gosford", "state": "NSW", "tier": "Provincial", "home_straight_m": 262, "turning": "Clockwise", "aliases": ["Gosford"]},
        "races": [{"race_id": "gos-r2-rec", "race_number": 2, "name": "R2 Late", "start_time": "2026-12-03T02:00:00Z", "status": "Final"}],
    }

    class _FakeRecLadbrokes:
        def __init__(self, http): pass
        def fetch_aus_meetings(self, date_str, include_country=False, include_country_features=True): return [fake_m]
        def fetch_race_event(self, race_id, use_cache=True):
            ev = _sample_race(field_size=7)
            ev["race_id"] = race_id
            ev["race_number"] = 2
            ev["status"] = "Final"
            ev["advertised_start"] = "2026-12-03T02:00:00Z"
            ev["results"] = fake_results
            ev["dividends"] = {"best_tote_win": {str(top_num): 4.20}}
            return ev

    class _FakeW:
        def __init__(self, http): pass
        def fetch_track_weather(self, meta): return {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    class _FakeY:
        def __init__(self, http): self.last_matched_videos = []
        def fetch_recent_channel_videos(self, **kwargs): return []
        def fetch_meeting_transcript(self, **kwargs): return [], ""

    class _FakeN:
        def __init__(self, http): self.last_matched_articles = []
        def fetch_daily_articles(self, **kwargs): return []
        def fetch_meeting_news(self, **kwargs): return [], ""

    class _FakeFF:
        def __init__(self, http): pass
        def fetch_recent_trials(self, *args, **kwargs): return {}
        def fetch_ladbrokes_daily_blog_html(self, *args, **kwargs): return ""
        def fetch_meeting_pre_stewards(self, *args, **kwargs): return False, {}

    monkeypatch.setattr(morning_ingest, "FirestoreStore", lambda dry_run=False: store)
    monkeypatch.setattr(morning_ingest, "LadbrokesSource", _FakeRecLadbrokes)
    monkeypatch.setattr(morning_ingest, "WeatherSource", _FakeW)
    monkeypatch.setattr(morning_ingest, "YouTubeFeedDiscovery", _FakeY)
    monkeypatch.setattr(morning_ingest, "NewsRssSource", _FakeN)
    monkeypatch.setattr(morning_ingest, "NswFreeFieldsSource", _FakeFF)
    monkeypatch.setattr(morning_ingest, "GeminiBatchAnalyzer", lambda: GeminiBatchAnalyzer(api_key=""))

    morning_ingest.run_morning_ingest(
        date_str="2026-12-03",
        dry_run=True,
        force=False,
        evening_refresh=True,
        auto_settle_recovered=True,
    )
    assert settled_dates == ["2026-12-03"]


def test_v1_1_weights_shadow_v1_0_tracking_and_pre_jump_top_fluc_benchmark():
    from pipeline.src.engine.scorer_24pt import (
        extract_pre_jump_top_fluc,
        load_factor_weights,
        load_factor_weights_v1,
        rescore_runners_with_weights,
        resolve_model_version_for_date,
        score_race_25pt,
    )
    from pipeline.src.engine.settlement import settle_meeting_quaddie

    # 1) Verify v1.0 -> v1.1 exact +20% relative YouTube boost & unchanged relative proportions across all 24 Keep factors
    v1_cfg = load_factor_weights_v1()
    v11_cfg = load_factor_weights()
    v1_map = {f["key"]: float(f["weight"]) for f in v1_cfg["factors"]}
    v11_map = {f["key"]: float(f["weight"]) for f in v11_cfg["factors"]}

    assert round(sum(v1_map.values()), 6) == 100.0
    assert round(sum(v11_map.values()), 6) == 100.0
    # Active factor_weights.json is now v1.2 (v1.2A Surgical: zeroed #11/#12/#22, trimmed #13+#15=4.5%, renormalized to 100.0)
    assert v11_cfg.get("model_version") == "v1.2"
    assert v11_map["gear_changes"] == 0.0 and v11_map["weight_claims"] == 0.0 and v11_map["trainer_jockey_commentary"] == 0.0
    assert round(v11_map["jockey_form"] + v11_map["jockey_course_record"], 2) == 4.5

    # 2) Model version boundaries: <2026-12-06 -> v1.0, 2026-12-06..2026-12-21 -> v1.1 (retired), >=2026-12-22 -> v1.2
    assert resolve_model_version_for_date("2026-12-05") == "v1.0"
    assert resolve_model_version_for_date("2026-12-06") == "v1.1"
    assert resolve_model_version_for_date("2026-12-21") == "v1.1"
    assert resolve_model_version_for_date("2026-12-22") == "v1.2"

    # 3) Strictly pre-jump Top Fluc excludes post-jump SP (`flucs[-1]`) from post-race Ladbrokes data
    tf_no_sp_leak = extract_pre_jump_top_fluc(
        scored_runner={"opening_win": 4.6, "live_win": 3.8, "flucs": [4.6, 5.2, 3.8]},
        post_race_runner={"flucs": [4.6, 5.2, 3.8, 7.5]},  # final SP drifted to 7.5 -> MUST be excluded!
    )
    assert tf_no_sp_leak == 5.20

    # 4) Parallel v1.2 live vs frozen v1.0 shadow tracking on a 2026-12-22 race where zeroed #12 weight_claims tips the #1 rank
    track_meta = {"name": "Flemington", "home_straight_m": 450, "turning": "Anti-clockwise"}
    weather = {"source": "BOM Hourly API", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race = _sample_race(field_size=7)
    race["race_id"] = "flem-2026-12-22-r1"
    race["date"] = "2026-12-22"
    race["model_version"] = "v1.2"
    race["meeting_slug"] = "flemington"
    race["meeting_name"] = "Flemington"

    for r in race["runners"][:2]:
        r["opening_win"] = 6.0
        r["live_win"] = 5.0
        r["flucs"] = [6.0, 5.5, 5.0]
    race["runners"][1]["barrier"] = race["runners"][0]["barrier"]
    race["runners"][1]["last_twenty_starts"] = race["runners"][0]["last_twenty_starts"]
    race["runners"][1]["jockey"] = race["runners"][0]["jockey"]
    race["runners"][1]["trainer"] = race["runners"][0]["trainer"]

    scored = score_race_25pt(race, track_meta, weather)
    r1 = next(r for r in scored if r["runner_number"] == 1)
    r2 = next(r for r in scored if r["runner_number"] == 2)
    # Give R1 strong weight_claims=9.5 (3.5% in v1.0, 0.0% in v1.2) and R2 strong target_race_prep=8.0 -> R1 wins v1.0, R2 wins v1.2!
    for a in r1["audit_23pt"]:
        a["score"] = 9.5 if a["key"] == "weight_claims" else 5.5
        a["populated"] = True
    for a in r2["audit_23pt"]:
        a["score"] = 2.0 if a["key"] == "weight_claims" else (8.0 if a["key"] == "target_race_prep" else 5.5)
        a["populated"] = True

    v12_scored = rescore_runners_with_weights(scored, v11_cfg)
    v10_scored = rescore_runners_with_weights(scored, v1_cfg)
    assert v12_scored[0]["runner_number"] == 2  # v1.2 ignores inverted weight_claims and picks #2
    assert v10_scored[0]["runner_number"] == 1  # v1.0 shadow still picks #1

    race["scored_runners"] = v12_scored
    race.update(price_and_generate_bets(race, weights_cfg=v11_cfg))
    assert race["win_selection"]["runner_number"] == 2
    assert race["win_selection"]["top_fluc"] == 6.0

    results = [
        {"position": 1, "runner_number": 2, "name": "Runner 2", "barrier": 2, "margin_length": 0.0},
        {"position": 2, "runner_number": 1, "name": "Runner 1", "barrier": 1, "margin_length": 0.8},
        {"position": 3, "runner_number": 3, "name": "Runner 3", "barrier": 3, "margin_length": 1.5},
        {"position": 4, "runner_number": 4, "name": "Runner 4", "barrier": 4, "margin_length": 2.2},
    ]
    settled = settle_race(
        race,
        results=results,
        dividends={"best_tote_win": {"2": 4.80, "1": 4.50}, "exacta": 22.0},
        top_fluc_by_runner={2: 6.20, 1: 6.00},
    )
    assert settled["model_version"] == "v1.2"
    assert settled["win_all"]["runner_number"] == 2
    assert settled["win_all"]["won"] is True
    assert settled["win_all"]["settled_odds"] == 4.80
    assert settled["win_all"]["top_fluc"] == 6.20
    assert settled["win_all"]["top_fluc_return"] == 62.0
    assert settled["win_all"]["top_fluc_profit"] == 52.0
    if settled["win_overlay"]:
        assert settled["win_overlay"]["top_fluc"] == 6.20
        assert settled["win_overlay"]["top_fluc_return"] == 62.0

    # Verify shadow_v1_0 captured #1 losing head-to-head against v1.2 #2 winning!
    sh = settled.get("shadow_v1_0")
    assert sh is not None
    assert sh["model_version"] == "v1.0"
    assert sh["rank_changed"] is True
    assert sh["top_runner_number"] == 1
    assert sh["win_all"]["runner_number"] == 1
    assert sh["win_all"]["won"] is False
    assert sh["win_all"]["top_fluc"] == 6.00

    # Historical v1.0 race (2026-12-05) must NOT attach shadow_v1_0
    hist_race = {**race, "date": "2026-12-05", "model_version": "v1.0"}
    hist_settled = settle_race(hist_race, results=results, dividends={"best_tote_win": {"2": 4.80}})
    assert hist_settled["model_version"] == "v1.0"
    assert "shadow_v1_0" not in hist_settled

    # Verify v1.2 Quaddie settlement also attaches shadow_v1_0.quaddie
    q_races = []
    for rn_idx in range(5, 9):
        qr = {**race, "race_id": f"flem-r{rn_idx}", "race_number": rn_idx, "results": results, "dividends": {"quaddie": 120.0}}
        q_races.append(qr)
    from pipeline.src.engine.pricing import build_meeting_quaddie

    fake_meeting = {
        "meeting_slug": "flemington",
        "date": "2026-12-22",
        "model_version": "v1.2",
        "display_name": "Flemington",
        "tier": "Metro",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "quaddie_races": [5, 6, 7, 8],
    }
    fake_meeting["quaddie_ticket"] = build_meeting_quaddie(fake_meeting, q_races)
    q_settled = settle_meeting_quaddie(fake_meeting, q_races)
    assert q_settled is not None
    assert q_settled["model_version"] == "v1.2"
    assert q_settled.get("shadow_v1_0") is not None
    assert q_settled["shadow_v1_0"]["quaddie"]["category"] == "quaddie"


def test_morning_ingest_skips_new_abandoned_meetings_and_updates_existing_abandoned(tmp_path, monkeypatch):
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.jobs import morning_ingest

    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))

    # Pre-seed an existing morning-ingested meeting (Murray Bridge) that gets heat-abandoned later in the day
    store.set_doc(
        "meetings",
        "2026-12-06_murray-bridge",
        {"meeting_slug": "murray-bridge", "date": "2026-12-06", "display_name": "Murray Bridge", "status": "Open"},
        merge=False,
    )
    store.set_doc(
        "races",
        "mb-r1",
        {
            "race_id": "mb-r1",
            "date": "2026-12-06",
            "meeting_slug": "murray-bridge",
            "meeting_name": "Murray Bridge",
            "race_number": 1,
            "status": "Open",
            "baseline_analyzed": True,
            "settled": False,
        },
        merge=False,
    )

    abandoned_existing = {
        "meeting_id": "m-mb",
        "meeting_slug": "murray-bridge",
        "date": "2026-12-06",
        "name": "Murray Bridge",
        "display_name": "Murray Bridge",
        "state": "SA",
        "status": "Abandoned",
        "tier": "Provincial",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "quaddie_races": [],
        "track_meta": {"name": "Murray Bridge", "state": "SA", "tier": "Provincial", "home_straight_m": 400, "turning": "Anti-clockwise", "aliases": ["Murray Bridge"]},
        "races": [{"race_id": "mb-r1", "race_number": 1, "name": "R1", "start_time": "2026-12-06T02:00:00Z", "status": "Abandoned"}],
    }
    abandoned_new = {
        "meeting_id": "m-new-ab",
        "meeting_slug": "gawler",
        "date": "2026-12-06",
        "name": "Gawler",
        "display_name": "Gawler",
        "state": "SA",
        "status": "Abandoned",
        "tier": "Provincial",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "quaddie_races": [],
        "track_meta": {"name": "Gawler", "state": "SA", "tier": "Provincial", "home_straight_m": 320, "turning": "Anti-clockwise", "aliases": ["Gawler"]},
        "races": [{"race_id": "gaw-r1", "race_number": 1, "name": "R1", "start_time": "2026-12-06T02:30:00Z", "status": "Abandoned"}],
    }

    fetched_race_ids = []

    class _FakeAbLadbrokes:
        def __init__(self, http): pass
        def fetch_aus_meetings(self, date_str, include_country=False, include_country_features=True):
            return [abandoned_existing, abandoned_new]
        def fetch_race_event(self, race_id, use_cache=True):
            fetched_race_ids.append(race_id)
            return {}

    class _FakeW:
        def __init__(self, http): pass
        def fetch_track_weather(self, meta): return {"source": "BOM", "headwind_kmh": 0.0, "wind_speed_kmh": 4.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    class _FakeY:
        def __init__(self, http): self.last_matched_videos = []
        def fetch_recent_channel_videos(self, **kwargs): return []
        def fetch_meeting_transcript(self, **kwargs): return [], ""

    class _FakeN:
        def __init__(self, http): self.last_matched_articles = []
        def fetch_daily_articles(self, **kwargs): return []
        def fetch_meeting_news(self, **kwargs): return [], ""

    class _FakeFF:
        def __init__(self, http): pass
        def fetch_recent_trials(self, *args, **kwargs): return {}
        def fetch_ladbrokes_daily_blog_html(self, *args, **kwargs): return ""
        def fetch_meeting_pre_stewards(self, *args, **kwargs): return False, {}

    monkeypatch.setattr(morning_ingest, "FirestoreStore", lambda dry_run=False: store)
    monkeypatch.setattr(morning_ingest, "LadbrokesSource", _FakeAbLadbrokes)
    monkeypatch.setattr(morning_ingest, "WeatherSource", _FakeW)
    monkeypatch.setattr(morning_ingest, "YouTubeFeedDiscovery", _FakeY)
    monkeypatch.setattr(morning_ingest, "NewsRssSource", _FakeN)
    monkeypatch.setattr(morning_ingest, "NswFreeFieldsSource", _FakeFF)
    monkeypatch.setattr(morning_ingest, "GeminiBatchAnalyzer", lambda: GeminiBatchAnalyzer(api_key=""))

    morning_ingest.run_morning_ingest(date_str="2026-12-06", dry_run=True, force=True, evening_refresh=True)

    # 1) New abandoned meeting (Gawler) was NEVER ingested or fetched
    assert store.get_doc("meetings", "2026-12-06_gawler") is None
    assert store.get_doc("races", "gaw-r1") is None
    assert fetched_race_ids == []

    # 2) Existing meeting (Murray Bridge) & its unsettled race were updated to status="Abandoned"
    assert store.get_doc("meetings", "2026-12-06_murray-bridge")["status"] == "Abandoned"
    assert store.get_doc("races", "mb-r1")["status"] == "Abandoned"


def test_wind_impact_calm_populated_vs_unavailable_missing_and_safe_backfill(tmp_path):
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.jobs.backfill_wind_metadata import run_backfill_wind_metadata
    from pipeline.src.sources.weather import WeatherSource, has_valid_weather_wind

    track_meta = {"name": "Ascot", "lat": -31.9306, "lon": 115.9258, "home_straight_m": 294, "home_straight_bearing": 240, "turning": "Anti-clockwise"}

    # 1) Open-Meteo bom_access_global returning all None slots MUST fall back cleanly to Open-Meteo best_match (no TypeError)
    class _FakeWeatherHttp:
        def __init__(self):
            self.calls = []
        def get_json(self, url, params=None):
            self.calls.append((url, dict(params or {})))
            if params and params.get("models") == "bom_access_global":
                return {
                    "hourly": {
                        "time": [f"2026-12-12T{h:02d}:00" for h in range(24)],
                        "temperature_2m": [None] * 24,
                        "precipitation": [None] * 24,
                        "precipitation_probability": [None] * 24,
                        "wind_speed_10m": [None] * 24,
                        "wind_direction_10m": [None] * 24,
                    }
                }
            return {
                "hourly": {
                    "time": [f"2026-12-12T{h:02d}:00" for h in range(24)],
                    "temperature_2m": [25.0] * 24,
                    "precipitation": [0.0] * 24,
                    "precipitation_probability": [5] * 24,
                    "wind_speed_10m": [4.2] * 24,
                    "wind_direction_10m": [180] * 24,
                }
            }

    w_src = WeatherSource(_FakeWeatherHttp())
    from datetime import date as _date
    today_str = _date.today().strftime("%Y-%m-%d")
    calm_weather = w_src.fetch_track_weather(track_meta, target_date=today_str)
    assert calm_weather["source"] == "Open-Meteo (Best Match)"
    assert calm_weather["wind_kph"] == 4.2
    assert calm_weather["effect"] == "Calm"
    assert has_valid_weather_wind(calm_weather) is True

    # 2) Valid calm-wind 5.0 reading MUST count as POPULATED in scorer & settlement (including shadow_v1_0)
    race_calm = _sample_race(field_size=7)
    race_calm["race_id"] = "ascot-calm-r1"
    race_calm["date"] = "2026-12-12"
    race_calm["model_version"] = "v1.1"
    race_calm["weather"] = calm_weather
    race_calm["scored_runners"] = score_race_25pt(race_calm, track_meta, calm_weather)
    race_calm.update(price_and_generate_bets(race_calm))

    top_calm_aud = {a["key"]: a for a in race_calm["scored_runners"][0]["audit_23pt"]}
    assert top_calm_aud["wind_impact"]["score"] == NEUTRAL_SCORE
    assert top_calm_aud["wind_impact"]["populated"] is True
    assert top_calm_aud["wind_impact"]["has_data"] is True
    assert top_calm_aud["wind_impact"]["wind_kph"] == 4.2

    results = [
        {"position": 1, "runner_number": 1, "name": "Runner 1", "barrier": 1, "margin_length": 0.0},
        {"position": 2, "runner_number": 2, "name": "Runner 2", "barrier": 2, "margin_length": 1.0},
        {"position": 3, "runner_number": 3, "name": "Runner 3", "barrier": 3, "margin_length": 2.0},
        {"position": 4, "runner_number": 4, "name": "Runner 4", "barrier": 4, "margin_length": 3.0},
    ]
    settled_calm = settle_race(race_calm, results, {"best_tote_win": {"1": 3.5}})
    assert settled_calm["wind_kph"] == 4.2
    assert settled_calm["top_runner_factor_populated"]["wind_impact"] is True
    assert settled_calm["top_runner_factor_scores"]["wind_impact"] == NEUTRAL_SCORE
    assert settled_calm["shadow_v1_0"]["top_runner_factor_populated"]["wind_impact"] is True

    # 3) Failed/missing weather fetch ('Unavailable') MUST count as MISSING (populated=False)
    failed_weather = {
        "source": "Unavailable",
        "temperature_c": None,
        "rain_chance_pct": 0,
        "rain_expected_mm": 0.0,
        "wind_speed_kmh": None,
        "wind_kph": None,
        "wind_from_deg": None,
        "wind_compass": "N/A",
        "headwind_kmh": 0.0,
        "crosswind_kmh": 0.0,
        "effect": "No data available",
        "pace_bias": "Neutral",
    }
    assert has_valid_weather_wind(failed_weather) is False
    race_fail = _sample_race(field_size=7)
    race_fail["race_id"] = "ascot-fail-r2"
    race_fail["date"] = "2026-12-12"
    race_fail["model_version"] = "v1.1"
    race_fail["weather"] = failed_weather
    race_fail["scored_runners"] = score_race_25pt(race_fail, track_meta, failed_weather)
    race_fail.update(price_and_generate_bets(race_fail))

    top_fail_aud = {a["key"]: a for a in race_fail["scored_runners"][0]["audit_23pt"]}
    assert top_fail_aud["wind_impact"]["score"] == NEUTRAL_SCORE
    assert top_fail_aud["wind_impact"]["populated"] is False
    assert top_fail_aud["wind_impact"]["has_data"] is False
    assert top_fail_aud["wind_impact"]["wind_kph"] is None

    settled_fail = settle_race(race_fail, results, {"best_tote_win": {"1": 3.5}})
    assert settled_fail["wind_kph"] is None
    assert settled_fail["top_runner_factor_populated"]["wind_impact"] is False
    assert "wind_impact" not in settled_fail["top_runner_factor_scores"]

    # 4) Safe field-level metadata backfill patches BOTH settled & upcoming Ascot 2026-12-12 races
    #    without overwriting live_win, composite_score, rated_price, win_selection, or settled P/L!
    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))
    store.set_doc(
        "meetings",
        "2026-12-12_ascot",
        {"meeting_slug": "ascot", "date": "2026-12-12", "state": "WA", "display_name": "Ascot", "track_meta": track_meta, "weather": failed_weather},
        merge=False,
    )
    # Seed 1 settled race + 1 live upcoming race at Ascot with failed weather
    race_settled_doc = {**race_fail, "race_id": "ascot-r1", "meeting_slug": "ascot", "state": "WA", "status": "Settled", "settled": True, "settlement": settled_fail}
    race_live_doc = {**race_fail, "race_id": "ascot-r8", "meeting_slug": "ascot", "state": "WA", "status": "Open", "settled": False}
    orig_live_win = race_live_doc["scored_runners"][0]["live_win"]
    orig_composite = race_live_doc["scored_runners"][0]["composite_score"]
    orig_rated = race_live_doc["scored_runners"][0]["rated_price"]
    orig_win_sel = dict(race_live_doc["win_selection"])
    orig_settled_profit = settled_fail["win_all"]["profit"]

    store.set_doc("races", "ascot-r1", race_settled_doc, merge=False)
    store.set_doc("races", "ascot-r8", race_live_doc, merge=False)
    store.set_doc("settlements", "ascot-r1", {**settled_fail, "settlement_id": "ascot-r1", "race_id": "ascot-r1", "meeting_slug": "ascot"}, merge=False)

    summary = run_backfill_wind_metadata(start_date="2026-12-12", end_date="2026-12-12", dry_run=True, store=store, weather_src=w_src)
    assert summary["races_patched"] == 2
    assert summary["settled_races_patched"] == 1
    assert summary["upcoming_races_patched"] == 1
    assert summary["ascot_today_populated"] == 2 and summary["ascot_today_total"] == 2

    patched_live = store.get_doc("races", "ascot-r8")
    assert patched_live["wind_kph"] == 4.2
    assert patched_live["scored_runners"][0]["live_win"] == orig_live_win
    assert patched_live["scored_runners"][0]["composite_score"] == orig_composite
    assert patched_live["scored_runners"][0]["rated_price"] == orig_rated
    assert patched_live["win_selection"] == orig_win_sel
    live_wind_aud = next(a for a in patched_live["scored_runners"][0]["audit_23pt"] if a["key"] == "wind_impact")
    assert live_wind_aud["populated"] is True and live_wind_aud["score"] == NEUTRAL_SCORE and live_wind_aud["wind_kph"] == 4.2

    patched_s = store.get_doc("settlements", "ascot-r1")
    assert patched_s["wind_kph"] == 4.2
    assert patched_s["top_runner_factor_populated"]["wind_impact"] is True
    assert patched_s["top_runner_factor_scores"]["wind_impact"] == NEUTRAL_SCORE
    assert patched_s["win_all"]["profit"] == orig_settled_profit
    assert patched_s["shadow_v1_0"]["top_runner_factor_populated"]["wind_impact"] is True


def test_exotic_combination_level_scratching_refunds_and_shadow_parity():
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.engine.settlement import expand_exotic_combos, settle_race, settle_single_exotic

    # Verify Cartesian expansion for Standard Exacta (1,2 / 1,2,3 -> 4 combos) and Banker Exacta (1 / 2,3 -> 2 combos)
    assert len(expand_exotic_combos([[1, 2], [1, 2, 3]])) == 4
    assert len(expand_exotic_combos([[1], [2, 3]])) == 2
    assert len(expand_exotic_combos([[1, 2], [1, 2, 3, 4], [1, 2, 3, 4, 5]])) == 18
    assert len(expand_exotic_combos([[1, 2], [1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 4, 5]])) == 24

    std_exacta = {
        "display": "1,2 / 1,2,3",
        "legs": [[1, 2], [1, 2, 3]],
        "structure": "Standard",
        "unit_stake": 10.0,
        "skipped": False,
    }
    banker_exacta = {
        "display": "1 / 2,3",
        "legs": [[1], [2, 3]],
        "structure": "Banker (Short Fav)",
        "unit_stake": 10.0,
        "skipped": False,
    }
    std_tri = {
        "display": "1,2 / 1,2,3,4 / 1,2,3,4,5",
        "legs": [[1, 2], [1, 2, 3, 4], [1, 2, 3, 4, 5]],
        "structure": "Standard",
        "unit_stake": 10.0,
        "skipped": False,
    }
    std_f4 = {
        "display": "1,2 / 1,2,3,4 / 1,2,3,4 / 1,2,3,4,5",
        "legs": [[1, 2], [1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 4, 5]],
        "structure": "Standard",
        "unit_stake": 10.0,
        "skipped": False,
    }

    # (a) #1 scratched with combos_live > 0: Standard Exacta [[1,2],[1,2,3]] has 4 orig combos:
    #     (1,2),(1,3),(2,1),(2,3). With #1 SCR -> only (2,3) survives (1/4 live -> $2.50 stake, $7.50 refund).
    # (a1) Partial refund on LOSS
    ex_part_loss = settle_single_exotic("exacta", std_exacta, [4, 5, 6, 7], {"exacta": 18.0}, {1}, 2)
    assert ex_part_loss["status"] == "PARTIAL"
    assert ex_part_loss["partial_refund"] is True
    assert ex_part_loss["combos_orig"] == 4 and ex_part_loss["combos_live"] == 1
    assert ex_part_loss["effective_stake"] == 2.50 and ex_part_loss["stake"] == 2.50
    assert ex_part_loss["refund"] == 7.50
    assert ex_part_loss["won"] is False and ex_part_loss["return"] == 0.0
    assert ex_part_loss["profit"] == -2.50

    # (a2) Partial refund on WIN: (2,3) wins with $20 div -> payout uses ORIGINAL flexi share (10/4 = 2.5x) = $50.00!
    #      Net profit = $50.00 - $2.50 = +$47.50 (NOT over-staked on the surviving combo!)
    ex_part_win = settle_single_exotic("exacta", std_exacta, [2, 3, 4, 5], {"exacta": 20.0}, {1}, 2)
    assert ex_part_win["status"] == "PARTIAL"
    assert ex_part_win["won"] is True
    assert ex_part_win["effective_stake"] == 2.50 and ex_part_win["refund"] == 7.50
    assert ex_part_win["return"] == 50.00
    assert ex_part_win["profit"] == 47.50

    # (b) Non-#1 leg scratched (e.g., #3 scratched in Exacta & Trifecta & First 4)
    # Exacta [[1,2],[1,2,3]] with #3 SCR: (1,2),(2,1) survive -> 2/4 live ($5.00 stake, $5.00 ref)
    ex_non1 = settle_single_exotic("exacta", std_exacta, [1, 2, 4, 5], {"exacta": 12.0}, {3}, 2)
    assert ex_non1["status"] == "PARTIAL"
    assert ex_non1["combos_orig"] == 4 and ex_non1["combos_live"] == 2
    assert ex_non1["effective_stake"] == 5.00 and ex_non1["refund"] == 5.00
    assert ex_non1["scratched_runners"] == [3]
    assert ex_non1["won"] is True and ex_non1["return"] == 30.00 and ex_non1["profit"] == 25.00

    # Trifecta [[1,2],[1,2,3,4],[1,2,3,4,5]] (18 combos) with #5 SCR:
    # combos without #5: leg1 in {1,2}(2) * leg2 in {1,2,3,4}\{l1}(3) * leg3 in {1,2,3,4}\{l1,l2}(2) = 12 live!
    tri_non1 = settle_single_exotic("trifecta", std_tri, [6, 7, 8, 9], {"trifecta": 80.0}, {5}, 3)
    assert tri_non1["status"] == "PARTIAL"
    assert tri_non1["combos_orig"] == 18 and tri_non1["combos_live"] == 12
    assert tri_non1["effective_stake"] == 6.67 and tri_non1["refund"] == 3.33
    assert tri_non1["profit"] == -6.67

    # First 4 [[1,2],[1,2,3,4],[1,2,3,4],[1,2,3,4,5]] (24 combos) with #4 SCR:
    # 0 combos survive because 4 distinct runners are required and only {1,2,3,5} remain,
    # wait: {1,2,3,5} has 4 runners, but leg2/leg3 only contain {1,2,3}!
    # So leg1 in {1,2} (2), leg2 in {1,2,3}\{l1} (2), leg3 in {1,2,3}\{l1,l2} (1), leg4 = 5 (1) -> 4 live combos!
    f4_non1 = settle_single_exotic("first4", std_f4, [1, 2, 3, 5], {"first4": 240.0}, {4}, 4)
    assert f4_non1["status"] == "PARTIAL"
    assert f4_non1["combos_orig"] == 24 and f4_non1["combos_live"] == 4
    assert f4_non1["effective_stake"] == 1.67 and f4_non1["refund"] == 8.33
    assert f4_non1["won"] is True and f4_non1["return"] == 100.00 and f4_non1["profit"] == 98.33

    # (c) combos_live == 0 -> FULL VOID ($0 stake, $10 refund, $0 profit)
    # Banker Exacta [[1],[2,3]] with #1 SCR -> 0/2 combos live -> VOID
    ex_void = settle_single_exotic("exacta", banker_exacta, [2, 3, 4, 5], {"exacta": 14.0}, {1}, 2)
    assert ex_void["status"] == "VOID"
    assert ex_void["void"] is True
    assert ex_void["combos_orig"] == 2 and ex_void["combos_live"] == 0
    assert ex_void["effective_stake"] == 0.0 and ex_void["stake"] == 0.0
    assert ex_void["refund"] == 10.0 and ex_void["return"] == 0.0 and ex_void["profit"] == 0.0

    # (d) Unchanged combos_live == combos_orig (scratched runner #9 not in ticket) -> $10 stake unchanged
    ex_full = settle_single_exotic("exacta", std_exacta, [4, 5, 6, 7], {"exacta": 15.0}, {9}, 2)
    assert ex_full["status"] == "SETTLED"
    assert ex_full["partial_refund"] is False and ex_full["void"] is False
    assert ex_full["combos_orig"] == 4 and ex_full["combos_live"] == 4
    assert ex_full["effective_stake"] == 10.0 and ex_full["refund"] == 0.0
    assert ex_full["profit"] == -10.0

    # End-to-end settle_race check verifying shadow_v1_0 receives identical partial/void scratching accounting!
    race = _sample_race(field_size=8)
    race["date"] = "2026-12-12"
    race["model_version"] = "v1.1"
    track_meta = {"name": "Randwick", "home_straight_m": 410, "turning": "Clockwise"}
    weather = {"source": "Open-Meteo", "wind_speed_kmh": 10.0, "wind_kph": 10.0, "rain_expected_mm": 0.0, "effect": "Crosswind"}
    race["scored_runners"] = score_race_25pt(race, track_meta, weather)
    race.update(price_and_generate_bets(race))
    top_num = int(race["scored_runners"][0]["runner_number"])
    other_nums = [int(r["runner_number"]) for r in race["scored_runners"][1:]]
    results = [
        {"position": idx + 1, "runner_number": rn, "name": f"H{rn}", "barrier": rn, "margin_length": idx * 0.5}
        for idx, rn in enumerate(other_nums)
    ]
    settled = settle_race(
        race,
        results=results,
        dividends={"best_tote_win": {str(other_nums[0]): 4.5}, "exacta": 24.0, "trifecta": 90.0, "first4": 300.0},
        scratched_numbers={top_num},
    )
    assert settled["win_all"]["void"] is True
    if settled.get("exacta"):
        assert settled["exacta"]["status"] in ("PARTIAL", "VOID")
        assert settled["exacta"]["effective_stake"] < 10.0
        assert settled["exacta"]["refund"] > 0.0
    assert "shadow_v1_0" in settled
    if settled["shadow_v1_0"].get("exacta"):
        assert settled["shadow_v1_0"]["exacta"]["status"] in ("PARTIAL", "VOID")
        assert settled["shadow_v1_0"]["exacta"]["refund"] > 0.0


def test_quaddie_substitute_runner_duplicate_share_abandoned_and_shadow_parity():
    from pipeline.src.engine.settlement import _settle_quaddie_ticket, settle_meeting_quaddie

    def _mk_leg_race(rid: str, rnum: int, winner: int, scratched: list, sp_map: dict, status: str = "Settled", q_div=None, official_sub=None):
        runners = []
        for rn, sp in sp_map.items():
            runners.append(
                {
                    "runner_number": rn,
                    "name": f"Horse {rn}",
                    "live_win": sp,
                    "is_scratched": rn in scratched,
                    "favourite": sp == min(v for k, v in sp_map.items() if k not in scratched),
                }
            )
        return {
            "race_id": rid,
            "race_number": rnum,
            "name": f"Race {rnum}",
            "status": status,
            "scratched_numbers": list(scratched),
            "final_sp_by_runner": {str(k): v for k, v in sp_map.items() if k not in scratched},
            "official_substitute": official_sub,
            "scored_runners": runners,
            "top_10": [
                {
                    "runner_number": rn,
                    "name": f"Horse {rn}",
                    "probabilities": {"win": 0.35 if idx == 0 else 0.25},
                }
                for idx, rn in enumerate(sorted(sp_map.keys(), reverse=True))
            ],
            "results": [] if status.lower() == "abandoned" else [{"position": 1, "runner_number": winner, "name": f"Horse {winner}"}],
            "dividends": {"quaddie": q_div} if q_div else {},
        }

    # Ticket: 2 x 2 x 2 x 2 = 16 combos -> flexi share = 10/16 = 0.625 (62.5%)
    base_ticket = {
        "display": "1,2 / 3,4 / 5,6 / 8,9",
        "combinations": 16,
        "legs": [
            {"race_id": "r5", "race_number": 5, "runner_numbers": [1, 2], "runner_names": ["H1", "H2"]},
            {"race_id": "r6", "race_number": 6, "runner_numbers": [3, 4], "runner_names": ["H3", "H4"]},
            {"race_id": "r7", "race_number": 7, "runner_numbers": [5, 6], "runner_names": ["H5", "H6"]},
            {"race_id": "r8", "race_number": 8, "runner_numbers": [8, 9], "runner_names": ["H8", "H9"]},
        ],
    }

    # (e1) Scratched runner replaced by NEW substitute -> WIN!
    #      Leg 4: #8 SCR, SP favourite is #2 ($2.40) which wins R8! Ticket originally had [8, 9] -> becomes [2, 9] -> 4/4 WIN!
    races_sub_win = {
        "r5": _mk_leg_race("r5", 5, winner=1, scratched=[], sp_map={1: 2.5, 2: 4.0}),
        "r6": _mk_leg_race("r6", 6, winner=3, scratched=[], sp_map={3: 3.0, 4: 5.0}),
        "r7": _mk_leg_race("r7", 7, winner=5, scratched=[], sp_map={5: 3.2, 6: 6.0}),
        "r8": _mk_leg_race("r8", 8, winner=2, scratched=[8], sp_map={2: 2.4, 8: 3.1, 9: 5.5}, q_div=400.0),
    }
    q_win = _settle_quaddie_ticket(base_ticket, races_sub_win)
    assert q_win["won"] is True and q_win["legs_won"] == 4
    assert q_win["effective_stake"] == 10.0 and q_win["refund"] == 0.0
    assert q_win["hit_count"] == 1
    assert q_win["return"] == 250.00 and q_win["profit"] == 240.00  # 400 * (10/16) * 1
    assert q_win["has_substitutions"] is True
    assert q_win["effective_legs"][3] == [2, 9]
    assert len(q_win["substitutions"]) == 1
    assert q_win["substitutions"][0]["scratched"] == 8
    assert q_win["substitutions"][0]["sub"] == 2
    assert q_win["substitutions"][0]["duplicate_share"] is False

    # (e2) Scratched runner replaced by NEW substitute -> LOSS (sub #2 runs unplaced, #7 wins)
    races_sub_loss = dict(races_sub_win)
    races_sub_loss["r8"] = _mk_leg_race("r8", 8, winner=7, scratched=[8], sp_map={2: 2.4, 7: 8.0, 8: 3.1, 9: 5.5}, q_div=400.0)
    q_loss = _settle_quaddie_ticket(base_ticket, races_sub_loss)
    assert q_loss["won"] is False and q_loss["legs_won"] == 3
    assert q_loss["effective_stake"] == 10.0 and q_loss["return"] == 0.0 and q_loss["profit"] == -10.0
    assert q_loss["has_substitutions"] is True and q_loss["substitutions"][0]["sub"] == 2

    # (f) Scratched runner whose substitute is ALREADY selected in that leg -> 2x SHARE payout!
    #     Leg 4 has [8, 9]; #8 SCR, and #9 is the official SP fav ($2.10) AND wins R8!
    #     DO NOT deduplicate: effective leg becomes [9, 9] -> hit_count == 2 -> pays 400 * (10/16) * 2 = $500.00!
    races_dup_win = dict(races_sub_win)
    races_dup_win["r8"] = _mk_leg_race("r8", 8, winner=9, scratched=[8], sp_map={2: 6.0, 8: 3.0, 9: 2.1}, q_div=400.0)
    q_dup = _settle_quaddie_ticket(base_ticket, races_dup_win)
    assert q_dup["won"] is True and q_dup["legs_won"] == 4
    assert q_dup["effective_legs"][3] == [9, 9]
    assert q_dup["hit_count"] == 2
    assert q_dup["substitutions"][0]["sub"] == 9
    assert q_dup["substitutions"][0]["duplicate_share"] is True
    assert q_dup["return"] == 500.00 and q_dup["profit"] == 490.00  # 2x duplicate share!
    assert q_dup["effective_stake"] == 10.0 and q_dup["combos_orig"] == 16

    # (g1) Abandoned Quaddie (leg abandoned with no run-pool dividend) -> VOID ($0 stake, $10 refund)
    races_aband = dict(races_sub_win)
    races_aband["r8"] = _mk_leg_race("r8", 8, winner=0, scratched=[], sp_map={2: 3.0, 8: 4.0}, status="Abandoned", q_div=None)
    q_void = _settle_quaddie_ticket(base_ticket, races_aband)
    assert q_void["status"] == "VOID" and q_void["void"] is True
    assert q_void["effective_stake"] == 0.0 and q_void["stake"] == 0.0
    assert q_void["refund"] == 10.0 and q_void["return"] == 0.0 and q_void["profit"] == 0.0
    assert q_void["abandoned_legs"] == [8]

    # (g2) Abandoned single leg inside an official run pool (quaddie_div > 0 declared) -> all leg selections win!
    races_aband_paid = dict(races_sub_win)
    races_aband_paid["r8"] = _mk_leg_race("r8", 8, winner=0, scratched=[], sp_map={2: 3.0, 8: 4.0}, status="Abandoned", q_div=160.0)
    q_paid = _settle_quaddie_ticket(base_ticket, races_aband_paid)
    assert q_paid["status"] == "SETTLED" and q_paid["void"] is False and q_paid["won"] is True
    # Abandoned leg had 2 selections -> hit_count = 1*1*1*2 = 2 -> 160 * (10/16) * 2 = $200.00
    assert q_paid["hit_count"] == 2 and q_paid["return"] == 200.00

    # End-to-end settle_meeting_quaddie verifying shadow_v1_0 Quaddie ALSO applies substitute rules!
    meeting = {
        "date": "2026-12-12",
        "meeting_slug": "pinjarra-park",
        "display_name": "Pinjarra Park",
        "tier": "Provincial",
        "model_version": "v1.1",
        "track_condition": "Good4",
        "track_condition_band": "Good",
        "quaddie_races": [5, 6, 7, 8],
        "quaddie_ticket": base_ticket,
    }
    q_doc = settle_meeting_quaddie(meeting, list(races_dup_win.values()))
    assert q_doc is not None
    assert q_doc["quaddie"]["won"] is True and q_doc["quaddie"]["hit_count"] == 2
    assert q_doc["quaddie"]["return"] == 500.00
    assert "shadow_v1_0" in q_doc and q_doc["shadow_v1_0"]["quaddie"] is not None
    assert q_doc["shadow_v1_0"]["quaddie"]["has_substitutions"] is True


def test_unplaced_top4_only_runner_is_loss_not_false_void_and_scratched_stays_void():
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.engine.settlement import settle_race

    race = _sample_race(field_size=8)
    race["date"] = "2026-12-12"
    race["model_version"] = "v1.1"
    # Give #1 a value overlay live_win > rated_price so win_overlay is also active
    race["runners"][0]["live_win"] = 6.5
    race["runners"][0]["opening_win"] = 7.0
    track_meta = {"name": "Geelong", "home_straight_m": 380, "turning": "Anti-clockwise"}
    weather = {"source": "Open-Meteo", "wind_speed_kmh": 8.0, "wind_kph": 8.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race["scored_runners"] = score_race_25pt(race, track_meta, weather)
    race.update(price_and_generate_bets(race))
    # Force value overlay on win_selection to guarantee win_overlay is tested alongside win_all
    race["win_selection"]["is_value_overlay"] = True

    top_num = int(race["win_selection"]["runner_number"])
    other_nums = [int(r["runner_number"]) for r in race["scored_runners"] if int(r["runner_number"]) != top_num]
    # Ensure SRM combos exist across 2L/3L/4L with leg 1 = top_num and legs 2..4 = other_nums
    race["srm_combos"] = [
        {
            "leg_count": 2,
            "label": "2-Leg SRM",
            "legs": [
                {"runner_number": top_num, "name": "Top", "market": "Top 2"},
                {"runner_number": other_nums[0], "name": "O1", "market": "Top 3"},
            ],
            "raw_harville_odds": 5.0,
            "haircut_factor": 0.75,
            "estimated_odds": 3.75,
            "unit_stake": 10.0,
            "skipped": False,
        },
        {
            "leg_count": 3,
            "label": "3-Leg SRM",
            "legs": [
                {"runner_number": other_nums[0], "name": "O1", "market": "Top 2"},
                {"runner_number": other_nums[1], "name": "O2", "market": "Top 3"},
                {"runner_number": top_num, "name": "Top", "market": "Top 4"},
            ],
            "raw_harville_odds": 8.0,
            "haircut_factor": 0.68,
            "estimated_odds": 5.44,
            "unit_stake": 10.0,
            "skipped": False,
        },
        {
            "leg_count": 4,
            "label": "4-Leg SRM",
            "legs": [
                {"runner_number": other_nums[0], "name": "O1", "market": "Top 2"},
                {"runner_number": other_nums[1], "name": "O2", "market": "Top 3"},
                {"runner_number": other_nums[2], "name": "O3", "market": "Top 4"},
                {"runner_number": top_num, "name": "Top", "market": "Top 4"},
            ],
            "raw_harville_odds": 15.0,
            "haircut_factor": 0.62,
            "estimated_odds": 9.30,
            "unit_stake": 10.0,
            "skipped": False,
        },
    ]

    # Case 1: Initial Top-4-only results posted by Ladbrokes — top_num finished unplaced (absent from Top 4)
    #         and is NOT in scratched_numbers -> MUST be graded as unplaced LOSS (-$10.00, void=False, scratched=False)!
    top4_only_results = [
        {"position": idx + 1, "runner_number": rn, "name": f"H{rn}", "barrier": rn, "margin_length": idx * 0.5}
        for idx, rn in enumerate(other_nums[:4])
    ]
    settled_unplaced = settle_race(
        race,
        results=top4_only_results,
        dividends={"best_tote_win": {str(other_nums[0]): 4.2}},
        scratched_numbers=set(),  # NOT scratched!
    )

    wa = settled_unplaced["win_all"]
    wo = settled_unplaced["win_overlay"]
    assert wa["void"] is False and wa["scratched"] is False
    assert wa["won"] is False and wa["finish_position"] is None
    assert wa["stake"] == 10.0 and wa["return"] == 0.0 and wa["profit"] == -10.0
    assert settled_unplaced["top_runner_won"] is False
    assert wo["void"] is False and wo["scratched"] is False
    assert wo["won"] is False and wo["stake"] == 10.0 and wo["profit"] == -10.0

    # All 3 SRMs contain top_num (unplaced, NOT scratched) -> ALL 3 must be LOST (-$10.00, void=False)!
    assert len(settled_unplaced["srm"]) == 3
    for srm in settled_unplaced["srm"]:
        assert srm["void"] is False
        assert srm["won"] is False
        assert srm["stake"] == 10.0
        assert srm["profit"] == -10.0

    # Shadow v1.0 must ALSO grade non-scratched unplaced runners as LOSS (void=False), never false VOID!
    sh = settled_unplaced["shadow_v1_0"]
    assert sh["win_all"]["void"] is False and sh["win_all"]["scratched"] is False
    assert sh["win_all"]["stake"] == 10.0 and sh["win_all"]["profit"] == -10.0
    assert all(s["void"] is False and s["stake"] == 10.0 for s in sh["srm"])

    # Case 2: Officially scratched runner (in scratched_numbers) MUST remain VOID / SCR ($0.00)!
    settled_scr = settle_race(
        race,
        results=top4_only_results,
        dividends={"best_tote_win": {str(other_nums[0]): 4.2}},
        scratched_numbers={top_num},
    )
    assert settled_scr["win_all"]["void"] is True and settled_scr["win_all"]["scratched"] is True
    assert settled_scr["win_all"]["stake"] == 0.0 and settled_scr["win_all"]["profit"] == 0.0
    assert settled_scr["win_overlay"]["void"] is True and settled_scr["win_overlay"]["scratched"] is True
    assert all(s["void"] is True and s["stake"] == 0.0 and s["profit"] == 0.0 for s in settled_scr["srm"])
    assert settled_scr["shadow_v1_0"]["win_all"]["void"] is True
    assert settled_scr["shadow_v1_0"]["win_all"]["scratched"] is True


def test_early_quadrella_excluded_and_abandoned_fd_quaddie_algebra():
    from pipeline.src.engine.settlement import _settle_quaddie_ticket
    from pipeline.src.sources.ladbrokes import LadbrokesSource

    # 1) Early Quadrella must NEVER pollute main dividends["quaddie"]
    r4_divs = LadbrokesSource._parse_dividends(
        [
            {"product_name": "Early Quadrella", "dividend": 940.6},
            {"product_name": "Exacta", "dividend": 76.1},
        ]
    )
    assert r4_divs["quaddie"] is None
    assert r4_divs["exacta"] == 76.1

    r7_divs = LadbrokesSource._parse_dividends(
        [
            {"product_name": "Quadrella", "dividend": 7.6},
        ]
    )
    assert r7_divs["quaddie"] == 7.6

    # 2) Ipswich 2026-12-16 scenario: R4 ran (#6 won), R5-R7 abandoned (FD), official main Quaddie div = $7.60
    #    Also confirm R4's stale $940.60 cannot override R7's $7.60!
    race_by_id = {
        "r4": {
            "race_id": "r4",
            "race_number": 4,
            "status": "Settled",
            "scratched_numbers": [2],
            "results": [{"position": 1, "runner_number": 6, "name": "Tuhinga"}],
            "dividends": {"quaddie": 940.6},  # stale early quaddie guard
        },
        "r5": {"race_id": "r5", "race_number": 5, "status": "Abandoned", "results": [], "dividends": {}},
        "r6": {"race_id": "r6", "race_number": 6, "status": "Abandoned", "results": [], "dividends": {}},
        "r7": {"race_id": "r7", "race_number": 7, "status": "Abandoned", "results": [], "dividends": {"quaddie": 7.6}},
    }

    # (a) Ticket missing Leg 1 winner (#6): 7,3 / 8,11 / 9,5,6 / 5,11,4 (36 combos) -> L (3/4 legs, -$10.00)
    miss_ticket = {
        "display": "7,3 / 8,11 / 9,5,6 / 5,11,4",
        "combinations": 36,
        "legs": [
            {"race_id": "r4", "race_number": 4, "runner_numbers": [7, 3]},
            {"race_id": "r5", "race_number": 5, "runner_numbers": [8, 11]},
            {"race_id": "r6", "race_number": 6, "runner_numbers": [9, 5, 6]},
            {"race_id": "r7", "race_number": 7, "runner_numbers": [5, 11, 4]},
        ],
    }
    q_miss = _settle_quaddie_ticket(miss_ticket, race_by_id)
    assert q_miss["status"] == "SETTLED" and q_miss["void"] is False
    assert q_miss["dividend"] == 7.6
    assert q_miss["abandoned_legs"] == [5, 6, 7]
    assert q_miss["legs_won"] == 3 and q_miss["won"] is False
    assert q_miss["effective_stake"] == 10.0 and q_miss["return"] == 0.0 and q_miss["profit"] == -10.0

    # (b) Ticket holding Leg 1 winner (#6 of 2 runners = 50% of $10 = $5.00 on #6):
    #     hit_count = 1 * 2 * 3 * 3 = 18; payout = 7.60 * (10 / 36) * 18 = $38.00 (exact 50% stake proportion!)
    hit_ticket = {
        "display": "6,3 / 8,11 / 9,5,6 / 5,11,4",
        "combinations": 36,
        "legs": [
            {"race_id": "r4", "race_number": 4, "runner_numbers": [6, 3]},
            {"race_id": "r5", "race_number": 5, "runner_numbers": [8, 11]},
            {"race_id": "r6", "race_number": 6, "runner_numbers": [9, 5, 6]},
            {"race_id": "r7", "race_number": 7, "runner_numbers": [5, 11, 4]},
        ],
    }
    q_hit = _settle_quaddie_ticket(hit_ticket, race_by_id)
    assert q_hit["won"] is True and q_hit["legs_won"] == 4
    assert q_hit["dividend"] == 7.6
    assert q_hit["hit_count"] == 18
    assert q_hit["return"] == 38.00 and q_hit["profit"] == 28.00


def test_shadow_v1_0_invariant_to_post_lock_progressive_bias_and_yt_flip_still_triggers():
    import copy
    from pipeline.src.engine.scorer_23pt import apply_progressive_meeting_bias
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.engine.settlement import settle_race

    race = _sample_race(field_size=8)
    race["date"] = "2026-12-12"
    race["model_version"] = "v1.1"
    race["pre_jump_analyzed"] = True
    track_meta = {"name": "Sandown", "home_straight_m": 400, "turning": "Anti-clockwise"}
    weather = {"source": "Open-Meteo (Best Match)", "wind_speed_kmh": 8.0, "wind_kph": 8.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    scored = score_race_25pt(race, track_meta, weather)
    # All runners have neutral #23 (youtube_transcripts == 5.0); snapshot locked_audit_23pt at pre-jump lock
    for sr in scored:
        sr["locked_audit_23pt"] = copy.deepcopy(sr["audit_23pt"])
        sr["locked_composite_score"] = sr["composite_score"]
    race["scored_runners"] = scored
    race.update(price_and_generate_bets(race))

    live_top = int(race["win_selection"]["runner_number"])

    # Simulate an accidental post-lock progressive meeting bias mutation on live audit_23pt
    # (which our locked_audit_23pt snapshot must insulate shadow_v1_0 against)
    race["race_number"] = 5
    earlier_finished = [
        {
            "race_number": rn_prev,
            "track_condition_band": "Good",
            "results": [{"position": 1, "runner_number": 9, "barrier": 10}],
            "scored_runners": [{"runner_number": 9, "barrier": 10, "speedmap_label": "Backmarker", "is_scratched": False}]
            + [{"runner_number": j, "barrier": j, "speedmap_label": "Midfield", "is_scratched": False} for j in range(1, 9)],
        }
        for rn_prev in (1, 2, 3, 4)
    ]
    apply_progressive_meeting_bias(race, earlier_finished)

    results = [
        {"position": idx + 1, "runner_number": int(r["runner_number"]), "name": r["name"], "barrier": r["barrier"], "margin_length": idx * 0.5}
        for idx, r in enumerate(race["scored_runners"][:4])
    ]
    settled = settle_race(
        race,
        results=results,
        dividends={"best_tote_win": {str(results[0]["runner_number"]): 3.7}},
        scratched_numbers=set(),
    )
    sh = settled["shadow_v1_0"]
    assert sh["rank_changed"] is False
    assert sh["top_runner_number"] == live_top

    # Now verify a genuine #23 (YouTube) signal difference DOES still flip v1.1 vs shadow v1.0
    race2 = _sample_race(field_size=6)
    race2["date"] = "2026-12-12"
    race2["model_version"] = "v1.1"
    race2["pre_jump_analyzed"] = True
    scored2 = score_race_25pt(race2, track_meta, weather)
    # Make runner 0 and runner 1 almost tied, with runner 0 boosted by #23=9.5 and runner 1 penalized #23=1.5
    base_aud = copy.deepcopy(scored2[0]["audit_23pt"])
    r_a = copy.deepcopy(scored2[0])
    r_b = copy.deepcopy(scored2[1])
    r_a["live_win"] = 4.5
    r_a["opening_win"] = 4.5
    r_b["live_win"] = 4.5
    r_b["opening_win"] = 4.5
    r_a["audit_23pt"] = copy.deepcopy(base_aud)
    r_b["audit_23pt"] = copy.deepcopy(base_aud)
    for item in r_a["audit_23pt"]:
        if item["key"] == "youtube_transcripts":
            item["score"] = 9.5
            item["has_data"] = True
            item["populated"] = True
        elif item["key"] == "weight_claims":
            item["score"] = 2.0
    for item in r_b["audit_23pt"]:
        if item["key"] == "youtube_transcripts":
            item["score"] = 1.5
            item["has_data"] = True
            item["populated"] = True
        elif item["key"] == "weight_claims":
            # weight_claims is 3.5% in v1.0 (giving r_b a massive lead) vs 0.0% in v1.2 (so r_a wins!)
            item["score"] = 9.5

    from pipeline.src.engine.scorer_23pt import load_factor_weights, rescore_runners_with_weights
    v12_cfg = load_factor_weights()
    race2["date"] = "2026-12-22"
    race2["model_version"] = "v1.2"
    pair = rescore_runners_with_weights([r_a, r_b] + scored2[2:], v12_cfg)
    for sr in pair:
        sr["locked_audit_23pt"] = copy.deepcopy(sr["audit_23pt"])
        sr["locked_composite_score"] = sr["composite_score"]
    race2["scored_runners"] = pair
    race2.update(price_and_generate_bets(race2, weights_cfg=v12_cfg))
    res2 = [
        {"position": idx + 1, "runner_number": int(r["runner_number"]), "name": r["name"], "barrier": r["barrier"], "margin_length": idx * 0.5}
        for idx, r in enumerate(race2["scored_runners"][:4])
    ]
    settled2 = settle_race(race2, results=res2, dividends={"best_tote_win": {str(res2[0]["runner_number"]): 4.5}}, scratched_numbers=set())
    assert int(race2["win_selection"]["runner_number"]) == int(r_a["runner_number"])
    assert settled2["shadow_v1_0"]["top_runner_number"] == int(r_b["runner_number"])
    assert settled2["shadow_v1_0"]["rank_changed"] is True


def test_dead_heat_exact_combo_dividend_matching_first4_quaddie_and_dual_hit():
    from pipeline.src.engine.settlement import _settle_quaddie_ticket, settle_single_exotic
    from pipeline.src.sources.ladbrokes import LadbrokesSource

    # 1) _parse_dividends keeps per-combo dead-heat dividends instead of blindly max()-ing
    f4_divs = LadbrokesSource._parse_dividends(
        [
            {
                "product_name": "First Four",
                "dividend": 145.7,
                "positions": [
                    {"position": 1, "runner_number": 11},
                    {"position": 2, "runner_number": 3},
                    {"position": 3, "runner_number": 8},
                    {"position": 4, "runner_number": 9},
                ],
            },
            {
                "product_name": "First Four",
                "dividend": 67.7,
                "positions": [
                    {"position": 1, "runner_number": 11},
                    {"position": 2, "runner_number": 3},
                    {"position": 3, "runner_number": 8},
                    {"position": 4, "runner_number": 1},
                ],
            },
        ]
    )
    assert f4_divs["first4_by_combo"] == {"11-3-8-9": 145.7, "11-3-8-1": 67.7}

    # Doomben R9 2026-12-05: 4th-place dead heat (#1 & #9); ticket holds 11-3-8-1 ONLY -> must pay $67.70 (not $145.70)
    dh_results = [
        {"position": 1, "runner_number": 11, "name": "H11"},
        {"position": 2, "runner_number": 3, "name": "H3"},
        {"position": 3, "runner_number": 8, "name": "H8"},
        {"position": 4, "runner_number": 1, "name": "H1"},
        {"position": 4, "runner_number": 9, "name": "H9"},
    ]
    ticket_one_dh = {
        "display": "3,11 / 3,11,8,1 / 3,11,8,1 / 3,11,8,1,5",
        "legs": [[3, 11], [3, 11, 8, 1], [3, 11, 8, 1], [3, 11, 8, 1, 5]],
        "unit_stake": 10.0,
        "skipped": False,
    }
    settled_one = settle_single_exotic("first4", ticket_one_dh, [11, 3, 8, 1], f4_divs, set(), 4, results=dh_results)
    assert settled_one is not None and settled_one["won"] is True
    assert settled_one["dividend"] == 67.7
    assert settled_one["return"] == 28.21 and settled_one["profit"] == 18.21

    # Ticket holding BOTH dead-heat combos (11-3-8-1 AND 11-3-8-9) sums both exact shares
    ticket_both_dh = {
        "display": "11 / 3 / 8 / 1,9",
        "legs": [[11], [3], [8], [1, 9]],
        "unit_stake": 10.0,
        "skipped": False,
    }
    settled_both = settle_single_exotic("first4", ticket_both_dh, [11, 3, 8, 1], f4_divs, set(), 4, results=dh_results)
    assert settled_both is not None and settled_both["won"] is True
    # 2 combos -> $5/combo -> 5 * 67.7 + 5 * 145.7 = $1067.00
    assert settled_both["return"] == 1067.00 and settled_both["profit"] == 1057.00

    # 2) Newcastle Quaddie 2026-12-12: Leg 1 DH (#2 & #9); ticket holds #9 only -> must pay $31.40 (not $53.10)
    q_divs = LadbrokesSource._parse_dividends(
        [
            {"product_name": "Quadrella", "dividend": 53.1, "positions": [2, 1, 4, 1]},
            {"product_name": "Quadrella", "dividend": 31.4, "positions": [9, 1, 4, 1]},
        ]
    )
    assert q_divs["quaddie_by_combo"] == {"2-1-4-1": 53.1, "9-1-4-1": 31.4}

    race_by_id = {
        "r3": {"race_id": "r3", "race_number": 3, "status": "Settled", "results": [{"position": 1, "runner_number": 2}, {"position": 1, "runner_number": 9}], "dividends": {}},
        "r4": {"race_id": "r4", "race_number": 4, "status": "Settled", "results": [{"position": 1, "runner_number": 1}], "dividends": {}},
        "r5": {"race_id": "r5", "race_number": 5, "status": "Settled", "results": [{"position": 1, "runner_number": 4}], "dividends": {}},
        "r6": {"race_id": "r6", "race_number": 6, "status": "Settled", "results": [{"position": 1, "runner_number": 1}], "dividends": q_divs},
    }
    q_single = {
        "display": "5,9,4 / 7,1,8 / 4,7 / 1,4",
        "combinations": 36,
        "legs": [
            {"race_id": "r3", "race_number": 3, "runner_numbers": [5, 9, 4]},
            {"race_id": "r4", "race_number": 4, "runner_numbers": [7, 1, 8]},
            {"race_id": "r5", "race_number": 5, "runner_numbers": [4, 7]},
            {"race_id": "r6", "race_number": 6, "runner_numbers": [1, 4]},
        ],
    }
    sq_single = _settle_quaddie_ticket(q_single, race_by_id)
    assert sq_single["won"] is True and sq_single["dividend"] == 31.4
    assert sq_single["return"] == 8.72 and sq_single["profit"] == -1.28

    # Quaddie holding BOTH dead-heat Leg-1 winners (#2 and #9) sums both combo payouts
    q_both = {
        "display": "2,9 / 1 / 4 / 1",
        "combinations": 2,
        "legs": [
            {"race_id": "r3", "race_number": 3, "runner_numbers": [2, 9]},
            {"race_id": "r4", "race_number": 4, "runner_numbers": [1]},
            {"race_id": "r5", "race_number": 5, "runner_numbers": [4]},
            {"race_id": "r6", "race_number": 6, "runner_numbers": [1]},
        ],
    }
    sq_both = _settle_quaddie_ticket(q_both, race_by_id)
    assert sq_both["won"] is True and sq_both["hit_count"] == 2
    # 2 combos -> $5/combo -> 5 * 53.1 + 5 * 31.4 = $422.50
    assert sq_both["return"] == 422.50 and sq_both["profit"] == 412.50


def test_multi_scratching_same_leg_quaddie_3x_duplicate_share():
    from pipeline.src.engine.settlement import _settle_quaddie_ticket

    # Leg 1 selects [8, 7, 9]; BOTH #8 and #7 are scratched, SP fav / official sub is #9
    # -> effective_legs[0] must be [9, 9, 9] (3x duplicate share!)
    race_by_id = {
        "r5": {
            "race_id": "r5",
            "race_number": 5,
            "status": "Settled",
            "scratched_numbers": [8, 7],
            "official_substitute": 9,
            "scored_runners": [
                {"runner_number": 9, "name": "Super Sub", "live_win": 2.1, "is_scratched": False},
                {"runner_number": 8, "name": "Scr One", "live_win": 3.5, "is_scratched": True},
                {"runner_number": 7, "name": "Scr Two", "live_win": 4.2, "is_scratched": True},
            ],
            "results": [{"position": 1, "runner_number": 9, "name": "Super Sub"}],
            "dividends": {},
        },
        "r6": {"race_id": "r6", "race_number": 6, "status": "Settled", "results": [{"position": 1, "runner_number": 2}], "dividends": {}},
        "r7": {"race_id": "r7", "race_number": 7, "status": "Settled", "results": [{"position": 1, "runner_number": 3}], "dividends": {}},
        "r8": {
            "race_id": "r8",
            "race_number": 8,
            "status": "Settled",
            "results": [{"position": 1, "runner_number": 4}],
            "dividends": {"quaddie": 120.0, "quaddie_by_combo": {"9-2-3-4": 120.0}},
        },
    }
    ticket = {
        "display": "8,7,9 / 2,5 / 3 / 4",
        "combinations": 6,
        "legs": [
            {"race_id": "r5", "race_number": 5, "runner_numbers": [8, 7, 9]},
            {"race_id": "r6", "race_number": 6, "runner_numbers": [2, 5]},
            {"race_id": "r7", "race_number": 7, "runner_numbers": [3]},
            {"race_id": "r8", "race_number": 8, "runner_numbers": [4]},
        ],
    }
    settled = _settle_quaddie_ticket(ticket, race_by_id)
    assert settled["won"] is True
    assert settled["effective_legs"][0] == [9, 9, 9]
    assert settled["hit_count"] == 3
    assert len(settled["substitutions"]) == 2
    assert all(sub["sub"] == 9 and sub["duplicate_share"] is True for sub in settled["substitutions"])
    # 120.0 * (10 / 6) * 3 = $600.00 return, +$590.00 profit
    assert settled["return"] == 600.00 and settled["profit"] == 590.00


def test_conditional_backfill_recalculation_regenerates_bets_and_quaddie_for_v1_1_and_shadow():
    import copy
    from pipeline.src.engine.backfill_recalc import (
        apply_factor_updates_and_recalculate_race,
        build_wind_updates_for_race,
        recalculate_meeting_quaddie_if_needed,
    )
    from pipeline.src.engine.pricing import build_meeting_quaddie
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.engine.settlement import settle_meeting_quaddie, settle_race

    track_meta = {"name": "Sunshine Coast", "home_straight_m": 400, "turning": "Clockwise", "home_straight_bearing": 270}
    no_weather = {"source": "Unavailable", "wind_kph": None, "wind_speed_kmh": None, "headwind_kmh": 0.0, "effect": "No data available"}
    strong_tailwind = {
        "source": "Open-Meteo Archive",
        "wind_kph": 22.0,
        "wind_speed_kmh": 22.0,
        "headwind_kmh": -20.0,
        "effect": "Strong Tailwind",
        "rain_expected_mm": 0.0,
    }

    # Build a 4-race v1.1 meeting (2026-12-12) where R5 has #1 (Closer) barely ahead of #2 (Leader) under missing wind
    races = []
    for idx, rnum in enumerate((5, 6, 7, 8)):
        r = _sample_race(field_size=8)
        r["race_id"] = f"sc-r{rnum}"
        r["race_number"] = rnum
        r["date"] = "2026-12-12"
        r["meeting_slug"] = "sunshine-coast"
        r["model_version"] = "v1.1"
        r["pre_jump_analyzed"] = True
        if rnum == 5:
            # Make #1 a Backmarker and #2 a Leader with identical odds & nearly identical scores
            r["runners"][0]["speedmap_label"] = "Backmarker"
            r["runners"][1]["speedmap_label"] = "Leader"
            r["runners"][0]["live_win"] = 4.2
            r["runners"][0]["opening_win"] = 4.2
            r["runners"][1]["live_win"] = 4.2
            r["runners"][1]["opening_win"] = 4.2
        scored = score_race_25pt(r, track_meta, no_weather)
        if rnum == 5:
            # Tune #1 and #2 scores so #1 (Backmarker) leads by ~0.2 pts when wind=5.0,
            # guaranteeing Strong Tailwind (Leader +2.0 vs Closer -1.5 on wind_impact) flips #2 -> #1!
            r1 = next(x for x in scored if x["runner_number"] == 1)
            r2 = next(x for x in scored if x["runner_number"] == 2)
            base_a = copy.deepcopy(r1["audit_23pt"])
            r2["audit_23pt"] = copy.deepcopy(base_a)
            for item in r2["audit_23pt"]:
                if item["key"] == "market_fluc":
                    item["score"] = max(0.5, float(item["score"]) - 0.15)
            from pipeline.src.engine.scorer_23pt import load_factor_weights, rescore_runners_with_weights
            scored = rescore_runners_with_weights(scored, load_factor_weights())
        for sr in scored:
            sr["locked_audit_23pt"] = copy.deepcopy(sr["audit_23pt"])
            sr["locked_composite_score"] = sr["composite_score"]
        r["scored_runners"] = scored
        r.update(price_and_generate_bets(r))
        # Official result: #2 wins R5, top runners win R6-R8
        winner_rn = 2 if rnum == 5 else int(r["scored_runners"][0]["runner_number"])
        others = [int(x["runner_number"]) for x in r["scored_runners"] if int(x["runner_number"]) != winner_rn]
        r["results"] = [
            {"position": 1, "runner_number": winner_rn, "name": f"H{winner_rn}", "barrier": 1, "margin_length": 0.0},
            {"position": 2, "runner_number": others[0], "name": f"H{others[0]}", "barrier": 2, "margin_length": 1.0},
            {"position": 3, "runner_number": others[1], "name": f"H{others[1]}", "barrier": 3, "margin_length": 2.0},
            {"position": 4, "runner_number": others[2], "name": f"H{others[2]}", "barrier": 4, "margin_length": 3.0},
        ]
        r["dividends"] = {
            "best_tote_win": {str(winner_rn): 4.2},
            "exacta": 18.0,
            "trifecta": 90.0,
            "first4": 250.0,
            "quaddie": 140.0 if rnum == 8 else None,
        }
        r["settlement"] = settle_race(r, results=r["results"], dividends=r["dividends"], scratched_numbers=set())
        races.append(r)

    meeting = {
        "date": "2026-12-12",
        "meeting_slug": "sunshine-coast",
        "name": "Sunshine Coast",
        "display_name": "Sunshine Coast",
        "state": "QLD",
        "tier": "Provincial",
        "model_version": "v1.1",
        "quaddie_races": [5, 6, 7, 8],
    }
    meeting["quaddie_ticket"] = build_meeting_quaddie(meeting, races)
    existing_q_s = settle_meeting_quaddie(meeting, races)

    # Confirm BEFORE backfill: R5 had #1 on top (loss)
    r5 = races[0]
    assert int(r5["win_selection"]["runner_number"]) == 1
    assert r5["settlement"]["win_all"]["won"] is False

    # Backfill strong tailwind on R5 -> MUST flip #2 to #1, regenerate bets, AND re-settle BOTH v1.1 AND shadow_v1_0!
    wind_updates = build_wind_updates_for_race(r5, strong_tailwind)
    recalc = apply_factor_updates_and_recalculate_race(r5, r5["settlement"], wind_updates, weather=strong_tailwind)
    assert recalc["score_changed"] is True
    assert recalc["ranking_changed"] is True
    assert recalc["bets_changed"] is True
    assert int(recalc["updated_race"]["win_selection"]["runner_number"]) == 2
    assert recalc["updated_settlement"]["win_all"]["won"] is True
    assert recalc["updated_settlement"]["win_all"]["profit"] == 32.0
    # Both v1.1 AND shadow_v1_0 must reflect the recalculated winner!
    assert recalc["updated_settlement"]["shadow_v1_0"]["win_all"]["runner_number"] == 2
    assert recalc["updated_settlement"]["shadow_v1_0"]["win_all"]["won"] is True
    assert any(d["bet_type"] == "win_all" and d["net_delta"] == 42.0 for d in recalc["bet_diffs"])
    assert any(d["bet_type"] == "shadow_v1_0.win_all" and d["net_delta"] == 42.0 for d in recalc["bet_diffs"])

    # Meeting Quaddie recalculation must also update Leg 1 order/selections for BOTH v1.1 and shadow_v1_0
    updated_races = [recalc["updated_race"]] + races[1:]
    q_recalc = recalculate_meeting_quaddie_if_needed(meeting, updated_races, existing_q_s)
    assert q_recalc["new_ticket"] is not None
    assert q_recalc["new_ticket"]["legs"][0]["runner_numbers"][0] == 2
    assert q_recalc["new_quaddie_settlement"]["shadow_v1_0"]["quaddie"] is not None


def test_racing_australia_form_parser_days_trials_debutant_and_zero_lookahead():
    from pipeline.src.engine.backfill_recalc import compute_days_since_run_audit, compute_recent_trials_audit
    from pipeline.src.sources.racing_australia import (
        match_ra_meeting_key,
        normalize_ra_horse_name,
        parse_ra_calendar_keys,
        parse_ra_form_html,
    )

    assert normalize_ra_horse_name("Goodness (NZ) (Blks)") == "goodness"
    assert normalize_ra_horse_name("Sir Delius (GB)") == "sirdelius"

    cal_html = """
    <a href="/FreeFields/Results.aspx?Key=2026Dec19,NSW,Royal Randwick">Royal Randwick</a>
    <a href="/FreeFields/Results.aspx?Key=2026Dec19,SA,Thomas Farms RC Murray Bridge">Murray Bridge</a>
    <a href="/FreeFields/Results.aspx?Key=2026Dec19,NSW,Dubbo,Trial">Dubbo Trial</a>
    """
    keys = parse_ra_calendar_keys(cal_html)
    assert "2026Dec19,NSW,Royal Randwick" in keys
    assert "2026Dec19,SA,Thomas Farms RC Murray Bridge" in keys
    assert all("Trial" not in k for k in keys)
    assert match_ra_meeting_key(keys, "2026-12-19", "NSW", "Randwick") == "2026Dec19,NSW,Royal Randwick"
    assert match_ra_meeting_key(keys, "2026-12-19", "SA", "Murray Bridge") == "2026Dec19,SA,Thomas Farms RC Murray Bridge"

    sample_form_html = """
    <span class='raceNum'>Race 8</span>
    <table class="horse-form-table">
      <span class="horse-number">11</span>
      <span class="horse-name"><a href="../InteractiveForm/HorseFullForm.aspx?horsecode=ABC123">CHERRY HILLS (NZ)</a></span>
      <b>Record:</b> 4:1-0-1
      <table class="horse-last-start">
        <tr class='OddRow'>
          <td class='Pos'>1&nbsp;of&nbsp;8</td>
          <td class='remain'><b><a>BDGO 20Dec26</a></b> 1300m Good4 FUTURE RUN, 0.20L</td>
        </tr>
        <tr class='EvenRow'>
          <td class='Pos'>3&nbsp;of&nbsp;13</td>
          <td class='remain'><b><a>SEYM 01Dec26</a></b> 1200m Good3 0 - 62, 1.10L</td>
        </tr>
        <tr class='OddRow'>
          <td class='Pos'><I><b><font color='black'>J</font></b>1&nbsp;of&nbsp;7</I></td>
          <td class='remain'><I><b><a>PAKS 27Nov26</a></b> 1000m JumpOut - Synth $000 0:59.56</I></td>
        </tr>
      </table>
    </table>
    <table class="horse-form-table">
      <span class="horse-number">2</span>
      <span class="horse-name"><a href="../InteractiveForm/HorseFullForm.aspx?horsecode=DEB001">FRESH DEBUTANT (IRE)</a></span>
      <b>Record:</b> 0:0-0-0
      <table class="horse-last-start">
        <tr class='OddRow'>
          <td class='Pos'><I><b><font color='black'>T</font></b>1&nbsp;of&nbsp;8</I></td>
          <td class='remain'><I><b><a>RHIL 08Dec26</a></b> 900m Good4 2Y-BT $000, 0.50L</I></td>
        </tr>
      </table>
    </table>
    """
    parsed = parse_ra_form_html(sample_form_html, race_date_str="2026-12-20")
    assert parsed["runner_count"] == 2

    ch = parsed["by_race_and_name"][(8, "cherryhills")]
    # Post-race / same-day 20Dec26 row MUST be rejected by strict < race_date guard!
    assert len(ch["past_runs"]) == 1 and ch["past_runs"][0]["date"] == "2026-12-01"
    assert ch["days_since_last_run"] == 19
    assert ch["is_debutant"] is False
    assert len(ch["trial_runs"]) == 1 and ch["trial_runs"][0]["kind"] == "JumpOut"
    ds_aud = compute_days_since_run_audit(ch["days_since_last_run"], ch["days_since_last_trial"])
    assert ds_aud["score"] == 7.2 and ds_aud["populated"] is True
    tr_aud = compute_recent_trials_audit(ch["trial_runs"], race_date="2026-12-20")
    assert tr_aud["score"] == 8.7 and tr_aud["populated"] is True

    deb = parsed["by_race_and_name"][(8, "freshdebutant")]
    assert deb["is_debutant"] is True
    assert deb["days_since_last_run"] is None
    assert deb["days_since_last_trial"] == 12
    deb_ds = compute_days_since_run_audit(deb["days_since_last_run"], deb["days_since_last_trial"])
    assert deb_ds["score"] == 7.0 and deb_ds["populated"] is True


def test_nsw_pre_stewards_resolves_official_royal_randwick_key():
    from pipeline.src.sources.nsw_freefields import NswFreeFieldsSource

    class _FakeHttp:
        def __init__(self):
            self.urls = []

        def get_text(self, url, headers=None, allow_404=True):
            self.urls.append(url)
            if "Calendar" in url:
                return "<a href='/FreeFields/Results.aspx?Key=2026Dec19,NSW,Royal Randwick'>Royal Randwick</a>"
            if "Royal%20Randwick" in url:
                return """
                <html><title>Pre-Stewards Comments</title>
                <table><tr><td>5</td><td>WILD COURAGE</td><td>05/12/2026</td><td>Rosehill</td>
                <td>Held up for clear running in the home straight until the 150m.</td></tr></table></html>
                """
            return "<html><title>Pre-Stewards Comments</title><table></table></html>"

    fake_http = _FakeHttp()
    nsw = NswFreeFieldsSource(fake_http)
    checked, lookup = nsw.fetch_meeting_pre_stewards("2026-12-19", "Randwick", "NSW")
    assert checked is True
    assert "wildcourage" in lookup
    assert any("Royal%20Randwick" in u for u in fake_http.urls)


def test_youtube_72h_lookback_65m_flagship_cap_wins_guard_and_date_matching():
    from pipeline.src.sources.youtube_feed import (
        is_eligible_preview_duration,
        is_post_race_youtube_title,
        is_video_date_compatible,
        match_videos_to_meeting,
    )

    # 1) Sky Racing race-win wraps dropped vs preview "who wins" / "best wins" preserved
    assert is_post_race_youtube_title("BAVARIA WINS G3 GRAND PRIX STAKES AT EAGLE FARM") is True
    assert is_post_race_youtube_title("FOUR INTHE MORNING WINS TAB HIGHWAY HANDICAP AT RANDWICK") is True
    assert is_post_race_youtube_title("Moulamein 12 12 2026 Race 6") is True
    assert is_post_race_youtube_title("Who Wins the Sandown Feature? Saturday Preview") is False
    assert is_post_race_youtube_title("Best Wins & Value Plays for Randwick Saturday") is False

    # 2) 65-minute cap applies to flagship preview shows while standard clips stay at 30m
    assert is_eligible_preview_duration(52 * 60, title="The Weekend Preview for Saturday's Racing Across Australia") is True
    assert is_eligible_preview_duration(52 * 60, title="Random 52 Minute Interview") is False
    assert is_eligible_preview_duration(70 * 60, title="The Weekend Preview for Saturday's Racing Across Australia") is False

    # 3) Strict meeting-date compatibility across 72h lookback (Thu recording for Sat OK; Sunday/wrong-date rejected)
    v_thu_for_sat = {
        "video_id": "J1hc5x8ovA0",
        "channel": "Punters",
        "title": "Rose's Best Bet - Sandown (19/12/26)",
        "description": "Sandown Saturday best bet",
        "published_at": "2026-12-17T08:00:00+00:00",
        "duration_seconds": 180,
    }
    v_recording_date = {
        "video_id": "_3a3EeH0MUs",
        "channel": "Punters",
        "title": "Sandown Preview (17/12/26)",
        "description": "Saturday preview",
        "published_at": "2026-12-17T06:00:00+00:00",
        "duration_seconds": 600,
    }
    v_wrong_day = {
        "video_id": "kuop2nsiRqk",
        "channel": "Racenet",
        "title": "Sandown Sunday Preview (20/12/26)",
        "description": "Sunday card",
        "published_at": "2026-12-18T07:00:00+00:00",
        "duration_seconds": 400,
    }
    v_regional_flagship = {
        "video_id": "5dZBtZae9XQ",
        "channel": "SENTrack",
        "title": "Mark Hunter's FULL SET for Racing in Melbourne Saturday",
        "description": "Melbourne Saturday tips",
        "published_at": "2026-12-18T03:54:00+00:00",
        "duration_seconds": 48 * 60,
    }

    assert is_video_date_compatible(v_thu_for_sat, "2026-12-19") is True
    assert is_video_date_compatible(v_recording_date, "2026-12-19") is True
    assert is_video_date_compatible(v_wrong_day, "2026-12-19") is False
    assert is_video_date_compatible(v_regional_flagship, "2026-12-19") is True
    assert is_video_date_compatible(v_regional_flagship, "2026-12-16") is False  # Saturday show != Wednesday

    matched = match_videos_to_meeting(
        [v_thu_for_sat, v_recording_date, v_wrong_day, v_regional_flagship],
        meeting_name="Sandown",
        target_date_str="2026-12-19",
        state="VIC",
        tier="Metro",
        max_videos=5,
    )
    matched_ids = {v["video_id"] for v in matched}
    assert "J1hc5x8ovA0" in matched_ids
    assert "_3a3EeH0MUs" in matched_ids
    assert "5dZBtZae9XQ" in matched_ids
    assert "kuop2nsiRqk" not in matched_ids


def test_legacy_delta_wp_dual_model_recalculation_without_post_lock_bias_leakage():
    import copy
    from pipeline.src.engine.backfill_recalc import (
        apply_factor_updates_and_recalculate_race,
        compute_youtube_transcripts_audit,
    )
    from pipeline.src.engine.scorer_23pt import apply_progressive_meeting_bias, load_factor_weights, rescore_runners_with_weights
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.engine.settlement import settle_race

    race = _sample_race(field_size=6)
    race["date"] = "2026-12-12"
    race["model_version"] = "v1.1"
    race["race_number"] = 6
    track_meta = {"name": "Gawler", "home_straight_m": 350, "turning": "Anti-clockwise"}
    weather = {"source": "Open-Meteo (Best Match)", "wind_kph": 8.0, "wind_speed_kmh": 8.0, "headwind_kmh": 0.0, "effect": "Calm"}

    scored = score_race_25pt(race, track_meta, weather)
    # Build two runners nearly tied pre-jump: #2 leads #1 by 0.25 pts when #23=5.0
    base_aud = copy.deepcopy(scored[0]["audit_23pt"])
    r1 = copy.deepcopy(scored[0])
    r2 = copy.deepcopy(scored[1])
    r1["runner_number"], r2["runner_number"] = 1, 2
    r1["live_win"], r1["opening_win"] = 4.0, 4.0
    r2["live_win"], r2["opening_win"] = 4.0, 4.0
    r1["audit_23pt"] = copy.deepcopy(base_aud)
    r2["audit_23pt"] = copy.deepcopy(base_aud)
    for item in r1["audit_23pt"]:
        if item["key"] == "youtube_transcripts":
            item["score"] = 5.0
            item["populated"] = False
        elif item["key"] == "market_fluc":
            item["score"] = 5.0
    for item in r2["audit_23pt"]:
        if item["key"] == "youtube_transcripts":
            item["score"] = 5.0
            item["populated"] = False
        elif item["key"] == "market_fluc":
            # Give #2 a +2.02 pt edge on market_fluc (2.20 * 0.917) so adding #23=9.5 vs 1.5 (+2.288 in v1.2)
            # flips #1 ahead in v1.2, while #2's weight_claims=7.5 (+0.875 in v1.0, 0.0 in v1.2) keeps #2 ahead in v1.0!
            item["score"] = 7.20
        elif item["key"] == "weight_claims":
            item["score"] = 7.50

    v11_cfg = load_factor_weights()
    full_scored = rescore_runners_with_weights([r1, r2] + scored[2:], v11_cfg)
    # Deliberately omit locked_audit_23pt (simulating legacy pre-snapshot Firestore race!)
    for sr in full_scored:
        sr.pop("locked_audit_23pt", None)
        sr.pop("locked_composite_score", None)
    race["scored_runners"] = full_scored
    race.update(price_and_generate_bets(race, weights_cfg=v11_cfg))

    locked_comp_r1 = next(x["composite_score"] for x in race["scored_runners"] if x["runner_number"] == 1)
    locked_comp_r2 = next(x["composite_score"] for x in race["scored_runners"] if x["runner_number"] == 2)
    assert locked_comp_r2 > locked_comp_r1

    # Corrupt live audit_23pt with post-lock progressive bias (simulating historical post_race_settle bug),
    # while leaving composite_score untouched as it actually stood in Firestore!
    for sr in race["scored_runners"]:
        for item in sr["audit_23pt"]:
            if item["key"] == "current_meeting_bias":
                item["score"] = 9.0 if sr["runner_number"] == 1 else 1.0
                item["weighted_points"] = round((item["score"] / 10.0) * item["weight"], 3)

    race["results"] = [
        {"position": 1, "runner_number": 1, "name": "H1", "barrier": 1, "margin_length": 0.0},
        {"position": 2, "runner_number": 2, "name": "H2", "barrier": 2, "margin_length": 1.0},
        {"position": 3, "runner_number": 3, "name": "H3", "barrier": 3, "margin_length": 2.0},
        {"position": 4, "runner_number": 4, "name": "H4", "barrier": 4, "margin_length": 3.0},
    ]
    race["dividends"] = {"best_tote_win": {"1": 4.0, "2": 4.0}, "exacta": 14.0}
    old_s = settle_race(race, results=race["results"], dividends=race["dividends"], scratched_numbers=set(), compute_shadow_v1=False)

    # Backfill #23 YouTube sentiment: #1 boosted to 9.5, #2 penalized to 1.5
    updates = {
        1: {"youtube_transcripts": compute_youtube_transcripts_audit({"score": 9.5, "note": "Top tip", "channel": "Racing.com"})},
        2: {"youtube_transcripts": compute_youtube_transcripts_audit({"score": 1.5, "note": "Risk", "channel": "Racing.com"})},
    }
    res = apply_factor_updates_and_recalculate_race(race, old_s, updates)

    # Exact delta_wp check using active weight (2.86 in v1.2) with ZERO post-lock current_meeting_bias leakage!
    w_yt = float(next(f["weight"] for f in v11_cfg["factors"] if f["key"] == "youtube_transcripts"))
    exp_d1 = (9.5 - 5.0) / 10.0 * w_yt
    exp_d2 = (1.5 - 5.0) / 10.0 * w_yt
    new_r1_v11 = next(x["composite_score"] for x in res["updated_race"]["scored_runners"] if x["runner_number"] == 1)
    new_r2_v11 = next(x["composite_score"] for x in res["updated_race"]["scored_runners"] if x["runner_number"] == 2)
    assert abs((new_r1_v11 - locked_comp_r1) - exp_d1) <= 0.02
    assert abs((new_r2_v11 - locked_comp_r2) - exp_d2) <= 0.02

    # Verify active model stayed uncorrupted by post-lock bias (flipped or held strictly by delta_wp)
    assert res["updated_settlement"]["win_all"]["runner_number"] == 1
    assert res["updated_settlement"]["win_all"]["won"] is True
    assert res["updated_settlement"]["shadow_v1_0"]["top_runner_number"] == 2
    assert res["updated_settlement"]["shadow_v1_0"]["win_all"]["won"] is False
    assert res["updated_settlement"]["shadow_v1_0"]["rank_changed"] is True


def test_racing_australia_stops_immediately_on_antibot_challenge():
    """RacingAustraliaFormSource must immediately stop without retrying when an anti-bot challenge page is returned."""
    from pipeline.src.sources.racing_australia import RacingAustraliaFormSource

    calls = []

    class _ChallengeHttp:
        def get_text(self, url, headers=None, allow_404=True):
            calls.append(url)
            if "Calendar_Results" in url:
                return '<a href="Form.aspx?Key=2026Dec08,NSW,Beaumont%20Newcastle">Form</a>'
            return "<html><title>Are you human?</title><body>Are you human?</body></html>"

    src = RacingAustraliaFormSource(_ChallengeHttp())
    r1 = src.fetch_meeting_form("2026-12-08", "NSW", "Newcastle")
    assert r1["http_ok"] is False
    assert r1.get("challenge_blocked") is True
    assert src.challenge_hit is True
    # Must NOT retry or hit fallback keys after challenge!
    form_calls = [u for u in calls if "Form.aspx" in u]
    assert len(form_calls) == 1

    # Subsequent calls short-circuit with 0 HTTP hits
    r2 = src.fetch_meeting_form("2026-12-09", "NSW", "Wyong")
    assert r2.get("challenge_blocked") is True
    assert len([u for u in calls if "Form.aspx" in u]) == 1


def test_youtube_venue_collision_guards_and_national_saturday_preview():
    """Verify title-named venue videos never fan out to unrelated tracks while genuine national Saturday previews still match."""
    from pipeline.src.sources.youtube_feed import match_videos_to_meeting

    vids = [
        {
            "video_id": "VSUgrnkYJ5Q",
            "channel": "Racing.com",
            "title": "The Sandown specials and farewell for 2026! | The Verdict",
            "description": "Previewing Saturday racing at Sandown.",
            "published_at": "2026-12-18T02:00:00+00:00",
            "duration_seconds": 2482,
        },
        {
            "video_id": "XGBPAOvkOtk",
            "channel": "Racenet",
            "title": "Kanga elected to VRC board, Melbourne Cup winning jockey back in the saddle + Sandown Preview",
            "description": "We touch on Sandown, plus a brief mention of Eagle Farm.",
            "published_at": "2026-12-16T05:00:00+00:00",
            "duration_seconds": 1620,
        },
        {
            "video_id": "27NBSN7uQ7c",
            "channel": "SENTrack",
            "title": "The Weekend Preview for Saturday's Racing Across Australia",
            "description": "National Saturday preview covering Randwick, Sandown, Eagle Farm, Ascot.",
            "published_at": "2026-12-18T04:00:00+00:00",
            "duration_seconds": 2690,
        },
        {
            "video_id": "yhr6hwbguHY",
            "channel": "Racing.com",
            "title": "The ONE query with Queen Peta, and the big value play in the Ballarat Cup! | The Verdict",
            "description": "Ballarat Cup tips.",
            "published_at": "2026-12-04T02:00:00+00:00",
            "duration_seconds": 3478,
        },
        {
            "video_id": "j6bGtmPs75A",
            "channel": "Racing.com",
            "title": "Cosmic Crusader's best win yet? And HOW did this horse get the photo!? | The Verdict",
            "description": "General chat show.",
            "published_at": "2026-12-14T02:00:00+00:00",
            "duration_seconds": 2691,
        },
    ]

    # (a) Sandown Verdict must NOT match 2026-12-18 Canterbury
    m_cant = match_videos_to_meeting(vids, "Canterbury Park", aliases=["Canterbury"], target_date_str="2026-12-18", state="NSW", tier="Metro")
    assert "VSUgrnkYJ5Q" not in [v["video_id"] for v in m_cant]
    assert "27NBSN7uQ7c" not in [v["video_id"] for v in m_cant]  # Saturday show must not match Friday Canterbury

    # (b) '... + Sandown Preview' must NOT match 2026-12-19 Eagle Farm even though description mentions Eagle Farm
    m_ef = match_videos_to_meeting(vids, "Eagle Farm", target_date_str="2026-12-19", state="QLD", tier="Metro")
    ef_ids = [v["video_id"] for v in m_ef]
    assert "XGBPAOvkOtk" not in ef_ids
    # (c) Genuine national Saturday preview MUST still match Saturday Metro cards (Eagle Farm, Randwick, Sandown)
    assert "27NBSN7uQ7c" in ef_ids

    m_rand = match_videos_to_meeting(vids, "Royal Randwick", aliases=["Randwick"], target_date_str="2026-12-19", state="NSW", tier="Metro")
    assert "27NBSN7uQ7c" in [v["video_id"] for v in m_rand]
    assert "VSUgrnkYJ5Q" not in [v["video_id"] for v in m_rand]

    # Sandown itself DOES match VSUgrnkYJ5Q, XGBPAOvkOtk, and 27NBSN7uQ7c
    m_sand = match_videos_to_meeting(vids, "Sandown", target_date_str="2026-12-19", state="VIC", tier="Metro")
    assert set(v["video_id"] for v in m_sand) == {"VSUgrnkYJ5Q", "XGBPAOvkOtk", "27NBSN7uQ7c"}

    # Ballarat Cup Verdict matches ONLY Ballarat, never Rosehill/Werribee
    m_ball = match_videos_to_meeting(vids, "Ballarat", target_date_str="2026-12-05", state="VIC", tier="Country Feature")
    assert [v["video_id"] for v in m_ball] == ["yhr6hwbguHY"]
    m_rh = match_videos_to_meeting(vids, "Rosehill Gardens", aliases=["Rosehill"], target_date_str="2026-12-05", state="NSW", tier="Metro")
    assert "yhr6hwbguHY" not in [v["video_id"] for v in m_rh]

    # Non-venue chat show j6bGtmPs75A must NOT fan out onto Warwick Farm
    m_wf = match_videos_to_meeting(vids, "Warwick Farm", target_date_str="2026-12-16", state="NSW", tier="Metro")
    assert "j6bGtmPs75A" not in [v["video_id"] for v in m_wf]

    # NSW 'Warwick Farm' preview must NOT bleed onto QLD Warwick (slug warwick-farm, state=QLD)
    wf_vid = [{
        "video_id": "NwfvJHbvPk0",
        "channel": "Racenet",
        "title": "Trainer discusses his Warwick Farm runners",
        "description": "Warwick Farm NSW preview.",
        "published_at": "2026-12-16T01:00:00+00:00",
        "duration_seconds": 136,
    }]
    m_qld_warwick = match_videos_to_meeting(wf_vid, "Warwick Farm", aliases=["Warwick"], target_date_str="2026-12-17", state="QLD", tier="Provincial")
    assert m_qld_warwick == []
    m_nsw_wf = match_videos_to_meeting(wf_vid, "Warwick Farm", target_date_str="2026-12-16", state="NSW", tier="Metro")
    assert [v["video_id"] for v in m_nsw_wf] == ["NwfvJHbvPk0"]


def test_youtube_throwback_old_year_age_restricted_and_gemini_403_no_retry():
    """Verify throwback/old-year and 18+ age-restricted YouTube videos are filtered and 403 does not retry."""
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.sources.youtube_feed import is_post_race_youtube_title, is_video_date_compatible, match_videos_to_meeting

    assert is_post_race_youtube_title("Throwback to the 2022 Northerly Stakes!") is True
    assert is_video_date_compatible({"title": "2022 Northerly Stakes Preview", "published_at": "2026-12-03T01:00:00+00:00"}, "2026-12-05") is False
    # Future-year mentions like '2027 highlights' remain allowed
    assert is_video_date_compatible({"title": "Australia Wide Racing Preview! 2027 highlights + Sandown Quaddie", "published_at": "2026-12-17T01:00:00+00:00"}, "2026-12-19") is True

    vids = [
        {"video_id": "dHaYLIpQ9hY", "channel": "Racenet", "title": "Throwback to the 2022 Northerly Stakes!", "published_at": "2026-12-03T01:00:00+00:00", "duration_seconds": 61},
        {"video_id": "ogQ3cxBN3kc", "channel": "Punters", "title": "Rose's Pakenham Cup Day Preview", "published_at": "2026-12-10T01:00:00+00:00", "duration_seconds": 81, "age_restricted": True},
    ]
    assert match_videos_to_meeting(vids, "Ascot", target_date_str="2026-12-05", state="WA", tier="Metro") == []
    assert match_videos_to_meeting(vids, "Pakenham", target_date_str="2026-12-12", state="VIC", tier="Country Feature") == []

    # 403 PERMISSION_DENIED must abort on attempt 1 with 0 retries and 0 fallback calls
    calls = []
    class _FakeModels:
        def generate_content(self, model, contents, config):
            calls.append(model)
            raise RuntimeError("403 PERMISSION_DENIED: Request had insufficient authentication scopes.")
    class _FakeClient:
        models = _FakeModels()
    class _FakeTypes:
        class GenerateContentConfig:
            def __init__(self, **kwargs): pass

    ga = GeminiBatchAnalyzer(api_key="test-key", min_spacing_seconds=0.0)
    ga.min_spacing_seconds = 0.0
    assert ga._call_gemini_with_retry(_FakeClient(), _FakeTypes(), "prompt") is None
    assert len(calls) == 1


def test_podcast_rss_transcript_cutoff_yt_dedup_venue_guard_and_checkpoint_key():
    """Verify <podcast:transcript> parsing, strict pubDate < cutoff_utc, YT<->Podcast dedup, QLD/NSW guard, and stable GUID key."""
    from datetime import datetime, timezone
    from pipeline.src.sources.news_rss import archive_pre_race_intel, load_archived_youtube_sentiments
    from pipeline.src.sources.podcast_feed import (
        clean_podcast_transcript_text,
        is_duplicate_of_youtube,
        make_podcast_cache_key,
        match_podcasts_to_meeting,
        parse_podcast_rss_xml,
    )

    sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:podcast="https://podcastindex.org/namespace/1.0">
      <channel>
        <item>
          <guid>ep-pre-001</guid>
          <title>NSW Punters Panel Dissect Tomorrow's Warwick Farm Meeting</title>
          <pubDate>Tue, 15 Dec 2026 12:30:00 +0000</pubDate>
          <itunes:duration>32:15</itunes:duration>
          <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" />
          <podcast:transcript url="https://cdn.example.com/ep1.srt" type="application/srt" />
        </item>
        <item>
          <guid>ep-post-002</guid>
          <title>Post-Race Warwick Farm Wash-Up &amp; Weekend Wrap</title>
          <pubDate>Tue, 15 Dec 2026 13:00:00 +0000</pubDate>
          <itunes:duration>25:00</itunes:duration>
          <enclosure url="https://cdn.example.com/ep2.mp3" type="audio/mpeg" />
        </item>
        <item>
          <guid>ep-future-003</guid>
          <title>Warwick Farm Late Preview</title>
          <pubDate>Wed, 16 Dec 2026 03:00:00 +0000</pubDate>
          <itunes:duration>20:00</itunes:duration>
          <enclosure url="https://cdn.example.com/ep3.mp3" type="audio/mpeg" />
        </item>
      </channel>
    </rss>"""

    fcfg = {
        "slug": "racing_hq",
        "name": "Racing HQ",
        "network": "Sky Sports Radio",
        "state_scope": ["NSW", "QLD"],
        "youtube_twin_channels": ["Punters"],
        "min_duration_seconds": 300,
        "max_duration_seconds": 6000,
        "lookback_hours": 72,
    }
    eps = parse_podcast_rss_xml(sample_rss, fcfg)
    # (a) Post-race wash-up is dropped; transcript URL + SRT cleaner work cleanly
    assert len(eps) == 2
    assert eps[0]["has_transcript"] is True
    assert eps[0]["cache_key"] == make_podcast_cache_key("racing_hq", "ep-pre-001") == "podcast:racing_hq:ep-pre-001"
    srt_clean = clean_podcast_transcript_text("1\n00:00:01,000 --> 00:00:04,500\nBenevac is our best bet!\n\n2\n00:00:05,000 --> 00:00:07,000\nAt Randwick.", "application/srt")
    assert "00:00:01" not in srt_clean and "Benevac is our best bet! At Randwick." == srt_clean

    # Strict pubDate < cutoff_utc drops ep-future-003 (03:00Z >= 01:00Z cutoff)
    cutoff = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)
    m_nsw = match_podcasts_to_meeting(eps, "Warwick Farm", cutoff_utc=cutoff, target_date_str="2026-12-16", state="NSW", tier="Metro")
    assert [e["guid"] for e in m_nsw] == ["ep-pre-001"]

    # (c) QLD Warwick (2026-12-17_warwick-farm, state=QLD) must NOT match NSW Warwick Farm episode!
    cutoff_qld = datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)
    m_qld = match_podcasts_to_meeting(eps, "Warwick Farm", aliases=["Warwick"], cutoff_utc=cutoff_qld, target_date_str="2026-12-17", state="QLD", tier="Provincial")
    assert m_qld == []

    # (b) Cross-source YouTube <-> Podcast twin deduplication
    pod_ep = {
        "feed_slug": "hold_all_tickets",
        "title": "Winterbottom Stakes Previewed & Cosmic Crusader's best win",
        "published_at": "2026-11-26T05:52:00+00:00",
        "duration_seconds": 1756,
        "youtube_twin_channels": ["Punters"],
    }
    yt_twin = [{"video_id": "ROBI_2_YhO4", "channel": "Punters", "title": "Winterbottom Stakes Previewed & what was Cosmic Crusader's best win?", "published_at": "2026-11-26T06:00:00+00:00", "duration_seconds": 1756}]
    assert is_duplicate_of_youtube(pod_ep, yt_twin) == "ROBI_2_YhO4"
    # Short 92s YouTube clip must NOT suppress a 29m full podcast episode
    yt_short = [{"video_id": "IPDmyvihX3I", "channel": "Punters", "title": "Winterbottom jockey clip", "published_at": "2026-11-26T06:00:00+00:00", "duration_seconds": 92}]
    assert is_duplicate_of_youtube(pod_ep, yt_short) is None

    # (d) Stable podcast:<slug>:<guid> key persists intact in pre_race_intel without truncation
    class _MemStore:
        def __init__(self): self.docs = {}
        def get_doc(self, c, i): return self.docs.get((c, i))
        def set_doc(self, c, i, d, merge=False):
            cur = dict(self.docs.get((c, i)) or {}) if merge else {}
            cur.update(d)
            self.docs[(c, i)] = cur

    st = _MemStore()
    pkey = make_podcast_cache_key("hold_all_tickets", "cd027589-35a3-41a5-ba30-ac2a005246be")
    archive_pre_race_intel(
        st, "2026-12-12", "pakenham", "Pakenham", datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc),
        yt_runner_sentiments={"warnie": {"name": "Warnie", "score": 7.6, "note": "Podcast tip", "channel": "Hold All Tickets", "video_id": pkey, "published_at": "2026-12-10T05:22:00+00:00"}},
        yt_extracted_video_ids=[pkey],
    )
    sents, ids = load_archived_youtube_sentiments(st, "2026-12-12", "pakenham", datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc))
    assert pkey in ids and sents["warnie"]["video_id"] == pkey




def test_pre_race_intel_caches_ra_form_across_daily_runs():
    """Verify archive_pre_race_intel / load_archived_ra_form caches Form.aspx parses across morning-ingest runs."""
    from datetime import datetime, timezone
    from pipeline.src.sources.news_rss import archive_pre_race_intel, load_archived_ra_form

    class _MemStore:
        def __init__(self):
            self.docs = {}
        def get_doc(self, coll, doc_id):
            return self.docs.get((coll, doc_id))
        def set_doc(self, coll, doc_id, data, merge=False):
            cur = dict(self.docs.get((coll, doc_id)) or {}) if merge else {}
            cur.update(data)
            self.docs[(coll, doc_id)] = cur

    st = _MemStore()
    ra_parsed = {
        "http_ok": True,
        "key": "2026Dec20,VIC,Moe",
        "runner_count": 1,
        "by_race_and_name": {(1, "test runner"): {"days_since_last_run": 14, "days_since_last_trial": None, "is_debutant": False, "trial_runs": []}},
        "by_name": {"test runner": {"days_since_last_run": 14, "days_since_last_trial": None, "is_debutant": False, "trial_runs": []}},
    }
    archive_pre_race_intel(st, "2026-12-20", "moe", "Moe", datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc), ra_form_cache=ra_parsed)
    loaded = load_archived_ra_form(st, "2026-12-20", "moe")
    assert loaded is not None and loaded["http_ok"] is True
    assert loaded["by_race_and_name"][(1, "test runner")]["days_since_last_run"] == 14


def test_commit_firestore_batches_byte_and_count_chunking():
    """Verify _commit_firestore_batches splits large payloads by both byte cap and op count, and handles empty ops cleanly."""
    from pipeline.src.jobs.backfill_factors_v2 import (
        _chunk_firestore_ops,
        _commit_firestore_batches,
        _estimate_firestore_op_bytes,
    )

    class _FakeRef:
        def __init__(self, coll, doc_id):
            self.coll = coll
            self.doc_id = doc_id

    class _FakeColl:
        def __init__(self, coll):
            self.coll = coll
        def document(self, doc_id):
            return _FakeRef(self.coll, doc_id)

    class _FakeBatch:
        def __init__(self, committed_log):
            self.ops = []
            self.committed_log = committed_log
        def set(self, ref, data, merge=False):
            self.ops.append((ref.coll, ref.doc_id, data, merge))
        def commit(self):
            self.committed_log.append(list(self.ops))

    class _FakeDB:
        def __init__(self):
            self.committed_batches = []
        def collection(self, coll):
            return _FakeColl(coll)
        def batch(self):
            return _FakeBatch(self.committed_batches)

    class _FakeStore:
        def __init__(self, dry_run=False):
            self.dry_run = dry_run
            self.db = _FakeDB()

    # 1) Empty list commits cleanly with 0 batches
    st_empty = _FakeStore()
    assert _commit_firestore_batches(st_empty, []) == 0
    assert st_empty.db.committed_batches == []
    assert _chunk_firestore_ops([]) == []

    # 2) Large payloads split cleanly without exceeding configured byte cap
    large_ops = [
        ("races", f"race_{i}", {"payload": "x" * 90_000, "idx": i}, True)
        for i in range(6)
    ]
    max_bytes = 220_000
    st_bytes = _FakeStore()
    committed = _commit_firestore_batches(st_bytes, large_ops, max_ops=45, max_bytes=max_bytes)
    assert committed == 6
    assert len(st_bytes.db.committed_batches) == 3  # 2 ops (~180 KB) per batch, 3 batches total
    for batch_ops in st_bytes.db.committed_batches:
        batch_bytes = sum(_estimate_firestore_op_bytes(c, d, data) for c, d, data, _ in batch_ops)
        assert batch_bytes <= max_bytes
        assert len(batch_ops) <= 45
    flat_ids = [d for b in st_bytes.db.committed_batches for _, d, _, _ in b]
    assert flat_ids == [f"race_{i}" for i in range(6)]

    # 3) Count cap also splits tiny ops cleanly
    tiny_ops = [("settlements", f"s_{i}", {"ok": True}, False) for i in range(5)]
    st_count = _FakeStore()
    assert _commit_firestore_batches(st_count, tiny_ops, max_ops=2, max_bytes=2_000_000) == 5
    assert [len(b) for b in st_count.db.committed_batches] == [2, 2, 1]


def test_v1_2_benter_scale_parity_max_odds_cap_retire_srms_and_shadow_isolation():
    """Verify v1.2A weights, Benter (composite-50)/10 scale parity, $15 max-odds cap (no #2 promotion), retired SRMs, passive exotics, and frozen v1.0 legacy_72_28 shadow isolation."""
    import copy
    import math
    from pipeline.src.engine.pricing import compute_benter_log_pool_probs, price_and_generate_bets
    from pipeline.src.engine.scorer_23pt import (
        load_factor_weights,
        load_factor_weights_v1,
        resolve_model_version_for_date,
    )
    from pipeline.src.engine.scorer_24pt import score_race_25pt
    from pipeline.src.engine.settlement import settle_race

    v12_cfg = load_factor_weights()
    v10_cfg = load_factor_weights_v1()
    w12 = {f["key"]: float(f["weight"]) for f in v12_cfg["factors"]}
    w10 = {f["key"]: float(f["weight"]) for f in v10_cfg["factors"]}

    # 1) Weight & config assertions
    assert v12_cfg["model_version"] == "v1.2"
    assert v12_cfg["pricing_mode"] == "benter_log_pool"
    assert v12_cfg["benter_a"] == 1.03 and v12_cfg["benter_b"] == 0.24
    assert v12_cfg["benter_composite_center"] == 50.0 and v12_cfg["benter_composite_scale"] == 10.0
    assert v12_cfg["max_win_odds"] == 15.0 and v12_cfg["retire_srms"] is True and v12_cfg["passive_exotics"] is True
    assert round(sum(w12.values()), 4) == 100.0
    assert w12["gear_changes"] == 0.0 and w12["weight_claims"] == 0.0 and w12["trainer_jockey_commentary"] == 0.0
    assert w12["jockey_form"] == 2.0 and w12["jockey_course_record"] == 2.5

    # Frozen v1.0 pin assertions
    assert v10_cfg["model_version"] == "v1.0"
    assert v10_cfg["pricing_mode"] == "legacy_72_28"
    assert v10_cfg["max_win_odds"] is None and v10_cfg["retire_srms"] is False
    assert round(sum(w10.values()), 4) == 100.0
    assert w10["gear_changes"] == 3.0 and w10["weight_claims"] == 3.5 and w10["trainer_jockey_commentary"] == 3.0

    # Date resolver boundaries
    assert resolve_model_version_for_date("2026-12-05") == "v1.0"
    assert resolve_model_version_for_date("2026-12-06") == "v1.1"
    assert resolve_model_version_for_date("2026-12-21") == "v1.1"
    assert resolve_model_version_for_date("2026-12-22") == "v1.2"

    # 2) Benter scale parity: (composite - 50.0) / 10.0 strictly from live_win (ignoring opening_win)
    runners = [
        {"runner_number": 1, "name": "Fav A", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 68.0, "opening_win": 4.0, "live_win": 2.4, "market_fluc": {"direction": "Firmer", "fluc_pct": 66.7}},
        {"runner_number": 2, "name": "Sec B", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 62.0, "opening_win": 3.0, "live_win": 3.6, "market_fluc": {"direction": "Drifter", "fluc_pct": -16.7}},
        {"runner_number": 3, "name": "Mid C", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 55.0, "opening_win": 8.0, "live_win": 6.5, "market_fluc": {"direction": "Firmer", "fluc_pct": 23.1}},
        {"runner_number": 4, "name": "Long D", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 50.0, "opening_win": 15.0, "live_win": 16.0, "market_fluc": {"direction": "Steady", "fluc_pct": -6.3}},
        {"runner_number": 5, "name": "Long E", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 48.0, "opening_win": 21.0, "live_win": 26.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -19.2}},
        {"runner_number": 6, "name": "Long F", "barrier": 6, "jockey": "J6", "trainer": "T6", "composite_score": 45.0, "opening_win": 41.0, "live_win": 51.0, "market_fluc": {"direction": "Drifter", "fluc_pct": -19.6}},
    ]
    inv_lv = [1.0 / r["live_win"] for r in runners]
    s_lv = sum(inv_lv)
    etas = [1.03 * math.log((1.0 / r["live_win"]) / s_lv) + 0.24 * ((r["composite_score"] - 50.0) / 10.0) for r in runners]
    m_e = max(etas)
    exps = [math.exp(e - m_e) for e in etas]
    expected_probs = [e / sum(exps) for e in exps]

    direct_probs = compute_benter_log_pool_probs(runners)
    assert direct_probs is not None
    for p_got, p_exp in zip(direct_probs, expected_probs):
        assert abs(p_got - p_exp) < 1e-9

    race_b = {"race_id": "v12-parity", "date": "2026-12-22", "model_version": "v1.2", "scored_runners": copy.deepcopy(runners)}
    priced_b = price_and_generate_bets(race_b, weights_cfg=v12_cfg)
    got_by_rn = {r["runner_number"]: r["probabilities"]["win"] for r in race_b["scored_runners"]}
    for r, p_exp in zip(runners, expected_probs):
        assert abs(got_by_rn[r["runner_number"]] - p_exp) <= 0.0001
    # SRMs retired, Exotics tagged passive_shadow
    assert priced_b["srm_combos"] == []
    assert priced_b["exotics"]["exacta"]["passive_shadow"] is True

    # 3) $15.00 max odds cap: #1 at $18.00 MUST skip with SKIP · MAX ODDS > $15 (NO #2 promotion!)
    # While shadow_v1_0 on the EXACT same race MUST remain uncapped (legacy 72/28) and generate SRMs!
    track_meta = {"name": "Sandown", "home_straight_m": 400, "turning": "Anti-clockwise"}
    weather = {"source": "Open-Meteo", "headwind_kmh": 0.0, "wind_speed_kmh": 6.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    long_race = _sample_race(field_size=7)
    long_race["race_id"] = "v12-max-odds-test"
    long_race["date"] = "2026-12-22"
    long_race["model_version"] = "v1.2"
    for idx, r in enumerate(long_race["runners"]):
        # Open-priced roughie field where #1 sits at $18.00 and everyone else is $19.00-$30.00 so #1 is clear top probability
        r["opening_win"] = 18.0 + idx * 1.5
        r["live_win"] = 18.0 + idx * 1.5
    scored_long = score_race_25pt(long_race, track_meta, weather)
    # Ensure runner 1 is unambiguous #1 in BOTH v1.2 and v1.0
    for sr in scored_long:
        for a in sr["audit_23pt"]:
            a["score"] = 8.5 if sr["runner_number"] == 1 else 5.0
            a["populated"] = True
        sr["composite_score"] = 85.0 if sr["runner_number"] == 1 else 50.0
        sr["locked_audit_23pt"] = copy.deepcopy(sr["audit_23pt"])
        sr["locked_composite_score"] = sr["composite_score"]
    long_race["scored_runners"] = scored_long
    p_long = price_and_generate_bets(long_race, weights_cfg=v12_cfg)
    long_race.update(p_long)

    ws = p_long["win_selection"]
    assert ws["runner_number"] == 1  # NO #2 promotion!
    assert ws["skipped"] is True
    assert ws["unit_stake"] == 0.0
    assert ws["skip_badge"] == "SKIP · MAX ODDS > $15"
    assert "> $15.00 max cap" in ws["skip_reason"]
    assert p_long["srm_combos"] == []

    res_long = [
        {"position": i + 1, "runner_number": i + 1, "name": f"Runner {i + 1}", "barrier": i + 1, "margin_length": i * 0.5}
        for i in range(4)
    ]
    settled_long = settle_race(
        long_race,
        results=res_long,
        dividends={"best_tote_win": {"1": 18.0}, "exacta": 45.0},
        scratched_numbers=set(),
    )
    # v1.2 skips Win (All) & Win (Overlay) due to >$15 cap, retires SRMs, settles passive Exacta
    assert settled_long["model_version"] == "v1.2"
    assert settled_long["win_all"] is None
    assert settled_long["win_overlay"] is None
    assert "> $15.00 max cap" in (settled_long["win_skipped_reason"] or "")
    assert settled_long["srm"] == []
    assert settled_long["exacta"] is not None

    # shadow_v1_0 stays strictly isolated on legacy 72/28: uncapped $18.00 Win settles as WON + SRMs active!
    sh = settled_long["shadow_v1_0"]
    assert sh["model_version"] == "v1.0"
    assert sh["win_all"] is not None
    assert sh["win_all"]["runner_number"] == 1
    assert sh["win_all"]["won"] is True
    assert sh["win_all"]["profit"] == 170.0
    assert len(sh["srm"]) > 0


def test_days_since_run_trial_guard_and_pre_jump_preservation(tmp_path):
    """
    Verify #10 days_since_run hotfix:
      1) Raced horse '31x27' (Jundah) with 14d-ago race + 49d-old JumpOut persists last_run_date/days_since_last_run
         and keeps 7.2 Peak spacing even after past_performances is popped (pre_jump_analyze re-scoring).
      2) Raced horse '31x27' missing dated past runs NEVER falls back to an older JumpOut.
      3) Genuine debutant with trial gets trial recency; debutant with 0 trials stays neutral/unpopulated.
      4) First-up horse off a 120d spell uses spell spacing without a trial, or trial recency if trial is strictly newer.
      5) pre_race_intel ra_form_cache preserves last_run_date, days_since_last_run, career_starts, is_debutant, past_runs.
    """
    import copy
    from datetime import datetime, timezone
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.sources.news_rss import archive_pre_race_intel, load_archived_ra_form

    track_meta = {"name": "Sandown", "home_straight_m": 491, "turning": "Anti-clockwise", "tier": "Metro"}
    weather = {"source": "Open-Meteo", "headwind_kmh": 0.0, "wind_speed_kmh": 8.0, "rain_expected_mm": 0.0, "effect": "Calm"}

    race = _sample_race(field_size=6)
    race["date"] = "2026-12-23"
    race["meeting_name"] = "Sandown"
    race["tier"] = "Metro"

    # R1: Jundah (31x27) — raced 14d ago + 49d-old PAKM JumpOut
    r1 = race["runners"][0]
    r1["name"] = "Jundah"
    r1["last_twenty_starts"] = "31x27"
    r1["career_starts"] = 4
    r1["is_debutant"] = False
    r1["past_performances"] = [{"start_date": "2026-12-09", "venue": "SANL", "position": 7}]
    r1["trial_runs"] = [{"date": "2026-11-04", "venue": "PAKM", "position": 2, "kind": "JumpOut"}]

    # R2: Raced horse '31x27' with NO dated past run and NO days_since_last_run, only 49d-old JumpOut
    r2 = race["runners"][1]
    r2["name"] = "Missing Date Raced"
    r2["last_twenty_starts"] = "31x27"
    r2["past_performances"] = []
    r2["trial_runs"] = [{"date": "2026-11-04", "venue": "PAKM", "position": 2, "kind": "JumpOut"}]

    # R3: Genuine debutant WITH 14d-old trial
    r3 = race["runners"][2]
    r3["name"] = "Debutant With Trial"
    r3["last_twenty_starts"] = ""
    r3["career_starts"] = 0
    r3["is_debutant"] = True
    r3["past_performances"] = []
    r3["trial_runs"] = [{"date": "2026-12-09", "venue": "MRPK", "position": 1, "kind": "Barrier Trial"}]

    # R4: Genuine debutant with 0 trials
    r4 = race["runners"][3]
    r4["name"] = "Debutant No Trial"
    r4["last_twenty_starts"] = ""
    r4["career_starts"] = 0
    r4["is_debutant"] = True
    r4["past_performances"] = []
    r4["trial_runs"] = []

    # R5: First-up off 120d spell, NO trial
    r5 = race["runners"][4]
    r5["name"] = "First Up No Trial"
    r5["last_twenty_starts"] = "421x"
    r5["career_starts"] = 3
    r5["is_debutant"] = False
    r5["past_performances"] = [{"start_date": "2026-08-25", "venue": "CAUL", "position": 1}]
    r5["trial_runs"] = []

    # R6: First-up off 120d spell WITH strictly newer 14d-old trial
    r6 = race["runners"][5]
    r6["name"] = "First Up With Trial"
    r6["last_twenty_starts"] = "421x"
    r6["career_starts"] = 3
    r6["is_debutant"] = False
    r6["past_performances"] = [{"start_date": "2026-08-25", "venue": "CAUL", "position": 1}]
    r6["trial_runs"] = [{"date": "2026-12-09", "venue": "CRAN", "position": 1, "kind": "Barrier Trial"}]

    scored = score_race_23pt(race, track_meta, weather)
    by_num = {sr["runner_number"]: sr for sr in scored}
    aud = {n: {a["key"]: a for a in sr["audit_23pt"]} for n, sr in by_num.items()}

    # 1) Jundah uses actual 14d race spacing & persists fields after past_performances is popped
    assert "past_performances" not in by_num[1]
    assert by_num[1]["last_run_date"] == "2026-12-09"
    assert by_num[1]["days_since_last_run"] == 14
    assert by_num[1]["career_starts"] == 4
    assert by_num[1]["is_debutant"] is False
    assert aud[1]["days_since_run"]["score"] == 7.2
    assert "14 days since last run" in aud[1]["days_since_run"]["reason"]

    # Simulate pre_jump_analyze re-scoring using ONLY persisted runner fields (empty past_performances)
    re_race = copy.deepcopy(race)
    re_race["runners"] = []
    for rn in range(1, 7):
        fresh = copy.deepcopy(race["runners"][rn - 1])
        fresh["past_performances"] = []
        prior = by_num[rn]
        for ek in ("trial_runs", "last_run_date", "days_since_last_run", "career_starts", "is_debutant"):
            if prior.get(ek) is not None:
                fresh[ek] = prior[ek]
        re_race["runners"].append(fresh)
    re_scored = score_race_23pt(re_race, track_meta, weather)
    re_aud = {sr["runner_number"]: {a["key"]: a for a in sr["audit_23pt"]} for sr in re_scored}
    assert re_aud[1]["days_since_run"]["score"] == 7.2
    assert "14 days since last run" in re_aud[1]["days_since_run"]["reason"]
    assert "pre-race trial" not in re_aud[1]["days_since_run"]["reason"]

    # 2) Raced horse missing dates never gets overwritten with 49d-old JumpOut
    assert aud[2]["days_since_run"]["score"] == NEUTRAL_SCORE
    assert aud[2]["days_since_run"]["populated"] is False
    assert "pre-race trial" not in aud[2]["days_since_run"]["reason"]

    # 3) Debutants
    assert aud[3]["days_since_run"]["score"] == 7.0
    assert "14 days since last pre-race trial" in aud[3]["days_since_run"]["reason"]
    assert aud[4]["days_since_run"]["score"] == NEUTRAL_SCORE
    assert aud[4]["days_since_run"]["populated"] is False

    # 4) First-up off 120d spell (no trial vs strictly newer trial)
    assert aud[5]["days_since_run"]["score"] == 5.4
    assert "120-day spell" in aud[5]["days_since_run"]["reason"]
    assert aud[6]["days_since_run"]["score"] == 7.0
    assert "14 days since last pre-race trial" in aud[6]["days_since_run"]["reason"]

    # 5) pre_race_intel ra_form_cache round-trip preserves last_run_date & past_runs
    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))
    archive_pre_race_intel(
        store=store,
        date_str="2026-12-23",
        meeting_slug="sandown",
        meeting_name="Sandown",
        cutoff_utc=datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc),
        ra_form_cache={
            "http_ok": True,
            "key": "2026Dec23,VIC,Sandown",
            "runner_count": 1,
            "by_race_and_name": {
                (7, "jundah"): {
                    "days_since_last_run": 14,
                    "days_since_last_trial": 49,
                    "career_starts": 4,
                    "is_debutant": False,
                    "past_runs": [{"date": "2026-12-09", "start_date": "2026-12-09", "venue": "SANL", "position": 7}],
                    "trial_runs": [{"date": "2026-11-04", "venue": "PAKM", "position": 2, "kind": "JumpOut"}],
                }
            },
            "by_name": {
                "jundah": {
                    "days_since_last_run": 14,
                    "days_since_last_trial": 49,
                    "career_starts": 4,
                    "is_debutant": False,
                    "past_runs": [{"date": "2026-12-09", "start_date": "2026-12-09", "venue": "SANL", "position": 7}],
                    "trial_runs": [{"date": "2026-11-04", "venue": "PAKM", "position": 2, "kind": "JumpOut"}],
                }
            },
        },
    )
    loaded_ra = load_archived_ra_form(store, "2026-12-23", "sandown")
    assert loaded_ra is not None
    rec = loaded_ra["by_race_and_name"][(7, "jundah")]
    assert rec["last_run_date"] == "2026-12-09"
    assert rec["days_since_last_run"] == 14
    assert rec["career_starts"] == 4
    assert rec["is_debutant"] is False
    assert len(rec["past_runs"]) == 1


def test_evening_refresh_preserves_pre_jump_bias_and_locked_audit(tmp_path, monkeypatch):
    """
    Verify 4:30 PM AEDT evening_refresh=True:
      1) SKIPS races already pre_jump_analyzed=True (even if not yet jumped), preserving their
         intraday current_meeting_bias and immutable locked_audit_23pt.
      2) For non-pre-jump races refreshed in the evening, computes meeting_bias from already-settled
         races at that meeting instead of hardcoded compute_meeting_bias([]).
    """
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.firestore_client import FirestoreStore
    from pipeline.src.jobs import morning_ingest

    store = FirestoreStore(dry_run=True, local_dir=str(tmp_path))

    # R1: already settled earlier today (on-pace barrier 2 winner)
    r1_settled = {
        "race_id": "san-r1",
        "date": "2026-12-26",
        "meeting_id": "san-m",
        "meeting_slug": "sandown",
        "meeting_name": "Sandown",
        "race_number": 1,
        "status": "Settled",
        "settled": True,
        "baseline_analyzed": True,
        "pre_jump_analyzed": True,
        "track_condition": "Good4",
        "advertised_start": "2026-12-26T01:00:00+00:00",
        "results": [{"position": 1, "runner_number": 1, "name": "Leader One", "barrier": 2}],
        "scored_runners": [{"runner_number": 1, "name": "Leader One", "barrier": 2, "speedmap_label": "Leader"}],
    }
    store.set_doc("races", "san-r1", r1_settled)

    # R5: future start, ALREADY pre-jump analyzed with intraday bias & locked_audit_23pt
    locked_bias = {
        "sample_size": 1,
        "pace_bias": "Neutral",
        "barrier_bias": "Neutral",
        "summary": "From 1 race(s): Pace=Neutral (1 on-pace / 0 closers), Rail/Draw=Neutral (1 inside / 0 wide).",
    }
    sentinel_locked_audit = [{"key": "current_meeting_bias", "score": 6.4, "has_data": True, "populated": True, "reason": locked_bias["summary"]}]
    r5_pre_jump = {
        "race_id": "san-r5",
        "date": "2026-12-26",
        "meeting_id": "san-m",
        "meeting_slug": "sandown",
        "meeting_name": "Sandown",
        "race_number": 5,
        "status": "Open",
        "settled": False,
        "baseline_analyzed": True,
        "pre_jump_analyzed": True,
        "pre_jump_stage": "final",
        "track_condition": "Good4",
        "advertised_start": "2099-12-26T07:30:00+00:00",
        "meeting_bias": locked_bias,
        "scored_runners": [
            {
                "runner_number": 1,
                "name": "Locked Runner",
                "composite_score": 62.5,
                "live_win": 3.0,
                "rated_price": 3.2,
                "locked_audit_23pt": sentinel_locked_audit,
                "audit_23pt": sentinel_locked_audit,
            }
        ],
    }
    store.set_doc("races", "san-r5", r5_pre_jump)

    # R8: future start, NOT yet pre-jump analyzed (should refresh AND inherit R1's settled meeting_bias!)
    r8_baseline = {
        "race_id": "san-r8",
        "date": "2026-12-26",
        "meeting_id": "san-m",
        "meeting_slug": "sandown",
        "meeting_name": "Sandown",
        "race_number": 8,
        "status": "Open",
        "settled": False,
        "baseline_analyzed": True,
        "pre_jump_analyzed": False,
        "track_condition": "Good4",
        "advertised_start": "2099-12-26T09:00:00+00:00",
        "scored_runners": [],
    }
    store.set_doc("races", "san-r8", r8_baseline)

    fetched_ids: list[str] = []

    class _FakeLadbrokes:
        def __init__(self, http):
            pass

        def fetch_aus_meetings(self, date_str, **kwargs):
            return [
                {
                    "meeting_id": "san-m",
                    "meeting_slug": "sandown",
                    "name": "Sandown",
                    "display_name": "Sandown",
                    "state": "VIC",
                    "tier": "Metro",
                    "track_condition": "Good4",
                    "track_meta": {"name": "Sandown", "home_straight_m": 491, "turning": "Anti-clockwise", "tier": "Metro"},
                    "races": [
                        {"race_id": "san-r1", "race_number": 1, "status": "Final", "start_time": "2026-12-26T01:00:00+00:00"},
                        {"race_id": "san-r5", "race_number": 5, "status": "Open", "start_time": "2099-12-26T07:30:00+00:00"},
                        {"race_id": "san-r8", "race_number": 8, "status": "Open", "start_time": "2099-12-26T09:00:00+00:00"},
                    ],
                    "quaddie_races": [5, 6, 7, 8],
                }
            ]

        def fetch_race_event(self, race_id, use_cache=True):
            fetched_ids.append(race_id)
            ev = _sample_race(field_size=6)
            ev["race_id"] = race_id
            ev["race_number"] = 8 if race_id == "san-r8" else 5
            ev["status"] = "Open"
            ev["advertised_start"] = "2099-12-26T09:00:00+00:00"
            ev["results"] = []
            ev["dividends"] = {}
            ev["track_condition"] = "Good4"
            ev["track_condition_band"] = "Good"
            ev["rail_position"] = "True"
            return ev

    class _FakeWeather:
        def __init__(self, http):
            pass

        def fetch_track_weather(self, track_meta, target_date=None):
            return {"source": "Open-Meteo", "wind_speed_kmh": 10.0, "wind_kph": 10.0, "headwind_kmh": 0.0, "rain_expected_mm": 0.0}

    class _FakeYT:
        last_matched_videos: list = []

        def __init__(self, http):
            pass

        def fetch_recent_channel_videos(self, upper_bound_utc=None):
            return []

        def fetch_meeting_transcript(self, *args, **kwargs):
            return [], ""

        def match_meeting_videos(self, *args, **kwargs):
            return [], ""

    class _FakePod:
        def __init__(self, http):
            pass

        def fetch_recent_episodes(self, now_utc=None):
            return [], {}

    class _FakeNews:
        last_matched_articles: list = []

        def __init__(self, http):
            pass

        def fetch_daily_articles(self, **kwargs):
            return []

        def fetch_meeting_news(self, **kwargs):
            return [], ""

    class _FakeNsw:
        def __init__(self, http):
            pass

        def fetch_recent_trials(self, *args, **kwargs):
            return {}

        def fetch_ladbrokes_daily_blog_html(self, *args, **kwargs):
            return ""

        def fetch_meeting_pre_stewards(self, *args, **kwargs):
            return False, {}

        def extract_blog_notes_for_meeting(self, *args, **kwargs):
            return {}

    class _FakeRA:
        def __init__(self, http):
            pass

        def fetch_meeting_form(self, *args, **kwargs):
            return {"http_ok": False, "by_race_and_name": {}, "by_name": {}}

    monkeypatch.setattr(morning_ingest, "FirestoreStore", lambda dry_run=False: store)
    monkeypatch.setattr(morning_ingest, "LadbrokesSource", _FakeLadbrokes)
    monkeypatch.setattr(morning_ingest, "WeatherSource", _FakeWeather)
    monkeypatch.setattr(morning_ingest, "YouTubeFeedDiscovery", _FakeYT)
    monkeypatch.setattr(morning_ingest, "PodcastFeedDiscovery", _FakePod)
    monkeypatch.setattr(morning_ingest, "NewsRssSource", _FakeNews)
    monkeypatch.setattr(morning_ingest, "NswFreeFieldsSource", _FakeNsw)
    monkeypatch.setattr(morning_ingest, "RacingAustraliaFormSource", _FakeRA)
    monkeypatch.setattr(morning_ingest, "GeminiBatchAnalyzer", lambda: GeminiBatchAnalyzer(api_key=""))

    morning_ingest.run_morning_ingest(date_str="2026-12-26", dry_run=True, force=False, evening_refresh=True)

    # 1) R5 (pre_jump_analyzed=True) was NEVER refetched or overwritten!
    assert "san-r5" not in fetched_ids
    r5_after = store.get_doc("races", "san-r5")
    assert r5_after["meeting_bias"]["sample_size"] == 1
    assert r5_after["scored_runners"][0]["locked_audit_23pt"] == sentinel_locked_audit

    # 2) R8 (not pre-jump analyzed) WAS refreshed AND inherited R1's settled meeting_bias (sample_size == 1)!
    assert "san-r8" in fetched_ids
    r8_after = store.get_doc("races", "san-r8")
    assert r8_after["meeting_bias"]["sample_size"] == 1
    assert "From 1 race(s)" in r8_after["meeting_bias"]["summary"]


def test_multi_point_price_flucs_and_history_dedup_and_cap():
    from pipeline.src.sources.ladbrokes import (
        append_price_history_snapshot,
        extract_clean_price_flucs,
    )

    # 1) Deduplicates consecutive identical prices, ignores malformed items, preserves opening + recent cap
    cleaned = extract_clean_price_flucs(
        [12.0, "bad", None, 12.0, 10.0, 9.5, 9.5, 8.5, 8.0, 7.5, 7.0, 6.5, 6.0],
        opening_win=12.0,
        live_win=5.5,
        max_points=8,
    )
    assert len(cleaned) == 8
    assert cleaned[0] == 12.0
    assert cleaned[-1] == 5.5
    assert cleaned == [12.0, 8.5, 8.0, 7.5, 7.0, 6.5, 6.0, 5.5]

    # 2) Graceful non-fatal handling on non-list/malformed upstream payloads
    assert extract_clean_price_flucs("not-a-list", opening_win=4.6, live_win=3.8) == [4.6, 3.8]
    assert extract_clean_price_flucs(None, opening_win=0.0, live_win=0.0) == []

    # 3) Price history snapshot deduplication & cap trimming (preserves first snapshot + last cap-1)
    hist = []
    hist = append_price_history_snapshot(hist, 8.0, "2026-12-26T00:00:00Z", max_points=4)
    hist = append_price_history_snapshot(hist, 8.0, "2026-12-26T00:10:00Z", max_points=4)  # deduped!
    assert len(hist) == 1
    hist = append_price_history_snapshot(hist, 7.5, "2026-12-26T00:20:00Z", max_points=4)
    hist = append_price_history_snapshot(hist, 7.0, "2026-12-26T00:30:00Z", max_points=4)
    hist = append_price_history_snapshot(hist, 6.5, "2026-12-26T00:40:00Z", max_points=4)
    hist = append_price_history_snapshot(hist, 6.0, "2026-12-26T00:50:00Z", max_points=4)
    assert len(hist) == 4
    assert [pt["price"] for pt in hist] == [8.0, 7.0, 6.5, 6.0]
    assert hist[0]["ts"] == "2026-12-26T00:00:00Z"


def test_sanitize_race_preview_and_gemini_optional_field(monkeypatch):
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, sanitize_race_preview

    # Strips markdown asterisks and trims dangling trailing preposition cleanly
    good = sanitize_race_preview(
        "**#11 Duomo** maps right behind a genuine tempo and looks primed to break through third-up. "
        "Main danger is **#12 Hello Dolly Diva**, who finished strongly at big odds at."
    )
    assert good is not None
    assert "**" not in good
    assert good.endswith("at big odds.")
    assert not good.endswith("odds at.")

    # Rejects modelling jargon so frontend falls back cleanly
    assert sanitize_race_preview("#11 Duomo (Rating 64/100) has a +8% model lean against the fair market.") is None
    assert sanitize_race_preview("Backed by Bayes SR and no-vig +EV value.") is None
    assert sanitize_race_preview("Too short.") is None
    assert sanitize_race_preview(None) is None

    # Mock Gemini batch analyzer: pre-pricing batch must NOT write race_preview;
    # post-pricing generate_post_pricing_previews writes validated 1->2->3->4 previews only.
    analyzer = GeminiBatchAnalyzer(api_key="dummy-key", min_spacing_seconds=10.0)
    monkeypatch.setattr(
        analyzer,
        "_call_gemini_with_retry",
        lambda client, types, prompt: {
            "_model": "gemini-3.1-flash-lite",
            "races": [
                {
                    "race_id": "ef-r1",
                    "race_summary": "Competitive 1400m sprint.",
                    "race_preview": "Pre-pricing preview must be ignored here.",
                    "runners": [],
                },
            ],
            "previews": [
                {
                    "race_id": "ef-r1",
                    "race_preview": (
                        "Honest speed looks assured with #11 Duomo getting the gun trail off pace on the back of a sharp trial win. "
                        "#12 Hello Dolly Diva launches late if the tempo holds after closing hard at her last start. "
                        "#2 Moonan Quartz gets every favour from gate one, while #4 Astern Effort brings winning track form to the exotics."
                    ),
                },
                {
                    "race_id": "ef-r4",
                    "race_preview": "#9 Esha has Rating 68/100 and +6% no-vig model lean.",  # jargon -> must reject!
                },
            ],
        },
    )

    races = [
        {
            "race_id": "ef-r1",
            "race_number": 1,
            "name": "R1",
            "distance": 1400,
            "track_condition": "Good4",
            "rail_position": "True",
            "scored_runners": [
                {"runner_number": 11, "name": "Duomo", "barrier": 4, "jockey": "J. Orman", "trainer": "T. Gollan", "weight_carried": 57.0, "composite_score": 68.0},
                {"runner_number": 12, "name": "Hello Dolly Diva", "barrier": 2, "jockey": "R. Maloney", "trainer": "C. Waller", "weight_carried": 56.5, "composite_score": 64.0},
                {"runner_number": 2, "name": "Moonan Quartz", "barrier": 1, "jockey": "B. Thompson", "trainer": "S. Kendrick", "weight_carried": 58.0, "composite_score": 60.0},
                {"runner_number": 4, "name": "Astern Effort", "barrier": 7, "jockey": "A. Jones", "trainer": "K. Schweida", "weight_carried": 55.5, "composite_score": 57.0},
            ],
        },
        {
            "race_id": "ef-r4",
            "race_number": 4,
            "name": "R4",
            "distance": 1000,
            "track_condition": "Good4",
            "rail_position": "True",
            "scored_runners": [
                {"runner_number": 9, "name": "Esha", "barrier": 3, "jockey": "R. Maloney", "trainer": "T. Gollan", "weight_carried": 56.0, "composite_score": 66.0},
                {"runner_number": 1, "name": "Zoubaby", "barrier": 5, "jockey": "J. Orman", "trainer": "C. Waller", "weight_carried": 58.0, "composite_score": 62.0},
            ],
        },
    ]
    res = analyzer.analyze_meeting_batch("Eagle Farm", {}, {}, races)
    assert res["used_gemini"] is True
    assert "race_preview" not in races[0]

    prev_res = analyzer.generate_post_pricing_previews("Eagle Farm", races)
    assert prev_res["previews_valid"] == 1
    assert prev_res["previews_rejected"] == 1
    assert races[0].get("race_preview", "").startswith("Honest speed looks assured")
    assert races[1].get("race_preview") is None


def test_boxing_day_audit_and_prompt_3b_fixes():
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.engine.pricing import price_and_generate_bets
    from pipeline.src.engine.scorer_23pt import compute_meeting_bias, score_race_23pt
    from pipeline.src.engine.settlement import settle_race
    from pipeline.src.jobs import post_race_settle, pre_jump_analyze
    from pipeline.src.sources.betfair_bsp import BetfairBspSource
    from pipeline.src.sources.ladbrokes import match_track
    from pipeline.src.sources.racing_australia import parse_ra_form_html

    # 1. Pre-jump lock window tightened from 40.0 -> 20.0m
    assert 18.0 <= pre_jump_analyze.FINAL_LOCK_THRESHOLD_MINUTES <= 20.0

    # 2. Bias threshold floor bug fixed (math.ceil(n * 0.6)): 2/4 = 50% MUST stay Neutral, 3/4 = 75% triggers bias!
    def _mk_settled_race(rnum: int, barrier: int, style: str):
        return {
            "race_number": rnum,
            "track_condition": "Good4",
            "results": [{"runner_number": 1, "position": 1, "barrier": barrier}],
            "scored_runners": [
                {"runner_number": 1, "barrier": barrier, "speedmap_label": style, "is_scratched": False},
                *[
                    {"runner_number": i, "barrier": i, "speedmap_label": "Midfield", "is_scratched": False}
                    for i in range(2, 11)
                ],
            ],
        }

    four_races_50pct = [
        _mk_settled_race(1, 2, "Leader"),
        _mk_settled_race(2, 1, "On-Pace"),
        _mk_settled_race(3, 8, "Midfield"),
        _mk_settled_race(4, 9, "Backmarker"),
    ]
    b4 = compute_meeting_bias(four_races_50pct, current_track_condition="Good4")
    assert b4["sample_size"] == 4
    assert b4["pace_bias"] == "Neutral"
    assert b4["barrier_bias"] == "Neutral"

    four_races_75pct = [
        _mk_settled_race(1, 2, "Leader"),
        _mk_settled_race(2, 1, "On-Pace"),
        _mk_settled_race(3, 3, "Leader"),
        _mk_settled_race(4, 9, "Backmarker"),
    ]
    b4_strong = compute_meeting_bias(four_races_75pct, current_track_condition="Good4")
    assert b4_strong["pace_bias"] == "On-Pace"
    assert b4_strong["barrier_bias"] == "Inside"

    # 3. Alternate-race scratching guard present in Gemini meeting prompt
    analyzer = GeminiBatchAnalyzer(api_key="dummy-key")
    prompt = analyzer._build_meeting_prompt("Eagle Farm", {}, {}, [])
    assert "ALTERNATE-RACE SCRATCHING GUARD" in prompt
    assert "different race or venue" in prompt

    # 4. $151.00 display cap must NOT create fake overlays on $201/$301/$401 outsiders; $1.50 passes, $1.40 blocked
    race_pricing = {
        "race_id": "test-cap-overlay",
        "date": "2026-12-26",
        "distance": 1200,
        "scored_runners": [
            {"runner_number": 1, "name": "Short Fav", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 82.0, "live_win": 1.40, "opening_win": 1.45, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 2, "name": "Floor Pass", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 88.0, "live_win": 1.50, "opening_win": 1.60, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 3, "name": "Outsider 201", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 45.0, "live_win": 201.0, "opening_win": 201.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 4, "name": "Outsider 301", "barrier": 4, "jockey": "J4", "trainer": "T4", "composite_score": 44.0, "live_win": 301.0, "opening_win": 301.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 5, "name": "Outsider 401", "barrier": 5, "jockey": "J5", "trainer": "T5", "composite_score": 43.0, "live_win": 401.0, "opening_win": 401.0, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
        ],
    }
    p_res = price_and_generate_bets(race_pricing)
    by_rn = {r["runner_number"]: r for r in race_pricing["scored_runners"]}
    assert by_rn[1]["is_value_overlay"] is False  # < $1.50 floor
    assert by_rn[3]["is_value_overlay"] is False and by_rn[3]["rated_price"] == 151.0
    assert by_rn[4]["is_value_overlay"] is False and by_rn[4]["rated_price"] == 151.0
    assert by_rn[5]["is_value_overlay"] is False and by_rn[5]["rated_price"] == 151.0
    # And a genuine $1.50 overlay (high composite vs $1.50 market) IS allowed
    race_150 = {
        "race_id": "test-150-floor",
        "date": "2026-12-26",
        "distance": 1200,
        "scored_runners": [
            {"runner_number": 1, "name": "Fair 150", "barrier": 1, "jockey": "J1", "trainer": "T1", "composite_score": 95.0, "live_win": 1.50, "opening_win": 1.50, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 2, "name": "Rival A", "barrier": 2, "jockey": "J2", "trainer": "T2", "composite_score": 40.0, "live_win": 6.00, "opening_win": 6.00, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
            {"runner_number": 3, "name": "Rival B", "barrier": 3, "jockey": "J3", "trainer": "T3", "composite_score": 40.0, "live_win": 7.00, "opening_win": 7.00, "market_fluc": {"direction": "Steady", "fluc_pct": 0.0}},
        ],
    }
    price_and_generate_bets(race_150)
    assert next(r for r in race_150["scored_runners"] if r["runner_number"] == 1)["is_value_overlay"] is True

    # 5. Warwick (QLD) never collides with Warwick Farm (NSW)
    assert match_track("Warwick", state="QLD") is None
    nsw_wf = match_track("Warwick Farm", state="NSW")
    assert nsw_wf is not None and nsw_wf[0] == "warwick-farm" and nsw_wf[1]["state"] == "NSW"

    # 6. RA parser recent_history + track_condition + class_label + no bogus 0.0L on non-winning JumpOut + Jumpout wording
    sample_ra_html = """
    <span class="raceNum">Race 1</span>
    <table class="horse-form-table">
      <span class="horse-number">2</span>
      <span class="horse-name">Jackknife</span>
      <b>Record:</b> 8: 2-1-1
      <table class="horse-last-start">
        <tr class="OddRow">
          <td class="Pos"><font>J</font> 2 of 9</td>
          <td class="remain">CRAN 12Oct26 800m Good4 JumpOut</td>
        </tr>
        <tr class="EvenRow">
          <td class="Pos">3 of 12</td>
          <td class="remain">BRAT 05Oct26 1200m Soft5 0 - 62 Bar 4 58.0kg $4.50, 1.2L</td>
        </tr>
        <tr class="OddRow">
          <td class="Pos">1 of 10</td>
          <td class="remain">SANH 26Dec26 1200m Good4 BM70, 0.5L</td>
        </tr>
      </table>
    </table>
    """
    parsed_ra = parse_ra_form_html(sample_ra_html, "2026-12-26")
    rec = parsed_ra["by_name"]["jackknife"]
    rh = rec["recent_history"]
    # Zero-lookahead dropped 2026-12-26 row; 2 pre-race entries remain
    assert len(rh) == 2
    assert rh[0]["type"] == "jumpout" and rh[0]["track"] == "CRAN" and "margin_l" not in rh[0]
    assert rh[1]["type"] == "race" and rh[1]["track_condition"] == "Soft5" and rh[1]["class_label"] == "0-62" and rh[1]["class_code"] == "0-62" and rh[1]["margin_l"] == 1.2
    assert all(v is not None for item in rh for v in item.values())

    # Score runner with JumpOut (no 0.0L margin & uses 'jumpout' wording instead of 'barrier trial')
    race_j = _sample_race(field_size=6)
    race_j["date"] = "2026-12-26"
    race_j["runners"][0]["trial_runs"] = rec["trial_runs"]
    race_j["runners"][0]["recent_history"] = rh
    scored_j = score_race_23pt(race_j, {"name": "Sandown", "home_straight_m": 400, "turning": "Anti-clockwise"}, {"effect": "Calm", "wind_kph": 5.0})
    r1_j = next(x for x in scored_j if x["runner_number"] == 1)
    tr_aud = next(a for a in r1_j["audit_23pt"] if a["key"] == "recent_trials")
    assert "jumpout" in tr_aud["reason"].lower() and "barrier trial" not in tr_aud["reason"].lower()
    assert "0.0L" not in tr_aud["reason"]
    assert len(r1_j.get("recent_history") or []) == 2

    # 7. tote_sp populated for losing picks from final_sp_by_runner + late-SP catch-up detector
    race_sp = _sample_race(field_size=6)
    race_sp["date"] = "2026-12-26"
    race_sp["model_version"] = "v1.2"
    race_sp["scored_runners"] = scored_j
    race_sp.update(price_and_generate_bets(race_sp))
    top_rn = race_sp["win_selection"]["runner_number"]
    other_rn = next(r["runner_number"] for r in scored_j if r["runner_number"] != top_rn)
    settled_loss = settle_race(
        race_sp,
        results=[{"runner_number": other_rn, "position": 1}, {"runner_number": top_rn, "position": 2}],
        dividends={"best_tote_win": {str(other_rn): 4.20}},
        final_sp_by_runner={str(top_rn): 2.65, str(other_rn): 4.20},
    )
    assert settled_loss["win_all"]["won"] is False
    assert settled_loss["win_all"]["tote_sp"] == 2.65
    assert post_race_settle._needs_tote_sp_backfill(settled_loss) is False
    assert post_race_settle._needs_tote_sp_backfill({"win_all": {"void": False, "scratched": False, "tote_sp": None}}) is True

    # 8. Betfair BSP 2-day CSV union filters strictly by parsed AU race date
    class _StubHttp:
        def get_text(self, url, headers=None, allow_404=True):
            if "12122026.csv" in url and "auswin" in url:
                return "menu_hint,event_dt,selection_name,bsp,win_lose,ppwap\nAUS / Gawl (AUS) 12th Dec,12-12-2026 02:30,Early Bird,3.50,1,3.40\nAUS / Other 11th Dec,11-12-2026 23:00,Wrong Day,5.00,0,5.00\n"
            if "13122026.csv" in url and "auswin" in url:
                return "menu_hint,event_dt,selection_name,bsp,win_lose,ppwap\nAUS / Gawl (AUS) 12th Dec,12-12-2026 09:45,Twilight Star,6.20,0,6.00\nAUS / Rand 13th Dec,13-12-2026 02:00,Next Day,2.50,1,2.50\n"
            return None

    bsp_map = BetfairBspSource(_StubHttp()).fetch_daily_bsp("2026-12-12")
    assert "earlybird" in bsp_map and bsp_map["earlybird"]["win_bsp"] == 3.5
    assert "twilightstar" in bsp_map and bsp_map["twilightstar"]["win_bsp"] == 6.2
    assert "wrongday" not in bsp_map and "nextday" not in bsp_map


def test_same_pool_fixed_sp_and_recent_history_v12_sanitizer():
    from pipeline.scripts.backfill_recent_history_v12 import sanitize_recent_history_rows
    from pipeline.scripts.backfill_tote_sp import _resolve_consistent_sp

    # 1. Winning pick: tote_sp uses Fixed SP (3.40) for same-pool CLV while settled_odds/profit stay on One Pool div (3.00)
    race = _sample_race(field_size=6)
    race["date"] = "2026-12-26"
    race["model_version"] = "v1.2"
    scored = score_race_23pt(race, {"name": "Morphettville", "home_straight_m": 334, "turning": "Anti-clockwise"}, {"effect": "Calm", "wind_kph": 5.0})
    race["scored_runners"] = scored
    race.update(price_and_generate_bets(race))
    top_rn = race["win_selection"]["runner_number"]
    other_rn = next(r["runner_number"] for r in scored if r["runner_number"] != top_rn)

    settled_win = settle_race(
        race,
        results=[{"runner_number": top_rn, "position": 1}, {"runner_number": other_rn, "position": 2}],
        dividends={"best_tote_win": {str(top_rn): 3.00}},
        final_sp_by_runner={str(top_rn): 3.40, str(other_rn): 5.00},
    )
    wa = settled_win["win_all"]
    assert wa["won"] is True
    assert wa["tote_sp"] == 3.40
    assert wa["tote_sp_source"] == "fixed_sp"
    assert wa["one_pool_win_div"] == 3.00
    assert wa["settled_odds"] == 3.00
    assert wa["return"] == 30.0
    assert wa["profit"] == 20.0

    # 2. Backfill resolver aligns prior One Pool winner tote_sp to Fixed SP while preserving one_pool_win_div
    sp, src, op = _resolve_consistent_sp(
        str(top_rn),
        {"won": True, "tote_sp": 3.00},
        {str(top_rn): 3.40},
        {str(top_rn): 3.00},
    )
    assert sp == 3.40 and src == "fixed_sp" and op == 3.00

    # 3. Zero-lookahead sanitizer drops race-day/future rows and omits None/empty optional keys
    raw_rows = [
        {"type": "race", "date": "2026-12-26", "track": "RAND", "distance_m": 1200, "finish_pos": 1},
        {"type": "race", "date": "2026-12-27", "track": "RAND", "distance_m": 1200, "finish_pos": 2},
        {"type": "jumpout", "date": "2026-12-17", "track": "MORN", "distance_m": 900, "margin_l": None, "class_label": ""},
        {"type": "race", "date": "2026-12-09", "track": "WYNG", "distance_m": 1100, "track_condition": "Good4", "finish_pos": 2, "field_size": 8, "margin_l": 0.21},
    ]
    cleaned = sanitize_recent_history_rows(raw_rows, race_date="2026-12-26")
    assert len(cleaned) == 2
    assert all(r["date"] < "2026-12-26" for r in cleaned)
    assert "margin_l" not in cleaned[0] and "class_label" not in cleaned[0]
    assert cleaned[1]["margin_l"] == 0.21


def test_race_preview_rejects_literal_tab_placeholder():
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, sanitize_race_preview

    bad = (
        "Expect an honest tempo up front. #tab Duomo maps right behind the leaders and brings strong trial form, "
        "while #tab Hello Dolly Diva shapes as the main danger."
    )
    assert sanitize_race_preview(bad) is None
    assert sanitize_race_preview(bad.replace("#tab", "#TAB")) is None

    good = (
        "Expect an honest tempo up front. #11 Duomo maps right behind the leaders and brings strong trial form, "
        "while #4 Hello Dolly Diva shapes as the main danger."
    )
    sanitized = sanitize_race_preview(good)
    assert sanitized is not None and "#11 Duomo" in sanitized and "#4 Hello Dolly Diva" in sanitized

    prompt = GeminiBatchAnalyzer._build_post_pricing_preview_prompt(
        meeting_name="Eagle Farm",
        compact_payload=[],
    )
    assert "#11 Duomo" in prompt
    assert "#tab Horse Name" not in prompt
    assert "ZERO STOCK CLICH" in prompt
    assert "Vary your opening verb" in prompt


def test_ra_starting_price_parser_and_stale_trial_and_deduction_fluc():
    from pipeline.src.engine.scorer_23pt import compute_market_fluc
    from pipeline.src.sources.racing_australia import parse_ra_form_html, parse_ra_starting_price

    # 1. RA Starting Price parser NEVER matches prize money ($150,000, $152,000, ($5,400), $000)
    assert (
        parse_ra_starting_price(
            "MORN 08Jun26 1600m Soft7 BM66 $60,000 ($5,400) Damien Thornton 56kg Barrier 7 Rtg 62 1st The Devil In Her 60kg, 3.25L, $11/$9.50/$9/$9.50"
        )
        == 9.5
    )
    assert (
        parse_ra_starting_price(
            "FLEM 03Nov26 2000m Soft5 BM80 $152,000 ($3,000) 58.5kg Barrier 12 4.48L, $14/$15/$15.20"
        )
        == 15.2
    )
    assert parse_ra_starting_price("CRAN 19Dec25 1000m Good4 BM62 $40,000 ($800) 57kg Barrier 5 5.86L, $8.50/$8/$12/$10.00") == 10.0
    assert parse_ra_starting_price("PAKS 24Aug26 1000m Synthetic BM56 $22,000 ($550) 59.5kg Barrier 6 13.80L, $2.20F") == 2.2
    assert parse_ra_starting_price("BRAT 06Dec25 1200m Soft6 $175,000 54kg Barrier 10 23.5L, $101") == 101.0
    assert parse_ra_starting_price("SANH 14Nov26 2400m Heavy8 BM80 $150,000 58kg Barrier 3 6.9L, $151") == 151.0
    assert parse_ra_starting_price("CAUL 14Oct26 2000m Good4 BM78 $130,000 58.5kg Barrier 4 6.01L, $17.50F") == 17.5
    assert parse_ra_starting_price("MORN 28Oct26 750m Jump Out - S5 $000 Mark Zahra 0kg Barrier 0 0:42.51") is None

    # Full HTML row parses real SP (not prize money) AND full 'Barrier 7' AND skips 0kg on jumpout
    sample_html = """
    <span class="raceNum">Race 1</span>
    <table class="horse-form-table">
      <span class="horse-number">11</span>
      <span class="horse-name">Elonia</span>
      <b>Record:</b> 7: 1-0-0
      <table class="horse-last-start">
        <tr class="OddRow">
          <td class="Pos">9 of 9</td>
          <td class="remain">PAKS 24Sep26 1000m Good4 BM56 $22,000 ($550) 58.5kg Barrier 6 11.41L, $10/$11/$12/$11</td>
        </tr>
        <tr class="EvenRow">
          <td class="Pos"><I><b><font color="black">J</font></b>4 of 6</I></td>
          <td class="remain"><I>MORN 16Sep26 800m Jump Out - S5 $000 0kg Barrier 0 0:52.89</I></td>
        </tr>
      </table>
    </table>
    """
    parsed = parse_ra_form_html(sample_html, "2026-12-26")
    elonia_rh = parsed["by_name"]["elonia"]["recent_history"]
    assert elonia_rh[0]["starting_price"] == 11.0
    assert elonia_rh[0]["barrier"] == 6
    assert elonia_rh[1]["type"] == "jumpout"
    assert "starting_price" not in elonia_rh[1] and "weight_kg" not in elonia_rh[1] and "barrier" not in elonia_rh[1]

    # 2. Scorer strictly ignores pre-last-race & >60d trials (Toowoomba R1 #11 Elonia scenario)
    race = _sample_race(field_size=6)
    race["date"] = "2026-12-26"
    race["runners"][0]["name"] = "Elonia"
    race["runners"][0]["last_run_date"] = "2026-09-24"
    race["runners"][0]["days_since_last_run"] = 93
    race["runners"][0]["career_starts"] = 7
    race["runners"][0]["last_twenty_starts"] = "8x1080x99x"
    race["runners"][0]["trial_runs"] = [
        {"date": "2026-09-16", "venue": "MORN", "position": 4, "starters": 6, "margin": 0.0, "kind": "JumpOut", "source": "Racing Australia JumpOut"}
    ]
    # Runner 2 has a valid post-last-race recent jumpout (12d ago)
    race["runners"][1]["last_run_date"] = "2026-11-01"
    race["runners"][1]["days_since_last_run"] = 55
    race["runners"][1]["trial_runs"] = [
        {"date": "2026-12-14", "venue": "CRAN", "position": 2, "starters": 7, "margin": 0.0, "kind": "JumpOut", "source": "Racing Australia JumpOut"}
    ]
    scored = score_race_23pt(race, {"name": "Toowoomba", "home_straight_m": 330, "turning": "Clockwise"}, {"effect": "Calm", "wind_kph": 5.0})
    r1 = next(x for x in scored if x["runner_number"] == 1)
    r2 = next(x for x in scored if x["runner_number"] == 2)
    t1 = next(a for a in r1["audit_23pt"] if a["key"] == "recent_trials")
    t2 = next(a for a in r2["audit_23pt"] if a["key"] == "recent_trials")
    ctd1 = next(a for a in r1["audit_23pt"] if a["key"] == "class_track_distance")
    assert t1["score"] == 5.0 and t1["populated"] is False
    assert "no trial/jumpout since last race" in t1["reason"].lower()
    assert t2["populated"] is True and t2["score"] > 6.5 and "jumpout" in t2["reason"].lower() and "0.0L" not in t2["reason"]
    assert "tracked" not in ctd1["reason"].lower() and "career starts" in ctd1["reason"].lower()

    # 3. Scratching-deduction-adjusted market_fluc (Toowoomba R1 ratio 1.245)
    revantas = compute_market_fluc(12.0, 12.0, deduction_ratio=1.245)
    elonia_mf = compute_market_fluc(35.0, 27.0, deduction_ratio=1.245)
    aeropower = compute_market_fluc(9.5, 5.5, deduction_ratio=1.245)
    assert revantas["direction"] == "Drifter" and revantas["fluc_pct"] < -15.0
    assert elonia_mf["direction"] == "Steady" and abs(elonia_mf["fluc_pct"]) < 6.0
    assert aeropower["direction"] == "Firmer" and aeropower["fluc_pct"] > 30.0

    # 4. Track-code full name expansion in prose + official Ladbrokes scratching deduction capture
    from pipeline.src.engine.scorer_23pt import expand_track_code
    from pipeline.src.sources.ladbrokes import LadbrokesSource

    assert expand_track_code("DEAG") == "Deagon"
    assert expand_track_code("PAKS") == "Pakenham Synthetic"
    assert expand_track_code("E FM") == "Eagle Farm"

    class _StubLbHttp:
        def get_json(self, url, params=None):
            return {
                "data": {
                    "race": {"race_number": 1, "description": "Test Hcp", "distance": 1100, "track_condition": "Good4"},
                    "runners": [
                        {"runner_number": 1, "name": "Active Horse", "barrier": 2, "is_scratched": False, "odds": {"fixed_win": 2.5}, "flucs": [3.0, 2.5]},
                        {
                            "runner_number": 3,
                            "name": "Call Da Vinci",
                            "barrier": 7,
                            "is_scratched": True,
                            "jockey": "Unknown",
                            "trainer_name": "Richard Laming",
                            "silk_url_64x64": "https://cdn.prod.pricekinetics.com/silks/call-da-vinci_64x64.png",
                            "silk_colours": "LIME GREEN, BLACK LOGO",
                            "odds": {"fixed_win": 5.5, "fixed_place": 2.2},
                            "flucs": [8.5, 5.5],
                            "deduction": {"win": 0.15, "place": 0.13},
                            "scratch_time": 1798144616,
                        },
                        {
                            "runner_number": 6,
                            "name": "Ramp It Up",
                            "barrier": 15,
                            "is_scratched": True,
                            "jockey": "Unknown",
                            "trainer_name": "Barry Lockwood",
                            "silk_url_64x64": "https://cdn.prod.pricekinetics.com/silks/ramp-it-up_64x64.png",
                            "odds": {"fixed_win": 0, "fixed_place": 0},
                            "flucs": [],
                            "deduction": {"win": 0.0, "place": 0.0},
                            "scr_time": "2026-12-22T01:48:56Z",
                        },
                        {
                            "runner_number": 15,
                            "name": "Zia Maria",
                            "barrier": 9,
                            "is_scratched": True,
                            "jockey": "Jade Hampson",
                            "trainer_name": "Barry Lockwood",
                            "silk_url_64x64": "https://cdn.prod.pricekinetics.com/silks/zia-maria_64x64.png",
                            "odds": {"fixed_win": 46.0, "fixed_place": 8.5},
                            "flucs": [67.0, 46.0],
                            "deduction": {"win": 0.0, "place": 0.0},
                            "scr_time": "2026-12-25T21:13:49Z",
                        },
                        {
                            "runner_number": 18,
                            "name": "Legacy Unknown Ded",
                            "barrier": 2,
                            "is_scratched": True,
                            "odds": {"fixed_win": 0},
                        },
                    ],
                    "results": [],
                    "dividends": [],
                }
            }

    ev = LadbrokesSource(_StubLbHttp()).fetch_race_event("test-rid", use_cache=False)
    assert ev["scratched_numbers"] == [3, 6, 15, 18]
    by_rn = {x["runner_number"]: x for x in ev["scratched_runners"]}
    assert by_rn[3]["deduction_status"] == "applied"
    assert by_rn[3]["win_deduction_cents"] == 15 and by_rn[3]["place_deduction_cents"] == 13
    assert by_rn[3]["jockey"] == "" and by_rn[3]["trainer"] == "Richard Laming"
    assert by_rn[3]["silk_url"].endswith("call-da-vinci_64x64.png")
    assert by_rn[3]["silk_colours"] == "LIME GREEN, BLACK LOGO"
    assert by_rn[3]["scratch_time_utc"].startswith("2026-")
    assert by_rn[6]["deduction_status"] == "pre_market"
    assert by_rn[6]["scratch_time_utc"] == "2026-12-22T01:48:56+00:00"
    assert by_rn[15]["deduction_status"] == "none"
    assert by_rn[15]["jockey"] == "Jade Hampson"
    assert by_rn[18]["deduction_status"] == "unknown"


def test_apply_reassess_flipped_winner_safety_and_immutable_backup(tmp_path):
    import pytest
    from pipeline.scripts.apply_reassess_916 import _build_reassessed_settlement, _write_immutable_backup
    from pipeline.scripts.backfill_price_flucs import _has_backward_fluc_tail

    # 1. Backward price_flucs tail detection
    assert _has_backward_fluc_tail({"runner_number": 5, "price_flucs": [12.0, 11.0, 20.0, 19.0, 12.0]}, {"5": 19.0}) is True
    assert _has_backward_fluc_tail({"runner_number": 5, "price_flucs": [12.0, 11.0, 20.0, 19.0]}, {"5": 19.0}) is False

    # 2. Flipped winner settles strictly on Fixed SP for the NEW runner, NEVER reuses old runner's best_tote_win or BSP,
    #    and preserves frozen shadow_v1_0 untouched.
    race = {
        "race_id": "r-flip-1",
        "date": "2026-12-10",
        "status": "Final",
        "results": [
            {"position": 1, "runner_number": 2, "name": "New Winner"},
            {"position": 2, "runner_number": 1, "name": "Old Pick"},
        ],
        "dividends": {"best_tote_win": {"1": 9.90}},  # Stale/other runner div must NEVER leak onto #2!
        "final_sp_by_runner": {"1": 2.40, "2": 4.20},
        "betfair_bsp_by_runner": {"1": 2.60, "2": 4.85},
    }
    frozen_shadow = {
        "model_version": "v1.0",
        "top_runner_number": 1,
        "top_runner_name": "Old Pick",
        "win_all": {"runner_number": 1, "won": False, "profit": -10.0, "betfair_bsp": 2.60},
    }
    orig_settlement = {
        "settlement_id": "r-flip-1",
        "model_version": "v1.1",
        "win_all": {
            "runner_number": 1,
            "runner_name": "Old Pick",
            "won": False,
            "settled_odds": 2.40,
            "betfair_bsp": 2.60,
            "profit": -10.0,
        },
        "shadow_v1_0": frozen_shadow,
    }
    v12_scored = [
        {"runner_number": 2, "name": "New Winner", "live_win": 3.90, "opening_win": 4.50, "rated_price": 3.40, "audit_23pt": []},
        {"runner_number": 1, "name": "Old Pick", "live_win": 2.50, "opening_win": 2.50, "rated_price": 3.10, "audit_23pt": []},
    ]
    v12_priced = {
        "win_selection": {
            "runner_number": 2,
            "name": "New Winner",
            "live_price": 3.90,
            "opening_price": 4.50,
            "rated_price": 3.40,
            "is_value_overlay": True,
            "unit_stake": 10.0,
            "skipped": False,
            "market_fluc": {"direction": "Firmer", "fluc_pct": 15.4},
        },
        "exotics": {},
    }
    patch, diag = _build_reassessed_settlement(
        race=race,
        orig_settlement=orig_settlement,
        v12_priced=v12_priced,
        v12_scored=v12_scored,
        scratched_set=set(),
        pass_mode="B",
        reassessed_at="2026-12-27T00:00:00+00:00",
    )
    assert diag["flipped"] is True
    assert diag["flipped_winner"] is True
    assert diag["flipped_winner_zero_payout"] is False
    wa = patch["win_all"]
    assert wa["runner_number"] == 2
    assert wa["won"] is True
    assert wa["settled_odds"] == 4.20
    assert wa["settlement_price_source"] == "fixed_sp_reassessed"
    assert wa["return"] == 42.0
    assert wa["profit"] == 32.0
    assert wa["betfair_bsp"] == 4.85
    assert wa["bsp_profit"] == 38.5
    assert wa["one_pool_win_div"] is None  # Never reused #1's 9.90!
    assert patch["shadow_v1_0"] == frozen_shadow
    assert patch["original_model_version"] == "v1.1"
    assert patch["reassessed_from_version"] == "v1.1"
    assert patch["original_win_selection"]["runner_number"] == 1

    # 3. Immutable backup writes once and refuses overwrite
    bpath = tmp_path / "immutable_backup.json"
    written = _write_immutable_backup(str(bpath), [race], [orig_settlement], {"pass": "B"})
    assert written == str(bpath)
    with pytest.raises(FileExistsError):
        _write_immutable_backup(str(bpath), [race], [orig_settlement], {"pass": "B"})


def test_ladbrokes_preview_comment_does_not_chop_mid_sentence_rival_mentions():
    from pipeline.src.sources.ladbrokes import extract_runner_preview_comments

    comment = (
        "BEAU'S A LAD (3) brings the strongest recent local result, having beaten "
        "WRITTEN WORDS here by just over a length after leading into the straight. "
        "WRITTEN WORDS (4) maps softly from barrier 2 and gets weight relief to turn the tables."
    )
    runners = [
        {"runner_number": 3, "name": "Beau's A Lad"},
        {"runner_number": 4, "name": "Written Words"},
    ]
    extracted = extract_runner_preview_comments(comment, runners)
    assert "having beaten WRITTEN WORDS here by just over a length" in extracted[3]
    assert not extracted[3].rstrip().endswith("having beaten")
    assert extracted[4].startswith("WRITTEN WORDS (4) maps softly")
    assert not extracted[4].startswith("WRITTEN WORDS here by just over")


def test_gemini_meeting_prompt_includes_honest_form_consistency_rule():
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer

    analyzer = GeminiBatchAnalyzer(api_key="test-dummy")
    prompt = analyzer._build_meeting_prompt(
        meeting_name="Geraldton",
        weather={"track_condition": "Good 4", "wind_speed_kph": 12},
        meeting_bias={"summary": "Fair"},
        races=[
            {
                "race_id": "test-r1",
                "race_number": 1,
                "name": "Maiden",
                "distance": 1200,
                "track_condition": "Good 4",
                "rail_position": "True",
                "scored_runners": [
                    {
                        "runner_number": 1,
                        "name": "Auburn",
                        "last_twenty_starts": "60354",
                        "barrier": 2,
                        "jockey": "J. Doe",
                        "trainer": "T. Smith",
                        "weight_carried": 58.0,
                        "audit_23pt": [],
                    }
                ],
            }
        ],
    )
    assert "HONEST FORM CONSISTENCY RULE" in prompt
    assert "consistent" in prompt.lower()
    assert "STRICT RSS TRIAL FRESHNESS GUARD" in prompt


def test_batch_b_pipeline_upgrades_person_names_snippet_trim_rss_trial_guard_settlement_and_renorm():
    from pipeline.src.sources.ladbrokes import extract_runner_preview_comments, normalize_person_name
    from pipeline.src.engine.scorer_23pt import AU_TRACK_CODE_NAMES, rescore_runners_with_weights, load_factor_weights_v1
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.engine.settlement import settle_race
    from pipeline.src.jobs.post_race_settle import renormalize_late_scratched_probabilities

    # 1. Person-name casing normalization
    assert normalize_person_name("Shaun O'donnell") == "Shaun O'Donnell"
    assert normalize_person_name("Jye Mcneil") == "Jye McNeil"
    assert normalize_person_name("Kerrin Mcevoy") == "Kerrin McEvoy"
    assert normalize_person_name("Cian Macredmond") == "Cian MacRedmond"
    assert normalize_person_name("MacArthur") == "MacArthur"

    # 2. Verified track codes present; ambiguous codes omitted
    assert AU_TRACK_CODE_NAMES["ILGR"] == "Kembla Grange"
    assert AU_TRACK_CODE_NAMES["BLLA"] == "Benalla"
    assert AU_TRACK_CODE_NAMES["M V"] == "Moonee Valley"
    assert AU_TRACK_CODE_NAMES["MNEW"] == "Mingenew"
    for omitted in ("BALL", "FAIR", "LDOR", "LTDB"):
        assert omitted not in AU_TRACK_CODE_NAMES

    # 3. ladbrokes.py clean sentence-boundary trim (no mid-word cut or dangling "as has" / "finish fourth to")
    long_comment = (
        "DEMONIC (2) showed sharp early speed in his first jumpout and ran on strongly over 800m. "
        "He followed up with another encouraging second at Pakenham after sitting wide without cover throughout. "
        "His stable has been striking well with two-year-olds all spring and the inside draw suits him neatly. "
        "He's had three trials in total, as has"
    )
    extracted = extract_runner_preview_comments(long_comment, [{"runner_number": 2, "name": "Demonic"}])
    assert not extracted[2].endswith("as has")
    assert extracted[2].endswith(".")

    # 4. Gemini RSS trial freshness guard rejects stale >60d October trial & pre-last-run trial
    assert GeminiBatchAnalyzer._is_rss_trial_fresh_and_post_run(
        "Won a 800m trial at LFRD in October.", "2026-12-27", None
    ) is False
    assert GeminiBatchAnalyzer._is_rss_trial_fresh_and_post_run(
        "2nd in trial on 2026-12-01", "2026-12-27", "2026-12-10"
    ) is False
    assert GeminiBatchAnalyzer._is_rss_trial_fresh_and_post_run(
        "Won a 950m trial at Lark Hill on 2026-12-15", "2026-12-27", "2026-11-20"
    ) is True

    # 5. rescore_runners_with_weights works with locked_audit_23pt-only runners (no duplicate audit_23pt)
    v1_w = load_factor_weights_v1()
    locked_only_runners = [
        {
            "runner_number": 1,
            "name": "Locked Runner",
            "composite_score": 60.0,
            "locked_audit_23pt": [
                {"key": "market_fluc", "score": 8.0, "weight": 9.17, "weighted_points": 7.336, "has_data": True}
            ],
        }
    ]
    rescored = rescore_runners_with_weights(locked_only_runners, v1_w)
    assert rescored[0]["composite_score"] > 0

    # 6. Settlement persists state, final_track_condition, and bsp_profit_net (5% AU comm) alongside gross bsp_profit
    race_doc = {
        "race_id": "test-b-r1",
        "date": "2026-12-27",
        "meeting_slug": "geraldton",
        "meeting_name": "Geraldton",
        "state": "WA",
        "tier": "Country Feature",
        "race_number": 1,
        "name": "Maiden",
        "model_version": "v1.2",
        "track_condition": "Heavy8",
        "final_track_condition": "Soft7",
        "track_condition_band": "Heavy",
        "distance": 1200,
        "distance_band": "Sprint",
        "scored_runners": [
            {
                "runner_number": 1,
                "name": "Alpha",
                "live_win": 3.0,
                "opening_win": 3.2,
                "rated_price": 2.8,
                "composite_score": 62.0,
                "probabilities": {"win": 0.35},
                "locked_audit_23pt": [{"key": "market_fluc", "score": 6.5, "has_data": True, "populated": True}],
            },
            {
                "runner_number": 2,
                "name": "Beta",
                "live_win": 4.0,
                "opening_win": 4.0,
                "rated_price": 4.2,
                "composite_score": 54.0,
                "probabilities": {"win": 0.25},
                "locked_audit_23pt": [{"key": "market_fluc", "score": 5.0, "has_data": True, "populated": True}],
            },
        ],
        "win_selection": {
            "runner_number": 1,
            "name": "Alpha",
            "live_price": 3.0,
            "rated_price": 2.8,
            "unit_stake": 10.0,
            "is_value_overlay": False,
            "skipped": False,
            "market_fluc": {"direction": "Steady", "fluc_pct": 2.0},
        },
        "exotics": {},
        "srm_combos": [],
    }
    settled = settle_race(
        race_doc,
        results=[{"runner_number": 1, "position": 1}, {"runner_number": 2, "position": 2}],
        dividends={"win": 3.0},
        bsp_lookup={"alpha": {"win_bsp": 3.25}},
        scratched_numbers=set(),
        compute_shadow_v1=False,
    )
    assert settled["state"] == "WA"
    assert settled["track_condition"] == "Heavy8"
    assert settled["final_track_condition"] == "Soft7"
    assert settled["win_all"]["bsp_profit"] == 22.5
    assert settled["win_all"]["bsp_commission_rate"] == 0.08  # WA 2026 Betfair AU MBR = 8%
    assert settled["win_all"]["bsp_profit_net"] == 20.7  # (3.25 - 1) * 10 * 0.92
    assert settled["top_runner_factor_populated"]["market_fluc"] is True

    # 7. Late scratching probability renormalization zeros scratched mass and sums active runners to 1.0
    sr_late = [
        {"runner_number": 1, "name": "A", "is_scratched": False, "probabilities": {"win": 0.50}},
        {"runner_number": 2, "name": "B", "is_scratched": False, "probabilities": {"win": 0.30}},
        {"runner_number": 3, "name": "LateScr", "is_scratched": False, "probabilities": {"win": 0.20}},
    ]
    renorm, changed = renormalize_late_scratched_probabilities(sr_late, {3})
    assert changed is True
    assert renorm[2]["is_scratched"] is True
    assert renorm[2]["probabilities"]["win"] == 0.0
    assert abs(renorm[0]["probabilities"]["win"] + renorm[1]["probabilities"]["win"] - 1.0) < 0.001


def test_part_b_full_form_and_additive_backfill():
    """Verify Part B forward-only parsers (colour, speedmap, RA form_stats/remain) & additive backfill guard."""
    from pipeline.src.sources.ladbrokes import normalize_horse_colour, normalize_speedmap
    from pipeline.src.sources.racing_australia import parse_ra_form_html, parse_ra_form_stats
    from pipeline.scripts.backfill_full_form import apply_additive_runner_patch, sanitize_enriched_recent_history

    # 1. Coat colour normalization
    assert normalize_horse_colour("B") == "Bay"
    assert normalize_horse_colour("BR") == "Brown"
    assert normalize_horse_colour("CH") == "Chestnut"
    assert normalize_horse_colour("GR") == "Grey"
    assert normalize_horse_colour("BLK") == "Black"
    assert normalize_horse_colour("B/BR") == "Bay/Brown"
    assert normalize_horse_colour("BR/BLK") == "Brown/Black"
    assert normalize_horse_colour("RO") == "Roan"
    assert normalize_horse_colour("") == ""
    assert normalize_horse_colour(None) == ""
    assert normalize_horse_colour("PALOMINO") == "Palomino"

    # 2. Speedmap guard: empty {} and "invalid settling lengths" -> ("", None, 0)
    assert normalize_speedmap({}) == ("", None, 0)
    assert normalize_speedmap(None) == ("", None, 0)
    assert normalize_speedmap({"settling_lengths": 1, "label": "invalid settling lengths"}) == ("", None, 0)
    assert normalize_speedmap({"settling_lengths": 2, "label": "Backmarker"}) == ("Backmarker", 2.0, 0)
    assert normalize_speedmap({"settling_lengths": 7, "label": "Pace", "position": 2}) == ("Pace", 7.0, 2)

    # 3. RA Form.aspx form_stats + ra_horsecode + extended <td class="remain"> parsing
    sample_html = """
    <span class="raceNum">Race 1</span>
    <table class="horse-form-table">
      <span class="horse-number">2</span>
      <span class="horse-name"><a href="../InteractiveForm/HorseFullForm.aspx?horsecode=Mzc5OTAw">FINE SIERRA</a></span>
      <div>
        <b>Record:</b> 7: 0-1-3
        <b>Track:</b> 0:0-0-0 <b>Dist:</b> 4:0-1-1 <b>Track/Dist:</b> 0:0-0-0
        <b>Firm:</b> 0:0-0-0 <b>Good:</b> 4:0-0-2 <b>Soft:</b> 2:0-1-1 <b>Heavy:</b> 0:0-0-0 <b>Synthetic:</b> 1:0-0-0
        <b>1st Up:</b> 2:0-0-1 <b>2nd Up:</b> 2:0-0-1
      </div>
      <table class="horse-last-start">
        <tr class="OddRow">
          <td class="Pos">3 of 11</td>
          <td class="remain">SANH 02Sep26 1300m Good4 3YF MDN-SW $55,000 ($4,950) L Nolen 57kg Barrier 6 1st Keepsake 57kg, 2nd Silver Halo 56.5kg 1:17.84 (600m 35.12), 1.4L, 8th@800m, 7th@400m $9/$8.50</td>
        </tr>
        <tr class="EvenRow">
          <td class="Pos">10 of 12</td>
          <td class="remain">CAUL 01Aug26 1200m Soft5 3YF BM70 $150,000 ($3,000) L Cartwright(a3/51.5kg) 54.5kg Barrier 11 1st Velvet Crown 58kg, 2nd Starlight 56.5kg 1:11.09 (600m 34.80), 6.2L, 11th@800m, 10th@400m $19/$21</td>
        </tr>
        <tr class="OddRow">
          <td class="Pos">1 of 9</td>
          <td class="remain">YVL 29Dec26 1200m Good4 MDN $32,000 ($17,600) L Cartwright 57kg Barrier 4 2nd Oman 57kg 1:10.10, 0.5L $12</td>
        </tr>
        <tr class="EvenRow">
          <td class="Pos">5 of 10</td>
          <td class="remain">BDGO 10Mar26 1100m Good3 MDN, 3.2L</td>
        </tr>
      </table>
    </table>
    """
    parsed = parse_ra_form_html(sample_html, race_date_str="2026-12-29")
    rec = parsed["by_race_and_name"][(1, "finesierra")]
    assert rec["ra_horsecode"] == "Mzc5OTAw"
    fs = rec["form_stats"]
    assert fs["career"] == "7:0-1-3"
    assert fs["track"] == "0:0-0-0"
    assert fs["distance"] == "4:0-1-1"
    assert fs["track_distance"] == "0:0-0-0"
    assert fs["firm"] == "0:0-0-0"
    assert fs["good"] == "4:0-0-2"
    assert fs["soft"] == "2:0-1-1"
    assert fs["heavy"] == "0:0-0-0"
    assert fs["synthetic"] == "1:0-0-0"
    assert fs["first_up"] == "2:0-0-1"
    assert fs["second_up"] == "2:0-0-1"
    # Absent in HTML -> never fabricated!
    assert "third_up" not in fs and "fourth_up" not in fs

    # Zero-lookahead drops 29Dec26 same-day row -> 3 pre-race rows remain
    rh = rec["recent_history"]
    assert len(rh) == 3
    assert all(row["date"] < "2026-12-29" for row in rh)

    r0 = rh[0]
    assert r0["track"] == "SANH" and r0["finish_pos"] == 3 and r0["field_size"] == 11
    assert r0["jockey"] == "L Nolen"
    assert r0["prize_money"] == 55000
    assert r0["winner_name"] == "Keepsake" and r0["winner_weight_kg"] == 57.0
    assert r0["second_place_name"] == "Silver Halo" and r0["second_weight_kg"] == 56.5
    assert r0["race_time"] == "1:17.84" and r0["last_600m"] == "35.12"
    assert r0["pos_800m"] == 8 and r0["pos_400m"] == 7
    assert r0["starting_price"] == 8.5

    r1 = rh[1]
    assert r1["jockey"] == "L Cartwright"
    assert r1["claim_kg"] == 3.0
    assert r1["prize_money"] == 150000
    assert r1["pos_800m"] == 11 and r1["pos_400m"] == 10

    # Minimal row missing optional fields -> cleanly omitted (no crash, no bogus nulls)
    r2 = rh[2]
    assert r2["track"] == "BDGO" and r2["margin_l"] == 3.2
    assert "jockey" not in r2 and "winner_name" not in r2 and "race_time" not in r2 and "last_600m" not in r2

    # 3b. Track/Dist alone must NEVER pollute track or distance
    only_td = parse_ra_form_stats("<b>Track/Dist:</b> 3:1-1-0 <b>3rd Up:</b> 1:0-1-0")
    assert only_td == {"track_distance": "3:1-1-0", "third_up": "1:0-1-0"}

    # 4. Additive backfill patch preserves all scoring/pricing/audit fields untouched & enforces zero-lookahead
    orig = {
        "runner_number": 2,
        "name": "Fine Sierra",
        "composite_score": 56.42,
        "rated_price": 10.4,
        "probabilities": {"win": 0.096, "top2": 0.21, "top3": 0.34, "top4": 0.45, "top10": 1.0},
        "locked_audit_23pt": [{"key": "market_fluc", "score": 4.8}],
        "price_flucs": [9.0, 9.5, 12.0],
    }
    raw_rh_with_future = list(rh) + [{"type": "race", "date": "2026-12-29", "track": "YVL", "finish_pos": 1}]
    patched, changed = apply_additive_runner_patch(
        orig,
        race_date="2026-12-29",
        colour="B",
        form_stats=fs,
        ra_horsecode="Mzc5OTAw",
        recent_history=raw_rh_with_future,
    )
    assert changed is True
    assert patched["colour"] == "Bay"
    assert patched["form_stats"] == fs
    assert patched["ra_horsecode"] == "Mzc5OTAw"
    assert len(patched["recent_history"]) == 3
    assert all(x["date"] < "2026-12-29" for x in patched["recent_history"])
    # Existing fields 100% untouched!
    assert patched["composite_score"] == orig["composite_score"]
    assert patched["rated_price"] == orig["rated_price"]
    assert patched["probabilities"] == orig["probabilities"]
    assert patched["locked_audit_23pt"] == orig["locked_audit_23pt"]
    assert patched["price_flucs"] == orig["price_flucs"]
    # Sanitizer directly rejects future dates
    assert sanitize_enriched_recent_history([{"type": "race", "date": "2026-12-30", "track": "FLEM"}], "2026-12-29") == []


def test_batch1_2026_betfair_mbr_commission_rates():
    """Verify published 2026 Betfair Australia thoroughbred MBRs (NSW/ACT=10%, other AU=8%, NZ/Intl=6%)."""
    from pipeline.src.engine.settlement import compute_bsp_profit_net, get_betfair_commission_rate

    assert get_betfair_commission_rate("NSW") == 0.10
    assert get_betfair_commission_rate("ACT") == 0.10
    for st in ("VIC", "QLD", "SA", "WA", "TAS", "NT"):
        assert get_betfair_commission_rate(st) == 0.08
    assert get_betfair_commission_rate("NZ") == 0.06

    # Winning bet at $4.00 ($10 stake -> $30 gross profit)
    net_nsw, r_nsw = compute_bsp_profit_net(4.0, won=True, state="NSW", stake=10.0)
    assert r_nsw == 0.10 and net_nsw == 27.0  # 30 * 0.90
    net_act, r_act = compute_bsp_profit_net(4.0, won=True, state="ACT", stake=10.0)
    assert r_act == 0.10 and net_act == 27.0
    net_vic, r_vic = compute_bsp_profit_net(4.0, won=True, state="VIC", stake=10.0)
    assert r_vic == 0.08 and net_vic == 27.6  # 30 * 0.92
    net_nz, r_nz = compute_bsp_profit_net(4.0, won=True, state="NZ", stake=10.0)
    assert r_nz == 0.06 and net_nz == 28.2  # 30 * 0.94

    # Losing bet remains -stake regardless of state
    loss_nsw, _ = compute_bsp_profit_net(4.0, won=False, state="NSW", stake=10.0)
    assert loss_nsw == -10.0
    void_nsw, _ = compute_bsp_profit_net(4.0, won=False, state="NSW", stake=10.0, is_void=True)
    assert void_nsw == 0.0


def test_batch1_jockey_course_record_and_trainer_form_honesty():
    """Verify #15 never injects trainer combo or L50 fallback and #16 honestly labels jockey-trainer combo."""
    track_meta = {"name": "Gosford", "home_straight_m": 262, "turning": "Clockwise", "tier": "Provincial", "aliases": ["Gosford"]}
    weather = {"source": "Open-Meteo", "headwind_kmh": 0.0, "wind_speed_kmh": 8.0, "rain_expected_mm": 0.0, "effect": "Calm"}
    race = _sample_race(field_size=6)
    race["meeting_name"] = "Gosford"
    race["tier"] = "Provincial"

    # Runner 1: Rachel King with L50 + home-course trainer combo, NO course bucket -> #15 MUST be neutral 5.0!
    race["runners"][0]["jockey"] = "Rachel King"
    race["runners"][0]["trainer"] = "Local Trainer"
    race["runners"][0]["trainer_location"] = "Gosford"
    race["runners"][0]["jockey_stats"] = {
        "last_50_starts": {"number_of_starts": 50, "number_of_wins": 2, "number_of_seconds": 6, "number_of_thirds": 8},
        "trainer": {"number_of_starts": 40, "number_of_wins": 8, "number_of_seconds": 5, "number_of_thirds": 4},
    }

    scored = score_race_23pt(race, track_meta, weather)
    r1 = next(r for r in scored if r["runner_number"] == 1)
    aud = {a["key"]: a for a in r1["audit_23pt"]}

    # #15 MUST NOT fabricate "<5 course starts" or "Home-course stable combo"
    assert aud["jockey_course_record"]["score"] == NEUTRAL_SCORE
    assert aud["jockey_course_record"]["has_data"] is False
    assert aud["jockey_course_record"]["populated"] is False
    assert aud["jockey_course_record"]["reason"] == "Course-specific jockey sample unavailable."
    assert "<5" not in aud["jockey_course_record"]["reason"]
    assert "Home-course" not in aud["jockey_course_record"]["reason"]

    # #16 honestly states jockey-trainer combo
    assert "Jockey-trainer combo" in aud["trainer_form"]["reason"]
    assert "8 wins, 9 placings from 40 rides" in aud["trainer_form"]["reason"]


def test_batch1_media_grounding_anti_contamination_guards():
    """Verify #23/#24 guards block Gosford R8 Rachel King bleed, Ascot R9 Winterbottom mismatch, short-name bleed, and clones."""
    gosford_r8 = {
        "race_id": "gosford-r8",
        "meeting_name": "Gosford",
        "race_number": 8,
        "name": "Billi The Salon Hcp (Bm64)",
        "scored_runners": [
            {"runner_number": 1, "name": "Hy", "jockey": "Deon Le Roux", "trainer": "Jim & Greg Lee"},
            {"runner_number": 12, "name": "Too Delicious", "jockey": "Rachel King", "trainer": "Gai Waterhouse"},
        ],
    }
    hy = gosford_r8["scored_runners"][0]
    too_del = gosford_r8["scored_runners"][1]

    # 1) Conflicting jockey: Rachel King rides #12 Too Delicious, NOT #1 Hy -> MUST REJECT!
    assert GeminiBatchAnalyzer.check_conflicting_jockey_in_note(
        "Rachel King is confident in her chances.", hy, gosford_r8
    ) == "Rachel King"
    assert GeminiBatchAnalyzer._is_grounded_in_media_context(
        "Gosford Race 8 preview: Hy and Too Delicious both line up with Rachel King confident.",
        hy,
        gosford_r8,
        "Rachel King is confident in her chances.",
    ) is False

    # Genuine mention of Too Delicious ridden by Rachel King PASSES
    assert GeminiBatchAnalyzer._is_grounded_in_media_context(
        "Gosford Race 8 preview: Rachel King says Too Delicious is flying after her trial.",
        too_del,
        gosford_r8,
        "Rachel King says Too Delicious is flying after her trial.",
    ) is True

    # 2) Short horse name 'Hy' must NOT match 'hybrid' or 'rhythm' or venue-only text!
    assert GeminiBatchAnalyzer.is_horse_explicitly_named("A hybrid rhythm play at Gosford Race 8.", "Hy") is False
    assert GeminiBatchAnalyzer.is_horse_explicitly_named("In Race 8 at Gosford, Hy maps to lead.", "Hy") is True

    # 3) Wrong feature-race bleed: Winterbottom Stakes on Ascot R9 handicap -> MUST REJECT!
    ascot_r9 = {
        "race_id": "ascot-r9",
        "meeting_name": "Ascot",
        "race_number": 9,
        "name": "Tabtouch Handicap (Bm66+)",
        "scored_runners": [{"runner_number": 15, "name": "Afireofgidgeecoals", "jockey": "Holly Nottle", "trainer": "T1"}],
    }
    assert GeminiBatchAnalyzer.check_wrong_race_feature_in_note(
        "Highlighted as a potential danger in the Winterbottom Stakes if he bounces back.",
        ascot_r9,
    ) == "winterbottom stakes"
    assert GeminiBatchAnalyzer._is_grounded_in_media_context(
        "Afireofgidgeecoals is in the Winterbottom Stakes discussion.",
        ascot_r9["scored_runners"][0],
        ascot_r9,
        "Highlighted as a potential danger in the Winterbottom Stakes.",
    ) is False

    # 4) Generic panelist clone templates -> MUST REJECT!
    assert GeminiBatchAnalyzer.is_generic_panelist_clone(
        "YouTube (Racing.com): The panelist noted the horse's potential and believes it is one to watch."
    ) is True
    assert GeminiBatchAnalyzer.is_generic_panelist_clone(
        "YouTube (Racing.com): The panelist indicated the horse lacks the competitive edge needed for this race."
    ) is True


def test_batch1_ra_recent_history_jockey_and_claim_parser():
    """Verify broadened RA Form.aspx parser captures bare `(a)` apprentices, `(cd XXkg)` claims, `(Jnr)`, and 3Y/2Y/F&M classes."""
    from pipeline.src.sources.racing_australia import _extract_ra_row_details

    samples = [
        (
            "GEEL 31Jul26 1700m Soft7 MDN-SW $32,000 ($640) Ms Holly Durnan (a) 59.5kg (cd 56.5kg) Barrier 11 1st Frank Whisper 57kg 1:45.10 (600m 35.40) $12",
            "Holly Durnan",
            3.0,
        ),
        (
            "FLEM 18Jul26 1700m Soft6 3Y HCP $150,000 ($3,000) Jackson Radley (a) 54kg (cd 52kg) Barrier 8 Rtg 61 1st Kaleo 54kg 1:44.02 $18",
            "Jackson Radley",
            2.0,
        ),
        (
            "GEEL 03Dec26 1321m Good3 BM62 $35,000 Jabez Johnstone (a) 59.5kg (cd 58kg) Barrier 12 1st Le Beau Gosse 59.5kg $9",
            "Jabez Johnstone",
            1.5,
        ),
        (
            "WERR 14May26 1100m Good4 3Y MDN-SW $42,500 ($10,050) Luke Cartwright (a) 58kg Barrier 4 1st Rival 58kg $4.50",
            "Luke Cartwright",
            None,
        ),
        (
            "Y VL 18Dec26 1500m Good4 F&M MDN-SW $32,000 ($640) Ryan Houston (a) 58kg Barrier 2 1st Winner 58kg $6",
            "Ryan Houston",
            None,
        ),
        (
            "ECHA 03Nov26 1600m Soft6 BM56 HWGT $22,000 ($12,100) Darryl Horner (Jnr) 69.5kg Barrier 5 2nd Earthly Crown 70.5kg 1:41.45 $3.20",
            "Darryl Horner",
            None,
        ),
        (
            "RAND 10Oct26 1200m Good4 BM78 $160,000 Zac Lloyd (a1.5/54.5kg) 56kg Barrier 3 1st Horse 57kg $5.50",
            "Zac Lloyd",
            1.5,
        ),
    ]
    for rem_txt, exp_jockey, exp_claim in samples:
        det = _extract_ra_row_details(rem_txt, is_trial=False)
        assert det.get("jockey") == exp_jockey, f"Expected {exp_jockey}, got {det.get('jockey')} for {rem_txt}"
        assert det.get("claim_kg") == exp_claim, f"Expected claim {exp_claim}, got {det.get('claim_kg')} for {rem_txt}"


def test_batch1_reevaluate_all_models_dry_run_invariants(tmp_path):
    """Verify reevaluate_all_models cleans #15/#16/#23, strips duplicate audit_23pt, fixes prob drift, and re-settles BOTH v1.2 & v1.0 with 2026 MBRs."""
    import json
    from pipeline.scripts.reevaluate_all_models import run_reevaluate_all_models

    base_audit = [
        {"key": "jockey_course_record", "score": 7.5, "weight": 2.5, "has_data": True, "populated": True, "reason": "Home-course Gosford stable combo: 5W/20 (25% raw → 17.8% Bayes SR, k=25)."},
        {"key": "trainer_form", "score": 6.5, "weight": 4.5, "has_data": True, "populated": True, "reason": "Stable Jim & Greg Lee: 3W/17 (18% raw → 14.3% Bayes SR with jockey)."},
        {"key": "youtube_transcripts", "score": 8.2, "weight": 2.5, "has_data": True, "populated": True, "reason": "Rachel King is confident in her chances."},
        {"key": "market_fluc", "score": 6.8, "weight": 8.0, "has_data": True, "populated": True, "reason": "Firmer (+10%): $3.00 -> $2.70."},
    ]
    base_audit_r2 = [
        {"key": "jockey_course_record", "score": 5.36, "weight": 2.5, "has_data": True, "populated": True, "reason": "Rachel King (<5 course starts at Gosford → Provincial-tier L50 fallback: 2W-14P from 50 rides)."},
        {"key": "trainer_form", "score": 6.0, "weight": 4.5, "has_data": True, "populated": True, "reason": "Stable: Gai Waterhouse (standard provincial/metro baseline)."},
        {"key": "youtube_transcripts", "score": 7.5, "weight": 2.5, "has_data": True, "populated": True, "reason": "Rachel King says Too Delicious is flying after her trial."},
        {"key": "market_fluc", "score": 5.0, "weight": 8.0, "has_data": True, "populated": True, "reason": "Steady."},
    ]
    snap = {
        "meetings": [{"_doc_id": "2026-12-29_gosford", "date": "2026-12-29", "meeting_slug": "gosford", "state": "NSW", "status": "settled"}],
        "races": [
            {
                "_doc_id": "gosford-r8",
                "race_id": "gosford-r8",
                "date": "2026-12-29",
                "meeting_slug": "gosford",
                "meeting_name": "Gosford",
                "state": "NSW",
                "tier": "Provincial",
                "race_number": 8,
                "name": "Billi The Salon Hcp (Bm64)",
                "status": "settled",
                "settled": True,
                "pre_jump_locked": True,
                "model_version": "v1.2",
                "original_model_version": "v1.2",
                "scratched_numbers": [3],
                "results": [{"runner_number": 1, "position": 1}, {"runner_number": 12, "position": 2}],
                "dividends": {"best_tote_win": {"1": 2.0}},
                "final_sp_by_runner": {"1": 1.95, "12": 4.2},
                "betfair_bsp_by_runner": {"1": 2.1, "12": 4.5},
                "scored_runners": [
                    {
                        "runner_number": 1,
                        "name": "Hy",
                        "barrier": 6,
                        "jockey": "Deon Le Roux",
                        "trainer": "Jim & Greg Lee",
                        "jockey_stats": {"trainer": {"number_of_starts": 17, "number_of_wins": 3, "number_of_seconds": 2, "number_of_thirds": 1}},
                        "opening_win": 2.8,
                        "live_win": 2.25,
                        "market_fluc": {"direction": "Firmer", "fluc_pct": 13.0},
                        "composite_score": 65.0,
                        "probabilities": {"win": 0.45},
                        "audit_23pt": base_audit,
                        "locked_audit_23pt": base_audit,
                    },
                    {
                        "runner_number": 12,
                        "name": "Too Delicious",
                        "barrier": 3,
                        "jockey": "Rachel King",
                        "trainer": "Gai Waterhouse",
                        "jockey_stats": {},
                        "opening_win": 4.5,
                        "live_win": 4.2,
                        "market_fluc": {"direction": "Steady", "fluc_pct": 0.0},
                        "composite_score": 58.0,
                        "probabilities": {"win": 0.25},
                        "audit_23pt": base_audit_r2,
                        "locked_audit_23pt": base_audit_r2,
                    },
                    {
                        "runner_number": 3,
                        "name": "Late Scratch",
                        "barrier": 1,
                        "jockey": "J3",
                        "trainer": "T3",
                        "is_scratched": True,
                        "opening_win": 3.5,
                        "live_win": 3.5,
                        "market_fluc": {"direction": "Steady", "fluc_pct": 0.0},
                        "composite_score": 60.0,
                        "probabilities": {"win": 0.30},
                        "audit_23pt": [
                            {"key": "jockey_course_record", "score": 5.36, "weight": 2.5, "has_data": True, "populated": True, "reason": "J3 (<5 course starts at Gosford → Provincial-tier L50 fallback)."},
                            {"key": "youtube_transcripts", "score": 5.0, "weight": 2.5, "has_data": False, "populated": False, "reason": "No data available"},
                        ],
                        "locked_audit_23pt": [
                            {"key": "jockey_course_record", "score": 5.36, "weight": 2.5, "has_data": True, "populated": True, "reason": "J3 (<5 course starts at Gosford → Provincial-tier L50 fallback)."},
                            {"key": "youtube_transcripts", "score": 5.0, "weight": 2.5, "has_data": False, "populated": False, "reason": "No data available"},
                        ],
                    },
                ],
                "win_selection": {"runner_number": 1, "name": "Hy", "live_price": 2.25, "rated_price": 2.65, "unit_stake": 10.0},
            }
        ],
        "settlements": [
            {
                "_doc_id": "gosford-r8",
                "settlement_id": "gosford-r8",
                "kind": "race",
                "date": "2026-12-29",
                "meeting_slug": "gosford",
                "meeting_name": "Gosford",
                "race_number": 8,
                "model_version": "v1.2",
                "original_model_version": "v1.2",
                "win_all": {"runner_number": 1, "runner_name": "Hy", "stake": 10.0, "won": True, "return": 20.0, "profit": 10.0, "betfair_bsp": 2.1, "bsp_profit": 11.0},
                "shadow_v1_0": {
                    "model_version": "v1.0",
                    "win_all": {"runner_number": 1, "runner_name": "Hy", "stake": 10.0, "won": True, "return": 20.0, "profit": 10.0, "betfair_bsp": 2.1, "bsp_profit": 11.0},
                },
            }
        ],
    }
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps(snap), encoding="utf-8")

    res = run_reevaluate_all_models(start="2026-12-29", end="2026-12-29", apply_mode=False, snapshot_json=str(snap_path))
    assert res["mode"] == "DRY_RUN"
    assert res["patches_written"] == 0
    cs = res["cleaning_stats"]
    assert cs["yt_scrubbed"] == 1  # Hy's Rachel King bleed scrubbed; Too Delicious preserved!
    assert cs["jcr_neutralized"] == 3  # All 3 broken #15 entries neutralized
    assert cs["trainer_form_relabeled"] >= 1
    assert cs["duplicate_audit_23pt_stripped"] == 3
    assert cs["prob_drift_races_before"] == 1 and cs["prob_drift_races_after"] == 0
    assert cs["scratched_nonzero_prob_before"] == 1 and cs["scratched_nonzero_prob_after"] == 0
    assert cs["settlement_state_populated"] == 1
    assert cs["settlement_bsp_net_populated"] == 1
    assert res["zero_payout_winners_after"] == 0
    # Verify NSW 10% MBR applied on $2.10 BSP win: ($2.10 - 1.0) * $10 * 0.90 = $9.90 net!
    assert res["metrics_before_after"]["v12_live_after"]["bsp_net_pl"] == 9.9
    assert res["metrics_before_after"]["v10_live_after"]["bsp_net_pl"] == 9.9

    # Post-lock late scratching of #1 fav MUST stay VOID/SCR (NEVER retroactively promote #2 to staked Top Pick!)
    snap_late = json.loads(json.dumps(snap))
    snap_late["races"][0]["scratched_numbers"] = [1]
    snap_late["races"][0]["scored_runners"][0]["is_scratched"] = True
    snap_late["races"][0]["scored_runners"][2]["is_scratched"] = False
    snap_late["settlements"][0]["win_all"] = {
        "runner_number": 1, "runner_name": "Hy", "stake": 0.0, "won": False, "void": True, "scratched": True, "return": 0.0, "profit": 0.0
    }
    snap_late["settlements"][0]["shadow_v1_0"]["win_all"] = dict(snap_late["settlements"][0]["win_all"])
    snap_late_path = tmp_path / "snap_late.json"
    snap_late_path.write_text(json.dumps(snap_late), encoding="utf-8")
    res_late = run_reevaluate_all_models(start="2026-12-29", end="2026-12-29", apply_mode=False, snapshot_json=str(snap_late_path))
    assert res_late["metrics_before_after"]["v12_live_after"]["bets"] == 0  # Stays VOID/SCR!
    assert res_late["metrics_before_after"]["v10_live_after"]["bets"] == 0  # Stays VOID/SCR!
    assert res_late["cleaning_stats"]["prob_drift_races_after"] == 0  # Display probs still renorm to 1.0!
    assert res_late["cleaning_stats"]["scratched_nonzero_prob_after"] == 0


def test_batch2_post_pricing_preview_validator_and_singular_grammar():
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.engine.scorer_23pt import score_race_23pt

    top4 = [
        {"runner_number": 3, "name": "Hay Street"},
        {"runner_number": 7, "name": "Silver Crest"},
        {"runner_number": 1, "name": "Coastal Jet"},
        {"runner_number": 9, "name": "Iron Vale"},
    ]

    # Exact 1->2->3->4 order, cliché-free factual prose, zero duplicates, zero non-Top-4 -> VALID
    valid_txt = (
        "#3 Hay Street looks ready to fire after a smart trial win over the track. "
        "#7 Silver Crest maps neatly off an inside draw with a proven record at this trip. "
        "#1 Coastal Jet arrives third-up ready to peak, while #9 Iron Vale can figure in the exotics."
    )
    assert GeminiBatchAnalyzer.validate_race_preview_against_top4(valid_txt, top4) is True

    # Out of order (#7 before #3) -> REJECT
    assert (
        GeminiBatchAnalyzer.validate_race_preview_against_top4(
            "#7 Silver Crest leads early ahead of #3 Hay Street, #1 Coastal Jet, and #9 Iron Vale.",
            top4,
        )
        is False
    )
    # Non-Top-4 horse (#12) -> REJECT
    assert (
        GeminiBatchAnalyzer.validate_race_preview_against_top4(
            "#3 Hay Street beats #7 Silver Crest, #1 Coastal Jet, #9 Iron Vale and #12 Roughie.",
            top4,
        )
        is False
    )
    # Duplicate Top 4 mention (#3 twice) -> REJECT
    assert (
        GeminiBatchAnalyzer.validate_race_preview_against_top4(
            "#3 Hay Street leads; #3 Hay Street holds off #7 Silver Crest, #1 Coastal Jet and #9 Iron Vale.",
            top4,
        )
        is False
    )
    # Non-#1 framed as "one to beat" -> REJECT
    assert (
        GeminiBatchAnalyzer.validate_race_preview_against_top4(
            "#3 Hay Street maps well. #7 Silver Crest is the one to beat. #1 Coastal Jet and #9 Iron Vale next.",
            top4,
        )
        is False
    )

    # Singular grammar in scorer_23pt (1 recent start, never "1 recent starts" / "1 structured starts")
    race = {
        "race_id": "test-sing-r1",
        "date": "2026-12-30",
        "distance": 1200,
        "track_condition": "Good4",
        "runners": [
            {
                "runner_number": 1,
                "name": "One Starter",
                "barrier": 3,
                "jockey": "J. McDonald",
                "trainer": "C. Waller",
                "weight_allocated": 57.0,
                "weight_carried": 57.0,
                "opening_win": 3.5,
                "live_win": 3.5,
                "last_twenty_starts": "2",
                "past_performances": [
                    {
                        "date": "2026-12-16",
                        "track": "RAND",
                        "distance_m": 1200,
                        "track_condition": "Good4",
                        "finish_pos": 2,
                        "field_size": 10,
                        "margin_l": 0.5,
                        "is_trial": False,
                    }
                ],
            }
        ],
    }
    scored = score_race_23pt(race, track_meta={}, weather={}, meeting_bias={})
    assert len(scored[0]["audit_23pt"]) == 25
    for item in scored[0]["audit_23pt"]:
        reason = item.get("reason") or ""
        assert "1 recent starts" not in reason
        assert "1 structured starts" not in reason
        assert "1 career starts" not in reason
        assert "Structured form (" not in reason


def test_batch4_gdrive_backup_bundle_retention_and_restore_dry_run(tmp_path):
    from datetime import datetime, timezone
    import pytest
    from pipeline.scripts.backup_firestore_gdrive import (
        build_local_backup_bundle,
        compute_incremental_dates,
        is_first_sunday_sydney,
        plan_retention_deletions,
    )
    from pipeline.scripts.restore_firestore_backup import plan_restore_from_backup

    # 1. Sydney incremental window & 1st-Sunday detection
    fixed_now = datetime(2026, 12, 30, 5, 0, 0, tzinfo=timezone.utc)  # 4:00 PM AEDT 2026-12-30
    assert compute_incremental_dates(fixed_now, window_days=3) == ["2026-12-28", "2026-12-29", "2026-12-30"]
    # 2026-12-06 is Sunday Dec 6 (1st Sunday); 2026-12-13 is 2nd Sunday
    assert is_first_sunday_sydney(datetime(2026, 12, 6, 3, 0, 0, tzinfo=timezone.utc)) is True
    assert is_first_sunday_sydney(datetime(2026, 12, 13, 3, 0, 0, tzinfo=timezone.utc)) is False

    sample_cols = {
        "meetings": [
            {"_doc_id": "2026-12-20_randwick", "date": "2026-12-20", "name": "Randwick"},
            {"_doc_id": "2026-12-30_bendigo", "date": "2026-12-30", "name": "Bendigo"},
        ],
        "races": [
            {"_doc_id": "2026-12-20_randwick_r1", "date": "2026-12-20", "race_number": 1},
            {"_doc_id": "2026-12-29_gosford_r8", "date": "2026-12-29", "race_number": 8},
            {"_doc_id": "2026-12-30_bendigo_r1", "date": "2026-12-30", "race_number": 1},
        ],
        "settlements": [
            {"_doc_id": "2026-12-20_randwick_r1", "date": "2026-12-20", "kind": "race"},
            {"_doc_id": "2026-12-29_gosford_r8", "date": "2026-12-29", "kind": "race"},
        ],
        "pre_race_intel": [
            {"_doc_id": "2026-12-29_gosford", "date": "2026-12-29", "items": []},
        ],
        "youtube_config": [
            {"_doc_id": "channels", "enabled": True},
        ],
    }

    # 2. Deterministic gzip -9 output across two identical incremental runs (3d window drops 2026-12-20)
    b1 = build_local_backup_bundle(
        tmp_path / "run1",
        mode="incremental",
        tier="daily",
        window_days=3,
        now_utc=fixed_now,
        collections_override=sample_cols,
    )
    b2 = build_local_backup_bundle(
        tmp_path / "run2",
        mode="incremental",
        tier="daily",
        window_days=3,
        now_utc=fixed_now,
        collections_override=sample_cols,
    )
    assert b1["manifest"]["archive_sha256"] == b2["manifest"]["archive_sha256"]
    assert b1["manifest"]["doc_counts"] == {
        "meetings": 1,
        "races": 2,
        "settlements": 1,
        "pre_race_intel": 1,
        "youtube_config": 1,
    }

    # 3. Full mode captures all docs + restore_firestore_backup.py --dry-run verifies SHA-256 & filters cleanly
    bfull = build_local_backup_bundle(
        tmp_path / "full",
        mode="full",
        tier="weekly",
        now_utc=fixed_now,
        collections_override=sample_cols,
    )
    assert bfull["manifest"]["total_docs"] == 9
    plan_all = plan_restore_from_backup(str(bfull["archive_path"]))
    assert plan_all["mode"] == "dry_run"
    assert plan_all["sha256_verified"] is True
    assert plan_all["selected_docs"] == 9
    assert plan_all["batches_committed"] == 0

    plan_filtered = plan_restore_from_backup(
        str(bfull["archive_path"]),
        collections=["races", "settlements"],
        exact_date="2026-12-29",
    )
    assert plan_filtered["selected_docs"] == 2
    assert plan_filtered["selected_counts"] == {"races": 1, "settlements": 1}

    # Tampered SHA-256 must fail fast
    bfull["sha_path"].write_text("0" * 64 + "  tampered.json.gz\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 verification FAILED"):
        plan_restore_from_backup(str(bfull["archive_path"]))

    # 4. Retention pruning keeps newest N sets and deletes older sets (all 3 files per set)
    fake_files = []
    for day in range(1, 18):  # 17 daily sets -> keep 14, delete oldest 3 (9 files)
        stem = f"formline_firestore_daily_202612{day:02d}_020000"
        for ext in (".json.gz", ".json.gz.sha256", ".manifest.json"):
            fake_files.append({"id": f"id_{stem}{ext}", "name": f"{stem}{ext}"})
    ret = plan_retention_deletions(fake_files, keep_count=14)
    assert ret["total_sets"] == 17
    assert len(ret["kept_stems"]) == 14
    assert len(ret["deleted_stems"]) == 3
    assert len(ret["delete_files"]) == 9
    assert ret["deleted_stems"] == [
        "formline_firestore_daily_20261203_020000",
        "formline_firestore_daily_20261202_020000",
        "formline_firestore_daily_20261201_020000",
    ]


def test_part1_deduction_fluc_cap151_clean_vet_and_pronouns():
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, normalize_runner_gender_pronouns
    from pipeline.src.engine.scorer_23pt import (
        compute_market_fluc,
        compute_race_market_deduction_context,
        score_race_23pt,
    )

    # 1. Bendigo R4 #7 Precious Delight (47c official deductions -> adj $18.49 -> +146.5% real move)
    r4_active = [
        {"opening_win": 3.9, "live_win": 1.9, "is_scratched": False},
        {"opening_win": 12.0, "live_win": 5.0, "is_scratched": False},
        {"opening_win": 34.0, "live_win": 7.5, "is_scratched": False},
        {"opening_win": 31.0, "live_win": 8.0, "is_scratched": False},
        {"opening_win": 46.0, "live_win": 13.0, "is_scratched": False},
    ]
    r4_scrs = [
        {"win_deduction_cents": 5, "scratch_time_utc": "2026-12-29T20:14:41+00:00"},
        {"win_deduction_cents": 32, "scratch_time_utc": "2026-12-29T20:29:43+00:00"},
        {"win_deduction_cents": 3, "scratch_time_utc": "2026-12-29T20:29:50+00:00"},
        {"win_deduction_cents": 7, "scratch_time_utc": "2026-12-28T20:30:54+00:00"},
    ]
    ctx4 = compute_race_market_deduction_context(r4_active, r4_scrs)
    assert ctx4["total_win_deduction"] == 47
    assert ctx4["effective_deduction_cents"] == 47
    assert ctx4["deduction_already_in_open"] is False
    fluc_pd = compute_market_fluc(
        34.0,
        7.5,
        deduction_ratio=ctx4["book_ratio"],
        total_win_deduction_cents=ctx4["total_win_deduction"],
        effective_deduction_cents=ctx4["effective_deduction_cents"],
        deduction_already_in_open=ctx4["deduction_already_in_open"],
    )
    assert fluc_pd["opening_win_raw"] == 34.0
    assert fluc_pd["opening_win_adj"] == 18.49
    assert fluc_pd["real_move_pct"] == 146.5
    assert fluc_pd["direction"] == "Firmer"

    # 2. Bendigo R1 #1 Bon's Bounty ($151 -> $151 price-capped roughie stays neutral 0% / 5.0!)
    fluc_bb = compute_market_fluc(151.0, 151.0, deduction_ratio=1.18, total_win_deduction_cents=13)
    assert fluc_bb["is_price_capped"] is True
    assert fluc_bb["real_move_pct"] == 0.0
    assert fluc_bb["direction"] == "Steady"

    # 3. Newcastle R4 anti-double-deduction guard (already re-framed open: sum(1/open) >= 1.12, ratio < 1.10)
    nc_active = [
        {"opening_win": 3.2, "live_win": 3.0},
        {"opening_win": 2.7, "live_win": 2.9},
        {"opening_win": 4.0, "live_win": 4.2},
        {"opening_win": 9.5, "live_win": 8.5},
        {"opening_win": 15.0, "live_win": 14.0},
        {"opening_win": 10.0, "live_win": 11.0},
    ]
    ctx_nc = compute_race_market_deduction_context(nc_active, [{"win_deduction_cents": 43}])
    assert ctx_nc["deduction_already_in_open"] is True
    assert ctx_nc["effective_deduction_cents"] == 0

    # 4. Clean post-race vet exam ("revealed no abnormalities") -> 5.5 cleared, NOT 3.5 penalty!
    #    AND Gemini "No data available" override MUST NOT overwrite deterministic score/reason!
    race = {
        "race_id": "vet-test-r8",
        "date": "2026-12-29",
        "distance": 1200,
        "track_condition": "Good4",
        "runners": [
            {
                "runner_number": 12,
                "name": "Too Delicious",
                "sex": "F",
                "barrier": 2,
                "jockey": "J. Collett",
                "trainer": "B. Widdup",
                "weight_allocated": 55.0,
                "weight_carried": 55.0,
                "opening_win": 151.0,
                "live_win": 151.0,
                "stewards_notes": ["A post-race vet exam revealed no abnormalities."],
                "vet_notes": [],
                "vet_clean_notes": ["A post-race vet exam revealed no abnormalities."],
            }
        ],
    }
    scored = score_race_23pt(race, track_meta={}, weather={}, meeting_bias={})
    aud_map = {a["key"]: a for a in scored[0]["audit_23pt"]}
    assert aud_map["injury_history"]["score"] == 5.5
    assert "Vet check cleared" in aud_map["injury_history"]["reason"]
    assert aud_map["market_fluc"]["score"] == 5.0
    assert "Price-capped roughie" in aud_map["market_fluc"]["reason"]

    # Gemini returning "No data available" + 5.0 MUST NOT blend/overwrite injury_history!
    analyzer = GeminiBatchAnalyzer(api_key="dummy")
    race_for_ai = {**race, "scored_runners": scored}
    analyzer._apply_validated_overrides(
        race_for_ai,
        {
            "runners": [
                {
                    "runner_number": 12,
                    "summary_note": "Lightly raced gelding in a Mdn.",
                    "factor_overrides": {
                        "injury_history": {"score": 5.0, "reason": "No data available"},
                    },
                }
            ]
        },
        youtube_transcript="",
    )
    ih_after = next(a for a in race_for_ai["scored_runners"][0]["audit_23pt"] if a["key"] == "injury_history")
    assert ih_after["score"] == 5.5
    assert "Vet check cleared" in ih_after["reason"]
    assert race_for_ai["scored_runners"][0]["ai_note"] == "Lightly raced filly in a maiden."

    # 5. Gender/pronoun parity + female-jockey preservation
    assert normalize_runner_gender_pronouns("Debutante whose jump-out form is near enough.", "G") == "Debutant whose jump-out form reads well enough."
    assert normalize_runner_gender_pronouns("Rdr reported her mnt travelled well.", "G") == "Rdr reported her mnt travelled well."
    assert normalize_runner_gender_pronouns("He is a smart gelding.", "M") == "She is a smart mare."

    # 6. Unified AU Tattersalls Profit-Only Additive parity on legacy empirical fallback races
    #    (Cranbourne R1 #7/#10 at book_ratio=3.2482 -> 69c; Bendigo R3 #1 at book_ratio=2.4067 -> 58c)
    cr7 = compute_market_fluc(14.0, 8.5, deduction_ratio=3.2482)
    assert cr7["effective_deduction_cents"] == 69
    assert cr7["opening_win_adj"] == 5.03
    assert cr7["real_move_pct"] == -40.8
    assert cr7["direction"] == "Drifter"

    cr10 = compute_market_fluc(8.5, 3.5, deduction_ratio=3.2482)
    assert cr10["effective_deduction_cents"] == 69
    assert cr10["opening_win_adj"] == 3.33
    assert cr10["real_move_pct"] == -4.9
    assert cr10["direction"] == "Steady"

    bd3 = compute_market_fluc(5.5, 3.4, deduction_ratio=2.4067)
    assert bd3["effective_deduction_cents"] == 58
    assert bd3["opening_win_adj"] == 2.89
    assert bd3["real_move_pct"] == -15.0
    assert bd3["direction"] == "Drifter"


def test_backfill_full_form_skip_existing_and_incremental_checkpoints(monkeypatch):
    from pipeline.scripts import backfill_full_form as bff

    fake_races = [
        # Already enriched meeting -> must be skipped by --skip-existing without calling RA
        {
            "race_id": "r-done-1",
            "date": "2026-12-20",
            "state": "VIC",
            "meeting_slug": "flemington",
            "meeting_name": "Flemington",
            "race_number": 1,
            "status": "Final",
            "scored_runners": [
                {
                    "runner_number": 1,
                    "name": "Alpha",
                    "colour": "b",
                    "ra_horsecode": "111",
                    "form_stats": {"career": "5:2-1-0"},
                    "recent_history": [{"type": "race", "date": "2026-12-01", "track": "FLEM", "class_code": "BM70", "class_raw": "BM70"}],
                }
            ],
        },
        # Unenriched meeting 1
        {
            "race_id": "r-new-1",
            "date": "2026-12-21",
            "state": "VIC",
            "meeting_slug": "bendigo",
            "meeting_name": "Bendigo",
            "race_number": 1,
            "status": "Final",
            "scored_runners": [{"runner_number": 1, "name": "Beta", "colour": "ch"}],
        },
        # Unenriched meeting 2
        {
            "race_id": "r-new-2",
            "date": "2026-12-22",
            "state": "NSW",
            "meeting_slug": "gosford",
            "meeting_name": "Gosford",
            "race_number": 1,
            "status": "Final",
            "scored_runners": [{"runner_number": 2, "name": "Gamma", "colour": "br"}],
        },
    ]

    ra_calls = []
    commit_calls = []

    class DummyRA:
        def __init__(self, _http):
            pass

        def fetch_meeting_form(self, d, state, m_name, aliases=None):
            ra_calls.append((d, m_name))
            hname = "beta" if m_name == "Bendigo" else "gamma"
            return {
                "http_ok": True,
                "key": f"{d}_{m_name}",
                "runner_count": 1,
                "by_race_and_name": {
                    (1, hname): {
                        "ra_horsecode": "999",
                        "form_stats": {"career": "3:1-0-0"},
                        "recent_history": [{"type": "race", "date": "2026-12-10", "track": "BDGO"}],
                    }
                },
                "by_name": {},
            }

    monkeypatch.setattr(bff, "load_collections", lambda **kwargs: ([], fake_races, [], object()))
    monkeypatch.setattr(bff, "RacingAustraliaFormSource", DummyRA)
    monkeypatch.setattr(
        bff,
        "commit_patches",
        lambda store, patches: (commit_calls.append(len(patches)) or len(patches)),
    )

    res = bff.run_backfill_full_form(
        start="2026-12-20",
        end="2026-12-22",
        apply_mode=True,
        skip_ladbrokes=True,
        skip_existing=True,
        checkpoint_every=1,
    )
    assert res["meetings_skipped_existing"] == 1
    assert ra_calls == [("2026-12-21", "Bendigo"), ("2026-12-22", "Gosford")]
    assert commit_calls == [1, 1]
    assert res["checkpoint_flushes"] == 2
    assert res["races_written"] == 2


def test_gemini_http_timeout_afc_disabled_and_deterministic_fallback(monkeypatch):
    import httpx
    from google import genai
    from google.genai import types
    from pipeline.src.engine.gemini_batch import (
        FALLBACK_MODEL,
        GEMINI_REQUEST_TIMEOUT_MS,
        PRIMARY_MODEL,
        GeminiBatchAnalyzer,
    )

    analyzer = GeminiBatchAnalyzer(api_key="dummy-key")
    # 1. Verify real google-genai client gets millisecond HttpOptions timeout + attempts=1
    real_client = analyzer._create_client(genai, types)
    opts = real_client._api_client._http_options
    assert opts.timeout == GEMINI_REQUEST_TIMEOUT_MS == 75_000
    assert opts.retry_options is not None
    assert opts.retry_options.attempts == 1

    # 2. Simulate primary model timing out twice -> clean failover to FALLBACK_MODEL with AFC disabled
    monkeypatch.setattr(analyzer, "_wait_for_spacing", lambda: None)
    monkeypatch.setattr("pipeline.src.engine.gemini_batch.time.sleep", lambda _s: None)

    seen_calls = []

    class _FakeResp:
        def __init__(self, text):
            self.text = text

    class _FailoverModels:
        def generate_content(self, model, contents, config):
            seen_calls.append((model, config))
            if model == PRIMARY_MODEL:
                raise httpx.ReadTimeout("simulated stalled socket")
            return _FakeResp('{"previews": [{"race_id": "r1", "race_preview": "#1 Alpha sets the standard ahead of #2 Beta in this sprint."}]}')

    class _FailoverClient:
        models = _FailoverModels()

    parsed = analyzer._call_gemini_with_retry(_FailoverClient(), types, "test prompt")
    assert parsed is not None
    assert parsed["_model"] == FALLBACK_MODEL
    # Primary tried at most 2 times before failing over cleanly (not 3x or hanging)
    assert [m for m, _ in seen_calls] == [PRIMARY_MODEL, PRIMARY_MODEL, FALLBACK_MODEL]
    for _m, cfg in seen_calls:
        assert cfg.automatic_function_calling is not None
        assert cfg.automatic_function_calling.disable is True
        assert cfg.http_options is not None
        assert cfg.http_options.timeout == 75_000
        assert cfg.http_options.retry_options.attempts == 1

    # 3. Simulate BOTH models timing out -> generate_post_pricing_previews falls back cleanly to deterministic copy (race_preview=None)
    class _AlwaysTimeoutModels:
        def generate_content(self, model, contents, config):
            raise TimeoutError("simulated dual-model socket stall")

    class _AlwaysTimeoutClient:
        models = _AlwaysTimeoutModels()

    monkeypatch.setattr(analyzer, "_create_client", lambda *a, **kw: _AlwaysTimeoutClient())
    race_stub = {
        "race_id": "flem-r1",
        "race_number": 1,
        "name": "Flemington Sprint",
        "distance": 1200,
        "track_condition": "Good 4",
        "rail_position": "True",
        "scored_runners": [
            {
                "runner_number": 1,
                "name": "Alpha",
                "barrier": 2,
                "jockey": "J. McDonald",
                "trainer": "C. Waller",
                "weight_carried": 57.0,
                "is_scratched": False,
                "composite_score": 68.0,
            },
            {
                "runner_number": 2,
                "name": "Beta",
                "barrier": 5,
                "jockey": "C. Williams",
                "trainer": "B. Hayes",
                "weight_carried": 56.5,
                "is_scratched": False,
                "composite_score": 61.0,
            },
        ],
    }
    prev_meta = analyzer.generate_post_pricing_previews("Flemington", [race_stub])
    assert prev_meta["used_gemini"] is False
    assert prev_meta["previews_valid"] == 0
    assert race_stub.get("race_preview") is None

    # 4. analyze_meeting_batch preserves deterministic scores cleanly when Gemini times out
    batch_meta = analyzer.analyze_meeting_batch("Flemington", {}, {}, [race_stub])
    assert batch_meta["used_gemini"] is False
    assert batch_meta["races_updated"] == 0
    assert race_stub["scored_runners"][0]["composite_score"] == 68.0


def test_batch_a_preview_rejection_logging_cliche_ban_and_ladbrokes_blog_gate(caplog, monkeypatch):
    import logging
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.http_client import PoliteHttpClient
    from pipeline.src.sources.nsw_freefields import NswFreeFieldsSource

    top4 = [
        {"runner_number": 5, "name": "Alpha", "is_scratched": False, "composite_score": 70.0},
        {"runner_number": 2, "name": "Beta", "is_scratched": False, "composite_score": 65.0},
        {"runner_number": 8, "name": "Gamma", "is_scratched": False, "composite_score": 60.0},
        {"runner_number": 1, "name": "Delta", "is_scratched": False, "composite_score": 55.0},
    ]

    # Banned clichés must produce structured rejection reasons
    cliche_text = "#5 Alpha sets the standard off a sharp trial. #2 Beta is the main danger, #8 Gamma is next best and #1 Delta rounds out the quartet."
    reasons = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(cliche_text, top4)
    assert any(r.startswith("banned_cliche:sets the standard") for r in reasons)
    assert any(r.startswith("banned_cliche:main danger") for r in reasons)
    assert any(r.startswith("banned_cliche:next best") for r in reasons)
    assert any(r.startswith("banned_cliche:rounds out") for r in reasons)
    assert GeminiBatchAnalyzer.validate_race_preview_against_top4(cliche_text, top4) is False

    # Clean cliché-free factual preview passes, and cross-meeting duplicate opener is rejected
    clean1 = "#5 Alpha arrives off a sharp 1200m win at Flemington and maps right on speed. #2 Beta drops 2kg with a claim, #8 Gamma handles Soft ground cleanly, and #1 Delta brings strong track splits."
    used_openers = set()
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(clean1, top4, used_meeting_openers=used_openers) == []
    # Simulate generate_post_pricing_previews logging warning on rejected preview and tracking used_openers across chunks
    analyzer = GeminiBatchAnalyzer(api_key="dummy-key")
    monkeypatch.setattr(analyzer, "_create_client", lambda *a, **kw: object())
    monkeypatch.setattr(
        analyzer,
        "_call_gemini_with_retry",
        lambda client, types, prompt: {
            "previews": [
                {"race_id": "r1", "race_preview": clean1},
                {"race_id": "r2", "race_preview": cliche_text},
            ]
        },
    )
    races = [
        {"race_id": "r1", "race_number": 1, "name": "R1", "distance": 1200, "track_condition": "Good4", "scored_runners": top4},
        {"race_id": "r2", "race_number": 2, "name": "R2", "distance": 1400, "track_condition": "Good4", "scored_runners": top4},
    ]
    with caplog.at_level(logging.WARNING):
        meta = analyzer.generate_post_pricing_previews("Flemington", races)
    assert meta["previews_valid"] == 1
    assert meta["previews_rejected"] == 1
    assert meta["rejection_reasons"].get("banned_cliche", 0) >= 1
    assert races[0]["race_preview"] == clean1
    assert races[1]["race_preview"] is None
    assert any("Rejected Gemini race_preview [Flemington R2]" in rec.message for rec in caplog.records)

    # Batch A.2: Ladbrokes blog scraping skipped by default when ENABLE_LADBROKES_BLOG_SCRAPE is unset
    monkeypatch.delenv("ENABLE_LADBROKES_BLOG_SCRAPE", raising=False)
    called_http = []
    http = PoliteHttpClient(min_delay_seconds=0.0)
    monkeypatch.setattr(http, "get_text", lambda *a, **kw: called_http.append(a) or "")
    nsw = NswFreeFieldsSource(http)
    assert nsw.fetch_ladbrokes_daily_blog_html("2026-12-31") == ""
    assert called_http == []


def test_batch_b_structured_ra_class_age_sex_qualifiers_and_trl_trials():
    from datetime import date
    from pipeline.src.sources.racing_australia import _parse_ra_start_row, parse_ra_class_fields, parse_ra_form_html

    # 1. All 9 required class / age / sex / qualifier cases
    c1 = parse_ra_class_fields("QTIS 3YO HCP")
    assert c1["class_code"] == "HCP" and c1["age_restriction"] == "3YO" and "QTIS" in c1["qualifiers"] and c1["class_label"] == "3YO HCP"

    c2 = parse_ra_class_fields("3Y HCP")
    assert c2["class_code"] == "HCP" and c2["age_restriction"] == "3YO" and c2["class_label"] == "3YO HCP"

    c3 = parse_ra_class_fields("BM55")
    assert c3["class_code"] == "BM55" and c3["age_restriction"] == "" and c3["class_label"] == "BM55"

    # 0 - 55 MUST normalize to 0-55 and NEVER collapse into BM55!
    c4 = parse_ra_class_fields("0 - 55")
    assert c4["class_code"] == "0-55" and c4["class_label"] == "0-55" and "BM" not in c4["class_code"]

    c5 = parse_ra_class_fields("Rusty Spanner Sprint")
    assert c5["class_code"] == "" and c5["class_label"] == ""

    c6 = parse_ra_class_fields("SUPER MDN")
    assert c6["class_code"] == "SUPER MDN" and c6["class_label"] == "SUPER MDN"

    # Hidden bug fix: F&M / C&G MUST NOT swallow BM64 / CL1!
    c7 = parse_ra_class_fields("F&M BM64")
    assert c7["class_code"] == "BM64" and c7["sex_restriction"] == "F&M" and c7["class_label"] == "F&M BM64"

    c8 = parse_ra_class_fields("C&G CL1")
    assert c8["class_code"] == "CL1" and c8["sex_restriction"] == "C&G" and c8["class_label"] == "C&G CL1"

    c9 = parse_ra_class_fields("MID BM64")
    assert c9["class_code"] == "BM64" and "MID" in c9["qualifiers"] and c9["class_label"] == "MID BM64"

    c10 = parse_ra_class_fields("3Y-Qlty")
    assert c10["class_code"] == "QLTY" and c10["age_restriction"] == "3YO" and c10["class_label"] == "3YO QLTY"

    # 2. Row-level extraction on real RA HTML rows (including 3UP-TRL -> trial & Rusty Spanner Sprint -> missing_class_label_count)
    cutoff = date(2026, 12, 31)
    is_tr, _, rh_efm = _parse_ra_start_row("2 of 10", "E FM 06May26 1800m Soft5 QTIS 3YO HCP $40,000 J. Orman 57kg Barrier 4 1st Rival 58kg 1:51.20, 0.5L $4.20", cutoff)
    assert is_tr is False
    assert rh_efm["class_code"] == "HCP" and rh_efm["age_restriction"] == "3YO" and rh_efm["class_label"] == "3YO HCP"

    is_tr_trl, _, rh_trl = _parse_ra_start_row("2 of 8", "CAUH 01Oct26 1000m Good4 3UP-TRL $000 Jye McNeil 0kg Barrier 0 1st Dihheri 0kg, 2nd Vim Vitae 0kg 1:00.45, 2.62L", cutoff)
    assert is_tr_trl is True and rh_trl["type"] == "trial"

    sample_html = """
    <span class="raceNum">Race 1</span>
    <table class="horse-form-table">
      <span class="horse-number">1</span><span class="horse-name">Test Runner</span>
      <a href="HorseFullForm.aspx?horsecode=H123">Form</a>
      <b>Record:</b> 5: 2-1-0
      <table class="horse-last-start">
        <tr class="OddRow"><td class="Pos">1 of 10</td><td class="remain">MWBK 27Nov26 1000m Good4 Rusty Spanner Sprint $29,000 A. Morgan 58kg Barrier 2 2nd RunnerB 56kg 0:56.80, 0.6L $3.20</td></tr>
        <tr class="EvenRow"><td class="Pos">3 of 12</td><td class="remain">TWBA 12Dec26 1300m Good4 0 - 55 $22,500 B. Loy 57.5kg Barrier 5 1st WinnerA 58kg 1:19.10, 1.2L $5.50</td></tr>
      </table>
    </table>
    """
    parsed = parse_ra_form_html(sample_html, "2026-12-31")
    assert parsed["missing_class_label_count"] == 1
    assert parsed["missing_class_label_samples"][0]["class_raw"] == "Rusty Spanner Sprint"
    rh_rows = parsed["by_name"]["testrunner"]["recent_history"]
    mwbk_row = next(x for x in rh_rows if x["track"] == "MWBK")
    twba_row = next(x for x in rh_rows if x["track"] == "TWBA")
    assert mwbk_row["class_raw"] == "Rusty Spanner Sprint"
    assert "class_code" not in mwbk_row
    assert twba_row["class_code"] == "0-55" and twba_row["class_label"] == "0-55"


def test_class_drop_indicator_suppressed_on_heavy_defeat():
    from pipeline.src.engine.gemini_batch import (
        GeminiBatchAnalyzer,
        _build_runner_preview_fact_card,
        _filter_runner_form_indicators,
        _is_heavy_last_start_defeat,
    )

    heavy_margin_runner = {
        "runner_number": 1,
        "name": "Beaten Far",
        "barrier": 3,
        "jockey": "J. Doe",
        "trainer": "T. Smith",
        "weight_carried": 57.0,
        "form_indicators": [{"name": "Class Drop"}, {"name": "Track Winner"}],
        "recent_history": [
            {"type": "race", "date": "2026-12-20", "track": "FLEM", "finish_pos": 5, "field_size": 12, "margin_l": 7.4}
        ],
    }
    bottom_half_runner = {
        "runner_number": 2,
        "name": "Bottom Half",
        "barrier": 5,
        "jockey": "A. Rider",
        "trainer": "B. Yard",
        "weight_carried": 56.0,
        "form_indicators": [{"name": "Class Drop"}, {"name": "Distance Winner"}],
        "recent_history": [
            {"type": "race", "date": "2026-12-20", "track": "CAUL", "finish_pos": 7, "field_size": 10, "margin_l": 4.2}
        ],
    }
    close_runner = {
        "runner_number": 3,
        "name": "Close Drop",
        "barrier": 1,
        "jockey": "C. Rider",
        "trainer": "D. Yard",
        "weight_carried": 58.0,
        "form_indicators": [{"name": "Class Drop"}, {"name": "Track Winner"}],
        "recent_history": [
            {"type": "race", "date": "2026-12-20", "track": "RAND", "finish_pos": 3, "field_size": 10, "margin_l": 1.1}
        ],
    }

    assert _is_heavy_last_start_defeat(heavy_margin_runner) is True
    assert _is_heavy_last_start_defeat(bottom_half_runner) is True
    assert _is_heavy_last_start_defeat(close_runner) is False

    assert _filter_runner_form_indicators(heavy_margin_runner) == ["Track Winner"]
    assert _filter_runner_form_indicators(bottom_half_runner) == ["Distance Winner"]
    assert _filter_runner_form_indicators(close_runner) == ["Class Drop", "Track Winner"]

    # Post-pricing preview fact card suppresses Class Drop for heavy/bottom-half defeats
    c1 = _build_runner_preview_fact_card(heavy_margin_runner, 1)
    c2 = _build_runner_preview_fact_card(bottom_half_runner, 2)
    c3 = _build_runner_preview_fact_card(close_runner, 3)
    assert c1["do_not_praise_class_drop"] is True and c1.get("form_indicators") == ["Track Winner"]
    assert c2["do_not_praise_class_drop"] is True and c2.get("form_indicators") == ["Distance Winner"]
    assert c3["do_not_praise_class_drop"] is False and c3.get("form_indicators") == ["Class Drop", "Track Winner"]

    # _build_meeting_prompt suppresses Class Drop on heavy/bottom-half defeats while retaining it on close runs
    analyzer = GeminiBatchAnalyzer(api_key="")
    prompt = analyzer._build_meeting_prompt(
        meeting_name="Flemington",
        weather={},
        meeting_bias={},
        races=[
            {
                "race_id": "flem-r1",
                "race_number": 1,
                "name": "R1",
                "distance": 1400,
                "track_condition": "Good4",
                "rail_position": "True",
                "scored_runners": [heavy_margin_runner, bottom_half_runner, close_runner],
            }
        ],
    )
    assert '"name": "Beaten Far"' in prompt
    assert '"form_indicators": ["Track Winner"]' in prompt
    assert '"form_indicators": ["Distance Winner"]' in prompt
    assert '"form_indicators": ["Class Drop", "Track Winner"]' in prompt


def test_ra_class_tokens_super_3y_mdn_wa_bleed_and_preview_key_guard(monkeypatch):
    from datetime import date
    from pipeline.src.sources.racing_australia import _parse_ra_start_row, parse_ra_class_fields
    from pipeline.scripts.refresh_race_previews import run_refresh_race_previews

    # 1. SUPER 3Y MDN regression (#3 Visionary, CANT 2026-12-11)
    s1 = parse_ra_class_fields("SUPER 3Y MDN")
    assert s1["class_code"] == "SUPER MDN" and s1["age_restriction"] == "3YO" and s1["class_label"] == "3YO SUPER MDN"
    s2 = parse_ra_class_fields("SUPER 3Y MDN-SW")
    assert s2["class_code"] == "SUPER MDN" and s2["age_restriction"] == "3YO" and s2["class_label"] == "3YO SUPER MDN"

    # 2. Condition-bleed stripping + NT/country/picnic/WA variants
    b1 = parse_ra_class_fields("Good BMNT 74")
    assert b1["class_raw_clean"] == "BMNT 74" and b1["class_code"] == "BM74" and "NT" in b1["qualifiers"]
    b2 = parse_ra_class_fields("Good BMNT 73")
    assert b2["class_raw_clean"] == "BMNT 73" and b2["class_code"] == "BM73" and "NT" in b2["qualifiers"]
    b3 = parse_ra_class_fields("Soft B45")
    assert b3["class_raw_clean"] == "B45" and b3["class_code"] == "BM45"
    b4 = parse_ra_class_fields("Good MOORA CUP 64+")
    assert b4["class_raw_clean"] == "MOORA CUP 64+" and b4["class_code"] == "RTG64+"
    b5 = parse_ra_class_fields("Good PIC CL3T")
    assert b5["class_raw_clean"] == "PIC CL3T" and b5["class_code"] == "PIC CL3T"

    # Full row-level check: bare "Good" captured as track_condition and stripped from class_raw
    cutoff = date(2026, 12, 31)
    is_tr, _, rh_nt = _parse_ra_start_row(
        "1 of 8",
        "DARW 12Sep26 1200m Good BMNT 74 $22,000 J. Todd 58kg Barrier 2 2nd Rival 56kg 1:09.10, 0.8L $3.50",
        cutoff,
    )
    assert is_tr is False
    assert rh_nt["track_condition"] == "Good"
    assert rh_nt["class_raw"] == "BMNT 74" and rh_nt["class_code"] == "BM74"

    # 3. WA high-volume tokens
    w1 = parse_ra_class_fields("0MWLY")
    assert w1["class_code"] == "0MWLY" and w1["class_label"] == "0MWLY"
    w2 = parse_ra_class_fields("3YO 0MWLY")
    assert w2["class_code"] == "0MWLY" and w2["age_restriction"] == "3YO" and w2["class_label"] == "3YO 0MWLY"
    w3 = parse_ra_class_fields("2YO & 3YO 0MWLY")
    assert w3["class_code"] == "0MWLY" and w3["age_restriction"] == "2&3YO" and w3["class_label"] == "2&3YO 0MWLY"
    w4 = parse_ra_class_fields("WESTSPEED 0MWLY")
    assert w4["class_code"] == "0MWLY" and "WESTSPEED" in w4["qualifiers"]
    w5 = parse_ra_class_fields("3YO PLATE")
    assert w5["class_code"] == "PLATE" and w5["age_restriction"] == "3YO" and w5["class_label"] == "3YO PLATE"
    w6 = parse_ra_class_fields("3YO Plate")
    assert w6["class_code"] == "PLATE" and w6["age_restriction"] == "3YO"
    w7 = parse_ra_class_fields("64+")
    assert w7["class_code"] == "RTG64+"
    w8 = parse_ra_class_fields("WESTSPEED FINAL")
    assert "WESTSPEED" in w8["qualifiers"] and "FINAL" in w8["qualifiers"] and w8["class_code"] == ""

    # 4. Glued / variant class & qualifier tags
    g1 = parse_ra_class_fields("BM66Apprentices")
    assert g1["class_code"] == "BM66" and "APP" in g1["qualifiers"]
    g2 = parse_ra_class_fields("H'WAY CL3SW")
    assert g2["class_code"] == "CL3-SW" and "HWY" in g2["qualifiers"] and g2["class_label"] == "HWY CL3-SW"
    g3 = parse_ra_class_fields("HIGHWAY CL3SW")
    assert g3["class_code"] == "CL3-SW" and "HWY" in g3["qualifiers"] and g3["class_label"] == "HWY CL3-SW"
    g4 = parse_ra_class_fields("MM 2YO RL")
    assert g4["class_code"] == "RL" and g4["class_code"] != "Listed" and g4["age_restriction"] == "2YO" and "MM" in g4["qualifiers"]
    g5 = parse_ra_class_fields("RATING 75")
    assert g5["class_code"] == "Rating 75"
    g6 = parse_ra_class_fields("PIC-TRPY1")
    assert g6["class_code"] == "PIC TRPY1"
    g7 = parse_ra_class_fields("PIC-TRPY3")
    assert g7["class_code"] == "PIC TRPY3"
    g8 = parse_ra_class_fields("RESTRICTED QTIS")
    assert g8["class_code"] == "RST QTIS"
    g9 = parse_ra_class_fields("MM3&4YO")
    assert g9["age_restriction"] == "3&4YO" and "MM" in g9["qualifiers"]

    # 5. Verified non-fabricated fallbacks stay cleanly in class_raw (class_code == "")
    for raw_name in (
        "COFFS CUP MBM99",
        "BATH CUP MBM78",
        "SNAKEGULLY MB80",
        "N'DERA CUP M83",
        "NAROOMA CUP B86",
        "2YCG OSC",
        "2YF OSC",
        "2Y 0SC",
        "MONA LISA PREL",
        "HURRICANE",
        "LADBROKES STKS",
        "CAST Cup",
        "DONALD CUP",
        "KIRKHAM",
        "FOUR PILLARS",
    ):
        res_fb = parse_ra_class_fields(raw_name)
        assert res_fb["class_code"] == "", f"Should not fabricate class_code for {raw_name!r}, got {res_fb}"

    # 6. refresh_race_previews missing GEMINI_API_KEY guard (returns explicit status & never silent 0/0)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    res_nokey = run_refresh_race_previews(start="2026-12-31", end="2026-12-31", apply_mode=False, clear_only=False)
    assert res_nokey["status"] == "skipped_missing_gemini_api_key"
    assert res_nokey["patches_written"] == 0


def test_screenshot_polish_gender_consistent_validator_plat_and_apostrophe_casing():
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
    from pipeline.src.sources.ladbrokes import normalize_apostrophe_casing, normalize_person_name
    from pipeline.src.sources.racing_australia import parse_ra_class_fields

    # 1. Gender-pronoun parity validation in preview validator
    top4 = [
        {"runner_number": 1, "name": "Goldenstatewarrior", "sex": "G", "last_twenty_starts": "1x081"},
        {"runner_number": 2, "name": "Lady Sovereign", "sex": "F", "last_twenty_starts": "1231"},
        {"runner_number": 3, "name": "Coastal Jet", "sex": "G", "last_twenty_starts": "2142"},
        {"runner_number": 4, "name": "Iron Vale", "sex": "M", "last_twenty_starts": "3214"},
    ]
    # Wrong pronoun (he/his for Filly #2) -> REJECT
    bad_gender_f = (
        "#1 Goldenstatewarrior arrives off a sharp 2800m victory at Flemington. "
        "#2 Lady Sovereign carries his peak fitness into this test from gate two. "
        "#3 Coastal Jet maps neatly on speed, while #4 Iron Vale has proven wet-track form."
    )
    reasons_gf = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(bad_gender_f, top4)
    assert any(r.startswith("gender_pronoun_mismatch:#2(F)") for r in reasons_gf)
    assert GeminiBatchAnalyzer.validate_race_preview_against_top4(bad_gender_f, top4) is False

    # Wrong pronoun (she for Gelding #1) -> REJECT
    bad_gender_g = (
        "#1 Goldenstatewarrior arrives off a strong win and she maps well from gate four. "
        "#2 Lady Sovereign brings genuine upside from an inside draw. "
        "#3 Coastal Jet maps neatly on speed, while #4 Iron Vale has proven wet-track form."
    )
    reasons_gg = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(bad_gender_g, top4)
    assert any(r.startswith("gender_pronoun_mismatch:#1(G)") for r in reasons_gg)

    # Female jockey reference ("her ride") on a Gelding #1 -> VALID (not horse pronoun!)
    ok_jockey_ref = (
        "#1 Goldenstatewarrior arrives off a sharp Flemington win and suits her ride nicely from gate four. "
        "#2 Lady Sovereign carries her peak fitness into this test from gate two. "
        "#3 Coastal Jet maps neatly on speed, while #4 Iron Vale brings proven wet-track form."
    )
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(ok_jockey_ref, top4) == []

    # 2. False "consistent" rejection when last 4 runs contain outside-top-4 finishes (e.g. '1x081')
    bad_consistent = (
        "#1 Goldenstatewarrior brings consistent form into the 2800m feature from gate four. "
        "#2 Lady Sovereign brings sharp trials into this test from gate two. "
        "#3 Coastal Jet maps neatly on speed, while #4 Iron Vale brings proven wet-track form."
    )
    reasons_cons = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(bad_consistent, top4)
    assert "false_consistent_claim:#1" in reasons_cons
    assert GeminiBatchAnalyzer.validate_race_preview_against_top4(bad_consistent, top4) is False

    # Genuine consistent top-4 form ('1231' on #2) is allowed
    ok_consistent = (
        "#1 Goldenstatewarrior arrives off a sharp Flemington victory from gate four. "
        "#2 Lady Sovereign brings consistent top-three form into this test from gate two. "
        "#3 Coastal Jet maps neatly on speed, while #4 Iron Vale brings proven wet-track form."
    )
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(ok_consistent, top4) == []

    # Prompt explicitly guards against unverified historic feature-race claims
    p_txt = GeminiBatchAnalyzer._build_post_pricing_preview_prompt("Flemington", [])
    assert "historic/named feature race" in p_txt
    assert "outside the top 4" in p_txt

    # 3. Abbreviated PLAT normalization ("Westspeed Plat" & "3YO Plat")
    wp = parse_ra_class_fields("Westspeed Plat")
    assert wp["class_code"] == "WESTSPEED PLAT" and wp["class_label"] == "WESTSPEED PLAT"
    wp_0m = parse_ra_class_fields("Westspeed Plat 0MWLY")
    assert wp_0m["class_code"] == "0MWLY" and "WESTSPEED" in wp_0m["qualifiers"]
    p3 = parse_ra_class_fields("3YO Plat")
    assert p3["class_code"] == "PLATE" and p3["age_restriction"] == "3YO"

    # 4. Backend apostrophe title-casing fix
    assert normalize_apostrophe_casing("They'Reallsisters") == "They'reallsisters"
    assert normalize_apostrophe_casing("King'S Ransom") == "King's Ransom"
    assert normalize_apostrophe_casing("Don'T Doubt") == "Don't Doubt"
    assert normalize_apostrophe_casing("I'M A Winner") == "I'm A Winner"
    assert normalize_apostrophe_casing("O'Donnell") == "O'Donnell"
    assert normalize_apostrophe_casing("D'Argento") == "D'Argento"
    assert normalize_apostrophe_casing("M'Lady") == "M'Lady"
    assert normalize_person_name("Shaun O'donnell") == "Shaun O'Donnell"

    # 5. Backfill 52891032620 verified easy RA tokens (while keeping unverified named cups in class_raw)
    cm = parse_ra_class_fields("COUNTRYMILEBM80")
    assert cm["class_code"] == "BM80" and cm["class_label"] == "BM80"
    hd = parse_ra_class_fields("HDLE")
    assert hd["class_code"] == "HDLE" and hd["class_label"] == "HDLE"
    clb = parse_ra_class_fields("CLB")
    assert clb["class_code"] == "CLB" and clb["class_label"] == "CLB"
    gw = parse_ra_class_fields("GATEWAY 4Y0")
    assert gw["age_restriction"] == "4YO" and gw["class_code"] == ""
    mm_fm = parse_ra_class_fields("MM F&M")
    assert "MM" in mm_fm["qualifiers"] and mm_fm["sex_restriction"] == "F&M" and mm_fm["class_code"] == ""
    mm_34 = parse_ra_class_fields("MM 3&4YO")
    assert "MM" in mm_34["qualifiers"] and mm_34["age_restriction"] == "3&4YO" and mm_34["class_code"] == ""
    ws = parse_ra_class_fields("W/SPEED 0MWLY")
    assert ws["class_code"] == "0MWLY" and "WESTSPEED" in ws["qualifiers"]
    ws_p = parse_ra_class_fields("W/SPEED PLAT")
    assert ws_p["class_code"] == "WESTSPEED PLAT"
    for unverified in ("RUSTYSPANNER 87", "BATH CUP MBM78", "MUDGEE CUP MB80", "2Y 0SC"):
        uv = parse_ra_class_fields(unverified)
        assert uv["class_code"] == "", f"Must not fabricate class_code for {unverified!r}, got {uv}"


def test_rsi_cycle3_preview_prevalidation_normalizer_and_telemetry(monkeypatch, caplog):
    import logging
    from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer, _build_runner_preview_fact_card

    # 1. Fact card exposes explicit sex_pronouns, is_top_selection, and do_not_call_consistent
    r1_unplaced = {
        "runner_number": 5,
        "name": "Zeffirelli",
        "sex": "G",
        "jockey": "Jamie Mott",
        "trainer": "Anthony Freedman",
        "last_twenty_starts": "1x081",
        "is_scratched": False,
        "composite_score": 71.0,
    }
    r2_clean_filly = {
        "runner_number": 10,
        "name": "Lockheed",
        "sex": "F",
        "jockey": "Rachel King",
        "trainer": "Chris Waller",
        "last_twenty_starts": "1231",
        "is_scratched": False,
        "composite_score": 66.0,
    }
    c1 = _build_runner_preview_fact_card(r1_unplaced, 1)
    c2 = _build_runner_preview_fact_card(r2_clean_filly, 2)
    assert c1["is_top_selection"] is True
    assert c1["sex_pronouns"] == "gelding (he/his/debutant)"
    assert c1["do_not_call_consistent"] is True
    assert c2["is_top_selection"] is False
    assert c2["sex_pronouns"] == "filly (she/her/debutante)"
    assert c2["do_not_call_consistent"] is False

    # Prompt tightening assertions (without breaking existing prompt guards)
    prompt_txt = GeminiBatchAnalyzer._build_post_pricing_preview_prompt("Mornington", [])
    assert "do_not_call_consistent" in prompt_txt
    assert "is_top_selection" in prompt_txt
    assert "sex_pronouns" in prompt_txt
    assert "horse to beat" in prompt_txt
    assert "clear standout" in prompt_txt
    assert "completes the quartet" in prompt_txt

    # 2. Replay sanitized snippets modeled on actual Step 1 rejected logs:
    # (A) Mornington R2 / R1 / Flemington R1: `banned_cliche:rounds out`
    top4_morn = [
        {"runner_number": 12, "name": "Cosmic Awe", "sex": "F", "last_twenty_starts": "2"},
        {"runner_number": 4, "name": "Brandon Bay", "sex": "G", "last_twenty_starts": "3"},
        {"runner_number": 7, "name": "Harbour Mist", "sex": "M", "last_twenty_starts": "213"},
        {"runner_number": 2, "name": "Riverstone", "sex": "G", "last_twenty_starts": "432"},
    ]
    raw_rounds_out = (
        "#12 Cosmic Awe produced a fast-finishing second on debut at Geelong and benefits from a 1.5kg claim here. "
        "#4 Brandon Bay showed promise with his late-closing third last start. "
        "#7 Harbour Mist draws neatly on speed, while #2 Riverstone rounds out the quartet."
    )
    assert "banned_cliche:rounds out" in GeminiBatchAnalyzer.get_race_preview_rejection_reasons(raw_rounds_out, top4_morn)
    norm_ro, rep_ro = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_rounds_out, top4_morn)
    assert rep_ro == ["cliche_swap:rounds_out"]
    assert "#2 Riverstone completes the quartet." in norm_ro
    assert "  " not in norm_ro and "the ." not in norm_ro and ", ." not in norm_ro
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_ro, top4_morn) == []

    # (B) Murray Bridge R2: `#6(G):she` + possessive/object `her` -> `his`/`him`
    top4_mb2 = [
        {"runner_number": 6, "name": "Pure Crown", "sex": "G", "jockey": "Todd Pannell", "last_twenty_starts": "32"},
        {"runner_number": 4, "name": "Favourite Chair", "sex": "M", "last_twenty_starts": "21"},
        {"runner_number": 9, "name": "Creekside", "sex": "G", "last_twenty_starts": "43"},
        {"runner_number": 1, "name": "Red Anchor", "sex": "G", "last_twenty_starts": "24"},
    ]
    raw_mb2 = (
        "#6 Pure Crown was unlucky fresh and had excuses last time so she looks well-placed to break her maiden and this trip suits her well. "
        "#4 Favourite Chair is worth following up after a sharp win at this track. "
        "#9 Creekside maps neatly from gate three, while #1 Red Anchor brings solid third-up fitness."
    )
    assert any(r.startswith("gender_pronoun_mismatch:#6(G)") for r in GeminiBatchAnalyzer.get_race_preview_rejection_reasons(raw_mb2, top4_mb2))
    norm_mb2, rep_mb2 = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_mb2, top4_mb2)
    assert "gender_pronoun_fix:#6(G)" in rep_mb2
    assert "so he looks well-placed to break his maiden and this trip suits him well." in norm_mb2
    assert "  " not in norm_mb2 and "the ." not in norm_mb2
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_mb2, top4_mb2) == []

    # (C) Canterbury Park R2: `#10(F):debutant` -> `debutante`
    top4_cant2 = [
        {"runner_number": 6, "name": "Hardanger", "sex": "F", "last_twenty_starts": "2"},
        {"runner_number": 10, "name": "Lockheed", "sex": "F", "last_twenty_starts": ""},
        {"runner_number": 3, "name": "Silver Crest", "sex": "G", "last_twenty_starts": "32"},
        {"runner_number": 8, "name": "Bayside Belle", "sex": "M", "last_twenty_starts": "41"},
    ]
    raw_cant2 = (
        "#6 Hardanger performed well when finishing a narrow second at Warwick Farm last start and looks well-placed to break her maiden. "
        "#10 Lockheed enters the race as a debutant off two sharp trial wins. "
        "#3 Silver Crest draws kindly on pace, while #8 Bayside Belle arrives off a fresh victory."
    )
    assert "gender_pronoun_mismatch:#10(F):debutant" in GeminiBatchAnalyzer.get_race_preview_rejection_reasons(raw_cant2, top4_cant2)
    norm_c2, rep_c2 = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_cant2, top4_cant2)
    assert "gender_pronoun_fix:#10(F)" in rep_c2
    assert "as a debutante off two sharp trial wins." in norm_c2
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_c2, top4_cant2) == []

    # 3. True semantic & ambiguous violations MUST remain REJECTED by the unchanged validator:
    # (D) `top_pick_cue_on_non_top1` + `banned_cliche:is the top pick` (Warrnambool R6 / Murray Bridge R6)
    raw_non_top1 = (
        "#3 Le Beau Gosse is a progressive gelding who franked his jump-out form with a gutsy win at Geelong last month. "
        "#1 Brave Mission is the top pick after finishing a narrow third in strong company. "
        "#5 Coastal Run maps cleanly, while #8 Iron Vale brings proven wet-track splits."
    )
    top4_wb6 = [
        {"runner_number": 3, "name": "Le Beau Gosse", "sex": "G", "last_twenty_starts": "1"},
        {"runner_number": 1, "name": "Brave Mission", "sex": "G", "last_twenty_starts": "32"},
        {"runner_number": 5, "name": "Coastal Run", "sex": "G", "last_twenty_starts": "24"},
        {"runner_number": 8, "name": "Iron Vale", "sex": "M", "last_twenty_starts": "31"},
    ]
    norm_nt1, rep_nt1 = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_non_top1, top4_wb6)
    assert rep_nt1 == []
    reasons_nt1 = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_nt1, top4_wb6)
    assert any(r.startswith("top_pick_cue_on_non_top1") for r in reasons_nt1)
    assert "banned_cliche:is the top pick" in reasons_nt1

    # (E) `false_consistent_claim` on `1x081` (Mornington R5 / Murray Bridge R1 & R3 / Sunshine Coast R6)
    top4_fc = [
        r1_unplaced,
        {"runner_number": 4, "name": "Up And Under", "sex": "G", "last_twenty_starts": "213"},
        {"runner_number": 3, "name": "Flaming Phoenix", "sex": "G", "last_twenty_starts": "1x081"},
        {"runner_number": 9, "name": "Zeus Lightning", "sex": "G", "last_twenty_starts": "22"},
    ]
    raw_fc = (
        "#5 Zeffirelli broke his maiden with a strong late run at Stony Creek and looks poised for the rise in trip. "
        "#4 Up And Under has proven his ability on firm ground. "
        "#3 Flaming Phoenix is a consistent performer at this level, while #9 Zeus Lightning draws neatly."
    )
    norm_fc, rep_fc = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_fc, top4_fc)
    assert rep_fc == []
    assert "false_consistent_claim:#3" in GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_fc, top4_fc)

    # (F) Ambiguous jockey pronoun: booked female jockey in sentence on a Gelding -> MUST NOT auto-rewrite!
    top4_ambig = [
        {"runner_number": 6, "name": "Pure Crown", "sex": "G", "jockey": "Rachel King", "last_twenty_starts": "32"},
        {"runner_number": 4, "name": "Favourite Chair", "sex": "M", "last_twenty_starts": "21"},
        {"runner_number": 9, "name": "Creekside", "sex": "G", "last_twenty_starts": "43"},
        {"runner_number": 1, "name": "Red Anchor", "sex": "G", "last_twenty_starts": "24"},
    ]
    raw_ambig_jockey = (
        "#6 Pure Crown links up with Rachel King aboard and she brings a strong local strike rate from gate two. "
        "#4 Favourite Chair won sharply at this track last start. "
        "#9 Creekside maps neatly from gate three, while #1 Red Anchor brings solid third-up fitness."
    )
    norm_ambig, rep_ambig = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_ambig_jockey, top4_ambig)
    assert rep_ambig == []
    assert norm_ambig == raw_ambig_jockey
    assert any(r.startswith("gender_pronoun_mismatch:#6(G):she") for r in GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_ambig, top4_ambig))

    # 4. End-to-end `generate_post_pricing_previews()` distinct telemetry (`previews_repaired` vs `previews_rejected`)
    clean_raw = (
        "#12 Cosmic Awe steps up to 1400m after closing strongly at Geelong with a handy weight claim. "
        "#4 Brandon Bay settled wide last start and maps far better from gate three. "
        "#7 Harbour Mist owns strong track splits, while #2 Riverstone holds genuine place claims."
    )
    analyzer = GeminiBatchAnalyzer(api_key="dummy-key")
    monkeypatch.setattr(analyzer, "_create_client", lambda *a, **kw: object())
    monkeypatch.setattr(
        analyzer,
        "_call_gemini_with_retry",
        lambda client, types, prompt: {
            "previews": [
                {"race_id": "r-clean", "race_preview": clean_raw},
                {"race_id": "r-ro", "race_preview": raw_rounds_out},
                {"race_id": "r-gen", "race_preview": raw_mb2},
                {"race_id": "r-fc", "race_preview": raw_fc},
            ]
        },
    )
    races = [
        {"race_id": "r-clean", "race_number": 1, "name": "R1", "distance": 1400, "track_condition": "Good4", "scored_runners": top4_morn},
        {"race_id": "r-ro", "race_number": 2, "name": "R2", "distance": 1200, "track_condition": "Good4", "scored_runners": top4_morn},
        {"race_id": "r-gen", "race_number": 3, "name": "R3", "distance": 1600, "track_condition": "Good4", "scored_runners": top4_mb2},
        {"race_id": "r-fc", "race_number": 4, "name": "R4", "distance": 1400, "track_condition": "Good4", "scored_runners": top4_fc},
    ]
    with caplog.at_level(logging.INFO):
        meta = analyzer.generate_post_pricing_previews("Mornington", races)
    assert meta["previews_valid"] == 3
    assert meta["previews_repaired"] == 2
    assert meta["previews_rejected"] == 1
    assert meta["repair_reasons"] == {"cliche_swap:rounds_out": 1, "gender_pronoun_fix": 1}
    assert meta["rejection_reasons"] == {"false_consistent_claim": 1}
    assert races[0]["race_preview"] == clean_raw
    assert "#2 Riverstone completes the quartet." in races[1]["race_preview"]
    assert "so he looks well-placed" in races[2]["race_preview"]
    assert races[3]["race_preview"] is None
    assert any("Repaired Gemini race_preview [Mornington R2]" in rec.message for rec in caplog.records)
    assert any("Rejected Gemini race_preview [Mornington R4]" in rec.message for rec in caplog.records)

    # 5. Edge-case guards: hyphenated `her <mod>-<word>` -> `his ...`, real object `finds her in good form` -> `finds him`,
    #    opponent/possessive horse nouns (`beat a smart mare`, `mare's race`) left untouched, and `Entire` ('E') mapping
    raw_hyphen_and_obj = (
        "#6 Pure Crown uses her on-pace style, her well-timed run, her back-to-back wins, and her in-running position; "
        "this trip finds her in good form. "
        "#4 Favourite Chair won sharply at this track. #9 Creekside maps well, while #1 Red Anchor stays on."
    )
    norm_ho, rep_ho = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_hyphen_and_obj, top4_mb2)
    assert "gender_pronoun_fix:#6(G)" in rep_ho
    assert "his on-pace style" in norm_ho
    assert "his well-timed run" in norm_ho
    assert "his back-to-back wins" in norm_ho
    assert "his in-running position" in norm_ho
    assert "finds him in good form." in norm_ho
    assert GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_ho, top4_mb2) == []

    raw_opponent_mare = (
        "#6 Pure Crown beat a smart mare last start and previously ran well in a mare's race. "
        "#4 Favourite Chair won sharply at this track. #9 Creekside maps well, while #1 Red Anchor stays on."
    )
    norm_om, rep_om = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_opponent_mare, top4_mb2)
    assert rep_om == []
    assert "beat a smart mare last start" in norm_om
    assert "in a mare's race" in norm_om

    entire_runner = {
        "runner_number": 6,
        "name": "Royal Sovereign",
        "sex": "Entire",
        "last_twenty_starts": "12",
    }
    entire_card = _build_runner_preview_fact_card(entire_runner, 1)
    assert entire_card["sex"] == "E"
    assert entire_card["sex_pronouns"] == "entire (he/his/debutant)"
    top4_entire = [entire_runner] + top4_mb2[1:]
    raw_entire = (
        "#6 Royal Sovereign is a talented filly who arrives as a debutante after she trialled sharply. "
        "#4 Favourite Chair won well last start. #9 Creekside maps neatly, while #1 Red Anchor holds place claims."
    )
    norm_ent, rep_ent = GeminiBatchAnalyzer.normalize_race_preview_candidate(raw_entire, top4_entire)
    assert "gender_pronoun_fix:#6(E)" in rep_ent
    assert "talented entire who arrives as a debutant after he trialled sharply." in norm_ent

    # 6. Cycle 3.1: positive wording nudge for 'one to beat' / 'in the mix' in prompt (while validator keeps both banned)
    #    and `refresh_race_previews` summary forwards `previews_repaired` + `repair_reasons`
    from pipeline.scripts import refresh_race_previews as rrp

    assert "Instead of 'one to beat'" in prompt_txt
    assert "instead of 'in the mix'" in prompt_txt
    cliche_otb = (
        "#12 Cosmic Awe is the one to beat after a strong Geelong run. "
        "#4 Brandon Bay is firmly in the mix from gate three. "
        "#7 Harbour Mist owns strong track splits, while #2 Riverstone holds place claims."
    )
    norm_otb, rep_otb = GeminiBatchAnalyzer.normalize_race_preview_candidate(cliche_otb, top4_morn)
    assert rep_otb == []
    reasons_otb = GeminiBatchAnalyzer.get_race_preview_rejection_reasons(norm_otb, top4_morn)
    assert "banned_cliche:one to beat" in reasons_otb
    assert "banned_cliche:in the mix" in reasons_otb

    # Missing API key early return includes `previews_repaired` and `repair_reasons`
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    res_nokey = rrp.run_refresh_race_previews(start="2026-12-31", end="2026-12-31", apply_mode=False, clear_only=False)
    assert res_nokey["previews_repaired"] == 0
    assert res_nokey["repair_reasons"] == {}

    # Normal dry-run aggregates `previews_repaired` and `repair_reasons` into summary JSON
    class _StubGemini:
        is_configured = True

        def generate_post_pricing_previews(self, meeting_name, m_races):
            m_races[0]["race_preview"] = norm_ro
            return {
                "used_gemini": True,
                "previews_valid": 1,
                "previews_repaired": 1,
                "previews_rejected": 0,
                "repair_reasons": {"cliche_swap:rounds_out": 1},
                "rejection_reasons": {},
            }

    stub_races = [
        {
            "race_id": "morn-r2",
            "date": "2026-12-31",
            "meeting_name": "Mornington",
            "race_number": 2,
            "status": "Final",
            "race_preview": None,
            "scored_runners": top4_morn,
        }
    ]
    monkeypatch.setattr(rrp, "GeminiBatchAnalyzer", lambda: _StubGemini())
    monkeypatch.setattr(rrp, "load_collections", lambda **kw: ([], stub_races, [], None))
    res_ok = rrp.run_refresh_race_previews(start="2026-12-31", end="2026-12-31", apply_mode=False, clear_only=False)
    assert res_ok["status"] == "ok"
    assert res_ok["previews_valid"] == 1
    assert res_ok["previews_repaired"] == 1
    assert res_ok["repair_reasons"] == {"cliche_swap:rounds_out": 1}
    assert res_ok["previews_rejected"] == 0
    assert res_ok["patches_written"] == 0


def test_rsi_cycle8_ra_class_token_hardening_and_extreme_margin_preservation():
    from datetime import date
    from pipeline.src.sources.racing_australia import _parse_ra_start_row, parse_ra_class_fields

    # 1. Newly hardened structured tokens & qualifiers from real CI logs
    m2 = parse_ra_class_fields("2MDN")
    assert m2["age_restriction"] == "2YO"
    assert m2["class_code"] == "MDN"
    assert m2["class_label"] == "2YO MDN"

    y2cg = parse_ra_class_fields("2YCG OSC")
    assert y2cg["age_restriction"] == "2YO"
    assert y2cg["sex_restriction"] == "C&G"
    assert y2cg["class_code"] == ""  # never fabricate a grade for OSC

    y2f = parse_ra_class_fields("2YF OSC")
    assert y2f["age_restriction"] == "2YO"
    assert y2f["sex_restriction"] == "Fillies"
    assert y2f["class_code"] == ""

    pm = parse_ra_class_fields("PROVMID CHAMP")
    assert "PROVMID" in pm["qualifiers"] and "CHAMP" in pm["qualifiers"]
    assert pm["class_code"] == ""

    pf = parse_ra_class_fields("PROV CHAMP FNL")
    assert {"PROV", "CHAMP", "FINAL"}.issubset(set(pf["qualifiers"]))
    assert pf["class_code"] == ""

    cc = parse_ra_class_fields("CTRY CHAMP")
    assert {"CTRY", "CHAMP"}.issubset(set(cc["qualifiers"]))
    assert cc["class_code"] == ""

    gp = parse_ra_class_fields("4Y GATEWAY PREL")
    assert gp["age_restriction"] == "4YO"
    assert "PREL" in gp["qualifiers"]
    assert gp["class_code"] == ""

    qt = parse_ra_class_fields("QTIS JEWEL 3YO")
    assert qt["age_restriction"] == "3YO"
    assert "QTIS" in qt["qualifiers"]
    assert qt["class_code"] == ""

    # 2. Named cups / ungraded features MUST stay unclassified in class_raw (zero fabricated grades)
    for named_feature in (
        "GRANDSTAND CUP",
        "DARBY MCCARTHY",
        "BATH CUP MBM78",
        "MWBH CUP MBM94",
        "MUDGEE CUP MB80",
        "NAROOMA CUP B86",
        "WESTSPEED HEAT",
        "WESTSPEED FINAL",
        "2Y 0SC",
        "RUSTYSPANNER 87",
    ):
        parsed = parse_ra_class_fields(named_feature)
        assert parsed["class_code"] == "", f"Must NOT fabricate class_code for {named_feature!r}, got {parsed}"
        assert parsed["class_raw_clean"] == named_feature

    # 3. Extreme pulled-up / tailed-off margins preserve EXACT raw margin_l (never clamped!) + additive tailed_off flag
    cutoff = date(2027, 1, 1)
    for raw_margin in (113.16, 243.1):
        rem_html = (
            f"FLEM 12Dec26 1600m Good4 BM78 $80,000 J. McDonald 57.5kg Barrier 4 "
            f"1st Winner 58.0kg 1:36.22, {raw_margin}L $11/$14/$15"
        )
        res = _parse_ra_start_row("12 of 12", rem_html, cutoff)
        assert res is not None
        _, legacy, rh = res
        assert rh["margin_l"] == raw_margin
        assert legacy["margin"] == raw_margin
        assert rh.get("tailed_off") is True

    # Normal beaten margin (<= 50L) and winning margin do NOT set tailed_off
    rem_normal = (
        "FLEM 12Dec26 1600m Good4 BM78 $80,000 J. McDonald 57.5kg Barrier 4 "
        "1st Winner 58.0kg 1:36.22, 12.4L $11/$14/$15"
    )
    _, _, rh_norm = _parse_ra_start_row("8 of 12", rem_normal, cutoff)
    assert rh_norm["margin_l"] == 12.4
    assert "tailed_off" not in rh_norm





























