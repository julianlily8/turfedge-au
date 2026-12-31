from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from pipeline.src.engine.gemini_batch import GeminiBatchAnalyzer
from pipeline.src.sources.podcast_feed import PodcastFeedDiscovery, download_podcast_audio


def main() -> None:
    """
    Zero-Firestore-write smoke test proving MP3 download -> Gemini Files API upload ->
    extraction -> remote Gemini file deletion -> local temp MP3 cleanup leaves
    0 remote Gemini files and 0 local temp MP3 files behind.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    ps = PodcastFeedDiscovery()
    eps, _ = ps.fetch_recent_episodes(now_utc=datetime.now(timezone.utc), lookback_hours=168.0)
    rhq = [
        e for e in eps
        if "racing hq" in (e.get("feed_name") or "").lower() and e.get("audio_url") and not e.get("has_transcript")
    ]
    if not rhq:
        rhq = [e for e in eps if e.get("audio_url") and not e.get("has_transcript")]
    if not rhq:
        raise RuntimeError("No MP3-only podcast episodes found in RSS lookback window.")

    # Pick the shortest MP3 episode to keep runtime & token usage minimal
    ep = sorted(rhq, key=lambda x: int(x.get("duration_sec") or 999999))[0]
    tmp_dir = Path(tempfile.mkdtemp(prefix="mp3_cleanup_smoke_"))
    tmp_mp3 = tmp_dir / "sample_episode.mp3"

    t0 = time.monotonic()
    dl = download_podcast_audio(ep["audio_url"], tmp_mp3, timeout=90.0)
    dl_sec = round(time.monotonic() - t0, 2)
    dl_bytes = tmp_mp3.stat().st_size if dl and tmp_mp3.exists() else 0

    result = {
        "feed_name": ep.get("feed_name"),
        "title": ep.get("title"),
        "duration_sec": ep.get("duration_sec"),
        "download_ok": bool(dl and dl_bytes > 0),
        "download_bytes": dl_bytes,
        "download_seconds": dl_sec,
        "gemini_tested": False,
        "remote_files_before": None,
        "remote_files_after": None,
        "local_temp_files_after": None,
    }

    if api_key and dl and dl_bytes > 0:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=120_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        remote_before = list(client.files.list())
        result["remote_files_before"] = len(remote_before)

        # Clean up our test probe MP3 first so extract_podcast_runner_sentiments exercises its OWN
        # full download -> upload -> extract -> delete remote -> unlink local lifecycle end-to-end!
        tmp_mp3.unlink(missing_ok=True)
        analyzer = GeminiBatchAnalyzer(api_key=api_key, min_spacing_seconds=10.0)
        sentiments, keys, diag = analyzer.extract_podcast_runner_sentiments(
            meeting_name="Royal Randwick",
            episode_records=[ep],
            runner_names=["Joliestar", "Sunshineinmypocket", "Bohemian Angel", "Accredited"],
            already_extracted_keys=[],
            max_episodes=1,
        )
        remote_after = list(client.files.list())
        result["gemini_tested"] = True
        result["extracted_keys"] = keys
        result["extracted_runner_count"] = len(sentiments)
        result["extractor_diag"] = diag
        result["remote_files_after"] = len(remote_after)
    else:
        tmp_mp3.unlink(missing_ok=True)

    # Confirm 0 temp MP3 files remain
    leftovers = list(tmp_dir.glob("*")) + list(Path(tempfile.gettempdir()).glob("turfedge_pod_*.mp3"))
    result["local_temp_files_after"] = len(leftovers)
    try:
        tmp_dir.rmdir()
    except OSError:
        pass
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
