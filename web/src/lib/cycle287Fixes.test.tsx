import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MobileRaceView } from '../components/MobileRaceView';
import { RecentStartsList } from '../components/RecentStartsList';
import type { MeetingDoc, RaceDoc, ScoredRunner } from './types';

function makeRunner(overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    runner_number: 2,
    name: 'Danseur Noble',
    barrier: 4,
    jockey: 'S. Metcalfe',
    trainer: 'T. Trainer',
    weight_carried: 54.5,
    apprentice_claim_kg: 0,
    age: 4,
    sex: 'G',
    colour: 'Bay',
    opening_win: 151.0,
    live_win: 61.0,
    rated_price: 45.06,
    composite_score: 52.3,
    probabilities: { win: 0.0222, top2: 0.05, top3: 0.09, top4: 0.14, top10: 0.5 },
    last_twenty_starts: '7856',
    career_starts: 4,
    is_debutant: false,
    is_scratched: false,
    audit_23pt: [],
    locked_audit_23pt: [],
    ...overrides,
  } as ScoredRunner;
}

const sampleMeeting = {
  meeting_id: '2027-01-02_murray_bridge',
  date: '2027-01-02',
  meeting_slug: 'murray_bridge',
  meeting_name: 'Murray Bridge',
  display_name: 'Murray Bridge',
  state: 'SA',
  tier: 'Metro',
  track_condition: 'Good 4',
  rail_position: 'True',
  quaddie_races: [5, 6, 7, 8],
  weather: { temp_c: 23, wind_kph: 14 },
  meeting_bias: { sample_size: 0, summary: '', pace_bias: 'Neutral', barrier_bias: 'Neutral' },
  race_count: 8,
} as unknown as MeetingDoc;

describe('Cycle 28.7 mobile spacing & unclipped SP fixes', () => {
  it('1. Keeps MobileRaceView SP and +68.8% vs fair separated inside a shared justify-between gap-2 subline row', () => {
    const danseur = makeRunner();
    const race = {
      race_id: '2027-01-02_murray_bridge_r1',
      date: '2027-01-02',
      meeting_slug: 'murray_bridge',
      meeting_name: 'Murray Bridge',
      state: 'SA',
      tier: 'Metro',
      race_number: 1,
      name: '3YO+ Maiden',
      status: 'closed',
      settled: true,
      advertised_start: '2027-01-02T02:00:00Z',
      distance: 1200,
      distance_band: 'Sprint',
      track_condition: 'Good 4',
      track_condition_band: 'Good',
      rail_position: 'True',
      weather: { temp_c: 23, wind_kph: 14 },
      meeting_bias: { sample_size: 0, summary: '', pace_bias: 'Neutral', barrier_bias: 'Neutral' },
      scored_runners: [danseur],
      final_sp_by_runner: { '2': 67.0 },
      results: [{ position: 4, runner_number: 2, name: 'Danseur Noble', barrier: 4 }],
      win_selection: null,
      top_10: [],
      exotics: { exacta: null, trifecta: null, first4: null },
    } as unknown as RaceDoc;

    const noVigEdges = new Map([
      [
        2,
        {
          runnerNumber: 2,
          pNoVig: 0.0131,
          pModel: 0.0222,
          fairOdds: 76.06,
          edgePct: 68.8,
          probDiffPp: 0.91,
          overroundPct: 124.7,
          isModelLean: true,
          trueEvPct: 35.4,
          isPositiveEv: true,
        },
      ],
    ]);

    const html = renderToStaticMarkup(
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
        topFourRunners: [danseur],
        noVigEdges,
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
        initialResultedTab: 'card',
      } as never)
    );

    expect(html).toMatch(/data-testid="mobile-price-subline"[^>]*justify-between gap-2/);
    expect(html).toContain('data-testid="mobile-sp-label"');
    expect(html).toContain('SP $67');
    expect(html).toContain('data-testid="mobile-vs-fair-label"');
    expect(html).toContain('+68.8% vs fair');
  });

  it('2. Keeps Mobile Recent Starts Line 2 prefix & SP shrink-0 (omitting .00) while only abbreviating/truncating jockey', () => {
    const runner = makeRunner({
      recent_history: [
        {
          type: 'race',
          date: '2026-12-18',
          track: 'MUBR',
          distance_m: 1200,
          track_condition: 'G4',
          age_restriction: '3YO+',
          class_code: 'MDN-SW',
          finish_pos: 6,
          field_size: 12,
          margin_l: 4.1,
          barrier: 11,
          weight_kg: 54.5,
          jockey: 'Stacey Metcalfe',
          starting_price: 26.0,
        },
        {
          type: 'race',
          date: '2026-12-04',
          track: 'SBYN',
          distance_m: 1200,
          track_condition: 'S5',
          class_code: 'MDN-SW',
          finish_pos: 5,
          field_size: 10,
          margin_l: 2.3,
          barrier: 3,
          weight_kg: 55.0,
          jockey: 'Brooke King',
          starting_price: 4.5,
        },
      ],
    });

    const fullFormHtml = renderToStaticMarkup(
      createElement(RecentStartsList, {
        runner,
        raceDateIso: '2027-01-02',
        singleLineDesktop: true,
        expandableDetails: true,
      })
    );

    // Prefix and SP are both shrink-0; only jockey has min-w-0 truncate
    expect(fullFormHtml).toMatch(/data-testid="recent-start-mobile-prefix"[^>]*shrink-0/);
    expect(fullFormHtml).toMatch(/data-testid="recent-start-mobile-jockey"[^>]*min-w-0 truncate/);
    expect(fullFormHtml).toMatch(/data-testid="recent-start-mobile-sp"[^>]*shrink-0/);
    // Abbreviated mobile jockey + whole-dollar SP $26 & fractional SP $4.50
    expect(fullFormHtml).toContain('S. Metcalfe');
    expect(fullFormHtml).toContain('SP $26');
    expect(fullFormHtml).toContain('SP $4.50');
    // Desktop 1-line row preserved untouched (full Stacey Metcalfe & $26.00)
    expect(fullFormHtml).toContain('data-testid="recent-start-desktop-line"');
    expect(fullFormHtml).toContain('Stacey Metcalfe · SP $26.00');

    // RunnerAuditDrawer (singleLineDesktop=false) remains untouched
    const drawerHtml = renderToStaticMarkup(
      createElement(RecentStartsList, {
        runner,
        raceDateIso: '2027-01-02',
        singleLineDesktop: false,
      })
    );
    expect(drawerHtml).not.toContain('data-testid="recent-start-mobile-sp"');
    expect(drawerHtml).toContain('Stacey Metcalfe · SP $26.00');
  });
});
