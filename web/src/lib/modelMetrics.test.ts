import { describe, it, expect } from 'vitest';
import { computeClvAndCalibration, computeRaceNoVigEdges } from './modelMetrics';
import { getRunnerSingleTag } from './plainLabels';
import { priceScoredRunnersV12, priceScoredRunnersV20, scoreManualRace } from './localScorer23pt';
import type { RaceDoc, ScoredRunner, SettlementDoc, SettledWinBet } from './types';

function makeRunner(overrides: Partial<ScoredRunner>): ScoredRunner {
  return {
    rank: 1,
    runner_number: 1,
    name: 'Test Runner',
    barrier: 1,
    jockey: 'J. McDonald',
    trainer: 'C. Waller',
    apprentice_claim_kg: 0,
    weight_allocated: 57,
    weight_carried: 57,
    gear: '',
    sire: '',
    dam: '',
    last_twenty_starts: '121',
    opening_win: 3.0,
    live_win: 3.0,
    rated_price: 2.8,
    is_value_overlay: false,
    edge_pct: 0,
    speedmap_label: 'On-Pace',
    composite_score: 58,
    market_fluc: {
      opening_win: 3.0,
      live_win: 3.0,
      opening_implied_prob: 33.3,
      live_implied_prob: 33.3,
      implied_prob_delta_pct: 0,
      fluc_pct: 0,
      direction: 'Steady',
    },
    probabilities: { win: 0.35, top2: 0.6, top3: 0.75, top4: 0.85, top10: 1 },
    audit_23pt: [],
    ...overrides,
  };
}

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
    tote_sp: 3.2,
    live_price: 3.6,
    rated_price: 3.1,
    return: 35,
    profit: 25,
    is_value_overlay: false,
    fluc_direction: 'Steady',
    fluc_pct: 0,
    ...overrides,
  };
}

function makeSettlement(overrides: Partial<SettlementDoc> = {}): SettlementDoc {
  return {
    settlement_id: 'r-1',
    kind: 'race',
    model_version: 'v1.2',
    race_id: 'r-1',
    date: '2026-12-23',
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
    win_all: makeWinBet(),
    ...overrides,
  };
}

