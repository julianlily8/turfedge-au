import { describe, it, expect } from 'vitest';
import {
  buildScratchedRunnersSummary,
  extractRaceResultsPodium,
  formatPositionMedal,
  partitionAndSortRunners,
} from './raceViewHelpers';
import { computeRaceNoVigEdges } from './modelMetrics';
import type { RaceDoc, ScoredRunner } from './types';

function makeRunner(overrides: Partial<ScoredRunner>): ScoredRunner {
  return {
    rank: 1,
    runner_number: 1,
    name: 'Alpha',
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
    opening_win: 3.5,
    live_win: 3.5,
    rated_price: 3.5,
    is_value_overlay: false,
    edge_pct: 0,
    speedmap_label: 'On-Pace',
    composite_score: 60,
    market_fluc: {
      opening_win: 3.5,
      live_win: 3.5,
      opening_implied_prob: 28.6,
      live_implied_prob: 28.6,
      implied_prob_delta_pct: 0,
      fluc_pct: 0,
      direction: 'Steady',
    },
    probabilities: { win: 0.25, top2: 0.5, top3: 0.7, top4: 0.8, top10: 1 },
    audit_23pt: [],
    ...overrides,
  };
}

describe('partitionAndSortRunners', () => {
  it('separates active vs scratched, identifies market Fav, and supports all 4 sort modes', () => {
    const r1 = makeRunner({ runner_number: 4, name: 'Model Top', live_win: 4.0, rated_price: 3.1, probabilities: { win: 0.34, top2: 0.6, top3: 0.75, top4: 0.85, top10: 1 } });
    const r2 = makeRunner({ runner_number: 2, name: 'Market Fav', live_win: 2.2, rated_price: 2.9, probabilities: { win: 0.32, top2: 0.58, top3: 0.72, top4: 0.84, top10: 1 } });
    const r3 = makeRunner({ runner_number: 1, name: 'Value Mid', live_win: 8.0, rated_price: 5.5, probabilities: { win: 0.18, top2: 0.4, top3: 0.55, top4: 0.7, top10: 1 } });
    const scr = makeRunner({ runner_number: 3, name: 'Scratched Fav', is_scratched: true, live_win: 1.5, probabilities: { win: 0.5, top2: 0.8, top3: 0.9, top4: 0.95, top10: 1 } });

    const runners = [r1, r2, r3, scr];
    const edges = computeRaceNoVigEdges(runners);

    const byRating = partitionAndSortRunners(runners, 'rating', edges);
    expect(byRating.favRunnerNumber).toBe(2); // scratched #3 ignored!
    expect(byRating.scratched.map((r) => r.runner_number)).toEqual([3]);
    expect(byRating.active.map((r) => r.runner_number)).toEqual([4, 2, 1]);

    expect(partitionAndSortRunners(runners, 'number', edges).active.map((r) => r.runner_number)).toEqual([1, 2, 4]);
    expect(partitionAndSortRunners(runners, 'market', edges).active.map((r) => r.runner_number)).toEqual([2, 4, 1]);
    // r3 (#1) has huge positive edge vs fair (pModel 0.18 vs pNoVig ~0.125/0.83 = 0.15 -> +20%)
    expect(partitionAndSortRunners(runners, 'edge', edges).active[0].runner_number).toBe(1);
  });
});

