from __future__ import annotations

import argparse
import math
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from pipeline.src.engine.scorer_23pt import NEUTRAL_SCORE, load_factor_weights_v1_2
from pipeline.src.firestore_client import FirestoreStore


def _softmax_stable(etas: List[float]) -> List[float]:
    m = max(etas)
    exps = [math.exp(max(-500.0, min(500.0, e - m))) for e in etas]
    s = sum(exps) or 1.0
    return [e / s for e in exps]


def _recompute_benter_v12(
    active_runners: List[Dict[str, Any]],
    a: float = 1.03,
    b: float = 0.24,
    center: float = 50.0,
    scale: float = 10.0,
) -> Tuple[List[float], List[float]]:
    raw_mkt = [
        (1.0 / float(r["live_win"])) if float(r.get("live_win") or 0.0) > 1.0 else 0.0
        for r in active_runners
    ]
    mkt_sum = sum(raw_mkt)
    pos_mkt = [p / mkt_sum for p in raw_mkt if p > 0.0] if mkt_sum > 0 else []
    fallback_p = max(1e-6, min(pos_mkt) * 0.5) if pos_mkt else 1e-4

    etas: List[float] = []
    for r, rm in zip(active_runners, raw_mkt):
        p_nv = (rm / mkt_sum) if (rm > 0.0 and mkt_sum > 0.0) else fallback_p
        comp = float(r.get("composite_score") if r.get("composite_score") is not None else center)
        eta = a * math.log(max(p_nv, 1e-12)) + b * ((comp - center) / scale)
        etas.append(eta)

    probs = _softmax_stable(etas)
    rps = [round(min(151.0, max(1.05, 1.0 / max(p, 1e-4))), 2) for p in probs]
    return probs, rps


