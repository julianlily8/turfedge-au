from __future__ import annotations

import ast
import logging
from pathlib import Path

from pipeline.src.engine import gemini_batch
from pipeline.src.jobs import backfill_factors_v2
from pipeline.src.sources import podcast_feed, racing_australia, youtube

PIPELINE_SRC_ROOT = Path(__file__).resolve().parents[1] / "src"


def test_ast_no_bare_except_or_broad_except_exception_pass_in_pipeline_src():
    """AST invariant: 0 bare `except:` and 0 broad `except Exception: pass` blocks under pipeline/src/."""
    violations = []
    for py_file in sorted(PIPELINE_SRC_ROOT.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if node.type is None:
                violations.append(f"{py_file.relative_to(PIPELINE_SRC_ROOT)}:{node.lineno} bare except:")
                continue
            exc_name = ast.unparse(node.type)
            is_pass_only = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
            if exc_name in ("Exception", "BaseException") and is_pass_only:
                violations.append(
                    f"{py_file.relative_to(PIPELINE_SRC_ROOT)}:{node.lineno} broad `except {exc_name}: pass`"
                )
    assert violations == [], f"Found silent bare/broad except violations: {violations}"


def test_patched_handlers_log_and_preserve_safe_fallbacks(tmp_path: Path, monkeypatch, caplog):
    """Representative patched handlers emit structured logs on failure while preserving exact fallback returns."""
    # 1. racing_australia._extract_ra_row_details -> DEBUG log + safe partial dict return
    class _BrokenRegex:
        def search(self, _text):
            raise RuntimeError("simulated regex error")

    monkeypatch.setattr(racing_australia, "_RACE_PRIZE_RE", _BrokenRegex())
    with caplog.at_level(logging.DEBUG, logger="pipeline.src.sources.racing_australia"):
        out = racing_australia._extract_ra_row_details("FLEM $80,000 57.5kg", is_trial=False)
    assert out == {}
    assert any("RA row detail parse fallback" in r.message for r in caplog.records)

    # 2. podcast_feed.clean_podcast_transcript_text -> DEBUG log + raw-text fallback on broken JSON
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="pipeline.src.sources.podcast_feed"):
        txt = podcast_feed.clean_podcast_transcript_text("{not-valid-json hello racing", content_type="application/json")
    assert "hello racing" in txt
    assert any("Podcast transcript JSON parse fallback" in r.message for r in caplog.records)

    # 3. youtube._parse_timedtext_xml -> DEBUG log + "" fallback on malformed XML
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="pipeline.src.sources.youtube"):
        xml_out = youtube._parse_timedtext_xml("<transcript><text>unclosed")
    assert xml_out == ""
    assert any("YouTube timedtext XML parse failed" in r.message for r in caplog.records)

    # 4. gemini_batch.sanitize_race_preview -> DEBUG log + None fallback on unexpected error
    caplog.clear()
    monkeypatch.setattr(gemini_batch, "_JARGON_BLOCK_RE", _BrokenRegex())
    with caplog.at_level(logging.DEBUG, logger="pipeline.src.engine.gemini_batch"):
        san = gemini_batch.sanitize_race_preview(
            "#1 Alpha arrives off a sharp victory at Flemington and draws cleanly in gate two."
        )
    assert san is None
    assert any("sanitize_race_preview failed" in r.message for r in caplog.records)

    # 5. backfill_factors_v2._load_checkpoint -> WARNING log + fresh default dict on corrupted JSON
    caplog.clear()
    bad_ckpt = tmp_path / "bad_ckpt.json"
    bad_ckpt.write_text("{corrupt", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="pipeline.src.jobs.backfill_factors_v2"):
        ckpt = backfill_factors_v2._load_checkpoint(bad_ckpt)
    assert isinstance(ckpt, dict) and ckpt.get("ra_forms") == {}
    assert any("Could not load backfill checkpoint" in r.message for r in caplog.records)
