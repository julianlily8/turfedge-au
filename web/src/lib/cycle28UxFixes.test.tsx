import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { FullFormCard } from '../components/FullFormCard';
import { HistoryScopeSelect } from '../components/HistoryScopeSelect';
import { MobileRaceView } from '../components/MobileRaceView';
import { MobileResultsView } from '../components/MobileResultsView';
import { RecentStartsList } from '../components/RecentStartsList';
import { RunnerAuditDrawer } from '../components/RunnerAuditDrawer';
import { expandTrackCodesInProse } from './plainLabels';
import { buildSettledTicketRows } from './resultsAnalytics';
import type { MeetingDoc, RaceDoc, ScoredRunner, SettlementDoc } from './types';

function makeRunner(num: number, overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    rank: num,
    runner_number: num,
    name: `Runner ${num}`,
    barrier: num,
    jockey: 'Jake Toeroek',
    trainer: 'R. & C. Jolly',
    apprentice_claim_kg: 0,
    weight_allocated: 58,
    weight_carried: 58,
    gear: 'Blinkers First Time, Tongue Tie, Ear Muffs (Pre-Race Only), Nose Roll',
    sire: 'Snitzel',
    dam: 'Test Dam',
    last_twenty_starts: '12x34',
    opening_win: 4.0,
    live_win: 4.57, // movePct = (1/4.57 / (1/4.0) - 1) * 100 = -12.47% -> rounds to -12%
    rated_price: 4.2,
    is_value_overlay: false,
    edge_pct: 2.5,
    speedmap_label: 'On-Pace',
    composite_score: 62,
    silk_url: `https://silks.test/runner-${num}.png`,
    market_fluc: {
      opening_win: 4.0,
      live_win: 4.57,
      opening_implied_prob: 25,
      live_implied_prob: 21.88,
      implied_prob_delta_pct: -3.12,
      fluc_pct: -12.47,
      direction: 'Drifter',
    },
    probabilities: { win: 0.23, top2: 0.45, top3: 0.65, top4: 0.78, top10: 1 },
    audit_23pt: [],
    ...overrides,
  };
}

