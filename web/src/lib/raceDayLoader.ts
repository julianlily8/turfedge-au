import type { MeetingDoc, RaceDoc } from './types';

export const RACE_DAY_LOAD_TIMEOUT_MS = 15_000;

export function withTimeout<T>(promise: Promise<T>, timeoutMs: number, label: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error(`${label} timed out after ${Math.round(timeoutMs / 1000)}s`));
    }, timeoutMs);

    promise.then(
      (val) => {
        clearTimeout(timer);
        resolve(val);
      },
      (err) => {
        clearTimeout(timer);
        reject(err);
      }
    );
  });
}

export interface RaceDayFetchers {
  fetchAvailableDates: () => Promise<string[]>;
  fetchMeetingsByDate: (dateStr: string) => Promise<MeetingDoc[]>;
  fetchRacesByDate: (dateStr: string) => Promise<RaceDoc[]>;
}

export interface RaceDayLoadOutcome {
  ok: boolean;
  dates: string[] | null;
  selectedDate: string;
  fallbackUsed: boolean;
  fallbackNotice: string | null;
  meetings: MeetingDoc[];
  races: RaceDoc[];
  error: string | null;
}

/**
 * Loads a race day with timeout protection and safe fallback handling so
 * rejected Firestore reads, IndexedDB errors, or slow/stale connections
 * always exit loading cleanly with an actionable error state.
 */
export async function loadRaceDayWithGuard(params: {
  targetDate: string;
  todayIso: string;
  allowAutoFallback: boolean;
  shouldFetchDates: boolean;
  timeoutMs?: number;
  fetchers: RaceDayFetchers;
}): Promise<RaceDayLoadOutcome> {
  const {
    targetDate,
    todayIso,
    allowAutoFallback,
    shouldFetchDates,
    timeoutMs = RACE_DAY_LOAD_TIMEOUT_MS,
    fetchers,
  } = params;

  try {
    // Guard dates independently so a secondary dates query hiccup never blocks card loading
    const datesPromise: Promise<string[] | null> = shouldFetchDates
      ? withTimeout(fetchers.fetchAvailableDates(), timeoutMs, 'Available dates fetch').catch(
          () => null
        )
      : Promise.resolve<string[] | null>(null);

    const [availDates, mList, rList] = await withTimeout(
      Promise.all([
        datesPromise,
        fetchers.fetchMeetingsByDate(targetDate),
        fetchers.fetchRacesByDate(targetDate),
      ]),
      timeoutMs,
      'Racecard fetch'
    );

    const mergedDates =
      availDates !== null
        ? Array.from(new Set([todayIso, targetDate, ...availDates])).sort((a, b) =>
            b.localeCompare(a)
          )
        : null;

    if (
      allowAutoFallback &&
      mList.length === 0 &&
      rList.length === 0 &&
      availDates &&
      availDates.length > 0
    ) {
      const latestAvailable = availDates[0];
      if (latestAvailable && latestAvailable !== targetDate) {
        const [prevM, prevR] = await withTimeout(
          Promise.all([
            fetchers.fetchMeetingsByDate(latestAvailable),
            fetchers.fetchRacesByDate(latestAvailable),
          ]),
          timeoutMs,
          'Latest racecard fallback fetch'
        );
        return {
          ok: true,
          dates: mergedDates,
          selectedDate: latestAvailable,
          fallbackUsed: true,
          fallbackNotice: `Today’s (${todayIso}) cards publish in the morning — showing the latest available cards (${latestAvailable}).`,
          meetings: prevM,
          races: prevR,
          error: null,
        };
      }
    }

    return {
      ok: true,
      dates: mergedDates,
      selectedDate: targetDate,
      fallbackUsed: false,
      fallbackNotice: null,
      meetings: mList,
      races: rList,
      error: null,
    };
  } catch (err) {
    const detail = err instanceof Error ? err.message : 'Unexpected connection error';
    const isTimeout = /timed out/i.test(detail);
    return {
      ok: false,
      dates: null,
      selectedDate: targetDate,
      fallbackUsed: false,
      fallbackNotice: null,
      meetings: [],
      races: [],
      error: isTimeout
        ? 'Racecards took too long to respond. Tap Retry to reload.'
        : 'Could not load racecards right now. Tap Retry to try again.',
    };
  }
}
