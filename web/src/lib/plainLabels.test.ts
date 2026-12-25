import { describe, it, expect } from 'vitest';
import { getDeterministicSilkSpec } from '../components/JockeySilk';
import {
  formatRailPosition,
  formatSkipLabel,
  formatTrackCondition,
  getFormGroupForFactor,
  getPlainFactorLabel,
} from './plainLabels';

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
