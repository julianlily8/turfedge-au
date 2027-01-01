import { describe, expect, it } from 'vitest';
import {
  AU_SHORT_TRACK_CODES,
  AU_SHORT_VENUE_LABELS,
  formatShortTrackCode as canonicalTrackCode,
  formatShortVenue as canonicalShortVenue,
} from './auVenues';
import { formatShortTrackCode } from './resultsAnalytics';
import { formatShortVenue } from './profitability';
import { cleanFactorReason, getPlainFactorLabel } from './plainLabels';
import { scoreManualRace } from './localScorer23pt';
import { useIsMdUp } from './useIsMdUp';

describe('Cycle 26 P3-1/P3-3/P3-4 fixes', () => {
  it('centralizes AU venue short codes and compact names with identical re-exports', () => {
    expect(formatShortTrackCode).toBe(canonicalTrackCode);
    expect(formatShortVenue).toBe(canonicalShortVenue);
    expect(AU_SHORT_TRACK_CODES['canterbury park']).toBe('CAN');
    expect(AU_SHORT_VENUE_LABELS['canterbury']).toBe('Cant');
    expect(formatShortTrackCode('Royal Randwick')).toBe('RAND');
    expect(formatShortVenue('Ladbrokes Mornington')).toBe('Morn');
  });

  it('exports shared useIsMdUp hook cleanly', () => {
    expect(typeof useIsMdUp).toBe('function');
  });

  it('describes #7 adjusted_sectionals honestly as finishing/margin form rather than FS% sectionals', () => {
    expect(getPlainFactorLabel('adjusted_sectionals')).toBe('Recent Form & Margin Speed');
    const cleaned = cleanFactorReason(
      'Structured form (4 recent starts) rated 8.4/10.',
      true,
      'adjusted_sectionals',
      8.4
    );
    expect(cleaned).toBe('Standout finishing/margin form from 4 recent starts.');
    expect(cleaned.toLowerCase()).not.toContain('sectional');
  });

  it('computes Quinella minimum covered combo dividend in localScorer23pt', () => {
    const runners = [
      { runner_number: 1, name: 'Fav A', barrier: 1, weight: 57, jockey: 'J1', trainer: 'T1', live_win: 2.1, opening_win: 2.2, last_five: '1121', speedmap: 'Leader' },
      { runner_number: 2, name: 'Second Fav', barrier: 2, weight: 57, jockey: 'J2', trainer: 'T2', live_win: 2.4, opening_win: 2.5, last_five: '2112', speedmap: 'Pace' },
      { runner_number: 3, name: 'Third', barrier: 3, weight: 57, jockey: 'J3', trainer: 'T3', live_win: 7.0, opening_win: 7.0, last_five: '3421', speedmap: 'Midfield' },
      { runner_number: 4, name: 'Fourth', barrier: 4, weight: 57, jockey: 'J4', trainer: 'T4', live_win: 11.0, opening_win: 11.0, last_five: '4532', speedmap: 'Midfield' },
      { runner_number: 5, name: 'Fifth', barrier: 5, weight: 57, jockey: 'J5', trainer: 'T5', live_win: 18.0, opening_win: 18.0, last_five: '5643', speedmap: 'Backmarker' },
      { runner_number: 6, name: 'Sixth', barrier: 6, weight: 57, jockey: 'J6', trainer: 'T6', live_win: 26.0, opening_win: 26.0, last_five: '6754', speedmap: 'Backmarker' },
    ];
    const res = scoreManualRace({
      meeting_name: 'Randwick',
      state: 'NSW',
      race_number: 1,
      race_name: 'Benchmark 72',
      distance: 1400,
      track_condition: 'Good4',
      rail_position: 'True',
      runners,
    });
    const q = res.exotics?.quinella;
    expect(q).toBeDefined();
    expect(typeof q?.est_anchor_div).toBe('number');
  });
});
