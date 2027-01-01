import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DesktopModelView } from './DesktopModelView';
import { DesktopResultsView } from './DesktopResultsView';
import { DesktopTodayView } from './DesktopTodayView';
import { FullFormCard, sanitizeGearLabel } from './FullFormCard';
import { InfoPopover } from './InfoPopover';
import { MobileModelView } from './MobileModelView';
import { MobileResultsView } from './MobileResultsView';
import { MobileTodayView } from './MobileTodayView';
import { RecentStartsList } from './RecentStartsList';
import { RunnerAuditDrawer } from './RunnerAuditDrawer';
import { TabToday } from './TabToday';
import { TrackedExoticsAccordion } from './TrackedExoticsAccordion';
import {
  buildExoticsEquitySeries,
  computeReconciledSummary,
} from '../lib/resultsAnalytics';
import {
  computeCalibrationReport,
  computeDataHygiene,
  computeFactorHealth,
  computeShadowHeadToHead,
  type FlippedRaceRow,
} from '../lib/modelDiagnostics';
import type { MeetingDoc, RaceDoc, ScoredRunner } from '../lib/types';

const BASE_WEATHER = {
  source: 'open-meteo',
  temperature_c: 22,
  rain_chance_pct: 10,
  rain_expected_mm: 0,
  wind_speed_kmh: 12,
  wind_from_deg: 180,
  wind_compass: 'S',
  home_straight_bearing: 0,
  headwind_kmh: 0,
  crosswind_kmh: 12,
  effect: 'Neutral',
  pace_bias: 'Neutral',
  summary: 'Fine and mild',
};

const BASE_BIAS = {
  sample_size: 0,
  pace_bias: 'Neutral',
  barrier_bias: 'Neutral',
  summary: 'No track bias observed',
};

function makeRunner(overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    rank: 1,
    runner_number: 4,
    name: "They'Reallsisters",
    barrier: 3,
    jockey: "J. O'Donnell",
    trainer: "M. D'Argento",
    apprentice_claim_kg: 0,
    weight_allocated: 57,
    weight_carried: 57,
    gear: '',
    sire: 'Snitzel',
    dam: 'Sisterhood',
    sex: 'Mare',
    last_twenty_starts: '213x1',
    opening_win: 4.5,
    live_win: 3.4,
    rated_price: 2.9,
    is_value_overlay: true,
    edge_pct: 17.2,
    speedmap_label: 'On Pace',
    composite_score: 64.5,
    market_fluc: {
      opening_win: 4.5,
      live_win: 3.4,
      opening_implied_prob: 0.222,
      live_implied_prob: 0.294,
      implied_prob_delta_pct: 7.2,
      fluc_pct: 24.4,
      direction: 'Firmer',
    },
    probabilities: {
      win: 0.345,
      top2: 0.56,
      top3: 0.71,
      top4: 0.81,
      top10: 0.99,
    },
    audit_23pt: [
      {
        key: 'recent_form',
        label: 'Recent Form',
        category: 'Form',
        weight: 10,
        score: 7.5,
        weighted_points: 7.5,
        has_data: true,
        reason: 'Won fresh at Randwick.',
      },
    ],
    ai_note: "Best Bet: They'Reallsisters impressed at RAND for O'Donnell and maps right on speed.",
    ...overrides,
  };
}

function makeMeeting(overrides: Partial<MeetingDoc> = {}): MeetingDoc {
  return {
    meeting_slug: 'randwick',
    date: '2026-12-18',
    model_version: 'v1.0',
    name: 'Randwick',
    display_name: 'Randwick',
    state: 'NSW',
    tier: 'Metro',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    rail_position: 'True',
    quaddie_races: [5, 6, 7, 8],
    quaddie_ticket: null,
    weather: BASE_WEATHER,
    meeting_bias: BASE_BIAS,
    race_count: 8,
    ...overrides,
  };
}

