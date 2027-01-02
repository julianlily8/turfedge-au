import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { formatTrackCondition, flattenParentheses } from './plainLabels';
import { buildRaceRestrictionPills, expandVenueCode } from './formCardHelpers';
import { resolveRunnerComment } from './topFour';
import { buildEquityCurveSeries, buildSettledTicketRows } from './resultsAnalytics';
import { FullFormCard } from '../components/FullFormCard';
import { RunnerAuditDrawer } from '../components/RunnerAuditDrawer';
import { DesktopRaceView } from '../components/DesktopRaceView';
import { MobileRaceView } from '../components/MobileRaceView';
import { DesktopResultsView } from '../components/DesktopResultsView';
import { MobileResultsView } from '../components/MobileResultsView';
import { DesktopTodayView } from '../components/DesktopTodayView';
import { MobileTodayView } from '../components/MobileTodayView';
import type { MeetingDoc, RaceDoc, ScoredRunner, SettlementDoc } from './types';

function makeRunner(overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    runner_number: 5,
    name: 'Test Galloper',
    barrier: 1,
    jockey: 'J. Kah',
    trainer: 'C. Maher',
    weight_carried: 58,
    apprentice_claim_kg: 0,
    age: 4,
    sex: 'G',
    colour: 'Bay',
    opening_win: 5.0,
    live_win: 4.5,
    rated_price: 4.0,
    composite_score: 76.4,
    probabilities: { win: 0.25, place: 0.55 },
    last_twenty_starts: '1234',
    career_starts: 4,
    is_debutant: false,
    is_scratched: false,
    audit_23pt: [],
    locked_audit_23pt: [],
    ...overrides,
  } as ScoredRunner;
}

function makeRace(runners: ScoredRunner[], overrides: Partial<RaceDoc> = {}): RaceDoc {
  return {
    race_id: '2027-01-02_toowoomba_r7',
    date: '2027-01-02',
    meeting_slug: 'toowoomba',
    meeting_name: 'Toowoomba',
    state: 'QLD',
    tier: 'Provincial',
    race_number: 7,
    name: 'Benchmark 62 Handicap',
    status: 'open',
    advertised_start: '2027-01-02T09:00:00Z',
    distance: 1300,
    distance_band: 'Middle',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    rail_position: '+4m Entire',
    weather: { condition: 'Fine', temp_c: 24, wind_kph: 12 },
    meeting_bias: { sample_size: 0, summary: '' },
    scored_runners: runners,
    win_selection: null,
    top_10: [],
    exotics: { exacta: null, trifecta: null, first4: null },
    ...overrides,
  } as RaceDoc;
}

const sampleMeeting = {
  meeting_id: '2027-01-02_toowoomba',
  date: '2027-01-02',
  meeting_slug: 'toowoomba',
  meeting_name: 'Toowoomba',
  display_name: 'Toowoomba',
  state: 'QLD',
  tier: 'Provincial',
  track_condition: 'Good 4',
  rail_position: '+3m Entire . (Pent: 5.56)',
  quaddie_races: [4, 5, 6, 7],
  weather: { temp_c: 24, wind_kph: 10 },
  meeting_bias: { sample_size: 0, summary: '', pace_bias: 'Neutral', barrier_bias: 'Neutral' },
  race_count: 7,
} as unknown as MeetingDoc;

