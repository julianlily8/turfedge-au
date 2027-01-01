import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { DesktopRaceView } from '../components/DesktopRaceView';
import { MobileRaceView } from '../components/MobileRaceView';
import { computeRaceNoVigEdges } from './modelMetrics';
import { partitionAndSortRunners } from './raceViewHelpers';
import {
  buildUnifiedRacePreview,
  formatTopFourSelections,
  getTopFourRunners,
} from './topFour';
import type { MeetingDoc, RaceDoc, ScoredRunner } from './types';

function makeRunner(num: number, overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    rank: num,
    runner_number: num,
    name: `Horse ${num}`,
    barrier: num,
    jockey: 'J. Kah',
    trainer: 'C. Waller',
    apprentice_claim_kg: 0,
    weight_allocated: 57,
    weight_carried: 57,
    gear: '',
    sire: '',
    dam: '',
    last_twenty_starts: '213',
    opening_win: 5.0,
    live_win: 5.0,
    rated_price: 5.0,
    is_value_overlay: false,
    edge_pct: 0,
    speedmap_label: 'On-Pace',
    composite_score: 55,
    market_fluc: {
      opening_win: 5.0,
      live_win: 5.0,
      opening_implied_prob: 20,
      live_implied_prob: 20,
      implied_prob_delta_pct: 0,
      fluc_pct: 0,
      direction: 'Steady',
    },
    probabilities: { win: 0.15, top2: 0.35, top3: 0.5, top4: 0.65, top10: 1 },
    audit_23pt: [],
    ...overrides,
  };
}

const MEETING: MeetingDoc = {
  meeting_slug: 'murray-bridge',
  date: '2027-01-01',
  name: 'Murray Bridge',
  display_name: 'Murray Bridge',
  state: 'SA',
  tier: 'Provincial',
  track_condition: 'Good 4',
  track_condition_band: 'Good',
  rail_position: 'True',
  quaddie_races: [5, 6, 7, 8],
  race_count: 8,
} as unknown as MeetingDoc;

function makeRace(
  runners: ScoredRunner[],
  winNum: number,
  overrides: Partial<RaceDoc> = {}
): RaceDoc {
  const wsRunner = runners.find((r) => r.runner_number === winNum) || runners[0];
  return {
    race_id: '2027-01-01_murray-bridge_r1',
    date: '2027-01-01',
    meeting_slug: 'murray-bridge',
    meeting_name: 'Murray Bridge',
    state: 'SA',
    tier: 'Provincial',
    race_number: 1,
    name: 'Maiden Plate',
    status: 'Open',
    advertised_start: '2027-01-01T02:00:00Z',
    distance: 1200,
    distance_band: 'Sprint',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    rail_position: 'True',
    model_version: 'v2.0',
    pricing_mode: 'convex_log_pool',
    scored_runners: runners,
    win_selection: {
      runner_number: wsRunner.runner_number,
      name: wsRunner.name,
      barrier: wsRunner.barrier,
      jockey: wsRunner.jockey,
      trainer: wsRunner.trainer,
      composite_score: wsRunner.composite_score,
      win_prob_pct: wsRunner.probabilities.win * 100,
      rated_price: wsRunner.rated_price,
      opening_price: wsRunner.opening_win,
      live_price: wsRunner.live_win,
      is_value_overlay: true,
      edge_pct: 5.0,
      market_fluc: wsRunner.market_fluc,
      ai_note: '',
      unit_stake: 10,
      skipped: false,
    },
    ...overrides,
  } as unknown as RaceDoc;
}

