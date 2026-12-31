import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { MeetingDoc, RaceDoc, ScoredRunner } from '../lib/types';
import { cleanSpeedmapData, computeRacePace, computeRaceSpeedmapPositions } from '../lib/formCardHelpers';
import { formatTrackCondition, normalizeApostropheCasing } from '../lib/plainLabels';
import { buildScratchedRunnersSummary, getFavouriteNumbers } from '../lib/raceViewHelpers';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';

interface SpeedMapAccordionProps {
  race: RaceDoc;
  meeting: MeetingDoc;
  onSelectRunner?: (runner: ScoredRunner) => void;
  compact?: boolean;
  /** Optional override for tests/previews; defaults to false (collapsed) */
  defaultOpen?: boolean;
}

export function SpeedMapAccordion({
  race,
  meeting,
  onSelectRunner,
  compact = false,
  defaultOpen = false,
}: SpeedMapAccordionProps) {
  const [open, setOpen] = useState(defaultOpen);

  useEffect(() => {
    setOpen(defaultOpen);
  }, [race.race_id, defaultOpen]);

  const activeByBarrier = useMemo(() => {
    return (race.scored_runners || [])
      .filter((r) => !r.is_scratched)
      .slice()
      .sort((a, b) => {
        const ba = a.barrier > 0 ? a.barrier : 999;
        const bb = b.barrier > 0 ? b.barrier : 999;
        if (ba !== bb) return ba - bb;
        return a.runner_number - b.runner_number;
      });
  }, [race.scored_runners]);

  const scratchedSummary = useMemo(() => buildScratchedRunnersSummary(race), [race]);
  const scratchedRunners = scratchedSummary.runners;

  const favSummary = useMemo(() => getFavouriteNumbers(activeByBarrier), [activeByBarrier]);
  const paceLabel = useMemo(
    () => computeRacePace(activeByBarrier, race.distance),
    [activeByBarrier, race.distance]
  );
  const speedmapByNum = useMemo(
    () => computeRaceSpeedmapPositions(activeByBarrier),
    [activeByBarrier]
  );

  if (activeByBarrier.length === 0) return null;

  const trackCond = formatTrackCondition(race.track_condition || meeting.track_condition);
  const padX = compact ? 'px-3' : 'px-4';

  return (
    <div
      data-testid="speed-map-accordion"
      className="card-lift overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
    >
      <div
        className={`flex min-h-[42px] w-full items-center justify-between gap-2 bg-[var(--surface-band)] ${padX} py-2.5`}
      >
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
            className="font-bold text-[var(--ink)] hover:text-[var(--rated-text)]"
          >
            Speed Map
          </button>
          <span
            data-testid="speed-map-pace-badge"
            className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10.5px] font-semibold text-[var(--rated-text)]"
          >
            Pace: {paceLabel}
          </span>
          <span className="text-[11px] font-medium text-[var(--ink-muted)] tabular-nums">
            {race.distance}m · {trackCond}
          </span>
          <InfoPopover
            label="Speed Map explained"
            content="Source: Ladbrokes pre-race speed map (1–9 scale). Leaders span 9 (fastest projected) and 8 (pressing alongside). Active runners are ordered by barrier draw; debutants and unmapped horses show 'No settling data'."
          />
        </div>
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-[var(--ink-muted)] transition hover:text-[var(--ink)]"
        >
          {open ? 'Hide' : 'Show'}
          {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </button>
      </div>

      {open && (
        <div className="border-t border-[var(--hairline)]">
          {/* Exact 1:1 Header Alignment */}
          <div
            className={`flex items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)]/60 ${padX} py-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)] md:gap-3`}
          >
            <div className="flex min-w-0 items-center gap-2 md:flex-1">
              <span className="w-6 shrink-0 text-center">Bar</span>
              <span>Runner</span>
            </div>
            <div className="hidden md:flex md:w-[220px] md:shrink-0 md:justify-between">
              <span>Back</span>
              <span>Mid</span>
              <span>Lead</span>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <span className="w-[54px] text-center md:w-[60px]">Market</span>
              <span className="inline-flex w-[54px] items-center justify-center gap-0.5 text-center md:w-[60px]">
                <span>Rated</span>
                <InfoPopover
                  label="Why Rated odds differ from Market"
                  content="Rated odds are 100%-book fair prices; Market includes bookmaker margin (typically 115–130%), so individual Rated prices often appear longer than corporate Market quotes."
                />
              </span>
            </div>
          </div>

          {/* Active Runners in Barrier Order */}
          <div className="divide-y divide-[var(--hairline)]">
            {activeByBarrier.map((runner) => {
              const sm =
                speedmapByNum.get(runner.runner_number) ??
                cleanSpeedmapData(runner.speedmap_label, runner.settling_lengths);
              const isFav = favSummary.numbers.has(runner.runner_number);
              const barText = runner.barrier > 0 ? String(runner.barrier) : '—';

              return (
                <div
                  key={runner.runner_number}
                  data-testid={`speed-map-row-${runner.runner_number}`}
                  role={onSelectRunner ? 'button' : undefined}
                  tabIndex={onSelectRunner ? 0 : undefined}
                  onClick={() => onSelectRunner?.(runner)}
                  onKeyDown={(e) => {
                    if (onSelectRunner && (e.key === 'Enter' || e.key === ' ')) {
                      e.preventDefault();
                      onSelectRunner(runner);
                    }
                  }}
                  className={`flex flex-col gap-1.5 ${padX} py-2.5 transition md:flex-row md:items-center md:justify-between md:gap-3 ${
                    onSelectRunner ? 'cursor-pointer hover:bg-[var(--surface-subtle)]' : ''
                  }`}
                >
                  {/* Barrier + Silk + Runner Name + Settling Label */}
                  <div className="flex min-w-0 items-center justify-between gap-2 md:flex-1">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="font-display w-6 shrink-0 text-center text-sm font-bold text-[var(--ink-muted)] tabular-nums">
                        {barText}
                      </span>
                      <JockeySilk
                        runnerName={runner.name}
                        runnerNumber={runner.runner_number}
                        silkUrl={runner.silk_url}
                        size={30}
                      />
                      <div className="min-w-0">
                        <div className="truncate text-[13px] font-bold text-[var(--ink)]">
                          {runner.runner_number}. {normalizeApostropheCasing(runner.name)}
                        </div>
                        <div
                          className={`text-[10.5px] font-medium ${
                            sm.hasData ? 'text-[var(--ink-muted)]' : 'italic text-[var(--ink-muted)]/80'
                          }`}
                        >
                          {sm.label}
                        </div>
                      </div>
                    </div>

                    {/* Mobile Prices */}
                    <div className="flex shrink-0 items-start gap-1.5 tabular-nums md:hidden">
                      <div className="flex w-[54px] flex-col items-center">
                        <div className="font-display flex h-8 w-full items-center justify-center rounded bg-[var(--market-pill)] text-sm font-bold text-[var(--ink)]">
                          {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                        </div>
                        {isFav && favSummary.label && (
                          <span
                            data-testid="speed-map-fav-badge"
                            className="mt-0.5 rounded bg-[#E05A2B]/15 px-1 py-0.5 text-[8.5px] font-bold uppercase leading-none text-[var(--brand-coral-text)]"
                          >
                            {favSummary.label}
                          </span>
                        )}
                      </div>
                      <div className="font-display flex h-8 w-[54px] items-center justify-center rounded border-[1.5px] border-[var(--rated-border)] bg-[var(--rated-bg)] text-sm font-bold text-[var(--rated-text)]">
                        ${runner.rated_price.toFixed(2)}
                      </div>
                    </div>
                  </div>

                  {/* Horizontal Settling Position Bar (pixel-exact calc() edge alignment on mobile & desktop) */}
                  <div className="pl-8 md:w-[220px] md:shrink-0 md:pl-0">
                    {sm.hasData && sm.normT !== null ? (
                      <div className="relative h-2 w-full rounded-full border border-[var(--hairline)] bg-[var(--surface-band)]">
                        {[25, 50, 75].map((t) => (
                          <span
                            key={t}
                            style={{ left: `${t}%` }}
                            className="absolute top-0 bottom-0 w-px bg-[var(--hairline)]"
                          />
                        ))}
                        <div
                          style={{ width: `calc(6px + (100% - 12px) * ${sm.normT})` }}
                          className="h-full rounded-full bg-[#0D3B4C]/35 dark:bg-[#58A9C2]/40"
                        />
                        <span
                          style={{ left: `calc(6px + (100% - 12px) * ${sm.normT})` }}
                          className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-[#E05A2B] shadow-sm"
                        />
                      </div>
                    ) : (
                      <div className="flex items-center gap-1.5">
                        <div className="h-px flex-1 border-t border-dashed border-[var(--hairline)]" />
                        <span className="text-[10px] italic text-[var(--ink-muted)]/75">No settling data</span>
                        <div className="h-px flex-1 border-t border-dashed border-[var(--hairline)]" />
                      </div>
                    )}
                  </div>

                  {/* Desktop Prices */}
                  <div className="hidden shrink-0 items-start gap-1.5 tabular-nums md:flex">
                    <div className="flex w-[60px] flex-col items-center">
                      <div className="font-display flex h-8 w-full items-center justify-center rounded bg-[var(--market-pill)] text-sm font-bold text-[var(--ink)]">
                        {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                      </div>
                      {isFav && favSummary.label && (
                        <span
                          data-testid="speed-map-fav-badge"
                          className="mt-0.5 rounded bg-[#E05A2B]/15 px-1.5 py-0.5 text-[9px] font-bold uppercase leading-none text-[var(--brand-coral-text)]"
                        >
                          {favSummary.label}
                        </span>
                      )}
                    </div>
                    <div className="font-display flex h-8 w-[60px] items-center justify-center rounded border-[1.5px] border-[var(--rated-border)] bg-[var(--rated-bg)] text-sm font-bold text-[var(--rated-text)]">
                      ${runner.rated_price.toFixed(2)}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* ALL Scratched Runners Muted at Bottom (real dimmed silks / neutral outline fallback) */}
          {scratchedRunners.length > 0 && (
            <div
              data-testid="speed-map-scratched-section"
              className={`border-t border-[var(--hairline)] bg-[var(--surface-band)]/55 ${padX} py-2.5`}
            >
              <div className="mb-1.5 text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                Scratched ({scratchedRunners.length})
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                {scratchedRunners.map((sr) => (
                  <div
                    key={sr.runner_number}
                    data-testid={`speed-map-scratched-${sr.runner_number}`}
                    className="flex items-center gap-1.5 text-[11px] text-[var(--ink-muted)]"
                  >
                    <JockeySilk
                      runnerName={sr.name}
                      runnerNumber={sr.runner_number}
                      silkUrl={sr.silk_url}
                      size={22}
                      scratched
                    />
                    <span className="line-through">
                      {sr.runner_number}. {normalizeApostropheCasing(sr.name)}
                      {sr.barrier ? ` (${sr.barrier})` : ''}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
