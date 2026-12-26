import { describe, it, expect, vi } from 'vitest';
import { loadRaceDayWithGuard } from './raceDayLoader';
import type { MeetingDoc, RaceDoc } from './types';

const sampleMeeting = { meeting_slug: 'randwick', date: '2026-12-23', display_name: 'Royal Randwick' } as MeetingDoc;
const sampleRace = { race_id: 'r-1', date: '2026-12-23', meeting_slug: 'randwick', race_number: 1 } as RaceDoc;

describe('loadRaceDayWithGuard', () => {
  it('returns clean error state (never throws) when Firestore read rejects', async () => {
    const outcome = await loadRaceDayWithGuard({
      targetDate: '2026-12-26',
      todayIso: '2026-12-26',
      allowAutoFallback: true,
      shouldFetchDates: true,
      fetchers: {
        fetchAvailableDates: vi.fn().mockRejectedValue(new Error('IndexedDB unavailable')),
        fetchMeetingsByDate: vi.fn().mockRejectedValue(new Error('Network offline')),
        fetchRacesByDate: vi.fn().mockResolvedValue([]),
      },
    });

    expect(outcome.ok).toBe(false);
    expect(outcome.error).toContain('Could not load racecards');
    expect(outcome.meetings).toEqual([]);
    expect(outcome.races).toEqual([]);
  });

  it('returns clean timeout error when Firestore stalls past timeoutMs', async () => {
    const never = new Promise<MeetingDoc[]>(() => {});
    const outcome = await loadRaceDayWithGuard({
      targetDate: '2026-12-26',
      todayIso: '2026-12-26',
      allowAutoFallback: false,
      shouldFetchDates: false,
      timeoutMs: 30,
      fetchers: {
        fetchAvailableDates: vi.fn().mockResolvedValue([]),
        fetchMeetingsByDate: vi.fn().mockReturnValue(never),
        fetchRacesByDate: vi.fn().mockResolvedValue([]),
      },
    });

    expect(outcome.ok).toBe(false);
    expect(outcome.error).toContain('took too long');
  });

  it('falls back cleanly to latest available date when today has no cards yet', async () => {
    const fetchMeetingsByDate = vi
      .fn()
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([sampleMeeting]);
    const fetchRacesByDate = vi
      .fn()
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([sampleRace]);

    const outcome = await loadRaceDayWithGuard({
      targetDate: '2026-12-26',
      todayIso: '2026-12-26',
      allowAutoFallback: true,
      shouldFetchDates: true,
      fetchers: {
        fetchAvailableDates: vi.fn().mockResolvedValue(['2026-12-23', '2026-12-20']),
        fetchMeetingsByDate,
        fetchRacesByDate,
      },
    });

    expect(outcome.ok).toBe(true);
    expect(outcome.fallbackUsed).toBe(true);
    expect(outcome.selectedDate).toBe('2026-12-23');
    expect(outcome.meetings).toEqual([sampleMeeting]);
    expect(outcome.races).toEqual([sampleRace]);
    expect(outcome.fallbackNotice).toContain('2026-12-23');
  });

  it('still loads racecards if fetchAvailableDates fails independently', async () => {
    const outcome = await loadRaceDayWithGuard({
      targetDate: '2026-12-23',
      todayIso: '2026-12-26',
      allowAutoFallback: false,
      shouldFetchDates: true,
      fetchers: {
        fetchAvailableDates: vi.fn().mockRejectedValue(new Error('Dates query transient failure')),
        fetchMeetingsByDate: vi.fn().mockResolvedValue([sampleMeeting]),
        fetchRacesByDate: vi.fn().mockResolvedValue([sampleRace]),
      },
    });

    expect(outcome.ok).toBe(true);
    expect(outcome.dates).toBeNull();
    expect(outcome.meetings).toHaveLength(1);
    expect(outcome.races).toHaveLength(1);
  });
});