describe('Cycle 28.5 targeted fixes', () => {
  it('1. Resolves settled silks from win_silk_url, win_all.silk_url, and cross-date race lookups (incl. skipped rows)', () => {
    const sDirect: SettlementDoc = {
      settlement_id: '2027-01-01_canterbury_r1',
      kind: 'race',
      date: '2027-01-01',
      race_id: '2027-01-01_canterbury_r1',
      meeting_slug: 'canterbury',
      meeting_name: 'Canterbury',
      state: 'NSW',
      tier: 'Metro',
      race_number: 1,
      track_condition: 'Good 4',
      track_condition_band: 'Good',
      distance_band: 'Sprint',
      fluc_direction: 'Steady',
      win_silk_url: 'https://cdn.example/silks/direct-top.png',
      win_all: {
        category: 'win_all',
        runner_number: 2,
        runner_name: 'Direct Silk',
        stake: 10,
        won: true,
        settled_odds: 3.5,
        live_price: 3.4,
        rated_price: 3.0,
        return: 35,
        profit: 25,
        is_value_overlay: true,
        fluc_direction: 'Steady',
        fluc_pct: 0,
      },
    };
    const sFromRace: SettlementDoc = {
      ...sDirect,
      settlement_id: '2027-01-01_mornington_r2',
      race_id: '2027-01-01_mornington_r2',
      meeting_slug: 'mornington',
      meeting_name: 'Mornington',
      state: 'VIC',
      race_number: 2,
      win_silk_url: null,
      win_all: {
        ...sDirect.win_all!,
        runner_number: 7,
        runner_name: 'Lazy Silk',
        silk_url: null,
      },
    };
    const lazyRace = makeRace([makeRunner({ runner_number: 7, name: 'Lazy Silk', silk_url: 'https://cdn.example/silks/lazy-7.png' })], {
      race_id: '2027-01-01_mornington_r2',
      date: '2027-01-01',
      meeting_slug: 'mornington',
      meeting_name: 'Mornington',
      race_number: 2,
    });

    const rows = buildSettledTicketRows([sDirect, sFromRace], new Map(), {}, [lazyRace]);
    expect(rows[0].silkUrl).toBe('https://cdn.example/silks/direct-top.png');
    expect(rows[1].silkUrl).toBe('https://cdn.example/silks/lazy-7.png');
  });

  it('2. Renders ALL stored starts by default without Show all toggle or 6-start cap', () => {
    const twelveStarts = Array.from({ length: 12 }, (_, idx) => ({
      type: 'race' as const,
      date: `2026-${String(12 - Math.floor(idx / 2)).padStart(2, '0')}-${idx % 2 === 0 ? '20' : '05'}`,
      track: 'SANH',
      distance_m: 1400,
      track_condition: 'G3',
      class_code: 'G3',
      finish_pos: (idx % 6) + 1,
      field_size: 10,
      margin_l: idx === 0 ? 0.5 : 1.2,
      barrier: 4,
      weight_kg: 57.5,
      jockey: 'J. Kah',
      starting_price: 4.5,
    }));
    const runner = makeRunner({ recent_history: twelveStarts });
    const race = makeRace([runner]);

    const fullHtml = renderToStaticMarkup(
      createElement(FullFormCard, {
        runner,
        race,
        trackCondition: 'Good 4',
        onOpenBreakdown: () => {},
      })
    );
    expect(fullHtml.match(/data-testid="recent-start-row-singleline"/g)).toHaveLength(12);
    expect(fullHtml).not.toContain('Show all');
    expect(fullHtml).toContain('Last 12 races');
    // Desktop 1-line row + full Sandown Hillside + Good 3 + Grp 3 (no G3 collision!)
    expect(fullHtml).toContain('data-testid="recent-start-desktop-line"');
    expect(fullHtml).toContain('Sandown Hillside');
    expect(fullHtml).toContain('>Good 3<');
    expect(fullHtml).toContain('>Grp 3<');
  });

  it('3. Expands AU, NZ, Legacy, International, and French track conditions without guessing AU numbers, and formats Group 1-3 as Grp 1-3', () => {
    // AU/NZ numbered + synthetic
    expect(formatTrackCondition('F1')).toBe('Firm 1');
    expect(formatTrackCondition('F2')).toBe('Firm 2');
    expect(formatTrackCondition('G3')).toBe('Good 3');
    expect(formatTrackCondition('g4')).toBe('Good 4');
    expect(formatTrackCondition('S5')).toBe('Soft 5');
    expect(formatTrackCondition('S7')).toBe('Soft 7');
    expect(formatTrackCondition('H8')).toBe('Heavy 8');
    expect(formatTrackCondition('H10')).toBe('Heavy 10');
    expect(formatTrackCondition('SYN')).toBe('Synthetic');
    expect(formatTrackCondition('synth')).toBe('Synthetic');
    // AU legacy
    expect(formatTrackCondition('Fast')).toBe('Fast');
    expect(formatTrackCondition('Dead4')).toBe('Dead 4');
    expect(formatTrackCondition('Slow 6')).toBe('Slow 6');
    // International (strictly no fabricated AU numbers!)
    expect(formatTrackCondition('GF')).toBe('Good to Firm');
    expect(formatTrackCondition('GS')).toBe('Good to Soft');
    expect(formatTrackCondition('GY')).toBe('Good to Yielding');
    expect(formatTrackCondition('YS')).toBe('Yielding to Soft');
    expect(formatTrackCondition('G')).toBe('Good');
    expect(formatTrackCondition('GD')).toBe('Good');
    expect(formatTrackCondition('F')).toBe('Firm');
    expect(formatTrackCondition('FM')).toBe('Firm');
    expect(formatTrackCondition('HD')).toBe('Hard');
    expect(formatTrackCondition('Y')).toBe('Yielding');
    expect(formatTrackCondition('YL')).toBe('Yielding');
    expect(formatTrackCondition('YLD')).toBe('Yielding');
    expect(formatTrackCondition('S')).toBe('Soft');
    expect(formatTrackCondition('SF')).toBe('Soft');
    expect(formatTrackCondition('SFT')).toBe('Soft');
    expect(formatTrackCondition('H')).toBe('Heavy');
    expect(formatTrackCondition('HY')).toBe('Heavy');
    expect(formatTrackCondition('HVY')).toBe('Heavy');
    expect(formatTrackCondition('FT')).toBe('Fast');
    expect(formatTrackCondition('WF')).toBe('Wet Fast');
    expect(formatTrackCondition('WS')).toBe('Wet Slow');
    expect(formatTrackCondition('SL')).toBe('Slow');
    expect(formatTrackCondition('SY')).toBe('Sloppy');
    expect(formatTrackCondition('MY')).toBe('Muddy');
    expect(formatTrackCondition('FZ')).toBe('Frozen');
    expect(formatTrackCondition('STAND')).toBe('Standard');
    expect(formatTrackCondition('AW')).toBe('All-Weather');
    expect(formatTrackCondition('PSF')).toBe('All-Weather (PSF)');
    // French & unknown passthrough
    expect(formatTrackCondition('Bon')).toBe('Bon');
    expect(formatTrackCondition('BON SOUPLE')).toBe('Bon Souple');
    expect(formatTrackCondition('Très Souple')).toBe('Très Souple');
    expect(formatTrackCondition('TRÈS LOURD')).toBe('Très Lourd');
    expect(formatTrackCondition('MYSTERY_CODE')).toBe('MYSTERY_CODE');

    // Group race grade formatting prevents G3 collision with Good 3
    const grp3 = buildRaceRestrictionPills({ type: 'race', date: '2026-12-10', track: 'FLEM', class_code: 'G3' });
    expect(grp3?.classPill).toBe('Grp 3');
    const grp1 = buildRaceRestrictionPills({ type: 'race', date: '2026-12-10', track: 'FLEM', class_code: 'GROUP 1' });
    expect(grp1?.classPill).toBe('Grp 1');
  });

  it('4. Expands remaining RISA venue codes while keeping Sandown Hillside & Lakeside distinct', () => {
    expect(expandVenueCode('OAKB')).toBe('Oakbank');
    expect(expandVenueCode('SBYN')).toBe('Strathalbyn');
    expect(expandVenueCode('BORD')).toBe('Bordertown');
    expect(expandVenueCode('NARA')).toBe('Naracoorte');
    expect(expandVenueCode('CAUH')).toBe('Caulfield Heath');
    expect(expandVenueCode('SAND')).toBe('Sandown');
    expect(expandVenueCode('Sand')).toBe('Sandown');
    expect(expandVenueCode('SANH')).toBe('Sandown Hillside');
    expect(expandVenueCode('SANL')).toBe('Sandown Lakeside');
    expect(expandVenueCode('TWBI')).toBe('Toowoomba Inner');
    expect(expandVenueCode('DALB')).toBe('Dalby');
    expect(expandVenueCode('MREE')).toBe('Moree');
    expect(expandVenueCode('KCOY')).toBe('Kilcoy');
    expect(expandVenueCode('CHIN')).toBe('Chinchilla');
  });

  it('5. Suppresses fake +X% vs fair and Rated shorter than fair market at the $151 cap', () => {
    const cappedRunner = makeRunner({
      runner_number: 11,
      name: 'Extreme Longshot',
      opening_win: 151,
      live_win: 201,
      rated_price: 151,
      probabilities: { win: 0.0066, top2: 0.015, top3: 0.03, top4: 0.05, top10: 0.25 },
    });
    const favRunner = makeRunner({
      runner_number: 1,
      name: 'Short Fav',
      opening_win: 1.8,
      live_win: 1.8,
      rated_price: 1.9,
      probabilities: { win: 0.52, top2: 0.72, top3: 0.8, top4: 0.88, top10: 0.99 },
    });
    const race = makeRace([favRunner, cappedRunner]);

    const drawerHtml = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, { runner: cappedRunner, race, onClose: () => {} })
    );
    expect(drawerHtml).toContain('Capped $151');
    expect(drawerHtml).not.toContain('data-testid="drawer-ev-strip"');
    expect(drawerHtml).not.toContain('Rated shorter than fair market');

    const cappedNoVigMap = new Map([
      [
        11,
        {
          runnerNumber: 11,
          pNoVig: 0.004,
          pModel: 0.0066,
          fairOdds: 250,
          edgePct: 65.0,
          probDiffPp: 0.26,
          overroundPct: 120,
          isModelLean: true,
          trueEvPct: 32.0,
          isPositiveEv: true,
        },
      ],
    ]);

    const desktopHtml = renderToStaticMarkup(
      createElement(DesktopRaceView, {
        race,
        meeting: sampleMeeting,
        topFourRunners: [favRunner, cappedRunner],
        noVigEdges: cappedNoVigMap,
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      })
    );
    expect(desktopHtml).toContain('Capped $151');
    expect(desktopHtml).not.toContain('+65.0% vs fair');

    const mobileHtml = renderToStaticMarkup(
      createElement(MobileRaceView, {
        dates: ['2027-01-02'],
        selectedDate: '2027-01-02',
        onDateChange: () => {},
        meetings: [sampleMeeting],
        activeMeeting: sampleMeeting,
        onSelectMeeting: () => {},
        meetingRaces: [race],
        activeRace: race,
        onSelectRace: () => {},
        topFourRunners: [favRunner, cappedRunner],
        noVigEdges: cappedNoVigMap,
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      } as never)
    );
    expect(mobileHtml).toContain('Capped $151');
    expect(mobileHtml).not.toContain('+65.0% vs fair');
  });

  it('6. Unifies RUNNER COMMENTS between FullFormCard and RunnerAuditDrawer, fixes Draws inside, and clarifies Pre-market / none', () => {
    const runner = makeRunner({
      runner_number: 13,
      name: 'Willa',
      barrier: 1,
      speedmap_label: '',
      ai_note: 'On pace chance returning from a freshen.',
      form_comment: '',
    });
    const race = makeRace([runner], {
      scratched_runners: [
        { runner_number: 1, name: 'Early Out', is_scratched: true, deduction_status: 'pre_market', win_deduction_cents: 0 },
        { runner_number: 2, name: 'Zero Ded', is_scratched: true, deduction_status: 'none', win_deduction_cents: 0 },
      ],
    });

    const expectedComment = resolveRunnerComment(runner, { trackCondition: 'Good 4' });
    expect(expectedComment).not.toContain('Draws an inside draw');
    expect(expectedComment).toContain('Draws inside (barrier 1)');

    const cardHtml = renderToStaticMarkup(
      createElement(FullFormCard, { runner, race, trackCondition: 'Good 4', onOpenBreakdown: () => {} })
    );
    const drawerHtml = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, { runner, race, onClose: () => {} })
    );
    expect(cardHtml).toContain(expectedComment);
    expect(drawerHtml).toContain(expectedComment);

    const desktopHtml = renderToStaticMarkup(
      createElement(DesktopRaceView, {
        race,
        meeting: sampleMeeting,
        topFourRunners: [runner],
        noVigEdges: new Map(),
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      })
    );
    expect(desktopHtml).toContain('Pre-market / none');
    expect(desktopHtml).toContain('No deductions');
  });

  it('7. Renders full mobile FLUCS without ellipsis, balances SYNTHETIC & Prep grid, cleans Pent spacing, and uses Market $ on Results', () => {
    const flucRunner = makeRunner({
      opening_win: 10.0,
      live_win: 5.5,
      price_flucs: [10.0, 9.5, 8.5, 7.5, 6.5, 6.0, 5.5],
      form_stats: {
        synthetic: '0: 0-0-0',
        first_up: '2: 1-0-0',
        second_up: '2: 0-1-0',
      },
    });
    const race = makeRace([flucRunner]);

    const mobileHtml = renderToStaticMarkup(
      createElement(MobileRaceView, {
        dates: ['2027-01-02'],
        selectedDate: '2027-01-02',
        onDateChange: () => {},
        meetings: [sampleMeeting],
        activeMeeting: sampleMeeting,
        onSelectMeeting: () => {},
        meetingRaces: [race],
        activeRace: race,
        onSelectRace: () => {},
        topFourRunners: [flucRunner],
        noVigEdges: new Map(),
        onSelectRunner: () => {},
        expandedRunnerNums: new Set(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      } as never)
    );
    expect(mobileHtml).not.toContain('→ … →');
    expect(mobileHtml).toContain('$10.00');
    expect(mobileHtml).toContain('$9.50');
    expect(mobileHtml).toContain('$8.50');
    expect(mobileHtml).toContain('$7.50');
    expect(mobileHtml).toContain('$6.50');
    expect(mobileHtml).toContain('$6.00');
    expect(mobileHtml).toContain('$5.50');

    // SYNTHETIC: 0: 0-0-0 hidden on mobile (no orphan tile) and 2 prep cards use md:grid-cols-2
    const cardZeroSyn = renderToStaticMarkup(
      createElement(FullFormCard, { runner: flucRunner, race, trackCondition: 'Good 4', onOpenBreakdown: () => {} })
    );
    expect(cardZeroSyn).toMatch(/data-testid="stat-tile-synthetic"[^>]*class="[^"]*hidden md:block/);
    expect(cardZeroSyn).toMatch(/data-testid="prep-stat-cards"[^>]*class="[^"]*md:grid-cols-2/);

    // Non-zero SYNTHETIC spans 2 cols on mobile so no empty square
    const synRunner = makeRunner({ form_stats: { synthetic: '2: 1-0-0' } });
    const cardPosSyn = renderToStaticMarkup(
      createElement(FullFormCard, { runner: synRunner, race, trackCondition: 'Good 4', onOpenBreakdown: () => {} })
    );
    expect(cardPosSyn).toMatch(/data-testid="stat-tile-synthetic"[^>]*class="[^"]*col-span-2/);

    // flattenParentheses strips stray space before comma ("Entire , Pent:" -> "Entire, Pent:")
    expect(flattenParentheses('+3m Entire . (Pent: 5.56)')).toBe('+3m Entire, Pent: 5.56');
    expect(flattenParentheses('+3m Entire (Pent: 5.56)')).toBe('+3m Entire, Pent: 5.56');

    // Pent: 5.56 wrapped in whitespace-nowrap on Desktop & Mobile Today Tracks & Bias
    const sharedTodayProps = {
      dates: ['2027-01-02'],
      selectedDate: '2027-01-02',
      onDateChange: () => {},
      historyScope: 'v2.0_live' as const,
      onHistoryScopeChange: () => {},
      tierFilter: 'All' as const,
      onTierFilterChange: () => {},
      tierCounts: { All: 1, Metro: 0, Provincial: 1, 'Country Feature': 0 },
      loading: false,
      error: null,
      totalMeetings: 1,
      upcomingCount: 1,
      awaitingResult: [],
      resultedCount: 0,
      abandonedCount: 0,
      allMeetingsAreMain: true,
      nextToJump: [],
      bestLeans: { items: [], totalVisibleCount: 0, hiddenLongshotCount: 0, hiddenMinorCount: 0 },
      includeLongshots: false,
      onToggleLongshots: () => {},
      mainTracksOnly: true,
      onToggleMainTracksOnly: () => {},
      movers: { firmers: [], drifters: [] },
      meetingSnapshots: [
        {
          meetingSlug: 'toowoomba',
          displayName: 'Toowoomba',
          state: 'QLD',
          tier: 'Provincial' as const,
          trackCondition: 'Good 4',
          railPosition: 'Rail +3m Entire, Pent: 5.56',
          weatherLine: '24°C · Fine',
          windEffect: '',
          biasSummary: '',
          resultedCount: 0,
          totalCount: 7,
          firstRaceId: race.race_id,
          firstUpcomingRaceId: race.race_id,
          podcastMentions: [],
        },
      ],
      dayRecap: {
        resultedRaces: 0,
        stakedCount: 0,
        wins: 0,
        places: 0,
        staked: 0,
        returned: 0,
        netProfit: 0,
        potPct: 0,
        bestHit: null,
        results: [],
      },
      onJumpToRace: () => {},
      onNavigateTab: () => {},
    };

    const todayDesktopHtml = renderToStaticMarkup(createElement(DesktopTodayView, sharedTodayProps as never));
    expect(todayDesktopHtml).toContain('<span class="whitespace-nowrap">Pent: 5.56</span>');

    const todayMobileHtml = renderToStaticMarkup(
      createElement(MobileTodayView, { ...sharedTodayProps, initialSubTab: 'tracks' } as never)
    );
    expect(todayMobileHtml).toContain('<span class="whitespace-nowrap">Pent: 5.56</span>');

    // Results Settled subline uses Market $X.XX instead of Live $X.XX
    const ticketRow = buildSettledTicketRows(
      [
        {
          settlement_id: '2027-01-01_canterbury_r1',
          kind: 'race',
          date: '2027-01-01',
          race_id: '2027-01-01_canterbury_r1',
          meeting_slug: 'canterbury',
          meeting_name: 'Canterbury',
          state: 'NSW',
          tier: 'Metro',
          race_number: 1,
          track_condition: 'Good 4',
          track_condition_band: 'Good',
          distance_band: 'Sprint',
          fluc_direction: 'Steady',
          win_all: {
            category: 'win_all',
            runner_number: 1,
            runner_name: 'Market Label Horse',
            stake: 10,
            won: true,
            settled_odds: 4.2,
            tote_sp: 4.2,
            live_price: 4.0,
            rated_price: 3.5,
            return: 42,
            profit: 32,
            is_value_overlay: true,
            fluc_direction: 'Steady',
            fluc_pct: 0,
          },
        },
      ],
      new Map(),
      {},
      []
    );
    const sharedResultsProps = {
      historyScope: 'v2.0_live' as const,
      onHistoryScopeChange: () => {},
      coreOnly: true,
      onToggleCoreOnly: () => {},
      timeframe: 'all' as const,
      onTimeframeChange: () => {},
      timeframeCounts: { all: 1, '7d': 1, '30d': 1, today: 0 },
      showLegacyOverlay: false,
      onToggleLegacyOverlay: () => {},
      showTrackedExotics: false,
      onToggleTrackedExotics: () => {},
      passiveExotics: [],
      exoticsEquitySeries: null,
      summary: {
        resultedRaces: 1,
        stakedBets: 1,
        wins: 1,
        losses: 0,
        skippedCount: 0,
        voidCount: 0,
        totalStaked: 10,
        totalReturn: 42,
        netProfit: 32,
        potPct: 320,
        strikeRatePct: 100,
        avgWinOdds: 4.2,
        biggestWin: null,
        longestLosingRun: 0,
        bspSampleCount: 0,
        bspNetProfit: null,
        bspPotPct: null,
      },
      equitySeries: buildEquityCurveSeries([], {}, false),
      breakdowns: { state: [], odds: [], condition: [], distance: [] },
      dailyEntries: [],
      ticketRows: ticketRow,
      totalRaceCountInScope: 1,
      outcomeFilter: 'all' as const,
      onOutcomeFilterChange: () => {},
      searchQuery: '',
      onSearchQueryChange: () => {},
      overrides: {},
      onUpdateOverride: () => {},
      onResetOverrides: () => {},
      isDark: false,
      sliceFilter: { state: [], oddsBand: [], conditionBand: [], distanceBand: [], date: null },
      onToggleSlice: () => {},
      onClearSlices: () => {},
      activeDimension: 'state' as const,
      onActiveDimensionChange: () => {},
      selectedExoticSeries: [] as const,
      onToggleExoticSeries: () => {},
    };
    const resDesktop = renderToStaticMarkup(createElement(DesktopResultsView, sharedResultsProps as never));
    const resMobile = renderToStaticMarkup(
      createElement(MobileResultsView, { ...sharedResultsProps, initialSubTab: 'settled' } as never)
    );
    expect(resDesktop).toContain('Market $4.00');
    expect(resDesktop).not.toContain('Live $4.00');
    expect(resMobile).toContain('Market $4.00');
    expect(resMobile).not.toContain('Live $4.00');
  });
});
