import { useMemo, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { MeetingDoc, RaceDoc, ScoredRunner } from '../lib/types';
import { MODEL_LEAN_MIN_NO_VIG_PROB, type RunnerNoVigEdge } from '../lib/modelMetrics';
import {
  classifyRunnerMarketMove,
  formatFlucStepTooltip,
  formatFormString,
  formatJumpTimeSydney,
  formatSkipLabel,
  getRunnerDisplayFlucSteps,
  getRunnerFlucSteps,
  getRunnerSingleTag,
  normalizeApostropheCasing,
  normalizePersonName,
} from '../lib/plainLabels';
import {
  buildUnifiedRacePreview,
  formatTopFourSelections,
  getActiveWinSelectionRunnerNumber,
  getDisplayCompositeScore,
  splitPreviewBoldSegments,
} from '../lib/topFour';
import { BET_TYPE_LABELS, getVisibleExotics } from '../lib/betVisibility';
import {
  buildScratchedRunnersSummary,
  extractRaceResultsPodium,
  formatDeductionDollars,
  formatPositionMedal,
  partitionAndSortRunners,
  type PodiumRow,
  type RunnerSortMode,
} from '../lib/raceViewHelpers';
import { FullFormCard } from './FullFormCard';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';
import { SpeedMapAccordion } from './SpeedMapAccordion';

interface DesktopRaceViewProps {
  race: RaceDoc;
  meeting: MeetingDoc;
  topFourRunners: ScoredRunner[];
  noVigEdges: Map<number, RunnerNoVigEdge>;
  onSelectRunner: (runner: ScoredRunner) => void;
  expandedRunnerNums: Set<number>;
  onToggleRunnerForm: (runnerNumber: number) => void;
  onToggleExpandAll: () => void;
}

const SORT_OPTIONS: { key: RunnerSortMode; label: string }[] = [
  { key: 'number', label: 'No.' },
  { key: 'composite', label: 'Rating' },
  { key: 'rating', label: 'Rated' },
  { key: 'market', label: 'Market' },
  { key: 'edge', label: 'Edge' },
];

function medalBadgeClass(pos: number): string {
  if (pos === 1) return 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]';
  if (pos === 2) return 'border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] text-[var(--rated-text)]';
  if (pos === 3) return 'border-[#E05A2B]/40 bg-[var(--value-tint)] text-[var(--brand-coral-text)]';
  return 'border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]';
}