function makeRace(overrides: Partial<RaceDoc> = {}): RaceDoc {
  const runner1 = makeRunner();
  const runner2 = makeRunner({
    rank: 2,
    runner_number: 7,
    name: "O'Donnell",
    barrier: 6,
    opening_win: 5.5,
    live_win: 5.0,
    rated_price: 5.2,
    is_value_overlay: false,
    edge_pct: -3.8,
    composite_score: 58.2,
  });
  const runner3 = makeRunner({
    rank: 3,
    runner_number: 9,
    name: "D'Argento",
    barrier: 2,
    opening_win: 8.0,
    live_win: 9.0,
    rated_price: 8.5,
    is_value_overlay: false,
    edge_pct: 5.9,
    composite_score: 54.0,
  });

  return {
    race_id: '2026-12-18_randwick_r1',
    date: '2026-12-18',
    model_version: 'v1.0',
    meeting_slug: 'randwick',
    meeting_name: 'Randwick',
    state: 'NSW',
    tier: 'Metro',
    race_number: 1,
    name: 'Midway Handicap',
    status: 'Open',
    advertised_start: '2099-12-31T02:00:00Z',
    distance: 1400,
    distance_band: 'Middle',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    rail_position: 'True',
    weather: BASE_WEATHER,
    meeting_bias: BASE_BIAS,
    scored_runners: [runner1, runner2, runner3],
    win_selection: {
      runner_number: runner1.runner_number,
      name: runner1.name,
      barrier: runner1.barrier,
      jockey: runner1.jockey,
      trainer: runner1.trainer,
      composite_score: runner1.composite_score,
      win_prob_pct: 34.5,
      rated_price: runner1.rated_price,
      opening_price: runner1.opening_win,
      live_price: runner1.live_win,
      is_value_overlay: true,
      edge_pct: runner1.edge_pct,
      market_fluc: runner1.market_fluc,
    },
    top_10: [],
    srm_combos: [
      {
        leg_count: 3,
        label: '3-Leg SRM',
        legs: [
          { runner_number: 4, name: "They'Reallsisters", market: 'Top 2', prob: 0.56 },
          { runner_number: 7, name: "O'Donnell", market: 'Top 3', prob: 0.48 },
          { runner_number: 9, name: "D'Argento", market: 'Top 4', prob: 0.44 },
        ],
        raw_harville_odds: 8.5,
        haircut_factor: 0.85,
        estimated_odds: 7.2,
        unit_stake: 5,
      },
    ],
    exotics: {
      exacta: null,
      trifecta: null,
      first4: null,
    },
    ...overrides,
  };
}

