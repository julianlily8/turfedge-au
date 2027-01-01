import { describe, it, expect } from 'vitest';
import {
  buildEquityCurveSeries,
  buildExoticsEquitySeries,
  buildSettledTicketRows,
  classifyOddsBand,
  computeCrossFilteredBreakdowns,
  computeDailyPnlEntries,
  computeDimensionBreakdowns,
  computeEquityXAxisTicks,
  computeNiceDollarAxis,
  computeReconciledSummary,
  computeSelectedExoticsSummary,
  filterSettlementsBySlice,
  filterSettlementsByTimeframe,
  filterTicketRows,
  getTimeframeCounts,
  resolveSettlementStatePreferDirect,
  type DashboardSliceFilter,
} from './resultsAnalytics';
import { computeClvAndCalibration } from './modelMetrics';
import type { SettlementDoc, SettledWinBet } from './types';

function makeWin(overrides: Partial<SettledWinBet> = {}): SettledWinBet {
  return {
    category: 'win_all',
    runner_number: 1,
    runner_name: 'Alpha',
    stake: 10,
    won: true,
    void: false,
    scratched: false,
    finish_position: 1,
    settled_odds: 3.0,
    tote_sp: 3.0,
    live_price: 3.2,
    rated_price: 2.8,
    return: 30,
    profit: 20,
    is_value_overlay: false,
    fluc_direction: 'Firmer',
    fluc_pct: 8,
    ...overrides,
  };
}

function makeRace(overrides: Partial<SettlementDoc> = {}): SettlementDoc {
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
    race_name: 'Sprint',
    track_condition: 'Good4',
    track_condition_band: 'Good',
    distance: 1200,
    distance_band: 'Sprint',
    fluc_direction: 'Steady',
    win_all: makeWin(),
    ...overrides,
  };
}

const stateLookup = new Map<string, string>([
  ['sandown', 'VIC'],
  ['royal-randwick', 'NSW'],
  ['ipswich', 'QLD'],
]);

