import { describe, it, expect } from 'vitest';
import {
  V1_2_LIVE_START_DATE,
  applyHistoryScopeToSettlements,
  filterDatesForHistoryScope,
  isReassessedBackdatedDoc,
  isTrueLiveV12Doc,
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
    // No reassessed_from_version or original_model_version on fresh forward live races
  });

  const allDocs = [sNov25PassB, sDec14PassB, sDec23PassB, sDec26PassB, sDec27Fresh];

  it('v1.2_live strictly includes 2026-12-23, 2026-12-26, and 2026-12-27+ while excluding Pass B backdated 2026-11-25..2026-12-20', () => {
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

    const liveOnly = applyHistoryScopeToSettlements(allDocs, 'v1.2_live');
    expect(liveOnly.map((s) => s.settlement_id)).toEqual(['dec23', 'dec26', 'dec27']);
  });

  it('v1.2_reassessed_all includes full 2026-11-25..2026-12-27+ Pass B uniform history', () => {
    const allReassessed = applyHistoryScopeToSettlements(allDocs, 'v1.2_reassessed_all');
    expect(allReassessed.map((s) => s.settlement_id)).toEqual([
      'nov25',
      'dec14',
      'dec23',
      'dec26',
      'dec27',
    ]);
  });

  it('v1.0_legacy resolves cleanly against shadow_v1_0 across all history without NaN', () => {
    const legacy = applyHistoryScopeToSettlements(allDocs, 'v1.0_legacy');
    expect(legacy).toHaveLength(5);
    expect(legacy.every((s) => s.model_version === 'v1.0')).toBe(true);
    expect(legacy.every((s) => s.win_all?.runner_name === 'Legacy Pick')).toBe(true);

    // Model diagnostics never crash or return NaN under any of the 3 scopes
    for (const scope of ['v1.2_live', 'v1.2_reassessed_all', 'v1.0_legacy'] as const) {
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

  it('filterDatesForHistoryScope restricts v1.2_live to >= 2026-12-23 and reveals all dates for Legacy & Reassessed', () => {
    const dates = ['2026-12-27', '2026-12-26', '2026-12-23', '2026-12-20', '2026-11-25'];
    expect(V1_2_LIVE_START_DATE).toBe('2026-12-23');
    expect(filterDatesForHistoryScope(dates, 'v1.2_live')).toEqual([
      '2026-12-27',
      '2026-12-26',
      '2026-12-23',
    ]);
    expect(filterDatesForHistoryScope(dates, 'v1.2_reassessed_all')).toEqual(dates);
    expect(filterDatesForHistoryScope(dates, 'v1.0_legacy')).toEqual(dates);
    expect(sanitizeHistoryScope('invalid')).toBe('v1.2_live');
  });
});
