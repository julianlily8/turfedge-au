import { useMemo, useState } from 'react';
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Clock,
  Compass,
  Mic,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import {
  buildDailyBriefing,
  type BestLeansResult,
  type DayRecapSummary,
  type MarketMoversResult,
  type MeetingSnapshot,
  type NextToJumpItem,
} from '../lib/todayAnalytics';
import { V2_0_LIVE_START_DATE, type HistoryScope } from '../lib/historyScope';
import { normalizeApostropheCasing } from '../lib/plainLabels';
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';

export type TodayTierFilter = 'All' | 'Metro' | 'Provincial' | 'Country Feature';

export interface TodayViewProps {
  dates: string[];
  selectedDate: string;
  onDateChange: (d: string) => void;
  historyScope?: HistoryScope;
  onHistoryScopeChange?: (s: HistoryScope) => void;
  hiddenEarlierDatesCount?: number;
  tierFilter: TodayTierFilter;
  onTierFilterChange: (t: TodayTierFilter) => void;
  tierCounts: Record<TodayTierFilter, number>;
  loading: boolean;
  error: string | null;
  onRetry?: () => void;
  totalMeetings: number;
  upcomingCount: number;
  awaitingResult: NextToJumpItem[];
  resultedCount: number;
  abandonedCount: number;
  allMeetingsAreMain: boolean;
  nextToJump: NextToJumpItem[];
  bestLeans: BestLeansResult;
  includeLongshots: boolean;
  onToggleLongshots: () => void;
  mainTracksOnly: boolean;
  onToggleMainTracksOnly: () => void;
  movers: MarketMoversResult;
  meetingSnapshots: MeetingSnapshot[];
  dayRecap: DayRecapSummary;
  onJumpToRace: (meetingSlug: string, raceId: string, runnerNumber?: number) => void;
  onNavigateTab: (tab: 'upcoming' | 'profitability' | 'model') => void;
}

const TIER_PILLS: { key: TodayTierFilter; label: string }[] = [
  { key: 'All', label: 'All' },
  { key: 'Metro', label: 'Metro' },
  { key: 'Provincial', label: 'Provincial' },
  { key: 'Country Feature', label: 'Feature' },
];