def run_smoke_test(target_date: str = "2026-12-23") -> None:
    t0 = time.monotonic()
    store = FirestoreStore(dry_run=False)
    v12_cfg = load_factor_weights_v1_2()
    expected_w = {str(f["key"]): float(f["weight"]) for f in (v12_cfg.get("factors") or [])}

    meetings = store.query_by_field("meetings", "date", target_date)
    races = store.query_by_field("races", "date", target_date)
    settlements = store.query_by_field("settlements", "date", target_date)
    intel_docs = store.query_by_field("pre_race_intel", "date", target_date)

    race_by_id = {str(r.get("race_id") or r.get("_doc_id") or ""): r for r in races}
    race_settlements = sorted(
        [s for s in settlements if s.get("kind") == "race"],
        key=lambda x: (str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0)),
    )
    quaddie_settlements = [s for s in settlements if s.get("kind") == "quaddie"]

    print("=" * 110)
    print(f"TURFEDGE AU — STRICTLY READ-ONLY LIVE v1.2 SMOKE TEST ({target_date})")
    print("Guardrails: 0 Firestore writes | 0 code/weight edits | 0 public artifacts")
    print("=" * 110)

    print(f"\n### 1. {target_date} FIRESTORE INVENTORY")
    print(f"Meetings ({len(meetings)}): " + ", ".join(
        f"{m.get('display_name') or m.get('name')} ({m.get('state')}, {m.get('tier')}, status={m.get('status')}, quaddie={'YES' if m.get('quaddie_ticket') else 'NO'})"
        for m in sorted(meetings, key=lambda x: str(x.get("meeting_slug") or ""))
    ))
    status_cnt = Counter(str(r.get("status") or "UNKNOWN") for r in races)
    mv_race_cnt = Counter(str(r.get("model_version") or "MISSING") for r in races)
    pm_race_cnt = Counter(str(r.get("pricing_mode") or "MISSING") for r in races)
    pre_jump_cnt = sum(1 for r in races if r.get("pre_jump_analyzed"))
    locked_cnt = sum(
        1 for r in races
        if (r.get("scored_runners") or []) and all(bool(sr.get("locked_audit_23pt")) for sr in r.get("scored_runners") or [] if not sr.get("is_scratched"))
    )
    print(
        f"Races ({len(races)}): statuses={dict(status_cnt)} | pre_jump_analyzed={pre_jump_cnt}/{len(races)} | "
        f"locked_audit_23pt={locked_cnt}/{len(races)} | model_version={dict(mv_race_cnt)} | pricing_mode={dict(pm_race_cnt)}"
    )
    print(f"Settlements ({len(settlements)}): {len(race_settlements)} race(s) settled, {len(quaddie_settlements)} quaddie(s) settled")
    print(f"pre_race_intel docs ({len(intel_docs)}): " + ", ".join(
        f"{d.get('doc_type') or d.get('kind') or d.get('_doc_id')}:{d.get('meeting_slug') or d.get('video_id') or d.get('guid') or ''}"
        for d in intel_docs[:12]
    ))

    # Check ALL 39 races for #1 > $15 skip rule (both settled and upcoming)
    all_max15_triggers: List[str] = []
    all_v12_srm_nonempty = 0
    for r in sorted(races, key=lambda x: (str(x.get("meeting_slug") or ""), int(x.get("race_number") or 0))):
        if r.get("srm_combos"):
            all_v12_srm_nonempty += 1
        srs = [sr for sr in (r.get("scored_runners") or []) if not sr.get("is_scratched")]
        if not srs:
            continue
        top1 = srs[0]
        lv1 = float(top1.get("live_win") or 0.0)
        ws = r.get("win_selection") or {}
        skip_r = str(r.get("win_skipped_reason") or (ws.get("skip_reason") if isinstance(ws, dict) else "") or "")
        if lv1 > 15.0 or "15" in skip_r or "MAX ODDS" in skip_r.upper():
            ws_rn = ws.get("runner_number") if isinstance(ws, dict) else None
            ws_skipped = ws.get("skipped") if isinstance(ws, dict) else None
            all_max15_triggers.append(
                f"{r.get('meeting_name')} R{r.get('race_number')}: #1=#{top1.get('runner_number')} {top1.get('name')} @${lv1:.2f} | "
                f"win_sel=#{ws_rn} skipped={ws_skipped} reason='{skip_r}' (settled={bool(r.get('settled'))})"
            )

    print(f"\nAll-card v1.2 SRM check: races with non-empty srm_combos = {all_v12_srm_nonempty}/{len(races)}")
    print(f"All-card #1 > $15 skip check ({len(all_max15_triggers)} trigger(s)):")
    if all_max15_triggers:
        for line in all_max15_triggers:
            print(f"  - {line}")
    else:
        print("  - N/A — no #1 > $15.00 across all 39 races today")

    # =========================================================================
    # SECTION 2: SETTLED 2026-12-23 RACES — DEEP v1.2 vs shadow_v1_0 AUDIT
    # =========================================================================
    print(f"\n### 2. SETTLED {target_date} RACES ({len(race_settlements)} RACES)")
    if not race_settlements:
        print("No settled races yet for this date.")
    else:
        weight_checks_ok = 0
        benter_checks_ok = 0
        max_p_diff_all = 0.0
        max_rp_diff_all = 0.0
        srm_retired_ok = 0
        shadow_present_ok = 0
        shadow_srm_present = 0
        passive_exotics_present = 0
        rank_diffs: List[str] = []

        # Passive field hygiene counters across active runners of settled races
        tot_runners = 0
        open_ok = 0
        lv_ok = 0
        tf_ok = 0
        mf_pop = 0
        sp_full_races = 0
        sp_partial_races = 0
        sp_missing_races = 0
        settled_locked_ok = 0

        print("| Race | State | v1.2 #1 (LV/RP) | v1.2 Win | Sh v1.0 #1 (LV/RP) | Sh Win | Flip? | v1.2 SRM | Sh SRM | Exotics (E/T/F4) | Benter max|dp|/|drp| | SP Cov |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|")

        sample_candidates: List[Tuple[bool, Dict[str, Any], Dict[str, Any], List[Dict[str, Any]], List[float], List[float]]] = []

        for s in race_settlements:
            rid = str(s.get("race_id") or s.get("settlement_id") or s.get("_doc_id") or "")
            r = race_by_id.get(rid) or {}
            lbl = f"{r.get('meeting_name') or s.get('meeting_slug')} R{r.get('race_number') or s.get('race_number')}"
            st = str(r.get("state") or s.get("state") or "?")

            scr_set = {int(x) for x in (r.get("scratched_numbers") or []) if x is not None}
            active = [
                sr for sr in (r.get("scored_runners") or [])
                if isinstance(sr, dict) and not sr.get("is_scratched") and int(sr.get("runner_number") or 0) not in scr_set
            ]
            has_locked = bool(active) and all(bool(sr.get("locked_audit_23pt")) for sr in active)
            if has_locked:
                settled_locked_ok += 1

            # Verify v1.2A weights inside audit_23pt
            w_ok = False
            if active:
                aud = (active[0].get("locked_audit_23pt") if has_locked else active[0].get("audit_23pt")) or []
                aud_w = {str(a.get("key")): float(a.get("weight") or 0.0) for a in aud if isinstance(a, dict) and a.get("key")}
                w_ok = (
                    abs(sum(aud_w.values()) - 100.0) < 0.05
                    and aud_w.get("gear_changes", -1) == 0.0
                    and aud_w.get("weight_claims", -1) == 0.0
                    and aud_w.get("trainer_jockey_commentary", -1) == 0.0
                    and abs(aud_w.get("jockey_form", -1) - 2.0) < 1e-6
                    and abs(aud_w.get("jockey_course_record", -1) - 2.5) < 1e-6
                )
            if w_ok:
                weight_checks_ok += 1

            # Recompute Benter log-pool probs & rated_price
            probs_re, rps_re = _recompute_benter_v12(active)
            max_dp = 0.0
            max_drp = 0.0
            for sr, p_re, rp_re in zip(active, probs_re, rps_re):
                p_st = float((sr.get("probabilities") or {}).get("win") or 0.0)
                rp_st = float(sr.get("rated_price") or 0.0)
                max_dp = max(max_dp, abs(p_re - p_st))
                max_drp = max(max_drp, abs(rp_re - rp_st))
            max_p_diff_all = max(max_p_diff_all, max_dp)
            max_rp_diff_all = max(max_rp_diff_all, max_drp)
            if max_dp <= 0.002 and max_drp <= 0.05:
                benter_checks_ok += 1

            # SRM & passive exotics check
            v12_srms = s.get("srm") or []
            if not (r.get("srm_combos") or []) and not v12_srms:
                srm_retired_ok += 1

            ex_flags = "/".join([
                "E" if isinstance(s.get("exacta"), dict) else "-",
                "T" if isinstance(s.get("trifecta"), dict) else "-",
                "F4" if isinstance(s.get("first4"), dict) else "-",
            ])
            if any(isinstance(s.get(k), dict) for k in ("exacta", "trifecta", "first4")):
                passive_exotics_present += 1

            # Shadow v1.0 check
            sh = s.get("shadow_v1_0")
            if isinstance(sh, dict):
                shadow_present_ok += 1
                sh_srms = sh.get("srm") or []
                if sh_srms:
                    shadow_srm_present += 1
            else:
                sh = {}
                sh_srms = []

            # Win & #1 diff
            w12 = s.get("win_all") if isinstance(s.get("win_all"), dict) else None
            w10 = sh.get("win_all") if isinstance(sh.get("win_all"), dict) else None
            top12 = active[0] if active else {}
            v12_rn = w12.get("runner_number") if w12 else top12.get("runner_number")
            v12_nm = w12.get("runner_name") if w12 else top12.get("name")
            v12_lv = float((w12.get("odds") if w12 else top12.get("live_win")) or 0.0)
            v12_rp = float(top12.get("rated_price") or 0.0)
            v12_res = (
                f"{'W' if w12.get('won') else ('VOID' if w12.get('void') else 'L')} ({float(w12.get('profit') or 0):+.2f})"
                if w12
                else f"SKIP({s.get('win_skipped_reason') or 'none'})"
            )

            sh_rn = sh.get("top_runner_number") or (w10.get("runner_number") if w10 else None)
            sh_nm = sh.get("top_runner_name") or (w10.get("runner_name") if w10 else "?")
            sh_lv = float((w10.get("odds") if w10 else sh.get("top_live_win")) or 0.0)
            sh_rp = float(sh.get("top_rated_price") or 0.0)
            sh_res = (
                f"{'W' if w10.get('won') else ('VOID' if w10.get('void') else 'L')} ({float(w10.get('profit') or 0):+.2f})"
                if w10
                else f"SKIP({sh.get('win_skipped_reason') or 'none'})"
            )
            flipped = bool(sh.get("rank_changed") or (v12_rn is not None and sh_rn is not None and int(v12_rn) != int(sh_rn)))
            if flipped:
                rank_diffs.append(
                    f"{lbl} ({st}): v1.2=#{v12_rn} {v12_nm} (@${v12_lv:.2f}, {v12_res}) vs v1.0=#{sh_rn} {sh_nm} (@${sh_lv:.2f}, {sh_res})"
                )

            # Passive field hygiene
            sp_map = r.get("final_sp_by_runner") or {}
            sp_hits = 0
            for sr in active:
                tot_runners += 1
                rn = int(sr.get("runner_number") or 0)
                if float(sr.get("opening_win") or 0.0) > 1.0:
                    open_ok += 1
                if float(sr.get("live_win") or 0.0) > 1.0:
                    lv_ok += 1
                if float(sr.get("top_fluc") or 0.0) > 1.0:
                    tf_ok += 1
                aud_l = (sr.get("locked_audit_23pt") if has_locked else sr.get("audit_23pt")) or []
                mf_it = next((a for a in aud_l if isinstance(a, dict) and a.get("key") == "market_fluc"), None)
                if isinstance(mf_it, dict) and bool(mf_it.get("populated", abs(float(mf_it.get("score", 5.0)) - 5.0) > 1e-6)):
                    mf_pop += 1
                sp_v = sp_map.get(str(rn)) or sp_map.get(rn) or sr.get("starting_price") or sr.get("sp")
                if sp_v is not None and float(sp_v or 0.0) > 1.0:
                    sp_hits += 1
            if active and sp_hits == len(active):
                sp_full_races += 1
            elif sp_hits > 0:
                sp_partial_races += 1
            else:
                sp_missing_races += 1

            print(
                f"| {lbl} | {st} | #{v12_rn} {v12_nm} (${v12_lv:.2f}/${v12_rp:.2f}) | {v12_res} | "
                f"#{sh_rn} {sh_nm} (${sh_lv:.2f}/${sh_rp:.2f}) | {sh_res} | {'YES' if flipped else 'no'} | "
                f"{len(v12_srms)} | {len(sh_srms)} | {ex_flags} | {max_dp:.4f} / ${max_drp:.2f} | {sp_hits}/{len(active)} |"
            )
            sample_candidates.append((flipped, r, s, active, probs_re, rps_re))

        print("\nSettled Summary Checks:")
        print(f"  - model_version=='v1.2' on race/settlement : {sum(1 for s in race_settlements if s.get('model_version')=='v1.2')}/{len(race_settlements)} settlements, {sum(1 for s in race_settlements if (race_by_id.get(str(s.get('race_id') or '')) or {}).get('model_version')=='v1.2')}/{len(race_settlements)} races")
        print(f"  - pricing_mode=='benter_log_pool' on race  : {sum(1 for s in race_settlements if (race_by_id.get(str(s.get('race_id') or '')) or {}).get('pricing_mode')=='benter_log_pool')}/{len(race_settlements)}")
        print(f"  - v1.2A Surgical weights verified          : {weight_checks_ok}/{len(race_settlements)} (gear=0, wt=0, cmt=0, jform=2.0, jcourse=2.5, sum=100%)")
        print(f"  - Benter recompute parity                  : {benter_checks_ok}/{len(race_settlements)} (max |dp|={max_p_diff_all:.5f}, max |dRP|=${max_rp_diff_all:.2f})")
        print(f"  - SRMs retired (v1.2 srm==[])              : {srm_retired_ok}/{len(race_settlements)}")
        print(f"  - Passive exotics settled quietly          : {passive_exotics_present}/{len(race_settlements)} (quaddies settled: {len(quaddie_settlements)})")
        print(f"  - shadow_v1_0 present / has legacy SRMs    : {shadow_present_ok}/{len(race_settlements)} present, {shadow_srm_present}/{len(race_settlements)} with legacy SRMs")
        print(f"  - locked_audit_23pt present                : {settled_locked_ok}/{len(race_settlements)}")
        print(
            f"  - Field hygiene ({tot_runners} active runners): opening_win={open_ok}/{tot_runners} ({open_ok/max(1,tot_runners)*100:.1f}%), "
            f"live_win={lv_ok}/{tot_runners} ({lv_ok/max(1,tot_runners)*100:.1f}%), top_fluc={tf_ok}/{tot_runners} ({tf_ok/max(1,tot_runners)*100:.1f}%), "
            f"#25 market_fluc pop={mf_pop}/{tot_runners} ({mf_pop/max(1,tot_runners)*100:.1f}%)"
        )
        print(f"  - final_sp_by_runner coverage              : {sp_full_races} full / {sp_partial_races} partial / {sp_missing_races} missing (of {len(race_settlements)} settled races)")
        print(f"  - v1.2 vs shadow_v1_0 #1 flips today ({len(rank_diffs)}):")
        for dline in rank_diffs:
            print(f"      * {dline}")

        # Print 2 detailed sample races (prefer 1 flip + 1 non-flip or first 2)
        sample_candidates.sort(key=lambda t: (not t[0], str(t[1].get("state") not in {"VIC", "NSW", "QLD", "WA", "SA"})))
        print("\n### 3. TWO SAMPLE SETTLED RACES IN DETAIL (Benter Parity & Shadow Isolation)")
        for idx, (flipped, r, s, active, probs_re, rps_re) in enumerate(sample_candidates[:2], start=1):
            sh = s.get("shadow_v1_0") or {}
            print(
                f"\n#### Sample {idx}: {r.get('meeting_name')} R{r.get('race_number')} ({r.get('state')}, {r.get('date')}) | "
                f"model={r.get('model_version')}/{s.get('model_version')} | pricing={r.get('pricing_mode')} | "
                f"passive_exotics={r.get('passive_exotics')}/{s.get('passive_exotics')} | srm_combos={len(r.get('srm_combos') or [])} | "
                f"shadow_pricing={sh.get('pricing_mode')} | shadow_srms={len(sh.get('srm') or [])}"
            )
            print("| Rank | # | Runner | Open | Live | TopFluc | SP | #25 | Comp | Stored p / RP | Recomp p / RP |")
            print("|---:|---:|---|---:|---:|---:|---:|---:|---:|---|---|")
            sp_map = r.get("final_sp_by_runner") or {}
            for sr, p_re, rp_re in zip(active, probs_re, rps_re):
                rn = int(sr.get("runner_number") or 0)
                aud_l = sr.get("locked_audit_23pt") or sr.get("audit_23pt") or []
                mf_it = next((a for a in aud_l if isinstance(a, dict) and a.get("key") == "market_fluc"), {})
                sp_v = sp_map.get(str(rn)) or sp_map.get(rn) or sr.get("starting_price")
                sp_str = f"${float(sp_v):.2f}" if sp_v else "—"
                tf_v = sr.get("top_fluc")
                tf_str = f"${float(tf_v):.2f}" if tf_v else "—"
                op_v = sr.get("opening_win")
                op_str = f"${float(op_v):.2f}" if op_v else "—"
                print(
                    f"| {sr.get('rank')} | #{rn} | {sr.get('name')} | {op_str} | ${float(sr.get('live_win') or 0):.2f} | "
                    f"{tf_str} | {sp_str} | {float(mf_it.get('score', 5.0)):.1f} | {float(sr.get('composite_score') or 0):.2f} | "
                    f"{float((sr.get('probabilities') or {}).get('win') or 0):.4f} / ${float(sr.get('rated_price') or 0):.2f} | "
                    f"{p_re:.4f} / ${rp_re:.2f} |"
                )

    # =========================================================================
    # SECTION 4: HISTORICAL ERA ROUTING INTEGRITY (2026-11-25 -> 2026-12-23)
    # =========================================================================
    print("\n### 4. HISTORICAL ERA ROUTING INTEGRITY (ALL SETTLEMENTS)")
    all_setts = store.list_collection("settlements", limit=5000)
    era_mv: Dict[str, Counter] = {
        "<2026-12-06 (v1.0 era)": Counter(),
        "2026-12-06..2026-12-21 (v1.1 Retired era)": Counter(),
        ">=2026-12-22 (v1.2 Benter era)": Counter(),
    }
    for s in all_setts:
        d = str(s.get("date") or "")[:10]
        mv = str(s.get("model_version") or "UNSET(date-routed)")
        if d < "2026-12-06":
            era_mv["<2026-12-06 (v1.0 era)"][mv] += 1
        elif d <= "2026-12-21":
            era_mv["2026-12-06..2026-12-21 (v1.1 Retired era)"][mv] += 1
        else:
            era_mv[">=2026-12-22 (v1.2 Benter era)"][mv] += 1
    for era, cnt in era_mv.items():
        print(f"  - {era:<42}: {dict(cnt)}")

    print(f"\nElapsed: {time.monotonic() - t0:.2f}s | 0 Firestore writes.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Strictly read-only live v1.2 smoke test.")
    parser.add_argument("--date", default="2026-12-23")
    args = parser.parse_args()
    run_smoke_test(target_date=args.date)


if __name__ == "__main__":
    main()
