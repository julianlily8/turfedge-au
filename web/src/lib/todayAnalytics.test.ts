import { describe, it, expect } from 'vitest';
import {
  areAllMeetingsMainTracks,
  buildAwaitingResultList,
  buildBestLeansList,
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
    // Harbour Sovereign (#1 in Randwick R6) & Moreton Crown (#2 in Eagle Farm R5) are both Top Picks and Firmers
    expect(movers.firmers.find((m) => m.runnerName === 'Moreton Crown')?.isTopPick).toBe(true);
    expect(movers.firmers.find((m) => m.runnerName === 'Harbour Sovereign')?.isTopPick).toBe(true);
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
});
