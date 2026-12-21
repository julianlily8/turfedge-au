import { describe, it, expect } from 'vitest';
import {
  applyModelVersionView,
  computeHeadToHeadComparison,
  computeProfitability,
  computeTopFlucOverlayBenchmark,
  CORE_PROFITABLE_CATEGORIES,
  CORE_PROFITABLE_STATES,
  filterSettlements,
  getEffectiveStake,
  isExoticVoid,
} from './profitability';
import type { SettledExoticBet, SettledWinBet, SettlementDoc } from './types';

function makeWinBet(overrides: Partial<SettledWinBet> = {}): SettledWinBet {
  return {
    category: 'win_all',
    runner_number: 1,
    runner_name: 'Alpha',
    stake: 10,
    won: true,
    void: false,
    scratched: false,
    finish_position: 1,
    settled_odds: 3.5,
    top_fluc: 4.0,
    return: 35,
    profit: 25,
    is_value_overlay: true,
    rated_price: 2.8,
    live_price: 3.5,
    fluc_direction: 'Steady',
    fluc_pct: 0,
    ...overrides,
  };
}

function makeExotic(overrides: Partial<SettledExoticBet> = {}): SettledExoticBet {
  return {
    category: 'exacta',
    display: '1 / 2,3',
    combinations: 2,
    combos_orig: 2,
    combos_live: 2,
    flexi_pct: 50,
    stake: 10,
    effective_stake: 10,
    original_stake: 10,
    refund: 0,
    partial_refund: false,
    status: 'SETTLED',
    void: false,
    won: false,
    dividend: 18,
    return: 0,
    profit: -10,
    ...overrides,
  };
}

function makeRaceSettlement(overrides: Partial<SettlementDoc> = {}): SettlementDoc {
  return {
    settlement_id: 'r-1',
    kind: 'race',
    model_version: 'v1.1',
    race_id: 'r-1',
    date: '2026-12-12',
    meeting_slug: 'sandown',
    meeting_name: 'Sandown',
    tier: 'Metro',
    race_number: 1,
    race_name: 'Test Race 1',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    distance: 1200,
    distance_band: 'Sprint',
    fluc_direction: 'Steady',
    top4_order: [1, 2, 3, 4],
    win_all: makeWinBet({ category: 'win_all' }),
    win_overlay: makeWinBet({ category: 'win_overlay' }),
    srm: [],
    exacta: makeExotic({ won: true, return: 40, profit: 30 }),
    trifecta: makeExotic({
      category: 'trifecta',
      combos_orig: 9,
      combos_live: 3,
      stake: 3.33,
      effective_stake: 3.33,
      refund: 6.67,
      partial_refund: true,
      status: 'PARTIAL',
      won: false,
      return: 0,
      profit: -3.33,
    }),
    first4: makeExotic({
      category: 'first4',
      combos_orig: 24,
      combos_live: 0,
      stake: 0,
      effective_stake: 0,
      refund: 10,
      status: 'VOID',
      void: true,
      won: false,
      return: 0,
      profit: 0,
    }),
    quaddie: null,
    ...overrides,
  };
}

describe('isExoticVoid & getEffectiveStake', () => {
  it('detects full VOID exotics vs PARTIAL refund vs standard tickets', () => {
    expect(isExoticVoid(null)).toBe(true);
    expect(isExoticVoid(makeExotic({ void: true, effective_stake: 0, combos_live: 0, status: 'VOID' }))).toBe(true);
    expect(isExoticVoid(makeExotic({ combos_live: 0, effective_stake: 0 }))).toBe(true);
    expect(isExoticVoid(makeExotic({ status: 'VOID' }))).toBe(true);

    const partial = makeExotic({
      combos_orig: 4,
      combos_live: 1,
      effective_stake: 2.5,
      stake: 2.5,
      refund: 7.5,
      partial_refund: true,
      status: 'PARTIAL',
      void: false,
    });
    expect(isExoticVoid(partial)).toBe(false);
    expect(getEffectiveStake(partial)).toBe(2.5);

    const legacy = makeExotic({ effective_stake: undefined, stake: 10 });
    expect(isExoticVoid(legacy)).toBe(false);
    expect(getEffectiveStake(legacy)).toBe(10);

    expect(getEffectiveStake(makeExotic({ status: 'VOID', effective_stake: 0 }))).toBe(0);
  });
});

