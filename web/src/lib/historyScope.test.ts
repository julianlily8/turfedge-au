import { describe, it, expect } from 'vitest';
import {
  V1_2_ARCHIVE_END_DATE,
  V1_2_LIVE_START_DATE,
  V2_0_LIVE_START_DATE,
  applyHistoryScopeToSettlements,
  filterDatesForHistoryScope,
  isReassessedBackdatedDoc,
  isTrueLiveV12Doc,
  isTrueLiveV20Doc,
  sanitizeHistoryScope,
} from './historyScope';
import {
  computeCalibrationReport,
  computeDataHygiene,
  computeShadowHeadToHead,
} from './modelDiagnostics';
import type { SettlementDoc } from './types';

function makeSettlement(overrides: Partial<SettlementDoc>): SettlementDoc {
  const id = overrides.settlement_id || `race-${overrides.date}-${Math.random()}`;
  return {
    settlement_id: id,
    race_id: id,
    kind: 'race',
    model_version: 'v1.2',
    date: '2026-12-26',
    meeting_slug: 'sandown',
    meeting_name: 'Sandown',
    tier: 'Metro',
    race_number: 1,
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    distance_band: 'Sprint',
    fluc_direction: 'Steady',
    win_all: {
      category: 'win_all',
      runner_number: 1,
      runner_name: 'Runner A',
      stake: 10,
      won: true,
      settled_odds: 3.5,
      tote_sp: 3.5,
      betfair_bsp: 3.8,
      rated_price: 3.0,
      live_price: 3.5,
      return: 35,
      profit: 25,
      bsp_return: 38,
      bsp_profit: 28,
      is_value_overlay: false,
      fluc_direction: 'Steady',
      fluc_pct: 0,
    },
    shadow_v1_0: {
      model_version: 'v1.0',
      top_runner_number: 2,
      top_runner_name: 'Legacy Pick',
      win_all: {
        category: 'win_all',
        runner_number: 2,
        runner_name: 'Legacy Pick',
        stake: 10,
        won: false,
        settled_odds: 4.0,
        tote_sp: 4.0,
        betfair_bsp: 4.2,
        rated_price: 3.8,
        live_price: 4.0,
        return: 0,
        profit: -10,
        bsp_return: 0,
        bsp_profit: -10,
        is_value_overlay: false,
        fluc_direction: 'Steady',
        fluc_pct: 0,
      },
    },
    ...overrides,
  };
}

