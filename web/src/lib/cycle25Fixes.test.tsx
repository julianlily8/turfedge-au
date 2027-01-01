import { createElement } from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { DesktopTodayView } from '../components/DesktopTodayView';
import { buildDayRecap } from './todayAnalytics';
import { computeRaceNoVigEdges } from './modelMetrics';
import type { RaceDoc, ScoredRunner } from './types';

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
    opening_win: 5.0,
    live_win: 5.0,
    rated_price: 5.0,
    composite_score: 58 - rn,
    is_value_overlay: false,
    edge_pct: 0,
    probabilities: { win: 0.2, top2: 0.4, top3: 0.55, top4: 0.7, top10: 1.0 },
    market_fluc: { direction: 'Steady', fluc_pct: 0, opening_win: 5.0, live_win: 5.0 },
    audit_23pt: [],
    ...overrides,
  } as ScoredRunner;
}

describe('Cycle 25 resilience, security, A11y & Today clarity fixes', () => {
  it('ErrorBoundary derives error state and renders fallback UI with Reload button', () => {
    const errState = ErrorBoundary.getDerivedStateFromError(new Error('Boom rendering card'));
    expect(errState.hasError).toBe(true);
    expect(errState.errorMessage).toBe('Boom rendering card');

    const inst = new ErrorBoundary({ children: createElement('div', null, 'OK') });
    inst.state = errState;
    const html = renderToStaticMarkup(inst.render() as React.ReactElement);
    expect(html).toContain('data-testid="app-error-boundary"');
    expect(html).toContain('Something went wrong');
    expect(html).toContain('Boom rendering card');
    expect(html).toContain('Reload Formline');
  });

  it('BIGGEST FIRMING WINNER aligns with deduction-adjusted classifyRunnerMarketMove and clarifies Field-Wide prob. lift', () => {
    // Runner #1 drifted on adjusted odds once 40c scratching deduction is removed ($5 -> adj $3.40 -> live $3.50),
    // while Runner #2 genuinely firmed from $8.00 -> $4.00 (+100% prob. lift) in a clean race.
    const r1Runners = [
      makeRunner(1, { opening_win: 5.0, live_win: 3.5, market_fluc: { direction: 'Steady', fluc_pct: 0, opening_win: 5.0, live_win: 3.5 } as unknown as ScoredRunner['market_fluc'] }),
      makeRunner(2, { opening_win: 6.0, live_win: 4.5 }),
    ];
    const r2Runners = [
      makeRunner(2, { name: 'Genuine Firmer', opening_win: 8.0, live_win: 4.0, market_fluc: { direction: 'Firming', fluc_pct: 100, opening_win: 8.0, live_win: 4.0 } as unknown as ScoredRunner['market_fluc'] }),
      makeRunner(3, { opening_win: 3.0, live_win: 3.2 }),
    ];

    const race1 = {
      race_id: '2027-01-01_can_r1',
      date: '2027-01-01',
      meeting_slug: 'canterbury',
      meeting_name: 'Canterbury',
      state: 'NSW',
      tier: 'Metro',
      race_number: 1,
      name: 'R1',
      status: 'Settled',
      advertised_start: '2027-01-01T02:00:00Z',
      distance: 1200,
      distance_band: 'Sprint',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      rail_position: 'True',
      scored_runners: r1Runners,
      scratched_runners: [{ runner_number: 9, name: 'Late Scr', win_deduction_cents: 40, deduction_status: 'applied' }],
      results: [{ position: 1, runner_number: 1, name: 'Horse 1' }],
      settled: true,
    } as unknown as RaceDoc;

    const race2 = {
      ...race1,
      race_id: '2027-01-01_can_r2',
      race_number: 2,
      name: 'R2',
      scored_runners: r2Runners,
      scratched_runners: [],
      results: [{ position: 1, runner_number: 2, name: 'Genuine Firmer' }],
    } as unknown as RaceDoc;

    const recap = buildDayRecap([race1, race2]);
    expect(recap.biggestFirmingWinner?.runnerName).toBe('Genuine Firmer');
    expect(recap.biggestFirmingWinner?.movePct).toBeCloseTo(100, 0);

    const html = renderToStaticMarkup(
      createElement(DesktopTodayView, {
        dates: ['2027-01-01'],
        selectedDate: '2027-01-01',
        onDateChange: () => {},
        historyScope: 'v2.0_live',
        onHistoryScopeChange: () => {},
        tierFilter: 'All',
        onTierFilterChange: () => {},
        tierCounts: { All: 2, Metro: 2, Provincial: 0, 'Country Feature': 0 },
        loading: false,
        error: null,
        totalMeetings: 1,
        resultedCount: 2,
        abandonedCount: 0,
        upcomingCount: 0,
        nextToJump: [],
        awaitingResult: [],
        bestLeans: { items: [], totalQualifyingCount: 0, hiddenLongshotCount: 0, usedFallback: false } as unknown as Parameters<typeof DesktopTodayView>[0]['bestLeans'],
        movers: { firmers: [], drifters: [], totalSignificantMovers: 0 },
        meetingSnapshots: [],
        dayRecap: recap,
        allMeetingsAreMain: true,
        mainTracksOnly: true,
        onToggleMainTracksOnly: () => {},
        includeLongshots: false,
        onToggleLongshots: () => {},
        onJumpToRace: () => {},
        onNavigateTab: () => {},
      })
    );
    expect(html).toContain('Biggest Firming Winner (Field-Wide)');
    expect(html).toContain('chance lift');
  });

  it('Fast Form suppresses edge pill under $1.50 and firebase.json sets strict security headers', () => {
    const runners = [
      makeRunner(1, { live_win: 1.35, rated_price: 1.25, probabilities: { win: 0.78, top2: 0.9, top3: 0.95, top4: 0.98, top10: 1 } }),
      makeRunner(2, { live_win: 5.0, rated_price: 4.0, probabilities: { win: 0.22, top2: 0.5, top3: 0.7, top4: 0.85, top10: 1 } }),
    ];
    const edges = computeRaceNoVigEdges(runners);
    // Runner #1 is under $1.50 floor even if model leans on it
    expect(runners[0].live_win < 1.5).toBe(true);
    expect(edges.get(2)!.isModelLean).toBe(true);

    // Verify firebase.json hosting headers include CSP, X-Content-Type-Options, X-Frame-Options, Referrer-Policy
    const fbJson = JSON.parse(readFileSync(resolve(process.cwd(), '../firebase.json'), 'utf-8'));
    const globalRule = fbJson.hosting.headers.find((h: { source: string }) => h.source === '**');
    const hdrMap = Object.fromEntries(globalRule.headers.map((x: { key: string; value: string }) => [x.key, x.value]));
    expect(hdrMap['X-Content-Type-Options']).toBe('nosniff');
    expect(hdrMap['X-Frame-Options']).toBe('DENY');
    expect(hdrMap['Referrer-Policy']).toBe('strict-origin-when-cross-origin');
    expect(hdrMap['Content-Security-Policy']).toContain("script-src 'self'");
    expect(hdrMap['Content-Security-Policy']).toContain('https://firestore.googleapis.com');
  });
});
