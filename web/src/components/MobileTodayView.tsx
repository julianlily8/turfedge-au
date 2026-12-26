import { useState } from 'react';
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Clock,
  Mic,
} from 'lucide-react';
import type { TodayTierFilter, TodayViewProps } from './DesktopTodayView';
import { JockeySilk } from './JockeySilk';

type MobileTodayTab = 'overview' | 'leans' | 'movers' | 'tracks';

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
  tierFilter,
  onTierFilterChange,
  tierCounts,
  loading,
  error,
  onRetry,
  totalMeetings,
  upcomingCount,
  resultedCount,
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
  const [subTab, setSubTab] = useState<MobileTodayTab>('overview');
  const [moverMode, setMoverMode] = useState<'firmers' | 'drifters'>('firmers');

  const totalRaces = upcomingCount + resultedCount;
  const isAllCompleted = !loading && upcomingCount === 0 && resultedCount > 0;
  const activeMovers = moverMode === 'firmers' ? movers.firmers : movers.drifters;

  return (
    <div className="space-y-3" data-testid="mobile-today-view">
      {/* Compact Date + Tier Bar */}
      <div className="flex items-center justify-between gap-2">
        <select
          aria-label="Race date"
          value={selectedDate}
          onChange={(e) => onDateChange(e.target.value)}
          className="min-h-[40px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 text-xs font-semibold text-[var(--ink)] focus:border-[#0D3B4C] focus:outline-none"
        >
          {dates.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>

        <div className="no-scrollbar flex items-center gap-1 overflow-x-auto">
          {TIER_PILLS.map((pill) => {
            const active = tierFilter === pill.key;
            return (
              <button
                key={pill.key}
                type="button"
                onClick={() => onTierFilterChange(pill.key)}
                className={`min-h-[40px] shrink-0 rounded-md border px-2.5 text-xs font-semibold ${
                  active
                    ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                    : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                }`}
              >
                {pill.label} ({tierCounts[pill.key]})
              </button>
            );
          })}
        </div>
      </div>

      {/* Compact Day Progress Strip */}
      <div className="flex items-center justify-between rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs tabular-nums">
        <span className="font-semibold text-[var(--ink)]">
          {totalMeetings} tracks · {resultedCount}/{totalRaces} done
        </span>
        {upcomingCount > 0 ? (
          <span className="font-semibold text-[var(--rated-text)]">
            {bestLeans.items.length} leans · {movers.firmers.length} firmers
          </span>
        ) : (
          <span className="font-semibold text-[var(--pos)]">Day Complete</span>
        )}
      </div>

      {error && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-[var(--neg-border)] bg-[var(--neg-bg)] px-3 py-2.5 text-xs text-[var(--neg)]">
          <span>{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="min-h-[38px] shrink-0 rounded-md bg-[#0D3B4C] px-3 text-xs font-semibold text-white"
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
        <div className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-4 py-8 text-center">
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
                { key: 'leans', label: `Leans (${bestLeans.items.length})` },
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
                    active ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          {/* SUB-TAB 1: OVERVIEW (Next to Jump OR Day Recap) */}
          {subTab === 'overview' && (
            <div className="space-y-3">
              {isAllCompleted ? (
                <section
                  data-testid="today-day-recap"
                  className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
                >
                  <span className="inline-block rounded-full border border-[var(--pos-border)] bg-[var(--pos-bg)] px-2.5 py-0.5 text-[10px] font-bold uppercase text-[var(--pos)]">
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
                      className="mt-3 block w-full rounded-md border border-[var(--pos-border)] bg-[var(--pos-bg)]/60 p-3 text-left"
                    >
                      <div className="text-[10px] font-bold uppercase text-[var(--pos)]">
                        Biggest Firming Winner
                      </div>
                      <div className="mt-0.5 text-xs font-bold text-[var(--ink)]">
                        #{dayRecap.biggestFirmingWinner.runnerNumber}{' '}
                        {dayRecap.biggestFirmingWinner.runnerName} ({dayRecap.biggestFirmingWinner.meetingName} R
                        {dayRecap.biggestFirmingWinner.raceNumber})
                      </div>
                      <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                        ${dayRecap.biggestFirmingWinner.openingWin.toFixed(2)} → $
                        {dayRecap.biggestFirmingWinner.liveWin.toFixed(2)} (+
                        {dayRecap.biggestFirmingWinner.movePct.toFixed(0)}%)
                      </div>
                    </button>
                  )}

                  <div className="mt-3 grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => onNavigateTab('profitability')}
                      className="inline-flex min-h-[42px] items-center justify-center gap-1 rounded-md bg-[#0D3B4C] text-xs font-semibold text-white"
                    >
                      Results <ArrowRight className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigateTab('model')}
                      className="inline-flex min-h-[42px] items-center justify-center rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] text-xs font-semibold text-[var(--ink)]"
                    >
                      Model
                    </button>
                  </div>
                </section>
              ) : (
                <>
                  {/* Horizontal Swipeable Next to Jump */}
                  <section className="space-y-2">
                    <div className="flex items-center justify-between px-0.5">
                      <div className="flex items-center gap-1.5">
                        <Clock className="h-3.5 w-3.5 text-[var(--brand-coral)]" />
                        <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                          Next to Jump
                        </h2>
                      </div>
                      <span className="text-[11px] text-[var(--ink-muted)]">Swipe →</span>
                    </div>

                    <div
                      data-testid="next-to-jump-grid"
                      className="no-scrollbar flex gap-2.5 overflow-x-auto pb-1"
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
                            className="card-lift flex min-h-[104px] w-[240px] shrink-0 flex-col justify-between rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3 text-left"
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

                            {item.topPick && (
                              <div className="mt-2 flex items-center justify-between gap-2 border-t border-[var(--hairline)] pt-2">
                                <div className="flex min-w-0 items-center gap-2">
                                  <JockeySilk
                                    runnerName={item.topPick.name}
                                    runnerNumber={item.topPick.runnerNumber}
                                    silkUrl={item.topPick.silkUrl}
                                    size={30}
                                  />
                                  <div className="min-w-0">
                                    <div className="truncate text-xs font-semibold text-[var(--ink)]">
                                      #{item.topPick.runnerNumber} {item.topPick.name}
                                    </div>
                                    <div className="text-[10px] tabular-nums text-[var(--ink-muted)]">
                                      ${item.topPick.liveWin.toFixed(2)} · Rated $
                                      {item.topPick.ratedPrice.toFixed(2)}
                                    </div>
                                  </div>
                                </div>
                              </div>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </section>

                  {/* Top 3 Quick Best Leans preview */}
                  {bestLeans.items.length > 0 && (
                    <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
                      <div className="flex items-center justify-between gap-2">
                        <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                          Top Model Leans
                        </h2>
                        <button
                          type="button"
                          onClick={() => setSubTab('leans')}
                          className="min-h-[34px] text-xs font-semibold text-[var(--brand-coral-text)]"
                        >
                          See all ({bestLeans.items.length})
                        </button>
                      </div>
                      <div className="mt-2 space-y-2">
                        {bestLeans.items.slice(0, 3).map((item) => (
                          <button
                            key={`${item.raceId}-${item.runnerNumber}`}
                            type="button"
                            onClick={() =>
                              onJumpToRace(item.meetingSlug, item.raceId, item.runnerNumber)
                            }
                            className="flex min-h-[50px] w-full items-center justify-between gap-2 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 px-2.5 py-2 text-left"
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
                                  #{item.runnerNumber} {item.runnerName}
                                </div>
                                <div className="text-[11px] text-[var(--ink-muted)]">
                                  {item.meetingName} R{item.raceNumber} · ${item.liveWin.toFixed(2)}
                                </div>
                              </div>
                            </div>
                            <span className="shrink-0 rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2 py-0.5 text-xs font-bold tabular-nums text-[var(--rated-text)]">
                              +{item.edgePct.toFixed(1)}%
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

          {/* SUB-TAB 2: BEST LEANS */}
          {subTab === 'leans' && (
            <section className="space-y-2.5">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={onToggleMainTracksOnly}
                  aria-pressed={mainTracksOnly}
                  className={`min-h-[40px] flex-1 rounded-md border text-xs font-semibold ${
                    mainTracksOnly
                      ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                  }`}
                >
                  Main Tracks Only
                </button>
                <button
                  type="button"
                  onClick={onToggleLongshots}
                  aria-pressed={includeLongshots}
                  data-testid="toggle-longshots"
                  className={`min-h-[40px] flex-1 rounded-md border text-xs font-semibold ${
                    includeLongshots
                      ? 'border-[var(--brand-coral)] bg-[var(--value-tint)] text-[var(--brand-coral-text)]'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                  }`}
                >
                  $21+ Longshots
                  {bestLeans.hiddenLongshotCount > 0 && !includeLongshots
                    ? ` (${bestLeans.hiddenLongshotCount})`
                    : ''}
                </button>
              </div>

              <div className="space-y-2" data-testid="best-leans-list">
                {bestLeans.items.length === 0 ? (
                  <div className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] py-8 text-center text-xs text-[var(--ink-muted)]">
                    No upcoming runners meet the +2.0% vs. fair threshold.
                  </div>
                ) : (
                  bestLeans.items.map((item) => (
                    <button
                      key={`${item.raceId}-${item.runnerNumber}`}
                      type="button"
                      onClick={() => onJumpToRace(item.meetingSlug, item.raceId, item.runnerNumber)}
                      className="card-lift flex min-h-[60px] w-full items-center justify-between gap-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3 text-left"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <JockeySilk
                          runnerName={item.runnerName}
                          runnerNumber={item.runnerNumber}
                          silkUrl={item.silkUrl}
                          size={30}
                        />
                        <div className="min-w-0">
                          <div className="truncate text-xs font-bold text-[var(--ink)]">
                            #{item.runnerNumber} {item.runnerName}
                          </div>
                          <div className="text-[11px] text-[var(--ink-muted)]">
                            {item.meetingName} R{item.raceNumber} · Mkt ${item.liveWin.toFixed(2)} · Rated $
                            {item.ratedPrice.toFixed(2)}
                          </div>
                        </div>
                      </div>
                      <span className="shrink-0 rounded-md border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2 py-1 text-xs font-bold tabular-nums text-[var(--rated-text)]">
                        +{item.edgePct.toFixed(1)}%
                      </span>
                    </button>
                  ))
                )}
              </div>
            </section>
          )}

          {/* SUB-TAB 3: MARKET MOVERS */}
          {subTab === 'movers' && (
            <section className="space-y-2.5">
              <div className="grid grid-cols-2 gap-1 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-1">
                <button
                  type="button"
                  onClick={() => setMoverMode('firmers')}
                  className={`min-h-[40px] rounded-md text-xs font-semibold ${
                    moverMode === 'firmers' ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  Firmers ({movers.firmers.length})
                </button>
                <button
                  type="button"
                  onClick={() => setMoverMode('drifters')}
                  className={`min-h-[40px] rounded-md text-xs font-semibold ${
                    moverMode === 'drifters' ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  Drifters ({movers.drifters.length})
                </button>
              </div>

              <div className="space-y-2" data-testid="market-movers-list">
                {activeMovers.length === 0 ? (
                  <div className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] py-8 text-center text-xs text-[var(--ink-muted)]">
                    No significant {moverMode} (≥10% shift) yet.
                  </div>
                ) : (
                  activeMovers.map((m) => {
                    const isFirmer = m.direction === 'firmer';
                    return (
                      <button
                        key={`${m.raceId}-${m.runnerNumber}`}
                        type="button"
                        onClick={() => onJumpToRace(m.meetingSlug, m.raceId, m.runnerNumber)}
                        className="card-lift flex min-h-[60px] w-full items-center justify-between gap-2 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3 text-left"
                      >
                        <div className="flex min-w-0 items-center gap-2.5">
                          <JockeySilk
                            runnerName={m.runnerName}
                            runnerNumber={m.runnerNumber}
                            silkUrl={m.silkUrl}
                            size={30}
                          />
                          <div className="min-w-0">
                            <div className="truncate text-xs font-bold text-[var(--ink)]">
                              #{m.runnerNumber} {m.runnerName}
                            </div>
                            <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                              {m.meetingName} R{m.raceNumber} · ${m.openingWin.toFixed(2)} → $
                              {m.liveWin.toFixed(2)}
                            </div>
                          </div>
                        </div>
                        <span
                          className={`inline-flex shrink-0 items-center gap-0.5 rounded border px-1.5 py-1 text-xs font-bold tabular-nums ${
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
                      </button>
                    );
                  })
                )}
              </div>
            </section>
          )}

          {/* SUB-TAB 4: TRACKS & INTEL */}
          {subTab === 'tracks' && (
            <div className="space-y-2.5" data-testid="meeting-snapshots-grid">
              {meetingSnapshots.map((m) => (
                <div
                  key={m.meetingSlug}
                  className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
                >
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
                          <span className="rounded bg-[#0D3B4C] px-1.5 py-0.5 text-[10px] font-bold text-white">
                            {m.state}
                          </span>
                        )}
                      </div>
                    </button>
                    <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--ink-muted)]">
                      {m.resultedCount}/{m.totalCount} done
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-[var(--ink)]">
                    <span className="font-semibold">{m.trackCondition}</span> · {m.railPosition}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                    {m.weatherLine}
                    {m.windEffect ? ` · ${m.windEffect}` : ''}
                  </div>
                  {m.biasSummary && (
                    <div className="mt-2 rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-1.5 text-[11px] text-[var(--ink)]">
                      <span className="font-semibold text-[var(--rated-text)]">Bias: </span>
                      {m.biasSummary}
                    </div>
                  )}
                  {m.podcastMentions.length > 0 && (
                    <div className="mt-2 space-y-1">
                      <div className="flex items-center gap-1 text-[10px] font-bold uppercase text-[var(--ink-muted)]">
                        <Mic className="h-3 w-3 text-[var(--brand-coral)]" />
                        Preview Intel
                      </div>
                      {m.podcastMentions.map((pm) => (
                        <button
                          key={`${pm.raceId}-${pm.runnerNumber}`}
                          type="button"
                          onClick={() => onJumpToRace(m.meetingSlug, pm.raceId, pm.runnerNumber)}
                          className="block w-full truncate rounded border border-[var(--hairline)] bg-[var(--surface-band)]/50 px-2 py-1.5 text-left text-[11px]"
                        >
                          <strong className="text-[var(--ink)]">
                            R{pm.raceNumber} #{pm.runnerNumber} {pm.runnerName}:
                          </strong>{' '}
                          <span className="text-[var(--ink-muted)]">{pm.snippet}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