export function DesktopTodayView({
  dates,
  selectedDate,
  onDateChange,
  historyScope = 'v2.0_live',
  onHistoryScopeChange,
  hiddenEarlierDatesCount = 0,
  tierFilter,
  onTierFilterChange,
  tierCounts,
  loading,
  error,
  onRetry,
  totalMeetings,
  upcomingCount,
  awaitingResult,
  resultedCount,
  abandonedCount,
  allMeetingsAreMain,
  nextToJump,
  bestLeans,
  includeLongshots,
  onToggleLongshots,
  mainTracksOnly,
  onToggleMainTracksOnly,
  movers,
  meetingSnapshots,
  dayRecap,
  onJumpToRace,
  onNavigateTab,
}: TodayViewProps) {
  const [moverMode, setMoverMode] = useState<'firmers' | 'drifters'>('firmers');
  const [showAllStandout, setShowAllStandout] = useState<boolean>(false);
  const [awaitingOpen, setAwaitingOpen] = useState<boolean>(false);
  const [expandedIntelSlugs, setExpandedIntelSlugs] = useState<Record<string, boolean>>({});

  const toggleMeetingIntel = (slug: string) => {
    setExpandedIntelSlugs((prev) => ({ ...prev, [slug]: !prev[slug] }));
  };

  const activeMovers = moverMode === 'firmers' ? movers.firmers : movers.drifters;
  const totalRaces = upcomingCount + awaitingResult.length + resultedCount;
  const isAllCompleted = !loading && upcomingCount === 0 && awaitingResult.length === 0 && resultedCount > 0;
  const totalStandout = bestLeans.totalVisibleCount;
  const visibleStandout = showAllStandout ? bestLeans.items : bestLeans.items.slice(0, 10);
  const standoutCountLabel =
    totalStandout > 10 && !showAllStandout
      ? `10 of ${totalStandout}`
      : `${totalStandout}`;
  const edgeTooltip = 'Our rated price vs. market odds after removing bookie margin';

  const briefing = useMemo(
    () =>
      buildDailyBriefing({
        totalMeetings,
        resultedCount,
        totalRaces,
        abandonedCount,
        upcomingCount,
        totalStandout,
        firmers: movers.firmers,
        meetingSnapshots,
      }),
    [
      totalMeetings,
      resultedCount,
      totalRaces,
      abandonedCount,
      upcomingCount,
      totalStandout,
      movers.firmers,
      meetingSnapshots,
    ]
  );

  return (
    <div className="space-y-3" data-testid="desktop-today-view">
      {/* Compact Day Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-2">
        <div className="flex flex-wrap items-center gap-2.5">
          <label className="inline-flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
            <span className="font-medium">Date</span>
            <select
              aria-label="Race date"
              value={selectedDate}
              onChange={(e) => onDateChange(e.target.value)}
              className="min-h-[38px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1 text-xs font-semibold text-[var(--ink)] focus:border-[#0D3B4C] focus:outline-none xl:min-h-[32px]"
            >
              {dates.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </label>

          {onHistoryScopeChange && (
            <HistoryScopeSelect
              value={historyScope}
              onChange={onHistoryScopeChange}
              showLabel
            />
          )}

          {historyScope === 'v2.0_live' && hiddenEarlierDatesCount > 0 && onHistoryScopeChange && (
            <button
              type="button"
              onClick={() => onHistoryScopeChange('v1.2_archived')}
              className="text-[11px] font-medium text-[var(--ink-muted)] underline decoration-dotted underline-offset-2 hover:text-[var(--ink)]"
            >
              +{hiddenEarlierDatesCount} earlier
            </button>
          )}

          {selectedDate < V2_0_LIVE_START_DATE && historyScope === 'all' && (
            <span
              data-testid="reassessed-date-pill"
              className="rounded bg-[var(--surface-band)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]"
            >
              Archived
            </span>
          )}
        </div>

        <div
          className="inline-flex rounded-md bg-[var(--surface-band)] p-0.5"
          role="group"
          aria-label="Meeting tier"
        >
          {TIER_PILLS.map((pill) => {
            const active = tierFilter === pill.key;
            const cnt = tierCounts[pill.key];
            return (
              <button
                key={pill.key}
                type="button"
                onClick={() => onTierFilterChange(pill.key)}
                className={`min-h-[38px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[30px] ${
                  active
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                {pill.label} ({cnt})
              </button>
            );
          })}
        </div>
      </div>

      {/* Light Tinted Scoreboard Rail + Equal Meeting Status Chips */}
      {totalRaces > 0 && (
        <div
          data-testid="daily-briefing-strip"
          className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface-band)] text-xs text-[var(--ink)] tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2">
            <span className="text-[10px] font-bold uppercase tracking-wider text-[var(--rated-text)]">
              Daily Briefing
            </span>
            <span className="h-3.5 w-px bg-[var(--hairline)]" aria-hidden="true" />
            <span className="font-bold text-[var(--ink)]">{briefing.meetingsText}</span>
            <span className="h-3.5 w-px bg-[var(--hairline)]" aria-hidden="true" />
            <span className="text-[var(--ink-muted)]">{briefing.progressText}</span>
            {briefing.standoutText && (
              <>
                <span className="h-3.5 w-px bg-[var(--hairline)]" aria-hidden="true" />
                <span className="font-semibold text-[var(--rated-text)]">{briefing.standoutText}</span>
              </>
            )}
            {briefing.topFirmer && (
              <>
                <span className="h-3.5 w-px bg-[var(--hairline)]" aria-hidden="true" />
                <button
                  type="button"
                  onClick={() =>
                    onJumpToRace(
                      briefing.topFirmer!.meetingSlug,
                      briefing.topFirmer!.raceId,
                      briefing.topFirmer!.runnerNumber
                    )
                  }
                  className="inline-flex items-center gap-1 text-left hover:underline"
                >
                  <span className="text-[var(--ink-muted)]">Top firmer:</span>
                  <span className="font-semibold text-[var(--ink)]">{briefing.topFirmer.label}</span>
                  <span className="font-bold text-[var(--pos)]">
                    +{Math.round(briefing.topFirmer.movePct)}%
                  </span>
                </button>
              </>
            )}
          </div>
          {briefing.meetingStatuses.length > 0 && (
            <div
              data-testid="daily-briefing-meeting-chips"
              className="flex flex-wrap items-center gap-1.5 border-t border-[var(--hairline)] bg-[var(--surface)]/75 px-4 py-1.5"
            >
              {briefing.meetingStatuses.map((ms) => (
                <button
                  key={ms.meetingSlug}
                  type="button"
                  onClick={() => onJumpToRace(ms.meetingSlug, ms.firstRaceId || '')}
                  className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] transition hover:border-[var(--rated-border)] ${
                    ms.hasBias
                      ? 'border-[var(--rated-border)]/45 bg-[var(--rated-bg)] text-[var(--ink)]'
                      : 'border-[var(--hairline)] bg-[var(--surface-band)]/70 text-[var(--ink-muted)]'
                  }`}
                >
                  <span className="font-semibold text-[var(--ink)]">{ms.displayName}</span>
                  <span aria-hidden="true" className="text-[var(--ink-muted)]">·</span>
                  <span className={ms.hasBias ? 'font-medium text-[var(--rated-text)]' : ''}>
                    {ms.statusLabel}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Legacy Scope Notice */}
      {historyScope === 'v1.0_legacy' && (
        <div
          data-testid="today-legacy-notice"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--hairline)] bg-[var(--surface-band)] px-3.5 py-2 text-xs text-[var(--ink-muted)]"
        >
          <span>
            <strong className="text-[var(--ink)]">Previous Model</strong> history scope is active — today&apos;s live raceday cards stay visible here; compare previous model outcomes on Results &amp; Model.
          </span>
          <button
            type="button"
            onClick={() => onNavigateTab('profitability')}
            className="shrink-0 font-semibold text-[var(--rated-text)] hover:underline"
          >
            View Legacy Results →
          </button>
        </div>
      )}

      {/* Error Recovery Banner */}
      {error && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--neg-border)] bg-[var(--neg-bg)] px-4 py-3 text-xs text-[var(--neg)]">
          <span className="font-medium">{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="min-h-[36px] rounded-md bg-[var(--brand-petrol-btn)] px-3.5 text-xs font-semibold text-white hover:bg-[var(--brand-petrol-hover)]"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {/* Loading Skeleton */}
      {loading && totalRaces === 0 ? (
        <div className="space-y-3">
          <div className="h-24 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
            <div className="h-72 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
            <div className="h-72 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          </div>
        </div>
      ) : !error && totalRaces === 0 ? (
        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-6 py-12 text-center">
          <p className="text-sm font-semibold text-[var(--ink)]">
            No qualifying racecards loaded for {selectedDate}
          </p>
          <p className="mt-1 text-xs text-[var(--ink-muted)]">
            Pick another race date above or explore settled history in Results &amp; Model.
          </p>
          <div className="mt-4 flex justify-center gap-2">
            <button
              type="button"
              onClick={() => onNavigateTab('profitability')}
              className="min-h-[40px] rounded-md bg-[var(--brand-petrol-btn)] px-4 text-xs font-semibold text-white"
            >
              View Results
            </button>
            <button
              type="button"
              onClick={() => onNavigateTab('model')}
              className="min-h-[40px] rounded-md bg-[var(--surface-band)] px-4 text-xs font-semibold text-[var(--ink)]"
            >
              Model Diagnostics
            </button>
          </div>
        </div>
      ) : (
        <>
          {/* ALL-COMPLETED DAY RECAP MODE (when 0 upcoming races remain) */}
          {isAllCompleted ? (
            <section
              data-testid="today-day-recap"
              className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-5"
            >
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--pos-bg)] px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide text-[var(--pos)]">
                    All Races Completed · {selectedDate}
                  </span>
                  <h2 className="mt-2 font-display text-2xl font-bold tracking-tight text-[var(--ink)]">
                    Raceday Recap — {dayRecap.resultedCount} Resulted Races
                  </h2>
                  <p className="mt-0.5 text-xs text-[var(--ink-muted)] tabular-nums">
                    Top Pick Winners: <strong className="text-[var(--ink)]">{dayRecap.topPickWins}/{dayRecap.topPickTotal}</strong> · Top-3 Placings:{' '}
                    <strong className="text-[var(--ink)]">{dayRecap.topPickPlaces}/{dayRecap.topPickTotal}</strong>
                    {dayRecap.abandonedCount > 0 ? ` · ${dayRecap.abandonedCount} abandoned` : ''}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onNavigateTab('profitability')}
                    className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md bg-[var(--brand-petrol-btn)] px-4 text-xs font-semibold text-white transition hover:bg-[var(--brand-petrol-hover)]"
                  >
                    Open Full Results
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onNavigateTab('model')}
                    className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md bg-[var(--surface-band)] px-4 text-xs font-semibold text-[var(--ink)] transition hover:bg-[var(--hairline)]/40"
                  >
                    Model Diagnostics
                  </button>
                </div>
              </div>

              <div className="mt-4 grid grid-cols-1 gap-3 border-t border-[var(--hairline)] pt-4 md:grid-cols-2">
                {dayRecap.biggestFirmingWinner && (
                  <button
                    type="button"
                    onClick={() =>
                      onJumpToRace(
                        dayRecap.biggestFirmingWinner!.meetingSlug,
                        dayRecap.biggestFirmingWinner!.raceId,
                        dayRecap.biggestFirmingWinner!.runnerNumber
                      )
                    }
                    className="rounded-md bg-[var(--pos-bg)]/60 p-3.5 text-left transition hover:bg-[var(--pos-bg)]"
                  >
                    <div
                      title="Implied-probability lift ((adj. open ÷ current) − 1) across all winners on the card, not limited to Top Picks"
                      className="text-[10px] font-bold uppercase tracking-wider text-[var(--pos)]"
                    >
                      Biggest Firming Winner (Field-Wide)
                    </div>
                    <div className="mt-1 text-sm font-bold text-[var(--ink)]">
                      #{dayRecap.biggestFirmingWinner.runnerNumber}{' '}
                      {normalizeApostropheCasing(dayRecap.biggestFirmingWinner.runnerName)}
                    </div>
                    <div className="mt-0.5 text-xs tabular-nums text-[var(--ink-muted)]">
                      {dayRecap.biggestFirmingWinner.meetingName} R{dayRecap.biggestFirmingWinner.raceNumber} · $
                      {dayRecap.biggestFirmingWinner.openingWin.toFixed(2)} → $
                      {dayRecap.biggestFirmingWinner.liveWin.toFixed(2)} (+
                      {Math.round(dayRecap.biggestFirmingWinner.movePct)}% chance lift)
                      {dayRecap.biggestFirmingWinner.sp
                        ? ` · SP $${dayRecap.biggestFirmingWinner.sp.toFixed(2)}`
                        : ''}
                    </div>
                  </button>
                )}

                {dayRecap.topFairHits.length > 0 && (
                  <div className="rounded-md bg-[var(--surface-band)]/70 p-3.5">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--rated-text)]">
                      Winning Standout Prices
                    </div>
                    <div className="mt-2 divide-y divide-[var(--hairline)]">
                      {dayRecap.topFairHits.map((hit) => (
                        <button
                          key={`${hit.raceId}-${hit.runnerNumber}`}
                          type="button"
                          onClick={() => onJumpToRace(hit.meetingSlug, hit.raceId, hit.runnerNumber)}
                          className="flex w-full items-center justify-between gap-2 py-1.5 text-left text-xs first:pt-0 last:pb-0 hover:underline"
                        >
                          <span className="truncate font-semibold text-[var(--ink)]">
                            #{hit.runnerNumber} {normalizeApostropheCasing(hit.runnerName)}{' '}
                            <span className="font-normal text-[var(--ink-muted)]">
                              ({hit.meetingName} R{hit.raceNumber})
                            </span>
                          </span>
                          <span className="shrink-0 font-bold tabular-nums text-[var(--pos)]">
                            +{Math.round(hit.edgePct)}% vs fair · {hit.sp ? `SP $${hit.sp.toFixed(2)}` : `$${hit.liveWin.toFixed(2)}`}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </section>
          ) : (
            <>
              {/* 1. NEXT UP — Slim Single-Row Horizontal Strip + Inline Awaiting Result Toggle */}
              <section className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] px-4 py-2.5">
                  <div className="flex items-center gap-2">
                    <Clock className="h-4 w-4 text-[var(--brand-coral)]" />
                    <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                      Next Up
                    </h2>
                    <InfoPopover
                      label="About Mkt, Rated and edge"
                      iconClassName="h-3.5 w-3.5"
                      content="Edge compares our Rated price against margin-removed market odds (bookie margin stripped out), so Rated can sit slightly above Mkt and still show +edge. Odds-on runners under $1.50 are excluded from edge badges."
                    />
                  </div>

                  <div className="flex items-center gap-3">
                    {awaitingResult.length > 0 && (
                      <button
                        type="button"
                        data-testid="awaiting-result-toggle"
                        aria-expanded={awaitingOpen}
                        onClick={() => setAwaitingOpen((v) => !v)}
                        className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--rated-text)] hover:underline"
                      >
                        <span>
                          {awaitingResult.length} awaiting result
                        </span>
                        {awaitingOpen ? (
                          <ChevronUp className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5" />
                        )}
                      </button>
                    )}
                    <span className="hidden text-[11px] text-[var(--ink-muted)] sm:inline">
                      Click any race to open card
                    </span>
                  </div>
                </div>

                {/* Inline Awaiting Result Drawer (only when toggled open) */}
                {awaitingResult.length > 0 && awaitingOpen && (
                  <div
                    data-testid="awaiting-result-strip"
                    className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 py-2 text-xs"
                  >
                    <span className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                      Recently jumped:
                    </span>
                    {awaitingResult.map((item) => (
                      <button
                        key={item.raceId}
                        type="button"
                        onClick={() => onJumpToRace(item.meetingSlug, item.raceId)}
                        className="inline-flex items-center gap-1.5 text-left hover:underline"
                      >
                        <span className="font-semibold text-[var(--ink)]">
                          {item.meetingName} R{item.raceNumber}
                        </span>
                        <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                          {item.countdown.label}
                        </span>
                        {item.topPick && (
                          <span className="text-[11px] text-[var(--ink-muted)]">
                            · #{item.topPick.runnerNumber} {normalizeApostropheCasing(item.topPick.name)}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}

                {nextToJump.length === 0 ? (
                  <div className="px-4 py-5 text-center text-xs text-[var(--ink-muted)]">
                    All remaining races for this date have jumped and are awaiting official results.
                  </div>
                ) : (
                  <div
                    data-testid="next-to-jump-grid"
                    className="flex overflow-x-auto divide-x divide-[var(--hairline)]"
                  >
                    {nextToJump.map((item) => {
                      const badgeClass =
                        item.countdown.urgency === 'imminent'
                          ? 'bg-[#E05A2B]/15 text-[var(--brand-coral-text)]'
                          : item.countdown.urgency === 'soon'
                          ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                          : 'bg-[var(--surface-band)] text-[var(--ink-muted)]';

                      return (
                        <button
                          key={item.raceId}
                          type="button"
                          onClick={() => onJumpToRace(item.meetingSlug, item.raceId)}
                          className="flex min-w-[238px] max-w-[288px] flex-1 shrink-0 flex-col justify-between text-left transition hover:bg-[var(--surface-band)]/40"
                        >
                          <div className="flex items-start justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)]/85 px-3.5 py-2">
                            <div className="min-w-0">
                              <div className="truncate text-xs font-bold text-[var(--ink)]">
                                {item.meetingName} R{item.raceNumber}
                              </div>
                              <div className="truncate text-[10.5px] text-[var(--ink-muted)]">
                                {item.state ? `${item.state} · ` : ''}
                                {item.distance}m · {item.trackCondition}
                              </div>
                            </div>
                            <span
                              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${badgeClass}`}
                            >
                              {item.countdown.label}
                            </span>
                          </div>

                          {item.topPick ? (
                            <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
                              <div className="flex min-w-0 items-center gap-2">
                                <JockeySilk
                                  runnerName={item.topPick.name}
                                  runnerNumber={item.topPick.runnerNumber}
                                  silkUrl={item.topPick.silkUrl}
                                  size={28}
                                />
                                <div className="min-w-0">
                                  <div className="truncate text-xs font-semibold text-[var(--ink)]">
                                    #{item.topPick.runnerNumber} {normalizeApostropheCasing(item.topPick.name)}
                                  </div>
                                  <div className="mt-0.5 flex flex-col text-[10px] leading-tight tabular-nums text-[var(--ink-muted)]">
                                    <span className="whitespace-nowrap">
                                      Mkt <strong className="font-semibold text-[var(--ink)]">${item.topPick.liveWin.toFixed(2)}</strong>
                                    </span>
                                    <span className="whitespace-nowrap">
                                      Rated ${item.topPick.ratedPrice.toFixed(2)}
                                    </span>
                                  </div>
                                </div>
                              </div>
                              {item.topPick.isNoOverlaySkipped ? (
                                <span
                                  data-testid="no-overlay-skipped-pill"
                                  title="No runner has positive no-vig edge within $1.50–$15.00"
                                  className="shrink-0 whitespace-nowrap rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                                >
                                  No overlay
                                </span>
                              ) : item.topPick.isModelLean && item.topPick.edgePct !== null ? (
                                <span
                                  title={edgeTooltip}
                                  className="shrink-0 whitespace-nowrap rounded bg-[var(--rated-bg)] px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-[var(--rated-text)]"
                                >
                                  +{Math.round(item.topPick.edgePct)}% edge
                                </span>
                              ) : item.topPick.isOddsOnSkipped ? (
                                <span
                                  data-testid="odds-on-skipped-pill"
                                  title="Under $1.50 odds-on floor — excluded from actionable edge badges"
                                  className="shrink-0 whitespace-nowrap rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink-muted)]"
                                >
                                  &lt;$1.50
                                </span>
                              ) : null}
                            </div>
                          ) : (
                            <div className="px-3.5 py-2.5 text-[11px] text-[var(--ink-muted)]">
                              {item.jumpTimeLabel}
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </section>

              {/* 2. STANDOUT PRICES + MARKET MOVERS — Side by Side with Hairline Rows */}
              <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2 lg:items-stretch">
                {/* Standout Prices */}
                <section
                  data-testid="standout-prices-card"
                  className="flex flex-col overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
                >
                  <div className="flex flex-col justify-between gap-2 border-b border-[var(--hairline)] px-4 py-3 lg:min-h-[86px]">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <Sparkles className="h-4 w-4 shrink-0 text-[var(--rated-text)]" />
                        <h2
                          data-testid="standout-prices-heading"
                          className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]"
                        >
                          Standout Prices ({standoutCountLabel})
                        </h2>
                        <InfoPopover
                          label="About Standout Prices edge"
                          iconClassName="h-3.5 w-3.5"
                          content="Edge compares our Rated price against margin-removed market odds (bookie margin stripped out), so Rated can exceed Mkt and still show +edge. Minimum $1.50 market odds."
                        />
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
                        Rated shorter than margin-removed market fair price ($1.50+)
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={onToggleMainTracksOnly}
                          aria-pressed={mainTracksOnly}
                          title={
                            allMeetingsAreMain
                              ? 'All meetings today are Main Tracks'
                              : 'Filter to Core 5 Main Tracks (VIC, NSW, QLD, SA, WA)'
                          }
                          className={`min-h-[30px] rounded-md px-2 text-[11px] font-semibold transition ${
                            mainTracksOnly
                              ? 'bg-[var(--brand-petrol-btn)] text-white'
                              : 'bg-[var(--surface-band)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                          }`}
                        >
                          Main Tracks{allMeetingsAreMain ? ' · All' : ''}
                        </button>
                        <button
                          type="button"
                          onClick={onToggleLongshots}
                          aria-pressed={includeLongshots}
                          data-testid="toggle-longshots"
                          className={`min-h-[30px] rounded-md px-2 text-[11px] font-semibold transition ${
                            includeLongshots
                              ? 'bg-[var(--brand-petrol-btn)] text-white'
                              : 'bg-[var(--surface-band)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                          }`}
                        >
                          $21+ Longshots ({bestLeans.hiddenLongshotCount})
                        </button>
                      </div>

                      {totalStandout > 10 && (
                        <button
                          type="button"
                          data-testid="standout-expand-btn"
                          onClick={() => setShowAllStandout((v) => !v)}
                          className="inline-flex min-h-[30px] items-center gap-0.5 rounded-md bg-[var(--surface-band)] px-2 text-[11px] font-semibold text-[var(--rated-text)] transition hover:bg-[var(--hairline)]/40"
                        >
                          {showAllStandout ? (
                            <>
                              Show top 10 <ChevronUp className="h-3 w-3" />
                            </>
                          ) : (
                            <>
                              Show all {totalStandout} <ChevronDown className="h-3 w-3" />
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="flex-1 divide-y divide-[var(--hairline)]" data-testid="best-leans-list">
                    {visibleStandout.length === 0 ? (
                      <div className="px-4 py-8 text-center text-xs text-[var(--ink-muted)]">
                        No upcoming runners are rated shorter than margin-removed fair odds under these filters.
                      </div>
                    ) : (
                      visibleStandout.map((item) => (
                        <button
                          key={`${item.raceId}-${item.runnerNumber}`}
                          type="button"
                          onClick={() =>
                            onJumpToRace(item.meetingSlug, item.raceId, item.runnerNumber)
                          }
                          className="flex min-h-[64px] w-full items-center justify-between gap-2.5 px-4 py-2 text-left transition hover:bg-[var(--surface-band)]/55"
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            <JockeySilk
                              runnerName={item.runnerName}
                              runnerNumber={item.runnerNumber}
                              silkUrl={item.silkUrl}
                              size={30}
                            />
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5 leading-tight">
                                <span className="truncate text-xs font-bold text-[var(--ink)]">
                                  #{item.runnerNumber} {normalizeApostropheCasing(item.runnerName)}
                                </span>
                                {item.isTopPick && (
                                  <span
                                    data-testid="standout-top-pick-pill"
                                    className="shrink-0 rounded bg-[#132936] px-1.5 py-0.5 text-[9px] font-bold uppercase leading-none text-white dark:bg-[var(--brand-coral)] dark:text-white"
                                  >
                                    Top Pick
                                  </span>
                                )}
                                {item.isLongshot && (
                                  <span className="shrink-0 rounded bg-[var(--surface-band)] px-1 py-0.5 text-[9px] font-semibold leading-none text-[var(--ink-muted)]">
                                    $21+
                                  </span>
                                )}
                              </div>
                              <div className="mt-0.5 truncate text-[11px] leading-tight text-[var(--ink-muted)]">
                                {item.meetingName} R{item.raceNumber}
                                {item.state ? ` · ${item.state}` : ''} · {item.jumpTimeLabel} · B{item.barrier}
                              </div>
                            </div>
                          </div>

                          <div className="flex shrink-0 items-center gap-2.5 tabular-nums">
                            <div className="text-right">
                              <div className="text-xs font-bold leading-tight text-[var(--ink)]">
                                ${item.liveWin.toFixed(2)}
                              </div>
                              <div className="mt-0.5 whitespace-nowrap text-[10px] leading-tight text-[var(--ink-muted)]">
                                Rated ${item.ratedPrice.toFixed(2)} · Fair ${item.fairOdds.toFixed(2)}
                              </div>
                            </div>
                            <span
                              title={edgeTooltip}
                              className="whitespace-nowrap rounded bg-[var(--rated-bg)] px-2 py-1 text-xs font-bold text-[var(--rated-text)]"
                            >
                              +{Math.round(item.edgePct)}% edge
                            </span>
                          </div>
                        </button>
                      ))
                    )}
                  </div>
                </section>

                {/* Market Movers (Firmers / Drifters) */}
                <section
                  data-testid="market-movers-card"
                  className="flex flex-col overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
                >
                  <div className="flex flex-col justify-between gap-2 border-b border-[var(--hairline)] px-4 py-3 lg:min-h-[86px]">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <TrendingUp className="h-4 w-4 shrink-0 text-[var(--pos)]" />
                        <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                          Market Movers
                        </h2>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
                        Open → now vs. our rated price
                      </p>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <div
                        className="inline-flex shrink-0 rounded-md bg-[var(--surface-band)] p-0.5"
                        role="tablist"
                        aria-label="Market mover direction"
                      >
                        <button
                          type="button"
                          role="tab"
                          aria-selected={moverMode === 'firmers'}
                          onClick={() => setMoverMode('firmers')}
                          className={`min-h-[28px] rounded px-2.5 text-xs font-semibold transition ${
                            moverMode === 'firmers'
                              ? 'bg-[var(--brand-petrol-btn)] text-white'
                              : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                          }`}
                        >
                          Firmers ({movers.firmers.length})
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={moverMode === 'drifters'}
                          onClick={() => setMoverMode('drifters')}
                          className={`min-h-[28px] rounded px-2.5 text-xs font-semibold transition ${
                            moverMode === 'drifters'
                              ? 'bg-[var(--brand-petrol-btn)] text-white'
                              : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                          }`}
                        >
                          Drifters ({movers.drifters.length})
                        </button>
                      </div>
                    </div>
                  </div>

                  <div className="flex-1 divide-y divide-[var(--hairline)]" data-testid="market-movers-list">
                    {activeMovers.length === 0 ? (
                      <div className="px-4 py-8 text-center text-xs text-[var(--ink-muted)]">
                        No big {moverMode} across upcoming races yet.
                      </div>
                    ) : (
                      activeMovers.map((m) => {
                        const isFirmer = m.direction === 'firmer';
                        const hasDedAdj = Boolean(
                          m.effectiveDeductionCents &&
                            m.effectiveDeductionCents > 0 &&
                            m.openingWinAdj &&
                            Math.abs(m.openingWin - m.openingWinAdj) >= 0.02
                        );
                        return (
                          <button
                            key={`${m.raceId}-${m.runnerNumber}`}
                            type="button"
                            onClick={() => onJumpToRace(m.meetingSlug, m.raceId, m.runnerNumber)}
                            className="flex min-h-[64px] w-full items-center justify-between gap-3 px-4 py-2 text-left transition hover:bg-[var(--surface-band)]/55"
                          >
                            <div className="flex min-w-0 flex-1 items-center gap-2.5">
                              <JockeySilk
                                runnerName={m.runnerName}
                                runnerNumber={m.runnerNumber}
                                silkUrl={m.silkUrl}
                                size={30}
                              />
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5 leading-tight">
                                  <span className="truncate text-xs font-bold text-[var(--ink)]">
                                    #{m.runnerNumber} {normalizeApostropheCasing(m.runnerName)}
                                  </span>
                                  {m.isTopPick && (
                                    <span
                                      data-testid="mover-top-pick-pill"
                                      className="shrink-0 rounded bg-[#132936] px-1.5 py-0.5 text-[9px] font-bold uppercase leading-none text-white dark:bg-[var(--brand-coral)] dark:text-white"
                                    >
                                      Top Pick
                                    </span>
                                  )}
                                </div>
                                <div className="mt-0.5 truncate text-[11px] leading-tight text-[var(--ink-muted)] tabular-nums">
                                  {m.meetingName} R{m.raceNumber}
                                  {m.state ? ` · ${m.state}` : ''} · Rated ${m.ratedPrice.toFixed(2)}
                                </div>
                              </div>
                            </div>

                            <div className="flex shrink-0 items-center gap-2 tabular-nums">
                              <div className="text-right text-xs leading-tight">
                                <div>
                                  <span className="text-[var(--ink-muted)]">
                                    ${m.openingWin.toFixed(2)}
                                    {hasDedAdj ? ` (adj. $${m.openingWinAdj!.toFixed(2)})` : ''} →{' '}
                                  </span>
                                  <span className="font-bold text-[var(--ink)]">
                                    ${m.liveWin.toFixed(2)}
                                  </span>
                                </div>
                                {m.effectiveDeductionCents && m.effectiveDeductionCents > 0 ? (
                                  <div className="mt-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
                                    {m.effectiveDeductionCents}¢ scr. ded. removed
                                  </div>
                                ) : null}
                              </div>
                              <span
                                title={
                                  isFirmer
                                    ? `Implied win chance rose ${Math.abs(Math.round(m.movePct))}% as odds shortened from $${m.openingWin.toFixed(2)} to $${m.liveWin.toFixed(2)}`
                                    : `Implied win chance fell ${Math.abs(Math.round(m.movePct))}% as odds drifted from $${m.openingWin.toFixed(2)} to $${m.liveWin.toFixed(2)}`
                                }
                                aria-label={
                                  isFirmer
                                    ? `Implied win chance rose ${Math.abs(Math.round(m.movePct))}% as odds shortened from $${m.openingWin.toFixed(2)} to $${m.liveWin.toFixed(2)}`
                                    : `Implied win chance fell ${Math.abs(Math.round(m.movePct))}% as odds drifted from $${m.openingWin.toFixed(2)} to $${m.liveWin.toFixed(2)}`
                                }
                                className={`inline-flex items-center gap-0.5 rounded px-1.5 py-1 text-xs font-bold ${
                                  isFirmer
                                    ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : 'bg-[var(--neg-bg)] text-[var(--neg)]'
                                }`}
                              >
                                {isFirmer ? (
                                  <ArrowUpRight className="h-3.5 w-3.5" />
                                ) : (
                                  <ArrowDownRight className="h-3.5 w-3.5" />
                                )}
                                {m.movePct > 0 ? '+' : ''}
                                {m.movePct.toFixed(0)}%
                              </span>
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>
                </section>
              </div>
            </>
          )}

          {/* 3. TRACKS & BIAS — Single Surface Panel with Flat Hairline Rows */}
          {meetingSnapshots.length > 0 && (
            <section className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
              <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)] px-4 py-2.5">
                <div className="flex items-center gap-2">
                  <Compass className="h-4 w-4 text-[var(--ink-muted)]" />
                  <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                    Tracks &amp; Bias
                  </h2>
                </div>
                <span className="text-[11px] text-[var(--ink-muted)]">
                  Click any track to open its card
                </span>
              </div>

              {/* Desktop / Laptop Flush Table */}
              {(() => {
                const hasAnyPreviewNotes = meetingSnapshots.some((ms) => ms.podcastMentions.length > 0);
                const gridColsClass = hasAnyPreviewNotes
                  ? 'grid-cols-[minmax(150px,1.15fr)_minmax(150px,1.05fr)_minmax(150px,1.05fr)_minmax(240px,2.2fr)_72px_104px]'
                  : 'grid-cols-[minmax(150px,1.15fr)_minmax(150px,1.05fr)_minmax(150px,1.05fr)_minmax(240px,2.4fr)_72px]';
                return (
              <div data-testid="tracks-bias-table" className="hidden lg:block">
                <div className={`grid ${gridColsClass} items-center gap-3 border-b border-[var(--hairline)] bg-[var(--surface-band)]/75 px-4 py-2 text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-muted)]`}>
                  <span>Meeting</span>
                  <span>Track &amp; Rail</span>
                  <span>Wind &amp; Temp</span>
                  <span>Track Pattern</span>
                  <span className="text-right">Status</span>
                  {hasAnyPreviewNotes && <span className="text-right">Preview</span>}
                </div>

                <div className="divide-y divide-[var(--hairline)]">
                  {meetingSnapshots.map((m) => {
                    const notesOpen = Boolean(expandedIntelSlugs[m.meetingSlug]);
                    return (
                      <div key={m.meetingSlug}>
                        <div
                          className={`grid ${gridColsClass} items-center gap-3 px-4 py-2.5 text-xs transition hover:bg-[var(--surface-band)]/55`}
                        >
                          <button
                            type="button"
                            onClick={() =>
                              onJumpToRace(
                                m.meetingSlug,
                                m.firstUpcomingRaceId || m.firstRaceId || ''
                              )
                            }
                            className="flex min-w-0 items-center gap-1.5 text-left hover:underline focus:outline-none"
                          >
                            <span className="font-display truncate text-sm font-bold text-[var(--ink)]">
                              {m.displayName}
                            </span>
                            {m.state && (
                              <span className="shrink-0 rounded bg-[#0D3B4C]/12 px-1.5 py-0.5 text-[9.5px] font-bold text-[#0D3B4C] dark:bg-sky-400/15 dark:text-sky-200">
                                {m.state}
                              </span>
                            )}
                          </button>

                          <div className="min-w-0 text-[11.5px] text-[var(--ink)]">
                            <span className="font-semibold">{m.trackCondition}</span>
                            <span className="text-[var(--ink-muted)]">
                              {' '}·{' '}
                              {m.railPosition.split(/(Pent:\s*[\d.]+)/i).map((part, idx) =>
                                /^Pent:\s*[\d.]+$/i.test(part) ? (
                                  <span key={idx} className="whitespace-nowrap">
                                    {part}
                                  </span>
                                ) : (
                                  part
                                )
                              )}
                            </span>
                          </div>

                          <div className="min-w-0 text-[11px] text-[var(--ink-muted)]">
                            <div>{m.weatherLine}</div>
                            {m.windEffect && (
                              <div className="truncate text-[10.5px]">{m.windEffect}</div>
                            )}
                          </div>

                          <div className="min-w-0 text-[11.5px] leading-snug text-[var(--ink)]">
                            {m.biasSummary ? (
                              m.biasSummary
                            ) : (
                              <span className="text-[var(--ink-muted)]">No pattern yet</span>
                            )}
                          </div>

                          <div className="text-right tabular-nums">
                            <span className="inline-block rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]">
                              {m.resultedCount}/{m.totalCount}
                            </span>
                          </div>

                          {hasAnyPreviewNotes && (
                          <div className="flex justify-end">
                            {m.podcastMentions.length > 0 ? (
                              <button
                                type="button"
                                aria-expanded={notesOpen}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  toggleMeetingIntel(m.meetingSlug);
                                }}
                                className="inline-flex min-h-[28px] items-center gap-1 rounded bg-[var(--surface-band)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink)] transition hover:bg-[var(--hairline)]/40"
                              >
                                <Mic className="h-3 w-3 text-[var(--brand-coral)]" />
                                <span>{m.podcastMentions.length}</span>
                                {notesOpen ? (
                                  <ChevronUp className="h-3 w-3 text-[var(--ink-muted)]" />
                                ) : (
                                  <ChevronDown className="h-3 w-3 text-[var(--ink-muted)]" />
                                )}
                              </button>
                            ) : (
                              <span className="text-[11px] text-[var(--ink-muted)]/60">—</span>
                            )}
                          </div>
                          )}
                        </div>

                        {notesOpen && m.podcastMentions.length > 0 && (
                          <div className="divide-y divide-[var(--hairline)]/60 border-t border-[var(--hairline)] bg-[var(--surface-band)]/40 px-4 py-1">
                            {m.podcastMentions.map((pm) => (
                              <button
                                key={`${pm.raceId}-${pm.runnerNumber}`}
                                type="button"
                                onClick={() =>
                                  onJumpToRace(m.meetingSlug, pm.raceId, pm.runnerNumber)
                                }
                                className="block w-full py-2 text-left text-[11.5px] leading-relaxed text-[var(--ink)] hover:underline"
                              >
                                <span className="font-semibold">
                                  R{pm.raceNumber} #{pm.runnerNumber} {normalizeApostropheCasing(pm.runnerName)}:
                                </span>{' '}
                                <span className="text-[var(--ink-muted)]">{pm.snippet}</span>
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
                );
              })()}

              {/* Tablet (md..lg) Hairline-Divided Rows */}
              <div
                data-testid="meeting-snapshots-grid"
                className="divide-y divide-[var(--hairline)] lg:hidden"
              >
                {meetingSnapshots.map((m) => {
                  const notesOpen = Boolean(expandedIntelSlugs[m.meetingSlug]);
                  return (
                    <div key={m.meetingSlug} className="px-4 py-3">
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            onJumpToRace(
                              m.meetingSlug,
                              m.firstUpcomingRaceId || m.firstRaceId || ''
                            )
                          }
                          className="text-left hover:underline"
                        >
                          <div className="flex items-center gap-1.5">
                            <span className="font-display text-base font-bold text-[var(--ink)]">
                              {m.displayName}
                            </span>
                            {m.state && (
                              <span className="rounded bg-[#0D3B4C]/12 px-1.5 py-0.5 text-[10px] font-bold text-[#0D3B4C] dark:bg-sky-400/15 dark:text-sky-200">
                                {m.state}
                              </span>
                            )}
                          </div>
                        </button>

                        <span className="shrink-0 rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink-muted)]">
                          {m.resultedCount}/{m.totalCount} done
                        </span>
                      </div>

                      <div className="mt-1 text-xs text-[var(--ink)]">
                        <span className="font-semibold">{m.trackCondition}</span> ·{' '}
                        {m.railPosition.split(/(Pent:\s*[\d.]+)/i).map((part, idx) =>
                          /^Pent:\s*[\d.]+$/i.test(part) ? (
                            <span key={idx} className="whitespace-nowrap">
                              {part}
                            </span>
                          ) : (
                            part
                          )
                        )}
                        <span className="text-[var(--ink-muted)]">
                          {' '}· {m.weatherLine}
                          {m.windEffect ? ` · ${m.windEffect}` : ''}
                        </span>
                      </div>

                      {m.biasSummary && (
                        <div className="mt-1.5 text-[11px] leading-snug text-[var(--ink)]">
                          <span className="font-semibold text-[var(--rated-text)]">Pattern: </span>
                          {m.biasSummary}
                        </div>
                      )}

                      {m.podcastMentions.length > 0 && (
                        <div className="mt-2">
                          <button
                            type="button"
                            aria-expanded={notesOpen}
                            onClick={() => toggleMeetingIntel(m.meetingSlug)}
                            className="inline-flex min-h-[28px] items-center gap-1.5 rounded bg-[var(--surface-band)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink)]"
                          >
                            <Mic className="h-3 w-3 text-[var(--brand-coral)]" />
                            <span>
                              {m.podcastMentions.length}{' '}
                              {m.podcastMentions.length === 1 ? 'preview note' : 'preview notes'}
                            </span>
                            {notesOpen ? (
                              <ChevronUp className="h-3 w-3 text-[var(--ink-muted)]" />
                            ) : (
                              <ChevronDown className="h-3 w-3 text-[var(--ink-muted)]" />
                            )}
                          </button>

                          {notesOpen && (
                            <div className="mt-1.5 divide-y divide-[var(--hairline)]/60 border-l-2 border-[var(--brand-coral)]/50 pl-3">
                              {m.podcastMentions.map((pm) => (
                                <button
                                  key={`${pm.raceId}-${pm.runnerNumber}`}
                                  type="button"
                                  onClick={() => onJumpToRace(m.meetingSlug, pm.raceId, pm.runnerNumber)}
                                  className="block w-full py-1.5 text-left text-[11px] leading-relaxed text-[var(--ink)] hover:underline"
                                >
                                  <span className="font-semibold">
                                    R{pm.raceNumber} #{pm.runnerNumber} {normalizeApostropheCasing(pm.runnerName)}:
                                  </span>{' '}
                                  <span className="text-[var(--ink-muted)]">{pm.snippet}</span>
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