export function DesktopRaceView({
  race,
  meeting,
  topFourRunners,
  noVigEdges,
  onSelectRunner,
  expandedRunnerNums,
  onToggleRunnerForm,
  onToggleExpandAll,
}: DesktopRaceViewProps) {
  const [sortMode, setSortMode] = useState<RunnerSortMode>('number');
  const [fastForm, setFastForm] = useState<boolean>(false);
  const [showFullField, setShowFullField] = useState<boolean>(false);

  const isResulted = Boolean(race.settled || (race.results && race.results.length > 0));
  const winSel = race.win_selection || null;
  const activeWinRunnerNum = useMemo(() => getActiveWinSelectionRunnerNumber(race), [race]);
  const isNoOverlaySkipped = Boolean(
    winSel?.skipped && winSel?.skip_reason === 'no_qualifying_overlay'
  );
  const trackCond = race.track_condition || meeting.track_condition;
  const jumpTime = formatJumpTimeSydney(race.advertised_start);

  const prominentExotics = useMemo(() => {
    const keys = getVisibleExotics();
    return keys
      .map((key) => {
        const ticket = race.exotics?.[key];
        const settled = race.settlement?.[key];
        if (!ticket) return null;
        return {
          key,
          label: BET_TYPE_LABELS[key] || ticket.type,
          ticket,
          settled: settled ?? null,
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [race.exotics, race.settlement]);

  const {
    active: activeRunners,
    favRunnerNumbers,
    favBadgeLabel,
  } = useMemo(
    () => partitionAndSortRunners(race.scored_runners || [], sortMode, noVigEdges),
    [race.scored_runners, sortMode, noVigEdges]
  );

  const allExpanded =
    activeRunners.length > 0 &&
    activeRunners.every((r) => expandedRunnerNums.has(r.runner_number));

  const scratchedSummary = useMemo(() => buildScratchedRunnersSummary(race), [race]);
  const scratchedRunners = scratchedSummary.runners;

  const podiumData = useMemo(() => extractRaceResultsPodium(race), [race]);
  const hasAnyPlaceOdds = useMemo(
    () =>
      [...podiumData.podium, ...podiumData.fullField].some((r) => r.placeOdds !== null),
    [podiumData]
  );

  const finishPosByRunner = useMemo(() => {
    const map = new Map<number, number>();
    for (const r of [...podiumData.podium, ...podiumData.fullField]) {
      map.set(r.runnerNumber, r.position);
    }
    return map;
  }, [podiumData]);

  const outsideTopPickRunner = useMemo(() => {
    if (activeWinRunnerNum === null) return null;
    if (topFourRunners.some((r) => r.runner_number === activeWinRunnerNum)) return null;
    return activeRunners.find((r) => r.runner_number === activeWinRunnerNum) ?? null;
  }, [activeWinRunnerNum, topFourRunners, activeRunners]);

  const selectionsStr = useMemo(() => formatTopFourSelections(topFourRunners), [topFourRunners]);
  const unifiedPreview = useMemo(
    () => buildUnifiedRacePreview(race, meeting, topFourRunners, noVigEdges),
    [race, meeting, topFourRunners, noVigEdges]
  );
  const previewSegments = useMemo(
    () =>
      splitPreviewBoldSegments(
        unifiedPreview,
        outsideTopPickRunner ? [...topFourRunners, outsideTopPickRunner] : topFourRunners
      ),
    [unifiedPreview, topFourRunners, outsideTopPickRunner]
  );

  const renderPodiumRow = (row: PodiumRow) => (
    <div
      key={`${row.position}-${row.runnerNumber}`}
      role={row.runner ? 'button' : undefined}
      tabIndex={row.runner ? 0 : undefined}
      onClick={() => row.runner && onSelectRunner(row.runner)}
      onKeyDown={(e) => {
        if (row.runner && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          onSelectRunner(row.runner);
        }
      }}
      className={`flex items-center justify-between gap-3 px-4 py-2.5 transition ${
        row.runner ? 'cursor-pointer hover:bg-[var(--surface-subtle)] focus:bg-[var(--surface-subtle)] focus:outline-none' : ''
      }`}
    >
      <div className="flex min-w-0 items-center gap-3">
        <span
          className={`inline-flex min-w-[38px] shrink-0 items-center justify-center rounded border px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${medalBadgeClass(
            row.position
          )}`}
        >
          {row.positionLabel}
        </span>

        <JockeySilk
          runnerName={row.name}
          runnerNumber={row.runnerNumber}
          silkUrl={row.silkUrl}
          size={30}
        />

        <div className="min-w-0">
          <div className="truncate text-sm font-bold text-[var(--ink)]">
            {row.runnerNumber}. {normalizeApostropheCasing(row.name)}{' '}
            {row.barrier > 0 && (
              <span className="font-normal text-[var(--ink-muted)] tabular-nums">({row.barrier})</span>
            )}
          </div>
          {(() => {
            const jClean = normalizePersonName(row.jockey);
            const tClean = normalizePersonName(row.trainer);
            if (!jClean && !tClean) return null;
            return (
              <div className="mt-0.5 truncate text-xs text-[var(--ink-muted)]">
                {jClean && (
                  <span>
                    <strong className="font-medium text-[var(--ink-muted)]">J:</strong> {jClean}
                  </span>
                )}
                {jClean && tClean && ' · '}
                {tClean && (
                  <span>
                    <strong className="font-medium text-[var(--ink-muted)]">T:</strong> {tClean}
                  </span>
                )}
              </div>
            );
          })()}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-3 tabular-nums">
        {row.marginText && (
          <span className="w-12 text-right text-xs font-medium text-[var(--ink-muted)]">
            {row.marginText}
          </span>
        )}
        <div className="text-right">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            {row.winOddsLabel}
          </div>
          <div className="font-display text-base font-bold leading-tight text-[var(--ink)]">
            {row.winOdds !== null ? `$${row.winOdds.toFixed(2)}` : '—'}
          </div>
        </div>
        {hasAnyPlaceOdds && (
          <div className="w-14 text-right">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              Place
            </div>
            <div className="font-display text-base font-bold leading-tight text-[var(--ink)]">
              {row.placeOdds !== null ? `$${row.placeOdds.toFixed(2)}` : '—'}
            </div>
          </div>
        )}
      </div>
    </div>
  );

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_360px] xl:grid-cols-[minmax(0,1fr)_400px]">
      {/* LEFT COLUMN: Final Race Results (when resulted) + Race Card Table */}
      <div className="min-w-0 space-y-4">
        {/* Final Race Results Podium Card */}
        {isResulted && podiumData.podium.length > 0 && (
          <section className="card-lift overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)] px-4 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="h-3.5 w-1 rounded-full bg-[var(--pos)]" aria-hidden="true" />
                <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--ink)]">
                  Final Race Results
                </h3>
                {podiumData.deadHeatSummary && (
                  <span
                    data-testid="dead-heat-header-badge"
                    className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-800 dark:text-amber-300"
                  >
                    {podiumData.deadHeatSummary}
                  </span>
                )}
                {race.protest_upheld ? (
                  <span
                    data-testid="protest-upheld-badge"
                    className="rounded border border-[var(--neg-border)] bg-[var(--neg-bg)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--neg)]"
                  >
                    Protest Upheld
                  </span>
                ) : race.protest_lodged ? (
                  <span
                    data-testid="protest-lodged-badge"
                    className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-800 dark:text-amber-300"
                  >
                    Protest Lodged
                  </span>
                ) : null}
                {(jumpTime || race.date) && (
                  <span className="text-[11px] text-[var(--ink-muted)] tabular-nums">
                    {[jumpTime, race.date].filter(Boolean).join(' · ')}
                  </span>
                )}
              </div>

              {podiumData.topPickOutcome && (
                <span
                  data-testid="top-pick-outcome-badge"
                  className={`rounded border px-2 py-0.5 text-[11px] font-semibold tabular-nums ${
                    podiumData.topPickOutcome.position === 1
                      ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                  }`}
                >
                  {podiumData.topPickOutcome.label}
                </span>
              )}
            </div>

            {race.protest_upheld && race.protest_summary && (
              <div
                data-testid="protest-summary-callout"
                className="border-b border-[var(--neg-border)] bg-[var(--neg-bg)]/60 px-4 py-2 text-xs font-medium text-[var(--neg)]"
              >
                {race.protest_summary}
              </div>
            )}

            <div className="divide-y divide-[var(--hairline)]">
              {podiumData.podium.map(renderPodiumRow)}
            </div>

            {podiumData.fullField.length > 0 && (
              <div className="border-t border-[var(--hairline)] bg-[var(--surface-band)]">
                <button
                  type="button"
                  onClick={() => setShowFullField((v) => !v)}
                  className="flex w-full items-center justify-between px-4 py-2 text-xs font-semibold text-[var(--ink-muted)] transition hover:text-[var(--ink)]"
                >
                  <span>Show full field results ({podiumData.fullField.length})</span>
                  <span className="inline-flex items-center gap-1">
                    {showFullField ? 'Hide' : 'Show'}
                    {showFullField ? (
                      <ChevronUp className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5" />
                    )}
                  </span>
                </button>
                {showFullField && (
                  <div className="divide-y divide-[var(--hairline)] border-t border-[var(--hairline)] bg-[var(--surface)]">
                    {podiumData.fullField.map(renderPodiumRow)}
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {/* Race Card Table */}
        <section
          data-testid="racecard-main-section"
          className="card-lift overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
        >
          {/* Compact Control Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)] px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                data-testid="expand-all-form-btn"
                aria-pressed={allExpanded}
                onClick={onToggleExpandAll}
                className={`rounded-md border px-2.5 py-1 text-xs font-semibold transition ${
                  allExpanded
                    ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                    : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                {allExpanded ? 'Collapse All' : 'Expand All'}
              </button>
              <button
                type="button"
                aria-pressed={fastForm}
                onClick={() => setFastForm((v) => !v)}
                className={`rounded-md border px-2.5 py-1 text-xs font-semibold transition ${
                  fastForm
                    ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                    : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                Fast Form
              </button>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-[11px] font-medium text-[var(--ink-muted)]">Sort</span>
              <div className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-0.5 text-[11px] font-semibold">
                {SORT_OPTIONS.map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setSortMode(opt.key)}
                    className={`rounded px-2 py-0.5 transition ${
                      sortMode === opt.key
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Column Header */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)]/70 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            <div className="flex flex-wrap items-center gap-2">
              <span data-testid="runner-count-header">
                {activeRunners.length} active
                {scratchedRunners.length > 0 ? ` · ${scratchedRunners.length} SCR` : ''}
              </span>
              {scratchedSummary.headerChipText && (
                <span
                  data-testid="race-deduction-chip"
                  className="inline-flex items-center gap-1 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-0.5 text-[10.5px] font-semibold normal-case tracking-normal text-[var(--ink-muted)] tabular-nums"
                >
                  <span>{scratchedSummary.headerChipText}</span>
                  <InfoPopover
                    label="Scratching deductions explained"
                    content="Bookmaker scratching deductions apply to earlier fixed-odds tickets and re-frame surviving prices. Formline adjusts OPEN → MARKET moves for field deductions so Firming/Drifting reflects real money."
                  />
                </span>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-1.5 pr-5 xl:gap-2">
              <span className="mr-1 w-[58px] text-center xl:mr-2 xl:w-[66px]">Open</span>
              <span className="mr-2 hidden w-[124px] text-center lg:inline-block xl:mr-4 xl:w-[184px]">
                Flucs
              </span>
              <span className="w-[64px] text-center xl:w-[68px]">Market</span>
              <span className="inline-flex w-[64px] items-center justify-center gap-0.5 text-center xl:w-[68px]">
                <span>Rated</span>
                <InfoPopover
                  label="Why Rated odds differ from Market"
                  content="Rated odds are 100%-book fair prices; Market includes bookmaker margin (typically 115–130%)."
                />
              </span>
            </div>
          </div>

          {/* Active Runners */}
          <div className="divide-y divide-[var(--hairline)]">
            {activeRunners.map((runner) => {
              const isTopPick = Boolean(
                activeWinRunnerNum !== null && activeWinRunnerNum === runner.runner_number
              );
              const isFav = favRunnerNumbers.has(runner.runner_number);
              const noVigEdge = noVigEdges.get(runner.runner_number) ?? null;
              const marketMove = classifyRunnerMarketMove(runner, race.scored_runners, race.scratched_runners);
              const tag = getRunnerSingleTag(runner, winSel, noVigEdge, race.scored_runners, race.scratched_runners);
              const formStr = formatFormString(runner.last_twenty_starts);
              const finishPos = finishPosByRunner.get(runner.runner_number);
              const compositeInt = getDisplayCompositeScore(runner);
              const spRaw =
                race.final_sp_by_runner?.[String(runner.runner_number)] ??
                race.final_sp_by_runner?.[runner.runner_number as unknown as string];
              const spVal = isResulted && typeof spRaw === 'number' && spRaw > 1 ? spRaw : null;
              const flucSeries = getRunnerFlucSteps(runner, { maxPoints: 5 });
              const intermediateFlucs3 = getRunnerDisplayFlucSteps(runner, 3);
              const intermediateFlucs2 = intermediateFlucs3.slice(-2);
              const isUnderMinFloor =
                (typeof runner.live_win === 'number' && runner.live_win > 0 && runner.live_win < 1.5) ||
                Boolean(isTopPick && winSel?.skipped && /1\.50|odds-on|min/i.test(`${winSel.skip_badge || ''} ${winSel.skip_reason || ''}`));
              const isPriceCapped = Boolean(runner.rated_price >= 150.99 || marketMove.isPriceCapped);
              const hasPositiveNoVigEdge = Boolean(
                !isPriceCapped &&
                  noVigEdge &&
                  noVigEdge.pNoVig >= MODEL_LEAN_MIN_NO_VIG_PROB &&
                  noVigEdge.edgePct > 0 &&
                  !isUnderMinFloor
              );
              const isExpanded = expandedRunnerNums.has(runner.runner_number);

              return (
                <div
                  key={runner.runner_number}
                  className={
                    isTopPick ? 'border-l-[3px] border-l-[var(--accent-bar)]' : ''
                  }
                >
                  <div
                    data-testid={`runner-row-${runner.runner_number}`}
                    className={`group flex items-center justify-between gap-3 py-2.5 pr-4 transition hover:bg-[var(--surface-subtle)] ${
                      isTopPick ? 'pl-[13px]' : 'pl-4'
                    }`}
                  >
                    {/* Clickable Structured 3-Line Runner Cell (no nested buttons inside role="button") */}
                    <div
                      role="button"
                      tabIndex={0}
                      aria-expanded={isExpanded}
                      onClick={() => onToggleRunnerForm(runner.runner_number)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onToggleRunnerForm(runner.runner_number);
                        }
                      }}
                      className="flex min-w-0 flex-1 cursor-pointer items-start gap-3 text-left focus:outline-none"
                    >
                      <div className="mt-0.5 shrink-0">
                        <JockeySilk
                          runnerName={runner.name}
                          runnerNumber={runner.runner_number}
                          silkUrl={runner.silk_url}
                          size={30}
                        />
                      </div>

                      <div className="min-w-0">
                        {/* Line 1: Tab No. Name (Barrier) + pills */}
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-sm font-bold text-[var(--ink)] group-hover:text-[var(--rated-text)]">
                            {runner.runner_number}. {normalizeApostropheCasing(runner.name)}{' '}
                            <span className="font-normal text-[var(--ink-muted)] tabular-nums">
                              ({runner.barrier})
                            </span>
                          </span>
                          <span
                            data-testid={`runner-rating-pill-${runner.runner_number}`}
                            className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--ink-muted)] tabular-nums"
                          >
                            Rating {compositeInt}
                          </span>
                          {isTopPick && (
                            <span className="shrink-0 rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-white">
                              Top Pick
                            </span>
                          )}
                          {finishPos && finishPos <= 4 && (
                            <span
                              className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-bold leading-none tabular-nums ${medalBadgeClass(
                                finishPos
                              )}`}
                            >
                              {formatPositionMedal(finishPos)}
                            </span>
                          )}
                          {fastForm ? (
                            <>
                              {runner.speedmap_label && (
                                <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[10px] font-medium leading-none text-[var(--ink-muted)]">
                                  {runner.speedmap_label}
                                </span>
                              )}
                              {hasPositiveNoVigEdge && noVigEdge && (
                                <span className="shrink-0 rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--rated-text)] tabular-nums">
                                  +{noVigEdge.edgePct.toFixed(1)}% vs fair
                                </span>
                              )}
                            </>
                          ) : (
                            tag && (
                              <span
                                data-testid={
                                  tag.tone === 'firming' || tag.tone === 'drifting'
                                    ? 'runner-move-pill'
                                    : undefined
                                }
                                title={tag.title}
                                className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                                  tag.tone === 'firming'
                                    ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : tag.tone === 'drifting'
                                    ? 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                                    : tag.tone === 'stewards'
                                    ? 'border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] text-[var(--tag-stewards-text)]'
                                    : 'border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                }`}
                              >
                                {tag.label}
                              </span>
                            )
                          )}
                          {/* If a Watch tag took the primary slot on a strong mover, still surface Firming/Drifting cleanly */}
                          {!fastForm &&
                            tag &&
                            tag.tone === 'watch' &&
                            marketMove.pillLabel && (
                              <span
                                data-testid="runner-move-pill"
                                title={marketMove.tooltip}
                                className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                                  marketMove.direction === 'firming'
                                    ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                                }`}
                              >
                                {marketMove.pillLabel}
                              </span>
                            )}
                        </div>

                        {/* Line 2: W: weight · J: jockey */}
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 text-xs text-[var(--ink-muted)]">
                          <span className="tabular-nums">
                            <strong className="font-semibold text-[var(--ink-muted)]">W:</strong>{' '}
                            {runner.weight_carried.toFixed(1)}kg
                            {runner.apprentice_claim_kg > 0 ? ` (-${runner.apprentice_claim_kg}kg)` : ''}
                          </span>
                          <span className="truncate">
                            <strong className="font-semibold text-[var(--ink-muted)]">J:</strong>{' '}
                            <span className="text-[var(--ink)]/90">{normalizePersonName(runner.jockey) || 'TBC'}</span>
                          </span>
                        </div>

                        {/* Line 3: F: form · T: trainer */}
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 text-xs text-[var(--ink-muted)]">
                          <span>
                            <strong className="font-semibold text-[var(--ink-muted)]">F:</strong>{' '}
                            <span className="font-mono text-[11px]">{formStr || '—'}</span>
                          </span>
                          {normalizePersonName(runner.trainer) && (
                            <span className="truncate">
                              <strong className="font-semibold text-[var(--ink-muted)]">T:</strong>{' '}
                              {normalizePersonName(runner.trainer)}
                            </span>
                          )}
                        </div>

                        {/* Line 4 (Tablet Portrait < 1024px only): Compact colour-coded fluc trail */}
                        {flucSeries && flucSeries.steps.length >= 2 && (
                          <div
                            data-testid="row-fluc-strip"
                            className="mt-0.5 flex flex-wrap items-center gap-x-1 text-[11px] tabular-nums lg:hidden"
                          >
                            {flucSeries.steps.map((st, idx) => (
                              <span key={`${st.price}-${idx}`} className="inline-flex items-center gap-1">
                                {idx > 0 && <span className="text-[var(--ink-muted)]/60">→</span>}
                                <span
                                  data-fluc-dir={st.direction}
                                  title={formatFlucStepTooltip(st)}
                                  className={
                                    st.direction === 'firmer'
                                      ? 'font-semibold text-[var(--pos)]'
                                      : st.direction === 'drifter'
                                      ? 'font-semibold text-[var(--neg)]'
                                      : 'text-[var(--ink-muted)]'
                                  }
                                >
                                  ${st.price.toFixed(2)}
                                </span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Right: Open | Flucs (lg+) | Market | Rated */}
                    <div className="flex shrink-0 items-start gap-1.5 tabular-nums xl:gap-2">
                      <div
                        data-testid="row-open-cell"
                        className="mr-1 flex h-9 w-[58px] items-center justify-center text-xs font-semibold text-[var(--ink-muted)] xl:mr-2 xl:w-[66px]"
                      >
                        {runner.opening_win > 1 ? `$${runner.opening_win.toFixed(2)}` : '—'}
                      </div>

                      {/* Desktop / Laptop Flucs Column (balanced spacing right of OPEN, clear breathing room before MARKET) */}
                      <div
                        data-testid="row-fluc-col"
                        className="mr-2 hidden h-9 w-[124px] items-center justify-center whitespace-nowrap text-[11px] tabular-nums lg:flex xl:mr-4 xl:w-[184px]"
                      >
                        {intermediateFlucs3.length === 0 ? (
                          <span className="text-[var(--ink-muted)]/55">—</span>
                        ) : (
                          <>
                            <span className="inline-flex items-center gap-0.5 xl:hidden">
                              {intermediateFlucs2.map((st, idx) => (
                                <span key={`${st.price}-${idx}`} className="inline-flex items-center gap-0.5">
                                  {idx > 0 && <span className="text-[var(--ink-muted)]/55">→</span>}
                                  <span
                                    data-fluc-dir={st.direction}
                                    title={formatFlucStepTooltip(st)}
                                    className={
                                      st.direction === 'firmer'
                                        ? 'font-semibold text-[var(--pos)]'
                                        : st.direction === 'drifter'
                                        ? 'font-semibold text-[var(--neg)]'
                                        : 'text-[var(--ink-muted)]'
                                    }
                                  >
                                    ${st.price.toFixed(2)}
                                  </span>
                                </span>
                              ))}
                            </span>
                            <span className="hidden items-center gap-0.5 xl:inline-flex">
                              {intermediateFlucs3.map((st, idx) => (
                                <span key={`${st.price}-${idx}`} className="inline-flex items-center gap-0.5">
                                  {idx > 0 && <span className="text-[var(--ink-muted)]/55">→</span>}
                                  <span
                                    data-fluc-dir={st.direction}
                                    title={formatFlucStepTooltip(st)}
                                    className={
                                      st.direction === 'firmer'
                                        ? 'font-semibold text-[var(--pos)]'
                                        : st.direction === 'drifter'
                                        ? 'font-semibold text-[var(--neg)]'
                                        : 'text-[var(--ink-muted)]'
                                    }
                                  >
                                    ${st.price.toFixed(2)}
                                  </span>
                                </span>
                              ))}
                            </span>
                          </>
                        )}
                      </div>

                      <div className="flex w-[64px] flex-col items-center xl:w-[68px]">
                        <div
                          className="font-display flex h-9 w-full items-center justify-center rounded bg-[var(--market-pill)] text-base font-bold text-[var(--ink)]"
                          title="Live Market Odds"
                        >
                          {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                        </div>
                        {isFav && favBadgeLabel && (
                          <span
                            data-testid="fav-badge"
                            className="mt-1 rounded bg-[#E05A2B]/15 px-1.5 py-0.5 text-[9.5px] font-bold uppercase leading-none text-[var(--brand-coral-text)]"
                          >
                            {favBadgeLabel}
                          </span>
                        )}
                        {spVal !== null && (
                          <span className="mt-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
                            SP ${spVal.toFixed(2)}
                          </span>
                        )}
                      </div>

                      <div className="flex w-[64px] flex-col items-center xl:w-[68px]">
                        <button
                          type="button"
                          data-testid={`runner-rated-btn-${runner.runner_number}`}
                          aria-label={`Open 25-factor Rating Breakdown for ${normalizeApostropheCasing(runner.name)} (Rated $${runner.rated_price.toFixed(2)})`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectRunner(runner);
                          }}
                          onKeyDown={(e) => e.stopPropagation()}
                          className="font-display flex h-9 w-full cursor-pointer items-center justify-center rounded border-[1.5px] border-[var(--rated-border)] bg-[var(--rated-bg)] text-base font-bold text-[var(--rated-text)] transition hover:bg-[var(--brand-petrol-btn)] hover:text-white focus:outline-none focus:ring-2 focus:ring-[var(--rated-border)]"
                          title={
                            noVigEdge
                              ? `Open Rating Breakdown · Rated $${runner.rated_price.toFixed(2)} vs fair market $${noVigEdge.fairOdds.toFixed(2)}`
                              : 'Open 25-factor Rating Breakdown'
                          }
                        >
                          ${runner.rated_price.toFixed(2)}
                        </button>
                        {isPriceCapped ? (
                          <span
                            data-testid="row-price-capped-label"
                            className="mt-1 text-[10px] font-medium text-[var(--ink-muted)] tabular-nums"
                          >
                            Capped $151
                          </span>
                        ) : hasPositiveNoVigEdge && noVigEdge ? (
                          <div className="mt-1 flex flex-col items-center leading-tight tabular-nums">
                            <span
                              title={`+${noVigEdge.edgePct.toFixed(1)}% above fair market price ($${noVigEdge.fairOdds.toFixed(2)})`}
                              aria-label={`Plus ${noVigEdge.edgePct.toFixed(1)} percent versus fair odds`}
                              className="text-[10px] font-semibold text-[var(--rated-text)]"
                            >
                              +{noVigEdge.edgePct.toFixed(1)}% vs fair
                            </span>
                          </div>
                        ) : null}
                      </div>

                      <button
                        type="button"
                        aria-label={isExpanded ? `Collapse form for ${normalizeApostropheCasing(runner.name)}` : `Expand form for ${normalizeApostropheCasing(runner.name)}`}
                        aria-expanded={isExpanded}
                        onClick={() => onToggleRunnerForm(runner.runner_number)}
                        className="mt-1.5 rounded p-1 text-[var(--ink-muted)] transition hover:text-[var(--rated-text)]"
                      >
                        {isExpanded ? (
                          <ChevronUp className="h-4 w-4 text-[var(--rated-text)] transition" />
                        ) : (
                          <ChevronDown className="h-4 w-4 text-[var(--ink-muted)]/55 transition group-hover:text-[var(--rated-text)]" />
                        )}
                      </button>
                    </div>
                  </div>

                  {/* Full Sportsbet-Style Form Card (per-runner expand or Expand All) */}
                  {isExpanded && (
                    <FullFormCard
                      runner={runner}
                      race={race}
                      trackCondition={trackCond}
                      onOpenBreakdown={onSelectRunner}
                    />
                  )}
                </div>
              );
            })}

            {/* Scratched Runners Grouped Dimmed at Bottom (TAB + Sportsbet Hybrid) */}
            {scratchedRunners.length > 0 && (
              <div data-testid="scratched-runners-section" className="bg-[var(--surface-band)]/45">
                <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)]/80 bg-[var(--surface-band)] px-4 py-1.5 text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                  <span>Scratched ({scratchedRunners.length})</span>
                  {scratchedSummary.hasAnyAppliedDeduction && (
                    <div className="mr-5 flex w-[134px] shrink-0 items-center justify-end gap-1.5 text-right tabular-nums xl:w-[144px] xl:gap-2">
                      <span className="w-[64px] text-right xl:w-[68px]">Win</span>
                      <span className="w-[64px] text-right xl:w-[68px]">Place</span>
                    </div>
                  )}
                </div>
                <div className="divide-y divide-[var(--hairline)]/60">
                  {scratchedRunners.map((runner) => {
                    const jScr = normalizePersonName(runner.jockey);
                    const tScr = normalizePersonName(runner.trainer);
                    const jtLine = [
                      jScr ? `J: ${jScr}` : '',
                      tScr ? `T: ${tScr}` : '',
                    ]
                      .filter(Boolean)
                      .join(' · ');
                    const metaLine = [
                      jtLine,
                      runner.scratchTimeLabel ? `Scratched ${runner.scratchTimeLabel}` : '',
                    ]
                      .filter(Boolean)
                      .join(' · ');
                    const hasWinDed = runner.winDeductionCents !== null && runner.winDeductionCents > 0;
                    const hasPlaceDed = runner.placeDeductionCents !== null && runner.placeDeductionCents > 0;

                    return (
                      <div
                        key={runner.runner_number}
                        data-testid={`scratched-runner-${runner.runner_number}`}
                        className="flex items-center justify-between gap-3 px-4 py-2.5"
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <JockeySilk
                            runnerName={runner.name}
                            runnerNumber={runner.runner_number}
                            silkUrl={runner.silk_url}
                            size={30}
                            scratched
                          />
                          <div className="min-w-0">
                            <div className="truncate text-sm font-medium text-[var(--ink-muted)] line-through">
                              {runner.runner_number}. {normalizeApostropheCasing(runner.name)}
                              {runner.barrier ? ` (${runner.barrier})` : ''}
                            </div>
                            {metaLine && (
                              <div className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]/85 tabular-nums">
                                {metaLine}
                              </div>
                            )}
                          </div>
                        </div>

                        <div
                          data-testid={`scratched-deductions-col-${runner.runner_number}`}
                          className="mr-5 flex w-[134px] shrink-0 flex-col items-end text-right tabular-nums xl:w-[144px]"
                        >
                          {runner.deductionStatus === 'applied' ? (
                            <>
                              <div className="flex w-full items-center justify-end gap-1.5 xl:gap-2">
                                <span className="font-display w-[64px] text-right text-sm font-bold text-[var(--ink-muted)] xl:w-[68px]">
                                  {hasWinDed ? formatDeductionDollars(runner.winDeductionCents) : '—'}
                                </span>
                                {hasPlaceDed ? (
                                  <span className="font-display w-[64px] text-right text-sm font-bold text-[var(--ink-muted)] xl:w-[68px]">
                                    {formatDeductionDollars(runner.placeDeductionCents)}
                                  </span>
                                ) : (
                                  scratchedSummary.hasAnyAppliedDeduction && (
                                    <span className="w-[64px] text-right text-xs text-[var(--ink-muted)]/60 xl:w-[68px]">
                                      —
                                    </span>
                                  )
                                )}
                              </div>
                              <span
                                data-testid="deductions-applied-label"
                                className="mt-0.5 block w-full text-right text-[10px] font-medium whitespace-nowrap text-[var(--ink-muted)]/80"
                              >
                                Deductions applied
                              </span>
                            </>
                          ) : runner.deductionStatus === 'none' ? (
                            <span className="block w-full text-right text-xs font-medium whitespace-nowrap text-[var(--ink-muted)]/85">
                              No deductions
                            </span>
                          ) : runner.deductionStatus === 'pre_market' ? (
                            <span className="block w-full text-right text-xs font-medium whitespace-nowrap text-[var(--ink-muted)]/85">
                              Pre-market / none
                            </span>
                          ) : (
                            <span className="block w-full text-right text-xs font-medium whitespace-nowrap text-[var(--ink-muted)]/75">
                              Scratched
                            </span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* TAB-Style Bottom Deductions Summary Bar */}
                {scratchedSummary.summaryText && (
                  <div
                    data-testid="race-deductions-footer"
                    className="border-t border-[var(--hairline)] bg-[var(--surface-band)] px-4 py-2.5"
                  >
                    <div className="flex flex-wrap items-center gap-1.5 text-xs font-semibold text-[var(--ink)] tabular-nums">
                      <span>{scratchedSummary.summaryText}</span>
                      <InfoPopover
                        label="Scratching deductions explained"
                        content="Bookmaker scratching deductions apply to fixed-odds bets placed before a final-field withdrawal and re-frame surviving prices. Formline adjusts OPEN → MARKET moves for field deductions so Firming/Drifting reflects real money."
                      />
                    </div>
                    <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                      Only final-field scratchings incur deductions. Rates from Ladbrokes (may vary slightly across bookmakers).
                    </p>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>

        {/* Expandable Speed Map Accordion (Left-Column Width, Collapsed by Default) */}
        <SpeedMapAccordion race={race} meeting={meeting} onSelectRunner={onSelectRunner} />
      </div>

      {/* RIGHT STICKY SIDEBAR: Formline Top 4 (Unified Preview + Prominent Exotics + Compact 4-Row List) */}
      <aside
        className={`min-w-0 lg:order-last lg:sticky lg:top-[72px] lg:self-start ${
          !isResulted ? 'order-first' : ''
        }`}
      >
        <div className="card-lift overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
          {/* Header: Formline Top 4 + Selections: X-Y-Z-W + Prominent Exotics directly beneath */}
          <div className="border-b border-[var(--hairline)] bg-[var(--surface-band)] px-4 py-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="h-4 w-1 rounded-full bg-[#E05A2B]" aria-hidden="true" />
                <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--rated-text)]">
                  Formline Top 4
                </h3>
              </div>
              {isNoOverlaySkipped && (
                <span
                  data-testid="top4-no-overlay-chip"
                  title="No runner has positive edge vs fair market within $1.50–$15.00"
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                >
                  No lean
                </span>
              )}
            </div>
            {selectionsStr && (
              <div className="font-display mt-1 text-base font-bold tracking-wide text-[var(--ink)] tabular-nums">
                Selections: {selectionsStr}
              </div>
            )}
          </div>

          {/* Pinned Value Top Pick Callout when win_selection sits outside Top 4 by Win % */}
          {outsideTopPickRunner && (() => {
            const vpEdge = noVigEdges.get(outsideTopPickRunner.runner_number) ?? null;
            const vpFinish = finishPosByRunner.get(outsideTopPickRunner.runner_number);
            return (
              <button
                type="button"
                data-testid="pinned-value-top-pick"
                onClick={() => onSelectRunner(outsideTopPickRunner)}
                className="flex w-full items-center justify-between gap-2.5 border-b border-[var(--hairline)] border-l-[3px] border-l-[#E05A2B] bg-[var(--value-tint)]/60 py-2.5 pl-[13px] pr-4 text-left transition hover:bg-[var(--value-tint)]"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <JockeySilk
                    runnerName={outsideTopPickRunner.name}
                    runnerNumber={outsideTopPickRunner.runner_number}
                    silkUrl={outsideTopPickRunner.silk_url}
                    size={30}
                  />
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-wide leading-none text-white">
                        Value Top Pick (#{outsideTopPickRunner.runner_number})
                      </span>
                      {vpFinish && vpFinish <= 4 && (
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[9.5px] font-bold leading-none tabular-nums ${medalBadgeClass(
                            vpFinish
                          )}`}
                        >
                          {formatPositionMedal(vpFinish)}
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 truncate text-[13px] font-bold text-[var(--ink)]">
                      {outsideTopPickRunner.runner_number}. {normalizeApostropheCasing(outsideTopPickRunner.name)}{' '}
                      <span className="font-normal text-[var(--ink-muted)] tabular-nums">
                        ({outsideTopPickRunner.barrier})
                      </span>
                    </div>
                    {vpEdge && (
                      <div className="mt-0.5 text-[10.5px] text-[var(--ink-muted)] tabular-nums">
                        Rated <strong className="text-[var(--rated-text)]">${outsideTopPickRunner.rated_price.toFixed(2)}</strong>
                        {` · +${vpEdge.edgePct.toFixed(1)}% vs fair`}
                      </div>
                    )}
                  </div>
                </div>
                <div className="shrink-0 text-right tabular-nums">
                  <div className="inline-flex min-w-[54px] items-center justify-center rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1 font-display text-[14px] font-bold leading-none text-[var(--ink)]">
                    {outsideTopPickRunner.live_win > 0 ? `$${outsideTopPickRunner.live_win.toFixed(2)}` : '—'}
                  </div>
                </div>
              </button>
            );
          })()}

          {/* ONE Unified Plain-English Race Preview Paragraph with Bold Runner Names */}
          <div className="border-b border-[var(--hairline)] px-4 py-3">
            <p
              data-testid="unified-race-preview"
              className="text-xs leading-relaxed text-[var(--ink-muted)]"
            >
              {previewSegments.map((seg, idx) =>
                seg.bold ? (
                  <strong key={idx} className="font-semibold text-[var(--ink)]">
                    {seg.text}
                  </strong>
                ) : (
                  <span key={idx}>{seg.text}</span>
                )
              )}
            </p>
          </div>

          {/* Runner | Win Header */}
          <div className="flex items-center justify-between border-b border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            <span>Runner</span>
            <span>Win</span>
          </div>

          {/* Compact 4-Row List */}
          <div className="divide-y divide-[var(--hairline)]">
            {topFourRunners.map((runner) => {
              const isActiveTopPick = Boolean(
                activeWinRunnerNum !== null && activeWinRunnerNum === runner.runner_number
              );
              const noVigEdge = noVigEdges.get(runner.runner_number) ?? null;
              const finishPos = finishPosByRunner.get(runner.runner_number);
              const compositeInt = getDisplayCompositeScore(runner);
              const spRaw =
                race.final_sp_by_runner?.[String(runner.runner_number)] ??
                race.final_sp_by_runner?.[runner.runner_number as unknown as string];
              const spVal = isResulted && typeof spRaw === 'number' && spRaw > 1 ? spRaw : null;
              const isSkippedTop = Boolean(
                !isNoOverlaySkipped &&
                  winSel &&
                  winSel.runner_number === runner.runner_number &&
                  winSel.skipped
              );

              return (
                <div
                  key={runner.runner_number}
                  role="button"
                  tabIndex={0}
                  onClick={() => onSelectRunner(runner)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectRunner(runner);
                    }
                  }}
                  className={`group flex cursor-pointer items-center justify-between gap-2.5 py-2.5 pr-4 transition hover:bg-[var(--surface-subtle)] focus:bg-[var(--surface-subtle)] focus:outline-none ${
                    isActiveTopPick ? 'border-l-[3px] border-l-[#E05A2B] pl-[13px]' : 'pl-4'
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <JockeySilk
                      runnerName={runner.name}
                      runnerNumber={runner.runner_number}
                      silkUrl={runner.silk_url}
                      size={30}
                    />
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-bold text-[var(--ink)] group-hover:text-[var(--rated-text)]">
                        {runner.runner_number}. {normalizeApostropheCasing(runner.name)}{' '}
                        <span className="font-normal text-[var(--ink-muted)] tabular-nums">
                          ({runner.barrier})
                        </span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1">
                        {isActiveTopPick && (
                          <span className="rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[9.5px] font-semibold leading-none text-white">
                            Top Pick
                          </span>
                        )}
                        {isSkippedTop && winSel && (
                          <span className="rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--ink-muted)]">
                            {formatSkipLabel(winSel.skip_reason, winSel.skip_badge)}
                          </span>
                        )}
                        <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--ink-muted)] tabular-nums">
                          Rating {compositeInt}
                        </span>
                        {finishPos && finishPos <= 4 && (
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[9.5px] font-bold leading-none tabular-nums ${medalBadgeClass(
                              finishPos
                            )}`}
                          >
                            {formatPositionMedal(finishPos)}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Right: Outlined Win Price Box + SP subline + Rated & +X.X% vs fair */}
                  <div className="shrink-0 text-right tabular-nums">
                    <div className="inline-flex min-w-[58px] items-center justify-center rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-2 py-1 font-display text-[15px] font-bold leading-none text-[var(--ink)]">
                      {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                    </div>
                    {spVal !== null && (
                      <div className="mt-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
                        SP ${spVal.toFixed(2)}
                      </div>
                    )}
                    <div
                      className="mt-0.5 flex items-center justify-end gap-1 text-[10.5px] leading-tight text-[var(--ink-muted)]"
                      title={
                        noVigEdge
                          ? `Fair market $${noVigEdge.fairOdds.toFixed(2)}`
                          : undefined
                      }
                    >
                      <span>
                        Rated{' '}
                        <strong className="font-semibold text-[var(--rated-text)]">
                          ${runner.rated_price.toFixed(2)}
                        </strong>
                      </span>
                      {runner.rated_price < 150.99 &&
                        noVigEdge &&
                        noVigEdge.pNoVig >= MODEL_LEAN_MIN_NO_VIG_PROB &&
                        noVigEdge.edgePct > 0 &&
                        !(runner.live_win > 0 && runner.live_win < 1.5) && (
                        <span
                          title={`+${noVigEdge.edgePct.toFixed(1)}% above fair market price ($${noVigEdge.fairOdds.toFixed(2)})`}
                          className="font-semibold text-[var(--rated-text)]"
                        >
                          +{noVigEdge.edgePct.toFixed(1)}% vs fair
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Prominent Race-Level Exotics (Trifecta & First 4) below Selections, Preview & all 4 runner cards */}
          {prominentExotics.length > 0 && (
            <div
              data-testid="prominent-exotics-block"
              className="space-y-1.5 border-t border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 py-3 text-[11px] tabular-nums"
            >
              <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                Tracked Exotics
              </div>
              {prominentExotics.map(({ key, label, ticket, settled }) => {
                const matchedCombos = settled?.matched_combos || [];
                const stakeVal =
                  settled && typeof settled.effective_stake === 'number'
                    ? settled.effective_stake
                    : settled && typeof settled.stake === 'number'
                    ? settled.stake
                    : ticket.unit_stake;
                const combosVal = ticket.combinations ?? settled?.combinations;
                const flexiVal = ticket.flexi_pct ?? settled?.flexi_pct;
                const isSettledActive = Boolean(settled && !settled.void && !settled.skipped);
                return (
                  <div
                    key={key}
                    data-testid={`prominent-exotic-${key}`}
                    className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-[var(--ink)]">{label}</span>
                      {ticket.skipped ? (
                        <span className="rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                          Skipped
                        </span>
                      ) : isSettledActive && settled ? (
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            settled.won
                              ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                              : 'bg-[var(--neg-bg)]/70 text-[var(--neg)]'
                          }`}
                        >
                          {settled.won
                            ? `WON +$${settled.profit.toFixed(2)}`
                            : `Unplaced -$${Math.abs(settled.profit).toFixed(2)}`}
                        </span>
                      ) : (
                        <span className="text-[10px] text-[var(--ink-muted)]">
                          ${stakeVal.toFixed(0)} · {combosVal} combos · {flexiVal.toFixed(1)}% flexi
                        </span>
                      )}
                    </div>
                    {!ticket.skipped && (
                      <div className="mt-0.5 break-all font-mono text-[11px] font-semibold text-[var(--rated-text)]">
                        {ticket.display}
                      </div>
                    )}
                    {!ticket.skipped && isSettledActive && settled && (
                      <div
                        data-testid={`prominent-exotic-math-${key}`}
                        className="mt-0.5 text-[10px] text-[var(--ink-muted)]"
                      >
                        Stake ${stakeVal.toFixed(2)} · {combosVal} combos · {flexiVal.toFixed(1)}% flexi · Return $
                        {(settled.return ?? 0).toFixed(2)}
                      </div>
                    )}
                    {matchedCombos.length > 0 && (
                      <div
                        data-testid={`prominent-exotic-dh-combos-${key}`}
                        className="mt-1 flex flex-wrap gap-1 text-[10px] font-semibold text-[var(--pos)]"
                      >
                        {matchedCombos.map((mc, idx) => (
                          <span
                            key={`${mc.combo}-${idx}`}
                            className="rounded bg-[var(--pos-bg)] px-1.5 py-0.5"
                          >
                            {mc.combo}: ${mc.dividend.toFixed(2)}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