describe('historyScope unified filtering', () => {
  const sNov25PassB = makeSettlement({
    settlement_id: 'nov25',
    date: '2026-11-25',
    model_version: 'v1.2',
    original_model_version: 'v1.0',
    reassessed_from_version: 'v1.0',
  });
  const sDec14PassB = makeSettlement({
    settlement_id: 'dec14',
    date: '2026-12-14',
    model_version: 'v1.2',
    original_model_version: 'v1.1',
    reassessed_from_version: 'v1.1',
  });
  const sDec23PassB = makeSettlement({
    settlement_id: 'dec23',
    date: '2026-12-23',
    model_version: 'v1.2',
    original_model_version: 'v1.2',
    reassessed_from_version: 'v1.2',
  });
  const sDec26PassB = makeSettlement({
    settlement_id: 'dec26',
    date: '2026-12-26',
    model_version: 'v1.2',
    original_model_version: 'v1.2',
    reassessed_from_version: 'v1.2',
  });
  const sDec27Fresh = makeSettlement({
    settlement_id: 'dec27',
    date: '2026-12-27',
    model_version: 'v1.2',
  });
  const sJan01V20 = makeSettlement({
    settlement_id: 'jan01',
    date: '2027-01-01',
    model_version: 'v2.0',
  });

  const allDocs = [sNov25PassB, sDec14PassB, sDec23PassB, sDec26PassB, sDec27Fresh, sJan01V20];

  it('defaults to v2.0_live (2027-01-01+) and cleanly separates archived v1.2 (2026-12-23..2026-12-31)', () => {
    expect(V2_0_LIVE_START_DATE).toBe('2027-01-01');
    expect(V1_2_LIVE_START_DATE).toBe('2026-12-23');
    expect(V1_2_ARCHIVE_END_DATE).toBe('2026-12-31');

    expect(isTrueLiveV20Doc(sJan01V20)).toBe(true);
    expect(isTrueLiveV20Doc(sDec27Fresh)).toBe(false);
    expect(isTrueLiveV12Doc(sJan01V20)).toBe(false);

    expect(isTrueLiveV12Doc(sNov25PassB)).toBe(false);
    expect(isTrueLiveV12Doc(sDec14PassB)).toBe(false);
    expect(isTrueLiveV12Doc(sDec23PassB)).toBe(true);
    expect(isTrueLiveV12Doc(sDec26PassB)).toBe(true);
    expect(isTrueLiveV12Doc(sDec27Fresh)).toBe(true);

    expect(isReassessedBackdatedDoc(sNov25PassB)).toBe(true);
    expect(isReassessedBackdatedDoc(sDec14PassB)).toBe(true);
    expect(isReassessedBackdatedDoc(sDec23PassB)).toBe(false);
    expect(isReassessedBackdatedDoc(sDec26PassB)).toBe(false);
    expect(isReassessedBackdatedDoc(sDec27Fresh)).toBe(false);

    const v20Only = applyHistoryScopeToSettlements(allDocs, 'v2.0_live');
    expect(v20Only.map((s) => s.settlement_id)).toEqual(['jan01']);

    const archivedV12 = applyHistoryScopeToSettlements(allDocs, 'v1.2_archived');
    expect(archivedV12.map((s) => s.settlement_id)).toEqual(['dec23', 'dec26', 'dec27']);
  });

  it('all scope includes full history across Nov, Dec archive, and Jan v2.0', () => {
    const allHistory = applyHistoryScopeToSettlements(allDocs, 'all');
    expect(allHistory.map((s) => s.settlement_id)).toEqual([
      'nov25',
      'dec14',
      'dec23',
      'dec26',
      'dec27',
      'jan01',
    ]);
  });

  it('v1.0_legacy resolves cleanly against shadow_v1_0 across all history without NaN', () => {
    const legacy = applyHistoryScopeToSettlements(allDocs, 'v1.0_legacy');
    expect(legacy).toHaveLength(6);
    expect(legacy.every((s) => s.model_version === 'v1.0')).toBe(true);
    expect(legacy.every((s) => s.win_all?.runner_name === 'Legacy Pick')).toBe(true);

    // Model diagnostics never crash or return NaN under any of the 4 scopes
    for (const scope of ['v2.0_live', 'v1.2_archived', 'v1.0_legacy', 'all'] as const) {
      const scoped = applyHistoryScopeToSettlements(allDocs, scope);
      const cal = computeCalibrationReport(scoped, { mode: 'top_picks', auditRaces: [] });
      const sh = computeShadowHeadToHead(scoped);
      const hyg = computeDataHygiene(scoped, []);
      expect(cal.brier !== null && Number.isFinite(cal.brier)).toBe(true);
      expect(cal.logLoss !== null && Number.isFinite(cal.logLoss)).toBe(true);
      expect(Number.isFinite(sh.allPaired.v12.potPct)).toBe(true);
      expect(hyg.totalSettledRaces).toBe(scoped.length);
    }
  });

  it('filterDatesForHistoryScope restricts v2.0_live to >= 2027-01-01, v1.2_archived to 23–31 Dec, and maps legacy localStorage keys', () => {
    const dates = ['2027-01-01', '2026-12-27', '2026-12-26', '2026-12-23', '2026-12-20', '2026-11-25'];
    expect(filterDatesForHistoryScope(dates, 'v2.0_live')).toEqual(['2027-01-01']);
    expect(filterDatesForHistoryScope(dates, 'v1.2_archived')).toEqual([
      '2026-12-27',
      '2026-12-26',
      '2026-12-23',
    ]);
    expect(filterDatesForHistoryScope(dates, 'all')).toEqual(dates);
    expect(filterDatesForHistoryScope(dates, 'v1.0_legacy')).toEqual(dates);
    expect(sanitizeHistoryScope('v1.2_live')).toBe('v2.0_live');
    expect(sanitizeHistoryScope('v1.2_reassessed_all')).toBe('all');
    expect(sanitizeHistoryScope('invalid')).toBe('v2.0_live');
  });
});