describe('extractRaceResultsPodium', () => {
  it('extracts 1st–4th podium + 5+ full field, suppresses bogus 0.0L on non-winners, and omits absent Place dividends', () => {
    const race = {
      race_id: 'r-res',
      settled: true,
      scored_runners: [
        makeRunner({ runner_number: 2, name: 'Winner', barrier: 3, jockey: 'J. McDonald', trainer: 'C. Waller', live_win: 3.0 }),
        makeRunner({ runner_number: 1, name: 'Runner Up', barrier: 1, jockey: 'N. Rawiller', trainer: 'G. Waterhouse', live_win: 2.5 }),
        makeRunner({ runner_number: 5, name: 'Third', barrier: 5, live_win: 6.0 }),
        makeRunner({ runner_number: 7, name: 'Fourth', barrier: 7, live_win: 11.0 }),
        makeRunner({ runner_number: 9, name: 'Fifth', barrier: 9, live_win: 15.0 }),
      ],
      win_selection: { runner_number: 1, name: 'Runner Up' },
      final_sp_by_runner: { '2': 2.8, '1': 2.4 },
      results: [
        { position: 1, runner_number: 2, name: 'Winner', barrier: 3, margin_length: 0.0 },
        { position: 2, runner_number: 1, name: 'Runner Up', barrier: 1, margin_length: 0.6 },
        { position: 3, runner_number: 5, name: 'Third', barrier: 5, margin_length: 1.5 },
        { position: 4, runner_number: 7, name: 'Fourth', barrier: 7, margin_length: 0.0 }, // bogus 0.0L on 4th -> suppressed
        { position: 5, runner_number: 9, name: 'Fifth', barrier: 9, margin_length: 3.4 },
      ],
    } as unknown as RaceDoc;

    const data = extractRaceResultsPodium(race);
    expect(data.podium).toHaveLength(4);
    expect(data.fullField).toHaveLength(1);
    expect(data.podium[0].winOdds).toBe(2.8);
    expect(data.podium[0].winOddsLabel).toBe('SP');
    expect(data.podium[0].placeOdds).toBeNull(); // never fabricated!
    expect(data.podium[0].marginText).toBeNull(); // winner omits 0.0L beaten margin
    expect(data.podium[1].marginText).toBe('0.6L');
    expect(data.podium[3].marginText).toBeNull(); // 0.0L suppressed for 4th!
    expect(data.topPickOutcome?.label).toBe('Top Pick #1 · 2nd');
    expect(formatPositionMedal(5)).toBe('5th');
  });
});

describe('buildScratchedRunnersSummary', () => {
  it('sums per-horse win deductions (2c + 7c + 10c = 19c/$), handles 0c/$ early scratchings, omits missing c/$, and merges legacy scratched_numbers', () => {
    const race = {
      race_id: 'twba-r1',
      scored_runners: [
        makeRunner({ runner_number: 1, name: 'Active One', is_scratched: false }),
        makeRunner({ runner_number: 2, name: 'Active Two', is_scratched: false }),
        makeRunner({ runner_number: 8, name: 'Late Scr No Ded', is_scratched: true }),
      ],
      scratched_runners: [
        { runner_number: 3, name: 'Scr Two Cents', is_scratched: true as const, win_deduction_cents: 2, deduction_source: 'official' as const },
        { runner_number: 4, name: 'Scr Seven Cents', is_scratched: true as const, win_deduction_cents: 7, place_deduction_cents: 5, deduction_source: 'official' as const },
        { runner_number: 5, name: 'Scr Ten Cents', is_scratched: true as const, win_deduction_cents: 10, deduction_source: 'official' as const },
        { runner_number: 6, name: 'Early Zero', is_scratched: true as const, win_deduction_cents: 0, deduction_source: 'official' as const },
      ],
      scratched_numbers: [3, 4, 5, 6, 8, 9],
    } as unknown as RaceDoc;

    const summary = buildScratchedRunnersSummary(race);
    expect(summary.runners.map((r) => r.runner_number)).toEqual([3, 4, 5, 6, 8, 9]);
    expect(summary.totalWinDeductionCents).toBe(19);
    expect(summary.summaryText).toBe('6 scratched · Total win deduction: 19c/$');
    expect(summary.runners.find((r) => r.runner_number === 4)?.deductionBadge).toBe('7c/$ win ded. · 5c/$ pl.');
    expect(summary.runners.find((r) => r.runner_number === 6)?.deductionBadge).toBe('0c/$ · early scr.');
    // Missing/null deduction omits c/$ cleanly (never fabricates!)
    expect(summary.runners.find((r) => r.runner_number === 8)?.deductionBadge).toBeNull();
    // Legacy scratched_numbers-only entry still surfaces cleanly at the bottom
    expect(summary.runners.find((r) => r.runner_number === 9)?.name).toBe('Runner #9');
    expect(summary.runners.find((r) => r.runner_number === 9)?.deductionBadge).toBeNull();
    // Active partition stays strictly active-only
    expect(partitionAndSortRunners(race.scored_runners, 'rating').active.map((r) => r.runner_number)).toEqual([1, 2]);
  });
});
