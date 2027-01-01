import { describe, it, expect } from 'vitest';
import {
  buildRaceContextNote,
  buildRunnerSelectionBlurb,
  buildUnifiedRacePreview,
  cleanEditorialBlurb,
  formatTopFourSelections,
  getTopFourRunners,
  isStoredPreviewValidForTopFour,
  normalizeUpstreamAllCaps,
  splitPreviewBoldSegments,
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

describe('cleanEditorialBlurb & Sportsbet-style buildRunnerSelectionBlurb', () => {
  it('treats "BOURNE LEGACY (5)" stub as absent and synthesizes rich plain-English prose without debug syntax', () => {
    expect(cleanEditorialBlurb('BOURNE LEGACY (5)', 'Bourne Legacy')).toBeNull();

    const bourne = makeRunner({
      runner_number: 5,
      name: 'Bourne Legacy',
      barrier: 1,
      jockey: 'Billy Egan',
      trainer: 'Ciaron Maher',
      opening_win: 5.0,
      live_win: 5.5,
      speedmap_label: 'Midfield',
      days_since_last_run: 13,
      form_comment: 'BOURNE LEGACY (5)',
      ai_note: '',
      market_fluc: {
        opening_win: 5.0,
        live_win: 5.5,
        opening_implied_prob: 20,
        live_implied_prob: 18.2,
        implied_prob_delta_pct: -1.8,
        fluc_pct: -9.1,
        direction: 'Drifter',
      },
      trial_runs: [{ date: '2026-10-12', kind: 'JumpOut', venue: 'CRAN', position: 2, starters: 9, margin: 0.0 }],
      locked_audit_23pt: [
        {
          key: 'class_track_distance',
          label: 'Class, Track & Distance',
          category: 'Performance',
          weight: 5.72,
          score: 8.5,
          weighted_points: 4.8,
          has_data: true,
          populated: true,
          reason: '2W-3P from last 7 tracked starts (Win 29%).',
        },
        {
          key: 'jockey_form',
          label: 'Jockey Form',
          category: 'Connections',
          weight: 2.0,
          score: 8.15,
          weighted_points: 1.6,
          has_data: true,
          populated: true,
          reason: 'Jockey: Billy Egan (8W/20P from 50 rides, 16% raw → 14.7% Bayes SR).',
        },
      ],
    });

    const blurb = buildRunnerSelectionBlurb(bourne, { trackCondition: 'Good4' });
    expect(blurb).not.toContain('BOURNE LEGACY');
    expect(blurb).not.toMatch(/\(\d+\.\d\/10\)/);
    expect(blurb).not.toContain('Bayes SR');
    expect(blurb).not.toContain('0.0L');
    expect(blurb).toContain('2 wins and 3 placings from 7 recent starts');
    expect(blurb).not.toContain('tracked starts');
    expect(blurb).toContain('Maps midfield from an inside draw (barrier 1) on a Good 4 track.');
    expect(blurb).toContain('Peak 13-day spacing off a runner-up Cranbourne jumpout.');
    expect(blurb).toContain('Ridden by Billy Egan (8 wins, 20 placings from last 50) for Ciaron Maher.');
  });

  it('cleans "VEGA VIXEN (4) ... Something for the Multiples:" and enriches short blurb with supporting prose', () => {
    const raw =
      'VEGA VIXEN (4) resumes off a couple of Flemington trials. Only 1000m run was a win when fresh which bodes well. Something for the Multiples:';
    const cleaned = cleanEditorialBlurb(raw, 'Vega Vixen');
    expect(cleaned).toBe(
      'Resumes off a couple of Flemington trials. Only 1000m run was a win when fresh which bodes well.'
    );

    const vega = makeRunner({
      runner_number: 4,
      name: 'Vega Vixen',
      barrier: 5,
      jockey: 'Jye McNeil',
      trainer: 'Tony & Calvin McEvoy',
      opening_win: 6.5,
      live_win: 6.5,
      speedmap_label: 'Leader',
      days_since_last_run: 192,
      form_comment: raw,
      ai_note: '',
      market_fluc: {
        opening_win: 6.5,
        live_win: 6.5,
        opening_implied_prob: 15.4,
        live_implied_prob: 15.4,
        implied_prob_delta_pct: 0,
        fluc_pct: 0,
        direction: 'Steady',
      },
      locked_audit_23pt: [
        {
          key: 'speedmap_pace',
          label: 'Speedmap',
          category: 'Performance',
          weight: 7.43,
          score: 8.2,
          weighted_points: 6.1,
          has_data: true,
          populated: true,
          reason: 'Sole/soft leader (Leader); likely to control tempo.',
        },
      ],
    });

    const blurb = buildRunnerSelectionBlurb(vega, { trackCondition: 'Good4' });
    expect(blurb).not.toContain('VEGA VIXEN');
    expect(blurb).not.toContain('Something for the Multiples');
    expect(blurb).toContain('Vega Vixen resumes off a couple of Flemington trials.');
    expect(blurb).toContain('Maps to lead and control the tempo from barrier 5 on a Good 4 track.');
  });

  it('strips "JACKKNIFE (2)" prefix cleanly and never emits Bayes SR or (X.X/10) debug text when enriching', () => {
    const jackknife = makeRunner({
      runner_number: 2,
      name: 'Jackknife',
      barrier: 12,
      jockey: 'Declan Bates',
      trainer: 'Ciaron Maher',
      opening_win: 7.5,
      live_win: 6.0,
      speedmap_label: 'Midfield',
      days_since_last_run: 21,
      form_comment: 'JACKKNIFE (2) has been building through the campaign with a BM84 third at Ballarat.',
      ai_note: '',
      market_fluc: {
        opening_win: 7.5,
        live_win: 6.0,
        opening_implied_prob: 13.3,
        live_implied_prob: 16.7,
        implied_prob_delta_pct: 3.3,
        fluc_pct: 25.0,
        direction: 'Firmer',
      },
      locked_audit_23pt: [
        {
          key: 'jockey_form',
          label: 'Jockey Form',
          category: 'Connections',
          weight: 2.0,
          score: 8.38,
          weighted_points: 1.67,
          has_data: true,
          populated: true,
          reason: 'Jockey: Declan Bates (8W/25P from 50 rides, 16% raw → 14.7% Bayes SR).',
        },
      ],
    });

    const blurb = buildRunnerSelectionBlurb(jackknife, { trackCondition: 'Good4' });
    expect(blurb).toMatch(/^Jackknife has been building through the campaign/);
    expect(blurb).toMatch(/\$7\.50 into \$6\.00/);
    expect(blurb).toMatch(/(?:Backed firmly|Solid market support|Well supported|Met with strong)/i);
    expect(blurb).not.toContain('JACKKNIFE');
    expect(blurb).not.toContain('Bayes SR');
    expect(blurb).not.toMatch(/\(\d+\.\d\/10\)/);
  });
});

describe('buildRaceContextNote', () => {
  it('strips trailing periods from rail position and builds a clean 2-sentence metadata summary', () => {
    const meeting = {
      display_name: 'Sandown',
      track_condition: 'Good4',
      rail_position: 'True Entire Circuit.',
      weather: { wind_speed_kmh: 10, wind_compass: 'NE', effect: 'Calm' },
    } as unknown as MeetingDoc;
    const race = {
      distance: 2400,
      track_condition: 'Good4',
      rail_position: 'True Entire Circuit.',
      weather: { wind_speed_kmh: 10, wind_compass: 'NE', effect: 'Calm' },
      meeting_bias: { sample_size: 0, summary: 'No earlier settled races yet today.' },
    } as unknown as RaceDoc;
    const top1 = makeRunner({ runner_number: 6, name: 'Dad And Dave', composite_score: 64.2, rated_price: 6.17, live_win: 5.0 });

    const note = buildRaceContextNote(race, meeting, top1);
    expect(note).toContain('2400m on Good 4 (Rail True Entire Circuit)');
    expect(note).not.toContain('(Rail True Entire Circuit.)');
    expect(note).toContain('Top Pick #6 Dad And Dave (64/100, On-Pace) rates $6.17 vs. $5.00 market.');
  });

  it('generates a natural jargon-free unified race preview with varied openers, trimmed prepositions, and bold horse segments', () => {
    const meeting = {
      display_name: 'Eagle Farm',
      meeting_slug: 'eagle-farm',
      track_condition: 'Good4',
      rail_position: '+4.5m Entire. (Pent: 6.24)',
      weather: { wind_speed_kmh: 10, wind_compass: 'NE', effect: 'Calm' },
    } as unknown as MeetingDoc;

    const top4 = [
      makeRunner({ runner_number: 11, name: 'Duomo', barrier: 6, speedmap_label: 'On-Pace', rated_price: 4.56, live_win: 3.8, form_comment: 'DUOMO (11) finished third at big odds at.' }),
      makeRunner({ runner_number: 12, name: 'Hello Dolly Diva', barrier: 3, speedmap_label: 'Leader', rated_price: 4.77, live_win: 4.2, form_comment: 'HELLO DOLLY DIVA (12) maps to lead and will take catching. Something for the Multiples:' }),
      makeRunner({ runner_number: 2, name: 'Moonan Quartz', barrier: 1, speedmap_label: 'Midfield', rated_price: 7.11, live_win: 6.0 }),
      makeRunner({ runner_number: 4, name: 'Astern Effort', barrier: 8, speedmap_label: 'Off Pace', rated_price: 7.37, live_win: 6.0 }),
    ];

    const raceA = {
      race_id: 'eagle-farm-r1',
      race_number: 1,
      distance: 1400,
      track_condition: 'Good4',
      rail_position: '+4.5m Entire. (Pent: 6.24)',
      weather: { wind_speed_kmh: 10, wind_compass: 'NE', effect: 'Calm' },
      scored_runners: top4,
    } as unknown as RaceDoc;

    const raceB = { ...raceA, race_id: 'eagle-farm-r7', race_number: 7 };

    const previewA = buildUnifiedRacePreview(raceA, meeting, top4);
    const previewB = buildUnifiedRacePreview(raceB, meeting, top4);

    // Zero repetitive header boilerplate (rail/pent/calm wind omitted unless extreme)
    expect(previewA).not.toContain('Pent: 6.24');
    expect(previewA).not.toContain('Rating ');
    expect(previewA).not.toContain('rated $');
    expect(previewA).not.toContain('model lean');
    expect(previewA).not.toContain('fair market');
    expect(previewA).not.toContain('DUOMO (11)');
    expect(previewA).not.toContain('Something for the Multiples');
    expect(previewA).not.toContain('Bayes SR');
    expect(previewA).not.toMatch(/\(\d+\.\d\/10\)/);

    // Dangling trailing preposition trimmed cleanly ("third at big odds at." -> "third at big odds.")
    expect(previewA).toContain('third at big odds.');
    expect(previewA).not.toContain('big odds at.');

    // Varied openers across distinct race_ids
    expect(previewA.split('. ')[0]).not.toBe(previewB.split('. ')[0]);

    // Bold horse segments split safely for JSX rendering
    const segments = splitPreviewBoldSegments(previewA, top4);
    const boldTokens = segments.filter((s) => s.bold).map((s) => s.text);
    expect(boldTokens).toContain('#11 Duomo');
    expect(boldTokens).toContain('#12 Hello Dolly Diva');
    expect(boldTokens).toContain('#2 Moonan Quartz');
    expect(boldTokens).toContain('#4 Astern Effort');
  });

  it('connects contraction/verb-led #2 danger blurbs with ", who ..." without bracket clutter', () => {
    const meeting = {
      display_name: 'Royal Randwick',
      meeting_slug: 'royal-randwick',
      track_condition: 'Good4',
      rail_position: 'True',
    } as unknown as MeetingDoc;

    const top4 = [
      makeRunner({ runner_number: 1, name: 'Top Runner', barrier: 4, rated_price: 2.6, live_win: 2.5 }),
      makeRunner({
        runner_number: 7,
        name: 'Zoubaby',
        barrier: 1,
        rated_price: 4.0,
        live_win: 4.2,
        form_comment: "ZOUBABY (7) isn't doing much wrong this preparation and draws to get every chance.",
      }),
    ];

    const race = {
      race_id: 'randwick-r3',
      distance: 1200,
      track_condition: 'Good4',
      rail_position: 'True',
      scored_runners: top4,
    } as unknown as RaceDoc;

    const preview = buildUnifiedRacePreview(race, meeting, top4);
    expect(preview).toContain("#7 Zoubaby, who isn't doing much wrong");
    expect(preview).not.toContain("— isn't");
    expect(preview).not.toContain('(barrier 1, rated $4.00)');
  });

  it('eliminates generic multiples closer, bolds each Top 4 horse at most once, and prevents immediate danger tautology', () => {
    const meeting = {
      display_name: 'Sandown Lakeside',
      meeting_slug: 'sandown',
      track_condition: 'Good4',
      rail_position: 'True',
    } as unknown as MeetingDoc;

    const top4 = [
      makeRunner({ runner_number: 10, name: 'Infallible', barrier: 2, speedmap_label: 'Leader', rated_price: 1.8, live_win: 1.35 }),
      makeRunner({
        runner_number: 2,
        name: 'Elevating',
        barrier: 4,
        speedmap_label: 'On-Pace',
        rated_price: 4.2,
        live_win: 4.5,
        form_comment: 'ELEVATING (2) looks the immediate danger.',
        jockey: 'J. McDonald',
        trainer: 'C. Waller',
      }),
      makeRunner({
        runner_number: 5,
        name: 'Third Choice',
        barrier: 1,
        speedmap_label: 'Midfield',
        rated_price: 7.5,
        live_win: 8.0,
        jockey: 'M. Zahra',
        trainer: 'C. Maher',
        days_since_last_run: 14,
      }),
      makeRunner({
        runner_number: 8,
        name: 'Fourth Choice',
        barrier: 9,
        speedmap_label: 'Backmarker',
        rated_price: 10.0,
        live_win: 11.0,
        jockey: 'D. Lane',
        trainer: 'P. Moody',
      }),
    ];

    const race = {
      race_id: 'sandown-r7',
      race_name: 'BM88 Handicap 1400m',
      distance: 1400,
      track_condition: 'Good4',
      rail_position: 'True',
      scored_runners: top4,
    } as unknown as RaceDoc;

    const preview = buildUnifiedRacePreview(race, meeting, top4);
    expect(preview).not.toContain('for the multiples');
    expect(preview).not.toContain('where settling position and late strength both matter');
    expect(preview).not.toMatch(/#2 Elevating,\s*who looks the immediate danger/i);
    expect(preview).toContain('#5 Third Choice');
    expect(preview).toContain('#8 Fourth Choice');
    expect(preview).not.toMatch(/\b(?:main danger|next best|keep safe)\b/i);

    // Verify each Top 4 horse is bolded at most ONCE (no double-bolding)
    const segments = splitPreviewBoldSegments(preview, top4);
    const boldTokens = segments.filter((s) => s.bold).map((s) => s.text);
    expect(new Set(boldTokens).size).toBe(boldTokens.length);
  });

  it('normalizes ALL-CAPS horse names (preserving racing acronyms), fixes "— ," joins, joins bare-verb #1 fragments, and varies Heavy/balanced openers', () => {
    expect(
      normalizeUpstreamAllCaps(
        'Ran second to SIR MYKA and beat SUNSHINEINMYPOCKET in a G3 LR BM70 for 3YO F&M C&G in NSW VIC QLD WA SA NZ AUS QTIS 2YO.'
      )
    ).toBe(
      'Ran second to Sir Myka and beat Sunshineinmypocket in a G3 LR BM70 for 3YO F&M C&G in NSW VIC QLD WA SA NZ AUS QTIS 2YO.'
    );

    const meeting = {
      display_name: 'Randwick',
      meeting_slug: 'randwick',
      track_condition: 'Heavy8',
      rail_position: 'True',
    } as unknown as MeetingDoc;

    const top4 = [
      makeRunner({
        runner_number: 7,
        name: 'Bohemian Angel',
        barrier: 3,
        rated_price: 2.8,
        live_win: 3.0,
        form_comment: 'BOHEMIAN ANGEL (7) is a genuine mare who beat SIR MYKA in a G3 last prep.',
      }),
      makeRunner({
        runner_number: 2,
        name: 'Accredited',
        barrier: 5,
        rated_price: 4.5,
        live_win: 4.8,
        form_comment: 'ACCREDITED (2), also from the Starlight behind SUNSHINEINMYPOCKET in a BM70.',
      }),
    ];

    const heavyRaces = [1, 2, 3, 4, 5].map(
      (n) =>
        ({
          race_id: `randwick-heavy-r${n}`,
          race_number: n,
          name: `BM78 Handicap ${1000 + n * 100}m`,
          distance: 1000 + n * 100,
          track_condition: 'Heavy8',
          rail_position: 'True',
          scored_runners: top4,
        }) as unknown as RaceDoc
    );
    const heavyOpeners = new Set(heavyRaces.map((r) => buildUnifiedRacePreview(r, meeting, top4).split('. ')[0]));
    expect(heavyOpeners.size).toBeGreaterThanOrEqual(3);

    const goodOpeners = new Set(
      [1, 2, 3, 4, 5, 6].map((n) => {
        const gr = {
          race_id: `good-sprint-r${n}`,
          race_number: n,
          name: `BM70 Sprint`,
          distance: 1200,
          track_condition: 'Good4',
          rail_position: 'True',
          scored_runners: top4,
        } as unknown as RaceDoc;
        return buildUnifiedRacePreview(gr, { ...meeting, track_condition: 'Good4' }, top4).split('. ')[0];
      })
    );
    expect(goodOpeners.size).toBeGreaterThanOrEqual(4);

    const preview = buildUnifiedRacePreview(heavyRaces[0], meeting, top4);
    expect(preview).toMatch(/#7 Bohemian Angel [a-z\s]+ as a genuine mare who beat Sir Myka in a G3/i);
    expect(preview).not.toContain('. Is a genuine mare');
    expect(preview).not.toContain('—');
    expect(preview).not.toContain('SIR MYKA');
    expect(preview).not.toContain('SUNSHINEINMYPOCKET');
    expect(preview).toContain('Sunshineinmypocket');
    expect(preview).toContain('BM70');

    // Bare verb ("Looks...") after #1 joins naturally without awkward ". Looks"
    const looksTop1 = makeRunner({
      runner_number: 4,
      name: 'Sharp Mover',
      form_comment: 'SHARP MOVER (4) looks well placed down in grade after a strong trial.',
    });
    const looksPreview = buildUnifiedRacePreview(heavyRaces[1], meeting, [looksTop1, top4[1]]);
    expect(looksPreview).toMatch(/#4 Sharp Mover (?:[a-z\s]+ and )?looks well placed down in grade/i);
    expect(looksPreview).not.toContain('. Looks well placed');
  });

  it('deduplicates angles race-wide across all 4 Top-4 horses and prevents mid-clause truncation in worst-case races', () => {
    const meeting = {
      meeting_slug: 'sandown',
      name: 'Sandown',
      track_condition: 'Good4',
      rail_position: 'True',
    } as unknown as MeetingDoc;

    // Synthetic worst-case race: ALL 4 runners share the exact same top factor & identical form_comment stem
    const sharedAudit = [
      {
        key: 'class_track_distance',
        label: 'Class, Track & Distance',
        category: 'Performance',
        weight: 5.72,
        score: 8.6,
        weighted_points: 4.9,
        has_data: true,
        populated: true,
        reason: '2W-1P from last 9 recent starts (Win 22%).',
      },
    ];
    const sharedComment = 'Strong record at the class, track and distance with solid recent runs.';
    const identicalTop4 = [
      makeRunner({
        runner_number: 1,
        name: 'Alpha Star',
        barrier: 2,
        weight_carried: 59.0,
        jockey: 'Jamie Kah',
        trainer: 'Ciaron Maher',
        speedmap_label: 'Leader',
        live_win: 3.1,
        form_comment: sharedComment,
        locked_audit_23pt: sharedAudit,
      }),
      makeRunner({
        runner_number: 2,
        name: 'Jackknife',
        barrier: 6,
        weight_carried: 57.5,
        jockey: 'Blake Shinn',
        trainer: 'Chris Waller',
        speedmap_label: 'On-Pace',
        live_win: 4.2,
        // Long sentence that previously got hard-sliced mid-clause ("...and the class.")
        form_comment:
          'JACKKNIFE (2) has been building nicely through his grades this preparation with two sharp closing efforts against strong opposition and looks ready to handle both the trip and the class rise at peak fitness.',
        locked_audit_23pt: sharedAudit,
      }),
      makeRunner({
        runner_number: 3,
        name: 'Gamma Express',
        barrier: 9,
        weight_carried: 56.0,
        jockey: 'Mark Zahra',
        trainer: 'Peter Moody',
        speedmap_label: 'Midfield',
        live_win: 5.5,
        form_comment: sharedComment,
        locked_audit_23pt: sharedAudit,
      }),
      makeRunner({
        runner_number: 4,
        name: 'Delta Force',
        barrier: 11,
        weight_carried: 55.0,
        jockey: 'Craig Williams',
        trainer: 'Ben Hayes',
        speedmap_label: 'Backmarker',
        live_win: 7.0,
        form_comment: sharedComment,
        locked_audit_23pt: sharedAudit,
      }),
    ];

    const race = {
      race_id: 'sandown-worst-case-r4',
      race_number: 4,
      name: 'BM78 Handicap',
      distance: 1600,
      track_condition: 'Good4',
      rail_position: 'True',
      scored_runners: identicalTop4,
    } as unknown as RaceDoc;

    const preview = buildUnifiedRacePreview(race, meeting, identicalTop4);
    expect(preview).not.toContain('tracked starts');
    expect(preview).not.toMatch(/\band\s+the\s+class\.$/i);
    // All 4 runners appear once each
    expect(preview).toContain('#1 Alpha Star');
    expect(preview).toContain('#2 Jackknife');
    expect(preview).toContain('#3 Gamma Express');
    expect(preview).toContain('#4 Delta Force');

    // "Strong record at the class" must NOT repeat across multiple horses in the same race
    const strongRecordMatches = preview.match(/strong record at the class/gi) || [];
    expect(strongRecordMatches.length).toBeLessThanOrEqual(1);

    // Extract the 4 per-runner blocks (allowing standalone follow-up sentence instead of em-dash stitching)
    expect(preview).not.toContain(' — ');
    const idx1 = preview.indexOf('#1 Alpha Star');
    const idx2 = preview.indexOf('#2 Jackknife');
    const idx3 = preview.indexOf('#3 Gamma Express');
    const idx4 = preview.indexOf('#4 Delta Force');
    const runnerClauses = [
      preview.slice(idx1, idx2).trim(),
      preview.slice(idx2, idx3).trim(),
      preview.slice(idx3, idx4).trim(),
      preview.slice(idx4).trim(),
    ];
    expect(runnerClauses.every((c) => c.length > 25)).toBe(true);
    const angleStems = runnerClauses.map((c) =>
      c
        .replace(/^#\d+\s+[A-Za-z\s]+?(?:(?:heads the selections|leads the way|rates on top|shapes up best|holds the edge|anchors the top four|stands out on recent figures|looks best placed)(?:\s+and|\s+as|\.)|,\s*who|\.)\s*/i, '')
        .toLowerCase()
        .split(/\s+/)
        .slice(0, 4)
        .join(' ')
    );
    expect(new Set(angleStems).size).toBe(4);
    // Batch D.3: ZERO stock clichés across fallback Top 4 copy!
    expect(preview).not.toMatch(/\b(?:main danger|next best|keep safe|sets the standard|gets the nod on top|rounds out)\b/i);
  });

  it('calibrates form copy honestly (no false "Consistent" on 1W-0P/10 or "Strong record at class/track/distance" on 2W-0P/9) and expands DEAG -> Deagon', () => {
    const tapil = makeRunner({
      runner_number: 1,
      name: 'Tapildoodledo',
      last_twenty_starts: '68000x1090',
      form_comment: '',
      ai_note: '',
      locked_audit_23pt: [
        { key: 'class_track_distance', label: 'CTD', category: 'Perf', weight: 5.72, score: 5.5, weighted_points: 3.1, has_data: true, populated: true, reason: '1W-0P from last 10 recent starts (Win 10%).' },
      ],
    });
    const elJasor = makeRunner({
      runner_number: 5,
      name: 'El Jasor',
      last_twenty_starts: 'x02045792',
      form_comment: '',
      ai_note: '',
      locked_audit_23pt: [
        { key: 'class_track_distance', label: 'CTD', category: 'Perf', weight: 5.72, score: 5.2, weighted_points: 2.9, has_data: true, populated: true, reason: '0W-2P from last 9 recent starts (Win 0%).' },
        { key: 'recent_trials', label: 'Trials', category: 'Perf', weight: 4.57, score: 6.4, weighted_points: 2.9, has_data: true, populated: true, reason: '3rd in DEAG barrier trial (2026-12-15, 11d ago).' },
      ],
    });
    const kickOn = makeRunner({
      runner_number: 7,
      name: 'Kick On Command',
      last_twenty_starts: '11x758560',
      form_comment: '',
      ai_note: '',
      locked_audit_23pt: [
        { key: 'class_track_distance', label: 'CTD', category: 'Perf', weight: 5.72, score: 7.1, weighted_points: 4.0, has_data: true, populated: true, reason: '2W-0P from last 9 recent starts (Win 22%).' },
      ],
    });

    const tapilBlurb = buildRunnerSelectionBlurb(tapil);
    const jasorBlurb = buildRunnerSelectionBlurb(elJasor);
    const kickBlurb = buildRunnerSelectionBlurb(kickOn);

    expect(tapilBlurb).toMatch(/(?:one win|a victory|scored once).+10 recent starts/i);
    expect(tapilBlurb).not.toMatch(/consistent/i);
    expect(jasorBlurb).toMatch(/(?:placed 2 times|2 placings).+9 recent starts/i);
    expect(jasorBlurb).not.toMatch(/consistent/i);
    expect(jasorBlurb).toContain('Deagon');
    expect(jasorBlurb).not.toContain('DEAG');
    expect(kickBlurb).toContain('2 wins from 9 recent starts');
    expect(kickBlurb).not.toMatch(/strong record at the class/i);
  });

  it('prevents double-predicate stacking, fixes "who easy" grammar, restores standalone subject in Expand Form, strips orphan rival tails, and varies pace copy', () => {
    const meeting = {
      venue: 'Geraldton',
      state: 'WA',
      date: '2026-12-27',
    } as unknown as MeetingDoc;

    // 1. Double-predicate + redundant danger + "Easy in early betting" + orphan rival-mention tail
    const raceR2 = {
      id: 'geraldton-r2',
      race_number: 2,
      name: 'Class 2 Handicap',
      distance_m: 1400,
      runners: [],
    } as unknown as RaceDoc;

    const r2Runners = [
      makeRunner({
        runner_number: 5,
        name: 'Rastafari',
        speedmap_label: 'On-Pace',
        form_comment: 'RASTAFARI (5) gets the nod in an open race after a tidy trial.',
      }),
      makeRunner({
        runner_number: 7,
        name: 'Mighty Halo',
        speedmap_label: 'Leader',
        form_comment: 'MIGHTY HALO (7) is the obvious danger after finishing strongly last start.',
      }),
      makeRunner({
        runner_number: 3,
        name: "Beau's A Lad",
        speedmap_label: 'Midfield',
        form_comment: "BEAU'S A LAD (3) brings the strongest recent local result, having beaten",
      }),
      makeRunner({
        runner_number: 4,
        name: 'Written Words',
        speedmap_label: 'Backmarker',
        form_comment: 'WRITTEN WORDS here by just over a length after leading into the straight.',
        last_twenty_starts: '2342',
        locked_audit_23pt: [
          { key: 'market_fluc', label: 'Market', category: 'Market', weight: 10, score: 4.1, weighted_points: 4.1, has_data: true, populated: true, reason: 'Drifted from $3.20 to $4.00.' },
        ],
      }),
    ];

    const r2Preview = buildUnifiedRacePreview(raceR2, meeting, r2Runners);
    expect(r2Preview).not.toMatch(/gets the nod on top and gets the nod/i);
    expect(r2Preview).toContain('#5 Rastafari gets the nod in an open race');
    expect(r2Preview).not.toMatch(/#7 Mighty Halo, who is the obvious danger/i);
    expect(r2Preview).toContain('#7 Mighty Halo after finishing strongly last start');
    expect(r2Preview).not.toMatch(/having beaten\./i);
    expect(r2Preview).not.toContain('here by just over a length');
    expect(r2Preview).not.toMatch(/\bwho easy\b/i);

    // 2. "Easy in early betting" -> "Eased in early betting" + "who eased in early betting" (consistent drifter odds)
    const easyRunner = makeRunner({
      runner_number: 2,
      name: 'Slipper Star',
      opening_win: 4.5,
      live_win: 5.5,
      market_fluc: {
        opening_win: 4.5,
        live_win: 5.5,
        opening_implied_prob: 22.2,
        live_implied_prob: 18.2,
        implied_prob_delta_pct: -4.0,
        fluc_pct: -18.2,
        direction: 'Drifter',
      },
      form_comment: 'SLIPPER STAR (2) easy in early betting but holds key claims.',
    });
    const easyStandalone = buildRunnerSelectionBlurb(easyRunner);
    expect(easyStandalone).toMatch(/eased in early betting/i);
    expect(easyStandalone).not.toMatch(/\beasy in early betting/i);

    const r3Runners = [
      makeRunner({
        runner_number: 1,
        name: 'Life Young Ever',
        speedmap_label: 'Leader',
        form_comment: 'LIFE YOUNG EVER (1) gets top billing after back-to-back wins.',
      }),
      easyRunner,
      makeRunner({
        runner_number: 8,
        name: 'Gold Chantilly',
        speedmap_label: 'Leader',
        form_comment: 'GOLD CHANTILLY (8) is the one to beat after a smart fresh win.',
      }),
      makeRunner({
        runner_number: 9,
        name: 'Jolly Joy',
        speedmap_label: 'Midfield',
        form_comment: 'JOLLY JOY (9) is the main danger after a sharp trial.',
      }),
    ];
    const raceR3 = {
      id: 'geraldton-r3',
      race_number: 3,
      name: 'Maiden Plate',
      distance_m: 1100,
      runners: r3Runners,
    } as unknown as RaceDoc;

    const r3Preview = buildUnifiedRacePreview(raceR3, meeting, r3Runners);
    expect(r3Preview).not.toMatch(/gets the nod on top and gets top billing/i);
    expect(r3Preview).toContain('#1 Life Young Ever gets top billing');
    expect(r3Preview).toMatch(/#2 Slipper Star, who eased in early betting/i);
    expect(r3Preview).not.toMatch(/who easy\b/i);

    // 3. Standalone Expand Form subject restoration (no bare "Is the one to beat...")
    expect(buildRunnerSelectionBlurb(r3Runners[2])).toMatch(/^Gold Chantilly is the one to beat/i);
    expect(buildRunnerSelectionBlurb(r3Runners[3])).toMatch(/^Jolly Joy is the main danger/i);

    // 4. Pace variety: two races with different IDs & tempo profiles shouldn't repeat identical canned pace line
    const raceR2WithRunners = { ...raceR2, runners: r2Runners } as unknown as RaceDoc;
    const p1 = buildUnifiedRacePreview(raceR2WithRunners, meeting, r2Runners);
    const p2 = buildUnifiedRacePreview(raceR3, meeting, r3Runners);
    const firstSentence = (s: string) => s.split(/(?<=[.!?])\s+/)[0];
    expect(firstSentence(p1)).not.toBe(firstSentence(p2));
  });

  it('restores missing opening subjects on bare-verb Expand Form blurbs (Has/Comes/Brings/Will/Drops) and strips chopped trailing tails', () => {
    const soundByte = makeRunner({
      runner_number: 4,
      name: 'Sound Byte',
      form_comment: 'SOUND BYTE (4) comes through the Listed Twilight Glow Stakes and brings strong local form.',
    });
    const handee = makeRunner({
      runner_number: 1,
      name: 'Handee',
      form_comment: 'HANDEE (1) brings the strongest form after tackling the Group 3 Red Roses Stakes.',
    });
    const rhuvaal = makeRunner({
      runner_number: 5,
      name: 'Rhuvaal',
      form_comment: 'RHUVAAL (5) will be hoping they roll around at a genuine tempo so he can warm up late.',
    });
    const starverna = makeRunner({
      runner_number: 17,
      name: 'Starverna',
      form_comment: 'STARVERNA (17) eye catching return from the outside barrier when she surged late from near last on the turn to finish fourth to',
    });

    expect(buildRunnerSelectionBlurb(soundByte)).toMatch(/^Sound Byte comes through/i);
    expect(buildRunnerSelectionBlurb(handee)).toMatch(/^Handee brings the strongest/i);
    expect(buildRunnerSelectionBlurb(rhuvaal)).toMatch(/^Rhuvaal will be hoping/i);
    const starvernaBlurb = buildRunnerSelectionBlurb(starverna);
    expect(starvernaBlurb).not.toMatch(/finish fourth to\.?$/i);
  });

  it('validates stored race_preview strictly against locked Top 4 order, bolds ALL repeat mentions, and strips fluc contradictions cleanly', () => {
    const top4 = [
      makeRunner({ runner_number: 3, name: 'Hay Street', rated_price: 2.5, live_win: 2.8 }),
      makeRunner({ runner_number: 7, name: 'Silver Crest', rated_price: 4.2, live_win: 4.5 }),
      makeRunner({ runner_number: 1, name: 'Coastal Jet', rated_price: 6.0, live_win: 6.5 }),
      makeRunner({ runner_number: 9, name: 'Iron Vale', rated_price: 8.5, live_win: 9.0 }),
    ];

    // Valid exact 1 -> 2 -> 3 -> 4 preview passes
    expect(
      isStoredPreviewValidForTopFour(
        '#3 Hay Street is the one to beat from gate 2. Main danger #7 Silver Crest. Next best #1 Coastal Jet and #9 Iron Vale can run on.',
        top4
      )
    ).toBe(true);

    // Out-of-order (#7 before #3) fails
    expect(
      isStoredPreviewValidForTopFour(
        '#7 Silver Crest leads early, #3 Hay Street chases, #1 Coastal Jet and #9 Iron Vale round out the four.',
        top4
      )
    ).toBe(false);

    // Non-Top-4 horse (#14) fails
    expect(
      isStoredPreviewValidForTopFour(
        '#3 Hay Street leads #7 Silver Crest, #1 Coastal Jet, #9 Iron Vale and #14 Outsider.',
        top4
      )
    ).toBe(false);

    // Non-#1 called "one to beat" fails
    expect(
      isStoredPreviewValidForTopFour(
        '#3 Hay Street maps well. #7 Silver Crest is the one to beat. #1 Coastal Jet and #9 Iron Vale next.',
        top4
      )
    ).toBe(false);

    // Every valid Top 4 mention is bolded (never leaves second mention plain!)
    const multiText = 'Expect #3 Hay Street to lead; #3 Hay Street looks hard to catch ahead of #7 Silver Crest.';
    const segs = splitPreviewBoldSegments(multiText, top4);
    const hayBoldCount = segs.filter((s) => s.bold && s.text === '#3 Hay Street').length;
    expect(hayBoldCount).toBe(2);

    // Contradictory firmer horse strips false "eased in early betting" cleanly with lowercase subject join
    const firmerConflict = makeRunner({
      runner_number: 2,
      name: 'Slipper Star',
      opening_win: 4.5,
      live_win: 3.6,
      market_fluc: {
        opening_win: 4.5,
        live_win: 3.6,
        opening_implied_prob: 22.2,
        live_implied_prob: 27.8,
        implied_prob_delta_pct: 5.6,
        fluc_pct: 25.0,
        direction: 'Firmer',
      },
      form_comment: 'SLIPPER STAR (2) eased in early betting but holds key claims.',
    });
    const fixedBlurb = buildRunnerSelectionBlurb(firmerConflict);
    expect(fixedBlurb).not.toMatch(/eased in early betting/i);
    expect(fixedBlurb).not.toContain('is Backed');
    expect(fixedBlurb).toMatch(/^Slipper Star (?:is backed firmly|is well supported|is met with strong|solid market support)/i);

    // Gender/pronoun parity + awkward idiom & "a Mdn" cleanups
    const preciousDelight = makeRunner({
      runner_number: 7,
      name: 'Precious Delight',
      sex: 'G',
      ai_note: 'Debutante with blinkers applied in a Mdn.',
      form_comment: 'PRECIOUS DELIGHT (7) makes his debut and his jump-out form is near enough.',
    });
    const pdBlurb = buildRunnerSelectionBlurb(preciousDelight);
    expect(pdBlurb).not.toMatch(/\bdebutante\b/i);
    expect(pdBlurb).not.toMatch(/\bis near enough\b/i);
    expect(pdBlurb).toContain('reads well enough');

    // Batch D.3: Data-driven fact clauses & zero clichés across a multi-race meeting
    const factualTop4 = [
      makeRunner({
        runner_number: 1,
        name: 'Swift Arrow',
        recent_history: [{ type: 'race', date: '2026-12-20', track: 'FLEM', distance_m: 1400, class_code: 'BM70', finish_pos: 1, field_size: 12, margin_l: 1.5 }],
      }),
      makeRunner({
        runner_number: 2,
        name: 'Wet Specialist',
        form_stats: { soft: '4:2-1-0', track_distance: '3:2-0-0' },
      }),
      makeRunner({
        runner_number: 3,
        name: 'Light Weight',
        weight_carried: 53.5,
        apprentice_claim_kg: 3.0,
      }),
      makeRunner({
        runner_number: 4,
        name: 'Heavy Defeat',
        recent_history: [{ type: 'race', date: '2026-12-18', track: 'CAUL', distance_m: 1600, finish_pos: 14, field_size: 14, margin_l: 12.5 }],
      }),
    ];
    const mStub = { meeting_slug: 'flemington', display_name: 'Flemington', track_condition: 'Soft6', rail_position: 'True' } as unknown as MeetingDoc;
    const previews = [1, 2, 3, 4].map((rn) =>
      buildUnifiedRacePreview(
        { race_id: `flem-fact-r${rn}`, race_number: rn, name: 'BM70', distance: 1400, track_condition: 'Soft6', scored_runners: factualTop4 } as unknown as RaceDoc,
        mStub,
        factualTop4
      )
    );
    for (const p of previews) {
      expect(p).not.toMatch(/\b(?:main danger|next best|keep safe|sets the standard|gets the nod on top|rounds out)\b/i);
      expect(p).toContain('Flemington victory');
      expect(p).not.toContain('14th');
    }
    expect(new Set(previews).size).toBeGreaterThanOrEqual(3);
  });

  it('rotates back-to-back fallback phrases, removes colon-fragment leads, calibrates firming, fixes grammar & apostrophe casing, and refines trip splits', () => {
    const mStub = {
      meeting_slug: 'ascot',
      display_name: 'Ascot',
      track_condition: 'Good4',
      rail_position: 'True',
    } as unknown as MeetingDoc;

    // 1. Back-to-back fallback races (R1..R6) never repeat identical openers and contain zero colon-fragment leads
    const mkBaseField = (prefix: string) => [
      makeRunner({
        runner_number: 1,
        name: `${prefix} Silver Bullet`,
        last_twenty_starts: '4x7913', // 5 starts: 1W-1P (display slice 'x7913' hides 4)
        opening_win: 7.0,
        live_win: 6.5, // ~7.1% modest firm -> MUST NOT say "backed firmly"
        market_fluc: {
          opening_win: 7.0,
          live_win: 6.5,
          opening_implied_prob: 14.3,
          live_implied_prob: 15.4,
          implied_prob_delta_pct: 1.1,
          real_move_pct: 7.7,
          fluc_pct: 7.7,
          direction: 'Firmer',
        },
        audit_23pt: [
          {
            key: 'class_track_distance',
            label: 'Class, Track & Distance',
            category: 'Perf',
            weight: 8,
            score: 5.5,
            weighted_points: 4.4,
            has_data: true,
            populated: true,
            reason: '1W-1P from last 5 recent starts (Win 20%).',
          },
        ],
      }),
      makeRunner({
        runner_number: 2,
        name: `${prefix} Seethru`,
        form_stats: { distance: '6: 1-0-2' },
      }),
      makeRunner({
        runner_number: 7,
        name: `${prefix} Thailess`,
        last_twenty_starts: '26x168', // 5 starts: 1W-1P (display slice '6x168' hides 2)
        audit_23pt: [
          {
            key: 'class_track_distance',
            label: 'Class, Track & Distance',
            category: 'Perf',
            weight: 8,
            score: 5.4,
            weighted_points: 4.3,
            has_data: true,
            populated: true,
            reason: '1W-1P from last 5 recent starts (Win 20%).',
          },
        ],
      }),
      makeRunner({
        runner_number: 9,
        name: `${prefix} Crickwood`,
        opening_win: 6.0,
        live_win: 4.5, // 25% strong firm
        market_fluc: {
          opening_win: 6.0,
          live_win: 4.5,
          opening_implied_prob: 16.7,
          live_implied_prob: 22.2,
          implied_prob_delta_pct: 5.5,
          real_move_pct: 33.3,
          fluc_pct: 33.3,
          direction: 'Firmer',
        },
      }),
    ];

    const openers: string[] = [];
    const allPreviews: string[] = [];
    for (let rn = 1; rn <= 6; rn++) {
      const runners = mkBaseField(`R${rn}`);
      const prev = buildUnifiedRacePreview(
        {
          race_id: `asct-r${rn}`,
          meeting_slug: 'ascot',
          race_number: rn,
          name: 'BM66',
          distance: 1400,
          track_condition: 'Good4',
          scored_runners: runners,
        } as unknown as RaceDoc,
        mStub,
        runners
      );
      allPreviews.push(prev);
      openers.push(prev.split(/(?<=[.!?])\s+/)[0]);
      // Zero choppy colon-fragment leads
      expect(prev).not.toMatch(/(?:Can figure strongly|Has knockout appeal|Enters calculations|Has claims too|Could sneak into the finish|Adds depth to the quartet|Worth including in multiples|Capable of running a race at odds):/i);
      // Modest $7.00 -> $6.50 move never says "backed firmly"
      expect(prev).not.toMatch(/backed firmly[^.]*\$7\.00/i);
    }
    // 6 consecutive races have 6 distinct openers!
    expect(new Set(openers).size).toBe(6);
    // Trip split 6: 1-0-2 renders "1 win and 2 thirds from 6 at the trip" (NOT "proven at the trip with 1 win from 6 attempts")
    expect(allPreviews.some((p) => /1 win and 2 thirds from 6 at the trip/i.test(p))).toBe(true);
    expect(allPreviews.every((p) => !/proven at the trip with 1 win from 6 attempts/i.test(p))).toBe(true);

    // 2. Grammar fix + guaranteed uppercase RUNNER COMMENTS start + apostrophe casing
    const patchyRunner = makeRunner({
      runner_number: 4,
      name: "They'reallsisters",
      last_twenty_starts: '78905',
      form_comment: "Consistent recent form but capable of improvement after chasing THEY'REALLSISTERS home.",
    });
    const blurb = buildRunnerSelectionBlurb(patchyRunner);
    expect(blurb[0]).toBe(blurb[0].toUpperCase());
    expect(blurb).not.toMatch(/^mixed recent form but capable/i);
    expect(blurb).toContain("They'reallsisters");
    expect(blurb).not.toContain("They'Reallsisters");
    expect(normalizeUpstreamAllCaps("THEY'REALLSISTERS AND O'DONNELL")).toBe("They'reallsisters and O'Donnell");

    // 3. Micro-polish: zero duplicate distance openers ("1600m contest over 1600m"), editorial "mixed recent form, though is capable of improvement",
    // no awkward "With knockout appeal at odds is", and no standalone fragment "Well supported in early markets..."
    const chinoBay = makeRunner({
      runner_number: 10,
      name: 'Chino Bay',
      sex: 'G',
      form_comment: 'CHINO BAY (10) mixed recent form but capable of improvement at this trip.',
    });
    const chinoCleaned = cleanEditorialBlurb(chinoBay.form_comment, chinoBay.name);
    expect(chinoCleaned).toMatch(/mixed recent form, though is capable of improvement/i);
    const chinoBlurb = buildRunnerSelectionBlurb(chinoBay);
    expect(chinoBlurb).toMatch(/mixed recent form, though is capable of improvement/i);

    const thailess = makeRunner({
      runner_number: 7,
      name: 'Thailess',
      sex: 'F',
      opening_win: 5.0,
      live_win: 3.6,
      market_fluc: {
        opening_win: 5.0,
        live_win: 3.6,
        opening_implied_prob: 20.0,
        live_implied_prob: 27.8,
        implied_prob_delta_pct: 7.8,
        real_move_pct: 38.9,
        fluc_pct: 38.9,
        direction: 'Firmer',
      },
    });
    const microField = [
      makeRunner({ runner_number: 1, name: "They'Reallsisters", sex: 'F' }),
      chinoBay,
      thailess,
      makeRunner({ runner_number: 4, name: 'Closing Shot', sex: 'G' }),
    ];
    for (let rn = 1; rn <= 12; rn++) {
      const p1600 = buildUnifiedRacePreview(
        {
          race_id: `micro-r${rn}`,
          meeting_slug: 'flemington',
          race_number: rn,
          name: 'BM70',
          distance: 1600,
          track_condition: rn % 4 === 0 ? 'Heavy8' : 'Good4',
          scored_runners: microField,
        } as unknown as RaceDoc,
        mStub,
        microField
      );
      expect(p1600).not.toMatch(/1600m[^.]*1600m/i);
      expect(p1600).not.toContain('With knockout appeal at odds is');
      expect(p1600).not.toMatch(/\.\s+Well supported in early markets/i);
      expect(p1600).toContain("#1 They'reallsisters");
      expect(p1600).not.toContain("They'Reallsisters");
    }
  });

  it('excludes runners listed only in race.scratched_numbers from getTopFourRunners (Gosford R7 #12 regression)', () => {
    const runners = [
      makeRunner({ runner_number: 12, name: 'Bonfire Star', rank: 1, composite_score: 70, is_scratched: false }),
      makeRunner({ runner_number: 2, name: 'Active One', rank: 2, composite_score: 65, is_scratched: false }),
      makeRunner({ runner_number: 5, name: 'Active Two', rank: 3, composite_score: 61, is_scratched: false }),
      makeRunner({ runner_number: 7, name: 'Active Three', rank: 4, composite_score: 58, is_scratched: false }),
      makeRunner({ runner_number: 9, name: 'Active Four', rank: 5, composite_score: 55, is_scratched: false }),
    ];
    const top4 = getTopFourRunners(runners, new Set([12]));
    expect(top4.map((r) => r.runner_number)).toEqual([2, 5, 7, 9]);
    expect(top4.some((r) => r.runner_number === 12)).toBe(false);
  });
});
