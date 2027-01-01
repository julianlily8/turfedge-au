import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  CONVEX_LAMBDA,
  FACTOR_DEFINITIONS,
  MAX_WIN_ODDS,
  MIN_WIN_ODDS,
  SOFTMAX_TEMPERATURE,
  priceScoredRunnersV12,
  priceScoredRunnersV20,
  scoreManualRace,
} from './localScorer23pt';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, '../../..');
const GOLDEN_PATH = path.join(REPO_ROOT, 'pipeline/tests/fixtures/pricing_parity_golden.json');
const WEIGHTS_PATH = path.join(REPO_ROOT, 'pipeline/config/factor_weights.json');

interface GoldenScenario {
  id: string;
  description: string;
  input_runners: {
    runner_number: number;
    name: string;
    composite_score: number;
    live_win: number;
    opening_win: number;
    is_scratched: boolean;
  }[];
  expected: {
    runners: {
      rank: number;
      runner_number: number;
      name: string;
      composite_score: number;
      opening_win: number;
      live_win: number;
      rated_price: number;
      is_value_overlay: boolean;
      edge_pct: number;
      probabilities: {
        win: number;
        top2: number;
        top3: number;
        top4: number;
        top10: number;
      };
    }[];
    win_selection_skipped: boolean;
    win_selection_skip_badge: string | null;
    win_selection_is_value_overlay: boolean;
  };
  v2_0_expected?: {
    runners: {
      rank: number;
      runner_number: number;
      rated_price: number;
      is_value_overlay: boolean;
      edge_pct: number;
      no_vig_edge_pct: number;
      probabilities: {
        win: number;
        top2: number;
        top3: number;
        top4: number;
        top10: number;
      };
    }[];
    win_selection_runner_number: number | null;
    win_selection_skipped: boolean;
    win_selection_skip_badge: string | null;
    win_selection_skip_reason: string | null;
    win_selection_no_vig_edge_pct: number;
  };
}

interface GoldenFixture {
  model_version: string;
  pricing_mode: string;
  benter_a: number;
  benter_b: number;
  benter_composite_center: number;
  benter_composite_scale: number;
  min_win_odds: number;
  max_win_odds: number;
  scenarios: GoldenScenario[];
}

const golden = JSON.parse(fs.readFileSync(GOLDEN_PATH, 'utf-8')) as GoldenFixture;
const pyWeights = JSON.parse(fs.readFileSync(WEIGHTS_PATH, 'utf-8')) as {
  model_version: string;
  pricing_mode: string;
  convex_lambda: number;
  softmax_temperature: number;
  min_win_odds: number;
  max_win_odds: number;
  factors: { key: string; weight: number }[];
};

