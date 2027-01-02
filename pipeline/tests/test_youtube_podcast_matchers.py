from __future__ import annotations

from datetime import datetime, timezone

from pipeline.src.sources.podcast_feed import (
    load_podcast_feeds_config,
    match_podcasts_to_meeting,
)
from pipeline.src.sources.youtube_feed import (
    YouTubeFeedDiscovery,
    is_post_race_youtube_title,
    is_video_date_compatible,
    match_videos_to_meeting,
    parse_venue_youtube_google_rss,
)


def test_youtube_new_year_rollover_date_guard() -> None:
    # Dec 30/31 2026 published preview referencing 2026 for Jan 1-2 2027 should pass
    v_ny_rollover = {
        "title": "New Year's 2026/2027 Racing Preview | Best Bets",
        "published_at": "2026-12-31T02:00:00+00:00",
    }
    assert is_video_date_compatible(v_ny_rollover, "2027-01-01") is True
    assert is_video_date_compatible(v_ny_rollover, "2027-01-02") is True

    # Saturday-specific title published Dec 31 2026 passes on Sat Jan 2 2027 (and still respects weekday guard on Fri Jan 1)
    v_ny_sat = {
        "title": "2026/2027 Saturday Preview | Get On",
        "published_at": "2026-12-31T02:00:00+00:00",
    }
    assert is_video_date_compatible(v_ny_sat, "2027-01-02") is True
    assert is_video_date_compatible(v_ny_sat, "2027-01-01") is False

    # Recording date 30 Dec 2026 targeting 2 Jan 2027 (3-day NY rollover lag) should pass
    v_rec_30 = {
        "title": "Get On Saturday Preview (30/12/2026)",
        "published_at": "2026-12-30T05:00:00+00:00",
    }
    assert is_video_date_compatible(v_rec_30, "2027-01-02") is True

    # True throwbacks or mid-January stale 2026 titles must still be blocked
    v_throwback = {
        "title": "2022 Northerly Stakes Preview",
        "published_at": "2026-12-31T02:00:00+00:00",
    }
    assert is_video_date_compatible(v_throwback, "2027-01-02") is False

    v_stale_mid_jan = {
        "title": "2026 Saturday Preview",
        "published_at": "2027-01-13T02:00:00+00:00",
    }
    assert is_video_date_compatible(v_stale_mid_jan, "2027-01-15") is False


def test_youtube_preview_winner_and_form_review_guards() -> None:
    # Preview titles with "find a winner" or "form review & preview" are NOT post-race
    assert is_post_race_youtube_title("Find a Winner at Randwick | Saturday Preview") is False
    assert is_post_race_youtube_title("Finding a Winner: Flemington Best Bets") is False
    assert is_post_race_youtube_title("Form Review & Preview: Randwick Saturday") is False
    assert is_post_race_youtube_title("Flemington Saturday Preview & Form Review") is False

    # Genuine post-race titles remain strictly blocked
    assert is_post_race_youtube_title("Randwick Race 5 Winner - Golden Slipper") is True
    assert is_post_race_youtube_title("Flemington Saturday Racing Review & Replays") is True
    assert is_post_race_youtube_title("Randwick Post-Race Review") is True
    assert is_post_race_youtube_title("Stewards Report & Results from Caulfield") is True


