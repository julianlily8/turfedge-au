import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DesktopModelView } from './DesktopModelView';
import { FullFormCard, sanitizeGearLabel } from './FullFormCard';
import { InfoPopover } from './InfoPopover';
import { MobileModelView } from './MobileModelView';
import { RunnerAuditDrawer } from './RunnerAuditDrawer';
import { TabToday } from './TabToday';
import { TrackedExoticsAccordion } from './TrackedExoticsAccordion';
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
});
