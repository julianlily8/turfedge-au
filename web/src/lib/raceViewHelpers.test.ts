import { describe, it, expect } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {
  buildScratchedRunnersSummary,
  extractRaceResultsPodium,
  formatDeductionDollars,
  formatPositionMedal,
  getFavouriteNumbers,
  partitionAndSortRunners,
} from './raceViewHelpers';
import { JockeySilk } from '../components/JockeySilk';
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
    expect(Array.from(byRating.favRunnerNumbers)).toEqual([2]);
    expect(byRating.favBadgeLabel).toBe('FAV');
    expect(byRating.scratched.map((r) => r.runner_number)).toEqual([3]);
    expect(byRating.active.map((r) => r.runner_number)).toEqual([4, 2, 1]);

    expect(partitionAndSortRunners(runners, 'number', edges).active.map((r) => r.runner_number)).toEqual([1, 2, 4]);
    expect(partitionAndSortRunners(runners, 'market', edges).active.map((r) => r.runner_number)).toEqual([2, 4, 1]);
    // r3 (#1) has huge positive edge vs fair (pModel 0.18 vs pNoVig ~0.125/0.83 = 0.15 -> +20%)
    expect(partitionAndSortRunners(runners, 'edge', edges).active[0].runner_number).toBe(1);
  });
});

