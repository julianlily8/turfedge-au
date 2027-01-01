import { describe, it, expect } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {
  buildBioSummary,
  buildRaceRestrictionPills,
  cleanSpeedmapData,
  computeCareerSummary,
  computeRacePace,
  computeRaceSpeedmapPositions,
  formatRecentStartClassDisplay,
  formatStatBucket,
  getActiveConditionStatKey,
  inferPrepRunNumber,
} from './formCardHelpers';
import { FullFormCard } from '../components/FullFormCard';
import { SpeedMapAccordion } from '../components/SpeedMapAccordion';
import { DesktopRaceView } from '../components/DesktopRaceView';
import { DesktopTodayView } from '../components/DesktopTodayView';
import { DesktopResultsView } from '../components/DesktopResultsView';
import { MobileRaceView } from '../components/MobileRaceView';
import { RunnerAuditDrawer } from '../components/RunnerAuditDrawer';
import { RecentStartsList, buildExpandedDetailRows } from '../components/RecentStartsList';
import { computeRaceNoVigEdges } from './modelMetrics';
import type { MeetingDoc, RaceDoc, ScoredRunner } from './types';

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
    sire: 'Pinatubo (IRE)',
    dam: 'Muy Bien (AUS)',
    last_twenty_starts: '339x7023x',
    opening_win: 4.5,
    live_win: 4.2,
    rated_price: 3.9,
    is_value_overlay: false,
    edge_pct: 0,
    speedmap_label: 'Backmarker',
    settling_lengths: 2,
    composite_score: 56.4,
    market_fluc: {
      opening_win: 4.5,
      live_win: 4.2,
      opening_implied_prob: 22.2,
      live_implied_prob: 23.8,
      implied_prob_delta_pct: 1.6,
      fluc_pct: 7.1,
      direction: 'Firmer',
    },
    probabilities: { win: 0.25, top2: 0.5, top3: 0.7, top4: 0.8, top10: 1 },
    audit_23pt: [],
    ...overrides,
  };
}

const SAMPLE_MEETING: MeetingDoc = {
  meeting_slug: 'yarra-valley',
  date: '2026-12-29',
  name: 'Yarra Valley',
  display_name: 'Yarra Valley',
  state: 'VIC',
  tier: 'Provincial',
  track_condition: 'Good4',
  track_condition_band: 'Good',
  rail_position: 'True',
  quaddie_races: [],
  race_count: 8,
} as unknown as MeetingDoc;

