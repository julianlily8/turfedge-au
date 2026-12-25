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
  onManualRaceAdded: (race: RaceDoc) => void;
  onOpenRatingsHelp?: () => void;
}

function renderQuietTag(tag: RunnerSingleTag) {
  if (tag.tone === 'value') {
    return (
      <span className="shrink-0 rounded border border-[#E05A2B] bg-[#FFF2EC] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[#C2461B]">
        {tag.label}
      </span>
    );
  }
  if (tag.tone === 'firming') {
    return (
      <span className="shrink-0 rounded border border-[#147D55]/30 bg-[#ECFDF5] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[#147D55]">
        {tag.label}
      </span>
    );
  }
  if (tag.tone === 'stewards') {
    return (
      <span className="shrink-0 rounded border border-[#0D3B4C]/25 bg-[#F2F5F7] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[#0D3B4C]">
        {tag.label}
      </span>
    );
  }
  return (
    <span className="shrink-0 rounded border border-[#DDE4E9] bg-[#EEF2F4] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[#52646D]">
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
        className="inline-block w-3 text-center text-[9px] font-bold text-[#147D55]"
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
        className="inline-block w-3 text-center text-[9px] font-bold text-[#C0392B]"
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
      <div className="rounded-lg border border-[#DDE4E9] bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DDE4E9] px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2">
              <label htmlFor="racecard-date" className="text-xs font-semibold text-[#52646D]">
                Date
              </label>
              <select
                id="racecard-date"
                value={selectedDate}
                onChange={(e) => onDateChange(e.target.value)}
                className="rounded-md border border-[#DDE4E9] bg-[#F2F5F7] px-2.5 py-1 text-xs font-semibold text-[#112027] tabular-nums focus:border-[#0D3B4C] focus:bg-white focus:outline-none"
              >
                {dates.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>

            <div className="inline-flex rounded-md border border-[#DDE4E9] bg-[#F2F5F7] p-0.5 text-xs">
              {(['All', 'Metro', 'Provincial', 'Country Feature'] as const).map((t) => {
                const active = tierFilter === t;
                const short = t === 'Country Feature' ? 'Feature' : t;
                return (
                  <button
                    key={t}
                    type="button"
                    onClick={() => setTierFilter(t)}
                    className={`rounded px-2.5 py-1 font-semibold transition ${
                      active ? 'bg-[#0D3B4C] text-white' : 'text-[#52646D] hover:text-[#112027]'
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
            className="inline-flex items-center gap-1.5 rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1 text-xs font-semibold text-[#52646D] transition hover:border-[#0D3B4C]/40 hover:text-[#112027]"
          >
            <Upload className="h-3.5 w-3.5 text-[#0D3B4C]" />
            {showDropzone ? 'Close Upload' : 'Upload Card'}
          </button>
        </div>

        {/* Clean Meeting Selector Strip */}
        {filteredMeetings.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 px-4 py-2.5">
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
                  className={`inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-xs transition ${
                    isSelected
                      ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                      : 'border-[#DDE4E9] bg-[#F2F5F7]/70 text-[#112027] hover:border-[#0D3B4C]/40 hover:bg-white'
                  }`}
                >
                  <span className="font-display text-sm font-bold tracking-wide">
                    {m.display_name}
                  </span>
                  <span
                    className={`text-[11px] font-medium tabular-nums ${
                      isSelected ? 'text-white/80' : 'text-[#52646D]'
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

      {!activeRace || !activeMeeting ? (
        <div className="rounded-lg border border-[#DDE4E9] bg-white px-6 py-12 text-center">
          <p className="text-sm font-semibold text-[#112027]">No racecards available for this date.</p>
          <p className="mt-1 text-xs text-[#52646D]">
            Australian cards publish each morning, or use Upload Card above to rate a custom race.
          </p>
        </div>
      ) : (
        /* Unified Flat Racecard Surface (Meeting Strip + R1-R10 Tabs + Dense Runner Rows) */
        <div className="overflow-hidden rounded-lg border border-[#DDE4E9] bg-white">
          {/* Meeting Strip: Track, State, Plain-English Track Rating & Rail, Compact Weather */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#DDE4E9] px-4 py-3.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="font-display text-2xl font-extrabold uppercase tracking-wide text-[#112027]">
                {activeMeeting.display_name}
              </h1>
              <span className="rounded bg-[#0D3B4C] px-1.5 py-0.5 text-[11px] font-bold uppercase tracking-wider text-white">
                {activeMeeting.state}
              </span>
              <span className="text-xs font-medium text-[#52646D]">
                {formatTrackCondition(activeRace.track_condition || activeMeeting.track_condition)} ·{' '}
                {formatRailPosition(activeRace.rail_position || activeMeeting.rail_position)}
              </span>
            </div>

            <WindCompass weather={activeRace.weather || activeMeeting.weather} />
          </div>

          {/* Horizontal R1–R10 Race Tabs with Thin #E05A2B Active Bottom Bar & Quiet Status Dot */}
          <div className="overflow-x-auto border-b border-[#DDE4E9] bg-[#F2F5F7]/65">
            <div className="flex min-w-max items-stretch px-2" role="tablist" aria-label="Races">
              {meetingRaces.map((r) => {
                const isSelected = activeRace.race_id === r.race_id;
                const statusLower = (r.status || '').toLowerCase();
                const isAbandoned = statusLower === 'abandoned';
                const isSettled = Boolean(r.settled);
                const isSkipped = Boolean(r.win_selection?.skipped);
                const isValuePlay = Boolean(r.win_selection?.is_value_overlay && !isSkipped);

                let dotColor = '';
                let dotTitle = '';
                if (isAbandoned) {
                  dotColor = 'bg-[#C0392B]';
                  dotTitle = 'Abandoned';
                } else if (isSettled) {
                  dotColor = 'bg-[#147D55]';
                  dotTitle = 'Resulted';
                } else if (isSkipped) {
                  dotColor = 'bg-[#94A3B8]';
                  dotTitle = formatSkipLabel(r.win_selection?.skip_reason, r.win_selection?.skip_badge);
                } else if (isValuePlay) {
                  dotColor = 'bg-[#E05A2B]';
                  dotTitle = 'Value Play';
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
                    className={`relative flex items-center gap-1.5 px-3.5 py-2.5 text-sm transition ${
                      isSelected
                        ? 'bg-white font-bold text-[#112027]'
                        : 'font-semibold text-[#52646D] hover:bg-white/60 hover:text-[#112027]'
                    }`}
                  >
                    <span className="font-display text-base font-bold tracking-wide tabular-nums">
                      R{r.race_number}
                    </span>
                    <span className="text-[11px] font-normal text-[#52646D] tabular-nums">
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
          <div className="border-b border-[#DDE4E9] px-4 py-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="font-display text-lg font-extrabold text-[#0D3B4C] tabular-nums">
                  R{activeRace.race_number}
                </span>
                <h2 className="text-sm font-bold text-[#112027] sm:text-base">{activeRace.name}</h2>
                <span className="text-xs font-medium text-[#52646D] tabular-nums">
                  {activeRace.distance}m
                </span>
              </div>

              <div className="flex items-center gap-2 text-xs">
                {activeRace.settled ? (
                  <span className="rounded border border-[#147D55]/30 bg-[#ECFDF5] px-2 py-0.5 text-[11px] font-semibold text-[#147D55]">
                    Resulted
                  </span>
                ) : (activeRace.status || '').toLowerCase() === 'abandoned' ? (
                  <span className="rounded border border-[#C0392B]/30 bg-[#FEF2F2] px-2 py-0.5 text-[11px] font-semibold text-[#C0392B]">
                    Abandoned
                  </span>
                ) : (
                  <span className="rounded border border-[#DDE4E9] bg-[#F2F5F7] px-2 py-0.5 text-[11px] font-semibold text-[#52646D]">
                    Open
                  </span>
                )}
                {onOpenRatingsHelp && (
                  <button
                    type="button"
                    onClick={onOpenRatingsHelp}
                    className="text-[11px] font-medium text-[#52646D] underline-offset-2 hover:text-[#0D3B4C] hover:underline"
                  >
                    How ratings work
                  </button>
                )}
              </div>
            </div>

            {/* Quiet Top Pick Strip (Single Flat Line — Zero Nested Cards) */}
            {winSel && (
              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#DDE4E9] bg-[#F2F5F7]/70 px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold uppercase tracking-wider text-[10px] text-[#0D3B4C]">
                    Top Pick
                  </span>
                  <span className="font-bold text-[#112027]">
                    #{winSel.runner_number} {winSel.name}
                  </span>
                  {winSel.skipped ? (
                    <span className="rounded border border-[#DDE4E9] bg-[#EEF2F4] px-1.5 py-0.5 text-[10px] font-semibold text-[#52646D]">
                      {formatSkipLabel(winSel.skip_reason, winSel.skip_badge)}
                    </span>
                  ) : winSel.is_value_overlay ? (
                    <span className="rounded border border-[#E05A2B] bg-[#FFF2EC] px-1.5 py-0.5 text-[10px] font-semibold text-[#C2461B]">
                      Value Play
                    </span>
                  ) : null}
                </div>
                <div className="flex items-center gap-3 text-xs tabular-nums">
                  <span className="text-[#52646D]">
                    Market{' '}
                    <strong className="text-[#112027]">
                      {winSel.live_price > 0 ? `$${winSel.live_price.toFixed(2)}` : '—'}
                    </strong>
                  </span>
                  <span className="text-[#52646D]">
                    Rated{' '}
                    <strong className={winSel.is_value_overlay && !winSel.skipped ? 'text-[#C2461B]' : 'text-[#0D3B4C]'}>
                      ${winSel.rated_price.toFixed(2)}
                    </strong>
                  </span>
                </div>
              </div>
            )}

            {/* Official Top 4 Strip (when race has finished) */}
            {activeRace.results && activeRace.results.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-[#52646D] tabular-nums">
                <span className="font-semibold text-[#147D55]">Official:</span>
                {activeRace.results.slice(0, 4).map((res) => (
                  <span
                    key={`${res.position}-${res.runner_number}`}
                    className="rounded border border-[#DDE4E9] bg-white px-2 py-0.5 text-[#112027]"
                  >
                    <strong className="text-[#0D3B4C]">
                      {res.position === 1 ? '1st' : res.position === 2 ? '2nd' : res.position === 3 ? '3rd' : '4th'}
                    </strong>{' '}
                    #{res.runner_number} {res.name}
                  </span>
                ))}
              </div>
            )}

            {/* Subtle Track Pattern Note */}
            {activeRace.meeting_bias?.summary &&
              !activeRace.meeting_bias.summary.toLowerCase().includes('no earlier settled races') && (
                <p className="mt-2 text-[11px] text-[#52646D]">
                  <strong className="font-semibold text-[#112027]">Track pattern:</strong>{' '}
                  {activeRace.meeting_bias.summary}
                </p>
              )}
          </div>

          {/* Runner Column Header Strip */}
          <div className="flex items-center justify-between border-b border-[#DDE4E9] bg-[#F2F5F7]/50 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">
            <div className="flex items-center gap-3">
              <span>Runner ({displayedRunners.length})</span>
              <div className="inline-flex rounded border border-[#DDE4E9] bg-white p-0.5 text-[10px] font-semibold normal-case tracking-normal">
                <button
                  type="button"
                  onClick={() => setRunnerSort('rating')}
                  className={`rounded px-1.5 py-0.5 transition ${
                    runnerSort === 'rating' ? 'bg-[#0D3B4C] text-white' : 'text-[#52646D] hover:text-[#112027]'
                  }`}
                >
                  Rated
                </button>
                <button
                  type="button"
                  onClick={() => setRunnerSort('number')}
                  className={`rounded px-1.5 py-0.5 transition ${
                    runnerSort === 'number' ? 'bg-[#0D3B4C] text-white' : 'text-[#52646D] hover:text-[#112027]'
                  }`}
                >
                  No.
                </button>
              </div>
            </div>
            <div className="flex items-center gap-2 pr-5">
              <span className="w-[66px] text-center">Market</span>
              <span className="w-[66px] text-center">Rated</span>
            </div>
          </div>

          {/* Dense Flat Horizontal Runner Rows Separated by 1px #DDE4E9 Hairlines */}
          <div className="divide-y divide-[#DDE4E9]">
            {displayedRunners.map((runner) => {
              const isTopPick = Boolean(winSel && winSel.runner_number === runner.runner_number);
              const isValue = Boolean(
                runner.is_value_overlay &&
                  runner.live_win >= 1.5 &&
                  runner.live_win <= 15 &&
                  !(isTopPick && winSel?.skipped)
              );
              const tag = getRunnerSingleTag(runner, winSel);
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
                  className={`group flex cursor-pointer items-center justify-between gap-3 px-4 py-2.5 transition hover:bg-[#F7FAFC] focus:bg-[#F7FAFC] focus:outline-none ${
                    isTopPick ? 'border-l-[3px] border-l-[#0D3B4C] pl-[13px]' : ''
                  }`}
                >
                  {/* Left: Saddlecloth + JockeySilk + Horse Details */}
                  <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
                    <span
                      className={`font-display inline-flex h-7 w-7 shrink-0 items-center justify-center rounded text-sm font-bold tabular-nums ${
                        isTopPick
                          ? 'bg-[#0D3B4C] text-white'
                          : 'bg-[#EEF2F4] text-[#112027]'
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
                        <span className="truncate text-sm font-bold text-[#112027] group-hover:text-[#0D3B4C]">
                          {runner.name}
                        </span>
                        <span className="text-xs text-[#52646D] tabular-nums">({runner.barrier})</span>
                        {finishPos && finishPos <= 4 && (
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums ${
                              finishPos === 1
                                ? 'bg-[#ECFDF5] text-[#147D55]'
                                : 'bg-[#EEF2F4] text-[#52646D]'
                            }`}
                          >
                            {finishPos === 1 ? '1st' : finishPos === 2 ? '2nd' : finishPos === 3 ? '3rd' : '4th'}
                          </span>
                        )}
                        {tag && renderQuietTag(tag)}
                      </div>

                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[#52646D]">
                        <span className="truncate">
                          <span className="font-medium text-[#112027]/85">{runner.jockey || 'TBC'}</span>
                          {runner.trainer ? ` · ${runner.trainer}` : ''}
                        </span>
                        <span className="tabular-nums">
                          {runner.weight_carried.toFixed(1)}kg
                          {runner.apprentice_claim_kg > 0 ? ` (-${runner.apprentice_claim_kg}kg)` : ''}
                        </span>
                        {formStr && (
                          <span className="font-mono text-[11px] tracking-tight text-[#52646D]">
                            {formStr}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Right: Market Move Tick + Fixed-Width Market & Rated Odds Cells */}
                  <div className="flex shrink-0 items-center gap-2">
                    <MarketMoveTick
                      direction={runner.market_fluc?.direction}
                      pct={runner.market_fluc?.fluc_pct}
                    />

                    <div
                      className="font-display flex h-9 w-[66px] items-center justify-center rounded bg-[#EEF2F4] text-base font-bold text-[#112027] tabular-nums"
                      title="Live Market Odds"
                    >
                      {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                    </div>

                    <div
                      className={`font-display flex h-9 w-[66px] items-center justify-center rounded border-[1.5px] text-base font-bold tabular-nums ${
                        isValue
                          ? 'border-[#E05A2B] bg-[#FFF2EC] text-[#C2461B]'
                          : 'border-[#0D3B4C] bg-white text-[#0D3B4C]'
                      }`}
                      title={isValue ? 'Value Play — Market longer than Rated' : 'Formline Rated Price'}
                    >
                      ${runner.rated_price.toFixed(2)}
                    </div>

                    <ChevronRight className="h-4 w-4 text-[#CBD5DC] transition group-hover:text-[#0D3B4C]" />
                  </div>
                </div>
              );
            })}
          </div>

          {/* Quiet Secondary Tracked Exotics Toggle (Hidden by Default) */}
          {hasAnyExoticsOrQuaddie && (
            <div className="border-t border-[#DDE4E9] bg-[#F2F5F7]/45">
              <button
                type="button"
                onClick={() => setShowTrackedExotics((v) => !v)}
                className="flex w-full items-center justify-between px-4 py-2.5 text-left text-xs font-semibold text-[#52646D] transition hover:text-[#112027]"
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
                <div className="divide-y divide-[#DDE4E9] border-t border-[#DDE4E9] bg-white px-4">
                  {(['exacta', 'trifecta', 'first4'] as const).map((k) => {
                    const ex = activeRace.exotics?.[k];
                    if (!ex) return null;
                    return (
                      <div key={k} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="w-16 font-semibold text-[#112027]">{ex.type}</span>
                          {ex.skipped ? (
                            <span className="rounded border border-[#DDE4E9] bg-[#EEF2F4] px-1.5 py-0.5 text-[10px] font-semibold text-[#52646D]">
                              Skipped
                            </span>
                          ) : (
                            <span className="font-mono font-semibold text-[#0D3B4C]">{ex.display}</span>
                          )}
                        </div>
                        <span className="text-[11px] text-[#52646D] tabular-nums">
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
                        <span className="w-16 font-semibold text-[#112027]">Quaddie</span>
                        <span className="font-mono font-semibold text-[#0D3B4C]">
                          {activeMeeting.quaddie_ticket.display}
                        </span>
                      </div>
                      <span className="text-[11px] text-[#52646D] tabular-nums">
                        R{activeMeeting.quaddie_ticket.quaddie_races.join('–R')} ·{' '}
                        {activeMeeting.quaddie_ticket.combinations} combos ·{' '}
                        {activeMeeting.quaddie_ticket.flexi_pct.toFixed(0)}% flexi
                      </span>
                    </div>
                  )}

                  {/* Legacy multis only shown when inspecting pre-2026-12-22 archived cards */}
                  {!isV12Race && (activeRace.srm_combos || []).length > 0 && (
                    <div className="py-2.5 text-xs text-[#52646D]">
                      <div className="mb-1.5 font-semibold text-[#112027]">Legacy Same Race Multis</div>
                      <div className="space-y-1">
                        {(activeRace.srm_combos || []).map((srm) => (
                          <div key={srm.leg_count} className="flex items-center justify-between gap-2">
                            <span>
                              {srm.label}: {srm.legs.map((l) => `#${l.runner_number} ${l.name}`).join(', ')}
                            </span>
                            <span className="tabular-nums font-semibold text-[#112027]">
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
