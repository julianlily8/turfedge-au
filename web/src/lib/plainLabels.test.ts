import { describe, it, expect } from 'vitest';
import { getDeterministicSilkSpec } from '../components/JockeySilk';
import {
  cleanFactorReason,
  fixSingularPlural,
  formatPlainBiasSummary,
  formatRailPosition,
  formatRunnerFlucStrip,
  formatSkipLabel,
  formatTrackCondition,
  getFormGroupForFactor,
  getPlainFactorLabel,
} from './plainLabels';
import type { ScoredRunner } from './types';

describe('Formline plain-English helpers & deterministic silks', () => {
  it('formats track conditions, rail positions, and over-$15 watch labels cleanly', () => {
    expect(formatTrackCondition('Good4')).toBe('Good 4');
    expect(formatTrackCondition('Soft5')).toBe('Soft 5');
    expect(formatRailPosition('True')).toBe('Rail True');
    expect(formatRailPosition('+4m Entire')).toBe('Rail +4m Entire');
    expect(formatSkipLabel('Skipped: Live odds $18.00 > $15.00 max cap', 'SKIP · MAX ODDS > $15')).toBe(
      'Over $15 · Watch'
    );
    expect(formatSkipLabel('Skipped: Live odds $1.25 < $1.50 min')).toBe('Under $1.50 · Watch');
  });

  it('maps snake_case factor keys into plain-English labels and the 8 Form Breakdown groups', () => {
    expect(getFormGroupForFactor('adjusted_sectionals')).toBe('Speed');
    expect(getFormGroupForFactor('recent_trials')).toBe('Trials');
    expect(getFormGroupForFactor('barrier_geometry')).toBe('Track & Draw');
    expect(getFormGroupForFactor('jockey_form')).toBe('Jockey');
    expect(getFormGroupForFactor('trainer_form')).toBe('Trainer');
    expect(getFormGroupForFactor('market_fluc')).toBe('Market Moves');
    expect(getFormGroupForFactor('stewards_comments')).toBe('Stewards');
    expect(getFormGroupForFactor('youtube_transcripts')).toBe('Media');
    expect(getPlainFactorLabel('market_fluc')).not.toContain('_');
  });

  it('translates raw bias strings, Bayes SR formulas, market fluc jargon, and singular/plural cleanly', () => {
    expect(
      formatPlainBiasSummary(
        'Track shift (Wet -> Dry) reset at R3 · From 4 race(s): Pace=Neutral (2 on-pace / 1 closers) | Rail/Draw=Inside (3 inside / 0 wide)'
      )
    ).toBe(
      'Track dried out (Wet to dry) — reset at R3 · After 4 races: Even pace so far (2 on-pace, 1 closer) · Inside barriers favoured (3 inside, 0 wide)'
    );

    expect(
      cleanFactorReason(
        'Billy Egan: 8W/20P from 50 rides (16.0% raw -> 15.2% Bayes SR, k=25)',
        true,
        'jockey_form'
      )
    ).toBe('Billy Egan: 8 wins, 20 placings from last 50 rides (16%)');

    expect(
      cleanFactorReason(
        'Billy Egan on Buccleuch: 6W/3P from 12 rides (50% raw -> 26.8% Bayes SR, k=6)',
        true,
        'jockey_horse_affinity'
      )
    ).toBe('Billy Egan on Buccleuch: 6 wins, 3 placings from 12 rides');

    expect(
      cleanFactorReason('Steady (+2.4% rel, +1.2pp implied): $2.10 → $2.05', true, 'market_fluc')
    ).toBe('Steady: $2.10 → $2.05');

    expect(fixSingularPlural('1 closers across 3 race(s) and 1 ride(s)')).toBe(
      '1 closer across 3 races and 1 ride'
    );
  });

  it('builds optional multi-point fluc strip only when >= 2 distinct prices exist', () => {
    const withFlucs = { price_flucs: [12, 9.5, 9.5, 7.5, 6] } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(withFlucs)).toBe('Open $12.00 → $9.50 → $7.50 → $6.00');

    const withHistory = {
      price_history: [
        { ts: '2026-12-26T00:00:00Z', price: 5.5 },
        { ts: '2026-12-26T01:00:00Z', price: 4.2 },
      ],
    } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(withHistory)).toBe('Open $5.50 → $4.20');

    const legacy = { opening_win: 4.0, live_win: 3.5 } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(legacy)).toBeNull();
  });

  it('generates stable, deterministic racing silks for every runner including debutants', () => {
    const a1 = getDeterministicSilkSpec('Harbour Sovereign', 1);
    const a2 = getDeterministicSilkSpec('Harbour Sovereign', 1);
    const b1 = getDeterministicSilkSpec('Southern Tempest', 2);
    expect(a1).toEqual(a2);
    expect(a1.body).toMatch(/^#[0-9A-F]{6}$/i);
    expect(a1.cap).toMatch(/^#[0-9A-F]{6}$/i);
    expect(a1).not.toEqual(b1);
  });
});
