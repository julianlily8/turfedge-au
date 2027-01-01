import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { buildDayRecap, buildDailyBriefing, buildMeetingSnapshots } from './todayAnalytics';
import { computeRaceNoVigEdges } from './modelMetrics';
import { cleanSpeedmapData } from './formCardHelpers';
import { buildUnifiedRacePreview } from './topFour';
import { buildEquityCurveSeries, buildSettledTicketRows, formatShortTrackCode } from './resultsAnalytics';
import { computeFactorHealth, computeShadowHeadToHead, computeDataHygiene } from './modelDiagnostics';
import { FullFormCard } from '../components/FullFormCard';
import { DesktopRaceView } from '../components/DesktopRaceView';
import { DesktopResultsView } from '../components/DesktopResultsView';
import { DesktopModelView } from '../components/DesktopModelView';
import type { MeetingDoc, RaceDoc, ScoredRunner, SettlementDoc } from './types';

function makeRunner(rn: number, overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    rank: rn,
    runner_number: rn,
    name: `Horse ${rn}`,
    barrier: rn,
    weight_carried: 57,
    apprentice_claim_kg: 0,
    jockey: 'J. Kah',
    trainer: 'C. Waller',
    last_twenty_starts: '1234',
    speedmap_label: 'Midfield',
    settling_lengths: 5,
    opening_win: 4.5,
    live_win: 4.0,
    rated_price: 4.0,
    composite_score: 60 - rn,
    is_value_overlay: false,
    edge_pct: 0,
    probabilities: { win: 0.2, top2: 0.4, top3: 0.55, top4: 0.7, top10: 1.0 },
    market_fluc: { direction: 'Steady', fluc_pct: 0, opening_win: 4.5, live_win: 4.0 },
    audit_23pt: [],
    ...overrides,
  } as ScoredRunner;
}

