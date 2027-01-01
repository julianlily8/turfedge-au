import { describe, it, expect } from 'vitest';
import {
  MODEL_SIGNIFICANCE_TARGET,
  buildModelVerdictSentence,
  computeCalibrationReport,
  computeDataHygiene,
  computeFactorHealth,
  computeFlippedAvgWinOdds,
  computeShadowHeadToHead,
  formatFlippedOddsSummary,
  hasSavedShadowBackup,
  normalizeFactorLabel,
  type FlippedRaceRow,
} from './modelDiagnostics';
import type { RaceDoc, SettlementDoc, SettledWinBet } from './types';

function makeWin(overrides: Partial<SettledWinBet> = {}): SettledWinBet {
  return {
    category: 'win_all',
    runner_number: 1,
    runner_name: 'Alpha',
    stake: 10,
    won: false,
    void: false,
    scratched: false,
    finish_position: 2,
    settled_odds: 3.0,
    tote_sp: 3.0,
    live_price: 3.2,
    rated_price: 3.0,
    return: 0,
    profit: -10,
    is_value_overlay: false,
    fluc_direction: 'Steady',
    fluc_pct: 0,
    ...overrides,
  };
}

function makeSettlement(overrides: Partial<SettlementDoc> = {}): SettlementDoc {
  return {
    settlement_id: 's-1',
    kind: 'race',
    model_version: 'v1.2',
    race_id: 'r-1',
    date: '2026-12-26',
    meeting_slug: 'sandown',
    meeting_name: 'Sandown',
    tier: 'Metro',
    race_number: 1,
    race_name: 'Test Race',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    distance: 1200,
    distance_band: 'Sprint',
    fluc_direction: 'Steady',
    win_all: makeWin(),
    ...overrides,
  };
}