def test_youtube_google_rss_overseas_check_scoped_to_title_only() -> None:
    cutoff = datetime(2027, 1, 2, 1, 0, tzinfo=timezone.utc)
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Randwick Saturday Racing Preview &amp; Best Bets</title>
        <link>https://www.youtube.com/watch?v=AUshow12345</link>
        <pubDate>Fri, 01 Jan 2027 04:00:00 GMT</pubDate>
        <description>Full AU tips plus a quick nod to Hong Kong Sha Tin racing next week.</description>
      </item>
      <item>
        <title>Sha Tin Hong Kong Racing Tips &amp; Preview</title>
        <link>https://www.youtube.com/watch?v=HKshow12345</link>
        <pubDate>Fri, 01 Jan 2027 04:00:00 GMT</pubDate>
        <description>Full Hong Kong racing preview.</description>
      </item>
    </channel></rss>"""
    parsed = parse_venue_youtube_google_rss(xml, "Randwick", cutoff_utc=cutoff)
    assert [v["video_id"] for v in parsed] == ["AUshow12345"]


def test_youtube_national_flagship_shows_match_sat_metro_without_single_venue_leak() -> None:
    vids = [
        {
            "video_id": "vid_geton_1",
            "channel": "Racing.com",
            "title": "Get On | Saturday Preview & Best Bets",
            "description": "Tips across the country.",
            "published_at": "2027-01-01T02:00:00+00:00",
            "duration_seconds": 1800,
        },
        {
            "video_id": "vid_verdict",
            "channel": "Sky Racing",
            "title": "The Verdict | Full Set Saturday's Racing",
            "description": "Weekend selections.",
            "published_at": "2027-01-01T03:00:00+00:00",
            "duration_seconds": 2100,
        },
        {
            "video_id": "vid_flem_only",
            "channel": "Racing.com",
            "title": "Flemington Best Bets | Saturday Preview",
            "description": "Only Flemington races.",
            "published_at": "2027-01-01T04:00:00+00:00",
            "duration_seconds": 900,
        },
    ]

    # Randwick Saturday Metro should get Get On & The Verdict, NOT Flemington-only Best Bets
    rand_matches = match_videos_to_meeting(
        vids,
        "Royal Randwick",
        aliases=["Randwick"],
        target_date_str="2027-01-02",
        state="NSW",
        tier="Metro",
    )
    rand_ids = {v["video_id"] for v in rand_matches}
    assert "vid_geton_1" in rand_ids
    assert "vid_verdict" in rand_ids
    assert "vid_flem_only" not in rand_ids

    # Flemington Saturday Metro gets Flemington Best Bets too
    flem_matches = match_videos_to_meeting(
        vids,
        "Flemington",
        target_date_str="2027-01-02",
        state="VIC",
        tier="Metro",
    )
    assert "vid_flem_only" in {v["video_id"] for v in flem_matches}


def test_youtube_daily_fetch_uses_two_pages_per_channel() -> None:
    disc = YouTubeFeedDiscovery(http=None, api_key="dummy-key")  # type: ignore[arg-type]
    captured = {}

    def _fake_data_api(**kwargs):
        captured.update(kwargs)
        return []

    disc._fetch_channel_videos_data_api = _fake_data_api  # type: ignore[method-assign]
    disc.fetch_recent_channel_videos(now_utc=datetime(2027, 1, 2, 0, 0, tzinfo=timezone.utc), historical=False)
    assert captured["max_pages_per_channel"] == 2

    disc.fetch_recent_channel_videos(now_utc=datetime(2027, 1, 2, 0, 0, tzinfo=timezone.utc), historical=True)
    assert captured["max_pages_per_channel"] == 4


def test_racing_hq_nsw_saturday_scoping_and_per_feed_mp3_cap() -> None:
    cfg = load_podcast_feeds_config()
    rhq = next(f for f in cfg["feeds"] if f["slug"] == "racing_hq")
    assert rhq["state_scope"] == ["NSW"]
    assert rhq["saturday_state_metro"] is True

    cutoff = datetime(2027, 1, 2, 1, 0, tzinfo=timezone.utc)
    episodes = [
        {
            "feed_slug": "racing_hq",
            "feed_name": "Racing HQ with Dave Stanley",
            "cache_key": "podcast:racing_hq:ep1",
            "title": "Chris Waller runs through his strong team",
            "description": "Saturday runners preview.",
            "published_at": "2027-01-01T01:00:00+00:00",
            "state_scope": rhq["state_scope"],
            "saturday_state_metro": rhq["saturday_state_metro"],
            "national_saturday_metro": False,
            "has_transcript": False,
            "audio_url": "https://cdn.example/ep1.mp3",
            "lookback_hours": 72,
        },
        {
            "feed_slug": "racing_hq",
            "feed_name": "Racing HQ with Dave Stanley",
            "cache_key": "podcast:racing_hq:ep2",
            "title": "Bjorn Baker runs through his big team",
            "description": "Saturday runners preview.",
            "published_at": "2027-01-01T03:00:00+00:00",
            "state_scope": rhq["state_scope"],
            "saturday_state_metro": rhq["saturday_state_metro"],
            "national_saturday_metro": False,
            "has_transcript": False,
            "audio_url": "https://cdn.example/ep2.mp3",
            "lookback_hours": 72,
        },
    ]

    # NSW Saturday Metro gets at most 1 newest racing_hq episode (per-feed cap)
    nsw_sat = match_podcasts_to_meeting(
        episodes,
        "Randwick",
        cutoff_utc=cutoff,
        max_episodes=2,
        target_date_str="2027-01-02",
        state="NSW",
        tier="Metro",
    )
    assert [e["cache_key"] for e in nsw_sat] == ["podcast:racing_hq:ep2"]

    # Non-NSW Saturday Metro (VIC/QLD) and NSW Midweek get 0
    vic_sat = match_podcasts_to_meeting(
        episodes,
        "Flemington",
        cutoff_utc=cutoff,
        max_episodes=2,
        target_date_str="2027-01-02",
        state="VIC",
        tier="Metro",
    )
    assert vic_sat == []

    nsw_wed = match_podcasts_to_meeting(
        episodes,
        "Warwick Farm",
        cutoff_utc=datetime(2027, 1, 6, 1, 0, tzinfo=timezone.utc),
        max_episodes=2,
        target_date_str="2027-01-06",
        state="NSW",
        tier="Metro",
    )
    assert nsw_wed == []