describe('Cycle 24 surgical audit fixes', () => {
  it('buildDayRecap counts staked win_selection (4/24) instead of topFour[0] and Mornington chip reads Even pace', () => {
    const runners = [
      makeRunner(1, { probabilities: { win: 0.42, top2: 0.65, top3: 0.8, top4: 0.9, top10: 1 }, live_win: 2.0 }),
      makeRunner(2, { probabilities: { win: 0.25, top2: 0.5, top3: 0.7, top4: 0.82, top10: 1 }, live_win: 4.0 }),
      makeRunner(5, { probabilities: { win: 0.14, top2: 0.3, top3: 0.45, top4: 0.6, top10: 1 }, live_win: 8.5 }),
    ];
    const race = {
      race_id: '2027-01-01_mng_r1',
      date: '2027-01-01',
      meeting_slug: 'mornington',
      meeting_name: 'Mornington',
      state: 'VIC',
      tier: 'Provincial',
      race_number: 1,
      name: 'Maiden',
      status: 'Settled',
      advertised_start: '2027-01-01T02:00:00Z',
      distance: 1200,
      distance_band: 'Sprint',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'Out 4m Entire',
      scored_runners: runners,
      win_selection: {
        runner_number: 5,
        name: 'Horse 5',
        barrier: 5,
        jockey: 'J. Kah',
        trainer: 'C. Waller',
        composite_score: 55,
        win_prob_pct: 14,
        rated_price: 7.14,
        opening_price: 8.5,
        live_price: 8.5,
        is_value_overlay: true,
        edge_pct: 19,
        market_fluc: { direction: 'Steady', fluc_pct: 0, opening_win: 8.5, live_win: 8.5 },
        ai_note: '',
        unit_stake: 10,
        skipped: false,
      },
      results: [
        { position: 1, runner_number: 1, name: 'Horse 1' },
        { position: 2, runner_number: 2, name: 'Horse 2' },
        { position: 3, runner_number: 5, name: 'Horse 5' },
      ],
      settled: true,
    } as unknown as RaceDoc;

    const recap = buildDayRecap([race]);
    // #1 won, but win_selection was #5 (3rd) -> 0/1 wins, 1/1 places!
    expect(recap.topPickTotal).toBe(1);
    expect(recap.topPickWins).toBe(0);
    expect(recap.topPickPlaces).toBe(1);

    const meeting = {
      meeting_slug: 'mornington',
      date: '2027-01-01',
      name: 'Mornington',
      display_name: 'Mornington',
      state: 'VIC',
      tier: 'Provincial',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'True',
      quaddie_races: [],
      meeting_bias: {
        sample_size: 8,
        pace_bias: 'Neutral',
        draw_bias: 'Neutral',
        summary: 'From 8 race(s): Pace=Neutral (4 on-pace / 3 closers), Rail/Draw=Neutral.',
      },
      race_count: 1,
    } as unknown as MeetingDoc;
    const snaps = buildMeetingSnapshots([meeting], [race]);
    // Prefers latest race rail_position over stale meeting rail_position, and drops "so far" on complete card
    expect(snaps[0].railPosition).toContain('Out 4m');
    expect(snaps[0].biasSummary).not.toContain('so far');

    const briefing = buildDailyBriefing({
      totalMeetings: 1,
      resultedCount: 1,
      totalRaces: 1,
      abandonedCount: 0,
      upcomingCount: 0,
      totalStandout: 0,
      firmers: [],
      meetingSnapshots: snaps,
    });
    expect(briefing.meetingStatuses[0].statusLabel).toBe('Even pace');
  });

  it('computeRaceNoVigEdges computes honest True EV alongside vs No-Vig (Chilli Crab -1.8% EV case)', () => {
    // 125% overround book: runner #5 at $3.90 with pModel = 0.2518 -> +24% vs no-vig, -1.8% True EV
    const runners = [
      makeRunner(1, { live_win: 2.0, probabilities: { win: 0.4, top2: 0.6, top3: 0.75, top4: 0.85, top10: 1 } }),
      makeRunner(5, { live_win: 3.9, probabilities: { win: 0.2518, top2: 0.45, top3: 0.6, top4: 0.72, top10: 1 } }),
      makeRunner(3, { live_win: 3.0, probabilities: { win: 0.22, top2: 0.4, top3: 0.55, top4: 0.68, top10: 1 } }),
      makeRunner(4, { live_win: 6.25, probabilities: { win: 0.1282, top2: 0.25, top3: 0.35, top4: 0.48, top10: 1 } }),
    ];
    const edges = computeRaceNoVigEdges(runners);
    const r5 = edges.get(5)!;
    expect(r5.edgePct).toBeGreaterThan(20);
    expect(r5.trueEvPct).toBeCloseTo(-1.8, 1);
    expect(r5.isPositiveEv).toBe(false);
  });

  it('Expected Settling Position aligns Midfield to 0.50 on 5-col grid and gates roughie lead on odds >= $15', () => {
    const sm = cleanSpeedmapData('Midfield', null);
    expect(sm.normT).toBe(0.5);

    const runner = makeRunner(1, { speedmap_label: 'Midfield', settling_lengths: 5 });
    const race = {
      race_id: '2027-01-01_mb_r8',
      date: '2027-01-01',
      meeting_slug: 'murray-bridge',
      meeting_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Provincial',
      race_number: 8,
      name: 'BM68',
      status: 'Open',
      advertised_start: '2027-01-01T06:00:00Z',
      distance: 1400,
      distance_band: 'Middle',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'True',
      scored_runners: [
        makeRunner(1, { live_win: 2.5, probabilities: { win: 0.35, top2: 0.5, top3: 0.65, top4: 0.78, top10: 1 } }),
        makeRunner(2, { live_win: 4.0, probabilities: { win: 0.25, top2: 0.4, top3: 0.55, top4: 0.7, top10: 1 } }),
        makeRunner(3, { live_win: 5.5, probabilities: { win: 0.18, top2: 0.32, top3: 0.45, top4: 0.6, top10: 1 } }),
        makeRunner(6, { name: 'Veestar', live_win: 5.0, probabilities: { win: 0.14, top2: 0.28, top3: 0.4, top4: 0.55, top10: 1 } }),
      ],
    } as RaceDoc;
    const meeting = {
      meeting_slug: 'murray-bridge',
      date: '2027-01-01',
      name: 'Murray Bridge',
      display_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Provincial',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'True',
      quaddie_races: [],
      race_count: 8,
    } as unknown as MeetingDoc;

    const formHtml = renderToStaticMarkup(
      <FullFormCard runner={runner} race={race} trackCondition="Good4" onOpenBreakdown={() => {}} />
    );
    expect(formHtml).toContain('data-testid="speedmap-label-grid"');
    expect(formHtml).toContain('grid-cols-5');

    // For all race numbers 1..12, a $5.00 4th selection must NEVER get "sneaky roughie" or "outsider" copy
    for (let rn = 1; rn <= 12; rn++) {
      const prev = buildUnifiedRacePreview({ ...race, race_number: rn }, meeting, race.scored_runners);
      expect(prev.toLowerCase()).not.toContain('roughie');
      expect(prev.toLowerCase()).not.toContain('outsider');
    }
  });

  it('DesktopRaceView pins Value Top Pick outside Top 4 and renders prominent exotics below Top 4 with settled math', () => {
    const runners = [
      makeRunner(1, { live_win: 2.2, probabilities: { win: 0.34, top2: 0.55, top3: 0.7, top4: 0.82, top10: 1 } }),
      makeRunner(2, { live_win: 3.5, probabilities: { win: 0.24, top2: 0.45, top3: 0.6, top4: 0.74, top10: 1 } }),
      makeRunner(3, { live_win: 5.0, probabilities: { win: 0.16, top2: 0.34, top3: 0.48, top4: 0.62, top10: 1 } }),
      makeRunner(4, { live_win: 6.0, probabilities: { win: 0.12, top2: 0.26, top3: 0.4, top4: 0.54, top10: 1 } }),
      makeRunner(12, { name: 'Value Outside', live_win: 9.5, rated_price: 8.5, probabilities: { win: 0.11, top2: 0.22, top3: 0.35, top4: 0.48, top10: 1 } }),
    ];
    const race = {
      race_id: '2027-01-01_mb_r2',
      date: '2027-01-01',
      meeting_slug: 'murray-bridge',
      meeting_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Provincial',
      race_number: 2,
      name: 'Maiden',
      status: 'Settled',
      advertised_start: '2027-01-01T02:00:00Z',
      distance: 1200,
      distance_band: 'Sprint',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'True',
      scored_runners: runners,
      scratched_runners: [{ runner_number: 15, name: 'Scr One', barrier: 15, jockey: '', trainer: '', deduction_win_cents: 0, deduction_place_cents: 0, deduction_status: 'none' }],
      win_selection: {
        runner_number: 12,
        name: 'Value Outside',
        barrier: 12,
        jockey: 'J. Kah',
        trainer: 'C. Waller',
        composite_score: 58,
        win_prob_pct: 11,
        rated_price: 8.5,
        opening_price: 10,
        live_price: 9.5,
        is_value_overlay: true,
        edge_pct: 4.5,
        market_fluc: { direction: 'Steady', fluc_pct: 0 },
        ai_note: '',
        unit_stake: 10,
        skipped: false,
      },
      exotics: {
        trifecta: {
          type: 'Trifecta',
          legs: [[12, 1], [12, 1, 2, 3], [12, 1, 2, 3, 4]],
          combinations: 18,
          flexi_pct: 55.6,
          unit_stake: 10,
          display: '12,1 / 12,1,2,3 / 12,1,2,3,4',
          skipped: false,
        },
      },
      settlement: {
        settlement_id: '2027-01-01_mb_r2',
        kind: 'race',
        date: '2027-01-01',
        meeting_slug: 'murray-bridge',
        meeting_name: 'Murray Bridge',
        race_number: 2,
        top4_order: [1, 2, 3, 4],
        trifecta: {
          type: 'Trifecta',
          display: '12,1 / 12,1,2,3 / 12,1,2,3,4',
          combinations: 18,
          flexi_pct: 55.6,
          stake: 10,
          won: false,
          return: 0,
          profit: -10,
          skipped: false,
        },
      },
      settled: true,
      results: [
        { position: 1, runner_number: 1, name: 'Horse 1' },
        { position: 2, runner_number: 2, name: 'Horse 2' },
        { position: 3, runner_number: 3, name: 'Horse 3' },
        { position: 4, runner_number: 4, name: 'Horse 4' },
      ],
    } as unknown as RaceDoc;
    const meeting = {
      meeting_slug: 'murray-bridge',
      date: '2027-01-01',
      name: 'Murray Bridge',
      display_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Provincial',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'True',
      quaddie_races: [],
      race_count: 8,
    } as unknown as MeetingDoc;

    const html = renderToStaticMarkup(
      <DesktopRaceView
        race={race}
        meeting={meeting}
        topFourRunners={runners.slice(0, 4)}
        noVigEdges={computeRaceNoVigEdges(runners)}
        onSelectRunner={() => {}}
        expandedRunnerNums={new Set()}
        onToggleRunnerForm={() => {}}
        onToggleExpandAll={() => {}}
      />
    );
    expect(html).toContain('5 active · 1 SCR');
    expect(html).toContain('data-testid="pinned-value-top-pick"');
    expect(html).toContain('Value Top Pick (#12)');
    expect(html).toContain('data-testid="prominent-exotic-math-trifecta"');
    expect(html).toContain('Stake $10.00 · 18 combos · 55.6% flexi · Return $0.00');
    // Prominent exotics block sits AFTER unified-race-preview
    expect(html.indexOf('data-testid="prominent-exotics-block"')).toBeGreaterThan(
      html.indexOf('data-testid="unified-race-preview"')
    );
  });

  it('Results short track codes, exotic chip status colors, and Model zeroed-factor alert exclusion', () => {
    expect(formatShortTrackCode('Canterbury Park')).toBe('CAN');
    expect(formatShortTrackCode('Mornington')).toBe('MNG');
    expect(formatShortTrackCode('Murray Bridge')).toBe('MB');

    const settlements: SettlementDoc[] = [
      {
        settlement_id: '2027-01-01_can_r8',
        kind: 'race',
        model_version: 'v2.0',
        date: '2027-01-01',
        meeting_slug: 'canterbury',
        meeting_name: 'Canterbury',
        state: 'NSW',
        race_number: 8,
        track_condition: 'Good4',
        track_condition_band: 'Good',
        distance_band: 'Sprint',
        top4_order: [1, 2, 3, 4],
        win_all: {
          category: 'win_all',
          runner_number: 1,
          runner_name: 'Winner',
          stake: 10,
          won: true,
          settled_odds: 4.0,
          tote_sp: 4.0,
          return: 40,
          profit: 30,
          is_value_overlay: true,
          live_price: 4.0,
          rated_price: 3.5,
        },
        trifecta: {
          type: 'Trifecta',
          display: '1,2 / 1,2,3,4 / 1,2,3,4,5',
          combinations: 18,
          flexi_pct: 55.6,
          stake: 10,
          won: false,
          return: 0,
          profit: -10,
          skipped: false,
        },
        first4: {
          type: 'First 4',
          display: '1,2 / 1,2,3,4 / 1,2,3,4 / 1,2,3,4,5',
          combinations: 24,
          flexi_pct: 41.7,
          stake: 0,
          won: false,
          return: 0,
          profit: 0,
          skipped: true,
          skip_reason: 'Low div',
        },
        shadow_v1_0: {
          win_all: {
            category: 'win_all',
            runner_number: 2,
            runner_name: 'SkippedOld',
            stake: 0,
            won: false,
            settled_odds: 0,
            return: 0,
            profit: 0,
            skipped: true,
          },
        },
        top_runner_factor_scores: {
          jockey_course_record: 5.0, // weight = 0 (zeroed in v2.0)
          turf_press_intel: 6.3, // pop >= 2 with stdDev 0.00 -> flagged Constant
          market_fluc: 7.2,
        },
        top_runner_factor_populated: {
          jockey_course_record: false,
          turf_press_intel: true,
          market_fluc: true,
        },
      } as unknown as SettlementDoc,
      {
        settlement_id: '2027-01-01_mb_r1',
        kind: 'race',
        model_version: 'v2.0',
        date: '2027-01-01',
        meeting_slug: 'murray-bridge',
        meeting_name: 'Murray Bridge',
        state: 'SA',
        race_number: 1,
        track_condition: 'Good4',
        track_condition_band: 'Good',
        distance_band: 'Sprint',
        top4_order: [3, 4, 5, 6],
        win_all: {
          category: 'win_all',
          runner_number: 3,
          runner_name: 'SecondRace',
          stake: 10,
          won: false,
          settled_odds: 5.0,
          tote_sp: 5.0,
          return: 0,
          profit: -10,
          is_value_overlay: true,
          live_price: 5.0,
          rated_price: 4.5,
        },
        shadow_v1_0: {
          win_all: {
            category: 'win_all',
            runner_number: 3,
            runner_name: 'SecondRace',
            stake: 10,
            won: false,
            settled_odds: 5.0,
            return: 0,
            profit: -10,
          },
        },
        top_runner_factor_scores: {
          jockey_course_record: 5.0,
          turf_press_intel: 6.3,
          market_fluc: 4.4,
        },
        top_runner_factor_populated: {
          jockey_course_record: false,
          turf_press_intel: true,
          market_fluc: true,
        },
      } as unknown as SettlementDoc,
    ];

    const eq = buildEquityCurveSeries(settlements, {}, false);
    expect(eq.points[0].shortLabel).toBe('CAN R8');
    expect(eq.points[1].shortLabel).toBe('MB R1');

    const rows = buildSettledTicketRows(settlements, new Map(), {});
    expect(rows[0].prominentExoticChips.find((c) => c.key === 'trifecta')?.won).toBe(false);
    expect(rows[0].prominentExoticChips.find((c) => c.key === 'first4')?.skipped).toBe(true);

    // Model diagnostics: skipped-shadow count, zeroed factor exclusion, stdDev < 0.05 at pop >= 2, archived BSP copy
    const shadow = computeShadowHeadToHead(settlements);
    expect(shadow.pairedCount).toBe(1);
    expect(shadow.totalStakedCurrentCount).toBe(2);
    expect(shadow.skippedByLegacyCount).toBe(1);
    expect(shadow.dualCurve[0].shortLabel).toBe('MB R1');

    const fh = computeFactorHealth(settlements, []);
    const zeroed = fh.factors.find((f) => f.key === 'jockey_course_record')!;
    const turfPress = fh.factors.find((f) => f.key === 'turf_press_intel')!;
    expect(zeroed.isZeroed).toBe(true);
    expect(zeroed.weight).toBe(0);
    expect(turfPress.isZeroed).toBe(false);
    expect(turfPress.isConstant).toBe(true);

    const hygiene = computeDataHygiene(settlements, []);
    const bspMetric = hygiene.metrics.find((m) => m.key === 'betfair_bsp')!;
    expect(bspMetric.label).toContain('archived');
    expect(bspMetric.note).toContain('Unavailable from cloud CI (archived');

    const modelHtml = renderToStaticMarkup(
      <DesktopModelView
        coreOnly={true}
        onToggleCoreOnly={() => {}}
        historyScope="v2.0_live"
        onHistoryScopeChange={() => {}}
        calibrationMode="top_picks"
        onCalibrationModeChange={() => {}}
        calibration={{ mode: 'top_picks', sampleCount: 2, totalWins: 1, ecePct: 5, logLoss: 0.5, brier: 0.2, bins: [] }}
        shadow={shadow}
        factorHealth={fh}
        hygiene={hygiene}
        loadingSettlements={false}
        loadingAuditRaces={false}
        auditRacesLoaded={false}
        isDark={false}
      />
    );
    expect(modelHtml).toContain('1 paired of 2 settled — 1 skipped by old version');
    expect(modelHtml).toContain('Unavailable from cloud CI (archived)');
    expect(modelHtml).not.toContain('local AU relay');
    // Only 1 feed alert (Turf Press), NOT 2 (zeroed jockey_course_record excluded!)
    expect(modelHtml).toContain('1 feed alert');

    // Verify Results component renders colored lost/skipped chips cleanly
    const resHtml = renderToStaticMarkup(
      <DesktopResultsView
        historyScope="v2.0_live"
        onHistoryScopeChange={() => {}}
        coreOnly={true}
        onToggleCoreOnly={() => {}}
        timeframe="all"
        onTimeframeChange={() => {}}
        timeframeCounts={{ today: 2, '7d': 2, '30d': 2, all: 2 }}
        showLegacyOverlay={false}
        onToggleLegacyOverlay={() => {}}
        showTrackedExotics={false}
        onToggleTrackedExotics={() => {}}
        passiveExotics={[]}
        exoticsEquitySeries={null}
        summary={{
          resultedRaces: 2,
          stakedBets: 2,
          wins: 1,
          losses: 1,
          skippedCount: 0,
          voidCount: 0,
          totalStaked: 20,
          totalReturn: 40,
          netProfit: 20,
          potPct: 100,
          strikeRatePct: 50,
          avgWinOdds: 4,
          biggestWin: { netProfit: 30, odds: 4, label: 'Canterbury R8' },
          longestLosingRun: 1,
          bspSampleCount: 0,
          bspNetProfit: null,
          bspPotPct: null,
        }}
        equitySeries={eq}
        breakdowns={{ state: [], odds: [], condition: [], distance: [] }}
        dailyEntries={[]}
        ticketRows={rows}
        totalRaceCountInScope={2}
        outcomeFilter="all"
        onOutcomeFilterChange={() => {}}
        sliceFilter={{ state: [], oddsBand: [], conditionBand: [], distanceBand: [], date: null }}
        onToggleSlice={() => {}}
        onClearAllFilters={() => {}}
        searchQuery=""
        onSearchQueryChange={() => {}}
        overrides={{}}
        onUpdateOverride={() => {}}
        onResetOverrides={() => {}}
        isDark={false}
      />
    );
    expect(resHtml).toContain('data-exotic-status="lost"');
    expect(resHtml).toContain('data-exotic-status="skipped"');
  });
});