describe('formCardHelpers', () => {
  it('standardizes JCKY/TRNR and JCKY/HORSE buckets to S: W-2-3 and handles missing buckets', () => {
    expect(
      formatStatBucket({
        number_of_starts: 179,
        number_of_wins: 24,
        number_of_seconds: 21,
        number_of_thirds: 19,
      })
    ).toBe('179: 24-21-19');
    expect(formatStatBucket(undefined)).toBe('—');
  });

  it('maps empty and invalid settling labels strictly to No settling data and excludes them from Pace calculation', () => {
    expect(cleanSpeedmapData('', null)).toEqual({ label: 'No settling data', pct: null, normT: null, hasData: false });
    expect(cleanSpeedmapData('invalid settling lengths', 1)).toEqual({
      label: 'No settling data',
      pct: null,
      normT: null,
      hasData: false,
    });
    const back = cleanSpeedmapData('Backmarker', 2);
    expect(back.hasData).toBe(true);
    expect(back.label).toBe('Backmarker');
    // Inset [6%, 94%] scale over 1..9 + exact [0, 1] normT for pixel-exact calc() edge alignment
    expect(back.pct).toBeCloseTo(17.0, 1);
    expect(back.normT).toBeCloseTo(0.125, 3);
    expect(cleanSpeedmapData('Backmarker', 1).pct).toBeCloseTo(6.0, 1);
    expect(cleanSpeedmapData('Backmarker', 1).normT).toBe(0);
    expect(cleanSpeedmapData('Leader', 8).pct).toBeCloseTo(83.0, 1);
    expect(cleanSpeedmapData('Leader', 9).pct).toBeCloseTo(94.0, 1);
    expect(cleanSpeedmapData('Leader', 9).normT).toBe(1);

    // Fewer than 3 mapped active runners -> Pace: —
    const mostlyDebutants = [
      makeRunner({ runner_number: 1, speedmap_label: 'Leader', settling_lengths: 9 }),
      makeRunner({ runner_number: 2, speedmap_label: '', settling_lengths: null }),
      makeRunner({ runner_number: 3, speedmap_label: 'invalid settling lengths', settling_lengths: 1 }),
    ];
    expect(computeRacePace(mostlyDebutants)).toBe('—');

    // Mapped slow race (no leaders or on-pace)
    const slowField = [
      makeRunner({ runner_number: 1, speedmap_label: 'Midfield', settling_lengths: 5 }),
      makeRunner({ runner_number: 2, speedmap_label: 'Backmarker', settling_lengths: 2 }),
      makeRunner({ runner_number: 3, speedmap_label: 'Off Midfield', settling_lengths: 3 }),
      makeRunner({ runner_number: 4, speedmap_label: '', settling_lengths: null }),
    ];
    expect(computeRacePace(slowField)).toBe('Slow');

    // Mapped fast race (4 front-runners in sprint vs Moderate in 2800m staying test)
    const fastField = [
      makeRunner({ runner_number: 1, speedmap_label: 'Leader', settling_lengths: 9 }),
      makeRunner({ runner_number: 2, speedmap_label: 'Leader', settling_lengths: 8 }),
      makeRunner({ runner_number: 3, speedmap_label: 'Pace', settling_lengths: 7 }),
      makeRunner({ runner_number: 4, speedmap_label: 'Pace', settling_lengths: 7 }),
    ];
    expect(computeRacePace(fastField, 1200)).toBe('Fast');
    expect(computeRacePace(fastField, 2800)).toBe('Moderate');

    // Soft tie-breaking separates identical quantized dots ONLY when backed by real pos_800m data
    const tiedWithData = [
      makeRunner({
        runner_number: 14,
        speedmap_label: 'Midfield',
        settling_lengths: 5,
        recent_history: [{ type: 'race', date: '2026-12-10', track: 'FLEM', pos_800m: 3, field_size: 12 }],
      }),
      makeRunner({
        runner_number: 9,
        speedmap_label: 'Midfield',
        settling_lengths: 5,
        recent_history: [{ type: 'race', date: '2026-12-10', track: 'FLEM', pos_800m: 11, field_size: 12 }],
      }),
      makeRunner({
        runner_number: 5,
        speedmap_label: 'Midfield',
        settling_lengths: 5,
        recent_history: [],
      }),
    ];
    const posMap = computeRaceSpeedmapPositions(tiedWithData);
    expect(posMap.get(14)!.normT!).toBeGreaterThan(posMap.get(9)!.normT!);
    expect(posMap.get(5)!.normT!).toBeCloseTo(0.5, 4); // No real in-running data -> untouched!

    // Structured class / age / sex / qualifier formatting & BM vs 0-XX tooltip
    const qtis3yo = formatRecentStartClassDisplay({
      type: 'race',
      date: '2026-05-06',
      track: 'E FM',
      class_code: 'HCP',
      age_restriction: '3YO',
      qualifiers: ['QTIS'],
      class_raw: 'QTIS 3YO HCP',
    });
    expect(qtis3yo?.pillText).toBe('3YO HCP');
    expect(qtis3yo?.detailText).toBe('3YO HCP (QTIS)');

    const band055 = formatRecentStartClassDisplay({
      type: 'race',
      date: '2026-12-12',
      track: 'TWBA',
      class_label: '0 - 55',
    });
    expect(band055?.pillText).toBe('0-55');
    expect(band055?.tooltip).toContain('Max-rating band');
    expect(band055?.tooltip).toContain('distinct from BM55');

    const namedFallback = formatRecentStartClassDisplay({
      type: 'race',
      date: '2026-11-27',
      track: 'MWBK',
      class_raw: 'Rusty Spanner Sprint',
    });
    expect(namedFallback?.isRawFallback).toBe(true);
    expect(namedFallback?.tooltip).toContain('Rusty Spanner Sprint');
  });

  it('builds Bio cleanly with or without colour, infers prep count, and matches active track condition', () => {
    expect(buildBioSummary(makeRunner({ age: 3, colour: 'Bay', sex: 'F' }))).toBe('3yo Bay Filly');
    expect(buildBioSummary(makeRunner({ age: 4, colour: undefined, sex: 'G' }))).toBe('4yo Gelding');
    expect(inferPrepRunNumber(makeRunner({ last_twenty_starts: '339x7023x' }), 118)).toBe(1);
    expect(inferPrepRunNumber(makeRunner({ last_twenty_starts: '4x22' }), 14)).toBe(3);
    expect(getActiveConditionStatKey('Soft6')).toBe('soft');
    expect(getActiveConditionStatKey('Good4')).toBe('good');
    expect(getActiveConditionStatKey('Synthetic')).toBe('synthetic');
  });
});

