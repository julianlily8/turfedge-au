import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { MeetingDoc, RaceDoc, ScoredRunner } from '../lib/types';
import {
  V1_2_LIVE_START_DATE,
  isReassessedBackdatedDoc,
  type HistoryScope,
} from '../lib/historyScope';
import { HistoryScopeSelect } from './HistoryScopeSelect';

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
import {
  formatJumpTimeSydney,
  formatRailPosition,
  formatTrackCondition,
} from '../lib/plainLabels';
import { computeRaceNoVigEdges } from '../lib/modelMetrics';
import { getTopFourRunners } from '../lib/topFour';
import { DesktopRaceView } from './DesktopRaceView';
import { MobileRaceView } from './MobileRaceView';
import { RunnerAuditDrawer } from './RunnerAuditDrawer';
import { WindCompass } from './WindCompass';

export interface RaceDeepLinkTarget {
  meetingSlug: string;
  raceId: string;
  runnerNumber?: number;
  nonce: number;
}

interface Props {
  dates: string[];
  selectedDate: string;
  onDateChange: (d: string) => void;
  historyScope?: HistoryScope;
  onHistoryScopeChange?: (s: HistoryScope) => void;
  hiddenEarlierDatesCount?: number;
  tierFilter?: 'All' | 'Metro' | 'Provincial' | 'Country Feature';
  onTierFilterChange?: (t: 'All' | 'Metro' | 'Provincial' | 'Country Feature') => void;
  deepLinkTarget?: RaceDeepLinkTarget | null;
  onConsumeDeepLink?: () => void;
  meetings: MeetingDoc[];
  races: RaceDoc[];
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onOpenRatingsHelp?: () => void;
}