describe('computeRaceNoVigEdges & $151 cap immunity', () => {
  it('computes exact multiplicative 100% no-vig edges from unclipped probabilities.win and never flags $201-$301 cap artifacts', () => {
    // Market overround: 1/2.5 (0.40) + 1/2.5 (0.40) + 1/5.0 (0.20) + 1/5.0 (0.20) + 1/201 (0.004975) = 1.204975
    const r1 = makeRunner({
      runner_number: 1,
      name: 'Fav Strong',
      live_win: 2.5,
      rated_price: 2.63,
      probabilities: { win: 0.38, top2: 0.65, top3: 0.8, top4: 0.9, top10: 1 },
    });
    const r2 = makeRunner({
      runner_number: 2,
      rank: 2,
      name: 'Fav Weak',
      live_win: 2.5,
      rated_price: 3.33,
      probabilities: { win: 0.30, top2: 0.55, top3: 0.72, top4: 0.85, top10: 1 },
    });
    const r3 = makeRunner({
      runner_number: 3,
      rank: 3,
      name: 'Mid Runner',
      live_win: 5.0,
      rated_price: 5.88,
      probabilities: { win: 0.17, top2: 0.35, top3: 0.5, top4: 0.65, top10: 1 },
    });
    const r4 = makeRunner({
      runner_number: 4,
      rank: 4,
      name: 'Mid Runner 2',
      live_win: 5.0,
      rated_price: 6.76,
      probabilities: { win: 0.148, top2: 0.3, top3: 0.45, top4: 0.6, top10: 1 },
    });
    // $201 outsider with stored stale is_value_overlay=true from $151 cap artifact, but unclipped p_win = 0.002 (< pNoVig ~0.00413)
    const r5 = makeRunner({
      runner_number: 5,
      rank: 5,
      name: 'Capped Longshot',
      live_win: 201.0,
      rated_price: 151.0,
      is_value_overlay: true,
      probabilities: { win: 0.002, top2: 0.01, top3: 0.02, top4: 0.04, top10: 1 },
    });

    const edges = computeRaceNoVigEdges([r1, r2, r3, r4, r5]);

    const e1 = edges.get(1)!;
    // pNoVig for r1 = (1/2.5) / 1.204975 = 0.331957 -> fairOdds ~ 3.01 -> edge = (0.38 / 0.331957 - 1) * 100 = +14.5%
    expect(e1.pNoVig).toBeCloseTo(0.332, 3);
    expect(e1.fairOdds).toBeCloseTo(3.01, 2);
    expect(e1.edgePct).toBeCloseTo(14.5, 1);
    expect(e1.isModelLean).toBe(true);

    const e2 = edges.get(2)!;
    expect(e2.edgePct).toBeLessThan(0);
    expect(e2.isModelLean).toBe(false);

    const e5 = edges.get(5)!;
    expect(e5.edgePct).toBeLessThan(-40);
    expect(e5.isModelLean).toBe(false);

    // Runner row tag surfaces 'Firming' on r1 (not swallowed by model lean) and NEVER flags the $201 capped longshot as a model lean
    expect(getRunnerSingleTag(r1, null, e1)?.label).toBe('Firming');
    expect(getRunnerSingleTag(r5, null, e5)?.tone).not.toBe('lean');
  });

  it('prevents $151 rated_price cap from creating fake overlays in v1.2 and v2.0 localScorer23pt', () => {
    // v1.2 Benter log-pool cap immunity
    const v12 = priceScoredRunnersV12([
      { runner_number: 1, name: 'Short Fav', composite_score: 68, live_win: 1.8, opening_win: 1.8 },
      { runner_number: 2, name: 'Second', composite_score: 56, live_win: 3.5, opening_win: 3.5 },
      { runner_number: 3, name: 'Third', composite_score: 50, live_win: 6.0, opening_win: 6.0 },
      { runner_number: 4, name: 'Extreme Roughie', composite_score: 36, live_win: 301.0, opening_win: 301.0 },
    ]);
    const roughieV12 = v12.find((r) => r.runner_number === 4)!;
    expect(roughieV12.rated_price).toBe(151);
    expect(roughieV12.is_value_overlay).toBe(false);
    expect(roughieV12.edge_pct).toBeLessThan(0);

    // v2.0 convex log-pool cap immunity in a larger field (unclippedFair > live_win, capped at $151)
    const v20Field = Array.from({ length: 14 }, (_, i) => ({
      runner_number: i + 1,
      name: i === 13 ? 'Extreme Roughie' : `Runner ${i + 1}`,
      composite_score: i === 13 ? 28 : 62 - i * 1.5,
      live_win: i === 13 ? 301.0 : 4.0 + i * 1.8,
      opening_win: i === 13 ? 301.0 : 4.0 + i * 1.8,
    }));
    const v20 = priceScoredRunnersV20(v20Field);
    const roughieV20 = v20.runners.find((r) => r.runner_number === 14)!;
    expect(roughieV20.rated_price).toBe(151);
    expect(roughieV20.is_value_overlay).toBe(false);
    expect(roughieV20.edge_pct).toBeLessThan(0);
    // And manual race scorer never selects $301 roughie (> $15 MAX_WIN_ODDS)
    const manualRace = scoreManualRace({
      meeting_name: 'Randwick',
      race_number: 1,
      race_name: 'Test',
      distance: 1200,
      runners: [
        { runner_number: 1, name: 'Short Fav', barrier: 1, live_win: 1.8, opening_win: 1.8, last_five: '111' },
        { runner_number: 2, name: 'Second', barrier: 2, live_win: 3.5, opening_win: 3.5, last_five: '221' },
        { runner_number: 3, name: 'Third', barrier: 3, live_win: 6.0, opening_win: 6.0, last_five: '332' },
        { runner_number: 4, name: 'Extreme Roughie', barrier: 4, live_win: 301.0, opening_win: 301.0, last_five: '999' },
      ],
    });
    expect(manualRace.win_selection?.runner_number).not.toBe(4);
  });
});