describe('Cycle 26.5 v2.0 Top Pick alignment & runner table UX', () => {
  it('places v2.0 win_selection in slot #1 (MB R1/R2/R8) while leaving archived v1.2 unchanged', () => {
    // MB R1: p_model 6-11-7-4-1, Top Pick #1 By Hand -> 1-6-11-7
    const mbR1Runners = [
      makeRunner(6, { name: 'Fav Six', probabilities: { win: 0.30, top2: 0.5, top3: 0.7, top4: 0.8, top10: 1 }, rated_price: 3.33 }),
      makeRunner(11, { name: 'Eleven', probabilities: { win: 0.20, top2: 0.4, top3: 0.6, top4: 0.7, top10: 1 }, rated_price: 5.0 }),
      makeRunner(7, { name: 'Seven', probabilities: { win: 0.14, top2: 0.3, top3: 0.45, top4: 0.6, top10: 1 }, rated_price: 7.14 }),
      makeRunner(4, { name: 'Four', probabilities: { win: 0.11, top2: 0.25, top3: 0.4, top4: 0.55, top10: 1 }, rated_price: 9.09 }),
      makeRunner(1, { name: 'By Hand', probabilities: { win: 0.09, top2: 0.2, top3: 0.35, top4: 0.5, top10: 1 }, rated_price: 11.11 }),
    ];
    expect(formatTopFourSelections(getTopFourRunners(makeRace(mbR1Runners, 1)))).toBe('1-6-11-7');

    // MB R2: p_model 6-3-4-2-12, Top Pick #12 -> 12-6-3-4
    const mbR2Runners = [
      makeRunner(6, { probabilities: { win: 0.28, top2: 0.5, top3: 0.7, top4: 0.8, top10: 1 }, rated_price: 3.57 }),
      makeRunner(3, { probabilities: { win: 0.21, top2: 0.4, top3: 0.6, top4: 0.7, top10: 1 }, rated_price: 4.76 }),
      makeRunner(4, { probabilities: { win: 0.15, top2: 0.3, top3: 0.5, top4: 0.6, top10: 1 }, rated_price: 6.67 }),
      makeRunner(2, { probabilities: { win: 0.12, top2: 0.25, top3: 0.4, top4: 0.5, top10: 1 }, rated_price: 8.33 }),
      makeRunner(12, { probabilities: { win: 0.08, top2: 0.18, top3: 0.3, top4: 0.4, top10: 1 }, rated_price: 12.5 }),
    ];
    expect(formatTopFourSelections(getTopFourRunners(makeRace(mbR2Runners, 12)))).toBe('12-6-3-4');

    // MB R8: p_model 17-18-7-2-6, Top Pick #6 -> 6-17-18-7
    const mbR8Runners = [
      makeRunner(17, { probabilities: { win: 0.25, top2: 0.45, top3: 0.65, top4: 0.78, top10: 1 }, rated_price: 4.0 }),
      makeRunner(18, { probabilities: { win: 0.19, top2: 0.38, top3: 0.55, top4: 0.68, top10: 1 }, rated_price: 5.26 }),
      makeRunner(7, { probabilities: { win: 0.15, top2: 0.32, top3: 0.48, top4: 0.6, top10: 1 }, rated_price: 6.67 }),
      makeRunner(2, { probabilities: { win: 0.11, top2: 0.25, top3: 0.4, top4: 0.52, top10: 1 }, rated_price: 9.09 }),
      makeRunner(6, { probabilities: { win: 0.09, top2: 0.2, top3: 0.35, top4: 0.48, top10: 1 }, rated_price: 11.11 }),
    ];
    expect(formatTopFourSelections(getTopFourRunners(makeRace(mbR8Runners, 6)))).toBe('6-17-18-7');

    // Archived v1.2 race MUST remain pure p_model order (6-11-7-4)
    const v12Race = makeRace(mbR1Runners, 1, {
      date: '2026-12-31',
      model_version: 'v1.2',
      pricing_mode: 'benter_log_pool',
    });
    expect(formatTopFourSelections(getTopFourRunners(v12Race))).toBe('6-11-7-4');

    // Fallback preview for v2.0 MB R1 leads with #1 By Hand and never calls slot #1 a roughie
    const v20Race = makeRace(mbR1Runners, 1, {
      race_preview: '#6 Fav Six leads #11 Eleven, #7 Seven and #4 Four.', // stale pre-alignment preview -> rejected
    });
    const top4 = getTopFourRunners(v20Race);
    const preview = buildUnifiedRacePreview(v20Race, MEETING, top4);
    expect(preview).toContain('#1 By Hand');
    expect(preview.indexOf('#1 By Hand')).toBeLessThan(preview.indexOf('#6 Fav Six'));
    expect(preview.slice(0, preview.indexOf('#6 Fav Six')).toLowerCase()).not.toContain('sneaky roughie');
  });

  it('hides redundant Value Top Pick pin when win_selection is slot #1, defaults to No. sort, shows Rating pill & FAV +1.3% nv', () => {
    // Construct a 5-horse market where #6 is FAV ($2.40) with +1.3% no-vig edge (< 2.0% old threshold!)
    // Overround = 1/2.4 + 1/4.2 + 1/6.0 + 1/8.0 + 1/12.0 = 0.41667 + 0.23810 + 0.16667 + 0.125 + 0.08333 = 1.02976
    // pNoVig(#6) = 0.41667 / 1.02976 = 0.40462; pModel(#6) = 0.4100 -> edgePct = (0.4100/0.40462 - 1)*100 = +1.3%
    const runners = [
      makeRunner(6, { name: 'Fav Six', live_win: 2.4, rated_price: 2.44, composite_score: 64, probabilities: { win: 0.41, top2: 0.65, top3: 0.8, top4: 0.9, top10: 1 } }),
      makeRunner(11, { name: 'Runner Eleven', live_win: 4.2, rated_price: 4.5, composite_score: 58, probabilities: { win: 0.22, top2: 0.45, top3: 0.6, top4: 0.72, top10: 1 } }),
      makeRunner(7, { name: 'Runner Seven', live_win: 6.0, rated_price: 6.5, composite_score: 55, probabilities: { win: 0.15, top2: 0.34, top3: 0.48, top4: 0.62, top10: 1 } }),
      makeRunner(4, { name: 'Runner Four', live_win: 8.0, rated_price: 9.0, composite_score: 51, probabilities: { win: 0.11, top2: 0.26, top3: 0.4, top4: 0.52, top10: 1 } }),
      makeRunner(1, { name: 'By Hand', live_win: 12.0, rated_price: 9.09, composite_score: 67, probabilities: { win: 0.11, top2: 0.26, top3: 0.4, top4: 0.52, top10: 1 } }),
    ];
    const race = makeRace(runners, 1);
    const top4 = getTopFourRunners(race);
    const edges = computeRaceNoVigEdges(runners);

    // Confirm #6 FAV has +1.3% vs no-vig (between 0% and 2.0%)
    const favEdge = edges.get(6)!;
    expect(favEdge.edgePct).toBeCloseTo(1.3, 1);

    // Confirm composite ('Rating') sort puts #1 (67) ahead of #6 (64)
    expect(partitionAndSortRunners(runners, 'composite', edges).active.map((r) => r.runner_number)).toEqual([1, 6, 11, 7, 4]);

    const desktopHtml = renderToStaticMarkup(
      <DesktopRaceView
        race={race}
        meeting={MEETING}
        topFourRunners={top4}
        noVigEdges={edges}
        onSelectRunner={() => {}}
        expandedRunnerNums={new Set()}
        onToggleRunnerForm={() => {}}
        onToggleExpandAll={() => {}}
      />
    );

    // 1. Redundant pinned Value Top Pick strip is HIDDEN because #1 is already in slot #1
    expect(desktopHtml).not.toContain('data-testid="pinned-value-top-pick"');
    expect(desktopHtml).toContain('Selections: 1-6-11-7');

    // 2. Sort pill order is No. | Rating | Rated | Market | Edge
    const iNo = desktopHtml.indexOf('>No.</button>');
    const iRating = desktopHtml.indexOf('>Rating</button>');
    const iRated = desktopHtml.indexOf('>Rated</button>');
    const iMarket = desktopHtml.indexOf('>Market</button>');
    const iEdge = desktopHtml.indexOf('>Edge</button>');
    expect(iNo).toBeGreaterThan(-1);
    expect(iNo).toBeLessThan(iRating);
    expect(iRating).toBeLessThan(iRated);
    expect(iRated).toBeLessThan(iMarket);
    expect(iMarket).toBeLessThan(iEdge);

    // 3. Default sort is No. (saddlecloth order: 1, 4, 6, 7, 11)
    const r1Pos = desktopHtml.indexOf('data-testid="runner-row-1"');
    const r4Pos = desktopHtml.indexOf('data-testid="runner-row-4"');
    const r6Pos = desktopHtml.indexOf('data-testid="runner-row-6"');
    const r7Pos = desktopHtml.indexOf('data-testid="runner-row-7"');
    const r11Pos = desktopHtml.indexOf('data-testid="runner-row-11"');
    expect(r1Pos).toBeLessThan(r4Pos);
    expect(r4Pos).toBeLessThan(r6Pos);
    expect(r6Pos).toBeLessThan(r7Pos);
    expect(r7Pos).toBeLessThan(r11Pos);

    // 4. Collapsed rows display Rating XX pill
    expect(desktopHtml).toContain('data-testid="runner-rating-pill-1"');
    expect(desktopHtml).toContain('Rating 67');
    expect(desktopHtml).toContain('Rating 64');

    // 5. FAV (#6) displays +1.3% vs fair consistently
    expect(desktopHtml).toContain('+1.3% vs fair');

    // MobileRaceView parity checks
    const mobileHtml = renderToStaticMarkup(
      <MobileRaceView
        dates={['2027-01-01']}
        selectedDate="2027-01-01"
        onDateChange={() => {}}
        meetings={[MEETING]}
        activeMeeting={MEETING}
        onSelectMeeting={() => {}}
        meetingRaces={[race]}
        activeRace={race}
        onSelectRace={() => {}}
        topFourRunners={top4}
        noVigEdges={edges}
        onSelectRunner={() => {}}
        expandedRunnerNums={new Set()}
        onToggleRunnerForm={() => {}}
        onToggleExpandAll={() => {}}
      />
    );
    expect(mobileHtml).not.toContain('data-testid="pinned-value-top-pick"');
    expect(mobileHtml).toContain('Selections: 1-6-11-7');
    expect(mobileHtml).toContain('data-testid="runner-rating-pill-6"');
    expect(mobileHtml).toContain('+1.3% vs fair');
    const mNo = mobileHtml.indexOf('>No.</button>');
    const mRating = mobileHtml.indexOf('>Rating</button>');
    const mRated = mobileHtml.indexOf('>Rated</button>');
    expect(mNo).toBeGreaterThan(-1);
    expect(mNo).toBeLessThan(mRating);
    expect(mRating).toBeLessThan(mRated);
  });
});