export function TabUpcoming({
  dates,
  selectedDate,
  onDateChange,
  historyScope = 'v1.2_live',
  onHistoryScopeChange,
  hiddenEarlierDatesCount = 0,
  tierFilter: controlledTierFilter,
  onTierFilterChange,
  deepLinkTarget = null,
  onConsumeDeepLink,
  meetings,
  races,
  loading = false,
  error = null,
  onRetry,
  onOpenRatingsHelp,
}: Props) {
  const isMdUp = useIsMdUp();
  const [internalTierFilter, setInternalTierFilter] = useState<
    'All' | 'Metro' | 'Provincial' | 'Country Feature'
  >('All');
  const tierFilter = controlledTierFilter ?? internalTierFilter;
  const setTierFilter = (t: 'All' | 'Metro' | 'Provincial' | 'Country Feature') => {
    setInternalTierFilter(t);
    onTierFilterChange?.(t);
  };
  const [selectedMeetingSlug, setSelectedMeetingSlug] = useState<string>('');
  const [selectedRaceId, setSelectedRaceId] = useState<string>('');
  const [drawerRunner, setDrawerRunner] = useState<ScoredRunner | null>(null);
  const [showTrackedExotics, setShowTrackedExotics] = useState(false);
  const consumedDeepLinkNonceRef = useRef<number | null>(null);

  useEffect(() => {
    if (!controlledTierFilter) setInternalTierFilter('All');
    setSelectedMeetingSlug('');
    setSelectedRaceId('');
    setDrawerRunner(null);
  }, [selectedDate]);

  // Apply deep links coming from Today (Next to Jump / Best Leans / Market Movers) or Model (Flipped Races)
  // Consume immediately once applied so returning to Racecards/Today never replays a stale jump.
  useEffect(() => {
    if (!deepLinkTarget) return;
    if (consumedDeepLinkNonceRef.current === deepLinkTarget.nonce) return;

    const targetRace =
      (deepLinkTarget.raceId && races.find((r) => r.race_id === deepLinkTarget.raceId)) ||
      (deepLinkTarget.meetingSlug && races.find((r) => r.meeting_slug === deepLinkTarget.meetingSlug)) ||
      null;

    // Wait briefly if races for a newly switched date haven't arrived yet
    if (races.length === 0 && loading) return;

    if (deepLinkTarget.meetingSlug) {
      setSelectedMeetingSlug(deepLinkTarget.meetingSlug);
      const targetMeeting = meetings.find((m) => m.meeting_slug === deepLinkTarget.meetingSlug);
      if (targetMeeting && tierFilter !== 'All' && targetMeeting.tier !== tierFilter) {
        setTierFilter('All');
      }
    }
    if (deepLinkTarget.raceId) {
      setSelectedRaceId(deepLinkTarget.raceId);
    }
    if (typeof deepLinkTarget.runnerNumber === 'number') {
      const runner = targetRace?.scored_runners?.find(
        (sr) => sr.runner_number === deepLinkTarget.runnerNumber
      );
      setDrawerRunner(runner || null);
    } else {
      setDrawerRunner(null);
    }

    consumedDeepLinkNonceRef.current = deepLinkTarget.nonce;
    onConsumeDeepLink?.();
  }, [deepLinkTarget, races, meetings, loading, onConsumeDeepLink]);

  const allMeetingsForDate = useMemo(() => {
    const map = new Map<string, MeetingDoc>();
    meetings.forEach((m) => {
      if (m.meeting_slug) map.set(m.meeting_slug, m);
    });
    races.forEach((r) => {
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
          race_count: races.filter((x) => x.meeting_slug === r.meeting_slug).length,
        });
      }
    });
    return Array.from(map.values()).sort((a, b) =>
      (a.display_name || a.name || '').localeCompare(b.display_name || b.name || '')
    );
  }, [meetings, races]);

  const tierCounts = useMemo(
    () => ({
      All: allMeetingsForDate.length,
      Metro: allMeetingsForDate.filter((m) => m.tier === 'Metro').length,
      Provincial: allMeetingsForDate.filter((m) => m.tier === 'Provincial').length,
      'Country Feature': allMeetingsForDate.filter((m) => m.tier === 'Country Feature').length,
    }),
    [allMeetingsForDate]
  );

  const filteredMeetings = useMemo(
    () => allMeetingsForDate.filter((m) => tierFilter === 'All' || m.tier === tierFilter),
    [allMeetingsForDate, tierFilter]
  );

  const activeMeeting = useMemo(
    () =>
      filteredMeetings.find((m) => m.meeting_slug === selectedMeetingSlug) ||
      filteredMeetings[0] ||
      null,
    [filteredMeetings, selectedMeetingSlug]
  );

  const meetingRaces = useMemo(() => {
    if (!activeMeeting) return [];
    return races
      .filter((r) => r.meeting_slug === activeMeeting.meeting_slug)
      .sort((a, b) => a.race_number - b.race_number);
  }, [races, activeMeeting]);

  const activeRace = useMemo(
    () => meetingRaces.find((r) => r.race_id === selectedRaceId) || meetingRaces[0] || null,
    [meetingRaces, selectedRaceId]
  );

  const noVigEdges = useMemo(
    () => computeRaceNoVigEdges(activeRace?.scored_runners || []),
    [activeRace]
  );

  const topFourRunners = useMemo(
    () => getTopFourRunners(activeRace?.scored_runners || []),
    [activeRace]
  );

  const isV12Race = Boolean(
    activeRace &&
      (activeRace.model_version === 'v1.2' || (activeRace.date && activeRace.date >= '2026-12-22'))
  );

  const hasAnyExoticsOrQuaddie = Boolean(
    activeRace &&
      (activeRace.exotics?.exacta ||
        activeRace.exotics?.trifecta ||
        activeRace.exotics?.first4 ||
        activeMeeting?.quaddie_ticket)
  );

  const jumpTime = formatJumpTimeSydney(activeRace?.advertised_start);

  const handleSelectMeeting = (slug: string) => {
    onConsumeDeepLink?.();
    setSelectedMeetingSlug(slug);
    setSelectedRaceId('');
    setDrawerRunner(null);
  };

  const handleSelectRace = (raceId: string) => {
    onConsumeDeepLink?.();
    setSelectedRaceId(raceId);
    setDrawerRunner(null);
  };

  return (
    <div className="space-y-4">
      {/* DEDICATED MOBILE VIEW (< 768px) */}
      {!isMdUp ? (
      <div>
        <MobileRaceView
          dates={dates}
          selectedDate={selectedDate}
          onDateChange={onDateChange}
          historyScope={historyScope}
          onHistoryScopeChange={onHistoryScopeChange}
          hiddenEarlierDatesCount={hiddenEarlierDatesCount}
          meetings={allMeetingsForDate}
          activeMeeting={activeMeeting}
          onSelectMeeting={handleSelectMeeting}
          meetingRaces={meetingRaces}
          activeRace={activeRace}
          onSelectRace={handleSelectRace}
          topFourRunners={topFourRunners}
          noVigEdges={noVigEdges}
          loading={loading}
          error={error}
          onRetry={onRetry}
          onSelectRunner={setDrawerRunner}
          onOpenRatingsHelp={onOpenRatingsHelp}
        />
      </div>
      ) : (
      /* DESKTOP / LAPTOP / TABLET VIEW (>= 768px) */
      <div className="space-y-3">
        {/* Top Date & Meeting Filter Bar */}
        <div className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] px-4 py-2">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-1.5">
                <label htmlFor="racecard-date" className="text-xs font-semibold text-[var(--ink-muted)]">
                  Date
                </label>
                <select
                  id="racecard-date"
                  value={selectedDate}
                  onChange={(e) => onDateChange(e.target.value)}
                  className="rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2.5 py-1 text-xs font-semibold text-[var(--ink)] tabular-nums focus:border-[var(--rated-border)] focus:outline-none"
                >
                  {dates.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
                {historyScope === 'v1.2_live' && hiddenEarlierDatesCount > 0 && onHistoryScopeChange && (
                  <button
                    type="button"
                    onClick={() => onHistoryScopeChange('v1.2_reassessed_all')}
                    className="text-[11px] font-medium text-[var(--ink-muted)] underline decoration-dotted underline-offset-2 hover:text-[var(--ink)]"
                    title="Show pre-23 Dec backdated dates"
                  >
                    +{hiddenEarlierDatesCount} earlier
                  </button>
                )}
                {(selectedDate < V1_2_LIVE_START_DATE || isReassessedBackdatedDoc(activeRace)) && (
                  <span
                    data-testid="reassessed-racecard-pill"
                    className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]"
                  >
                    Reassessed
                  </span>
                )}
              </div>

              {onHistoryScopeChange && (
                <HistoryScopeSelect
                  value={historyScope}
                  onChange={onHistoryScopeChange}
                  showLabel
                  compact
                />
              )}

              <div className="inline-flex flex-wrap rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5 text-xs">
                {(['All', 'Metro', 'Provincial', 'Country Feature'] as const).map((t) => {
                  const active = tierFilter === t;
                  const short = t === 'Country Feature' ? 'Feature' : t;
                  return (
                    <button
                      key={t}
                      type="button"
                      onClick={() => setTierFilter(t)}
                      className={`rounded px-2.5 py-1 font-semibold transition ${
                        active
                          ? 'bg-[var(--brand-petrol-btn)] text-white'
                          : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                      }`}
                    >
                      {short}{' '}
                      <span className="tabular-nums opacity-75">({tierCounts[t]})</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Clean Meeting Selector Strip */}
          {filteredMeetings.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 px-4 py-2">
              {filteredMeetings.map((m) => {
                const isSelected = activeMeeting?.meeting_slug === m.meeting_slug;
                const rCount = Math.max(
                  races.filter((r) => r.meeting_slug === m.meeting_slug).length,
                  m.race_count || 0
                );
                return (
                  <button
                    key={m.meeting_slug}
                    type="button"
                    onClick={() => handleSelectMeeting(m.meeting_slug)}
                    className={`inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-xs transition ${
                      isSelected
                        ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                        : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink)] hover:border-[var(--rated-border)] hover:bg-[var(--surface-subtle)]'
                    }`}
                  >
                    <span className="font-display text-sm font-bold tracking-wide">
                      {m.display_name}
                    </span>
                    <span
                      className={`text-[11px] font-medium tabular-nums ${
                        isSelected ? 'text-white/80' : 'text-[var(--ink-muted)]'
                      }`}
                    >
                      {m.state} · {rCount}R
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {loading && (!activeRace || !activeMeeting) ? (
          <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-6 py-12 text-center">
            <p className="text-sm font-semibold text-[var(--ink)]">Loading racecards…</p>
            <p className="mt-1 text-xs text-[var(--ink-muted)]">Fetching runners, silks, and rated prices.</p>
          </div>
        ) : error && (!activeRace || !activeMeeting) ? (
          <div className="rounded-lg border border-[var(--neg-border)] bg-[var(--surface)] px-6 py-10 text-center">
            <p className="text-sm font-semibold text-[var(--neg)]">{error}</p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="mt-3 rounded-md bg-[var(--brand-petrol-btn)] px-4 py-1.5 text-xs font-semibold text-white transition hover:bg-[var(--brand-petrol-hover)]"
              >
                Retry
              </button>
            )}
          </div>
        ) : !activeRace || !activeMeeting ? (
          <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-6 py-12 text-center">
            <p className="text-sm font-semibold text-[var(--ink)]">No racecards available for this date.</p>
            <p className="mt-1 text-xs text-[var(--ink-muted)]">
              Australian cards publish each morning — select another date above to browse past cards.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {/* Meeting + R1..R10 Tabs + Active Race Header Card */}
            <div className="card-lift overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] px-4 py-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="font-display text-2xl font-extrabold uppercase tracking-wide text-[var(--ink)]">
                    {activeMeeting.display_name}
                  </h1>
                  <span className="rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[11px] font-bold uppercase tracking-wider text-white">
                    {activeMeeting.state}
                  </span>
                  <span className="text-xs font-medium text-[var(--ink-muted)]">
                    {formatTrackCondition(activeRace.track_condition || activeMeeting.track_condition)} ·{' '}
                    {formatRailPosition(activeRace.rail_position || activeMeeting.rail_position)}
                  </span>
                </div>

                <WindCompass weather={activeRace.weather || activeMeeting.weather} />
              </div>

              {/* Horizontal R1..R10 Race Tabs */}
              <div className="overflow-x-auto border-b border-[var(--hairline)] bg-[var(--surface-band)]">
                <div className="flex min-w-max items-stretch px-2" role="tablist" aria-label="Races">
                  {meetingRaces.map((r) => {
                    const isSelected = activeRace.race_id === r.race_id;
                    const statusLower = (r.status || '').toLowerCase();
                    const isAbandoned = statusLower === 'abandoned';
                    const isSettled = Boolean(r.settled || (r.results && r.results.length > 0));

                    let dotColor = '';
                    let dotTitle = '';
                    if (isAbandoned) {
                      dotColor = 'bg-[var(--neg)]';
                      dotTitle = 'Abandoned';
                    } else if (isSettled) {
                      dotColor = 'bg-[var(--pos)]';
                      dotTitle = 'Resulted';
                    }

                    return (
                      <button
                        key={r.race_id}
                        type="button"
                        role="tab"
                        aria-selected={isSelected}
                        title={dotTitle ? `R${r.race_number} · ${dotTitle}` : `R${r.race_number}`}
                        onClick={() => handleSelectRace(r.race_id)}
                        className={`relative flex items-center gap-1.5 px-3.5 py-2.5 text-sm transition ${
                          isSelected
                            ? 'bg-[var(--surface)] font-bold text-[var(--ink)]'
                            : 'font-semibold text-[var(--ink-muted)] hover:bg-[var(--surface-subtle)] hover:text-[var(--ink)]'
                        }`}
                      >
                        <span className="font-display text-base font-bold tracking-wide tabular-nums">
                          R{r.race_number}
                        </span>
                        <span className="text-[11px] font-normal text-[var(--ink-muted)] tabular-nums">
                          {r.distance}m
                        </span>
                        {dotColor && (
                          <span className={`h-1.5 w-1.5 rounded-full ${dotColor}`} aria-label={dotTitle} />
                        )}
                        {isSelected && (
                          <span className="absolute inset-x-0 bottom-0 h-[2.5px] bg-[#E05A2B]" />
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Active Race Title Bar */}
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
                <div className="flex flex-wrap items-baseline gap-2">
                  <span className="font-display text-lg font-extrabold text-[var(--rated-text)] tabular-nums">
                    R{activeRace.race_number}
                  </span>
                  <h2 className="text-base font-bold text-[var(--ink)]">{activeRace.name}</h2>
                  <span className="text-xs font-medium text-[var(--ink-muted)] tabular-nums">
                    {activeRace.distance}m
                    {jumpTime ? ` · ${jumpTime}` : ''}
                  </span>
                </div>

                <div className="flex items-center gap-2.5 text-xs">
                  {activeRace.settled || (activeRace.results && activeRace.results.length > 0) ? (
                    <span className="rounded border border-[var(--pos-border)] bg-[var(--pos-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--pos)]">
                      Resulted
                    </span>
                  ) : (activeRace.status || '').toLowerCase() === 'abandoned' ? (
                    <span className="rounded border border-[var(--neg-border)] bg-[var(--neg-bg)] px-2 py-0.5 text-[11px] font-semibold text-[var(--neg)]">
                      Abandoned
                    </span>
                  ) : (
                    <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink-muted)]">
                      Open
                    </span>
                  )}
                  {onOpenRatingsHelp && (
                    <button
                      type="button"
                      onClick={onOpenRatingsHelp}
                      className="text-[11px] font-medium text-[var(--ink-muted)] underline-offset-2 hover:text-[var(--rated-text)] hover:underline"
                    >
                      How ratings work
                    </button>
                  )}
                </div>
              </div>
            </div>

            {/* SPORTSBET-INSPIRED 2-COLUMN DESKTOP/LAPTOP VIEW (clean stacked on Tablet 768–1023px) */}
            <DesktopRaceView
              race={activeRace}
              meeting={activeMeeting}
              topFourRunners={topFourRunners}
              noVigEdges={noVigEdges}
              onSelectRunner={setDrawerRunner}
            />

            {/* Quiet Secondary Tracked Exotics Toggle (Hidden by Default) */}
            {hasAnyExoticsOrQuaddie && (
              <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
                <button
                  type="button"
                  onClick={() => setShowTrackedExotics((v) => !v)}
                  className="flex w-full items-center justify-between bg-[var(--surface-band)] px-4 py-2.5 text-left text-xs font-semibold text-[var(--ink-muted)] transition hover:text-[var(--ink)]"
                >
                  <span>Tracked Exotics</span>
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium">
                    {showTrackedExotics ? 'Hide' : 'Show'}
                    {showTrackedExotics ? (
                      <ChevronUp className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5" />
                    )}
                  </span>
                </button>

                {showTrackedExotics && (
                  <div className="divide-y divide-[var(--hairline)] border-t border-[var(--hairline)] bg-[var(--surface)] px-4">
                    {(['exacta', 'trifecta', 'first4'] as const).map((k) => {
                      const ex = activeRace.exotics?.[k];
                      if (!ex) return null;
                      return (
                        <div key={k} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs">
                          <div className="flex items-center gap-2">
                            <span className="w-16 font-semibold text-[var(--ink)]">{ex.type}</span>
                            {ex.skipped ? (
                              <span className="rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                                Skipped
                              </span>
                            ) : (
                              <span className="font-mono font-semibold text-[var(--rated-text)]">{ex.display}</span>
                            )}
                          </div>
                          <span className="text-[11px] text-[var(--ink-muted)] tabular-nums">
                            {ex.skipped
                              ? ex.skip_reason || 'Below minimum threshold'
                              : `${ex.combinations} combos · ${ex.flexi_pct.toFixed(0)}% flexi`}
                          </span>
                        </div>
                      );
                    })}

                    {activeMeeting.quaddie_ticket && (
                      <div className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="w-16 font-semibold text-[var(--ink)]">Quaddie</span>
                          <span className="font-mono font-semibold text-[var(--rated-text)]">
                            {activeMeeting.quaddie_ticket.display}
                          </span>
                        </div>
                        <span className="text-[11px] text-[var(--ink-muted)] tabular-nums">
                          R{activeMeeting.quaddie_ticket.quaddie_races.join('–R')} ·{' '}
                          {activeMeeting.quaddie_ticket.combinations} combos ·{' '}
                          {activeMeeting.quaddie_ticket.flexi_pct.toFixed(0)}% flexi
                        </span>
                      </div>
                    )}

                    {!isV12Race && (activeRace.srm_combos || []).length > 0 && (
                      <div className="py-2.5 text-xs text-[var(--ink-muted)]">
                        <div className="mb-1.5 font-semibold text-[var(--ink)]">Legacy Same Race Multis</div>
                        <div className="space-y-1">
                          {(activeRace.srm_combos || []).map((srm) => (
                            <div key={srm.leg_count} className="flex items-center justify-between gap-2">
                              <span>
                                {srm.label}: {srm.legs.map((l) => `#${l.runner_number} ${l.name}`).join(', ')}
                              </span>
                              <span className="tabular-nums font-semibold text-[var(--ink)]">
                                {srm.skipped ? 'Skipped' : `$${srm.estimated_odds.toFixed(2)}`}
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
      )}

      <RunnerAuditDrawer
        runner={drawerRunner}
        race={activeRace}
        onClose={() => setDrawerRunner(null)}
      />
    </div>
  );
}