describe('computeProfitability', () => {
  it('deduplicates Win Overlay from Core Rollup, sums effective_stake, excludes full VOIDs, and scopes Core Only categories', () => {
    const r1 = makeRaceSettlement();
    const r2 = makeRaceSettlement({
      settlement_id: 'r-2',
      race_id: 'r-2',
      race_number: 2,
      win_all: makeWinBet({
        runner_number: 2,
        runner_name: 'Beta',
        won: false,
        finish_position: 5,
        settled_odds: 4.0,
        return: 0,
        profit: -10,
        is_value_overlay: false,
      }),
      win_overlay: null,
      exacta: makeExotic({
        combos_orig: 4,
        combos_live: 0,
        stake: 0,
        effective_stake: 0,
        refund: 10,
        status: 'VOID',
        void: true,
        won: false,
        return: 0,
        profit: 0,
      }),
      trifecta: makeExotic({
        category: 'trifecta',
        won: false,
        stake: 10,
        effective_stake: 10,
        return: 0,
        profit: -10,
      }),
      first4: null,
    });

    const result = computeProfitability(
      [r1, r2],
      {},
      [...CORE_PROFITABLE_CATEGORIES, 'exacta', 'trifecta', 'first4'],
      ['win_all', 'win_overlay', 'exacta', 'trifecta']
    );

    expect(result.dedupedOverlay).toBe(true);
    expect(result.effectiveRollupCount).toBe(3);
    expect(result.topVehicle?.key).toBe('exacta');

    const winAll = result.categories.find((c) => c.key === 'win_all')!;
    const winOv = result.categories.find((c) => c.key === 'win_overlay')!;
    const ex = result.categories.find((c) => c.key === 'exacta')!;
    const tri = result.categories.find((c) => c.key === 'trifecta')!;

    expect(winAll.bets).toBe(2);
    expect(winAll.totalStaked).toBe(20);
    expect(winAll.netProfit).toBe(15);

    expect(winOv.bets).toBe(1);
    expect(winOv.netProfit).toBe(25);

    // r2 Exacta was full VOID -> excluded from bet count, strike rate, and POT% denominator
    expect(ex.bets).toBe(1);
    expect(ex.wins).toBe(1);
    expect(ex.strikeRatePct).toBe(100);
    expect(ex.totalStaked).toBe(10);
    expect(ex.netProfit).toBe(30);

    // r1 Trifecta was PARTIAL ($3.33) + r2 Trifecta ($10.00) -> $13.33 staked
    expect(tri.bets).toBe(2);
    expect(tri.totalStaked).toBe(13.33);
    expect(tri.netProfit).toBe(-13.33);

    // Overall Core Rollup sums win_all ($20) + exacta ($10) + trifecta ($13.33) = $43.33 (NO win_overlay double-count)
    expect(result.overall.bets).toBe(5);
    expect(result.overall.totalStaked).toBe(43.33);
    expect(result.overall.totalReturn).toBe(75);
    expect(result.overall.netProfit).toBe(31.67);
    expect(result.overall.potPct).toBeCloseTo((31.67 / 43.33) * 100, 1);
  });

  it('filters settlements cleanly to Core 5 states (VIC, NSW, QLD, WA, SA) and excludes TAS/ACT/NT', () => {
    const vic = makeRaceSettlement({ settlement_id: 's-vic', meeting_slug: 'sandown', meeting_name: 'Sandown' });
    const qld = makeRaceSettlement({ settlement_id: 's-qld', meeting_slug: 'doomben', meeting_name: 'Doomben' });
    const wa = makeRaceSettlement({ settlement_id: 's-wa', meeting_slug: 'ascot', meeting_name: 'Ascot' });
    const tas = makeRaceSettlement({ settlement_id: 's-tas', meeting_slug: 'hobart', meeting_name: 'Hobart' });
    const nt = makeRaceSettlement({ settlement_id: 's-nt', meeting_slug: 'darwin', meeting_name: 'Darwin' });
    const lookup = new Map<string, string>([
      ['sandown', 'VIC'],
      ['doomben', 'QLD'],
      ['ascot', 'WA'],
      ['hobart', 'TAS'],
      ['darwin', 'NT'],
    ]);
    const filtered = filterSettlements(
      [vic, qld, wa, tas, nt],
      {
        states: CORE_PROFITABLE_STATES,
        trackCondition: 'All',
        distanceBand: 'All',
        flucDirection: 'All',
        tier: 'All',
      },
      lookup
    );
    expect(filtered.map((s) => s.settlement_id)).toEqual(['s-vic', 's-qld', 's-wa']);
    expect(CORE_PROFITABLE_STATES).toEqual(['VIC', 'NSW', 'QLD', 'WA', 'SA']);
    expect(CORE_PROFITABLE_CATEGORIES).toEqual(['win_all', 'win_overlay']);
  });
});

