import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, ChevronUp, Upload } from 'lucide-react';
import type { MeetingDoc, RaceDoc, ScoredRunner } from '../lib/types';
import {
  formatFormString,
  formatRailPosition,
  formatSkipLabel,
  formatTrackCondition,
  getRunnerSingleTag,
  type RunnerSingleTag,
} from '../lib/plainLabels';
import { computeRaceNoVigEdges } from '../lib/modelMetrics';
import {
  buildRaceContextNote,
  buildRunnerSelectionBlurb,
  formatTopFourSelections,
  getDisplayCompositeScore,
  getTopFourRunners,
} from '../lib/topFour';
import { JockeySilk } from './JockeySilk';
import { RunnerAuditDrawer } from './RunnerAuditDrawer';
import { WindCompass } from './WindCompass';
import { ManualDropzone } from './ManualDropzone';

interface Props {
  dates: string[];
  selectedDate: string;
  onDateChange: (d: string) => void;
  meetings: MeetingDoc[];
  races: RaceDoc[];
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onManualRaceAdded: (race: RaceDoc) => void;
  onOpenRatingsHelp?: () => void;
}

function renderQuietTag(tag: RunnerSingleTag) {
  if (tag.tone === 'lean') {
    return (
      <span
        title={tag.title}
        className="shrink-0 rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--rated-text)] tabular-nums"
      >
        {tag.label}
      </span>
    );
  }
  if (tag.tone === 'firming') {
    return (
      <span className="shrink-0 rounded border border-[var(--pos-border)] bg-[var(--pos-bg)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--pos)]">
        {tag.label}
      </span>
    );
  }
  if (tag.tone === 'stewards') {
    return (
      <span className="shrink-0 rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--tag-stewards-text)]">
        {tag.label}
      </span>
    );
  }
  return (
    <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--ink-muted)]">
      {tag.label}
    </span>
  );
}

function MarketMoveTick({ direction, pct }: { direction?: string; pct?: number }) {
  if (direction === 'Firmer') {
    return (
      <span
        title={`Firming${pct ? ` (+${pct.toFixed(0)}%)` : ''}`}
        aria-label="Firming"
        className="inline-block w-3 text-center text-[9px] font-bold text-[var(--pos)]"
      >
        ▲
      </span>
    );
  }
  if (direction === 'Drifter') {
    return (
      <span
        title={`Drifting${pct ? ` (${pct.toFixed(0)}%)` : ''}`}
        aria-label="Drifting"
        className="inline-block w-3 text-center text-[9px] font-bold text-[var(--neg)]"
      >
        ▼
      </span>
    );
  }
  return <span className="inline-block w-3" aria-hidden="true" />;
}