describe('TrackedExoticsAccordion', () => {
  it('returns null markup when race has no exotics, quaddie, or legacy SRMs', () => {
    const meeting = makeMeeting();
    const race = makeRace({ srm_combos: [] });
    const html = renderToStaticMarkup(createElement(TrackedExoticsAccordion, { race, meeting }));
    expect(html).toBe('');
  });

  it('hides legacy SRMs on v1.2 races when no other exotics exist', () => {
    const meeting = makeMeeting({ date: '2026-12-31', model_version: 'v1.2' });
    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const html = renderToStaticMarkup(createElement(TrackedExoticsAccordion, { race, meeting }));
    expect(html).toBe('');
  });

  it('renders collapsed by default with aria-expanded="false" and omits SRM leg details', () => {
    const meeting = makeMeeting();
    const race = makeRace();
    const html = renderToStaticMarkup(createElement(TrackedExoticsAccordion, { race, meeting }));
    expect(html).toContain('data-testid="tracked-exotics-accordion"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain('Tracked Exotics');
    expect(html).toContain('Show');
    expect(html).not.toContain('Legacy Same Race Multis');
  });

  it('normalizes apostrophe casing on expanded SRM legs while preserving surname prefixes', () => {
    const meeting = makeMeeting();
    const race = makeRace();
    const html = renderToStaticMarkup(
      createElement(TrackedExoticsAccordion, { race, meeting, defaultOpen: true })
    );
    expect(html).toContain('aria-expanded="true"');
    expect(html).toContain('Hide');
    expect(html).toContain('Legacy Same Race Multis');
    expect(html).toContain("#4 They&#x27;reallsisters");
    expect(html).toContain("#7 O&#x27;Donnell");
    expect(html).toContain("#9 D&#x27;Argento");
    expect(html).not.toContain("They&#x27;Reallsisters");
    expect(html).toContain('$7.20');
  });
});

describe('InfoPopover', () => {
  it('renders accessible closed trigger button and omits tooltip panel while closed', () => {
    const html = renderToStaticMarkup(
      createElement(InfoPopover, {
        label: 'About rated price',
        content: 'Model fair odds estimated before market margin.',
      })
    );
    expect(html).toContain('type="button"');
    expect(html).toContain('aria-label="About rated price"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain('data-testid="info-popover-btn"');
    expect(html).not.toContain('data-testid="info-popover-panel"');
    expect(html).not.toContain('Model fair odds estimated before market margin.');
  });
});

describe('RunnerAuditDrawer', () => {
  it('returns null markup when runner is null', () => {
    const html = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, {
        runner: null,
        race: null,
        onClose: () => {},
      })
    );
    expect(html).toBe('');
  });

  it('renders dialog semantics, close button aria-label, normalized name, and cleaned ai_note', () => {
    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const runner = race.scored_runners[0];
    const html = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, {
        runner,
        race,
        onClose: () => {},
      })
    );
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
    expect(html).toContain('aria-label="Form Breakdown for They&#x27;reallsisters"');
    expect(html).toContain('aria-label="Close form breakdown"');
    expect(html).toContain('They&#x27;reallsisters');
    expect(html).not.toContain('They&#x27;Reallsisters');
    expect(html).toContain('O&#x27;Donnell');
    expect(html).not.toContain('Best Bet:');
    expect(html).toContain('Randwick');
  });

  it('places price strip and form summary inside the scrollable body instead of the sticky header', () => {
    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const runner = race.scored_runners[0];
    const html = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, {
        runner,
        race,
        onClose: () => {},
      })
    );
    const stickyIdx = html.indexOf('data-testid="drawer-sticky-header"');
    const scrollIdx = html.indexOf('data-testid="drawer-scroll-body"');
    const priceBarIdx = html.indexOf('data-testid="drawer-price-bar"');
    const summaryIdx = html.indexOf('data-testid="drawer-form-summary"');
    expect(stickyIdx).toBeGreaterThan(-1);
    expect(scrollIdx).toBeGreaterThan(stickyIdx);
    expect(priceBarIdx).toBeGreaterThan(scrollIdx);
    expect(summaryIdx).toBeGreaterThan(scrollIdx);
  });
});

