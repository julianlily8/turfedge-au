import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  BENTER_A,
  BENTER_B,
  BENTER_COMPOSITE_CENTER,
  BENTER_COMPOSITE_SCALE,
  FACTOR_DEFINITIONS,
  MAX_WIN_ODDS,
  MIN_WIN_ODDS,
  priceScoredRunnersV12,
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
  benter_a: number;
  benter_b: number;
  benter_composite_center: number;
  benter_composite_scale: number;
  min_win_odds: number;
  max_win_odds: number;
  factors: { key: string; weight: number }[];
};

describe('localScorer23pt Python <-> TS pricing & weights parity', () => {
  it('matches pipeline/config/factor_weights.json key-for-key, value-for-value, summing to 100.0', () => {
    expect(FACTOR_DEFINITIONS).toHaveLength(pyWeights.factors.length);
    const tsPairs = FACTOR_DEFINITIONS.map((f) => [f.key, f.weight]);
    const pyPairs = pyWeights.factors.map((f) => [f.key, f.weight]);
    expect(tsPairs).toEqual(pyPairs);

    const totalWeight = FACTOR_DEFINITIONS.reduce((acc, f) => acc + f.weight, 0);
    expect(Math.abs(totalWeight - 100)).toBeLessThan(1e-6);

    expect(BENTER_A).toBe(pyWeights.benter_a);
    expect(BENTER_B).toBe(pyWeights.benter_b);
    expect(BENTER_COMPOSITE_CENTER).toBe(pyWeights.benter_composite_center);
    expect(BENTER_COMPOSITE_SCALE).toBe(pyWeights.benter_composite_scale);
    expect(MIN_WIN_ODDS).toBe(pyWeights.min_win_odds);
    expect(MAX_WIN_ODDS).toBe(pyWeights.max_win_odds);
  });

  it.each(golden.scenarios)('matches Python pricing.py on golden scenario: $id', (scenario) => {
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

  it('enforces MIN_WIN_ODDS ($1.50) gate inside scoreManualRace() for heavy favorites with positive edge', () => {
    const race = scoreManualRace({
      meeting_name: 'Flemington',
      race_number: 1,
      race_name: 'Odds On Test',
      distance: 1200,
      runners: [
        { runner_number: 1, name: 'Heavy Fav', barrier: 1, live_win: 1.3, opening_win: 1.5, last_five: '1111', speedmap: 'Leader', days_since_run: 14, trial_note: 'Sharp trial' },
        { runner_number: 2, name: 'Second', barrier: 4, live_win: 6.5, opening_win: 6.5, last_five: '5678' },
        { runner_number: 3, name: 'Third', barrier: 5, live_win: 11.0, opening_win: 11.0, last_five: '7890' },
        { runner_number: 4, name: 'Fourth', barrier: 6, live_win: 21.0, opening_win: 21.0, last_five: '8909' },
        { runner_number: 5, name: 'Fifth', barrier: 7, live_win: 41.0, opening_win: 41.0, last_five: '9999' },
      ],
    });
    const fav = race.scored_runners.find((r) => r.runner_number === 1)!;
    expect(fav.live_win).toBe(1.3);
    expect(fav.edge_pct).toBeGreaterThan(0);
    expect(fav.is_value_overlay).toBe(false);
    expect(race.win_selection?.skipped).toBe(true);
    expect(race.win_selection?.is_value_overlay).toBe(false);
  });
});
