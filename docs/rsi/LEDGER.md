# Formline RSI Program Ledger

Immutable record of Recursive Self-Improvement (RSI) cycles for Formline (`julianlily8/turfedge-au`).
Every cycle starts from a measured baseline, tests one bounded hypothesis against explicit acceptance gates, and records a final decision (`BASELINE`, `PENDING_REVIEW`, `KEEP`, `REVERT`, or `DEFER`).

---

## Cycle Ledger

| Cycle | Date (AEDT) | Commit | Target / Hypothesis | Scope | Key Metrics (Before → After) | Tests & Build | Decision |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **1** | 2027-01-01 | `d21bb8e` | **Read-Only Baseline Audit & Opportunity Radar** (`pre_audit_fix_20261230_full.json.gz`, `981` settled / `182` `v1.2 Live`, `2026-11-25..2026-12-30`) | Read-only | Model: All LL `0.27903` (MktNV `0.27938`), `v1.2 Live` LL `0.28534` (MktNV `0.28461`), Top1 `35.3%` / `30.8%`, Win(All) Live ROI `-11.7%` / `-21.4%`, BSP ROI `+1.1%` (`n=873`) / `-9.9%` (`n=104`). Ops/UI: CI `100/100` green, Gemini preview pass `~65%` (`2027-01-01`), Web initial JS `1,496.8 KB` raw (`385.2 KB` gz) single chunk, CSS `51.4 KB` (`9.3 KB` gz). | `78` pytest / `91` Vitest / `tsc` + `vite` clean | `BASELINE` |
| **2** | 2027-01-01 | `feb5843` | **OPP-01: Frontend Bundle Splitting + Drawer/View Hygiene** (`React.lazy` non-default tabs + Rollup `manualChunks`; `cleanEditorialBlurb` in `RunnerAuditDrawer` + track-code-before-titlecase fix; `normalizeApostropheCasing` across 4 Today/Results views) | `web/` + `docs/rsi/LEDGER.md` | Eager initial JS: `1,496.8 KB` raw (`385.2 KB` gz) → **`804.08 KB` raw (`216.62 KB` gz)** (`-46.3%` raw / `-43.8%` gz); Entry chunk `index-*.js`: `1,496.8 KB` → **`214.76 KB` raw (`58.73 KB` gz)**; `vendor-charts` (`429.54 KB` raw / `114.87 KB` gz): Eager → **Strictly Lazy**; Rollup circular & `>500 KB` warnings: `1` → **`0`**; Drawer `ai_note` cleanup + 4 Today/Results apostrophe casing: un-normalized → **cleaned & unit-tested**. | `78/78` pytest / `93/93` Vitest (`+2`) / `tsc` + `vite` clean (`0` warnings) | `KEEP` |
| **3** | 2027-01-01 | `local (uncommitted on feb5843)` | **OPP-02: Lift Gemini Preview Pass Rate Without Weakening Guards** (Fact-card `sex_pronouns` / `do_not_call_consistent` / `is_top_selection` + tightened prompt + safe pre-validation normalizer for `rounds out` → `completes` & unambiguous horse gender parity + `previews_repaired` telemetry; `0` extra API calls) | `pipeline/src/engine/gemini_batch.py`, `pipeline/tests/test_engine.py`, `docs/rsi/LEDGER.md` | Logged baseline across 12 runs (`95` previews): `81/95` (`85.3%`) overall, `24/33` (`72.7%`) on `d21bb8e`/`feb5843` (`14` rejected total: `6` `rounds out`, `4` `false_consistent_claim`, `2` `gender_pronoun_mismatch`, `2` `top_pick_cue_on_non_top1`). Offline replay of safe pre-validation normalizer alone (zero validator changes, zero extra calls): recovers **`8/14` (`57.1%`)** overall (`81/95 → 89/95`, `93.7%`) and **`4/9` (`44.4%`)** on `d21bb8e` (`24/33 → 28/33`, `84.8%`), while preserving 100% rejection of semantic violations (`false_consistent`, `top_pick_cue_on_non_top1`, ambiguous jockey pronouns). Live prompt gain to be measured post-merge via dry-run `refresh-race-previews.yml`. | `79/79` pytest (`+1` replay/telemetry test) / `0` validator guards weakened | `KEEP` |

---

## Rejected / Deferred Hypotheses

- **`OPP-06` — Factor Weight Re-Tuning / Pruning (`factor_weights.json` / `benter_log_pool` re-fit):** **DEFERRED** until `n >= 400` genuinely out-of-sample `v1.2 Live` settled races accumulate (`2026-12-23+`; current baseline `n = 182`). Two statistical guardrails enforce this deferral:
  1. **Univariate `r` caveat:** Zero or low univariate correlation with finish/win outcome does not invalidate race-level or interacted context factors (e.g., track bias, pace pressure, weather/wind interactions, or class/condition modifiers) whose signal emerges conditionally inside the joint model.
  2. **In-sample overfitting caution:** The backdated `n = 799` ledger (`2026-11-25..2026-12-22`) was already inspected during `v1.2A` design and full-history Pass B / audit remediation; re-fitting weights on it risks overfitting historical noise rather than improving forward `v1.2` out-of-sample log-loss.
