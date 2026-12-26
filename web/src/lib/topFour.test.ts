import { describe, it, expect } from 'vitest';
import {
  buildRaceContextNote,
  buildRunnerSelectionBlurb,
  formatTopFourSelections,
  getTopFourRunners,
} from './topFour';
import type { MeetingDoc, RaceDoc, ScoredRunner } from './types';

function makeRunner(overrides: Partial<ScoredRunner>): ScoredRunner {
  return {
    rank: 1,
    runner_number: 1,
    name: 'Alpha',
    barrier: 2,
    jockey: 'J. McDonald',
    trainer: 'C. Waller',
    apprentice_claim_kg: 0,
    weight_allocated: 57,
    weight_carried: 57,
    gear: '',
    sire: '',
    dam: '',
    last_twenty_starts: '121',
    opening_win: 4.5,
    live_win: 3.8,
    rated_price: 3.5,
    is_value_overlay: false,
    edge_pct: 0,
    speedmap_label: 'On-Pace',
    composite_score: 62.4,
    market_fluc: {
      opening_win: 4.5,
      live_win: 3.8,
      opening_implied_prob: 22.2,
      live_implied_prob: 26.3,
      implied_prob_delta_pct: 4.1,
      fluc_pct: 18.4,
      direction: 'Firmer',
    },
    probabilities: { win: 0.28, top2: 0.5, top3: 0.68, top4: 0.8, top10: 1 },
    audit_23pt: [],
    ...overrides,
  };
}

describe('getTopFourRunners & formatTopFourSelections', () => {
  it('orders strictly by unclipped probabilities.win desc and replaces scratched runners deterministically', () => {
    const runners = [
      makeRunner({ runner_number: 7, name: 'Scratched Fav', is_scratched: true, probabilities: { win: 0.45, top2: 0.7, top3: 0.85, top4: 0.9, top10: 1 } }),
      makeRunner({ runner_number: 3, name: 'Fourth', rank: 4, rated_price: 8.0, probabilities: { win: 0.125, top2: 0.3, top3: 0.4, top4: 0.5, top10: 1 } }),
      makeRunner({ runner_number: 11, name: 'Top Pick', rank: 1, rated_price: 3.5, probabilities: { win: 0.286, top2: 0.5, top3: 0.7, top4: 0.8, top10: 1 } }),
      makeRunner({ runner_number: 5, name: 'Fifth', rank: 5, rated_price: 11.0, probabilities: { win: 0.091, top2: 0.2, top3: 0.3, top4: 0.4, top10: 1 } }),
      makeRunner({ runner_number: 2, name: 'Third', rank: 3, rated_price: 6.2, probabilities: { win: 0.161, top2: 0.35, top3: 0.5, top4: 0.65, top10: 1 } }),
      makeRunner({ runner_number: 12, name: 'Second', rank: 2, rated_price: 4.4, probabilities: { win: 0.227, top2: 0.45, top3: 0.6, top4: 0.75, top10: 1 } }),
    ];

    const top4 = getTopFourRunners(runners);
    expect(top4.map((r) => r.runner_number)).toEqual([11, 12, 2, 3]);
    expect(formatTopFourSelections(top4)).toBe('11-12-2-3');
  });
});

describe('buildRunnerSelectionBlurb', () => {
  it('prefers ai_note first, then trimmed form_comment, then top 2 audit factors + #25 move + #23 preview', () => {
    const withAi = makeRunner({
      ai_note: 'Sharp trial winner maps right behind speed.',
      form_comment: 'Should not override ai_note.',
    });
    expect(buildRunnerSelectionBlurb(withAi)).toBe('Sharp trial winner maps right behind speed.');

    const withForm = makeRunner({
      ai_note: '',
      form_comment:
        'LUNETTA (4) debuted at Ararat two runs back and finished second. Transferred to Clarken/Sorby before running second again over 1200m at Gawler where he was strong late.',
    });
    const formBlurb = buildRunnerSelectionBlurb(withForm);
    expect(formBlurb).toContain('LUNETTA (4)');
    expect(formBlurb.length).toBeLessThanOrEqual(176);

    const fromAudit = makeRunner({
      ai_note: '',
      form_comment: '',
      locked_audit_23pt: [
        {
          key: 'adjusted_sectionals',
          label: 'Adjusted Sectionals',
          category: 'Performance',
          weight: 8.58,
          score: 8.2,
          weighted_points: 7.03,
          has_data: true,
          populated: true,
          reason: 'Fastest last-600m split in field.',
        },
        {
          key: 'speedmap_pace',
          label: 'Speedmap',
          category: 'Performance',
          weight: 7.43,
          score: 7.4,
          weighted_points: 5.5,
          has_data: true,
          populated: true,
          reason: 'Maps box-seat from gate 2.',
        },
        {
          key: 'youtube_transcripts',
          label: 'YouTube Preview',
          category: 'Media',
          weight: 2.86,
          score: 7.5,
          weighted_points: 2.1,
          has_data: true,
          populated: true,
          reason: 'SENTrack best each-way play.',
        },
      ],
    });
    const auditBlurb = buildRunnerSelectionBlurb(fromAudit);
    expect(auditBlurb).toContain('Sectional Speed (8.2/10)');
    expect(auditBlurb).toContain('Firming $4.50 → $3.80');
    expect(auditBlurb).toContain('Preview intel');
  });
});

describe('buildRaceContextNote', () => {
  it('builds a concise 2-sentence metadata summary without inventing text', () => {
    const meeting = {
      display_name: 'Eagle Farm',
      track_condition: 'Good4',
      rail_position: '+4.5m Entire',
      weather: { wind_speed_kmh: 10, wind_compass: 'NE', effect: 'Calm' },
    } as unknown as MeetingDoc;
    const race = {
      distance: 1400,
      track_condition: 'Good4',
      rail_position: '+4.5m Entire',
      weather: { wind_speed_kmh: 10, wind_compass: 'NE', effect: 'Calm' },
      meeting_bias: { sample_size: 0, summary: 'No earlier settled races yet today.' },
    } as unknown as RaceDoc;
    const top1 = makeRunner({ runner_number: 11, name: 'Duomo', composite_score: 64.2, rated_price: 4.56, live_win: 3.8 });

    const note = buildRaceContextNote(race, meeting, top1);
    expect(note).toContain('1400m on Good 4 (Rail +4.5m Entire)');
    expect(note).toContain('10 km/h NE (Calm)');
    expect(note).toContain('Top Pick #11 Duomo (64/100, On-Pace) rates $4.56 vs. $3.80 market.');
  });
});
