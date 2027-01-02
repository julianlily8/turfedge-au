import { useMemo, useState } from 'react';
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Clock,
  Mic,
} from 'lucide-react';
import type { TodayTierFilter, TodayViewProps } from './DesktopTodayView';
import { buildDailyBriefing } from '../lib/todayAnalytics';
import { V2_0_LIVE_START_DATE } from '../lib/historyScope';
import { normalizeApostropheCasing } from '../lib/plainLabels';
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';

export type MobileTodayTab = 'overview' | 'leans' | 'movers' | 'tracks';

export type MobileTodayViewProps = TodayViewProps & {
  initialSubTab?: MobileTodayTab;
};

const TIER_PILLS: { key: TodayTierFilter; label: string }[] = [
  { key: 'All', label: 'All' },
  { key: 'Metro', label: 'Metro' },
  { key: 'Provincial', label: 'Prov' },
  { key: 'Country Feature', label: 'Feature' },
];

export function MobileTodayView({
  dates,
  selectedDate,
  onDateChange,
  historyScope = 'v2.0_live',
  onHistoryScopeChange,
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
  initialSubTab = 'overview',
}: MobileTodayViewProps) {
  const [subTab, setSubTab] = useState<MobileTodayTab>(initialSubTab);
  const [moverMode, setMoverMode] = useState<'firmers' | 'drifters'>('firmers');
  const [showAllStandout, setShowAllStandout] = useState<boolean>(false);
  const [awaitingOpen, setAwaitingOpen] = useState<boolean>(false);
  const [expandedIntelSlugs, setExpandedIntelSlugs] = useState<Record<string, boolean>>({});

  const toggleMeetingIntel = (slug: string) => {
    setExpandedIntelSlugs((prev) => ({ ...prev, [slug]: !prev[slug] }));
  };

  const totalRaces = upcomingCount + awaitingResult.length + resultedCount;
  const isAllCompleted = !loading && upcomingCount === 0 && awaitingResult.length === 0 && resultedCount > 0;
  const activeMovers = moverMode === 'firmers' ? movers.firmers : movers.drifters;
  const totalStandout = bestLeans.totalVisibleCount;
  const visibleStandout = showAllStandout ? bestLeans.items : bestLeans.items.slice(0, 10);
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
    <div className="space-y-2.5" data-testid="mobile-today-view">
      {/* Compact Date + History Scope + Tier Bar */}
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <select
              aria-label="Race date"
              value={selectedDate}
              onChange={(e) => onDateChange(e.target.value)}
              className="min-h-[38px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2 text-xs font-semibold text-[var(--ink)] tabular-nums focus:border-[#0D3B4C] focus:outline-none"
            >
              {dates.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
            {selectedDate < V2_0_LIVE_START_DATE && historyScope === 'all' && (
              <span
                data-testid="reassessed-date-pill"
                className="shrink-0 rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
              >
                Archived
              </span>
            )}
          </div>
          {onHistoryScopeChange && (
            <HistoryScopeSelect
              value={historyScope}
              onChange={onHistoryScopeChange}
              compact
            />
          )}
        </div>

        <div className="no-scrollbar flex items-center gap-1 overflow-x-auto">
          {TIER_PILLS.map((pill) => {
            const active = tierFilter === pill.key;
            return (
              <button
                key={pill.key}
                type="button"
                onClick={() => onTierFilterChange(pill.key)}
                className={`min-h-[36px] shrink-0 rounded-md px-2.5 text-xs font-semibold ${
                  active
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'bg-[var(--surface)] text-[var(--ink-muted)]'
                }`}
              >
                {pill.label} ({tierCounts[pill.key]})
              </button>
            );
          })}
        </div>
      </div>

      {/* Light Tinted Scoreboard Rail + Equal Meeting Status Chips */}
      {totalRaces > 0 && (
        <div
          data-testid="daily-briefing-strip"
          className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface-band)] text-[11.5px] leading-snug text-[var(--ink)] tabular-nums"
        >
          <div className="px-3 py-2">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
              <span className="font-bold text-[var(--ink)]">{briefing.meetingsText}</span>
              <span className="text-[var(--ink-muted)]" aria-hidden="true">·</span>
              <span className="text-[var(--ink-muted)]">{briefing.progressText}</span>
              {briefing.standoutText ? (
                <>
                  <span className="text-[var(--ink-muted)]" aria-hidden="true">·</span>
                  <span className="font-semibold text-[var(--rated-text)]">{briefing.standoutText}</span>
                </>
              ) : awaitingResult.length > 0 ? (
                <>
                  <span className="text-[var(--ink-muted)]" aria-hidden="true">·</span>
                  <span className="text-[var(--ink-muted)]">{awaitingResult.length} awaiting</span>
                </>
              ) : (
                <>
                  <span className="text-[var(--ink-muted)]" aria-hidden="true">·</span>
                  <span className="font-semibold text-[var(--pos)]">Day complete</span>
                </>
              )}
            </div>
            {briefing.topFirmer && (
              <div className="mt-1 truncate text-[11px] text-[var(--ink-muted)]">
                <button
                  type="button"
                  onClick={() =>
                    onJumpToRace(
                      briefing.topFirmer!.meetingSlug,
                      briefing.topFirmer!.raceId,
                      briefing.topFirmer!.runnerNumber
                    )
                  }
                  className="text-left hover:underline"
                >
                  <span>Top firmer: </span>
                  <span className="font-semibold text-[var(--ink)]">{briefing.topFirmer.label}</span>{' '}
                  <span className="font-bold text-[var(--pos)]">
                    +{Math.round(briefing.topFirmer.movePct)}%
                  </span>
                </button>
              </div>
            )}
          </div>
          {briefing.meetingStatuses.length > 0 && (
            <div
              data-testid="daily-briefing-meeting-chips"
              className="no-scrollbar flex items-center gap-1.5 overflow-x-auto border-t border-[var(--hairline)] bg-[var(--surface)]/75 px-3 py-1.5"
            >
              {briefing.meetingStatuses.map((ms) => (
                <button
                  key={ms.meetingSlug}
                  type="button"
                  onClick={() => onJumpToRace(ms.meetingSlug, ms.firstRaceId || '')}
                  className={`inline-flex shrink-0 items-center gap-1 rounded border px-2 py-0.5 text-[10.5px] ${
                    ms.hasBias
                      ? 'border-[var(--rated-border)]/45 bg-[var(--rated-bg)] text-[var(--ink)]'
                      : 'border-[var(--hairline)] bg-[var(--surface-band)]/70 text-[var(--ink-muted)]'
                  }`}
                >
                  <span className="font-semibold text-[var(--ink)]">{ms.displayName}</span>
                  <span aria-hidden="true">·</span>
                  <span>{ms.statusLabel}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {historyScope === 'v1.0_legacy' && (
        <div
          data-testid="today-legacy-notice"
          className="rounded-lg border border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-2 text-[11px] leading-snug text-[var(--ink-muted)]"
        >
          <strong className="text-[var(--ink)]">Previous Model</strong> active — live cards stay readable here; compare earlier results on{' '}
          <button
            type="button"
            onClick={() => onNavigateTab('profitability')}
            className="font-semibold text-[var(--rated-text)] underline"
          >
            Results
          </button>
          .
        </div>
      )}

      {error && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-[var(--neg-border)] bg-[var(--neg-bg)] px-3 py-2.5 text-xs text-[var(--neg)]">
          <span>{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="min-h-[38px] shrink-0 rounded-md bg-[var(--brand-petrol-btn)] px-3 text-xs font-semibold text-white"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {loading && totalRaces === 0 ? (
        <div className="space-y-3">
          <div className="h-28 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          <div className="h-44 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
        </div>
      ) : !error && totalRaces === 0 ? (
        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-4 py-8 text-center">
          <p className="text-sm font-semibold text-[var(--ink)]">No cards for {selectedDate}</p>
          <p className="mt-1 text-xs text-[var(--ink-muted)]">
            Pick another race date or view Results &amp; Model.
          </p>
        </div>
      ) : (
        <>
          {/* Segmented Mobile Sub-Tabs */}
          <div
            className="grid grid-cols-4 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-1"
            role="tablist"
            aria-label="Today sections"
          >
            {(
              [
                { key: 'overview', label: 'Next' },
                { key: 'leans', label: `Prices (${totalStandout})` },
                { key: 'movers', label: 'Movers' },
                { key: 'tracks', label: 'Tracks' },
              ] as { key: MobileTodayTab; label: string }[]
            ).map((tab) => {
              const active = subTab === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setSubTab(tab.key)}
                  className={`min-h-[40px] rounded-md px-1 text-[11px] font-semibold transition ${
                    active ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          {/* SUB-TAB 1: OVERVIEW (Stacked Hairline Next Up OR Day Recap) */}
          {subTab === 'overview' && (
            <div className="space-y-3">
              {isAllCompleted ? (
                <section
                  data-testid="today-day-recap"
                  className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
                >
                  <span className="inline-block rounded-full bg-[var(--pos-bg)] px-2.5 py-0.5 text-[10px] font-bold uppercase text-[var(--pos)]">
                    All Races Completed
                  </span>
                  <h2 className="mt-2 font-display text-xl font-bold text-[var(--ink)]">
                    {dayRecap.resultedCount} Resulted Races
                  </h2>
                  <p className="mt-0.5 text-xs text-[var(--ink-muted)] tabular-nums">
                    Top Pick Winners: <strong className="text-[var(--ink)]">{dayRecap.topPickWins}/{dayRecap.topPickTotal}</strong> · Top-3:{' '}
                    <strong className="text-[var(--ink)]">{dayRecap.topPickPlaces}/{dayRecap.topPickTotal}</strong>
                  </p>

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
                      className="mt-3 block w-full rounded-md bg-[var(--pos-bg)]/60 p-3 text-left"
                    >
                      <div
                        title="Implied-probability lift ((adj. open ÷ current) − 1) across all winners on the card, not limited to Top Picks"
                        className="text-[10px] font-bold uppercase text-[var(--pos)]"
                      >
                        Biggest Firming Winner (Field-Wide)
                      </div>
                      <div className="mt-0.5 text-xs font-bold text-[var(--ink)]">
                        #{dayRecap.biggestFirmingWinner.runnerNumber}{' '}
                        {normalizeApostropheCasing(dayRecap.biggestFirmingWinner.runnerName)} ({dayRecap.biggestFirmingWinner.meetingName} R
                        {dayRecap.biggestFirmingWinner.raceNumber})
                      </div>
                      <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                        ${dayRecap.biggestFirmingWinner.openingWin.toFixed(2)} → $
                        {dayRecap.biggestFirmingWinner.liveWin.toFixed(2)} (+
                        {Math.round(dayRecap.biggestFirmingWinner.movePct)}% chance lift)
                        {dayRecap.biggestFirmingWinner.sp
                          ? ` · SP $${dayRecap.biggestFirmingWinner.sp.toFixed(2)}`
                          : ''}
                      </div>
                    </button>
                  )}

                  <div className="mt-3 grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => onNavigateTab('profitability')}
                      className="inline-flex min-h-[42px] items-center justify-center gap-1 rounded-md bg-[var(--brand-petrol-btn)] text-xs font-semibold text-white"
                    >
                      Results <ArrowRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigateTab('model')}
                      className="inline-flex min-h-[42px] items-center justify-center rounded-md bg-[var(--surface-band)] text-xs font-semibold text-[var(--ink)]"
                    >
                      Model
                    </button>
                  </div>
                </section>
              ) : (
                <>
                  {/* Stacked Hairline Next Up Panel + Inline Awaiting Result Toggle */}
                  <section className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
                    <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)] px-3.5 py-2.5">
                      <div className="flex items-center gap-1.5">
                        <Clock className="h-3.5 w-3.5 text-[var(--brand-coral)]" />
                        <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                          Next Up
                        </h2>
                        <InfoPopover
                          label="About Mkt, Rated and edge"
                          iconClassName="h-3 w-3"
                          content="Edge compares our Rated price against margin-removed market odds (bookie margin stripped out), so Rated can sit slightly above Mkt and still show +edge. Odds-on runners under $1.50 are excluded from edge badges."
                        />
                      </div>
                      {awaitingResult.length > 0 && (
                        <button
                          type="button"
                          data-testid="awaiting-result-toggle"
                          aria-expanded={awaitingOpen}
                          onClick={() => setAwaitingOpen((v) => !v)}
                          className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-[var(--rated-text)]"
                        >
                          <span>{awaitingResult.length} awaiting result</span>
                          {awaitingOpen ? (
                            <ChevronUp className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronDown className="h-3.5 w-3.5" />
                          )}
                        </button>
                      )}
                    </div>

                    {awaitingResult.length > 0 && awaitingOpen && (
                      <div
                        data-testid="awaiting-result-strip"
                        className="divide-y divide-[var(--hairline)]/60 border-b border-[var(--hairline)] bg-[var(--surface-band)]/60 px-3.5 py-1"
                      >
                        {awaitingResult.map((item) => (
                          <button
                            key={item.raceId}
                            type="button"
                            onClick={() => onJumpToRace(item.meetingSlug, item.raceId)}
                            className="flex w-full items-center justify-between py-1.5 text-left text-xs"
                          >
                            <span className="font-semibold text-[var(--ink)]">
                              {item.meetingName} R{item.raceNumber}
                            </span>
                            <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                              {item.countdown.label}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}

                    {nextToJump.length === 0 ? (
                      <div className="px-4 py-5 text-center text-xs text-[var(--ink-muted)]">
                        Remaining races have jumped and are awaiting official results.
                      </div>
                    ) : (
                      <div
                        data-testid="next-to-jump-grid"
                        className="divide-y divide-[var(--hairline)]"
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
                              className="block w-full text-left transition hover:bg-[var(--surface-band)]/40"
                            >
                              <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)]/60 bg-[var(--surface-band)]/75 px-3.5 py-1.5">
                                <div className="min-w-0 truncate text-xs font-bold text-[var(--ink)]">
                                  {item.meetingName} R{item.raceNumber}
                                  <span className="ml-1.5 font-normal text-[11px] text-[var(--ink-muted)]">
                                    {item.state ? `${item.state} · ` : ''}
                                    {item.distance}m · {item.trackCondition}
                                  </span>
                                </div>
                                <span
                                  className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${badgeClass}`}
                                >
                                  {item.countdown.label}
                                </span>
                              </div>

                              {item.topPick && (
                                <div className="flex items-center justify-between gap-2 px-3.5 py-2">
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
                                      <div className="flex flex-wrap items-center gap-x-2 text-[10.5px] tabular-nums text-[var(--ink-muted)]">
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
                              )}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </section>

                  {/* Top 3 Quick Standout Prices Preview (Hairline Rows) */}
                  {totalStandout > 0 && (
                    <section className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
                      <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)] px-3.5 py-2.5">
                        <div className="flex items-center gap-1">
                          <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                            Standout Prices
                          </h2>
                          <InfoPopover
                            label="About Standout Prices edge"
                            iconClassName="h-3 w-3"
                            content="Edge compares our Rated price against margin-removed market odds (bookie margin stripped out), so Rated can exceed Mkt and still show +edge. Minimum $1.50 market odds."
                          />
                        </div>
                        <button
                          type="button"
                          onClick={() => setSubTab('leans')}
                          className="text-xs font-semibold text-[var(--brand-coral-text)]"
                        >
                          See all ({totalStandout})
                        </button>
                      </div>
                      <div className="divide-y divide-[var(--hairline)]">
                        {bestLeans.items.slice(0, 3).map((item) => (
                          <button
                            key={`${item.raceId}-${item.runnerNumber}`}
                            type="button"
                            onClick={() =>
                              onJumpToRace(item.meetingSlug, item.raceId, item.runnerNumber)
                            }
                            className="flex min-h-[52px] w-full items-center justify-between gap-2 px-3.5 py-2 text-left transition hover:bg-[var(--surface-band)]/55"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <JockeySilk
                                runnerName={item.runnerName}
                                runnerNumber={item.runnerNumber}
                                silkUrl={item.silkUrl}
                                size={30}
                              />
                              <div className="min-w-0">
                                <div className="truncate text-xs font-bold text-[var(--ink)]">
                                  #{item.runnerNumber} {normalizeApostropheCasing(item.runnerName)}
                                </div>
                                <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                                  {item.meetingName} R{item.raceNumber} · ${item.liveWin.toFixed(2)}
                                </div>
                              </div>
                            </div>
                            <span
                              title={edgeTooltip}
                              className="shrink-0 rounded bg-[var(--rated-bg)] px-2 py-0.5 text-xs font-bold tabular-nums text-[var(--rated-text)]"
                            >
                              +{Math.round(item.edgePct)}% vs fair
                            </span>
                          </button>
                        ))}
                      </div>
                    </section>
                  )}
                </>
              )}
            </div>
          )}

          {/* SUB-TAB 2: STANDOUT PRICES */}
          {subTab === 'leans' && (
            <section className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
              <div className="space-y-2 border-b border-[var(--hairline)] px-3.5 py-3">
                <div>
                  <div className="flex items-center gap-1">
                    <h2
                      data-testid="standout-prices-heading"
                      className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]"
                    >
                      Standout Prices (
                      {totalStandout > 10 && !showAllStandout ? `10 of ${totalStandout}` : totalStandout})
                    </h2>
                    <InfoPopover
                      label="About Standout Prices edge"
                      iconClassName="h-3 w-3"
                      content="Edge compares our Rated price against margin-removed market odds (bookie margin stripped out), so Rated can exceed Mkt and still show +edge. Minimum $1.50 market odds."
                    />
                  </div>
                  <p className="text-[11px] text-[var(--ink-muted)]">
                    Rated shorter than margin-removed market fair price ($1.50+)
                  </p>
                  {allMeetingsAreMain && (
                    <p className="mt-0.5 text-[10.5px] italic text-[var(--ink-muted)]">
                      All meetings today are Main Tracks
                    </p>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={onToggleMainTracksOnly}
                    aria-pressed={mainTracksOnly}
                    className={`min-h-[38px] flex-1 rounded-md text-xs font-semibold ${
                      mainTracksOnly
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'bg-[var(--surface-band)] text-[var(--ink-muted)]'
                    }`}
                  >
                    Main Tracks
                  </button>
                  <button
                    type="button"
                    onClick={onToggleLongshots}
                    aria-pressed={includeLongshots}
                    data-testid="toggle-longshots"
                    className={`min-h-[38px] flex-1 rounded-md text-xs font-semibold ${
                      includeLongshots
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'bg-[var(--surface-band)] text-[var(--ink-muted)]'
                    }`}
                  >
                    $21+ Longshots ({bestLeans.hiddenLongshotCount})
                  </button>
                </div>
              </div>

              <div className="divide-y divide-[var(--hairline)]" data-testid="best-leans-list">
                {visibleStandout.length === 0 ? (
                  <div className="py-8 text-center text-xs text-[var(--ink-muted)]">
                    No upcoming runners are rated shorter than margin-removed fair odds under these filters.
                  </div>
                ) : (
                  visibleStandout.map((item) => (
                    <button
                      key={`${item.raceId}-${item.runnerNumber}`}
                      type="button"
                      onClick={() => onJumpToRace(item.meetingSlug, item.raceId, item.runnerNumber)}
                      className="flex min-h-[58px] w-full items-center justify-between gap-2.5 px-3.5 py-2.5 text-left transition hover:bg-[var(--surface-band)]/55"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <JockeySilk
                          runnerName={item.runnerName}
                          runnerNumber={item.runnerNumber}
                          silkUrl={item.silkUrl}
                          size={30}
                        />
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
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
                          </div>
                          <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                            {item.meetingName} R{item.raceNumber} · Mkt ${item.liveWin.toFixed(2)} · Rated $
                            {item.ratedPrice.toFixed(2)} · Fair ${item.fairOdds.toFixed(2)}
                          </div>
                        </div>
                      </div>
                      <span
                        title={edgeTooltip}
                        className="shrink-0 rounded bg-[var(--rated-bg)] px-2 py-1 text-xs font-bold tabular-nums text-[var(--rated-text)]"
                      >
                        +{Math.round(item.edgePct)}% edge
                      </span>
                    </button>
                  ))
                )}
              </div>

              {totalStandout > 10 && (
                <button
                  type="button"
                  data-testid="standout-expand-btn"
                  onClick={() => setShowAllStandout((v) => !v)}
                  className="flex min-h-[40px] w-full items-center justify-center gap-1 border-t border-[var(--hairline)] bg-[var(--surface-band)]/55 text-xs font-semibold text-[var(--ink)]"
                >
                  {showAllStandout ? (
                    <>
                      Show top 10 <ChevronUp className="h-3.5 w-3.5" />
                    </>
                  ) : (
                    <>
                      Show all {totalStandout} <ChevronDown className="h-3.5 w-3.5" />
                    </>
                  )}
                </button>
              )}
            </section>
          )}

          {/* SUB-TAB 3: MARKET MOVERS (Clean 2-Line Hairline Rows, Zero Repetitive Context Labels) */}
          {subTab === 'movers' && (
            <section className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
              <div className="space-y-2 border-b border-[var(--hairline)] px-3.5 py-3">
                <p className="text-[11px] text-[var(--ink-muted)]">
                  Open → now vs. our rated price
                </p>
                <div className="grid grid-cols-2 gap-1 rounded-md bg-[var(--surface-band)] p-0.5">
                  <button
                    type="button"
                    onClick={() => setMoverMode('firmers')}
                    className={`min-h-[38px] rounded text-xs font-semibold ${
                      moverMode === 'firmers' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                    }`}
                  >
                    Firmers ({movers.firmers.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setMoverMode('drifters')}
                    className={`min-h-[38px] rounded text-xs font-semibold ${
                      moverMode === 'drifters' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                    }`}
                  >
                    Drifters ({movers.drifters.length})
                  </button>
                </div>
              </div>

              <div className="divide-y divide-[var(--hairline)]" data-testid="market-movers-list">
                {activeMovers.length === 0 ? (
                  <div className="py-8 text-center text-xs text-[var(--ink-muted)]">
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
                        className="flex min-h-[60px] w-full items-center justify-between gap-2.5 px-3.5 py-2.5 text-left transition hover:bg-[var(--surface-band)]/55"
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
                            <div className="mt-0.5 truncate text-[11px] tabular-nums text-[var(--ink-muted)]">
                              {m.meetingName} R{m.raceNumber}
                              {m.state ? ` · ${m.state}` : ''} · Rated ${m.ratedPrice.toFixed(2)}
                            </div>
                            <div className="mt-0.5 text-[10.5px] tabular-nums text-[var(--ink-muted)]">
                              ${m.openingWin.toFixed(2)}
                              {hasDedAdj ? ` (adj. $${m.openingWinAdj!.toFixed(2)})` : ''} →{' '}
                              <span className="font-semibold text-[var(--ink)]">
                                ${m.liveWin.toFixed(2)}
                              </span>
                              {m.effectiveDeductionCents && m.effectiveDeductionCents > 0
                                ? ` · ${m.effectiveDeductionCents}¢ scr. ded. removed`
                                : ''}
                            </div>
                          </div>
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
                          className={`inline-flex shrink-0 items-center gap-0.5 rounded px-1.5 py-1 text-xs font-bold tabular-nums ${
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
                      </button>
                    );
                  })
                )}
              </div>
            </section>
          )}

          {/* SUB-TAB 4: TRACKS & BIAS (Single Surface Panel with Hairline Rows) */}
          {subTab === 'tracks' && (
            <section
              className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
              data-testid="meeting-snapshots-grid"
            >
              <div className="divide-y divide-[var(--hairline)]">
                {meetingSnapshots.map((m) => {
                  const notesOpen = Boolean(expandedIntelSlugs[m.meetingSlug]);
                  return (
                    <div key={m.meetingSlug} className="px-3.5 py-3">
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            onJumpToRace(m.meetingSlug, m.firstUpcomingRaceId || m.firstRaceId || '')
                          }
                          className="text-left"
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
                        <span className="rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink-muted)]">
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
                      </div>
                      <div className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                        {m.weatherLine}
                        {m.windEffect ? ` · ${m.windEffect}` : ''}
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
                            className="inline-flex min-h-[30px] items-center gap-1.5 rounded bg-[var(--surface-band)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ink)]"
                          >
                            <Mic className="h-3 w-3 text-[var(--brand-coral)]" />
                            <span>
                              {m.podcastMentions.length}{' '}
                              {m.podcastMentions.length === 1 ? 'preview note' : 'preview notes'}
                            </span>
                            {notesOpen ? (
                              <ChevronUp className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                            ) : (
                              <ChevronDown className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                            )}
                          </button>
                          {notesOpen && (
                            <div className="mt-1.5 divide-y divide-[var(--hairline)]/60 border-l-2 border-[var(--brand-coral)]/50 pl-3">
                              {m.podcastMentions.map((pm) => (
                                <button
                                  key={`${pm.raceId}-${pm.runnerNumber}`}
                                  type="button"
                                  onClick={() => onJumpToRace(m.meetingSlug, pm.raceId, pm.runnerNumber)}
                                  className="block w-full py-1.5 text-left text-[11px] leading-relaxed"
                                >
                                  <strong className="text-[var(--ink)]">
                                    R{pm.raceNumber} #{pm.runnerNumber} {normalizeApostropheCasing(pm.runnerName)}:
                                  </strong>{' '}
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