describe('FullFormCard gear sanitization', () => {
  it('strips literal square brackets and quotes from raw gear strings without altering plain text', () => {
    expect(sanitizeGearLabel('[Tongue Tie]')).toBe('Tongue Tie');
    expect(sanitizeGearLabel('[Blinkers, Tongue Tie]')).toBe('Blinkers, Tongue Tie');
    expect(sanitizeGearLabel("['Blinkers', 'Tongue Tie']")).toBe('Blinkers, Tongue Tie');
    expect(sanitizeGearLabel('[]')).toBe('');
    expect(sanitizeGearLabel('Blinkers FIRST TIME')).toBe('Blinkers FIRST TIME');
    expect(sanitizeGearLabel(null)).toBe('');

    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const runner = { ...race.scored_runners[0], gear: '[Tongue Tie]' };
    const html = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner,
        race,
        onOpenBreakdown: () => {},
      })
    );
    expect(html).toContain('Gear: Tongue Tie');
    expect(html).not.toContain('Gear: [Tongue Tie]');
  });

  it('renders header Formline Rating, inline Prep strip (omitting absent 3rd Up), and uniform 3x5 grid ordering', () => {
    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const baseRunner = {
      ...race.scored_runners[0],
      gear: '[Tongue Tie]',
      composite_score: 62.4,
      rated_price: 4.08,
      form_stats: {
        first_up: '3: 1-1-0',
        second_up: '2: 0-1-1',
        track: '2: 1-0-0',
        distance: '4: 2-1-0',
        track_distance: '1: 1-0-0',
        firm: '0: 0-0-0',
        good: '5: 2-1-1',
        soft: '2: 0-1-0',
        heavy: '1: 0-0-0',
        synthetic: '0: 0-0-0',
      },
    };
    const htmlNoThird = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner: baseRunner,
        race,
        trackCondition: 'Good 4',
        onOpenBreakdown: () => {},
      })
    );

    expect(htmlNoThird).toContain('data-testid="full-form-rating-badge"');
    expect(htmlNoThird).toContain('Formline Rating 62 / 100 · Rated $4.08');
    expect(htmlNoThird).toContain('data-testid="prep-strip"');
    expect(htmlNoThird).toContain('data-testid="prep-item-first_up"');
    expect(htmlNoThird).toContain('data-testid="prep-item-second_up"');
    expect(htmlNoThird).not.toContain('data-testid="prep-item-third_up"');
    expect(htmlNoThird).toContain('grid-cols-2 gap-1.5 sm:grid-cols-3 md:grid-cols-5');
    expect(htmlNoThird).not.toContain('col-span-5');
    expect(htmlNoThird).not.toContain('col-span-2');
    expect(htmlNoThird).toContain('Gear: Tongue Tie');

    // Verify exact 3x5 row ordering: Row 1 (Win %) -> Row 2 (Trk/Dist) -> Row 3 (Firm)
    const winIdx = htmlNoThird.indexOf('data-testid="stat-tile-win"');
    const trkDistIdx = htmlNoThird.indexOf('data-testid="stat-tile-trk_dist"');
    const firmIdx = htmlNoThird.indexOf('data-testid="stat-tile-firm"');
    expect(winIdx).toBeGreaterThan(-1);
    expect(trkDistIdx).toBeGreaterThan(winIdx);
    expect(firmIdx).toBeGreaterThan(trkDistIdx);

    // When 3rd Up IS populated, inline Prep strip shows it cleanly
    const htmlWithThird = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner: {
          ...baseRunner,
          form_stats: { ...baseRunner.form_stats, third_up: '2: 1-0-1' },
        },
        race,
        trackCondition: 'Good 4',
        onOpenBreakdown: () => {},
      })
    );
    expect(htmlWithThird).toContain('data-testid="prep-item-third_up"');
    expect(htmlWithThird).toContain('2: 1-0-1');
  });
});

