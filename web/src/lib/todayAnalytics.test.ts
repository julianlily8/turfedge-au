import { describe, it, expect } from 'vitest';
import {
  areAllMeetingsMainTracks,
  buildAwaitingResultList,
  buildBestLeansList,
  buildDailyBriefing,
  buildDayRecap,
  buildMarketMovers,
  buildMeetingSnapshots,
  buildNextToJumpList,
  formatCountdown,
} from './todayAnalytics';
import { buildDemoPreviewData } from './sampleData';
import type { RaceDoc } from './types';

describe('todayAnalytics', () => {
  it('orders Next to Jump chronologically, excludes past-jumped races into Awaiting Result, and excludes them from Standout Prices & Movers', () => {
    const demo = buildDemoPreviewData();
    const now = Date.now();
    const ntj = buildNextToJumpList(demo.races, now, 8);
    const awaiting = buildAwaitingResultList(demo.races, now);

    // Demo has 3 open upcoming (Randwick R6 +4m, Sandown R4 +14m, Eagle Farm R5 +36m) + 1 awaiting (Sandown R3 -5m)
    expect(ntj).toHaveLength(3);
    expect(ntj[0].meetingName).toBe('Royal Randwick');
    expect(ntj[0].raceNumber).toBe(6);
    expect(ntj[0].countdown.urgency).toBe('imminent');
    expect(ntj[1].meetingName).toBe('Sandown');
    expect(ntj[1].raceNumber).toBe(4);
    expect(ntj[1].countdown.urgency).toBe('soon');
    expect(ntj[2].meetingName).toBe('Eagle Farm');

    // Past-jumped Sandown R3 moves into Awaiting Result and is excluded from Next to Jump & Movers
    expect(awaiting).toHaveLength(1);
    expect(awaiting[0].meetingName).toBe('Sandown');
    expect(awaiting[0].raceNumber).toBe(3);

    const moversWithNow = buildMarketMovers(demo.races, { minMovePct: 10, nowMs: now });
    expect(
      [...moversWithNow.firmers, ...moversWithNow.drifters].some(
        (m) => m.runnerName === 'Just Jumped Fav'
      )
    ).toBe(false);

    // All 3 demo meetings are Core 5 (NSW, VIC, QLD) -> Main Tracks note should trigger
    expect(areAllMeetingsMainTracks(demo.meetings, demo.races)).toBe(true);
  });

  it('rejects pre-3B $251/$151 bogus is_value_overlay cap artifacts and hides $21+ longshots by default', () => {
    const demo = buildDemoPreviewData();

    const defaultLeans = buildBestLeansList(demo.races, {
      includeLongshots: false,
      mainTracksOnly: false,
    });
    // Pre-3B $251 roughie MUST never appear even with includeLongshots=true!
    expect(defaultLeans.items.some((i) => i.runnerName === 'Pre3B Cap Roughie')).toBe(false);
    // Genuine $26 longshot hidden by default, counted in hiddenLongshotCount
    expect(defaultLeans.items.some((i) => i.runnerName === 'Longshot Value')).toBe(false);
    expect(defaultLeans.hiddenLongshotCount).toBeGreaterThanOrEqual(1);

    const withLongshots = buildBestLeansList(demo.races, {
      includeLongshots: true,
      mainTracksOnly: false,
    });
    expect(withLongshots.items.some((i) => i.runnerName === 'Longshot Value')).toBe(true);
    expect(withLongshots.items.some((i) => i.runnerName === 'Pre3B Cap Roughie')).toBe(false);
    expect(withLongshots.totalVisibleCount).toBe(withLongshots.items.length);
    expect(withLongshots.totalVisibleCount).toBeGreaterThan(defaultLeans.totalVisibleCount);
  });

  it('computes Firmers and Drifters accurately while excluding scratched runners and <10% noise', () => {
    const demo = buildDemoPreviewData();
    const movers = buildMarketMovers(demo.races, { minMovePct: 10 });

    expect(movers.firmers.length).toBeGreaterThan(0);
    expect(movers.drifters.length).toBeGreaterThan(0);
    // Yarra Sovereign ($5.50 -> $3.60 = +52.8%) and Harbour Sovereign ($4.80 -> $3.40 = +41.2%)
    expect(movers.firmers[0].movePct).toBeGreaterThan(35);
    expect(movers.firmers.every((m) => m.movePct >= 10)).toBe(true);
    expect(movers.drifters.every((m) => m.movePct <= -10)).toBe(true);
    // Scratched runners never appear
    expect(
      [...movers.firmers, ...movers.drifters].some((m) => m.runnerName.includes('Late Scratching'))
    ).toBe(false);

    // isTopPick on MarketMoverItem matches Standout Prices Top Pick exactly
    const leans = buildBestLeansList(demo.races, { includeLongshots: true, mainTracksOnly: false });
    const topLeanKeys = new Set(leans.items.filter((i) => i.isTopPick).map((i) => `${i.raceId}-${i.runnerNumber}`));
    const topMovers = [...movers.firmers, ...movers.drifters].filter((m) => m.isTopPick);
    expect(topMovers.length).toBeGreaterThan(0);
    for (const tm of topMovers) {
      if (topLeanKeys.has(`${tm.raceId}-${tm.runnerNumber}`)) {
        expect(tm.isTopPick).toBe(true);
      }
    }
    // Moreton Crown (#2 in Eagle Farm R5) is a v2.0 Top Pick and Firmer, while Silver Harbour ($21) is not
    expect(movers.firmers.find((m) => m.runnerName === 'Moreton Crown')?.isTopPick).toBe(true);
    const randwickR6 = demo.races.find((r) => r.meeting_slug === 'royal-randwick' && r.race_number === 6)!;
    const expectedR6TopPick = randwickR6.win_selection?.skipped ? null : randwickR6.win_selection?.runner_number ?? null;
    expect(movers.firmers.find((m) => m.runnerName === 'Harbour Sovereign')?.isTopPick).toBe(
      expectedR6TopPick === 1
    );
    expect(movers.firmers.find((m) => m.runnerName === 'Silver Harbour')?.isTopPick).toBe(false);
  });

  it('aggregates Meeting track, bias, and real #23 podcast intel without fabrication', () => {
    const demo = buildDemoPreviewData();
    const snaps = buildMeetingSnapshots(demo.meetings, demo.races);

    const randwick = snaps.find((s) => s.meetingSlug === 'royal-randwick')!;
    expect(randwick.state).toBe('NSW');
    expect(randwick.resultedCount).toBe(1);
    expect(randwick.upcomingCount).toBe(1);
    expect(randwick.biasSummary).toContain('Inside barriers favoured');
    expect(randwick.biasSummary).not.toContain('Pace=');
    expect(randwick.podcastMentions).toHaveLength(1);
    expect(randwick.podcastMentions[0].runnerName).toBe('Harbour Sovereign');

    const sandown = snaps.find((s) => s.meetingSlug === 'sandown')!;
    expect(sandown.podcastMentions).toHaveLength(0);
  });

  it('builds a clean Day Recap summary when 0 upcoming races remain', () => {
    const demo = buildDemoPreviewData();
    const onlyResulted: RaceDoc[] = demo.races.filter((r) => r.status === 'Final');
    const recap = buildDayRecap(onlyResulted);

    expect(recap.resultedCount).toBe(2);
    expect(recap.topPickTotal).toBe(2);
    expect(recap.topPickWins).toBe(1); // Stars Of Dom won Sandown R1
    expect(recap.biggestFirmingWinner?.runnerName).toBe('Stars Of Dom');
  });

  it('formats countdowns cleanly across imminent, soon, normal, and post-jump states', () => {
    const now = Date.parse('2026-12-26T04:00:00Z');
    expect(formatCountdown(now + 3 * 60000, now)).toMatchObject({ label: '3m', urgency: 'imminent' });
    expect(formatCountdown(now + 15 * 60000, now)).toMatchObject({ label: '15m', urgency: 'soon' });
    expect(formatCountdown(now + 85 * 60000, now)).toMatchObject({ label: '1h 25m', urgency: 'normal' });
    expect(formatCountdown(now - 60000, now)).toMatchObject({ label: 'Jumping', urgency: 'closed' });
  });

  it('uses deduction-adjusted market moves in buildMarketMovers so scratching-only drops do not inflate Firmers', () => {
    const futureStart = new Date(Date.now() + 30 * 60000).toISOString();
    const race = {
      race_id: 'ded-move-r1',
      date: '2026-12-30',
      meeting_slug: 'bendigo',
      meeting_name: 'Bendigo',
      state: 'VIC',
      tier: 'Provincial',
      race_number: 1,
      name: 'Maiden Plate',
      distance: 1200,
      status: 'Open',
      advertised_start: futureStart,
      scored_runners: [
        // Uniform ~25% scratching deduction across 5 active runners (sum(1/live)/sum(1/open) = 1.333):
        // Surviving runners dropping 25% in price purely from deductions must NOT appear as Firmers!
        {
          runner_number: 1,
          name: 'Fake Firmer',
          is_scratched: false,
          opening_win: 4.0,
          live_win: 3.0,
          rated_price: 3.2,
          probabilities: { win: 0.30, top2: 0.55, top3: 0.72, top4: 0.85, top10: 1 },
        },
        {
          runner_number: 2,
          name: 'Steady Two',
          is_scratched: false,
          opening_win: 6.0,
          live_win: 4.5,
          rated_price: 4.8,
          probabilities: { win: 0.22, top2: 0.44, top3: 0.62, top4: 0.76, top10: 1 },
        },
        {
          runner_number: 3,
          name: 'Steady Three',
          is_scratched: false,
          opening_win: 8.0,
          live_win: 6.0,
          rated_price: 6.2,
          probabilities: { win: 0.17, top2: 0.36, top3: 0.54, top4: 0.68, top10: 1 },
        },
        {
          runner_number: 4,
          name: 'Steady Four',
          is_scratched: false,
          opening_win: 10.0,
          live_win: 7.5,
          rated_price: 8.0,
          probabilities: { win: 0.14, top2: 0.30, top3: 0.46, top4: 0.60, top10: 1 },
        },
        {
          runner_number: 5,
          name: 'Steady Five',
          is_scratched: false,
          opening_win: 12.0,
          live_win: 9.0,
          rated_price: 9.5,
          probabilities: { win: 0.12, top2: 0.25, top3: 0.38, top4: 0.52, top10: 1 },
        },
      ],
    } as unknown as RaceDoc;

    const movers = buildMarketMovers([race], { minMovePct: 10 });
    expect(movers.firmers.some((m) => m.runnerName === 'Fake Firmer')).toBe(false);
  });

  it('suppresses actionable edge badges in Next to Jump for < $1.50 odds-on runners while keeping $1.50+ edges', () => {
    const now = Date.now();
    const makeUpcoming = (raceId: string, liveWin: number, ratedPrice: number, offsetMins: number): RaceDoc =>
      ({
        race_id: raceId,
        date: '2026-12-31',
        meeting_slug: 'flemington',
        meeting_name: 'Flemington',
        state: 'VIC',
        tier: 'Metro',
        race_number: offsetMins,
        name: 'Sprint',
        distance: 1100,
        status: 'Open',
        advertised_start: new Date(now + offsetMins * 60000).toISOString(),
        scored_runners: [
          {
            rank: 1,
            runner_number: 9,
            name: 'Zeus Lightning',
            is_scratched: false,
            live_win: liveWin,
            rated_price: ratedPrice,
            probabilities: { win: 1 / ratedPrice, top2: 0.85, top3: 0.92, top4: 0.96, top10: 1 },
          },
          {
            rank: 2,
            runner_number: 2,
            name: 'Rival Runner',
            is_scratched: false,
            live_win: 5.5,
            rated_price: 7.5,
            probabilities: { win: 0.13, top2: 0.4, top3: 0.6, top4: 0.75, top10: 1 },
          },
          {
            rank: 3,
            runner_number: 3,
            name: 'Third Choice',
            is_scratched: false,
            live_win: 6.0,
            rated_price: 8.5,
            probabilities: { win: 0.12, top2: 0.3, top3: 0.48, top4: 0.65, top10: 1 },
          },
          {
            rank: 4,
            runner_number: 4,
            name: 'Fourth Choice',
            is_scratched: false,
            live_win: 7.0,
            rated_price: 11.0,
            probabilities: { win: 0.09, top2: 0.25, top3: 0.42, top4: 0.6, top10: 1 },
          },
        ],
      }) as unknown as RaceDoc;

    // $1.40 odds-on runner (rated $1.35 -> strong no-vig edge, but < $1.50 floor!)
    const oddsOnRace = makeUpcoming('r-odds-on', 1.4, 1.35, 5);
    // $1.50 runner at boundary (rated $1.40 -> qualifies for actionable edge)
    const boundaryRace = makeUpcoming('r-boundary', 1.5, 1.4, 10);

    const ntj = buildNextToJumpList([oddsOnRace, boundaryRace], now, 8);
    expect(ntj).toHaveLength(2);

    const oddsOnPick = ntj[0].topPick!;
    expect(oddsOnPick.liveWin).toBe(1.4);
    expect(oddsOnPick.ratedPrice).toBe(1.35);
    expect(oddsOnPick.isOddsOnSkipped).toBe(true);
    expect(oddsOnPick.isModelLean).toBe(false);
    expect(oddsOnPick.edgePct).toBeNull();

    const boundaryPick = ntj[1].topPick!;
    expect(boundaryPick.liveWin).toBe(1.5);
    expect(boundaryPick.isOddsOnSkipped).toBe(false);
    expect(boundaryPick.isModelLean).toBe(true);
    expect(boundaryPick.edgePct).not.toBeNull();
    expect(boundaryPick.edgePct!).toBeGreaterThan(0);
  });

  it('builds a calm Daily Briefing summary with meetings, results, standout count, top firmer, and active bias', () => {
    const demo = buildDemoPreviewData();
    const movers = buildMarketMovers(demo.races, { minMovePct: 10 });
    const snaps = buildMeetingSnapshots(demo.meetings, demo.races);
    const briefing = buildDailyBriefing({
      totalMeetings: 3,
      resultedCount: 2,
      totalRaces: 24,
      abandonedCount: 0,
      upcomingCount: 22,
      totalStandout: 42,
      firmers: movers.firmers,
      meetingSnapshots: snaps,
    });

    expect(briefing.meetingsText).toBe('3 meetings');
    expect(briefing.progressText).toBe('2/24 resulted');
    expect(briefing.standoutText).toBe('42 standout');
    expect(briefing.topFirmer).not.toBeNull();
    expect(briefing.topFirmer!.movePct).toBeGreaterThan(35);
    expect(briefing.activeBias).not.toBeNull();
    expect(briefing.activeBias!.meetingName.length).toBeGreaterThan(0);
    expect(briefing.activeBias!.summary.length).toBeGreaterThan(0);
  });
});
