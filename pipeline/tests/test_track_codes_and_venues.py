from __future__ import annotations

import json
import logging
from pathlib import Path

from pipeline.scripts.audit_v20_e2e import run_e2e_audit_from_docs
from pipeline.src.sources.racing_australia import parse_ra_form_html
from pipeline.src.utils.venues import (
    AU_TRACK_CODES,
    INTL_TRACK_CODES,
    expand_track_codes_in_prose,
    is_known_track_code,
    resolve_track_name,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_JSON_PATH = REPO_ROOT / "pipeline" / "config" / "track_codes.json"
WEB_JSON_PATH = REPO_ROOT / "web" / "src" / "lib" / "trackCodes.json"


def test_python_and_web_track_codes_json_exact_parity() -> None:
    py_bytes = PY_JSON_PATH.read_bytes()
    web_bytes = WEB_JSON_PATH.read_bytes()
    assert py_bytes == web_bytes
    py_data = json.loads(py_bytes.decode("utf-8"))
    web_data = json.loads(web_bytes.decode("utf-8"))
    assert py_data == web_data
    assert len(AU_TRACK_CODES) >= 295
    assert sum(len(v) for v in INTL_TRACK_CODES.values()) >= 155


def test_canonical_au_and_collision_safe_intl_resolution() -> None:
    # Verified AU metro, provincial, country, and picnic codes
    assert resolve_track_name("HEAL") == "Healesville"
    assert resolve_track_name("CLAC") == "Colac"
    assert resolve_track_name("BALN") == "Balnarring"
    assert resolve_track_name("OAKB") == "Oakbank"
    assert resolve_track_name("CAUH") == "Caulfield Heath"
    assert resolve_track_name("SANH") == "Sandown Hillside"
    assert resolve_track_name("SANL") == "Sandown Lakeside"
    assert resolve_track_name("TWBI") == "Toowoomba Inner"
    assert resolve_track_name("SBYN") == "Strathalbyn"
    assert resolve_track_name("BORD") == "Bordertown"
    # Cycle 29.5 verified AU + HK/NZ codes
    assert resolve_track_name("ACT") == "Canberra Acton"
    assert resolve_track_name("CSNO") == "Casino"
    assert resolve_track_name("GEES") == "Geelong Synthetic"
    assert resolve_track_name("CDNA") == "Ceduna"
    assert resolve_track_name("BVLE") == "Bowraville"
    assert resolve_track_name("WRRN") == "Warren"
    assert resolve_track_name("HAY") == "Hay"
    assert resolve_track_name("MOUL") == "Moulamein"
    assert resolve_track_name("EIDS") == "Eidsvold"
    assert resolve_track_name("BOMB") == "Bombala"
    assert resolve_track_name("SHTN") == "Sha Tin"
    assert resolve_track_name("SHTN (HK)") == "Sha Tin"
    assert resolve_track_name("HVLY") == "Happy Valley"
    assert resolve_track_name("HVLY (HK)") == "Happy Valley"
    assert resolve_track_name("TAUH") == "Tauherenikau"
    assert resolve_track_name("WGUI") == "Whanganui"
    # Cycle 30 final 8 verified AU + FR/GB/IRE codes
    assert resolve_track_name("LDOR") == "Landor"
    assert resolve_track_name("WMAI") == "Woolamai"
    assert resolve_track_name("TALM") == "Talmoi"
    assert resolve_track_name("BLUF") == "Bluff"
    assert resolve_track_name("LTDB") == "La Teste-de-Buch"
    assert resolve_track_name("LTDB (FR)") == "La Teste-de-Buch"
    assert resolve_track_name("RIPN") == "Ripon"
    assert resolve_track_name("RIPN (GB)") == "Ripon"
    assert resolve_track_name("FAIR (IRE)") == "Fairyhouse"
    assert resolve_track_name("BALL") == "Ballinrobe"
    assert resolve_track_name("BALL (IRE)") == "Ballinrobe"
    # Unconfirmed CARR stays unmapped
    assert resolve_track_name("CARR") == "CARR"
    assert not is_known_track_code("CARR")
    # Country-aware check recognizes FAIR when country=IRE
    assert is_known_track_code("FAIR", "IRE")
    assert not is_known_track_code("FAIR")

    # Collision safety: AU ALWAYS wins without overseas country context
    assert resolve_track_name("ASCT") == "Ascot"
    assert resolve_track_name("KEMP") == "Kempsey"
    assert resolve_track_name("WANG") == "Wangaratta"
    assert resolve_track_name("SAND") == "Sandown"

    # Explicit overseas country (argument or suffix) resolves to exact international track
    assert resolve_track_name("KEMP", country="GB") == "Kempton Park"
    assert resolve_track_name("KEMP (UK)") == "Kempton Park"
    assert resolve_track_name("BORD (FR)") == "Bordeaux-Le Bouscat"
    assert resolve_track_name("WANG (NZ)") == "Wanganui"
    assert resolve_track_name("ASCT (GB)") == "Ascot"
    assert resolve_track_name("ST (HK)") == "Sha Tin"
    assert resolve_track_name("HV", country="HK") == "Happy Valley"
    assert resolve_track_name("SA (USA)") == "Santa Anita"
    assert resolve_track_name("LONG (FR)") == "Longchamp"
    assert resolve_track_name("ELLS") == "Ellerslie"
    assert resolve_track_name("TOKY") == "Tokyo"
    assert resolve_track_name("CHUR") == "Churchill Downs"
    assert resolve_track_name("MEYD") == "Meydan"

    # Short / ambiguous overseas codes without country pass through safely
    assert resolve_track_name("ST") == "ST"
    assert resolve_track_name("HV") == "HV"
    assert resolve_track_name("FAIR") == "FAIR"
    assert resolve_track_name("FAIR (IRE)") == "Fairyhouse"
    assert resolve_track_name("FAIR (USA)") == "Fair Grounds"
    assert resolve_track_name("FAIR (SAF)") == "Fairview"


def test_prose_expansion_preserves_normal_english_words() -> None:
    prose = "GOOD LONG FAIR RUN DOWN HOME TOWN WELL IN ST AND SA SALE AFTER BATH."
    assert expand_track_codes_in_prose(prose) == prose
    prose_c295 = "ACT fast in ACT to HAY a BOMB or BALL before the act, hay, bomb, and ball run."
    assert expand_track_codes_in_prose(prose_c295) == prose_c295
    assert expand_track_codes_in_prose("Sharp HEAL win after placing at CLAC and OAKB.") == (
        "Sharp Healesville win after placing at Colac and Oakbank."
    )


def test_ra_parser_and_audit_report_log_unmapped_track_codes(caplog) -> None:
    assert is_known_track_code("HEAL")
    assert is_known_track_code("CLAC")
    assert is_known_track_code("ELLS")
    assert not is_known_track_code("ZZZZ")

    html = """
    <span class="raceNum">Race 1</span>
    <table class="horse-form-table">
      <span class="horse-number">1</span>
      <span class="horse-name">Country Sprinter</span>
      <table class="horse-last-start">
        <tr class="OddRow">
          <td class="Pos">1 of 8</td>
          <td class="remain">HEAL 12Dec26 1200m Good4 MDN $15,000 58.0kg Barrier 2 $3.50</td>
        </tr>
        <tr class="EvenRow">
          <td class="Pos">3 of 9</td>
          <td class="remain">ZZZZ 01Dec26 1100m Soft5 CL1 $20,000 57.5kg Barrier 4 $8.00</td>
        </tr>
        <tr class="OddRow">
          <td class="Pos">5 of 10</td>
          <td class="remain">ZZZZ 18Nov26 1000m Good4 BM58 $20,000 57.0kg Barrier 1 $9.00</td>
        </tr>
      </table>
    </table>
    """
    with caplog.at_level(logging.WARNING):
        parsed = parse_ra_form_html(html, "2027-01-02")

    assert parsed["unmapped_track_codes"] == ["ZZZZ"]
    assert any("unmapped_track_codes=1" in rec.message and "ZZZZ" in rec.message for rec in caplog.records)

    # Read-only audit_v20_e2e.py reports distinct unmapped recent_history track codes
    race_doc = {
        "race_id": "2027-01-02_test_r1",
        "date": "2027-01-02",
        "meeting_slug": "test",
        "meeting_name": "Test",
        "race_number": 1,
        "scored_runners": [
            {
                "runner_number": 1,
                "name": "Country Sprinter",
                "is_scratched": False,
                "live_win": 3.5,
                "rated_price": 3.2,
                "composite_score": 70.0,
                "probabilities": {"win": 0.31},
                "recent_history": [
                    {"type": "race", "date": "2026-12-12", "track": "HEAL"},
                    {"type": "race", "date": "2026-12-01", "track": "CLAC"},
                    {"type": "race", "date": "2026-11-28", "track": "FAIR", "country": "IRE"},
                    {"type": "race", "date": "2026-11-20", "track": "ZZZZ", "distance": 1200, "race_class": "BM58", "country": "AU"},
                    {"type": "race", "date": "2026-11-05", "track": "ZZZZ", "distance": 1000, "race_class": "CL1"},
                    {"type": "race", "date": "2026-10-15", "track": "XYZZ", "dist": 1400, "class_raw": "MDN", "country": "NZ"},
                ],
            }
        ],
    }
    report = run_e2e_audit_from_docs([], [race_doc], [], v20_date="2027-01-02")
    unmapped = report["5_root_cause_dumps"]["unmapped_track_codes"]
    assert unmapped["recent_starts_scanned"] == 6
    assert unmapped["distinct_unmapped_count"] == 2
    assert unmapped["total_unmapped_rows"] == 3
    assert unmapped["codes"] == {"ZZZZ": 2, "XYZZ": 1}
    assert unmapped["samples"]["ZZZZ"] == {
        "horse": "Country Sprinter",
        "date": "2026-11-20",
        "dist": 1200,
        "race_class": "BM58",
        "country": "AU",
    }
    assert unmapped["samples"]["XYZZ"] == {
        "horse": "Country Sprinter",
        "date": "2026-10-15",
        "dist": 1400,
        "race_class": "MDN",
        "country": "NZ",
    }