describe('FullFormCard & SpeedMapAccordion SSR checks', () => {
  it('renders FullFormCard gracefully on legacy docs without form_stats or colour, and shows JCKY/TRNR as S: W-2-3', () => {
    const legacyRunner = makeRunner({
      runner_number: 2,
      name: 'Fine Sierra',
      age: 3,
      sex: 'F',
      colour: undefined,
      form_stats: undefined,
      prize_money: 39450,
      jockey_stats: {
        trainer: { number_of_starts: 179, number_of_wins: 24, number_of_seconds: 21, number_of_thirds: 19 },
      },
      past_performance_stats: {
        jockey: { number_of_starts: 1, number_of_wins: 0, number_of_seconds: 0, number_of_thirds: 0 },
      },
      recent_history: [
        {
          type: 'race',
          date: '2026-09-02',
          track: 'SANH',
          distance_m: 1300,
          track_condition: 'Good4',
          finish_pos: 3,
          field_size: 11,
          margin_l: 1.4,
          starting_price: 8.5,
        },
      ],
    });
    const race = {
      race_id: 'r1',
      date: '2026-12-29',
      distance: 1200,
      track_condition: 'Good4',
      scored_runners: [legacyRunner],
    } as unknown as RaceDoc;

    const career = computeCareerSummary(legacyRunner);
    expect(career.careerText).toBe('7: 0-1-3');

    const html = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner: legacyRunner,
        race,
        trackCondition: 'Good4',
        onOpenBreakdown: () => {},
      })
    );
    expect(html).toContain('3yo Filly');
    expect(html).toContain('179: 24-21-19');
    expect(html).toContain('1: 0-0-0');
    expect(html).toContain('56 / 100');
    expect(html).toContain('Sandown Hillside');
    // Missing RA splits render cleanly as — (never undefined/NaN)
    expect(html).not.toContain('undefined');
    expect(html).not.toContain('NaN');
  });

  it('orders SpeedMapAccordion strictly by Barrier, displays No settling data, renders =FAV ties, and lists ALL scratched runners', () => {
    const rBar7 = makeRunner({
      runner_number: 5,
      name: 'Monumentum',
      barrier: 7,
      live_win: 3.5,
      speedmap_label: 'Off Pace',
      settling_lengths: 6,
    });
    const rBar1 = makeRunner({
      runner_number: 7,
      name: 'Oman',
      barrier: 1,
      live_win: 7.0,
      speedmap_label: 'Midfield',
      settling_lengths: 4,
    });
    const rBar4Debut = makeRunner({
      runner_number: 11,
      name: 'Vale Of Tralee',
      barrier: 4,
      live_win: 3.5,
      speedmap_label: '',
      settling_lengths: null,
    });
    const rBar9 = makeRunner({
      runner_number: 10,
      name: 'Shinsiena',
      barrier: 9,
      live_win: 8.5,
      speedmap_label: 'Backmarker',
      settling_lengths: 2,
    });

    const race = {
      race_id: 'yv-r1',
      date: '2026-12-29',
      distance: 1200,
      track_condition: 'Good4',
      scored_runners: [rBar7, rBar1, rBar4Debut, rBar9],
      scratched_runners: [
        { runner_number: 1, name: 'Bossy Babe', barrier: 12, is_scratched: true, deduction_status: 'none' },
        { runner_number: 3, name: 'Fire Of Kumari', barrier: 13, is_scratched: true, deduction_status: 'unknown' },
        { runner_number: 8, name: 'Our Broadway Belle', barrier: 2, is_scratched: true, deduction_status: 'applied', win_deduction_cents: 10, place_deduction_cents: 10 },
      ],
    } as unknown as RaceDoc;

    const html = renderToStaticMarkup(
      createElement(SpeedMapAccordion, {
        race,
        meeting: SAMPLE_MEETING,
        defaultOpen: true,
      })
    );

    // Barrier order: Bar 1 (#7) -> Bar 4 (#11) -> Bar 7 (#5) -> Bar 9 (#10)
    const idx7 = html.indexOf('speed-map-row-7');
    const idx11 = html.indexOf('speed-map-row-11');
    const idx5 = html.indexOf('speed-map-row-5');
    const idx10 = html.indexOf('speed-map-row-10');
    expect(idx7).toBeGreaterThan(-1);
    expect(idx7).toBeLessThan(idx11);
    expect(idx11).toBeLessThan(idx5);
    expect(idx5).toBeLessThan(idx10);

    // Debutant shows No settling data, NOT Midfield
    expect(html).toContain('No settling data');
    // 2-way $3.50 tie renders =FAV
    expect(html).toContain('=FAV');
    // Pace computed strictly from mapped runners (3 mapped: Off Pace, Midfield, Backmarker -> Slow)
    expect(html).toContain('Pace: Slow');
    // ALL 3 scratched runners listed at bottom
    expect(html).toContain('Scratched (3)');
    expect(html).toContain('speed-map-scratched-1');
    expect(html).toContain('speed-map-scratched-3');
    expect(html).toContain('speed-map-scratched-8');
  });

  it('spans Deductions applied cleanly across combined WIN + PLACE width on DesktopRaceView', () => {
    const active = [
      makeRunner({ runner_number: 1, name: 'Active One', live_win: 2.5 }),
      makeRunner({ runner_number: 2, name: 'Active Two', live_win: 4.0 }),
    ];
    const race = {
      race_id: 'ded-r1',
      date: '2026-12-29',
      distance: 1100,
      track_condition: 'Good4',
      scored_runners: active,
      scratched_runners: [
        {
          runner_number: 4,
          name: 'Able Choices',
          barrier: 4,
          jockey: 'Tom Sherry',
          trainer: 'C. Waller',
          is_scratched: true,
          deduction_status: 'applied',
          win_deduction_cents: 5,
          place_deduction_cents: 6,
          deduction_source: 'official',
        },
      ],
    } as unknown as RaceDoc;

    const html = renderToStaticMarkup(
      createElement(DesktopRaceView, {
        race,
        meeting: SAMPLE_MEETING,
        topFourRunners: active,
        noVigEdges: computeRaceNoVigEdges(active),
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>([1]),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      })
    );
    expect(html).toContain('data-testid="scratched-deductions-col-4"');
    expect(html).toContain('w-[134px]');
    expect(html).toContain('data-testid="deductions-applied-label"');
    expect(html).toContain('w-full text-right');
    expect(html).toContain('data-testid="speed-map-accordion"');
    // Decoupled UX: Expand All button, per-runner expandable row, clickable RATED button, and single-runner FullFormCard
    expect(html).toContain('Expand All');
    expect(html).toContain('data-testid="runner-row-1"');
    expect(html).toContain('data-testid="runner-rated-btn-1"');
    expect(html).toContain('data-testid="full-form-model-breakdown-btn"');
    // Empty 3rd Up / 4th Up tiles omitted and empty '—' tiles never highlighted
    expect(html).not.toContain('data-testid="stat-tile-third_up"');
    expect(html).not.toContain('data-testid="stat-tile-fourth_up"');
    expect(html).toContain('data-testid="stat-tile-track" data-highlighted="false"');
  });

  it('builds Sportsbet-style expanded Recent Starts rows, omits null fields, and falls back from Last 600m to In-Running', () => {
    const full = buildExpandedDetailRows({
      type: 'race',
      date: '2026-09-02',
      track: 'SANH',
      distance_m: 1300,
      finish_pos: 3,
      field_size: 11,
      margin_l: 1.4,
      jockey: 'L Nolen',
      claim_kg: 2,
      weight_kg: 57,
      barrier: 6,
      starting_price: 8.5,
      class_label: '3YF Mdn',
      race_time: '1:17.84',
      last_600m: '35.12',
      winner_name: 'Keepsake',
      winner_weight_kg: 57,
      second_place_name: 'Silver Halo',
      second_weight_kg: 56.5,
      prize_money: 55000,
      pos_800m: 8,
      pos_400m: 7,
    });
    expect(full.row1.map((c) => c.label)).toEqual(['Margin', 'Jockey', 'Weight', 'Barrier', 'SP']);
    expect(full.row1[1].value).toBe('L Nolen (a2kg)');
    expect(full.row2.map((c) => c.label)).toEqual(['Class', 'Time', 'Last 600m', '1st', '2nd']);
    expect(full.row2[3].value).toBe('Keepsake (57.0kg)');
    expect(full.footerNote).toContain('Prize $55,000');
    expect(full.footerNote).toContain('800m: 8th · 400m: 7th');

    // Missing last_600m falls back to In-Running; null fields strictly omitted (never empty labels!)
    const sparse = buildExpandedDetailRows({
      type: 'race',
      date: '2026-08-18',
      track: 'CRAN',
      finish_pos: 2,
      margin_l: 0.5,
      pos_800m: 7,
      pos_400m: 5,
    });
    expect(sparse.row1.map((c) => c.label)).toEqual(['Margin']);
    expect(sparse.row2.map((c) => c.label)).toEqual(['In-Running']);
    expect(sparse.row2[0].value).toBe('800m: 7th · 400m: 5th');
    expect(sparse.footerNote).toBeNull();
  });

  it('deduplicates RunnerAuditDrawer headline ai_note vs body blurb and renders Expand Full Form trigger', () => {
    const noteText = 'Maps right behind a soft tempo from barrier 2 after a sharp trial win.';
    const runner = makeRunner({
      runner_number: 4,
      name: 'Clean Summary',
      ai_note: noteText,
      form_comment: noteText,
    });
    const race = {
      race_id: 'dedup-r1',
      date: '2026-12-30',
      meeting_name: 'Bendigo',
      race_number: 2,
      distance: 1400,
      track_condition: 'Good4',
      scored_runners: [runner],
    } as unknown as RaceDoc;

    const html = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, {
        runner,
        race,
        onClose: () => {},
        onExpandFullForm: () => {},
      })
    );
    const matches = html.split(noteText).length - 1;
    expect(matches).toBe(1);
    expect(html).toContain('data-testid="drawer-expand-full-form-btn"');
    expect(html).toContain('Expand Full Form');

    // <1% win prob formatting + deduction-adjusted chip in RunnerAuditDrawer
    const roughRunner = makeRunner({
      runner_number: 7,
      name: 'Precious Delight',
      sex: 'G',
      opening_win: 34.0,
      live_win: 7.5,
      probabilities: { win: 0.002, top2: 0.01, top3: 0.02, top4: 0.04, top10: 0.5 },
      ai_note: 'Debutante with blinkers applied.',
    });
    const dedRace = {
      ...race,
      scored_runners: [
        roughRunner,
        makeRunner({ runner_number: 1, opening_win: 3.9, live_win: 1.9 }),
        makeRunner({ runner_number: 2, opening_win: 12.0, live_win: 5.0 }),
        makeRunner({ runner_number: 3, opening_win: 31.0, live_win: 8.0 }),
      ],
      scratched_runners: [{ runner_number: 6, name: 'Joking', is_scratched: true, win_deduction_cents: 47 }],
    } as unknown as RaceDoc;
    const dHtml = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, { runner: roughRunner, race: dedRace, onClose: () => {} })
    );
    expect(dHtml).toContain('&lt;1%');
    expect(dHtml).toContain('adj. $18.49');
    expect(dHtml).toContain('47¢ scr. ded. removed');
    expect(dHtml).toContain('Debutant with blinkers applied.');
    expect(dHtml).not.toContain('Debutante');

    // FullFormCard: no redundant bottom "Full Breakdown →", uniform 3×5 grid (zero col-span-5), header Rating, inline Prep strip, and Today: 3rd Up badge
    const thirdUpRunner = makeRunner({
      runner_number: 5,
      name: 'Third Up Runner',
      last_twenty_starts: '4x22',
      days_since_last_run: 14,
      form_stats: { first_up: '2: 0-1-0', second_up: '2: 1-0-0' },
    });
    const ffHtml = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner: thirdUpRunner,
        race,
        trackCondition: 'Good4',
        onOpenBreakdown: () => {},
      })
    );
    expect(ffHtml).toContain('Rating Breakdown →');
    expect(ffHtml).not.toContain('Full Breakdown →');
    expect(ffHtml).toContain('md:grid-cols-5');
    expect(ffHtml).not.toContain('col-span-5');
    expect(ffHtml).toContain('data-testid="full-form-rating-badge"');
    expect(ffHtml).toContain('data-testid="prep-stat-cards"');
    expect(ffHtml).not.toContain('data-testid="prep-strip"');
    expect(ffHtml).toContain('Today: 3rd Up');
  });

  it('splits age, sex, and class pills cleanly in buildRaceRestrictionPills with deduplication and honest named-cup fallbacks', () => {
    const structured = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-20',
      track: 'SANH',
      age_restriction: '3YO',
      sex_restriction: 'F&M',
      class_code: 'BM62',
    });
    expect(structured).toMatchObject({
      agePill: '3YO',
      sexPill: 'F&M',
      classPill: 'BM62',
      isRawFallback: false,
    });

    // Legacy class_label deduplication (no [F&M] [F&M BM62])
    const legacyFm = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-15',
      track: 'RAND',
      class_label: 'F&M BM62',
    });
    expect(legacyFm).toMatchObject({
      agePill: null,
      sexPill: 'F&M',
      classPill: 'BM62',
    });

    const legacy3yo = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-15',
      track: 'FLEM',
      class_label: '3YO MDN',
    });
    expect(legacy3yo).toMatchObject({
      agePill: '3YO',
      sexPill: null,
      classPill: 'MDN',
    });

    const legacy2yoCg = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-15',
      track: 'CAUL',
      class_label: '2YO C&G BM70',
    });
    expect(legacy2yoCg).toMatchObject({
      agePill: '2YO',
      sexPill: 'C&G',
      classPill: 'BM70',
    });

    // Open start omits blank age/sex pills completely
    const openStart = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-15',
      track: 'GEEL',
      class_code: 'CL1',
    });
    expect(openStart).toMatchObject({
      agePill: null,
      sexPill: null,
      classPill: 'CL1',
    });

    // Regional qualifier stays attached to classPill while sex separates cleanly
    const provStart = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-15',
      track: 'KGR',
      sex_restriction: 'F&M',
      class_code: 'CL1',
      qualifiers: ['PROV'],
    });
    expect(provStart).toMatchObject({
      agePill: null,
      sexPill: 'F&M',
      classPill: 'PROV CL1',
    });

    // Named cup/feature fallback preserved honestly in upright Title Case with zero fabricated grades
    const namedCup = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-15',
      track: 'ALB',
      class_raw: 'GRANDSTAND CUP',
    });
    expect(namedCup).toMatchObject({
      agePill: null,
      sexPill: null,
      classPill: 'Grandstand Cup',
      isRawFallback: true,
    });

    // Regression: "3YO+ BM64" preserves the '+' token cleanly
    const threeYoPlus = buildRaceRestrictionPills({
      type: 'race',
      date: '2026-12-20',
      track: 'FLEM',
      class_label: '3YO+ BM64',
    });
    expect(threeYoPlus).toMatchObject({
      agePill: '3YO+',
      sexPill: null,
      classPill: 'BM64',
    });
  });

  it('renders Rated InfoPopover on MobileRaceView and shows mobile class pill + touch-accessible BM vs 0-XX info in RecentStartsList', () => {
    const runnerWithBand = makeRunner({
      runner_number: 4,
      name: 'Band Runner',
      recent_history: [
        {
          type: 'race',
          date: '2026-12-12',
          track: 'TWBA',
          distance_m: 1300,
          track_condition: 'Good4',
          class_code: '0-55',
          class_label: '0-55',
          class_raw: '0 - 55',
          finish_pos: 2,
          field_size: 10,
          margin_l: 0.8,
          jockey: 'B. Loy',
        },
      ],
    });
    const race = {
      race_id: 'twba-r1',
      race_number: 1,
      name: 'Class 1',
      date: '2026-12-31',
      distance: 1300,
      track_condition: 'Good4',
      rail_position: 'True',
      scored_runners: [runnerWithBand],
      scratched_runners: [],
    } as unknown as RaceDoc;

    // 1. MobileRaceView includes Rated fair-price InfoPopover
    const mobileHtml = renderToStaticMarkup(
      createElement(MobileRaceView, {
        dates: ['2026-12-31'],
        selectedDate: '2026-12-31',
        onDateChange: () => {},
        meetings: [SAMPLE_MEETING],
        activeMeeting: SAMPLE_MEETING,
        onSelectMeeting: () => {},
        meetingRaces: [race],
        activeRace: race,
        onSelectRace: () => {},
        topFourRunners: [runnerWithBand],
        noVigEdges: computeRaceNoVigEdges([runnerWithBand]),
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      })
    );
    expect(mobileHtml).toContain('Why Rated odds differ from Market');

    // 2. RecentStartsList renders class pill on mobile (not hidden sm:inline-block) & exposes touch InfoPopover
    const rsNonExpandHtml = renderToStaticMarkup(
      createElement(RecentStartsList, {
        runner: runnerWithBand,
        raceDateIso: '2026-12-31',
        expandableDetails: false,
      })
    );
    expect(rsNonExpandHtml).toContain('data-testid="recent-start-class-pill"');
    expect(rsNonExpandHtml).not.toContain('hidden sm:inline-block');
    expect(rsNonExpandHtml).toContain('Class condition explained');

    // 3. Expanded detail cell carries BM vs 0-XX info on both desktop row2 & mobileRight
    const expanded = buildExpandedDetailRows(runnerWithBand.recent_history![0]);
    const mobileClassCell = expanded.mobileRight.find((c) => c.label === 'Class');
    expect(mobileClassCell?.value).toBe('0-55');
    expect(mobileClassCell?.info).toContain('Max-rating band');
    expect(mobileClassCell?.info).toContain('BM55');

    // 4. LR / Listed & Westspeed Plat tooltip parity
    const lrDisp = formatRecentStartClassDisplay({ type: 'race', date: '2026-12-20', track: 'FLEM', class_label: 'LR' });
    const listedDisp = formatRecentStartClassDisplay({ type: 'race', date: '2026-12-20', track: 'FLEM', class_code: 'Listed' });
    const wpDisp = formatRecentStartClassDisplay({ type: 'race', date: '2026-11-21', track: 'ASCT', class_code: 'WESTSPEED PLAT' });
    expect(lrDisp?.tooltip).toContain('Listed (LR)');
    expect(listedDisp?.tooltip).toContain('Listed (LR)');
    expect(wpDisp?.tooltip).toContain('Westspeed Platinum');

    // 5. Render-time apostrophe casing on SpeedMapAccordion, FullFormCard, and MobileRaceView for legacy stored "They'Reallsisters"
    const legacyAposRunner = makeRunner({
      runner_number: 8,
      name: "They'Reallsisters",
      sire: "King'S Legacy",
      dam: "Don'T Doubt",
      barrier: 3,
    });
    const legacyRace = {
      ...race,
      scored_runners: [legacyAposRunner],
      scratched_runners: [{ runner_number: 12, name: "They'Reallsisters", barrier: 9, is_scratched: true }],
    } as unknown as RaceDoc;
    const smHtml = renderToStaticMarkup(
      createElement(SpeedMapAccordion, { race: legacyRace, meeting: SAMPLE_MEETING, defaultOpen: true })
    );
    expect(smHtml).toContain("They&#x27;reallsisters");
    expect(smHtml).not.toContain("They&#x27;Reallsisters");
    const ffLegacyHtml = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner: legacyAposRunner,
        race: legacyRace,
        trackCondition: 'Good4',
        onOpenBreakdown: () => {},
      })
    );
    expect(ffLegacyHtml).toContain("They&#x27;reallsisters");
    expect(ffLegacyHtml).toContain("King&#x27;s Legacy");
    expect(ffLegacyHtml).toContain("Don&#x27;t Doubt");
    expect(ffLegacyHtml).not.toContain("They&#x27;Reallsisters");
  });

  it('cleans raw RunnerAuditDrawer ai_note via cleanEditorialBlurb (stripping boilerplate, fixing ALL-CAPS/apostrophes, expanding DEAG, preserving margins/gear)', () => {
    const rawAiRunner = makeRunner({
      runner_number: 4,
      name: 'Chasing Glory',
      sex: 'F',
      ai_note: "BEST BET: Beat THEY'REALLSISTERS at DEAG by 1.5L carrying 56.5kg with blinkers applied.",
      form_comment: '',
    });
    const race = {
      race_id: 'drawer-clean-r1',
      date: '2026-12-31',
      meeting_name: 'Eagle Farm',
      race_number: 3,
      distance: 1400,
      track_condition: 'Good4',
      scored_runners: [rawAiRunner],
    } as unknown as RaceDoc;

    const html = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, {
        runner: rawAiRunner,
        race,
        onClose: () => {},
      })
    );
    expect(html).not.toContain('BEST BET:');
    expect(html).not.toContain('THEY&#x27;REALLSISTERS');
    expect(html).not.toContain('They&#x27;Reallsisters');
    expect(html).not.toContain('DEAG');
    expect(html).toContain('Beat They&#x27;reallsisters at Deagon by 1.5L carrying 56.5kg with blinkers applied.');
  });

  it('normalizes apostrophe casing on DesktopTodayView and DesktopResultsView while preserving O\'Donnell and D\'Argento', () => {
    const todayHtml = renderToStaticMarkup(
      createElement(DesktopTodayView, {
        dates: ['2026-12-31'],
        selectedDate: '2026-12-31',
        onDateChange: () => {},
        tierFilter: 'All',
        onTierFilterChange: () => {},
        tierCounts: { All: 1, Metro: 1, Provincial: 0, 'Country Feature': 0 },
        loading: false,
        error: null,
        totalMeetings: 1,
        upcomingCount: 1,
        awaitingResult: [],
        resultedCount: 1,
        abandonedCount: 0,
        allMeetingsAreMain: true,
        includeLongshots: false,
        onToggleLongshots: () => {},
        mainTracksOnly: true,
        onToggleMainTracksOnly: () => {},
        dayRecap: {
          resultedCount: 1,
          topPickWins: 1,
          topPickTop4: 1,
          flatWinPnl: 25,
          flatWinStake: 10,
          flatWinPotPct: 250,
          biggestFirmingWinner: {
            meetingSlug: 'ascot',
            meetingName: 'Ascot',
            raceId: 'asct-r1',
            raceNumber: 1,
            runnerNumber: 4,
            runnerName: "They'Reallsisters",
            openingWin: 5.0,
            liveWin: 3.5,
            movePct: 42.9,
            sp: 3.5,
          },
          bestModelHits: [
            {
              meetingSlug: 'ascot',
              meetingName: 'Ascot',
              raceId: 'asct-r1',
              raceNumber: 1,
              runnerNumber: 2,
              runnerName: "D'Argento",
              winOdds: 4.0,
              ratedPrice: 3.2,
              edgePct: 12.5,
            },
          ],
        } as any,
        nextToJump: [
          {
            meetingSlug: 'ascot',
            meetingName: 'Ascot',
            state: 'WA',
            tier: 'Metro',
            raceId: 'asct-r2',
            raceNumber: 2,
            raceName: 'BM66',
            distance: 1400,
            trackCondition: 'Good4',
            advertisedStart: '2026-12-31T06:00:00Z',
            minutesToJump: 15,
            countdown: { urgency: 'soon', label: '15m', minutes: 15 },
            activeCount: 10,
            topPick: {
              runnerNumber: 7,
              name: "They'Reallsisters",
              liveWin: 3.2,
              ratedPrice: 2.8,
              silkUrl: '',
            },
          },
        ] as any,
        bestLeans: {
          items: [
            {
              meetingSlug: 'ascot',
              meetingName: 'Ascot',
              state: 'WA',
              tier: 'Metro',
              raceId: 'asct-r2',
              raceNumber: 2,
              runnerNumber: 2,
              runnerName: "D'Argento",
              barrier: 3,
              jockey: 'J. McDonald',
              silkUrl: '',
              liveWin: 4.0,
              ratedPrice: 3.2,
              fairOdds: 3.6,
              edgePct: 12.5,
              isLongshot: false,
              isSecondary: false,
            },
          ],
          hiddenLongshotsCount: 0,
          hiddenSecondaryCount: 0,
          totalVisibleCount: 1,
        } as any,
        movers: {
          firmers: [
            {
              meetingSlug: 'ascot',
              meetingName: 'Ascot',
              state: 'WA',
              tier: 'Metro',
              raceId: 'asct-r2',
              raceNumber: 2,
              runnerNumber: 5,
              runnerName: "O'Donnell",
              silkUrl: '',
              openingWin: 6.0,
              openingWinAdj: 6.0,
              liveWin: 4.0,
              ratedPrice: 3.8,
              movePct: 50.0,
              direction: 'firming',
              hasDeductionAdj: false,
              effectiveDeductionCents: 0,
            },
          ],
          drifters: [],
        } as any,
        meetingSnapshots: [],
        onJumpToRace: () => {},
        onNavigateTab: () => {},
      } as any)
    );
    expect(todayHtml).toContain('They&#x27;reallsisters');
    expect(todayHtml).not.toContain('They&#x27;Reallsisters');
    expect(todayHtml).toContain('D&#x27;Argento');
    expect(todayHtml).toContain('O&#x27;Donnell');

    const resultsHtml = renderToStaticMarkup(
      createElement(DesktopResultsView, {
        historyScope: 'v2.0_live',
        onHistoryScopeChange: () => {},
        coreOnly: true,
        onToggleCoreOnly: () => {},
        timeframe: 'all',
        onTimeframeChange: () => {},
        timeframeCounts: { today: 0, '7d': 2, '30d': 2, all: 2 },
        showLegacyOverlay: false,
        onToggleLegacyOverlay: () => {},
        showTrackedExotics: false,
        onToggleTrackedExotics: () => {},
        passiveExotics: [],
        exoticsEquitySeries: null,
        summary: {
          resultedRaces: 2,
          stakedBets: 2,
          wins: 1,
          losses: 1,
          skippedCount: 0,
          voidCount: 0,
          totalStaked: 20,
          totalReturn: 35,
          netProfit: 15,
          potPct: 75,
          strikeRatePct: 50,
          avgWinOdds: 3.5,
          biggestWin: { netProfit: 25, odds: 3.5, label: 'Ascot R1' },
          longestLosingRun: 1,
          bspSampleCount: 0,
          bspNetProfit: null,
          bspPotPct: null,
        },
        equitySeries: {
          points: [],
          hasLegacySeries: false,
          legacyPairedCount: 0,
          legacyNetProfit: 0,
          legacyPotPct: 0,
          recentForm: [],
        },
        breakdowns: { state: [], odds: [], condition: [], distance: [] },
        dailyEntries: [],
        ticketRows: [
          {
            settlement: { id: 'res-1', date: '2026-12-31', meeting_name: 'Ascot', race_number: 1 } as any,
            settlementId: 'res-1',
            date: '2026-12-31',
            meetingName: 'Ascot',
            raceNumber: 1,
            state: 'WA',
            trackCondition: 'Good 4',
            conditionBand: 'Good',
            distanceBand: '1200-1400m',
            oddsBand: '$3-$5',
            runnerNumber: 4,
            runnerName: "They'Reallsisters",
            silkUrl: '',
            outcome: 'W',
            finishLabel: '1st',
            isDeadHeat: false,
            deadHeatCount: null,
            skipLabel: null,
            livePrice: 3.5,
            spPrice: 3.5,
            toteSpSource: null,
            onePoolWinDiv: null,
            hasDeduction: false,
            ratedPrice: 3.1,
            settledOdds: 3.5,
            clvSpPct: null,
            clvBspPct: null,
            stake: 10,
            effectiveReturn: 35,
            netProfit: 25,
            prominentExoticChips: [],
            overrideKey: 'res-1:win_all',
            hasOverride: false,
          },
          {
            settlement: { id: 'res-2', date: '2026-12-31', meeting_name: 'Ascot', race_number: 2 } as any,
            settlementId: 'res-2',
            date: '2026-12-31',
            meetingName: 'Ascot',
            raceNumber: 2,
            state: 'WA',
            trackCondition: 'Good 4',
            conditionBand: 'Good',
            distanceBand: '1200-1400m',
            oddsBand: '$3-$5',
            runnerNumber: 7,
            runnerName: "O'Donnell",
            silkUrl: '',
            outcome: 'L',
            finishLabel: '4th',
            isDeadHeat: false,
            deadHeatCount: null,
            skipLabel: null,
            livePrice: 4.0,
            spPrice: 4.0,
            toteSpSource: null,
            onePoolWinDiv: null,
            hasDeduction: false,
            ratedPrice: 3.8,
            settledOdds: 4.0,
            clvSpPct: null,
            clvBspPct: null,
            stake: 10,
            effectiveReturn: 0,
            netProfit: -10,
            prominentExoticChips: [],
            overrideKey: 'res-2:win_all',
            hasOverride: false,
          },
        ],
        totalRaceCountInScope: 2,
        outcomeFilter: 'all',
        onOutcomeFilterChange: () => {},
        sliceFilter: { state: [], oddsBand: [], conditionBand: [], distanceBand: [], date: null },
        onToggleSlice: () => {},
        onClearAllFilters: () => {},
        searchQuery: '',
        onSearchQueryChange: () => {},
        overrides: {},
        onUpdateOverride: () => {},
        onResetOverrides: () => {},
        isDark: false,
        onOpenRatingsHelp: () => {},
      })
    );
    expect(resultsHtml).toContain('They&#x27;reallsisters');
    expect(resultsHtml).not.toContain('They&#x27;Reallsisters');
    expect(resultsHtml).toContain('O&#x27;Donnell');
  });
});