describe('Cycle 28 plain-English UX, RISA expansion, gear wrap, mobile chart & settled silks', () => {
  it('expands standalone RISA codes like NHIL, MUBR, MRPK, MORP in prose', () => {
    expect(expandTrackCodesInProse('Arrives off a sharp NHIL victory.')).toBe(
      'Arrives off a sharp Nhill victory.'
    );
    expect(expandTrackCodesInProse('Placed at MUBR and MRPK before MORP.')).toBe(
      'Placed at Murray Bridge and Morphettville Parks before Morphettville.'
    );
  });

  it('wraps long Gear pills without truncate and hides orphan Synthetic tile on mobile when empty', () => {
    const runner = makeRunner(1);
    const race = {
      race_id: '2027-01-01_mb_r1',
      date: '2027-01-01',
      meeting_slug: 'murray-bridge',
      meeting_name: 'Murray Bridge',
      race_number: 1,
      track_condition: 'Good 4',
      scored_runners: [runner],
    } as unknown as RaceDoc;
    const html = renderToStaticMarkup(
      <FullFormCard runner={runner} race={race} trackCondition="Good 4" onOpenBreakdown={() => {}} />
    );
    expect(html).toContain('data-testid="runner-gear-pill"');
    expect(html).toContain('whitespace-normal break-words');
    expect(html).not.toContain('<span class="truncate">Gear:');
    expect(html).toContain('Rating Breakdown →');
    expect(html).toContain('data-testid="stat-tile-synthetic"');
    expect(html).toContain('hidden md:block');
  });

  it('renders plain-English scope labels outside Model and technical labels inside Model', () => {
    const plainHtml = renderToStaticMarkup(
      <HistoryScopeSelect value="v2.0_live" onChange={() => {}} />
    );
    expect(plainHtml).toContain('>Current</option>');
    expect(plainHtml).toContain('>Previous Model</option>');
    expect(plainHtml).not.toContain('v2.0 Live');

    const techHtml = renderToStaticMarkup(
      <HistoryScopeSelect value="v2.0_live" onChange={() => {}} variant="technical" />
    );
    expect(techHtml).toContain('>v2.0 Live</option>');
    expect(techHtml).toContain('>Legacy (v1.0)</option>');
  });

  it('keeps MobileResultsView chart and Previous Model compare toggle rendered on Overview, Breakdowns & Settled', () => {
    const baseProps = {
      historyScope: 'v2.0_live' as const,
      onHistoryScopeChange: () => {},
      coreOnly: true,
      onToggleCoreOnly: () => {},
      timeframe: 'all' as const,
      onTimeframeChange: () => {},
      timeframeCounts: { today: 1, '7d': 1, '30d': 1, all: 1 },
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
        strikeRatePct: 100,
        totalStaked: 10,
        totalReturn: 35,
        netProfit: 25,
        potPct: 250,
        avgWinOdds: 3.5,
      } as any,
      equitySeries: {
        points: [{ raceIndex: 1, label: 'MB R1', shortDate: '1 Jan', date: '2027-01-01', cumPnl: 25, legacyCumPnl: 10 }],
        hasLegacySeries: true,
        legacyPairedCount: 1,
        legacyNetProfit: 10,
        legacyPotPct: 100,
        recentForm: [],
      } as any,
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
    };

    for (const subTab of ['overview', 'breakdowns', 'settled'] as const) {
      const html = renderToStaticMarkup(<MobileResultsView {...baseProps} initialSubTab={subTab} />);
      expect(html).toContain('data-testid="mobile-results-chart-container"');
      expect(html).toContain('data-testid="mobile-results-compare-toggle"');
      expect(html).toContain('Previous Model');
    }
  });

  it('resolves Settled row silk strictly by exact runner_number (never array index)', () => {
    const races = [
      {
        race_id: '2027-01-01_mb_r1',
        date: '2027-01-01',
        meeting_slug: 'murray-bridge',
        race_number: 1,
        scored_runners: [
          makeRunner(6, { silk_url: 'https://silks.test/wrong-index0-r6.png' }),
          makeRunner(1, { silk_url: 'https://silks.test/correct-r1.png' }),
        ],
      },
    ] as unknown as RaceDoc[];
    const settlements = [
      {
        settlement_id: '2027-01-01_mb_r1',
        race_id: '2027-01-01_mb_r1',
        kind: 'race',
        date: '2027-01-01',
        meeting_slug: 'murray-bridge',
        meeting_name: 'Murray Bridge',
        state: 'SA',
        race_number: 1,
        track_condition: 'Good 4',
        track_condition_band: 'Good',
        distance_band: 'Sprint',
        win_all: {
          category: 'win_all',
          runner_number: 1,
          runner_name: 'By Hand',
          stake: 10,
          won: true,
          void: false,
          scratched: false,
          finish_position: 1,
          settled_odds: 9.0,
          live_price: 9.0,
          rated_price: 8.2,
          return: 90,
          profit: 80,
          is_value_overlay: true,
          fluc_direction: 'Steady',
          fluc_pct: 0,
        },
      },
    ] as unknown as SettlementDoc[];

    const rows = buildSettledTicketRows(settlements, new Map([['2027-01-01_mb_r1', 'SA']]), {}, races);
    expect(rows).toHaveLength(1);
    expect(rows[0].silkUrl).toBe('https://silks.test/correct-r1.png');
  });

  it('unifies drift rounding (Math.round) across drawer & mobile card and uses readable Jumpout/G4 in compact Recent Starts', () => {
    const runner = makeRunner(2, {
      opening_win: 4.0,
      live_win: 4.57,
      recent_history: [
        {
          type: 'jumpout',
          date: '2026-12-20',
          track: 'MUBR',
          distance_m: 1000,
          track_condition: 'Good 4',
          finish_pos: 2,
          field_size: 5,
          margin_l: 0.4,
          barrier: 3,
          weight_kg: 58.0,
          jockey: 'Jake Toeroek',
        },
      ],
    });
    const meeting = {
      meeting_slug: 'murray-bridge',
      date: '2027-01-01',
      name: 'Murray Bridge',
      display_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Provincial',
      track_condition: 'Good 4',
      track_condition_band: 'Good',
      rail_position: 'True',
      quaddie_races: [],
      race_count: 8,
    } as unknown as MeetingDoc;
    const race = {
      race_id: '2027-01-01_mb_r1',
      date: '2027-01-01',
      meeting_slug: 'murray-bridge',
      meeting_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Provincial',
      race_number: 1,
      name: 'Maiden',
      status: 'Open',
      advertised_start: '2027-01-01T02:00:00Z',
      distance: 1200,
      distance_band: 'Sprint',
      track_condition: 'Good 4',
      track_condition_band: 'Good',
      rail_position: 'True',
      scored_runners: [runner],
    } as unknown as RaceDoc;

    const drawerHtml = renderToStaticMarkup(
      <RunnerAuditDrawer runner={runner} race={race} onClose={() => {}} />
    );
    const mobileHtml = renderToStaticMarkup(
      <MobileRaceView
        dates={['2027-01-01']}
        selectedDate="2027-01-01"
        onDateChange={() => {}}
        meetings={[meeting]}
        activeMeeting={meeting}
        onSelectMeeting={() => {}}
        meetingRaces={[race]}
        activeRace={race}
        onSelectRace={() => {}}
        topFourRunners={[runner]}
        noVigEdges={new Map()}
        onSelectRunner={() => {}}
        expandedRunnerNums={new Set()}
        onToggleRunnerForm={() => {}}
        onToggleExpandAll={() => {}}
      />
    );
    // Both drawer and mobile card use Math.round(-12.47) -> -12%
    expect(drawerHtml).toContain('(-12%)');
    expect(mobileHtml).toContain('(-12%)');
    expect(mobileHtml).toContain('data-testid="mobile-form-pill-2"');

    const rsHtml = renderToStaticMarkup(
      <RecentStartsList runner={runner} raceDateIso="2027-01-01" expandableDetails />
    );
    expect(rsHtml).toContain('Jumpout 2/5');
    expect(rsHtml).not.toContain('>J 2/5<');
    expect(rsHtml).toContain('>Good 4<');
    expect(rsHtml).not.toContain('>G4<');
    expect(rsHtml).toContain('Murray Bridge');
    expect(rsHtml).toContain('Br 3 · 58.0kg · Jake Toeroek');
  });
});