describe('RecentStartsList separate Age/Sex/Class pills', () => {
  it('renders [3YO] and [F&M] ahead of [BM62] as separate spans with zero duplicate F&M BM62 and omits empty pills on open starts', () => {
    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const runner = {
      ...race.scored_runners[0],
      recent_history: [
        {
          type: 'race' as const,
          date: '2026-12-20',
          track: 'SANH',
          distance_m: 1400,
          track_condition: 'Good 4',
          age_restriction: '3YO',
          sex_restriction: 'F&M',
          class_code: 'BM62',
          class_label: '3YO F&M BM62',
          finish_pos: 1,
          field_size: 10,
          margin_l: 0.5,
        },
        {
          type: 'race' as const,
          date: '2026-12-06',
          track: 'FLEM',
          distance_m: 1400,
          track_condition: 'Good 4',
          class_code: 'CL1',
          finish_pos: 3,
          field_size: 12,
          margin_l: 1.4,
        },
      ],
    };

    const html = renderToStaticMarkup(
      createElement(RecentStartsList, {
        runner,
        raceDateIso: '2026-12-31',
        singleLineDesktop: true,
        expandableDetails: true,
      })
    );

    const ageIdx = html.indexOf('data-testid="recent-start-age-pill"');
    const sexIdx = html.indexOf('data-testid="recent-start-sex-pill"');
    const clsIdx = html.indexOf('data-testid="recent-start-class-pill"');
    expect(ageIdx).toBeGreaterThan(-1);
    expect(sexIdx).toBeGreaterThan(ageIdx);
    expect(clsIdx).toBeGreaterThan(sexIdx);
    expect(html).toContain('>3YO<');
    expect(html).toContain('>F&amp;M<');
    expect(html).toContain('>BM62<');
    expect(html).not.toContain('>F&amp;M BM62<');
    expect(html).not.toContain('>3YO F&amp;M BM62<');
    // Only 1 age pill & 1 sex pill rendered (open CL1 start omits both)
    expect(html.match(/data-testid="recent-start-age-pill"/g)).toHaveLength(1);
    expect(html.match(/data-testid="recent-start-sex-pill"/g)).toHaveLength(1);
    expect(html.match(/data-testid="recent-start-class-pill"/g)).toHaveLength(2);
  });
});

describe('Model views (400 target & OPP-15 flipped-race controls)', () => {
  const makeFlippedRows = (count: number): FlippedRaceRow[] =>
    Array.from({ length: count }, (_, i) => ({
      settlementId: `fl-${i + 1}`,
      raceId: `race-${i + 1}`,
      date: '2026-12-31',
      meetingSlug: 'sandown',
      meetingName: 'Sandown',
      raceNumber: i + 1,
      v12Runner: `#${i + 1} Alpha`,
      v12Odds: 3.2,
      v12Won: i < 2,
      v12Profit: i < 2 ? 22 : -10,
      legacyRunner: `#${i + 2} Beta`,
      legacyOdds: 9.5,
      legacyWon: i === 2,
      legacyProfit: i === 2 ? 85 : -10,
      winnerSide: i < 2 ? 'v1.2' : i === 2 ? 'legacy' : 'neither',
    }));

  const makeModelProps = () => {
    const baseShadow = computeShadowHeadToHead([]);
    const flippedRaces = makeFlippedRows(12);
    const shadow = {
      ...baseShadow,
      pairedCount: 184,
      flipped: {
        count: 12,
        v12: { bets: 12, wins: 2, strikeRatePct: 16.7, staked: 120, returned: 64, netProfit: -56, potPct: -46.7, avgWinOdds: 3.2 },
        legacy: { bets: 12, wins: 1, strikeRatePct: 8.3, staked: 120, returned: 95, netProfit: -25, potPct: -20.8, avgWinOdds: 9.5 },
        races: flippedRaces,
      },
    };
    return {
      historyScope: 'v1.2_live' as const,
      onHistoryScopeChange: () => {},
      coreOnly: true,
      onToggleCoreOnly: () => {},
      calibrationMode: 'top_picks' as const,
      onCalibrationModeChange: () => {},
      calibration: computeCalibrationReport([], { mode: 'top_picks' }),
      shadow,
      factorHealth: computeFactorHealth([]),
      hygiene: computeDataHygiene([]),
      loadingSettlements: false,
      loadingAuditRaces: false,
      auditRacesLoaded: false,
      isDark: false,
    };
  };

  it('uses unified 400 target and displays flipped avg winning odds on DesktopModelView', () => {
    const html = renderToStaticMarkup(createElement(DesktopModelView, makeModelProps()));
    expect(html).toContain('target ≥400 for significance');
    expect(html).toContain('184 / 400');
    expect(html).not.toContain('target ≥200');
    expect(html).not.toContain('500+ for factor tuning');
    expect(html).toContain('data-testid="flipped-avg-win-odds"');
    expect(html).toContain('v1.2: 2W (avg $3.20) · Leg: 1W (avg $9.50)');
  });

  it('shows count and Show all toggle (no silent truncation) plus avg winning odds on MobileModelView', () => {
    const html = renderToStaticMarkup(
      createElement(MobileModelView, {
        ...makeModelProps(),
        initialSubTab: 'shadow',
      })
    );
    expect(html).toContain('Flipped Races (10 of 12)');
    expect(html).toContain('data-testid="mobile-flipped-expand-btn"');
    expect(html).toContain('Show all 12');
    expect(html).toContain('data-testid="flipped-avg-win-odds"');
    expect(html).toContain('v1.2: 2W (avg $3.20) · Leg: 1W (avg $9.50)');

    const factorsHtml = renderToStaticMarkup(
      createElement(MobileModelView, {
        ...makeModelProps(),
        initialSubTab: 'factors',
      })
    );
    expect(factorsHtml).toContain('184 / 400');
    expect(factorsHtml).not.toContain('/ 200');
    expect(factorsHtml).not.toContain('500+');
  });
});