describe('getFavouriteNumbers', () => {
  it('returns FAV for a sole shortest-priced active runner', () => {
    const res = getFavouriteNumbers([
      makeRunner({ runner_number: 1, live_win: 2.4 }),
      makeRunner({ runner_number: 2, live_win: 3.1 }),
      makeRunner({ runner_number: 3, live_win: 5.5 }),
    ]);
    expect(res.label).toBe('FAV');
    expect(res.minPrice).toBe(2.4);
    expect(Array.from(res.numbers)).toEqual([1]);
  });

  it('returns =FAV for a 2-way equal favourite tie (and respects <0.001 float tolerance)', () => {
    const runners = [
      makeRunner({ runner_number: 2, live_win: 2.8 }),
      makeRunner({ runner_number: 5, live_win: 2.8004 }),
      makeRunner({ runner_number: 9, live_win: 4.6 }),
    ];
    const res = getFavouriteNumbers(runners);
    expect(res.label).toBe('=FAV');
    expect(res.minPrice).toBe(2.8);
    expect(Array.from(res.numbers).sort((a, b) => a - b)).toEqual([2, 5]);

    const parted = partitionAndSortRunners(runners, 'rating');
    expect(parted.favBadgeLabel).toBe('=FAV');
    expect(parted.favRunnerNumbers.has(2)).toBe(true);
    expect(parted.favRunnerNumbers.has(5)).toBe(true);
    expect(parted.favRunnerNumbers.has(9)).toBe(false);
  });

  it('returns =FAV for a 3-way equal favourite tie', () => {
    const res = getFavouriteNumbers([
      makeRunner({ runner_number: 1, live_win: 3.5 }),
      makeRunner({ runner_number: 4, live_win: 3.5 }),
      makeRunner({ runner_number: 7, live_win: 3.5 }),
      makeRunner({ runner_number: 8, live_win: 6.0 }),
    ]);
    expect(res.label).toBe('=FAV');
    expect(Array.from(res.numbers).sort((a, b) => a - b)).toEqual([1, 4, 7]);
  });

  it('ignores scratched runners even when priced shorter than active runners', () => {
    const res = getFavouriteNumbers([
      makeRunner({ runner_number: 1, live_win: 1.4, is_scratched: true }),
      makeRunner({ runner_number: 3, live_win: 3.2, is_scratched: false }),
      makeRunner({ runner_number: 6, live_win: 3.2, is_scratched: false }),
      makeRunner({ runner_number: 8, live_win: 8.5, is_scratched: false }),
    ]);
    expect(res.label).toBe('=FAV');
    expect(res.minPrice).toBe(3.2);
    expect(Array.from(res.numbers).sort((a, b) => a - b)).toEqual([3, 6]);
  });

  it('ignores missing, zero, <= 1.0, or NaN odds cleanly', () => {
    const empty = getFavouriteNumbers([
      makeRunner({ runner_number: 1, live_win: 0 }),
      makeRunner({ runner_number: 2, live_win: 1.0 }),
      makeRunner({ runner_number: 3, live_win: Number.NaN }),
      makeRunner({ runner_number: 4, live_win: undefined as unknown as number }),
    ]);
    expect(empty.label).toBeNull();
    expect(empty.minPrice).toBeNull();
    expect(empty.numbers.size).toBe(0);

    const mixed = getFavouriteNumbers([
      makeRunner({ runner_number: 1, live_win: 0 }),
      makeRunner({ runner_number: 2, live_win: 1.0 }),
      makeRunner({ runner_number: 5, live_win: 4.2 }),
    ]);
    expect(mixed.label).toBe('FAV');
    expect(Array.from(mixed.numbers)).toEqual([5]);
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

  it('detects client-side Dead Heat in any position (e.g. Dead Heat for 2nd) and labels 2nd = cleanly', () => {
    const race = {
      race_id: 'r-dh2',
      settled: true,
      scored_runners: [
        makeRunner({ runner_number: 1, name: 'Solo Winner', barrier: 1, live_win: 2.5 }),
        makeRunner({ runner_number: 2, name: 'Joint Second A', barrier: 2, live_win: 4.0 }),
        makeRunner({ runner_number: 5, name: 'Joint Second B', barrier: 5, live_win: 6.5 }),
        makeRunner({ runner_number: 8, name: 'Fourth Home', barrier: 8, live_win: 12.0 }),
      ],
      win_selection: { runner_number: 2, name: 'Joint Second A' },
      results: [
        { position: 1, runner_number: 1, name: 'Solo Winner', barrier: 1, margin_length: 0 },
        { position: 2, runner_number: 2, name: 'Joint Second A', barrier: 2, margin_length: 0.4 },
        { position: 2, runner_number: 5, name: 'Joint Second B', barrier: 5, margin_length: 0.4 },
        { position: 4, runner_number: 8, name: 'Fourth Home', barrier: 8, margin_length: 1.8 },
      ],
    } as unknown as RaceDoc;

    const data = extractRaceResultsPodium(race);
    expect(data.deadHeatPositions).toEqual([2]);
    expect(data.deadHeatSummary).toBe('Dead Heat for 2nd');
    expect(data.podium[1].isDeadHeat).toBe(true);
    expect(data.podium[1].positionLabel).toBe('2nd =');
    expect(data.podium[2].isDeadHeat).toBe(true);
    expect(data.podium[2].positionLabel).toBe('2nd =');
    expect(data.topPickOutcome?.label).toBe('Top Pick #2 · 2nd = (DH)');
  });
});

describe('buildScratchedRunnersSummary', () => {
  it('handles all 4 deduction states (applied, none, pre_market, unknown), sums Win & Place totals ($0.15+$0.12=$0.27 win, $0.13+$0.12=$0.25 place), formats AU timestamps, and excludes scratched runners from active count', () => {
    const race = {
      race_id: 'ef-r3',
      scored_runners: [
        makeRunner({ runner_number: 1, name: 'Active One', is_scratched: false }),
        makeRunner({ runner_number: 2, name: 'Active Two', is_scratched: false }),
        makeRunner({ runner_number: 16, name: 'Late Scr Unknown Ded', is_scratched: true }),
      ],
      scratched_runners: [
        {
          runner_number: 3,
          name: 'Ramp It Up',
          barrier: 15,
          jockey: 'Unknown',
          trainer: 'Barry Lockwood',
          silk_url: 'https://cdn.prod.pricekinetics.com/silks/ramp-it-up_64x64.png',
          is_scratched: true as const,
          deduction_status: 'pre_market' as const,
          win_deduction_cents: 0,
          place_deduction_cents: 0,
          deduction_source: 'official' as const,
          scratch_time_utc: '2026-12-22T01:48:56+00:00',
        },
        {
          runner_number: 6,
          name: 'Call Da Vinci',
          barrier: 7,
          jockey: '',
          trainer: 'Richard Laming',
          silk_url: 'https://cdn.prod.pricekinetics.com/silks/call-da-vinci_64x64.png',
          is_scratched: true as const,
          deduction_status: 'applied' as const,
          win_deduction_cents: 15,
          place_deduction_cents: 13,
          deduction_source: 'official' as const,
          scratch_time_utc: '2026-12-24T20:36:56+00:00',
        },
        {
          runner_number: 12,
          name: 'The Grey One',
          barrier: 11,
          jockey: 'Tim Clark',
          trainer: 'Michael Freedman',
          silk_url: 'https://cdn.prod.pricekinetics.com/silks/the-grey-one_64x64.png',
          is_scratched: true as const,
          deduction_status: 'applied' as const,
          win_deduction_cents: 12,
          place_deduction_cents: 12,
          deduction_source: 'official' as const,
          scratch_time_utc: '2026-12-25T20:54:47+00:00',
        },
        {
          runner_number: 15,
          name: 'Zia Maria',
          barrier: 9,
          jockey: 'Jade Hampson',
          trainer: 'Barry Lockwood',
          silk_url: 'https://cdn.prod.pricekinetics.com/silks/zia-maria_64x64.png',
          is_scratched: true as const,
          deduction_status: 'none' as const,
          win_deduction_cents: 0,
          place_deduction_cents: 0,
          pre_scratch_win_odds: 46,
          deduction_source: 'official' as const,
          scratch_time_utc: '2026-12-25T21:13:49+00:00',
        },
      ],
      scratched_numbers: [3, 6, 12, 15, 16, 18],
    } as unknown as RaceDoc;

    const summary = buildScratchedRunnersSummary(race);
    expect(summary.runners.map((r) => r.runner_number)).toEqual([3, 6, 12, 15, 16, 18]);
    expect(summary.totalWinDeductionCents).toBe(27);
    expect(summary.totalPlaceDeductionCents).toBe(25);
    expect(summary.hasAnyAppliedDeduction).toBe(true);
    expect(summary.headerChipText).toBe('Deductions: $0.27 win');
    expect(summary.summaryText).toBe('6 scratched · Total deductions: $0.27 win · $0.25 place');
    expect(formatDeductionDollars(27)).toBe('$0.27');

    const r3 = summary.runners.find((r) => r.runner_number === 3)!;
    expect(r3.deductionStatus).toBe('pre_market');
    expect(r3.jockey).toBe(''); // 'Unknown' stripped cleanly
    expect(r3.deductionBadge).toBeNull();

    const r6 = summary.runners.find((r) => r.runner_number === 6)!;
    expect(r6.deductionStatus).toBe('applied');
    expect(r6.deductionBadge).toBe('$0.15 win · $0.13 place');
    expect(r6.scratchTimeLabel).toBe('25 Dec 07:36');

    const r12 = summary.runners.find((r) => r.runner_number === 12)!;
    expect(r12.deductionStatus).toBe('applied');
    expect(r12.jockey).toBe('Tim Clark');

    const r15 = summary.runners.find((r) => r.runner_number === 15)!;
    expect(r15.deductionStatus).toBe('none');
    expect(r15.deductionBadge).toBe('No deductions');

    const r16 = summary.runners.find((r) => r.runner_number === 16)!;
    expect(r16.deductionStatus).toBe('unknown');
    expect(r16.deductionBadge).toBeNull();

    const r18 = summary.runners.find((r) => r.runner_number === 18)!;
    expect(r18.name).toBe('Runner #18');
    expect(r18.deductionStatus).toBe('unknown');

    // Active partition stays strictly active-only
    expect(partitionAndSortRunners(race.scored_runners, 'rating').active.map((r) => r.runner_number)).toEqual([1, 2]);
  });

  it('renders neutral muted blank silk outline when scratched silkUrl is missing (never hashed colours), and dimmed real silk when silkUrl exists', () => {
    const missingHtml = renderToStaticMarkup(
      createElement(JockeySilk, { runnerName: 'The Grey One', runnerNumber: 12, silkUrl: '', scratched: true })
    );
    expect(missingHtml).toContain('data-silk-mode="neutral-outline"');
    expect(missingHtml).not.toContain('data-silk-mode="svg"');
    expect(missingHtml).not.toContain('#1B5E20'); // no hashed random palette

    const realHtml = renderToStaticMarkup(
      createElement(JockeySilk, {
        runnerName: 'The Grey One',
        runnerNumber: 12,
        silkUrl: 'https://cdn.prod.pricekinetics.com/silks/the-grey-one_64x64.png',
        scratched: true,
      })
    );
    expect(realHtml).toContain('data-silk-mode="image-scratched"');
    expect(realHtml).toContain('opacity-45');
    expect(realHtml).toContain('the-grey-one_64x64.png');
  });
});
