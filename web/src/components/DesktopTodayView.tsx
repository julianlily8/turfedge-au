import { useState } from 'react';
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
import type {
  BestLeansResult,
  DayRecapSummary,
  MarketMoversResult,
  MeetingSnapshot,
  NextToJumpItem,
} from '../lib/todayAnalytics';
import { V1_2_LIVE_START_DATE, type HistoryScope } from '../lib/historyScope';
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
  historyScope = 'v1.2_live',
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

  return (
    <div className="space-y-3.5" data-testid="desktop-today-view">
      {/* Compact Day Controls & Snapshot Strip */}
      <div className="card-lift flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <label className="inline-flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
            <span className="font-medium">Date</span>
            <select
              aria-label="Race date"
              value={selectedDate}
              onChange={(e) => onDateChange(e.target.value)}
              className="min-h-[40px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1 text-xs font-semibold text-[var(--ink)] focus:border-[#0D3B4C] focus:outline-none xl:min-h-[32px]"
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

          {historyScope === 'v1.2_live' && hiddenEarlierDatesCount > 0 && onHistoryScopeChange && (
            <button
              type="button"
              onClick={() => onHistoryScopeChange('v1.2_reassessed_all')}
              className="text-[11px] font-medium text-[var(--ink-muted)] underline decoration-dotted underline-offset-2 hover:text-[var(--ink)]"
            >
              +{hiddenEarlierDatesCount} earlier
            </button>
          )}

          {selectedDate < V1_2_LIVE_START_DATE && historyScope === 'v1.2_reassessed_all' && (
            <span
              data-testid="reassessed-date-pill"
              className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]"
            >
              Reassessed
            </span>
          )}

          <div
            className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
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
                  className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[30px] ${
                    active
                      ? 'bg-[#0D3B4C] text-white'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  {pill.label} ({cnt})
                </button>
              );
            })}
          </div>
        </div>

        {/* Live Day Telemetry Chips */}
        <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          <span className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-2.5 py-1 font-semibold text-[var(--ink)]">
            {totalMeetings} {totalMeetings === 1 ? 'meeting' : 'meetings'}
          </span>
          <span className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-2.5 py-1 text-[var(--ink-muted)]">
            <strong className="text-[var(--ink)]">{resultedCount}</strong> / {totalRaces} resulted
            {abandonedCount > 0 ? ` · ${abandonedCount} abnd` : ''}
          </span>
          {upcomingCount > 0 && (
            <>
              <span className="rounded-md border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2.5 py-1 font-semibold text-[var(--rated-text)]">
                {totalStandout} standout
              </span>
              <span className="rounded-md border border-[var(--pos-border)] bg-[var(--pos-bg)] px-2.5 py-1 font-semibold text-[var(--pos)]">
                {movers.firmers.length} firmers
              </span>
            </>
          )}
        </div>
      </div>

      {/* Error Recovery Banner */}
      {historyScope === 'v1.0_legacy' && (
        <div
          data-testid="today-legacy-notice"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--hairline)] bg-[var(--surface-band)] px-3.5 py-2 text-xs text-[var(--ink-muted)]"
        >
          <span>
            <strong className="text-[var(--ink)]">Legacy (v1.0)</strong> history scope is active — today&apos;s live v1.2 raceday cards stay visible here; compare frozen v1.0 outcomes on Results &amp; Model.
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

      {error && (
        <div className="card-lift flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--neg-border)] bg-[var(--neg-bg)] px-4 py-3 text-xs text-[var(--neg)]">
          <span className="font-medium">{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="min-h-[36px] rounded-md bg-[#0D3B4C] px-3.5 text-xs font-semibold text-white hover:bg-[#092A37]"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {/* Loading Skeleton */}
      {loading && totalRaces === 0 ? (
        <div className="space-y-3.5">
          <div className="h-32 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
            <div className="h-72 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
            <div className="h-72 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          </div>
        </div>
      ) : !error && totalRaces === 0 ? (
        <div className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-6 py-12 text-center">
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
              className="min-h-[40px] rounded-md bg-[#0D3B4C] px-4 text-xs font-semibold text-white"
            >
              View Results
            </button>
            <button
              type="button"
              onClick={() => onNavigateTab('model')}
              className="min-h-[40px] rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-4 text-xs font-semibold text-[var(--ink)]"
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
              className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-5"
            >
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--pos-border)] bg-[var(--pos-bg)] px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wide text-[var(--pos)]">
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
                    className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md bg-[#0D3B4C] px-4 text-xs font-semibold text-white transition hover:bg-[#092A37]"
                  >
                    Open Full Results
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onNavigateTab('model')}
                    className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-4 text-xs font-semibold text-[var(--ink)] transition hover:border-[#0D3B4C]"
                  >
                    Model Diagnostics
                  </button>
                </div>
              </div>

              <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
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
                    className="rounded-md border border-[var(--pos-border)] bg-[var(--pos-bg)]/55 p-3.5 text-left transition hover:bg-[var(--pos-bg)]"
                  >
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--pos)]">
                      Biggest Firming Winner
                    </div>
                    <div className="mt-1 text-sm font-bold text-[var(--ink)]">
                      #{dayRecap.biggestFirmingWinner.runnerNumber} {normalizeApostropheCasing(dayRecap.biggestFirmingWinner.runnerName)}
                    </div>
                    <div className="mt-0.5 text-xs tabular-nums text-[var(--ink-muted)]">
                      {dayRecap.biggestFirmingWinner.meetingName} R{dayRecap.biggestFirmingWinner.raceNumber} · $
                      {dayRecap.biggestFirmingWinner.openingWin.toFixed(2)} → $
                      {dayRecap.biggestFirmingWinner.liveWin.toFixed(2)} (+
                      {dayRecap.biggestFirmingWinner.movePct.toFixed(0)}%)
                      {dayRecap.biggestFirmingWinner.sp
                        ? ` · SP $${dayRecap.biggestFirmingWinner.sp.toFixed(2)}`
                        : ''}
                    </div>
                  </button>
                )}

                {dayRecap.topFairHits.length > 0 && (
                  <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/70 p-3.5">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--rated-text)]">
                      Winning Standout Prices
                    </div>
                    <div className="mt-2 space-y-1.5">
                      {dayRecap.topFairHits.map((hit) => (
                        <button
                          key={`${hit.raceId}-${hit.runnerNumber}`}
                          type="button"
                          onClick={() => onJumpToRace(hit.meetingSlug, hit.raceId, hit.runnerNumber)}
                          className="flex w-full items-center justify-between gap-2 text-left text-xs hover:underline"
                        >
                          <span className="truncate font-semibold text-[var(--ink)]">
                            #{hit.runnerNumber} {normalizeApostropheCasing(hit.runnerName)}{' '}
                            <span className="font-normal text-[var(--ink-muted)]">
                              ({hit.meetingName} R{hit.raceNumber})
                            </span>
                          </span>
                          <span className="shrink-0 font-bold tabular-nums text-[var(--pos)]">
                            +{Math.round(hit.edgePct)}% edge · ${(hit.sp ?? hit.liveWin).toFixed(2)}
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
              {/* 1. NEXT TO JUMP — Chronological Multi-Meeting Strip */}
              <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Clock className="h-4 w-4 text-[var(--brand-coral)]" />
                    <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                      Next to Jump
                    </h2>
                    <InfoPopover
                      label="About Mkt, Rated and edge"
                      iconClassName="h-3.5 w-3.5"
                      content="Edge compares our Rated price against margin-removed market odds (bookie margin stripped out), so Rated can sit slightly above Mkt and still show +edge. Odds-on runners under $1.50 are excluded from edge badges."
                    />
                  </div>
                  <span className="text-[11px] text-[var(--ink-muted)]">
                    Click any race to open its full card
                  </span>
                </div>

                {nextToJump.length === 0 ? (
                  <div className="mt-3 rounded-md border border-dashed border-[var(--hairline)] py-6 text-center text-xs text-[var(--ink-muted)]">
                    All remaining races for this date have jumped and are awaiting official results below.
                  </div>
                ) : (
                  <div
                    data-testid="next-to-jump-grid"
                    className="mt-3 grid grid-cols-2 gap-2.5 lg:grid-cols-4"
                  >
                    {nextToJump.map((item) => {
                      const badgeClass =
                        item.countdown.urgency === 'imminent'
                          ? 'border-[var(--brand-coral)] bg-[var(--value-tint)] text-[var(--brand-coral-text)]'
                          : item.countdown.urgency === 'soon'
                          ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                          : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]';

                      return (
                        <button
                          key={item.raceId}
                          type="button"
                          onClick={() => onJumpToRace(item.meetingSlug, item.raceId)}
                          className="flex min-h-[104px] flex-col justify-between rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-3 text-left transition hover:border-[#0D3B4C] hover:bg-[var(--surface-band)]/55"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="truncate text-xs font-bold text-[var(--ink)]">
                                {item.meetingName} R{item.raceNumber}
                              </div>
                              <div className="text-[11px] text-[var(--ink-muted)]">
                                {item.state ? `${item.state} · ` : ''}
                                {item.distance}m · {item.trackCondition}
                              </div>
                            </div>
                            <span
                              className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${badgeClass}`}
                            >
                              {item.countdown.label}
                            </span>
                          </div>

                          {item.topPick ? (
                            <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-[var(--hairline)] pt-2">
                              <div className="flex min-w-0 items-center gap-2">
                                <JockeySilk
                                  runnerName={item.topPick.name}
                                  runnerNumber={item.topPick.runnerNumber}
                                  silkUrl={item.topPick.silkUrl}
                                  size={30}
                                />
                                <div className="min-w-0">
                                  <div className="truncate text-xs font-semibold text-[var(--ink)]">
                                    #{item.topPick.runnerNumber} {normalizeApostropheCasing(item.topPick.name)}
                                  </div>
                                  <div className="text-[10px] tabular-nums text-[var(--ink-muted)]">
                                    Mkt ${item.topPick.liveWin.toFixed(2)} · Rated $
                                    {item.topPick.ratedPrice.toFixed(2)}
                                  </div>
                                </div>
                              </div>
                              {item.topPick.isModelLean && item.topPick.edgePct !== null ? (
                                <span
                                  title={edgeTooltip}
                                  className="shrink-0 rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-[var(--rated-text)]"
                                >
                                  +{Math.round(item.topPick.edgePct)}% edge
                                </span>
                              ) : item.topPick.isOddsOnSkipped ? (
                                <span
                                  data-testid="odds-on-skipped-pill"
                                  title="Under $1.50 odds-on floor — excluded from actionable edge badges"
                                  className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink-muted)]"
                                >
                                  &lt;$1.50
                                </span>
                              ) : null}
                            </div>
                          ) : (
                            <div className="mt-2 text-[11px] text-[var(--ink-muted)]">
                              {item.jumpTimeLabel}
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}

                {/* Subtle Collapsible Awaiting Result Strip (past-jumped races not yet settled) */}
                {awaitingResult.length > 0 && (
                  <div
                    data-testid="awaiting-result-strip"
                    className="mt-3 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75"
                  >
                    <button
                      type="button"
                      aria-expanded={awaitingOpen}
                      onClick={() => setAwaitingOpen((v) => !v)}
                      className="flex min-h-[36px] w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
                    >
                      <span>
                        Awaiting Result ({awaitingResult.length}{' '}
                        {awaitingResult.length === 1 ? 'race' : 'races'} recently jumped)
                      </span>
                      {awaitingOpen ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                    {awaitingOpen && (
                      <div className="flex flex-wrap gap-2 border-t border-[var(--hairline)] px-3 py-2">
                        {awaitingResult.map((item) => (
                          <button
                            key={item.raceId}
                            type="button"
                            onClick={() => onJumpToRace(item.meetingSlug, item.raceId)}
                            className="inline-flex items-center gap-2 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-xs transition hover:border-[#0D3B4C]"
                          >
                            <span className="font-semibold text-[var(--ink)]">
                              {item.meetingName} R{item.raceNumber}
                            </span>
                            <span className="text-[11px] text-[var(--ink-muted)] tabular-nums">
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
                  </div>
                )}
              </section>

              {/* 2. STANDOUT PRICES + MARKET MOVERS — Pixel-Aligned Side by Side */}
              <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2 lg:items-stretch">
                {/* Standout Prices */}
                <section
                  data-testid="standout-prices-card"
                  className="card-lift flex flex-col rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2 lg:min-h-[92px] xl:min-h-[50px]">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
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
                        {totalStandout > 10 && (
                          <button
                            type="button"
                            data-testid="standout-expand-btn"
                            onClick={() => setShowAllStandout((v) => !v)}
                            className="inline-flex items-center gap-0.5 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--rated-text)] transition hover:border-[#0D3B4C]"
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
                      <p className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
                        Rated shorter than margin-removed market fair price ($1.50+)
                      </p>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={onToggleMainTracksOnly}
                        aria-pressed={mainTracksOnly}
                        title={
                          allMeetingsAreMain
                            ? 'All meetings today are Main Tracks'
                            : 'Filter to Core 5 Main Tracks (VIC, NSW, QLD, SA, WA)'
                        }
                        className={`min-h-[36px] rounded-md border px-2 text-[11px] font-semibold transition xl:min-h-[30px] ${
                          mainTracksOnly
                            ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                            : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                        }`}
                      >
                        Main Tracks{allMeetingsAreMain ? ' · All' : ''}
                      </button>
                      <button
                        type="button"
                        onClick={onToggleLongshots}
                        aria-pressed={includeLongshots}
                        data-testid="toggle-longshots"
                        className={`min-h-[36px] rounded-md border px-2 text-[11px] font-semibold transition xl:min-h-[30px] ${
                          includeLongshots
                            ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                            : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                        }`}
                      >
                        $21+ Longshots ({bestLeans.hiddenLongshotCount})
                      </button>
                    </div>
                  </div>

                  <div className="mt-3 flex-1 space-y-1.5" data-testid="best-leans-list">
                    {visibleStandout.length === 0 ? (
                      <div className="rounded-md border border-dashed border-[var(--hairline)] py-8 text-center text-xs text-[var(--ink-muted)]">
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
                          className="flex h-[56px] w-full items-center justify-between gap-2.5 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-1.5 text-left transition hover:border-[#0D3B4C] hover:bg-[var(--surface-band)]/60"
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
                                  <span className="shrink-0 rounded bg-[#0D3B4C] px-1.5 py-0.5 text-[9px] font-bold uppercase leading-none text-white">
                                    Top Pick
                                  </span>
                                )}
                                {item.isLongshot && (
                                  <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1 py-0.5 text-[9px] font-semibold leading-none text-[var(--ink-muted)]">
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
                              <div className="mt-0.5 text-[10px] leading-tight text-[var(--ink-muted)]">
                                Rated ${item.ratedPrice.toFixed(2)}
                              </div>
                            </div>
                            <span
                              title={edgeTooltip}
                              className="rounded-md border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2 py-1 text-xs font-bold text-[var(--rated-text)]"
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
                  className="card-lift flex flex-col rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2 lg:min-h-[92px] xl:min-h-[50px]">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <TrendingUp className="h-4 w-4 shrink-0 text-[var(--pos)]" />
                        <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                          Market Movers
                        </h2>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
                        Biggest early odds moves (open → now) vs. our rated price
                      </p>
                    </div>

                    <div
                      className="inline-flex shrink-0 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
                      role="tablist"
                      aria-label="Market mover direction"
                    >
                      <button
                        type="button"
                        role="tab"
                        aria-selected={moverMode === 'firmers'}
                        onClick={() => setMoverMode('firmers')}
                        className={`min-h-[36px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[30px] ${
                          moverMode === 'firmers'
                            ? 'bg-[#0D3B4C] text-white'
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
                        className={`min-h-[36px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[30px] ${
                          moverMode === 'drifters'
                            ? 'bg-[#0D3B4C] text-white'
                            : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                        }`}
                      >
                        Drifters ({movers.drifters.length})
                      </button>
                    </div>
                  </div>

                  <div className="mt-3 flex-1 space-y-1.5" data-testid="market-movers-list">
                    {activeMovers.length === 0 ? (
                      <div className="rounded-md border border-dashed border-[var(--hairline)] py-8 text-center text-xs text-[var(--ink-muted)]">
                        No big {moverMode} across upcoming races yet.
                      </div>
                    ) : (
                      activeMovers.map((m) => {
                        const isFirmer = m.direction === 'firmer';
                        const contextLabel =
                          m.ratedContext === 'toward_rated'
                            ? 'still above our price'
                            : m.ratedContext === 'past_rated'
                            ? 'now shorter than our price'
                            : m.ratedContext === 'above_rated'
                            ? 'now above our price'
                            : 'still shorter than our price';
                        return (
                          <button
                            key={`${m.raceId}-${m.runnerNumber}`}
                            type="button"
                            onClick={() => onJumpToRace(m.meetingSlug, m.raceId, m.runnerNumber)}
                            className="flex h-[56px] w-full items-center justify-between gap-2.5 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-1.5 text-left transition hover:border-[#0D3B4C] hover:bg-[var(--surface-band)]/60"
                          >
                            <div className="flex min-w-0 items-center gap-2.5">
                              <JockeySilk
                                runnerName={m.runnerName}
                                runnerNumber={m.runnerNumber}
                                silkUrl={m.silkUrl}
                                size={30}
                              />
                              <div className="min-w-0">
                                <div className="flex items-center gap-1.5 leading-tight">
                                  <span className="truncate text-xs font-bold text-[var(--ink)]">
                                    #{m.runnerNumber} {normalizeApostropheCasing(m.runnerName)}
                                  </span>
                                  {m.isTopPick && (
                                    <span
                                      data-testid="mover-top-pick-pill"
                                      className="shrink-0 rounded bg-[#0D3B4C] px-1.5 py-0.5 text-[9px] font-bold uppercase leading-none text-white"
                                    >
                                      Top Pick
                                    </span>
                                  )}
                                </div>
                                <div className="mt-0.5 truncate text-[11px] leading-tight text-[var(--ink-muted)]">
                                  {m.meetingName} R{m.raceNumber}
                                  {m.state ? ` · ${m.state}` : ''} ·{' '}
                                  <span className="whitespace-nowrap">
                                    Rated ${m.ratedPrice.toFixed(2)} ({contextLabel})
                                  </span>
                                </div>
                              </div>
                            </div>

                            <div className="flex shrink-0 items-center gap-2 tabular-nums">
                              <div className="text-right text-xs">
                                <span className="text-[var(--ink-muted)]">
                                  ${m.openingWin.toFixed(2)}
                                  {m.effectiveDeductionCents &&
                                  m.effectiveDeductionCents > 0 &&
                                  m.openingWinAdj &&
                                  Math.abs(m.openingWin - m.openingWinAdj) >= 0.02
                                    ? ` (adj. $${m.openingWinAdj.toFixed(2)})`
                                    : ''}{' '}
                                  →{' '}
                                </span>
                                <span className="font-bold text-[var(--ink)]">
                                  ${m.liveWin.toFixed(2)}
                                </span>
                                {m.effectiveDeductionCents && m.effectiveDeductionCents > 0 ? (
                                  <div className="text-[9.5px] font-medium text-[var(--ink-muted)]">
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
                                className={`inline-flex items-center gap-0.5 rounded-md border px-1.5 py-1 text-xs font-bold ${
                                  isFirmer
                                    ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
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

          {/* 3. TRACKS & BIAS — Crisp Horizontal Table on Desktop/Laptop (>=1024px), Compact Cards on Tablet */}
          {meetingSnapshots.length > 0 && (
            <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
              <div className="flex items-center justify-between gap-2">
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

              {/* Desktop / Laptop Compact Horizontal List (zero orphan grid boxes!) */}
              <div
                data-testid="tracks-bias-table"
                className="mt-3 hidden overflow-hidden rounded-md border border-[var(--hairline)] lg:block"
              >
                <div className="grid grid-cols-[minmax(150px,1.15fr)_minmax(150px,1.05fr)_minmax(150px,1.05fr)_minmax(240px,2.2fr)_72px_104px] items-center gap-3 border-b border-[var(--hairline)] bg-[var(--surface-band)] px-3.5 py-2 text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                  <span>Meeting</span>
                  <span>Track &amp; Rail</span>
                  <span>Wind &amp; Temp</span>
                  <span>Track Pattern</span>
                  <span className="text-right">Status</span>
                  <span className="text-right">Preview</span>
                </div>

                <div className="divide-y divide-[var(--hairline)]">
                  {meetingSnapshots.map((m) => {
                    const notesOpen = Boolean(expandedIntelSlugs[m.meetingSlug]);
                    return (
                      <div key={m.meetingSlug} className="bg-[var(--surface)]">
                        <div
                          role="button"
                          tabIndex={0}
                          onClick={() =>
                            onJumpToRace(
                              m.meetingSlug,
                              m.firstUpcomingRaceId || m.firstRaceId || ''
                            )
                          }
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              onJumpToRace(
                                m.meetingSlug,
                                m.firstUpcomingRaceId || m.firstRaceId || ''
                              );
                            }
                          }}
                          className="grid cursor-pointer grid-cols-[minmax(150px,1.15fr)_minmax(150px,1.05fr)_minmax(150px,1.05fr)_minmax(240px,2.2fr)_72px_104px] items-center gap-3 px-3.5 py-2.5 text-xs transition hover:bg-[var(--surface-band)]/65"
                        >
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="font-display truncate text-sm font-bold text-[var(--ink)]">
                              {m.displayName}
                            </span>
                            {m.state && (
                              <span className="shrink-0 rounded bg-[#0D3B4C] px-1.5 py-0.5 text-[9.5px] font-bold text-white">
                                {m.state}
                              </span>
                            )}
                          </div>

                          <div className="min-w-0 text-[11.5px] text-[var(--ink)]">
                            <span className="font-semibold">{m.trackCondition}</span>
                            <span className="text-[var(--ink-muted)]"> · {m.railPosition}</span>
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
                            <span className="inline-block rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]">
                              {m.resultedCount}/{m.totalCount}
                            </span>
                          </div>

                          <div className="flex justify-end">
                            {m.podcastMentions.length > 0 ? (
                              <button
                                type="button"
                                aria-expanded={notesOpen}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  toggleMeetingIntel(m.meetingSlug);
                                }}
                                className="inline-flex min-h-[28px] items-center gap-1 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink)] transition hover:border-[#0D3B4C]"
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
                        </div>

                        {notesOpen && m.podcastMentions.length > 0 && (
                          <div className="space-y-1.5 border-t border-[var(--hairline)] bg-[var(--surface-band)]/45 px-4 py-2.5">
                            {m.podcastMentions.map((pm) => (
                              <button
                                key={`${pm.raceId}-${pm.runnerNumber}`}
                                type="button"
                                onClick={() =>
                                  onJumpToRace(m.meetingSlug, pm.raceId, pm.runnerNumber)
                                }
                                className="block w-full rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-left text-[11.5px] leading-relaxed text-[var(--ink)] hover:border-[#0D3B4C]"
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

              {/* Tablet (md..lg) Uniform Compact Cards */}
              <div
                data-testid="meeting-snapshots-grid"
                className="mt-3 grid grid-cols-1 items-start gap-2.5 md:grid-cols-2 lg:hidden"
              >
                {meetingSnapshots.map((m) => {
                  const notesOpen = Boolean(expandedIntelSlugs[m.meetingSlug]);
                  return (
                    <div
                      key={m.meetingSlug}
                      className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 p-3"
                    >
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
                              <span className="rounded bg-[#0D3B4C] px-1.5 py-0.5 text-[10px] font-bold text-white">
                                {m.state}
                              </span>
                            )}
                          </div>
                        </button>

                        <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink-muted)]">
                          {m.resultedCount}/{m.totalCount} done
                        </span>
                      </div>

                      <div className="mt-1.5 text-xs text-[var(--ink)]">
                        <span className="font-semibold">{m.trackCondition}</span> · {m.railPosition}
                      </div>
                      <div className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                        {m.weatherLine}
                        {m.windEffect ? ` · ${m.windEffect}` : ''}
                      </div>

                      {m.biasSummary && (
                        <div className="mt-2 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-[11px] leading-snug text-[var(--ink)]">
                          <span className="font-semibold text-[var(--rated-text)]">Track pattern: </span>
                          {m.biasSummary}
                        </div>
                      )}

                      {m.podcastMentions.length > 0 && (
                        <div className="mt-2">
                          <button
                            type="button"
                            aria-expanded={notesOpen}
                            onClick={() => toggleMeetingIntel(m.meetingSlug)}
                            className="inline-flex min-h-[30px] items-center gap-1.5 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1 text-[11px] font-semibold text-[var(--ink)] transition hover:border-[#0D3B4C]"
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
                            <div className="mt-1.5 space-y-1.5">
                              {m.podcastMentions.map((pm) => (
                                <button
                                  key={`${pm.raceId}-${pm.runnerNumber}`}
                                  type="button"
                                  onClick={() => onJumpToRace(m.meetingSlug, pm.raceId, pm.runnerNumber)}
                                  className="block w-full rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-left text-[11px] leading-relaxed text-[var(--ink)] hover:border-[#0D3B4C]"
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