describe('modelDiagnostics', () => {
  it('computes calibration bins, ECE, Log-Loss, Brier, and low-sample markers accurately', () => {
    // 10 races at rated_price 2.5 (p = 40% -> 40%+ bin), 4 winners -> actual 40% == predicted 40% -> ECE = 0%!
    const docs: SettlementDoc[] = Array.from({ length: 10 }, (_, i) =>
      makeSettlement({
        settlement_id: `cal-${i}`,
        race_number: i + 1,
        win_all: makeWin({
          rated_price: 2.5,
          won: i < 4,
          return: i < 4 ? 25 : 0,
          profit: i < 4 ? 15 : -10,
        }),
      })
    );

    const cal = computeCalibrationReport(docs, { mode: 'top_picks' });
    expect(cal.sampleCount).toBe(10);
    expect(cal.totalWins).toBe(4);
    expect(cal.ecePct).toBeCloseTo(0, 1);
    expect(cal.logLoss).not.toBeNull();
    expect(cal.brier).not.toBeNull();

    const bin40 = cal.bins.find((b) => b.key === '40+')!;
    expect(bin40.count).toBe(10);
    expect(bin40.isLowSample).toBe(false);
    expect(bin40.actualWinPct).toBe(40);

    const bin0 = cal.bins.find((b) => b.key === '0-10')!;
    expect(bin0.count).toBe(0);
    expect(bin0.isLowSample).toBe(true);
  });

  it('splits v1.2 vs shadow_v1_0 cleanly into All Paired, Shared Picks (apples-to-apples LL delta), and Flipped Picks', () => {
    const docs: SettlementDoc[] = [
      // Shared pick (#1 won): v1.2 rated $2.20 vs Legacy $3.50 -> v1.2 LL much lower (negative delta)
      makeSettlement({
        settlement_id: 'sh-1',
        race_number: 1,
        win_all: makeWin({ runner_number: 1, won: true, rated_price: 2.2, return: 25, profit: 15, betfair_bsp: 2.6 }),
        shadow_v1_0: {
          model_version: 'v1.0',
          win_all: makeWin({ runner_number: 1, won: true, rated_price: 3.5, return: 25, profit: 15 }),
        },
      }),
      // Flipped pick: v1.2 picked #6 Winner @ $6.00 (+$50), Legacy picked #9 Loser @ $5.00 (-$10)
      makeSettlement({
        settlement_id: 'sh-2',
        race_number: 2,
        win_all: makeWin({ runner_number: 6, runner_name: 'Winner Six', won: true, rated_price: 6.0, settled_odds: 6.0, return: 60, profit: 50 }),
        shadow_v1_0: {
          model_version: 'v1.0',
          win_all: makeWin({ runner_number: 9, runner_name: 'Loser Nine', won: false, rated_price: 5.0, settled_odds: 5.0, return: 0, profit: -10 }),
        },
      }),
    ];

    const h2h = computeShadowHeadToHead(docs);
    expect(h2h.pairedCount).toBe(2);
    expect(h2h.allPaired.v12.wins).toBe(2);
    expect(h2h.allPaired.v12.netProfit).toBe(65);
    expect(h2h.allPaired.legacy.wins).toBe(1);
    expect(h2h.allPaired.legacy.netProfit).toBe(5);

    // Agreed bucket strictly has 1 shared-pick race with negative (better) LL delta
    expect(h2h.agreed.count).toBe(1);
    expect(h2h.agreed.llDelta).not.toBeNull();
    expect(h2h.agreed.llDelta!).toBeLessThan(0);

    // Flipped bucket isolates the 1 disagreement where v1.2 won +$50 vs Legacy -$10
    expect(h2h.flipped.count).toBe(1);
    expect(h2h.flipped.v12.wins).toBe(1);
    expect(h2h.flipped.legacy.wins).toBe(0);
    expect(h2h.flipped.races[0].winnerSide).toBe('v1.2');
    expect(h2h.dualCurve).toHaveLength(2);

    // Populated real Betfair BSP computes Gross (pre-comm) AND Est. Net (2026 AU MBR 8% default / 10% NSW)
    expect(h2h.bspComparison.sampleCount).toBe(1);
    expect(h2h.bspComparison.netProfit).toBe(16); // Gross: $10 * 2.6 - $10 = +$16.00
    expect(h2h.bspComparison.estNetProfit).toBe(14.72); // Est. Net (8% AU MBR): ($2.6 - 1) * $10 * 0.92 = +$14.72
    expect(h2h.bspComparison.estNetPotPct).toBe(147.2);

    // NSW/ACT uses 10% MBR; explicit stored bsp_profit_net takes precedence
    const nswH2h = computeShadowHeadToHead([
      makeSettlement({
        settlement_id: 'sh-nsw',
        state: 'NSW',
        win_all: makeWin({ runner_number: 1, won: true, betfair_bsp: 2.6, bsp_profit: 16 }),
        shadow_v1_0: { model_version: 'v1.0', win_all: makeWin({ runner_number: 1, won: true }) },
      }),
    ]);
    expect(nswH2h.bspComparison.estNetProfit).toBe(14.4); // 16 * 0.90 = 14.40

    // Dynamic plain-English Verdict Banner reflects real counts and unified 400 target
    expect(MODEL_SIGNIFICANCE_TARGET).toBe(400);
    const verdict = buildModelVerdictSentence(h2h);
    expect(verdict).toContain('Across 2 paired races');
    expect(verdict).toContain('$60 ahead of the old one (+$65 vs. +$5)');
    expect(verdict).toContain('winning 1 of 1 race');
    expect(verdict).toContain('Early days (aim for 400+ races)');

    // Honest negative-P/L wording when BOTH models are negative (never "ahead")
    const negDocs: SettlementDoc[] = [
      makeSettlement({
        settlement_id: 'neg-1',
        race_number: 1,
        win_all: makeWin({ runner_number: 1, won: false, return: 0, profit: -10 }),
        shadow_v1_0: {
          model_version: 'v1.0',
          win_all: makeWin({ runner_number: 2, won: false, return: 0, profit: -10 }),
        },
      }),
      makeSettlement({
        settlement_id: 'neg-2',
        race_number: 2,
        win_all: makeWin({ runner_number: 3, won: true, return: 12, profit: 2 }),
        shadow_v1_0: {
          model_version: 'v1.0',
          win_all: makeWin({ runner_number: 4, won: false, return: 0, profit: -10 }),
        },
      }),
    ];
    const negVerdict = buildModelVerdictSentence(computeShadowHeadToHead(negDocs));
    expect(negVerdict).toContain('losing $12 less than the old one (-$8 vs. -$20)');
    expect(negVerdict).not.toContain('ahead');
  });

  it('normalizes all factor keys including injury_history and turf_press_intel into clean Title Case', () => {
    expect(normalizeFactorLabel('injury_history')).toBe('Injury History');
    expect(normalizeFactorLabel('turf_press_intel')).toBe('Turf Press Intel');
    expect(normalizeFactorLabel('some_future_factor')).toBe('Some Future Factor');

    const docs: SettlementDoc[] = [
      makeSettlement({
        settlement_id: 'casing-1',
        top_runner_factor_scores: { injury_history: 6.0, turf_press_intel: 5.8 },
        top_runner_factor_populated: { injury_history: true, turf_press_intel: true },
      }),
    ];
    const fh = computeFactorHealth(docs);
    expect(fh.factors.map((f) => f.label).sort()).toEqual(['Injury History', 'Turf Press Intel']);
  });

  it('flags constant factors (Evidently-style) and computes Data Hygiene percentages honestly', () => {
    const docs: SettlementDoc[] = Array.from({ length: 6 }, (_, i) =>
      makeSettlement({
        settlement_id: `fh-${i}`,
        race_number: i + 1,
        win_all: makeWin({
          won: i % 2 === 0,
          tote_sp: i < 4 ? 3.2 : undefined,
          betfair_bsp: undefined,
        }),
        shadow_v1_0: { model_version: 'v1.0', win_all: makeWin() },
        top_runner_factor_scores: {
          adjusted_sectionals: i % 2 === 0 ? 7.8 : 4.8,
          gear_changes: 5.0,
          youtube_transcripts: i < 2 ? 7.0 : 5.0,
        },
        top_runner_factor_populated: {
          adjusted_sectionals: true,
          gear_changes: true,
          youtube_transcripts: i < 2,
        },
      })
    );

    const fh = computeFactorHealth(docs);
    expect(fh.source).toBe('top_picks');
    const gear = fh.factors.find((f) => f.key === 'gear_changes')!;
    expect(gear.isConstant).toBe(true);
    const sec = fh.factors.find((f) => f.key === 'adjusted_sectionals')!;
    expect(sec.isConstant).toBe(false);
    expect(sec.winRateDeltaPp).toBe(100); // 100% high vs 0% low

    const hygiene = computeDataHygiene(docs);
    expect(hygiene.metrics.find((m) => m.key === 'tote_sp')?.pct).toBeCloseTo(66.7, 1);
    expect(hygiene.metrics.find((m) => m.key === 'betfair_bsp')?.pct).toBe(0);
    expect(hygiene.metrics.find((m) => m.key === 'betfair_bsp')?.note).toContain('0 / 6');
    expect(hygiene.metrics.find((m) => m.key === 'recent_history')?.status).toBe('deferred');
    expect(hygiene.versionCounts.v12).toBe(6);

    // When auditRaces are loaded, recent_history & #10 checks are strictly scoped to in-scope race_ids!
    const sampleAudit: RaceDoc[] = [
      {
        race_id: docs[0].race_id || docs[0].settlement_id, // in-scope!
        scored_runners: [
          { runner_number: 1, is_scratched: false, last_twenty_starts: '12x3', days_since_last_run: 14, recent_history: [] },
          { runner_number: 2, is_scratched: false, last_twenty_starts: '456', days_since_last_run: 0, recent_history: [] },
        ],
      } as unknown as RaceDoc,
      {
        race_id: 'out-of-scope-legacy', // MUST be excluded from v1.2 cohort telemetry!
        scored_runners: [
          { runner_number: 1, is_scratched: false, last_twenty_starts: '123', recent_history: [] },
        ],
      } as unknown as RaceDoc,
    ];
    const hygieneFull = computeDataHygiene(docs, sampleAudit);
    const rhMetric = hygieneFull.metrics.find((m) => m.key === 'recent_history');
    expect(rhMetric?.label).toBe('Recent History Rollout');
    expect(rhMetric?.total).toBe(2); // strictly in-scope (excludes out-of-scope-legacy)
    expect(rhMetric?.pct).toBe(0);
    expect(hygieneFull.metrics.find((m) => m.key === 'days_since_run')?.status).toBe('warn');
  });

  it('counts skipped (<$1.50) shadow_v1_0 records as backed up while rejecting missing or empty objects', () => {
    expect(hasSavedShadowBackup(undefined)).toBe(false);
    expect(hasSavedShadowBackup(null)).toBe(false);
    expect(hasSavedShadowBackup({})).toBe(false);
    expect(hasSavedShadowBackup({ model_version: 'v1.0', win_all: null })).toBe(false);
    expect(
      hasSavedShadowBackup({
        model_version: 'v1.0',
        win_all: null,
        win_skipped_reason: 'Skipped: Live odds $1.40 < $1.50 min (heavy odds-on)',
      })
    ).toBe(true);
    expect(hasSavedShadowBackup({ model_version: 'v1.0', win_all: makeWin() })).toBe(true);

    const docs: SettlementDoc[] = [
      makeSettlement({
        settlement_id: 'sb-1',
        shadow_v1_0: { model_version: 'v1.0', win_all: makeWin() },
      }),
      makeSettlement({
        settlement_id: 'sb-2',
        shadow_v1_0: {
          model_version: 'v1.0',
          win_all: null,
          win_skipped_reason: 'Skipped: Live odds $1.35 < $1.50 min (heavy odds-on)',
        },
      }),
      makeSettlement({
        settlement_id: 'sb-3',
        shadow_v1_0: {},
      }),
      makeSettlement({
        settlement_id: 'sb-4',
        shadow_v1_0: undefined,
      }),
    ];

    const hygiene = computeDataHygiene(docs);
    const shadowMetric = hygiene.metrics.find((m) => m.key === 'shadow_v1_0')!;
    expect(shadowMetric.populated).toBe(2);
    expect(shadowMetric.total).toBe(4);
    expect(shadowMetric.pct).toBe(50);
  });

  it('uses adaptive median-split fallback for clustered factors (>=6.0) while keeping constant factors as dash', () => {
    // 6 races where #13 jockey_form scores cluster 7.1..8.9 (all >= 6.0): top half wins 100%, bottom half wins 0%
    const scores = [7.1, 7.3, 7.5, 8.2, 8.5, 8.9];
    const docs: SettlementDoc[] = scores.map((jfScore, i) =>
      makeSettlement({
        settlement_id: `med-${i}`,
        race_number: i + 1,
        win_all: makeWin({ won: i >= 3, return: i >= 3 ? 30 : 0, profit: i >= 3 ? 20 : -10 }),
        top_runner_factor_scores: {
          jockey_form: jfScore,
          jockey_course_record: 5.0,
        },
        top_runner_factor_populated: {
          jockey_form: true,
          jockey_course_record: true,
        },
      })
    );

    const fh = computeFactorHealth(docs);
    const jf = fh.factors.find((f) => f.key === 'jockey_form')!;
    expect(jf.splitMethod).toBe('median');
    expect(jf.splitThreshold).toBe(7.85);
    expect(jf.highCount).toBe(3);
    expect(jf.lowCount).toBe(3);
    expect(jf.winRateDeltaPp).toBe(100);

    // Constant factor must NOT trigger median split and must stay null (—)
    const jcr = fh.factors.find((f) => f.key === 'jockey_course_record')!;
    expect(jcr.isConstant).toBe(true);
    expect(jcr.splitMethod).toBe('none');
    expect(jcr.winRateDeltaPp).toBeNull();

    // Verify #16 is honestly labelled "Jockey–Trainer Combo"
    expect(normalizeFactorLabel('trainer_form')).toBe('Jockey–Trainer Combo');
  });

  it('computes and formats flipped-picks average winning odds across empty, 0-win, and multi-win cases', () => {
    expect(computeFlippedAvgWinOdds([])).toEqual({
      v12AvgWinOdds: null,
      legacyAvgWinOdds: null,
    });
    expect(formatFlippedOddsSummary(0, null, 0, null)).toBe('v2.0: 0W · Leg: 0W');
    expect(formatFlippedOddsSummary(0, null, 0, null, 'v1.2')).toBe('v1.2: 0W · Leg: 0W');

    const rows: FlippedRaceRow[] = [
      {
        settlementId: 'fl-1',
        date: '2026-12-26',
        meetingSlug: 'sandown',
        meetingName: 'Sandown',
        raceNumber: 1,
        v12Runner: '#1 Alpha',
        v12Odds: 2.6,
        v12Won: true,
        v12Profit: 16,
        legacyRunner: '#2 Beta',
        legacyOdds: 8.5,
        legacyWon: false,
        legacyProfit: -10,
        winnerSide: 'v1.2',
      },
      {
        settlementId: 'fl-2',
        date: '2026-12-26',
        meetingSlug: 'sandown',
        meetingName: 'Sandown',
        raceNumber: 2,
        v12Runner: '#3 Gamma',
        v12Odds: 3.4,
        v12Won: true,
        v12Profit: 24,
        legacyRunner: '#4 Delta',
        legacyOdds: 9.0,
        legacyWon: false,
        legacyProfit: -10,
        winnerSide: 'v1.2',
      },
      {
        settlementId: 'fl-3',
        date: '2026-12-26',
        meetingSlug: 'sandown',
        meetingName: 'Sandown',
        raceNumber: 3,
        v12Runner: '#5 Epsilon',
        v12Odds: 4.0,
        v12Won: false,
        v12Profit: -10,
        legacyRunner: '#6 Zeta',
        legacyOdds: 11.5,
        legacyWon: true,
        legacyProfit: 105,
        winnerSide: 'legacy',
      },
    ];

    const avg = computeFlippedAvgWinOdds(rows);
    expect(avg.v12AvgWinOdds).toBe(3.0);
    expect(avg.legacyAvgWinOdds).toBe(11.5);
    expect(formatFlippedOddsSummary(2, avg.v12AvgWinOdds, 1, avg.legacyAvgWinOdds)).toBe(
      'v2.0: 2W (avg $3.00) · Leg: 1W (avg $11.50)'
    );
    expect(formatFlippedOddsSummary(2, avg.v12AvgWinOdds, 1, avg.legacyAvgWinOdds, 'v1.2')).toBe(
      'v1.2: 2W (avg $3.00) · Leg: 1W (avg $11.50)'
    );

    // 0-win side omits avg price cleanly
    expect(formatFlippedOddsSummary(0, null, 2, 6.25)).toBe('v2.0: 0W · Leg: 2W (avg $6.25)');
  });
});
