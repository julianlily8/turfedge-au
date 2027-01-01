import { useEffect, useMemo, useState } from 'react';
import type { MeetingDoc, RaceDoc } from '../lib/types';
import type { HistoryScope } from '../lib/historyScope';
import {
  areAllMeetingsMainTracks,
  buildAwaitingResultList,
  buildBestLeansList,
  buildDayRecap,
  buildMarketMovers,
  buildMeetingSnapshots,
  buildNextToJumpList,
  isRaceAbandoned,
  isRaceOpenUpcoming,
  isRaceResulted,
} from '../lib/todayAnalytics';
import { DesktopTodayView, type TodayTierFilter } from './DesktopTodayView';
import { MobileTodayView } from './MobileTodayView';

interface Props {
  dates: string[];
  selectedDate: string;
  onDateChange: (d: string) => void;
  historyScope?: HistoryScope;
  onHistoryScopeChange?: (s: HistoryScope) => void;
  hiddenEarlierDatesCount?: number;
  tierFilter: TodayTierFilter;
  onTierFilterChange: (t: TodayTierFilter) => void;
  meetings: MeetingDoc[];
  races: RaceDoc[];
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onJumpToRace: (meetingSlug: string, raceId: string, runnerNumber?: number) => void;
  onNavigateTab: (tab: 'upcoming' | 'profitability' | 'model') => void;
}

function useIsMdUp(): boolean {
  const [isMdUp, setIsMdUp] = useState<boolean>(() =>
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(min-width: 768px)').matches
      : true
  );
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(min-width: 768px)');
    const onChange = (e: MediaQueryListEvent) => setIsMdUp(e.matches);
    setIsMdUp(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return isMdUp;
}

export function TabToday({
  dates,
  selectedDate,
  onDateChange,
  historyScope = 'v2.0_live',
  onHistoryScopeChange,
  hiddenEarlierDatesCount = 0,
  tierFilter,
  onTierFilterChange,
  meetings,
  races,
  loading = false,
  error = null,
  onRetry,
  onJumpToRace,
  onNavigateTab,
}: Props) {
  const isMdUp = useIsMdUp();
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [includeLongshots, setIncludeLongshots] = useState<boolean>(false);
  const [mainTracksOnly, setMainTracksOnly] = useState<boolean>(false);

  // Light client-side countdown tick every 30s (0 network / Firestore reads)
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const allMeetings = useMemo(() => {
    const map = new Map<string, MeetingDoc>();
    for (const m of meetings) {
      if (m.meeting_slug) map.set(m.meeting_slug, m);
    }
    for (const r of races) {
      if (r.meeting_slug && !map.has(r.meeting_slug)) {
        map.set(r.meeting_slug, {
          meeting_slug: r.meeting_slug,
          date: r.date,
          name: r.meeting_name,
          display_name: r.meeting_name,
          state: r.state,
          tier: r.tier,
          track_condition: r.track_condition,
          track_condition_band: r.track_condition_band,
          rail_position: r.rail_position,
          quaddie_races: [],
          weather: r.weather,
          meeting_bias: r.meeting_bias,
          race_count: 0,
        });
      }
    }
    return Array.from(map.values());
  }, [meetings, races]);

  const tierCounts = useMemo<Record<TodayTierFilter, number>>(
    () => ({
      All: allMeetings.length,
      Metro: allMeetings.filter((m) => m.tier === 'Metro').length,
      Provincial: allMeetings.filter((m) => m.tier === 'Provincial').length,
      'Country Feature': allMeetings.filter((m) => m.tier === 'Country Feature').length,
    }),
    [allMeetings]
  );

  const filteredMeetings = useMemo(
    () => allMeetings.filter((m) => tierFilter === 'All' || m.tier === tierFilter),
    [allMeetings, tierFilter]
  );

  const allowedMeetingSlugs = useMemo(
    () => new Set(filteredMeetings.map((m) => m.meeting_slug)),
    [filteredMeetings]
  );

  const filteredRaces = useMemo(
    () =>
      tierFilter === 'All'
        ? races
        : races.filter((r) => allowedMeetingSlugs.has(r.meeting_slug) || r.tier === tierFilter),
    [races, tierFilter, allowedMeetingSlugs]
  );

  const awaitingResult = useMemo(
    () => buildAwaitingResultList(filteredRaces, nowMs),
    [filteredRaces, nowMs]
  );
  const upcomingCount = useMemo(
    () => filteredRaces.filter((r) => isRaceOpenUpcoming(r, nowMs)).length,
    [filteredRaces, nowMs]
  );
  const resultedCount = useMemo(
    () => filteredRaces.filter(isRaceResulted).length,
    [filteredRaces]
  );
  const abandonedCount = useMemo(
    () => filteredRaces.filter(isRaceAbandoned).length,
    [filteredRaces]
  );

  const allMeetingsAreMain = useMemo(
    () => areAllMeetingsMainTracks(filteredMeetings, filteredRaces),
    [filteredMeetings, filteredRaces]
  );

  const nextToJump = useMemo(
    () => buildNextToJumpList(filteredRaces, nowMs, 8),
    [filteredRaces, nowMs]
  );

  const bestLeans = useMemo(
    () =>
      buildBestLeansList(filteredRaces, {
        includeLongshots,
        mainTracksOnly,
        nowMs,
      }),
    [filteredRaces, includeLongshots, mainTracksOnly, nowMs]
  );

  const movers = useMemo(
    () =>
      buildMarketMovers(filteredRaces, {
        minMovePct: 10,
        mainTracksOnly,
        limit: 10,
        nowMs,
      }),
    [filteredRaces, mainTracksOnly, nowMs]
  );

  const meetingSnapshots = useMemo(
    () => buildMeetingSnapshots(filteredMeetings, filteredRaces),
    [filteredMeetings, filteredRaces]
  );

  const dayRecap = useMemo(() => buildDayRecap(filteredRaces), [filteredRaces]);

  const sharedProps = {
    dates,
    selectedDate,
    onDateChange,
    historyScope,
    onHistoryScopeChange,
    hiddenEarlierDatesCount,
    tierFilter,
    onTierFilterChange,
    tierCounts,
    loading,
    error,
    onRetry,
    totalMeetings: filteredMeetings.length,
    upcomingCount,
    awaitingResult,
    resultedCount,
    abandonedCount,
    allMeetingsAreMain,
    nextToJump,
    bestLeans,
    includeLongshots,
    onToggleLongshots: () => setIncludeLongshots((v) => !v),
    mainTracksOnly,
    onToggleMainTracksOnly: () => setMainTracksOnly((v) => !v),
    movers,
    meetingSnapshots,
    dayRecap,
    onJumpToRace,
    onNavigateTab,
  };

  return isMdUp ? <DesktopTodayView {...sharedProps} /> : <MobileTodayView {...sharedProps} />;
}