describe('applyModelVersionView', () => {
  it('separates v1.1 Boosted, v1.0 Uncalibrated (with shadow projection), and All-Time cleanly', () => {
    const histV10 = makeRaceSettlement({
      settlement_id: 'hist-1',
      race_id: 'hist-1',
      date: '2026-12-01',
      model_version: 'v1.0',
    });
    const liveV11 = makeRaceSettlement({
      settlement_id: 'live-1',
      race_id: 'live-1',
      date: '2026-12-12',
      model_version: 'v1.1',
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 7,
        top_runner_name: 'Shadow Horse',
        rank_changed: true,
        fluc_direction: 'Firmer',
        win_all: makeWinBet({
          runner_number: 7,
          runner_name: 'Shadow Horse',
          won: false,
          finish_position: 4,
          settled_odds: 5.0,
          return: 0,
          profit: -10,
          is_value_overlay: false,
        }),
        win_overlay: null,
        srm: [],
        exacta: null,
        trifecta: null,
        first4: null,
      },
    });

    expect(applyModelVersionView([histV10, liveV11], 'all')).toHaveLength(2);

    const v11Only = applyModelVersionView([histV10, liveV11], 'v1.1');
    expect(v11Only).toHaveLength(1);
    expect(v11Only[0].settlement_id).toBe('live-1');
    expect(v11Only[0].win_all?.runner_number).toBe(1);

    const v10View = applyModelVersionView([histV10, liveV11], 'v1.0');
    expect(v10View).toHaveLength(2);
    const projected = v10View.find((s) => s.settlement_id === 'live-1')!;
    expect(projected.model_version).toBe('v1.0');
    expect(projected.win_all?.runner_number).toBe(7);
    expect(projected.win_all?.profit).toBe(-10);
  });

  it('separates v1.2 Benter, retired v1.1, v1.0 control (projecting both v1.1 & v1.2 shadow), and runs v1.2 H2H', () => {
    const v10 = makeRaceSettlement({ settlement_id: 's10', date: '2026-12-01', model_version: 'v1.0' });
    const v11 = makeRaceSettlement({
      settlement_id: 's11',
      date: '2026-12-12',
      model_version: 'v1.1',
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 1,
        rank_changed: false,
        fluc_direction: 'Steady',
        win_all: makeWinBet({ won: true, profit: 25 }),
        win_overlay: null,
        srm: [],
        exacta: null,
        trifecta: null,
        first4: null,
      },
    });
    const v12 = makeRaceSettlement({
      settlement_id: 's12',
      date: '2026-12-22',
      model_version: 'v1.2',
      win_all: makeWinBet({ runner_number: 2, won: true, settled_odds: 4.0, return: 40, profit: 30 }),
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 5,
        top_runner_name: 'Legacy Longshot',
        rank_changed: true,
        fluc_direction: 'Drifter',
        win_all: makeWinBet({ runner_number: 5, won: false, settled_odds: 18.0, return: 0, profit: -10 }),
        win_overlay: null,
        srm: [],
        exacta: null,
        trifecta: null,
        first4: null,
      },
    });

    expect(applyModelVersionView([v10, v11, v12], 'v1.2').map((s) => s.settlement_id)).toEqual(['s12']);
    expect(applyModelVersionView([v10, v11, v12], 'v1.1').map((s) => s.settlement_id)).toEqual(['s11']);
    expect(applyModelVersionView([v10, v11, v12], 'v1.0')).toHaveLength(3);

    const h2h = computeHeadToHeadComparison([v10, v11, v12], {}, 'v1.2');
    expect(h2h.activeVersion).toBe('v1.2');
    expect(h2h.racesCount).toBe(1);
    expect(h2h.rankChangedCount).toBe(1);
    expect(h2h.v11WinNet).toBe(30);
    expect(h2h.v10WinNet).toBe(-10);
  });
});