describe('computeClvAndCalibration', () => {
  it('computes CLV vs Closing SP, Log-Loss, Brier, and same-pick paired Legacy delta without flipped-pick distortion', () => {
    const s1 = makeSettlement({
      settlement_id: 'r-1',
      race_id: 'r-1',
      win_all: makeWinBet({ runner_number: 1, won: true, live_price: 4.0, tote_sp: 3.2, rated_price: 2.5 }), // CLV +25%, p=0.40, y=1
      shadow_v1_0: {
        model_version: 'v1.0',
        win_all: makeWinBet({ runner_number: 1, won: true, live_price: 4.0, tote_sp: 3.2, rated_price: 4.0 }), // same horse, worse p=0.25, y=1
      },
    });
    const s2 = makeSettlement({
      settlement_id: 'r-2',
      race_id: 'r-2',
      win_all: makeWinBet({ runner_number: 2, won: false, live_price: 3.0, tote_sp: 3.2, rated_price: 4.0 }), // CLV -6.25%, p=0.25, y=0
      shadow_v1_0: {
        model_version: 'v1.0',
        win_all: makeWinBet({ runner_number: 2, won: false, live_price: 3.0, tote_sp: 3.2, rated_price: 2.0 }), // same horse, worse p=0.50, y=0
      },
    });
    // Flipped-pick race: v1.2 picked #6 Winner @ $6.00 (W=1) while Legacy picked #9 Loser @ $5.50 (W=0).
    // Must NOT distort binary LL delta against v1.2 because the two forecasts evaluate different horses/events.
    const sFlipped = makeSettlement({
      settlement_id: 'r-3',
      race_id: 'r-3',
      win_all: makeWinBet({ runner_number: 6, won: true, live_price: 6.0, tote_sp: undefined, rated_price: 6.0 }),
      shadow_v1_0: {
        model_version: 'v1.0',
        win_all: makeWinBet({ runner_number: 9, won: false, live_price: 5.5, tote_sp: undefined, rated_price: 5.5 }),
      },
    });

    const summary = computeClvAndCalibration([s1, s2, sFlipped], { compareShadow: true });
    expect(summary.clvSampleCount).toBe(2);
    expect(summary.beatCloseCount).toBe(1);
    expect(summary.beatClosePct).toBe(50);
    // mean CLV = (25 + (-6.25)) / 2 = +9.375 -> +9.4%
    expect(summary.meanClvPct).toBeCloseTo(9.4, 1);

    expect(summary.calibrationSampleCount).toBe(3);
    // Only the 2 same-pick races (s1, s2) enter the paired binary LL comparison, where v1.2 beats Legacy cleanly (negative delta)
    expect(summary.pairedShadowCount).toBe(2);
    expect(summary.logLossDelta).not.toBeNull();
    expect(summary.logLossDelta!).toBeLessThan(0);
    expect(summary.brierDelta!).toBeLessThan(0);
  });

  it('computes full-field 100% No-Vig SP CLV when auditRaces with final_sp_by_runner are loaded', () => {
    const s1 = makeSettlement({
      settlement_id: 'r-sp',
      race_id: 'r-sp',
      win_all: makeWinBet({ runner_number: 1, live_price: 4.0, tote_sp: 3.0, rated_price: 3.5 }),
    });
    const raceDoc = {
      race_id: 'r-sp',
      scored_runners: [
        makeRunner({ runner_number: 1, live_win: 4.0, probabilities: { win: 0.3, top2: 0.5, top3: 0.7, top4: 0.8, top10: 1 } }),
        makeRunner({ runner_number: 2, live_win: 2.0, probabilities: { win: 0.5, top2: 0.7, top3: 0.85, top4: 0.9, top10: 1 } }),
        makeRunner({ runner_number: 3, live_win: 4.0, probabilities: { win: 0.2, top2: 0.4, top3: 0.6, top4: 0.7, top10: 1 } }),
      ],
      final_sp_by_runner: { '1': 3.0, '2': 2.2, '3': 4.5 },
    } as unknown as RaceDoc;

    const summary = computeClvAndCalibration([s1], { auditRaces: [raceDoc] });
    expect(summary.noVigClvSampleCount).toBe(1);
    expect(summary.meanNoVigClvPct).toBeGreaterThan(20);
  });
});