describe('resultsAnalytics', () => {
  it('reconciles 33 resulted races = 32 staked bets + 1 skipped odds-on cleanly without NaN', () => {
    const docs: SettlementDoc[] = [
      ...Array.from({ length: 32 }, (_, i) =>
        makeRace({
          settlement_id: `s-${i}`,
          race_id: `r-${i}`,
          race_number: (i % 8) + 1,
          win_all: makeWin({
            won: i < 10,
            settled_odds: 3.0,
            return: i < 10 ? 30 : 0,
            profit: i < 10 ? 20 : -10,
          }),
        })
      ),
      makeRace({
        settlement_id: 'ipswich-r4',
        meeting_slug: 'ipswich',
        meeting_name: 'Ipswich',
        race_number: 4,
        win_all: null,
        win_skipped_reason: 'Skipped: Live odds $1.40 < $1.50 min (heavy odds-on)',
      }),
    ];

    const summary = computeReconciledSummary(docs, {});
    expect(summary.resultedRaces).toBe(33);
    expect(summary.stakedBets).toBe(32);
    expect(summary.skippedCount).toBe(1);
    expect(summary.wins).toBe(10);
    expect(summary.losses).toBe(22);
    expect(summary.totalStaked).toBe(320);
    expect(summary.totalReturn).toBe(300);
    expect(summary.netProfit).toBe(-20);
    expect(summary.potPct).toBeCloseTo(-6.3, 1);
    expect(summary.bspSampleCount).toBe(0);
    expect(summary.bspPotPct).toBeNull();
  });

  it('slices timeframes (today / 7d / 30d / all) accurately in-memory', () => {
    const dToday = makeRace({ settlement_id: 'a', date: '2026-12-26' });
    const d3Ago = makeRace({ settlement_id: 'b', date: '2026-12-23' });
    const d14Ago = makeRace({ settlement_id: 'c', date: '2026-12-12' });
    const d40Ago = makeRace({ settlement_id: 'd', date: '2026-11-16' });
    const all = [dToday, d3Ago, d14Ago, d40Ago];

    expect(getTimeframeCounts(all, '2026-12-26')).toEqual({
      today: 1,
      '7d': 2,
      '30d': 3,
      all: 4,
    });
    expect(filterSettlementsByTimeframe(all, 'today', '2026-12-26')).toHaveLength(1);
    expect(filterSettlementsByTimeframe(all, '7d', '2026-12-26')).toHaveLength(2);
    expect(filterSettlementsByTimeframe(all, '30d', '2026-12-26')).toHaveLength(3);
    expect(filterSettlementsByTimeframe(all, 'all', '2026-12-26')).toHaveLength(4);
  });

  it('builds equity curve with paired shadow_v1_0 Legacy comparison and recent form strip', () => {
    const r1 = makeRace({
      settlement_id: 'eq-1',
      date: '2026-12-23',
      win_all: makeWin({ won: true, return: 40, profit: 30 }),
      shadow_v1_0: { model_version: 'v1.0', win_all: makeWin({ won: false, return: 0, profit: -10 }) },
    });
    const r2 = makeRace({
      settlement_id: 'eq-2',
      date: '2026-12-26',
      win_all: makeWin({ won: false, return: 0, profit: -10 }),
      shadow_v1_0: { model_version: 'v1.0', win_all: makeWin({ won: false, return: 0, profit: -10 }) },
    });
    const rSkip = makeRace({
      settlement_id: 'eq-skip',
      date: '2026-12-26',
      race_number: 4,
      win_all: null,
      win_skipped_reason: 'Skipped: Live odds $1.40 < $1.50 min',
    });

    const eq = buildEquityCurveSeries([r2, r1, rSkip], {}, true);
    expect(eq.points).toHaveLength(2);
    expect(eq.points[0].cumProfit).toBe(30);
    expect(eq.points[1].cumProfit).toBe(20);
    expect(eq.hasLegacySeries).toBe(true);
    expect(eq.legacyNetProfit).toBe(-20);
    expect(eq.points[1].legacyCumProfit).toBe(-20);
    expect(eq.recentForm.map((p) => p.outcome)).toEqual(['W', 'L', 'S']);
  });

  it('computes State, Odds Band, Condition, and Distance breakdowns + Daily P/L + Ticket filtering', () => {
    expect(classifyOddsBand(2.1)).toBe('$1.50–$2.50');
    expect(classifyOddsBand(4.2)).toBe('$2.50–$5.00');
    expect(classifyOddsBand(7.5)).toBe('$5.00–$10.00');
    expect(classifyOddsBand(12.0)).toBe('$10.00+');

    const docs = [
      makeRace({
        settlement_id: 'b-1',
        date: '2026-12-26',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        track_condition_band: 'Good',
        distance_band: 'Sprint',
        win_all: makeWin({ live_price: 2.2, won: true, return: 22, profit: 12 }),
      }),
      makeRace({
        settlement_id: 'b-2',
        date: '2026-12-23',
        meeting_slug: 'royal-randwick',
        meeting_name: 'Royal Randwick',
        track_condition_band: 'Soft',
        distance_band: 'Middle',
        win_all: makeWin({ live_price: 6.5, won: false, return: 0, profit: -10 }),
      }),
      makeRace({
        settlement_id: 'b-3',
        date: '2026-12-23',
        meeting_slug: 'ipswich',
        meeting_name: 'Ipswich',
        race_number: 4,
        win_all: null,
        win_skipped_reason: 'Skipped: Live odds $1.40 < $1.50 min',
      }),
    ];

    const dims = computeDimensionBreakdowns(docs, stateLookup, {});
    expect(dims.state.map((r) => r.key)).toEqual(['VIC', 'NSW']);
    expect(dims.state[0].isSmallSample).toBe(true);
    expect(dims.odds.map((r) => r.key)).toEqual(['$1.50–$2.50', '$5.00–$10.00']);
    expect(dims.condition.map((r) => r.key)).toEqual(['Good', 'Soft']);
    expect(dims.distance.map((r) => r.key)).toEqual(['Sprint', 'Middle']);

    const cal = computeDailyPnlEntries(docs, {});
    expect(cal).toHaveLength(2);
    expect(cal[0].date).toBe('2026-12-26');
    expect(cal[0].netProfit).toBe(12);
    expect(cal[1].skipped).toBe(1);

    const tickets = buildSettledTicketRows(docs, stateLookup, {});
    expect(filterTicketRows(tickets, { outcome: 'won' })).toHaveLength(1);
    expect(filterTicketRows(tickets, { outcome: 'lost' })).toHaveLength(1);
    expect(filterTicketRows(tickets, { outcome: 'skipped' })).toHaveLength(1);
    expect(filterTicketRows(tickets, { outcome: 'all', state: 'NSW' })).toHaveLength(1);
    expect(filterTicketRows(tickets, { outcome: 'all', date: '2026-12-26' })).toHaveLength(1);
  });

  it('handles empty datasets cleanly with zero NaN', () => {
    const summary = computeReconciledSummary([], {});
    expect(summary.potPct).toBe(0);
    expect(summary.strikeRatePct).toBe(0);
    expect(summary.avgWinOdds).toBeNull();
    expect(buildEquityCurveSeries([], {}, true).points).toEqual([]);
    expect(computeDimensionBreakdowns([], stateLookup, {}).state).toEqual([]);
    expect(computeDailyPnlEntries([], {})).toEqual([]);
  });

  it('computes nice round $0-anchored Y-axis ticks and unique-date X-axis transition ticks', () => {
    const negAxis = computeNiceDollarAxis(-145, 0);
    expect(negAxis.ticks).toContain(0);
    expect(negAxis.ticks).toEqual([-150, -100, -50, 0]);

    const mixedAxis = computeNiceDollarAxis(-65, 219.5);
    expect(mixedAxis.ticks).toContain(0);
    expect(mixedAxis.step % 50).toBe(0);

    // 4 races on 23 Dec + 3 races on 26 Dec -> only 2 date transition ticks (index 1 and index 5)
    const docs: SettlementDoc[] = [
      ...Array.from({ length: 4 }, (_, i) =>
        makeRace({ settlement_id: `d1-${i}`, date: '2026-12-23', race_number: i + 1 })
      ),
      ...Array.from({ length: 3 }, (_, i) =>
        makeRace({ settlement_id: `d2-${i}`, date: '2026-12-26', race_number: i + 1 })
      ),
    ];
    const eq = buildEquityCurveSeries(docs, {}, false);
    const xTicks = computeEquityXAxisTicks(eq.points, 6);
    expect(xTicks).toEqual([1, 5]);
  });

  it('cross-filters entire dashboard by State and Odds Band/Condition while keeping sibling rows visible', () => {
    const empty: DashboardSliceFilter = {
      state: null,
      oddsBand: null,
      conditionBand: null,
      distanceBand: null,
      date: null,
    };

    const docs: SettlementDoc[] = [
      makeRace({
        settlement_id: 'cf-1',
        date: '2026-12-26',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        track_condition_band: 'Good',
        win_all: makeWin({ runner_number: 2, settled_odds: 2.2, live_price: 2.2, tote_sp: 2.0, rated_price: 2.1, won: true, return: 22, profit: 12 }),
        shadow_v1_0: {
          model_version: 'v1.0',
          win_all: makeWin({ runner_number: 2, live_price: 2.2, tote_sp: 2.0, rated_price: 3.0, won: true, return: 22, profit: 12 }),
        },
      }),
      makeRace({
        settlement_id: 'cf-2',
        date: '2026-12-23',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        track_condition_band: 'Soft',
        win_all: makeWin({ runner_number: 4, live_price: 6.0, tote_sp: 6.5, rated_price: 5.5, won: false, return: 0, profit: -10 }),
      }),
      makeRace({
        settlement_id: 'cf-3',
        date: '2026-12-26',
        meeting_slug: 'royal-randwick',
        meeting_name: 'Royal Randwick',
        track_condition_band: 'Good',
        win_all: makeWin({ runner_number: 1, live_price: 3.5, tote_sp: 3.5, rated_price: 3.4, won: false, return: 0, profit: -10 }),
      }),
      makeRace({
        settlement_id: 'cf-4',
        date: '2026-12-23',
        meeting_slug: 'ipswich',
        meeting_name: 'Ipswich',
        track_condition_band: 'Good',
        win_all: null,
        win_skipped_reason: 'Odds-on below $1.50',
      }),
    ];

    // 1. Cross-filter to State = VIC
    const vicSlice: DashboardSliceFilter = { ...empty, state: 'VIC' };
    const vicDocs = filterSettlementsBySlice(docs, vicSlice, stateLookup);
    const vicSummary = computeReconciledSummary(vicDocs, {});
    const vicEq = buildEquityCurveSeries(vicDocs, {}, true);
    const vicClv = computeClvAndCalibration(vicDocs, { compareShadow: true });
    const vicDaily = computeDailyPnlEntries(
      filterSettlementsBySlice(docs, vicSlice, stateLookup, 'date'),
      {}
    );
    const vicBreakdowns = computeCrossFilteredBreakdowns(docs, vicSlice, stateLookup, {});

    expect(vicSummary.resultedRaces).toBe(2);
    expect(vicSummary.stakedBets).toBe(2);
    expect(vicSummary.skippedCount).toBe(0);
    expect(vicSummary.netProfit).toBe(2);
    expect(vicEq.points).toHaveLength(2);
    expect(vicClv.calibrationSampleCount).toBe(2);
    expect(vicClv.pairedShadowCount).toBe(1);
    expect(vicDaily).toHaveLength(2);
    // Sibling states (VIC & NSW) stay visible in State breakdown for 1-click toggling!
    expect(vicBreakdowns.state.map((r) => r.key)).toEqual(['VIC', 'NSW']);
    // Other dimensions (Condition) reflect the active VIC filter (1 Good + 1 Soft)
    expect(vicBreakdowns.condition.map((r) => `${r.key}:${r.bets}`)).toEqual(['Good:1', 'Soft:1']);

    // 2. Combine State = VIC + Condition = Good -> 1 winning race (+$12.00)
    const vicGoodSlice: DashboardSliceFilter = { ...empty, state: 'VIC', conditionBand: 'Good' };
    const vicGoodDocs = filterSettlementsBySlice(docs, vicGoodSlice, stateLookup);
    const vicGoodSummary = computeReconciledSummary(vicGoodDocs, {});
    expect(vicGoodSummary.stakedBets).toBe(1);
    expect(vicGoodSummary.netProfit).toBe(12);
    expect(vicGoodSummary.avgWinOdds).toBe(2.2);
    // Condition sibling rows for VIC remain visible (Good & Soft)
    const vicGoodBreakdowns = computeCrossFilteredBreakdowns(docs, vicGoodSlice, stateLookup, {});
    expect(vicGoodBreakdowns.condition.map((r) => r.key)).toEqual(['Good', 'Soft']);

    // 3. State = QLD preserves skipped count accurately (1 resulted, 0 staked, 1 skipped)
    const qldSlice: DashboardSliceFilter = { ...empty, state: 'QLD' };
    const qldSummary = computeReconciledSummary(
      filterSettlementsBySlice(docs, qldSlice, stateLookup),
      {}
    );
    expect(qldSummary.resultedRaces).toBe(1);
    expect(qldSummary.stakedBets).toBe(0);
    expect(qldSummary.skippedCount).toBe(1);

    // 4. Multi-select union: State = ['VIC', 'NSW'] combines both cleanly with ZERO double-counting
    const vicNswSlice: DashboardSliceFilter = { ...empty, state: ['VIC', 'NSW'] };
    const vicNswDocs = filterSettlementsBySlice(docs, vicNswSlice, stateLookup);
    const vicNswSummary = computeReconciledSummary(vicNswDocs, {});
    expect(vicNswDocs).toHaveLength(3); // 2 VIC + 1 NSW (excludes QLD)
    expect(vicNswSummary.stakedBets).toBe(3);
    expect(vicNswSummary.wins).toBe(1);
    expect(vicNswSummary.netProfit).toBe(-8); // +12 -10 -10

    // 5. Clearing restores full cohort
    const fullSummary = computeReconciledSummary(
      filterSettlementsBySlice(docs, empty, stateLookup),
      {}
    );
    expect(fullSummary.resultedRaces).toBe(4);
    expect(fullSummary.stakedBets).toBe(3);
    expect(fullSummary.skippedCount).toBe(1);
    expect(fullSummary.biggestWin?.netProfit).toBe(12);
    expect(fullSummary.longestLosingRun).toBe(2);
  });

  it('builds isolated Tracked Exotics cumulative series with exact stake outlay and v1.2-only flag when no shadow exotics exist', () => {
    const docs: SettlementDoc[] = [
      makeRace({
        settlement_id: 'ex-1',
        date: '2026-12-26',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        race_number: 1,
        exacta: {
          category: 'exacta',
          display: '1 / 2,3',
          combinations: 2,
          flexi_pct: 500,
          stake: 10,
          effective_stake: 10,
          won: true,
          dividend: 12.0,
          return: 60,
          profit: 50,
        },
      }),
      makeRace({
        settlement_id: 'ex-2',
        date: '2026-12-26',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        race_number: 2,
        trifecta: {
          category: 'trifecta',
          display: '1 / 2,3 / 2,3,4',
          combinations: 4,
          flexi_pct: 250,
          stake: 10,
          effective_stake: 5,
          won: false,
          dividend: 0,
          return: 0,
          profit: -5,
        },
      }),
    ];

    const series = buildExoticsEquitySeries(docs, true);
    expect(series.totalBets).toBe(2);
    expect(series.totalWins).toBe(1);
    expect(series.totalStaked).toBe(15);
    expect(series.totalReturn).toBe(60);
    expect(series.netProfit).toBe(45);
    expect(series.hasLegacySeries).toBe(false);
    expect(series.points.map((p) => p.cumProfit)).toEqual([50, 45]);
    expect(series.availableTypes).toEqual(['trifecta', 'exacta']);
    expect(series.byType.exacta.netProfit).toBe(50);
    expect(series.byType.trifecta.netProfit).toBe(-5);
  });

  it('builds per-exotic-type cumulative curves (Trifecta, First 4, Exacta, Quaddie, Early Quaddie, Running Double) without SRM and supports prominent filtering', () => {
    const docs: SettlementDoc[] = [
      makeRace({
        settlement_id: 'ex-m1',
        date: '2027-01-01',
        model_version: 'v2.0',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        race_number: 1,
        exacta: {
          category: 'exacta',
          display: '1 / 2',
          combinations: 2,
          flexi_pct: 500,
          stake: 10,
          won: true,
          dividend: 10,
          return: 50,
          profit: 40,
        },
        first4: {
          category: 'first4',
          display: '1 / 2 / 3 / 4',
          combinations: 10,
          flexi_pct: 100,
          stake: 10,
          won: false,
          dividend: 0,
          return: 0,
          profit: -10,
        },
        shadow_v1_0: {
          model_version: 'v1.0',
          exacta: {
            category: 'exacta',
            display: '2 / 1',
            combinations: 2,
            flexi_pct: 500,
            stake: 10,
            won: false,
            dividend: 0,
            return: 0,
            profit: -10,
          },
          first4: {
            category: 'first4',
            display: '2 / 1 / 3 / 4',
            combinations: 10,
            flexi_pct: 100,
            stake: 10,
            won: true,
            dividend: 80,
            return: 80,
            profit: 70,
          },
        },
      }),
      {
        ...makeRace({
          settlement_id: 'meeting_multis_2027-01-01_sandown',
          kind: 'meeting_multis',
          model_version: 'v2.0',
          date: '2027-01-01',
          meeting_slug: 'sandown',
          meeting_name: 'Sandown',
          state: 'VIC',
          race_number: undefined,
          win_all: null,
        }),
        quaddie: {
          category: 'quaddie',
          display: '1 / 1 / 1 / 1',
          combinations: 4,
          flexi_pct: 250,
          stake: 10,
          won: true,
          dividend: 40,
          return: 100,
          profit: 90,
        },
        early_quaddie: {
          category: 'early_quaddie',
          display: '2 / 3 / 1 / 4',
          combinations: 8,
          flexi_pct: 125,
          stake: 10,
          won: false,
          dividend: 0,
          return: 0,
          profit: -10,
        },
      },
    ];

    const series = buildExoticsEquitySeries(docs, true);
    expect(series.availableTypes).toEqual(['first4', 'exacta', 'quaddie', 'early_quaddie']);
    expect(series.byType.exacta.netProfit).toBe(40);
    expect(series.byType.exacta.hasLegacy).toBe(true);
    expect(series.byType.exacta.legacyNetProfit).toBe(-10);
    expect(series.byType.first4.netProfit).toBe(-10);
    expect(series.byType.first4.legacyNetProfit).toBe(70);
    expect(series.byType.quaddie.netProfit).toBe(90);
    expect(series.byType.early_quaddie.netProfit).toBe(-10);

    const lastPt = series.multiPoints[series.multiPoints.length - 1];
    expect(lastPt.exactaCum).toBe(40);
    expect(lastPt.exactaLegacyCum).toBe(-10);
    expect(lastPt.first4Cum).toBe(-10);
    expect(lastPt.first4LegacyCum).toBe(70);
    expect(lastPt.quaddieCum).toBe(90);
    expect(lastPt.early_quaddieCum).toBe(-10);

    // Prominent-only filter restricts v2.0 Live cleanly to trifecta & first4
    const prominentOnly = buildExoticsEquitySeries(docs, true, ['trifecta', 'first4']);
    expect(prominentOnly.availableTypes).toEqual(['first4']);

    // Single-type summary uses "Total Stake"; combined/multi uses "Combined Stake"
    const singleSummary = computeSelectedExoticsSummary(series, 'individual', ['exacta']);
    expect(singleSummary.title).toBe('Exacta');
    expect(singleSummary.stakeVerb).toBe('Total Stake');
    expect(singleSummary.staked).toBe(10);
    expect(singleSummary.netProfit).toBe(40);

    const bundledSummary = computeSelectedExoticsSummary(series, 'bundled', ['exacta']);
    expect(bundledSummary.stakeVerb).toBe('Combined Stake');
    expect(bundledSummary.staked).toBe(40);
    expect(bundledSummary.netProfit).toBe(110);
  });

  it('builds DH WIN, one_pool Tote dividend, and prominent TRI/F4 chips on settled ticket rows', () => {
    const doc = makeRace({
      settlement_id: 'dh-r5',
      date: '2027-01-01',
      model_version: 'v2.0',
      meeting_slug: 'murray-bridge',
      meeting_name: 'Murray Bridge',
      race_number: 5,
      win_all: {
        category: 'win_all',
        runner_number: 1,
        runner_name: 'Equal First',
        stake: 10,
        won: true,
        finish_position: 1,
        is_dead_heat: true,
        dead_heat_count: 2,
        settled_odds: 1.8,
        tote_sp: 2.1,
        tote_sp_source: 'one_pool',
        one_pool_win_div: 1.8,
        live_price: 2.4,
        rated_price: 2.0,
        return: 18,
        profit: 8,
        is_value_overlay: true,
        fluc_direction: 'Firmer',
        fluc_pct: 12,
      },
      trifecta: {
        category: 'trifecta',
        display: '1 / 2,3 / 2,3,4',
        combinations: 4,
        flexi_pct: 250,
        stake: 10,
        won: true,
        dividend: 22,
        return: 55,
        profit: 45,
      },
      first4: {
        category: 'first4',
        display: '1 / 2 / 3 / 4',
        combinations: 10,
        flexi_pct: 100,
        stake: 10,
        won: false,
        dividend: 0,
        return: 0,
        profit: -10,
      },
    });
    const rows = buildSettledTicketRows([doc], stateLookup, {}, []);
    expect(rows).toHaveLength(1);
    expect(rows[0].isDeadHeat).toBe(true);
    expect(rows[0].deadHeatCount).toBe(2);
    expect(rows[0].onePoolWinDiv).toBe(1.8);
    expect(rows[0].toteSpSource).toBe('one_pool');
    expect(rows[0].prominentExoticChips.map((c) => `${c.shortTag}:${c.won}`)).toEqual(['TRI:true', 'F4:false']);
  });

  it('filters quaddie settlements using direct quaddie_doc.state and falls back cleanly to stateLookup for historical docs', () => {
    const emptyLookup = new Map<string, string>();
    const directStateQuaddie: SettlementDoc = {
      ...makeRace({
        settlement_id: 'q-direct',
        kind: 'quaddie',
        meeting_slug: 'unmapped-track',
        meeting_name: 'Unmapped Track',
        state: 'QLD',
        win_all: null,
      }),
    };
    const historicalQuaddie: SettlementDoc = {
      ...makeRace({
        settlement_id: 'q-legacy',
        kind: 'quaddie',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        state: undefined,
        win_all: null,
      }),
    };

    expect(resolveSettlementStatePreferDirect(directStateQuaddie, emptyLookup)).toBe('QLD');
    expect(resolveSettlementStatePreferDirect(historicalQuaddie, stateLookup)).toBe('VIC');

    const sliceQld: DashboardSliceFilter = {
      state: 'QLD',
      oddsBand: null,
      conditionBand: null,
      distanceBand: null,
      date: null,
    };
    const qldFiltered = filterSettlementsBySlice([directStateQuaddie, historicalQuaddie], sliceQld, emptyLookup);
    expect(qldFiltered.map((d) => d.settlement_id)).toEqual(['q-direct']);
  });
});