export function TabUpcoming({
  dates,
  selectedDate,
  onDateChange,
  meetings,
  races,
  loading = false,
  error = null,
  onRetry,
  onManualRaceAdded,
  onOpenRatingsHelp,
}: Props) {
  const [tierFilter, setTierFilter] = useState<'All' | 'Metro' | 'Provincial' | 'Country Feature'>('All');
  const [selectedMeetingSlug, setSelectedMeetingSlug] = useState<string>('');
  const [selectedRaceId, setSelectedRaceId] = useState<string>('');
  const [drawerRunner, setDrawerRunner] = useState<ScoredRunner | null>(null);
  const [runnerSort, setRunnerSort] = useState<'rating' | 'number'>('rating');
  const [showDropzone, setShowDropzone] = useState(false);
  const [showTrackedExotics, setShowTrackedExotics] = useState(false);

  useEffect(() => {
    setTierFilter('All');
    setSelectedMeetingSlug('');
    setSelectedRaceId('');
    setDrawerRunner(null);
  }, [selectedDate]);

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

  const winSel = activeRace?.win_selection || null;

  const noVigEdges = useMemo(
    () => computeRaceNoVigEdges(activeRace?.scored_runners || []),
    [activeRace]
  );

  const topFourRunners = useMemo(
    () => getTopFourRunners(activeRace?.scored_runners || []),
    [activeRace]
  );

  const topFourSelectionsStr = useMemo(
    () => formatTopFourSelections(topFourRunners),
    [topFourRunners]
  );

  const raceContextNote = useMemo(
    () =>
      activeRace && activeMeeting
        ? buildRaceContextNote(activeRace, activeMeeting, topFourRunners[0] || null)
        : '',
    [activeRace, activeMeeting, topFourRunners]
  );

  const displayedRunners = useMemo(() => {
    const list = [...(activeRace?.scored_runners || [])];
    if (runnerSort === 'number') {
      return list.sort((a, b) => a.runner_number - b.runner_number);
    }
    return list.sort((a, b) => a.rank - b.rank);
  }, [activeRace, runnerSort]);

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

  const finishPosByRunner = useMemo(() => {
    const map = new Map<number, number>();
    (activeRace?.results || []).forEach((res) => {
      if (res.runner_number && res.position) {
        map.set(res.runner_number, res.position);
      }
    });
    return map;
  }, [activeRace]);

  return (
    <div className="space-y-4">
      {/* Top Date & Meeting Filter Bar */}
      <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[var(--hairline)] px-3 py-2.5 sm:px-4">
          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <div className="flex items-center gap-1.5">
              <label htmlFor="racecard-date" className="text-xs font-semibold text-[var(--ink-muted)]">
                Date
              </label>
              <select
                id="racecard-date"
                value={selectedDate}
                onChange={(e) => onDateChange(e.target.value)}
                className="rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2 py-1 text-xs font-semibold text-[var(--ink)] tabular-nums focus:border-[var(--rated-border)] focus:outline-none sm:px-2.5"
              >
                {dates.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>

            <div className="inline-flex flex-wrap rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5 text-xs">
              {(['All', 'Metro', 'Provincial', 'Country Feature'] as const).map((t) => {
                const active = tierFilter === t;
                const short = t === 'Country Feature' ? 'Feature' : t;
                return (
                  <button
                    key={t}
                    type="button"
                    onClick={() => setTierFilter(t)}
                    className={`rounded px-2 py-1 font-semibold transition sm:px-2.5 ${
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

          <button
            type="button"
            onClick={() => setShowDropzone((s) => !s)}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1 text-xs font-semibold text-[var(--ink-muted)] transition hover:border-[var(--rated-border)] hover:text-[var(--ink)]"
          >
            <Upload className="h-3.5 w-3.5 text-[var(--rated-text)]" />
            {showDropzone ? 'Close Upload' : 'Upload Card'}
          </button>
        </div>

        {/* Clean Meeting Selector Strip */}
        {filteredMeetings.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 px-3 py-2.5 sm:px-4">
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
                  onClick={() => {
                    setSelectedMeetingSlug(m.meeting_slug);
                    setSelectedRaceId('');
                    setDrawerRunner(null);
                  }}
                  className={`inline-flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs transition sm:px-3 ${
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

      {showDropzone && (
        <ManualDropzone
          onRaceScored={(newRace) => {
            onManualRaceAdded(newRace);
            setSelectedMeetingSlug(newRace.meeting_slug);
            setSelectedRaceId(newRace.race_id);
            setShowDropzone(false);
          }}
        />
      )}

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
            Australian cards publish each morning, or use Upload Card above to rate a custom race.
          </p>
        </div>
      ) : (
        /* Unified Flat Racecard Surface */
        <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
          {/* Meeting Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[var(--hairline)] px-3 py-3 sm:px-4 sm:py-3.5">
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

          {/* Horizontal R1–R10 Race Tabs with Thin #E05A2B Active Bottom Bar & Quiet Status Dot */}
          <div className="overflow-x-auto border-b border-[var(--hairline)] bg-[var(--surface-band)]">
            <div className="flex min-w-max items-stretch px-1.5 sm:px-2" role="tablist" aria-label="Races">
              {meetingRaces.map((r) => {
                const isSelected = activeRace.race_id === r.race_id;
                const statusLower = (r.status || '').toLowerCase();
                const isAbandoned = statusLower === 'abandoned';
                const isSettled = Boolean(r.settled);
                const isSkipped = Boolean(r.win_selection?.skipped);
                const raceTopEdge = r.win_selection
                  ? computeRaceNoVigEdges(r.scored_runners || []).get(r.win_selection.runner_number) ?? null
                  : null;
                const hasTopPickLean = Boolean(raceTopEdge?.isModelLean && !isSkipped);

                let dotColor = '';
                let dotTitle = '';
                if (isAbandoned) {
                  dotColor = 'bg-[var(--neg)]';
                  dotTitle = 'Abandoned';
                } else if (isSettled) {
                  dotColor = 'bg-[var(--pos)]';
                  dotTitle = 'Resulted';
                } else if (isSkipped) {
                  dotColor = 'bg-[var(--ink-muted)]';
                  dotTitle = formatSkipLabel(r.win_selection?.skip_reason, r.win_selection?.skip_badge);
                } else if (hasTopPickLean && raceTopEdge) {
                  dotColor = 'bg-[#E05A2B]';
                  dotTitle = `Model Lean (+${raceTopEdge.edgePct.toFixed(1)}% vs. fair)`;
                }

                return (
                  <button
                    key={r.race_id}
                    type="button"
                    role="tab"
                    aria-selected={isSelected}
                    title={dotTitle ? `R${r.race_number} · ${dotTitle}` : `R${r.race_number}`}
                    onClick={() => {
                      setSelectedRaceId(r.race_id);
                      setDrawerRunner(null);
                    }}
                    className={`relative flex items-center gap-1.5 px-3 py-2.5 text-sm transition sm:px-3.5 ${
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
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${dotColor}`}
                        aria-label={dotTitle}
                      />
                    )}
                    {isSelected && (
                      <span className="absolute inset-x-0 bottom-0 h-[2.5px] bg-[#E05A2B]" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Active Race Header Strip */}
          <div className="border-b border-[var(--hairline)] px-3 py-3 sm:px-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="font-display text-lg font-extrabold text-[var(--rated-text)] tabular-nums">
                  R{activeRace.race_number}
                </span>
                <h2 className="text-sm font-bold text-[var(--ink)] sm:text-base">{activeRace.name}</h2>
                <span className="text-xs font-medium text-[var(--ink-muted)] tabular-nums">
                  {activeRace.distance}m
                </span>
              </div>

              <div className="flex items-center gap-2 text-xs">
                {activeRace.settled ? (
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

            {/* Sportsbet-Inspired Formline Top 4 Rated Card */}
            {topFourRunners.length > 0 && (
              <div className="mt-3 overflow-hidden rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]">
                {/* Header Row: Formline Top 4 | Selections: X-Y-Z-W */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface)] px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span className="h-3.5 w-1 rounded-full bg-[#E05A2B]" aria-hidden="true" />
                    <span className="text-xs font-bold uppercase tracking-wider text-[var(--rated-text)]">
                      Formline Top 4
                    </span>
                  </div>
                  <span className="font-display text-sm font-bold tracking-wide text-[var(--ink)] tabular-nums">
                    Selections: {topFourSelectionsStr}
                  </span>
                </div>

                {/* Compact Deterministic Race Context Note */}
                {raceContextNote && (
                  <p className="border-b border-[var(--hairline)] px-3 py-2 text-xs leading-snug text-[var(--ink-muted)]">
                    {raceContextNote}
                  </p>
                )}

                {/* Runner | Win Column Header */}
                <div className="flex items-center justify-between border-b border-[var(--hairline)] px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  <span>Runner</span>
                  <span>Win</span>
                </div>

                {/* Top 4 Rows */}
                <div className="divide-y divide-[var(--hairline)] bg-[var(--surface)]">
                  {topFourRunners.map((runner, idx) => {
                    const isTopOne = idx === 0;
                    const noVigEdge = noVigEdges.get(runner.runner_number) ?? null;
                    const finishPos = finishPosByRunner.get(runner.runner_number);
                    const spRaw =
                      activeRace.final_sp_by_runner?.[String(runner.runner_number)] ??
                      activeRace.final_sp_by_runner?.[runner.runner_number as unknown as string];
                    const spVal =
                      activeRace.settled && typeof spRaw === 'number' && spRaw > 1 ? spRaw : null;
                    const blurb = buildRunnerSelectionBlurb(runner, {
                      trackCondition: activeRace.track_condition || activeMeeting.track_condition,
                    });
                    const compositeInt = getDisplayCompositeScore(runner);
                    const isSkippedTop = Boolean(
                      isTopOne && winSel && winSel.runner_number === runner.runner_number && winSel.skipped
                    );

                    return (
                      <div
                        key={runner.runner_number}
                        role="button"
                        tabIndex={0}
                        onClick={() => setDrawerRunner(runner)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            setDrawerRunner(runner);
                          }
                        }}
                        className={`group cursor-pointer px-3 py-2.5 transition hover:bg-[var(--surface-subtle)] focus:bg-[var(--surface-subtle)] focus:outline-none ${
                          isTopOne ? 'border-l-[3px] border-l-[#E05A2B] pl-[9px]' : ''
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2.5">
                          {/* Left: Uniform 30x30 Silk + Tab No, Name, Barrier + Top Pick & Rating pills */}
                          <div className="flex min-w-0 items-center gap-2.5">
                            <JockeySilk
                              runnerName={runner.name}
                              runnerNumber={runner.runner_number}
                              silkUrl={runner.silk_url}
                              size={30}
                            />
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-sm font-bold text-[var(--ink)] group-hover:text-[var(--rated-text)]">
                                  {runner.runner_number}. {runner.name}{' '}
                                  <span className="font-normal text-[var(--ink-muted)] tabular-nums">
                                    ({runner.barrier})
                                  </span>
                                </span>
                                {isTopOne && (
                                  <span className="shrink-0 rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-white">
                                    Top Pick
                                  </span>
                                )}
                                {isSkippedTop && winSel && (
                                  <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--ink-muted)]">
                                    {formatSkipLabel(winSel.skip_reason, winSel.skip_badge)}
                                  </span>
                                )}
                                <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--ink-muted)] tabular-nums">
                                  Rating {compositeInt}/100
                                </span>
                                {finishPos && finishPos <= 4 && (
                                  <span
                                    className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums ${
                                      finishPos === 1
                                        ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                        : 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                    }`}
                                  >
                                    {finishPos === 1 ? '1st' : finishPos === 2 ? '2nd' : finishPos === 3 ? '3rd' : '4th'}
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>

                          {/* Right: Bold Market Win Pill (+ SP when settled) + Secondary Rated & vs. No-Vig line */}
                          <div className="shrink-0 text-right tabular-nums">
                            <div className="flex items-center justify-end gap-1.5">
                              {spVal !== null && (
                                <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                                  SP ${spVal.toFixed(2)}
                                </span>
                              )}
                              <span className="font-display inline-flex min-w-[54px] items-center justify-center rounded bg-[var(--market-pill)] px-2 py-1 text-[14px] font-bold leading-none text-[var(--ink)] sm:min-w-[60px] sm:text-base">
                                {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                              </span>
                            </div>
                            <div className="mt-1 flex flex-wrap items-center justify-end gap-x-1.5 gap-y-0.5 text-[11px] leading-tight text-[var(--ink-muted)]">
                              <span>
                                Rated{' '}
                                <strong className="font-semibold text-[var(--rated-text)]">
                                  ${runner.rated_price.toFixed(2)}
                                </strong>
                              </span>
                              {noVigEdge && (
                                <span
                                  title={`100% no-vig fair market price ($${noVigEdge.fairOdds.toFixed(2)})`}
                                  className="text-[10.5px] text-[var(--ink-muted)]"
                                >
                                  · Fair ${noVigEdge.fairOdds.toFixed(2)}
                                </span>
                              )}
                              {noVigEdge?.isModelLean && (
                                <span
                                  title={`Model lean vs. 100% no-vig market (fair $${noVigEdge.fairOdds.toFixed(2)}) — not a retail +EV bet`}
                                  className="rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-1 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--rated-text)]"
                                >
                                  +{noVigEdge.edgePct.toFixed(1)}% vs. fair
                                </span>
                              )}
                            </div>
                          </div>
                        </div>

                        {/* 2–4 sentence Sportsbet-style racing blurb (clean wrapping on desktop & mobile) */}
                        <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-muted)] sm:pl-[40px]">
                          {blurb}
                        </p>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Official Top 4 Strip */}
            {activeRace.results && activeRace.results.length > 0 && (
              <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-xs text-[var(--ink-muted)] tabular-nums sm:gap-2">
                <span className="font-semibold text-[var(--pos)]">Official:</span>
                {activeRace.results.slice(0, 4).map((res) => (
                  <span
                    key={`${res.position}-${res.runner_number}`}
                    className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-0.5 text-[var(--ink)]"
                  >
                    <strong className="text-[var(--rated-text)]">
                      {res.position === 1 ? '1st' : res.position === 2 ? '2nd' : res.position === 3 ? '3rd' : '4th'}
                    </strong>{' '}
                    #{res.runner_number} {res.name}
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* Runner Column Header Strip */}
          <div className="flex items-center justify-between border-b border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)] sm:px-4">
            <div className="flex items-center gap-2.5 sm:gap-3">
              <span>Runner ({displayedRunners.length})</span>
              <div className="inline-flex rounded border border-[var(--hairline)] bg-[var(--surface)] p-0.5 text-[10px] font-semibold normal-case tracking-normal">
                <button
                  type="button"
                  onClick={() => setRunnerSort('rating')}
                  className={`rounded px-1.5 py-0.5 transition ${
                    runnerSort === 'rating'
                      ? 'bg-[var(--brand-petrol-btn)] text-white'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  Rated
                </button>
                <button
                  type="button"
                  onClick={() => setRunnerSort('number')}
                  className={`rounded px-1.5 py-0.5 transition ${
                    runnerSort === 'number'
                      ? 'bg-[var(--brand-petrol-btn)] text-white'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  No.
                </button>
              </div>
            </div>
            <div className="flex items-center gap-1 sm:gap-2 sm:pr-5">
              <span className="w-[54px] text-center sm:w-[66px]">Market</span>
              <span className="w-[54px] text-center sm:w-[66px]">Rated</span>
            </div>
          </div>

          {/* Dense Flat Horizontal Runner Rows Separated by 1px Hairlines */}
          <div className="divide-y divide-[var(--hairline)]">
            {displayedRunners.map((runner) => {
              const isTopPick = Boolean(winSel && winSel.runner_number === runner.runner_number);
              const noVigEdge = noVigEdges.get(runner.runner_number) ?? null;
              const tag = getRunnerSingleTag(runner, winSel, noVigEdge);
              const formStr = formatFormString(runner.last_twenty_starts);
              const finishPos = finishPosByRunner.get(runner.runner_number);

              return (
                <div
                  key={runner.runner_number}
                  role="button"
                  tabIndex={0}
                  onClick={() => setDrawerRunner(runner)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setDrawerRunner(runner);
                    }
                  }}
                  className={`group flex cursor-pointer items-center justify-between gap-2 px-3 py-2.5 transition hover:bg-[var(--surface-subtle)] focus:bg-[var(--surface-subtle)] focus:outline-none sm:gap-3 sm:px-4 ${
                    isTopPick
                      ? 'border-l-[3px] border-l-[var(--accent-bar)] pl-[9px] sm:pl-[13px]'
                      : ''
                  }`}
                >
                  {/* Left: Saddlecloth + JockeySilk + Horse Details */}
                  <div className="flex min-w-0 items-center gap-2 sm:gap-3">
                    <span
                      className={`font-display inline-flex h-7 w-6 shrink-0 items-center justify-center rounded text-sm font-bold tabular-nums sm:w-7 ${
                        isTopPick
                          ? 'bg-[var(--brand-petrol-btn)] text-white'
                          : 'bg-[var(--market-pill)] text-[var(--ink)]'
                      }`}
                    >
                      {runner.runner_number}
                    </span>

                    <JockeySilk
                      runnerName={runner.name}
                      runnerNumber={runner.runner_number}
                      silkUrl={runner.silk_url}
                      size={30}
                    />

                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-bold text-[var(--ink)] group-hover:text-[var(--rated-text)]">
                          {runner.name}
                        </span>
                        <span className="text-xs text-[var(--ink-muted)] tabular-nums">({runner.barrier})</span>
                        {finishPos && finishPos <= 4 && (
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums ${
                              finishPos === 1
                                ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                : 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                            }`}
                          >
                            {finishPos === 1 ? '1st' : finishPos === 2 ? '2nd' : finishPos === 3 ? '3rd' : '4th'}
                          </span>
                        )}
                        {tag && renderQuietTag(tag)}
                      </div>

                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[var(--ink-muted)]">
                        <span className="truncate">
                          <span className="font-medium text-[var(--ink)]/90">{runner.jockey || 'TBC'}</span>
                          {runner.trainer ? ` · ${runner.trainer}` : ''}
                        </span>
                        <span className="tabular-nums">
                          {runner.weight_carried.toFixed(1)}kg
                          {runner.apprentice_claim_kg > 0 ? ` (-${runner.apprentice_claim_kg}kg)` : ''}
                        </span>
                        {formStr && (
                          <span className="font-mono text-[11px] tracking-tight text-[var(--ink-muted)]">
                            {formStr}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Right: Market Move Tick + Fixed-Width Market & Rated Odds Cells */}
                  <div className="flex shrink-0 items-center gap-1 sm:gap-2">
                    <MarketMoveTick
                      direction={runner.market_fluc?.direction}
                      pct={runner.market_fluc?.fluc_pct}
                    />

                    <div
                      className="font-display flex h-9 w-[54px] items-center justify-center rounded bg-[var(--market-pill)] text-[14px] font-bold text-[var(--ink)] tabular-nums sm:w-[66px] sm:text-base"
                      title="Live Market Odds"
                    >
                      {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                    </div>

                    <div
                      className="font-display flex h-9 w-[54px] items-center justify-center rounded border-[1.5px] border-[var(--rated-border)] bg-[var(--rated-bg)] text-[14px] font-bold text-[var(--rated-text)] tabular-nums sm:w-[66px] sm:text-base"
                      title={
                        noVigEdge
                          ? `Formline Rated Price · ${noVigEdge.edgePct > 0 ? '+' : ''}${noVigEdge.edgePct.toFixed(1)}% vs. 100% fair ($${noVigEdge.fairOdds.toFixed(2)})`
                          : 'Formline Rated Price'
                      }
                    >
                      ${runner.rated_price.toFixed(2)}
                    </div>

                    <ChevronRight className="hidden h-4 w-4 text-[var(--ink-muted)]/45 transition group-hover:text-[var(--rated-text)] sm:block" />
                  </div>
                </div>
              );
            })}
          </div>

          {/* Quiet Secondary Tracked Exotics Toggle (Hidden by Default) */}
          {hasAnyExoticsOrQuaddie && (
            <div className="border-t border-[var(--hairline)] bg-[var(--surface-band)]">
              <button
                type="button"
                onClick={() => setShowTrackedExotics((v) => !v)}
                className="flex w-full items-center justify-between px-3 py-2.5 text-left text-xs font-semibold text-[var(--ink-muted)] transition hover:text-[var(--ink)] sm:px-4"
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
                <div className="divide-y divide-[var(--hairline)] border-t border-[var(--hairline)] bg-[var(--surface)] px-3 sm:px-4">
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

      {/* Slide-over Form Breakdown Drawer */}
      <RunnerAuditDrawer
        runner={drawerRunner}
        race={activeRace}
        onClose={() => setDrawerRunner(null)}
      />
    </div>
  );
}