describe('TabToday', () => {
  it('renders clean empty state without throwing when meetings and races are empty', () => {
    const html = renderToStaticMarkup(
      createElement(TabToday, {
        dates: [],
        selectedDate: '',
        onDateChange: () => {},
        tierFilter: 'All',
        onTierFilterChange: () => {},
        meetings: [],
        races: [],
        onJumpToRace: () => {},
        onNavigateTab: () => {},
      })
    );
    expect(html).toContain('data-testid="desktop-today-view"');
    expect(html).toContain('No qualifying racecards loaded');
    expect(html).toContain('View Results');
  });

  it('renders non-empty meeting card with normalized apostrophe casing and clean labels', () => {
    const meeting = makeMeeting({ date: '2026-12-31', model_version: 'v1.2' });
    const race = makeRace({ date: '2026-12-31', model_version: 'v1.2' });
    const html = renderToStaticMarkup(
      createElement(TabToday, {
        dates: ['2026-12-31'],
        selectedDate: '2026-12-31',
        onDateChange: () => {},
        tierFilter: 'All',
        onTierFilterChange: () => {},
        meetings: [meeting],
        races: [race],
        onJumpToRace: () => {},
        onNavigateTab: () => {},
      })
    );
    expect(html).toContain('Randwick');
    expect(html).toContain('They&#x27;reallsisters');
    expect(html).not.toContain('They&#x27;Reallsisters');
    expect(html).not.toContain('TAB');
  });

  it('renders clean Market Movers without repetitive context labels, preserves #4 Gaillardia deductions, Daily Briefing, inline awaiting toggle, and <$1.50 pill', () => {
    const gaillardiaMover = {
      raceId: '2027-01-01_murray-bridge_r2',
      meetingSlug: 'murray-bridge',
      meetingName: 'Murray Bridge',
      state: 'SA',
      raceNumber: 2,
      jumpTimeLabel: '1:50 PM',
      runnerNumber: 4,
      runnerName: 'Gaillardia',
      barrier: 5,
      openingWin: 26.0,
      openingWinAdj: 24.5,
      effectiveDeductionCents: 6,
      liveWin: 13.0,
      ratedPrice: 18.48,
      movePct: 88.5,
      direction: 'firmer' as const,
      ratedContext: 'past_rated' as const,
      isTopPick: false,
    };

    const sharedTodayProps = {
      dates: ['2027-01-01'],
      selectedDate: '2027-01-01',
      onDateChange: () => {},
      tierFilter: 'All' as const,
      onTierFilterChange: () => {},
      tierCounts: { All: 2, Metro: 1, Provincial: 1, 'Country Feature': 0 },
      loading: false,
      error: null,
      totalMeetings: 2,
      upcomingCount: 2,
      awaitingResult: [
        {
          raceId: '2027-01-01_randwick_r1',
          meetingSlug: 'randwick',
          meetingName: 'Randwick',
          state: 'NSW',
          tier: 'Metro',
          raceNumber: 1,
          raceName: 'Sprint',
          distance: 1100,
          trackCondition: 'Good 4',
          jumpTimeLabel: '1:00 PM',
          jumpMs: Date.now() - 120000,
          countdown: { label: 'Jumping', urgency: 'closed' as const, diffMs: -120000 },
          topPick: null,
        },
      ],
      resultedCount: 1,
      abandonedCount: 0,
      allMeetingsAreMain: true,
      nextToJump: [
        {
          raceId: '2027-01-01_randwick_r2',
          meetingSlug: 'randwick',
          meetingName: 'Randwick',
          state: 'NSW',
          tier: 'Metro',
          raceNumber: 2,
          raceName: 'Plate',
          distance: 1200,
          trackCondition: 'Good 4',
          jumpTimeLabel: '1:35 PM',
          jumpMs: Date.now() + 240000,
          countdown: { label: '4m', urgency: 'imminent' as const, diffMs: 240000 },
          topPick: {
            runnerNumber: 9,
            name: 'Zeus Lightning',
            liveWin: 1.4,
            ratedPrice: 1.32,
            edgePct: null,
            isModelLean: false,
            isOddsOnSkipped: true,
          },
        },
      ],
      bestLeans: {
        items: [],
        totalVisibleCount: 0,
        totalBeforeLongshotFilter: 0,
        hiddenLongshotCount: 0,
      },
      includeLongshots: false,
      onToggleLongshots: () => {},
      mainTracksOnly: true,
      onToggleMainTracksOnly: () => {},
      movers: {
        firmers: [gaillardiaMover],
        drifters: [],
        totalSignificantMovers: 1,
      },
      meetingSnapshots: [],
      dayRecap: {
        resultedCount: 1,
        abandonedCount: 0,
        topPickWins: 0,
        topPickPlaces: 1,
        topPickTotal: 1,
        biggestFirmingWinner: null,
        topFairHits: [],
      },
      onJumpToRace: () => {},
      onNavigateTab: () => {},
    };

    const desktopHtml = renderToStaticMarkup(createElement(DesktopTodayView, sharedTodayProps));
    expect(desktopHtml).toContain('data-testid="daily-briefing-strip"');
    expect(desktopHtml).toContain('Daily Briefing');
    expect(desktopHtml).toContain('data-testid="awaiting-result-toggle"');
    expect(desktopHtml).toContain('1 awaiting result');
    expect(desktopHtml).toContain('data-testid="odds-on-skipped-pill"');
    expect(desktopHtml).toContain('Murray Bridge R2 · SA · Rated $18.48');
    expect(desktopHtml).toContain('$26.00 (adj. $24.50) →');
    expect(desktopHtml).toContain('6¢ scr. ded. removed');
    expect(desktopHtml).not.toContain('now shorter than our price');
    expect(desktopHtml).not.toContain('Past rated');
    expect(desktopHtml).not.toContain('Above rated');
    expect(desktopHtml).not.toContain('Below rated');
    expect(desktopHtml).not.toContain('TAB');

    const mobileMoversHtml = renderToStaticMarkup(
      createElement(MobileTodayView, { ...sharedTodayProps, initialSubTab: 'movers' })
    );
    expect(mobileMoversHtml).toContain('Murray Bridge R2 · SA · Rated $18.48');
    expect(mobileMoversHtml).toContain('6¢ scr. ded. removed');
    expect(mobileMoversHtml).not.toContain('now shorter than our price');
    expect(mobileMoversHtml).not.toContain('Past rated');
    expect(mobileMoversHtml).not.toContain('Above rated');
    expect(mobileMoversHtml).not.toContain('Below rated');
  });
});

