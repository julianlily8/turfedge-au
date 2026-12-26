import { describe, it, expect } from 'vitest';
import {
  buildEquityCurveSeries,
  buildSettledTicketRows,
  classifyOddsBand,
  computeDailyPnlEntries,
  computeDimensionBreakdowns,
  computeEquityXAxisTicks,
  computeNiceDollarAxis,
  computeReconciledSummary,
  filterSettlementsByTimeframe,
  filterTicketRows,
  getTimeframeCounts,
} from './resultsAnalytics';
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
});