describe('computeTopFlucOverlayBenchmark', () => {
  it('compares Top Fluc vs Fixed SP strictly across non-void Win Overlays', () => {
    const winOverlay = makeRaceSettlement({
      settlement_id: 'ov-1',
      win_overlay: makeWinBet({
        category: 'win_overlay',
        settled_odds: 3.5,
        top_fluc: 4.5,
        return: 35,
        profit: 25,
      }),
    });
    const lossOverlay = makeRaceSettlement({
      settlement_id: 'ov-2',
      win_overlay: makeWinBet({
        category: 'win_overlay',
        runner_number: 2,
        runner_name: 'Beta',
        won: false,
        finish_position: 6,
        settled_odds: 5.0,
        top_fluc: 6.0,
        return: 0,
        profit: -10,
      }),
    });
    const voidOverlay = makeRaceSettlement({
      settlement_id: 'ov-3',
      win_overlay: makeWinBet({
        category: 'win_overlay',
        runner_number: 3,
        runner_name: 'Gamma',
        stake: 0,
        won: false,
        void: true,
        scratched: true,
        finish_position: null,
        settled_odds: 4.0,
        top_fluc: 4.5,
        return: 0,
        profit: 0,
      }),
    });

    const bm = computeTopFlucOverlayBenchmark([winOverlay, lossOverlay, voidOverlay]);
    expect(bm.bets).toBe(2);
    expect(bm.wins).toBe(1);
    expect(bm.staked).toBe(20);
    expect(bm.fixedSpReturn).toBe(35);
    expect(bm.fixedSpNet).toBe(15);
    expect(bm.topFlucReturn).toBe(45);
    expect(bm.topFlucNet).toBe(25);
    expect(bm.netDelta).toBe(10);
    expect(bm.upgradedWinCount).toBe(1);
  });
});

describe('computeHeadToHeadComparison', () => {
  it('compares paired v1.1 vs shadow_v1_0 races and counts rank_changed accurately', () => {
    const samePick = makeRaceSettlement({
      settlement_id: 'h2h-1',
      date: '2026-12-12',
      model_version: 'v1.1',
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 1,
        top_runner_name: 'Alpha',
        rank_changed: false,
        win_all: makeWinBet({ category: 'win_all' }),
        win_overlay: makeWinBet({ category: 'win_overlay' }),
        srm: [],
        exacta: makeExotic({ won: true, return: 40, profit: 30 }),
        trifecta: null,
        first4: null,
      },
    });
    const flippedPick = makeRaceSettlement({
      settlement_id: 'h2h-2',
      date: '2026-12-12',
      model_version: 'v1.1',
      win_all: makeWinBet({
        runner_number: 6,
        runner_name: 'Winner',
        won: true,
        settled_odds: 4.0,
        return: 40,
        profit: 30,
      }),
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 7,
        top_runner_name: 'Loser',
        rank_changed: true,
        win_all: makeWinBet({
          runner_number: 7,
          runner_name: 'Loser',
          won: false,
          finish_position: 5,
          settled_odds: 3.0,
          return: 0,
          profit: -10,
          is_value_overlay: false,
        }),
        win_overlay: null,
        srm: [],
        exacta: null,
        trifecta: null,
        first4: null,
      },
    });

    const h2h = computeHeadToHeadComparison([samePick, flippedPick]);
    expect(h2h.racesCount).toBe(2);
    expect(h2h.rankChangedCount).toBe(1);
    expect(h2h.v11WinNet).toBe(55);
    expect(h2h.v10WinNet).toBe(15);
    expect(h2h.v11WinPotPct).toBe(275);
    expect(h2h.v10WinPotPct).toBe(75);
  });
});