describe('localScorer23pt Python <-> TS pricing & weights parity', () => {
  it('matches pipeline/config/factor_weights.json (v2.0) key-for-key, value-for-value, summing to 100.0', () => {
    expect(pyWeights.model_version).toBe('v2.0');
    expect(FACTOR_DEFINITIONS).toHaveLength(pyWeights.factors.length);
    const tsPairs = FACTOR_DEFINITIONS.map((f) => [f.key, f.weight]);
    const pyPairs = pyWeights.factors.map((f) => [f.key, f.weight]);
    expect(tsPairs).toEqual(pyPairs);

    const totalWeight = FACTOR_DEFINITIONS.reduce((acc, f) => acc + f.weight, 0);
    expect(Math.abs(totalWeight - 100)).toBeLessThan(1e-6);

    // #15 jockey_course_record is 0.0 in v2.0
    expect(FACTOR_DEFINITIONS.find((f) => f.key === 'jockey_course_record')?.weight).toBe(0);
    expect(CONVEX_LAMBDA).toBe(pyWeights.convex_lambda);
    expect(SOFTMAX_TEMPERATURE).toBe(pyWeights.softmax_temperature);
    expect(MIN_WIN_ODDS).toBe(pyWeights.min_win_odds);
    expect(MAX_WIN_ODDS).toBe(pyWeights.max_win_odds);
  });

  it.each(golden.scenarios)('matches Python v1.2 pricing.py on golden scenario: $id', (scenario) => {
    const actual = priceScoredRunnersV12(scenario.input_runners);
    expect(actual).toHaveLength(scenario.expected.runners.length);

    let maxProbDelta = 0;
    for (let i = 0; i < actual.length; i += 1) {
      const act = actual[i];
      const exp = scenario.expected.runners[i];
      expect(act.rank).toBe(exp.rank);
      expect(act.runner_number).toBe(exp.runner_number);
      expect(act.rated_price).toBe(exp.rated_price);
      expect(act.is_value_overlay).toBe(exp.is_value_overlay);
      expect(act.edge_pct).toBe(exp.edge_pct);

      for (const k of ['win', 'top2', 'top3', 'top4', 'top10'] as const) {
        const delta = Math.abs(act.probabilities[k] - exp.probabilities[k]);
        if (delta > maxProbDelta) maxProbDelta = delta;
        expect(delta).toBeLessThanOrEqual(1e-4);
      }
    }
    expect(maxProbDelta).toBeLessThanOrEqual(1e-4);
  });

  it.each(golden.scenarios)('matches Python v2.0 convex_log_pool pricing.py on golden scenario: $id', (scenario) => {
    if (!scenario.v2_0_expected) return;
    const expV2 = scenario.v2_0_expected;
    const actual = priceScoredRunnersV20(scenario.input_runners);
    expect(actual.runners).toHaveLength(expV2.runners.length);

    let maxProbDelta = 0;
    for (let i = 0; i < actual.runners.length; i += 1) {
      const act = actual.runners[i];
      const exp = expV2.runners[i];
      expect(act.rank).toBe(exp.rank);
      expect(act.runner_number).toBe(exp.runner_number);
      expect(act.rated_price).toBe(exp.rated_price);
      expect(act.is_value_overlay).toBe(exp.is_value_overlay);
      expect(act.edge_pct).toBe(exp.edge_pct);
      expect(act.no_vig_edge_pct).toBe(exp.no_vig_edge_pct);

      for (const k of ['win', 'top2', 'top3', 'top4', 'top10'] as const) {
        const delta = Math.abs(act.probabilities[k] - exp.probabilities[k]);
        if (delta > maxProbDelta) maxProbDelta = delta;
        expect(delta).toBeLessThanOrEqual(1e-4);
      }
    }
    expect(maxProbDelta).toBeLessThanOrEqual(1e-4);
    expect(actual.win_selection_runner_number).toBe(expV2.win_selection_runner_number);
    expect(actual.win_selection_skipped).toBe(expV2.win_selection_skipped);
    expect(actual.win_selection_skip_badge).toBe(expV2.win_selection_skip_badge);
    expect(actual.win_selection_skip_reason).toBe(expV2.win_selection_skip_reason);
    expect(actual.win_selection_no_vig_edge_pct).toBe(expV2.win_selection_no_vig_edge_pct);
  });

  it('enforces MIN_WIN_ODDS ($1.50) gate & v2.0 no_qualifying_overlay skip inside scoreManualRace() with zero SRM output', () => {
    const race = scoreManualRace({
      meeting_name: 'Flemington',
      race_number: 1,
      race_name: 'Odds On Test',
      distance: 1200,
      runners: [
        { runner_number: 1, name: 'Heavy Fav', barrier: 1, live_win: 1.3, opening_win: 1.5, last_five: '1111', speedmap: 'Leader', days_since_run: 14, trial_note: 'Sharp trial' },
        { runner_number: 2, name: 'Second', barrier: 4, live_win: 6.5, opening_win: 6.5, last_five: '5678' },
        { runner_number: 3, name: 'Third', barrier: 5, live_win: 11.0, opening_win: 11.0, last_five: '7890' },
        { runner_number: 4, name: 'Fourth', barrier: 6, live_win: 19.0, opening_win: 19.0, last_five: '8909' },
        { runner_number: 5, name: 'Fifth', barrier: 7, live_win: 41.0, opening_win: 41.0, last_five: '9999' },
      ],
    });
    expect(race.model_version).toBe('v2.0');
    expect('srm_combos' in race).toBe(false);
    const fav = race.scored_runners.find((r) => r.runner_number === 1)!;
    expect(fav.live_win).toBe(1.3);
    expect(fav.is_value_overlay).toBe(false);
    // Odds-on $1.30 favorite is never staked (either skipped via no_qualifying_overlay or another runner chosen)
    expect(race.win_selection?.runner_number !== 1 || race.win_selection?.skipped === true).toBe(true);
  });
});