describe('Results views (Tracked Exotics individual toggles & copy fixes)', () => {
  const makeExoticsResultsProps = (initialChartMode: 'top_picks' | 'exotics') => {
    const sampleDocs = [
      {
        settlement_id: 'ex-ssr-1',
        kind: 'race' as const,
        model_version: 'v1.2',
        race_id: 'r-1',
        date: '2026-12-31',
        meeting_slug: 'sandown',
        meeting_name: 'Sandown',
        state: 'VIC',
        tier: 'Metro' as const,
        race_number: 1,
        track_condition: 'Good 4',
        track_condition_band: 'Good',
        distance_band: 'Sprint',
        fluc_direction: 'Steady',
        exacta: {
          category: 'exacta',
          display: '1 / 2',
          combinations: 2,
          flexi_pct: 500,
          stake: 10,
          won: true,
          dividend: 12,
          return: 60,
          profit: 50,
        },
        trifecta: {
          category: 'trifecta',
          display: '1 / 2 / 3',
          combinations: 6,
          flexi_pct: 166,
          stake: 10,
          won: false,
          dividend: 0,
          return: 0,
          profit: -10,
        },
      },
    ];
    const exoticsEquitySeries = buildExoticsEquitySeries(sampleDocs, true);
    return {
      historyScope: 'v1.2_live' as const,
      onHistoryScopeChange: () => {},
      coreOnly: true,
      onToggleCoreOnly: () => {},
      timeframe: 'all' as const,
      onTimeframeChange: () => {},
      timeframeCounts: { today: 1, '7d': 1, '30d': 1, all: 1 },
      showLegacyOverlay: false,
      onToggleLegacyOverlay: () => {},
      showTrackedExotics: true,
      onToggleTrackedExotics: () => {},
      passiveExotics: [
        { key: 'exacta', label: 'Exacta', bets: 1, wins: 1, staked: 10, netProfit: 50, potPct: 500 },
        { key: 'trifecta', label: 'Trifecta', bets: 1, wins: 0, staked: 10, netProfit: -10, potPct: -100 },
      ],
      exoticsEquitySeries,
      summary: computeReconciledSummary([], {}),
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
      ticketRows: [],
      totalRaceCountInScope: 1,
      outcomeFilter: 'all' as const,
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
      initialChartMode,
    };
  };

  it('replaces Exact Stake, updates contextual Exotics hint, and renders accessible aria-pressed exotic cards on Desktop & Mobile', () => {
    const desktopExoticsHtml = renderToStaticMarkup(
      createElement(DesktopResultsView, makeExoticsResultsProps('exotics'))
    );
    expect(desktopExoticsHtml).not.toContain('Exact Stake');
    expect(desktopExoticsHtml).toContain('Combined Stake $20');
    expect(desktopExoticsHtml).not.toContain('Switch the chart above to Exotics');
    expect(desktopExoticsHtml).toContain('Click any exotic card below to toggle its curve');
    expect(desktopExoticsHtml).toContain('data-testid="exotic-card-exacta"');
    expect(desktopExoticsHtml).toContain('aria-pressed="true"');
    expect(desktopExoticsHtml).toContain('data-testid="exotics-mode-bundled"');

    const desktopTopPicksHtml = renderToStaticMarkup(
      createElement(DesktopResultsView, makeExoticsResultsProps('top_picks'))
    );
    expect(desktopTopPicksHtml).toContain('Switch the chart above to Exotics');
    expect(desktopTopPicksHtml).toContain('aria-pressed="false"');

    const mobileExoticsHtml = renderToStaticMarkup(
      createElement(MobileResultsView, makeExoticsResultsProps('exotics'))
    );
    expect(mobileExoticsHtml).not.toContain('Exact Stake');
    expect(mobileExoticsHtml).toContain('Combined Stake $20');
    expect(mobileExoticsHtml).toContain('data-testid="exotic-card-exacta"');
    expect(mobileExoticsHtml).toContain('aria-pressed="true"');
    expect(mobileExoticsHtml).toContain('Tap card to toggle curve');
  });
});
