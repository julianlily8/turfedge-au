import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronUp, Wind } from 'lucide-react';
import type { MeetingDoc, RaceDoc, ScoredRunner } from '../lib/types';
import { MODEL_LEAN_MIN_NO_VIG_PROB, type RunnerNoVigEdge } from '../lib/modelMetrics';
import {
  classifyRunnerMarketMove,
  formatFlucStepTooltip,
  formatFormString,
  formatJumpTimeSydney,
  formatRailPosition,
  formatRunnerFlucStrip,
  formatSkipLabel,
  formatTrackCondition,
  getRunnerFlucSteps,
  isRatedPriceCapped,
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
import {
  V2_0_LIVE_START_DATE,
  isReassessedBackdatedDoc,
  type HistoryScope,
} from '../lib/historyScope';
import { FullFormCard } from './FullFormCard';
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';
import { SpeedMapAccordion } from './SpeedMapAccordion';

interface MobileRaceViewProps {
  dates: string[];
  selectedDate: string;
  onDateChange: (d: string) => void;
  historyScope?: HistoryScope;
  onHistoryScopeChange?: (s: HistoryScope) => void;
  hiddenEarlierDatesCount?: number;
  meetings: MeetingDoc[];
  activeMeeting: MeetingDoc | null;
  onSelectMeeting: (slug: string) => void;
  meetingRaces: RaceDoc[];
  activeRace: RaceDoc | null;
  onSelectRace: (raceId: string) => void;
  topFourRunners: ScoredRunner[];
  noVigEdges: Map<number, RunnerNoVigEdge>;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onSelectRunner: (runner: ScoredRunner) => void;
  expandedRunnerNums: Set<number>;
  onToggleRunnerForm: (runnerNumber: number) => void;
  onToggleExpandAll: () => void;
  onOpenRatingsHelp?: () => void;
  initialResultedTab?: ResultedMobileTab;
}

type ResultedMobileTab = 'results' | 'card' | 'top4';

const MOBILE_SORT_OPTIONS: { key: RunnerSortMode; label: string }[] = [
  { key: 'number', label: 'No.' },
  { key: 'composite', label: 'Rating' },
  { key: 'rating', label: 'Rated' },
  { key: 'market', label: 'Market' },
  { key: 'edge', label: 'Edge' },
];

function medalClass(pos: number): string {
  if (pos === 1) return 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]';
  if (pos === 2) return 'border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] text-[var(--rated-text)]';
  if (pos === 3) return 'border-[#E05A2B]/40 bg-[var(--value-tint)] text-[var(--brand-coral-text)]';
  return 'border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]';
}

export function MobileRaceView({
  dates,
  selectedDate,
  onDateChange,
  historyScope = 'v2.0_live',
  onHistoryScopeChange,
  hiddenEarlierDatesCount = 0,
  meetings,
  activeMeeting,
  onSelectMeeting,
  meetingRaces,
  activeRace,
  onSelectRace,
  topFourRunners,
  noVigEdges,
  loading = false,
  error = null,
  onRetry,
  onSelectRunner,
  expandedRunnerNums,
  onToggleRunnerForm,
  onToggleExpandAll,
  onOpenRatingsHelp,
  initialResultedTab = 'results',
}: MobileRaceViewProps) {
  const [showTop4, setShowTop4] = useState<boolean>(true);
  const [fastForm, setFastForm] = useState<boolean>(false);
  const [overviewOpen, setOverviewOpen] = useState<boolean>(false);
  const [sortMode, setSortMode] = useState<RunnerSortMode>('number');
  const [resultedTab, setResultedTab] = useState<ResultedMobileTab>(initialResultedTab);
  const [showFullField, setShowFullField] = useState<boolean>(false);

  const isResulted = Boolean(
    activeRace && (activeRace.settled || (activeRace.results && activeRace.results.length > 0))
  );

  // Reset per-race mobile defaults cleanly when switching races
  useEffect(() => {
    setOverviewOpen(false);
    setShowFullField(false);
    setResultedTab('results');
  }, [activeRace?.race_id]);

  const {
    active: activeRunners,
    favRunnerNumbers,
    favBadgeLabel,
  } = useMemo(
    () => partitionAndSortRunners(activeRace?.scored_runners || [], sortMode, noVigEdges),
    [activeRace?.scored_runners, sortMode, noVigEdges]
  );
  const allExpanded =
    activeRunners.length > 0 &&
    activeRunners.every((r) => expandedRunnerNums.has(r.runner_number));
  const scratchedSummary = useMemo(() => buildScratchedRunnersSummary(activeRace), [activeRace]);
  const scratchedRunners = scratchedSummary.runners;

  const podiumData = useMemo(
    () =>
      activeRace
        ? extractRaceResultsPodium(activeRace)
        : { podium: [], fullField: [], topPickOutcome: null, deadHeatPositions: [], deadHeatSummary: null },
    [activeRace]
  );

  const activeWinRunnerNum = useMemo(
    () => getActiveWinSelectionRunnerNumber(activeRace),
    [activeRace]
  );
  const isNoOverlaySkipped = Boolean(
    activeRace?.win_selection?.skipped && activeRace.win_selection.skip_reason === 'no_qualifying_overlay'
  );
  const prominentExotics = useMemo(() => {
    if (!activeRace) return [];
    const keys = getVisibleExotics();
    return keys
      .map((key) => {
        const ticket = activeRace.exotics?.[key];
        const settled = activeRace.settlement?.[key];
        if (!ticket) return null;
        return {
          key,
          label: BET_TYPE_LABELS[key] || ticket.type,
          ticket,
          settled: settled ?? null,
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [activeRace]);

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
    () =>
      activeRace && activeMeeting
        ? buildUnifiedRacePreview(activeRace, activeMeeting, topFourRunners, noVigEdges)
        : '',
    [activeRace, activeMeeting, topFourRunners, noVigEdges]
  );
  const previewSegments = useMemo(
    () =>
      splitPreviewBoldSegments(
        unifiedPreview,
        outsideTopPickRunner ? [...topFourRunners, outsideTopPickRunner] : topFourRunners
      ),
    [unifiedPreview, topFourRunners, outsideTopPickRunner]
  );

  const renderTop4FourUpCard = (expandOverviewByDefault: boolean) => {
    if (!activeRace || topFourRunners.length === 0) return null;
    const isOverviewShown = expandOverviewByDefault ? true : overviewOpen;
    return (
      <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        <div className="border-b border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <span className="h-3.5 w-1 rounded-full bg-[#E05A2B]" aria-hidden="true" />
              <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--rated-text)]">
                Formline Top 4
              </span>
              {isNoOverlaySkipped && (
                <span
                  data-testid="top4-no-overlay-chip"
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[9.5px] font-semibold text-[var(--ink-muted)]"
                >
                  No lean
                </span>
              )}
            </div>
            <span className="font-display text-sm font-bold tracking-wide text-[var(--ink)] tabular-nums">
              Selections: {selectionsStr}
            </span>
          </div>
        </div>

        {/* Pinned Value Top Pick Callout when win_selection sits outside Top 4 by Win % */}
        {outsideTopPickRunner && (() => {
          const vpEdge = noVigEdges.get(outsideTopPickRunner.runner_number) ?? null;
          return (
            <button
              type="button"
              data-testid="pinned-value-top-pick"
              onClick={() => onSelectRunner(outsideTopPickRunner)}
              className="flex w-full items-center justify-between gap-2 border-b border-[var(--hairline)] border-l-[3px] border-l-[#E05A2B] bg-[var(--value-tint)]/60 px-3 py-2 text-left"
            >
              <div className="flex min-w-0 items-center gap-2">
                <JockeySilk
                  runnerName={outsideTopPickRunner.name}
                  runnerNumber={outsideTopPickRunner.runner_number}
                  silkUrl={outsideTopPickRunner.silk_url}
                  size={30}
                />
                <div className="min-w-0">
                  <div className="text-[9.5px] font-bold uppercase tracking-wide text-[var(--brand-coral-text)]">
                    Value Top Pick (#{outsideTopPickRunner.runner_number})
                  </div>
                  <div className="truncate text-xs font-bold text-[var(--ink)]">
                    #{outsideTopPickRunner.runner_number} {normalizeApostropheCasing(outsideTopPickRunner.name)}
                  </div>
                  {vpEdge && !isRatedPriceCapped(outsideTopPickRunner) && (
                    <div className="text-[10px] text-[var(--ink-muted)] tabular-nums">
                      R:${outsideTopPickRunner.rated_price.toFixed(2)} · +{vpEdge.edgePct.toFixed(1)}% vs fair
                    </div>
                  )}
                </div>
              </div>
              <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1 font-display text-sm font-bold text-[var(--ink)] tabular-nums">
                {outsideTopPickRunner.live_win > 0 ? `$${outsideTopPickRunner.live_win.toFixed(2)}` : '—'}
              </span>
            </button>
          );
        })()}

        {/* 4-Up Horizontal Grid (zero sideways scroll on 360px & 390px) */}
        <div className="grid grid-cols-4 gap-1.5 p-2">
          {topFourRunners.map((runner) => {
            const isFirst = Boolean(
              activeWinRunnerNum !== null && activeWinRunnerNum === runner.runner_number
            );
            const finishPos = finishPosByRunner.get(runner.runner_number);
            return (
              <button
                key={runner.runner_number}
                type="button"
                onClick={() => onSelectRunner(runner)}
                className={`flex min-w-0 flex-col items-center justify-between overflow-hidden rounded-md border bg-[var(--surface)] pt-1.5 text-center transition active:scale-[0.98] ${
                  isFirst ? 'border-[#E05A2B]' : 'border-[var(--hairline)]'
                }`}
              >
                <div className="flex w-full items-center justify-center gap-1 px-1">
                  <span className="font-display text-xs font-bold leading-none text-[var(--ink)] tabular-nums">
                    #{runner.runner_number}
                  </span>
                  {finishPos && finishPos <= 4 && (
                    <span
                      className={`rounded px-1 py-0.5 text-[8.5px] font-bold leading-none tabular-nums ${medalClass(
                        finishPos
                      )}`}
                    >
                      {formatPositionMedal(finishPos)}
                    </span>
                  )}
                </div>

                <div className="my-1.5">
                  <JockeySilk
                    runnerName={runner.name}
                    runnerNumber={runner.runner_number}
                    silkUrl={runner.silk_url}
                    size={30}
                  />
                </div>

                <div className="w-full px-1 pb-1.5 tabular-nums">
                  <div className="font-display text-[15px] font-extrabold leading-none text-[var(--ink)]">
                    {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                  </div>
                  <div className="mt-0.5 truncate text-[9.5px] font-medium leading-none text-[var(--ink-muted)]">
                    R:${runner.rated_price.toFixed(2)}
                  </div>
                </div>

                {isFirst ? (
                  <div className="w-full bg-[var(--brand-petrol-btn)] py-0.5 text-[9px] font-bold uppercase tracking-wider text-white">
                    Top Pick
                  </div>
                ) : (
                  <div className="h-[15px] w-full bg-[var(--surface-band)] text-[8.5px] font-semibold leading-[15px] text-[var(--ink-muted)] tabular-nums">
                    Rtg {getDisplayCompositeScore(runner)}
                  </div>
                )}
              </button>
            );
          })}
        </div>

        {/* Collapsible Race Overview Row */}
        {unifiedPreview && (
          <div className="border-t border-[var(--hairline)] bg-[var(--surface-band)]">
            {!expandOverviewByDefault && (
              <button
                type="button"
                aria-expanded={overviewOpen}
                onClick={() => setOverviewOpen((v) => !v)}
                className="flex min-h-[40px] w-full items-center justify-between px-3 py-2 text-left text-xs font-semibold text-[var(--ink)]"
              >
                <span>Race overview</span>
                {overviewOpen ? (
                  <ChevronUp className="h-4 w-4 text-[var(--ink-muted)]" />
                ) : (
                  <ChevronDown className="h-4 w-4 text-[var(--ink-muted)]" />
                )}
              </button>
            )}
            {isOverviewShown && (
              <p
                data-testid="unified-race-preview"
                className={`px-3 pb-3 text-xs leading-relaxed text-[var(--ink-muted)] ${
                  expandOverviewByDefault ? 'pt-2.5' : 'border-t border-[var(--hairline)]/60 pt-2'
                }`}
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
            )}
          </div>
        )}

        {/* Prominent Race-Level Exotics (Trifecta & First 4) below Selections, 4-Up Grid & Race Overview */}
        {prominentExotics.length > 0 && (
          <div
            data-testid="prominent-exotics-block"
            className="space-y-1 border-t border-[var(--hairline)] bg-[var(--surface-band)]/60 px-3 py-2 text-[10.5px] tabular-nums"
          >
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
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-[var(--ink)]">{label}</span>
                    {ticket.skipped ? (
                      <span className="text-[10px] font-semibold text-[var(--ink-muted)]">Skipped</span>
                    ) : isSettledActive && settled ? (
                      <span
                        className={`rounded px-1.5 py-0.5 text-[9.5px] font-bold ${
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
                        ${stakeVal.toFixed(0)} · {combosVal}c · {flexiVal.toFixed(1)}%
                      </span>
                    )}
                  </div>
                  {!ticket.skipped && (
                    <div className="mt-0.5 break-all font-mono font-semibold text-[var(--rated-text)]">
                      {ticket.display}
                    </div>
                  )}
                  {!ticket.skipped && isSettledActive && settled && (
                    <div
                      data-testid={`prominent-exotic-math-${key}`}
                      className="mt-0.5 text-[9.5px] text-[var(--ink-muted)]"
                    >
                      Stake ${stakeVal.toFixed(2)} · {combosVal} combos · {flexiVal.toFixed(1)}% flexi · Return $
                      {(settled.return ?? 0).toFixed(2)}
                    </div>
                  )}
                  {matchedCombos.length > 0 && (
                    <div className="mt-0.5 flex flex-wrap gap-1 text-[9.5px] font-semibold text-[var(--pos)]">
                      {matchedCombos.map((mc, idx) => (
                        <span key={`${mc.combo}-${idx}`} className="rounded bg-[var(--pos-bg)] px-1 py-0.5">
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
    );
  };

  const renderRunnerCards = () => {
    if (!activeRace || !activeMeeting) return null;
    const winSel = activeRace.win_selection || null;
    const trackCond = activeRace.track_condition || activeMeeting.track_condition;

    return (
      <div className="space-y-2.5">
        {/* Compact 4-way Sort Bar */}
        <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
          <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            <span data-testid="runner-count-header">
              {activeRunners.length} active
              {scratchedRunners.length > 0 ? ` · ${scratchedRunners.length} SCR` : ''}
            </span>
            <span className="inline-flex items-center gap-0.5 text-[10px] font-semibold normal-case tracking-normal text-[var(--ink-muted)]">
              <span>Rated</span>
              <InfoPopover
                label="Why Rated odds differ from Market"
                content="Rated odds are 100%-book fair prices; Market includes bookmaker margin (typically 115–130%)."
              />
            </span>
          </span>
          <div className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-0.5 text-[11px] font-semibold">
            {MOBILE_SORT_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                onClick={() => setSortMode(opt.key)}
                className={`min-h-[40px] rounded px-2.5 py-1 transition ${
                  sortMode === opt.key
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'text-[var(--ink-muted)]'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {scratchedSummary.headerChipText && (
          <div
            data-testid="race-deduction-chip"
            className="flex items-center justify-between gap-2 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-1.5 text-[11px] font-semibold text-[var(--ink-muted)] tabular-nums"
          >
            <span>{scratchedSummary.headerChipText}</span>
            <InfoPopover
              label="Scratching deductions explained"
              content="Bookmaker scratching deductions apply to earlier fixed-odds tickets and re-frame surviving prices. Formline adjusts OPEN → MARKET moves for field deductions automatically."
            />
          </div>
        )}

        {/* Card-Per-Runner List */}
        {activeRunners.map((runner) => {
          const isTopPick = Boolean(
            activeWinRunnerNum !== null && activeWinRunnerNum === runner.runner_number
          );
          const isFav = favRunnerNumbers.has(runner.runner_number);
          const noVigEdge = noVigEdges.get(runner.runner_number) ?? null;
          const formStr = formatFormString(runner.last_twenty_starts);
          const finishPos = finishPosByRunner.get(runner.runner_number);
          const spRaw =
            activeRace.final_sp_by_runner?.[String(runner.runner_number)] ??
            activeRace.final_sp_by_runner?.[runner.runner_number as unknown as string];
          const spVal = isResulted && typeof spRaw === 'number' && spRaw > 1 ? spRaw : null;
          const compositeInt = getDisplayCompositeScore(runner);
          const marketMove = classifyRunnerMarketMove(runner, activeRace.scored_runners, activeRace.scratched_runners);
          const flucSeries = getRunnerFlucSteps(runner, { maxPoints: 99 });
          const inlineFlucStrip = formatRunnerFlucStrip(runner, { maxPoints: 99 });
          const isUnderMinFloor =
            (typeof runner.live_win === 'number' && runner.live_win > 0 && runner.live_win < 1.5) ||
            Boolean(isTopPick && winSel?.skipped && /1\.50|odds-on|min/i.test(`${winSel.skip_badge || ''} ${winSel.skip_reason || ''}`));
          const isPriceCapped = isRatedPriceCapped(runner);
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
              className={`overflow-hidden rounded-lg border bg-[var(--surface)] ${
                isTopPick
                  ? 'border-[var(--rated-border)] border-l-[3px] border-l-[#E05A2B]'
                  : 'border-[var(--hairline)]'
              }`}
            >
              <div
                role="button"
                tabIndex={0}
                aria-expanded={isExpanded}
                data-testid={`runner-row-${runner.runner_number}`}
                onClick={() => onToggleRunnerForm(runner.runner_number)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onToggleRunnerForm(runner.runner_number);
                  }
                }}
                className="flex cursor-pointer items-start justify-between gap-2 px-3 py-2.5 active:bg-[var(--surface-subtle)]"
              >
                {/* Left: Uniform 30x30 Silk + Runner Details */}
                <div className="flex min-w-0 items-start gap-2">
                  <div className="mt-0.5 shrink-0">
                    <JockeySilk
                      runnerName={runner.name}
                      runnerNumber={runner.runner_number}
                      silkUrl={runner.silk_url}
                      size={30}
                    />
                  </div>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1">
                      <span className="inline-flex items-center gap-1 text-[13.5px] font-bold leading-snug text-[var(--ink)]">
                        <span>
                          {runner.runner_number}. {normalizeApostropheCasing(runner.name)}{' '}
                          <span className="font-normal text-[var(--ink-muted)] tabular-nums">
                            ({runner.barrier})
                          </span>
                        </span>
                        {isExpanded ? (
                          <ChevronUp className="h-3.5 w-3.5 shrink-0 text-[var(--rated-text)]" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]/60" />
                        )}
                      </span>
                      <span
                        data-testid={`runner-rating-pill-${runner.runner_number}`}
                        className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--ink-muted)] tabular-nums"
                      >
                        Rating {compositeInt}
                      </span>
                      {isTopPick && (
                        <span className="rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[9.5px] font-semibold leading-none text-white">
                          Top Pick
                        </span>
                      )}
                      <span
                        data-testid={`mobile-form-pill-${runner.runner_number}`}
                        className={`rounded border px-1.5 py-0.5 text-[9.5px] font-semibold leading-none ${
                          isExpanded
                            ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                            : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--rated-text)]'
                        }`}
                      >
                        {isExpanded ? 'Hide Form' : 'Form'}
                      </span>
                      {finishPos && finishPos <= 4 && (
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[9.5px] font-bold leading-none tabular-nums ${medalClass(
                            finishPos
                          )}`}
                        >
                          {formatPositionMedal(finishPos)}
                        </span>
                      )}
                      {isTopPick && winSel?.skipped && (
                        <span className="rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--ink-muted)]">
                          {formatSkipLabel(winSel.skip_reason, winSel.skip_badge)}
                        </span>
                      )}
                      {marketMove.pillLabel && (
                        <span
                          data-testid="runner-move-pill"
                          title={marketMove.tooltip}
                          className={`rounded border px-1.5 py-0.5 text-[9.5px] font-semibold leading-none ${
                            marketMove.direction === 'firming'
                              ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                              : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                          }`}
                        >
                          {marketMove.pillLabel}
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)] tabular-nums">
                      <strong className="font-semibold">W:</strong> {runner.weight_carried.toFixed(1)}kg
                      {runner.apprentice_claim_kg > 0 ? `(-${runner.apprentice_claim_kg})` : ''} ·{' '}
                      <strong className="font-semibold">J:</strong>{' '}
                      <span className="text-[var(--ink)]/90">{normalizePersonName(runner.jockey) || 'TBC'}</span>
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
                      <strong className="font-semibold">F:</strong>{' '}
                      <span className="font-mono text-[10.5px]">{formStr || '—'}</span>
                      {normalizePersonName(runner.trainer) && (
                        <>
                          {' '}
                          · <strong className="font-semibold">T:</strong> {normalizePersonName(runner.trainer)}
                        </>
                      )}
                    </div>
                  </div>
                </div>

                {/* Right: 2 Crisp Boxed Price Buttons (Market + Rated) + Shared Aligned Subline */}
                <div className="flex shrink-0 flex-col items-end tabular-nums">
                  <div className="flex items-start gap-1.5">
                    <div className="flex w-[54px] flex-col items-center">
                      <span className="mb-0.5 text-[9px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                        Mkt
                      </span>
                      <div className="font-display flex h-[38px] w-full items-center justify-center rounded bg-[var(--market-pill)] text-[14px] font-bold text-[var(--ink)]">
                        {runner.live_win > 0 ? `$${runner.live_win.toFixed(2)}` : '—'}
                      </div>
                      {isFav && favBadgeLabel && (
                        <span
                          data-testid="fav-badge"
                          className="mt-1 rounded bg-[#E05A2B]/15 px-1.5 py-0.5 text-[9px] font-bold uppercase leading-none text-[var(--brand-coral-text)]"
                        >
                          {favBadgeLabel}
                        </span>
                      )}
                    </div>

                    <div className="flex w-[56px] flex-col items-center">
                      <span className="mb-0.5 text-[9px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                        Rated
                      </span>
                      <button
                        type="button"
                        data-testid={`runner-rated-btn-${runner.runner_number}`}
                        aria-label={`Open 25-factor Rating Breakdown for ${normalizeApostropheCasing(runner.name)} (Rated $${runner.rated_price.toFixed(2)})`}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectRunner(runner);
                        }}
                        onKeyDown={(e) => e.stopPropagation()}
                        title={
                          noVigEdge
                            ? `Open Rating Breakdown · Rated $${runner.rated_price.toFixed(2)} vs fair market $${noVigEdge.fairOdds.toFixed(2)}`
                            : 'Open 25-factor Rating Breakdown'
                        }
                        className="font-display flex min-h-[40px] w-full cursor-pointer items-center justify-center rounded border-[1.5px] border-[var(--rated-border)] bg-[var(--rated-bg)] text-[14px] font-bold text-[var(--rated-text)] active:bg-[var(--brand-petrol-btn)] active:text-white"
                      >
                        ${runner.rated_price.toFixed(2)}
                      </button>
                    </div>
                  </div>

                  {(spVal !== null || isPriceCapped || (hasPositiveNoVigEdge && noVigEdge)) && (
                    <div
                      data-testid="mobile-price-subline"
                      className="mt-1 flex min-w-full items-center justify-between gap-2 text-[9.5px] leading-none"
                    >
                      {spVal !== null ? (
                        <span
                          data-testid="mobile-sp-label"
                          className="shrink-0 whitespace-nowrap font-medium text-[var(--ink-muted)]"
                        >
                          SP $
                          {Math.abs(spVal - Math.round(spVal)) < 0.005 && spVal >= 10
                            ? spVal.toFixed(0)
                            : spVal.toFixed(2)}
                        </span>
                      ) : (
                        <span />
                      )}
                      {isPriceCapped ? (
                        <span
                          data-testid="row-price-capped-label"
                          className="shrink-0 whitespace-nowrap font-medium text-[var(--ink-muted)]"
                        >
                          Capped $151
                        </span>
                      ) : hasPositiveNoVigEdge && noVigEdge ? (
                        <span
                          data-testid="mobile-vs-fair-label"
                          title={`+${noVigEdge.edgePct.toFixed(1)}% above fair market price ($${noVigEdge.fairOdds.toFixed(2)})`}
                          aria-label={`Plus ${noVigEdge.edgePct.toFixed(1)} percent versus fair odds`}
                          className="shrink-0 whitespace-nowrap font-semibold text-[var(--rated-text)]"
                        >
                          +{noVigEdge.edgePct.toFixed(1)}% vs fair
                        </span>
                      ) : null}
                    </div>
                  )}
                </div>
              </div>

              {/* Compact Colour-Coded Flucs / Open → Current Move Strip (full card width so 360px never clips!) */}
              {(flucSeries ||
                (runner.opening_win > 1 &&
                  runner.live_win > 1 &&
                  Math.abs(runner.opening_win - runner.live_win) >= 0.05)) && (
                <div className="flex items-center justify-between gap-2 border-t border-[var(--hairline)]/70 bg-[var(--surface-band)] px-3 py-1.5 text-[11px] tabular-nums">
                  {flucSeries && flucSeries.steps.length >= 2 ? (
                    <span
                      data-testid="row-fluc-strip"
                      title={inlineFlucStrip || undefined}
                      className="flex min-w-0 flex-wrap items-center gap-x-1 text-[10.5px]"
                    >
                      {flucSeries.hasExplicitOpen && (
                        <span className="font-semibold text-[var(--ink-muted)]">Open</span>
                      )}
                      {flucSeries.steps.map((st, idx) => (
                        <span key={`${st.price}-${idx}`} className="inline-flex items-center gap-0.5">
                          {idx > 0 && (
                            <span className="text-[var(--ink-muted)]/60">
                              {idx === 1 && flucSeries.wasTruncated ? '→ … →' : '→'}
                            </span>
                          )}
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
                  ) : (
                    <span className="text-[var(--ink-muted)]">
                      Open:{' '}
                      <strong className="text-[var(--ink)]">
                        ${runner.opening_win.toFixed(2)} → ${runner.live_win.toFixed(2)}
                      </strong>
                    </span>
                  )}
                  {runner.opening_win > 1 &&
                    runner.live_win > 1 &&
                    Math.abs(runner.opening_win - runner.live_win) >= 0.05 && (
                      <span
                        title={marketMove.tooltip}
                        className={`shrink-0 font-semibold ${
                          marketMove.direction === 'firming'
                            ? 'text-[var(--pos)]'
                            : marketMove.direction === 'drifting'
                            ? 'text-[var(--neg)]'
                            : 'text-[var(--ink-muted)]'
                        }`}
                      >
                        {marketMove.drawerLabel}
                        {Math.abs(marketMove.movePct) >= 1
                          ? ` (${marketMove.movePct > 0 ? '+' : ''}${Math.round(marketMove.movePct)}%)`
                          : ''}
                      </span>
                    )}
                </div>
              )}

              {/* Optional Fast Form Strip */}
              {fastForm && (
                <div className="flex flex-wrap items-center gap-1.5 border-t border-[var(--hairline)]/70 bg-[var(--surface-band)] px-3 py-1.5 text-[10.5px] tabular-nums">
                  <span className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 font-semibold text-[var(--ink)]">
                    Rating {compositeInt}/100
                  </span>
                  {runner.speedmap_label && (
                    <span className="rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 font-medium text-[var(--ink-muted)]">
                      {runner.speedmap_label}
                    </span>
                  )}
                  {noVigEdge && (
                    <span className="text-[var(--ink-muted)]">
                      Fair ${noVigEdge.fairOdds.toFixed(2)}
                      {hasPositiveNoVigEdge && (
                        <strong className="ml-1 text-[var(--rated-text)]">
                          (+{noVigEdge.edgePct.toFixed(1)}%)
                        </strong>
                      )}
                    </span>
                  )}
                </div>
              )}

              {/* Full Sportsbet-Style Form Card (per-runner expand or Expand All) */}
              {isExpanded && (
                <FullFormCard
                  runner={runner}
                  race={activeRace}
                  trackCondition={trackCond}
                  onOpenBreakdown={onSelectRunner}
                  compact
                />
              )}
            </div>
          );
        })}

        {/* Scratched Runners Compact Footer (TAB + Sportsbet Hybrid) */}
        {scratchedRunners.length > 0 && (
          <div
            data-testid="scratched-runners-section"
            className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
          >
            <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
              <span>Scratched ({scratchedRunners.length})</span>
              {scratchedSummary.hasAnyAppliedDeduction && (
                <span className="font-semibold normal-case tracking-normal text-[var(--ink-muted)]">
                  Win / Place
                </span>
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
                const hasWinDed = runner.winDeductionCents !== null && runner.winDeductionCents > 0;
                const hasPlaceDed = runner.placeDeductionCents !== null && runner.placeDeductionCents > 0;

                return (
                  <div
                    key={runner.runner_number}
                    data-testid={`scratched-runner-${runner.runner_number}`}
                    className="flex items-start justify-between gap-2.5 bg-[var(--surface-band)]/35 px-3 py-2.5"
                  >
                    <div className="flex min-w-0 items-start gap-2.5">
                      <div className="mt-0.5 shrink-0">
                        <JockeySilk
                          runnerName={runner.name}
                          runnerNumber={runner.runner_number}
                          silkUrl={runner.silk_url}
                          size={28}
                          scratched
                        />
                      </div>
                      <div className="min-w-0">
                        <span className="block truncate text-xs font-medium text-[var(--ink-muted)] line-through">
                          {runner.runner_number}. {normalizeApostropheCasing(runner.name)}
                          {runner.barrier ? ` (${runner.barrier})` : ''}
                        </span>
                        {jtLine && (
                          <span className="mt-0.5 block truncate text-[10.5px] text-[var(--ink-muted)]/85">
                            {jtLine}
                          </span>
                        )}
                        {runner.scratchTimeLabel && (
                          <span className="mt-0.5 block text-[10px] text-[var(--ink-muted)]/75 tabular-nums">
                            Scratched {runner.scratchTimeLabel}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="shrink-0 text-right tabular-nums">
                      {runner.deductionStatus === 'applied' ? (
                        <>
                          <div className="font-display whitespace-nowrap text-xs font-bold leading-snug text-[var(--ink-muted)]">
                            {hasWinDed ? `${formatDeductionDollars(runner.winDeductionCents)} W` : ''}
                            {hasWinDed && hasPlaceDed ? ' · ' : ''}
                            {hasPlaceDed ? `${formatDeductionDollars(runner.placeDeductionCents)} P` : ''}
                          </div>
                          <div className="whitespace-nowrap text-[9.5px] font-medium text-[var(--ink-muted)]/80">
                            Deductions applied
                          </div>
                        </>
                      ) : runner.deductionStatus === 'none' ? (
                        <span className="whitespace-nowrap text-[11px] font-medium text-[var(--ink-muted)]/85">
                          No deductions
                        </span>
                      ) : runner.deductionStatus === 'pre_market' ? (
                        <span className="whitespace-nowrap text-[11px] font-medium text-[var(--ink-muted)]/85">
                          Pre-market / none
                        </span>
                      ) : (
                        <span className="whitespace-nowrap text-[11px] font-medium text-[var(--ink-muted)]/75">
                          Scratched
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {scratchedSummary.summaryText && (
              <div
                data-testid="race-deductions-footer"
                className="border-t border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-2"
              >
                <div className="flex items-start justify-between gap-2 text-[11px] font-semibold text-[var(--ink)] tabular-nums">
                  <span>{scratchedSummary.summaryText}</span>
                  <InfoPopover
                    label="Scratching deductions explained"
                    content="Bookmaker scratching deductions apply to fixed-odds bets placed before a final-field withdrawal and re-frame surviving prices. Formline adjusts OPEN → MARKET moves for field deductions automatically."
                  />
                </div>
                <p className="mt-0.5 text-[10px] leading-snug text-[var(--ink-muted)]">
                  Only final-field scratchings incur deductions. Rates from Ladbrokes (may vary slightly across bookmakers).
                </p>
              </div>
            )}
          </div>
        )}

        {/* Prominent Race-Level Exotics (Trifecta & First 4) below Selections, 4-Up Grid & Race Overview */}
        {prominentExotics.length > 0 && (
          <div
            data-testid="prominent-exotics-block"
            className="space-y-1 border-t border-[var(--hairline)] bg-[var(--surface-band)]/60 px-3 py-2 text-[10.5px] tabular-nums"
          >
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
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-[var(--ink)]">{label}</span>
                    {ticket.skipped ? (
                      <span className="text-[10px] font-semibold text-[var(--ink-muted)]">Skipped</span>
                    ) : isSettledActive && settled ? (
                      <span
                        className={`rounded px-1.5 py-0.5 text-[9.5px] font-bold ${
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
                        ${stakeVal.toFixed(0)} · {combosVal}c · {flexiVal.toFixed(1)}%
                      </span>
                    )}
                  </div>
                  {!ticket.skipped && (
                    <div className="mt-0.5 break-all font-mono font-semibold text-[var(--rated-text)]">
                      {ticket.display}
                    </div>
                  )}
                  {!ticket.skipped && isSettledActive && settled && (
                    <div
                      data-testid={`prominent-exotic-math-${key}`}
                      className="mt-0.5 text-[9.5px] text-[var(--ink-muted)]"
                    >
                      Stake ${stakeVal.toFixed(2)} · {combosVal} combos · {flexiVal.toFixed(1)}% flexi · Return $
                      {(settled.return ?? 0).toFixed(2)}
                    </div>
                  )}
                  {matchedCombos.length > 0 && (
                    <div className="mt-0.5 flex flex-wrap gap-1 text-[9.5px] font-semibold text-[var(--pos)]">
                      {matchedCombos.map((mc, idx) => (
                        <span key={`${mc.combo}-${idx}`} className="rounded bg-[var(--pos-bg)] px-1 py-0.5">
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
    );
  };

  const renderMobilePodiumCard = (row: PodiumRow) => (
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
      className="flex items-center justify-between gap-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5 active:bg-[var(--surface-subtle)]"
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <div className="flex shrink-0 flex-col items-center gap-1">
          <JockeySilk
            runnerName={row.name}
            runnerNumber={row.runnerNumber}
            silkUrl={row.silkUrl}
            size={30}
          />
          <span
            className={`rounded border px-1.5 py-0.5 text-[9.5px] font-bold leading-none tabular-nums ${medalClass(
              row.position
            )}`}
          >
            {row.positionLabel}
          </span>
        </div>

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
              <div className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
                {jClean && `J: ${jClean}`}
                {jClean && tClean && ' · '}
                {tClean && `T: ${tClean}`}
              </div>
            );
          })()}
          {row.marginText && (
            <div className="mt-0.5 text-[11px] font-medium text-[var(--ink-muted)] tabular-nums">
              Margin: {row.marginText}
            </div>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2.5 text-right tabular-nums">
        <div>
          <div className="text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            {row.winOddsLabel}
          </div>
          <div className="font-display text-base font-bold leading-tight text-[var(--ink)]">
            {row.winOdds !== null ? `$${row.winOdds.toFixed(2)}` : '—'}
          </div>
        </div>
        {row.placeOdds !== null && (
          <div>
            <div className="text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              Place
            </div>
            <div className="font-display text-base font-bold leading-tight text-[var(--ink)]">
              ${row.placeOdds.toFixed(2)}
            </div>
          </div>
        )}
      </div>
    </div>
  );

  const jumpTime = formatJumpTimeSydney(activeRace?.advertised_start);

  return (
    <div className="space-y-3">
      {/* Ultra-Compact Venue Dropdown + Date + Upload + Scrollable R1..R10 Strip */}
      <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        <div className="flex items-center gap-1.5 border-b border-[var(--hairline)] px-2.5 py-2">
          <select
            aria-label="Select venue"
            value={activeMeeting?.meeting_slug || ''}
            onChange={(e) => onSelectMeeting(e.target.value)}
            className="min-h-[40px] min-w-0 flex-1 truncate rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2.5 text-xs font-bold text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none"
          >
            {meetings.length === 0 ? (
              <option value="">No venues</option>
            ) : (
              meetings.map((m) => (
                <option key={m.meeting_slug} value={m.meeting_slug}>
                  {m.display_name} ({m.state} · {m.race_count || 0}R)
                </option>
              ))
            )}
          </select>

          <select
            aria-label="Select date"
            value={selectedDate}
            onChange={(e) => onDateChange(e.target.value)}
            className="min-h-[40px] shrink-0 rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2 text-xs font-semibold text-[var(--ink)] tabular-nums focus:border-[var(--rated-border)] focus:outline-none"
          >
            {dates.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </div>

        {/* Compact Mobile History Scope Strip */}
        {onHistoryScopeChange && (
          <div className="flex items-center justify-between gap-2 border-b border-[var(--hairline)] bg-[var(--surface-band)]/60 px-2.5 py-1.5">
            <div className="flex min-w-0 items-center gap-1.5">
              {(selectedDate < V2_0_LIVE_START_DATE || isReassessedBackdatedDoc(activeRace)) ? (
                <span
                  data-testid="reassessed-racecard-pill"
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                >
                  Archived
                </span>
              ) : historyScope === 'v2.0_live' && hiddenEarlierDatesCount > 0 ? (
                <button
                  type="button"
                  onClick={() => onHistoryScopeChange('v1.2_archived')}
                  className="truncate text-[10.5px] font-medium text-[var(--ink-muted)] underline decoration-dotted underline-offset-2"
                >
                  +{hiddenEarlierDatesCount} earlier dates
                </button>
              ) : (
                <span className="text-[10.5px] font-medium text-[var(--ink-muted)]">History</span>
              )}
            </div>
            <HistoryScopeSelect value={historyScope} onChange={onHistoryScopeChange} compact />
          </div>
        )}

        {/* Horizontally Scrollable R1..R10 Pill Strip (hidden scrollbar) */}
        {meetingRaces.length > 0 && (
          <div className="no-scrollbar overflow-x-auto bg-[var(--surface-band)] px-2 py-2">
            <div className="flex min-w-max items-center gap-1.5" role="tablist" aria-label="Races">
              {meetingRaces.map((r) => {
                const isSelected = activeRace?.race_id === r.race_id;
                const rSettled = Boolean(r.settled || (r.results && r.results.length > 0));
                const rAband = (r.status || '').toLowerCase() === 'abandoned';
                return (
                  <button
                    key={r.race_id}
                    type="button"
                    role="tab"
                    aria-selected={isSelected}
                    onClick={() => onSelectRace(r.race_id)}
                    className={`inline-flex min-h-[40px] items-center gap-1 rounded-full border px-3 text-xs font-bold tabular-nums transition ${
                      isSelected
                        ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                        : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                    }`}
                  >
                    <span className="font-display text-sm">R{r.race_number}</span>
                    {rAband ? (
                      <span className="h-1.5 w-1.5 rounded-full bg-[var(--neg)]" />
                    ) : rSettled ? (
                      <span className="h-1.5 w-1.5 rounded-full bg-[var(--pos)]" />
                    ) : null}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Loading / Error / Empty States */}
      {loading && (!activeRace || !activeMeeting) ? (
        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-5 py-10 text-center">
          <p className="text-sm font-semibold text-[var(--ink)]">Loading racecards…</p>
          <p className="mt-1 text-xs text-[var(--ink-muted)]">Fetching runners, silks, and rated prices.</p>
        </div>
      ) : error && (!activeRace || !activeMeeting) ? (
        <div className="rounded-lg border border-[var(--neg-border)] bg-[var(--surface)] px-5 py-8 text-center">
          <p className="text-sm font-semibold text-[var(--neg)]">{error}</p>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="mt-3 min-h-[40px] rounded-md bg-[var(--brand-petrol-btn)] px-5 text-xs font-semibold text-white"
            >
              Retry
            </button>
          )}
        </div>
      ) : !activeRace || !activeMeeting ? (
        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-5 py-10 text-center">
          <p className="text-sm font-semibold text-[var(--ink)]">No racecards available for this date.</p>
          <p className="mt-1 text-xs text-[var(--ink-muted)]">
            Australian cards publish each morning — pick another date above to browse past cards.
          </p>
        </div>
      ) : (
        <>
          {/* Compact 2-Line Race Header */}
          <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5">
            <div className="flex items-start justify-between gap-2">
              <h2 className="text-sm font-bold leading-snug text-[var(--ink)]">
                <span className="font-display mr-1.5 text-base font-extrabold text-[var(--rated-text)] tabular-nums">
                  R{activeRace.race_number}
                </span>
                {activeRace.name}
              </h2>
              {isResulted ? (
                <span className="shrink-0 rounded border border-[var(--pos-border)] bg-[var(--pos-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--pos)]">
                  Resulted
                </span>
              ) : (activeRace.status || '').toLowerCase() === 'abandoned' ? (
                <span className="shrink-0 rounded border border-[var(--neg-border)] bg-[var(--neg-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--neg)]">
                  Abandoned
                </span>
              ) : jumpTime ? (
                <span className="shrink-0 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)] tabular-nums">
                  {jumpTime}
                </span>
              ) : null}
            </div>
            <div className="mt-1 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-[11px] text-[var(--ink-muted)] tabular-nums">
              <span className="inline-flex items-center gap-1">
                <Wind className="h-3.5 w-3.5 shrink-0 text-[var(--rated-text)]" />
                {formatTrackCondition(activeRace.track_condition || activeMeeting.track_condition)} ·{' '}
                {activeRace.distance}m ·{' '}
                {formatRailPosition(activeRace.rail_position || activeMeeting.rail_position)}
              </span>
              {onOpenRatingsHelp && (
                <button
                  type="button"
                  onClick={onOpenRatingsHelp}
                  className="font-medium text-[var(--rated-text)] underline-offset-2 hover:underline"
                >
                  How ratings work
                </button>
              )}
            </div>
          </div>

          {isResulted ? (
            /* RESULTED MOBILE VIEW: Segmented Results | Race Card | Top 4 */
            <div className="space-y-3">
              <div
                className="grid grid-cols-3 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-1 text-xs font-semibold"
                role="tablist"
                aria-label="Resulted race view"
              >
                {([
                  { key: 'results', label: 'Results' },
                  { key: 'card', label: 'Race Card' },
                  { key: 'top4', label: 'Top 4' },
                ] as const).map((t) => (
                  <button
                    key={t.key}
                    type="button"
                    role="tab"
                    aria-selected={resultedTab === t.key}
                    onClick={() => setResultedTab(t.key)}
                    className={`min-h-[38px] rounded-md transition ${
                      resultedTab === t.key
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)]'
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>

              {resultedTab === 'results' && (
                <div className="space-y-2">
                  {(podiumData.deadHeatSummary || activeRace.protest_lodged || activeRace.protest_upheld) && (
                    <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs">
                      {podiumData.deadHeatSummary && (
                        <span
                          data-testid="dead-heat-header-badge"
                          className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-800 dark:text-amber-300"
                        >
                          {podiumData.deadHeatSummary}
                        </span>
                      )}
                      {activeRace.protest_upheld ? (
                        <span
                          data-testid="protest-upheld-badge"
                          className="rounded border border-[var(--neg-border)] bg-[var(--neg-bg)] px-1.5 py-0.5 text-[10.5px] font-bold text-[var(--neg)]"
                        >
                          Protest Upheld
                        </span>
                      ) : activeRace.protest_lodged ? (
                        <span
                          data-testid="protest-lodged-badge"
                          className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-800 dark:text-amber-300"
                        >
                          Protest Lodged
                        </span>
                      ) : null}
                      {activeRace.protest_upheld && activeRace.protest_summary && (
                        <p className="w-full text-[11px] font-medium text-[var(--neg)]">
                          {activeRace.protest_summary}
                        </p>
                      )}
                    </div>
                  )}

                  {podiumData.topPickOutcome && (
                    <div className="flex items-center justify-between rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs">
                      <span className="font-semibold text-[var(--ink-muted)]">Formline Outcome</span>
                      <span
                        className={`rounded border px-2 py-0.5 text-[11px] font-bold tabular-nums ${
                          podiumData.topPickOutcome.position === 1
                            ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                            : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink)]'
                        }`}
                      >
                        {podiumData.topPickOutcome.label}
                      </span>
                    </div>
                  )}

                  {podiumData.podium.map(renderMobilePodiumCard)}

                  {podiumData.fullField.length > 0 && (
                    <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
                      <button
                        type="button"
                        onClick={() => setShowFullField((v) => !v)}
                        className="flex min-h-[42px] w-full items-center justify-between px-3 py-2 text-xs font-semibold text-[var(--ink-muted)]"
                      >
                        <span>Show full field results ({podiumData.fullField.length})</span>
                        {showFullField ? (
                          <ChevronUp className="h-4 w-4" />
                        ) : (
                          <ChevronDown className="h-4 w-4" />
                        )}
                      </button>
                      {showFullField && (
                        <div className="space-y-2 border-t border-[var(--hairline)] bg-[var(--surface-band)] p-2">
                          {podiumData.fullField.map(renderMobilePodiumCard)}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              {resultedTab === 'card' && (
                <div className="space-y-2.5">
                  <div className="overflow-x-auto">
                    <div className="flex min-w-max items-center gap-1.5 pb-0.5">
                      {[
                        { label: 'Fast Form', active: fastForm, toggle: () => setFastForm((v) => !v), testId: undefined },
                        {
                          label: allExpanded ? 'Collapse All' : 'Expand All',
                          active: allExpanded,
                          toggle: onToggleExpandAll,
                          testId: 'expand-all-form-btn',
                        },
                      ].map((chip) => (
                        <button
                          key={chip.testId || chip.label}
                          type="button"
                          data-testid={chip.testId}
                          aria-pressed={chip.active}
                          onClick={chip.toggle}
                          className={`min-h-[40px] rounded-full border px-3 text-xs font-semibold transition ${
                            chip.active
                              ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                              : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                          }`}
                        >
                          {chip.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  {renderRunnerCards()}
                </div>
              )}

              {resultedTab === 'top4' && (
                <div className="space-y-2.5">
                  {renderTop4FourUpCard(true)}
                  <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)] divide-y divide-[var(--hairline)]">
                    {topFourRunners.map((runner, idx) => {
                      const pos = finishPosByRunner.get(runner.runner_number);
                      return (
                        <button
                          key={runner.runner_number}
                          type="button"
                          onClick={() => onSelectRunner(runner)}
                          className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left text-xs active:bg-[var(--surface-subtle)]"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="font-display text-sm font-bold text-[var(--rated-text)] tabular-nums">
                              #{idx + 1}
                            </span>
                            <span className="truncate font-semibold text-[var(--ink)]">
                              {runner.runner_number}. {normalizeApostropheCasing(runner.name)}
                            </span>
                          </div>
                          <span
                            className={`shrink-0 rounded border px-2 py-0.5 text-[10px] font-bold tabular-nums ${
                              pos ? medalClass(pos) : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                            }`}
                          >
                            {pos ? formatPositionMedal(pos) : 'Unplaced'}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          ) : (
            /* UPCOMING MOBILE VIEW: Toggle Chips + 4-Up Top 4 Tile Card + Card-Per-Runner List */
            <div className="space-y-3">
              {/* Scrollable Rounded Toggle-Chip Row (fits all 4 cleanly even at 360px) */}
              <div className="no-scrollbar overflow-x-auto">
                <div className="flex min-w-max items-center gap-1 pb-0.5 min-[390px]:gap-1.5">
                  {[
                    { label: 'Top 4', active: showTop4, toggle: () => setShowTop4((v) => !v), testId: undefined },
                    { label: 'Fast Form', active: fastForm, toggle: () => setFastForm((v) => !v), testId: undefined },
                    {
                      label: allExpanded ? 'Collapse All' : 'Expand All',
                      active: allExpanded,
                      toggle: onToggleExpandAll,
                      testId: 'expand-all-form-btn',
                    },
                  ].map((chip) => (
                    <button
                      key={chip.testId || chip.label}
                      type="button"
                      data-testid={chip.testId}
                      aria-pressed={chip.active}
                      onClick={chip.toggle}
                      className={`min-h-[40px] rounded-full border px-2.5 text-[11px] font-semibold transition min-[390px]:px-3 min-[390px]:text-xs ${
                        chip.active
                          ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                          : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                      }`}
                    >
                      {chip.label}
                    </button>
                  ))}
                </div>
              </div>

              {showTop4 && renderTop4FourUpCard(false)}

              {renderRunnerCards()}
            </div>
          )}

          {/* Speed Map Accordion (Collapsed by Default, Mobile Full-Width) */}
          <SpeedMapAccordion
            race={activeRace}
            meeting={activeMeeting}
            onSelectRunner={onSelectRunner}
            compact
          />
        </>
      )}
    </div>
  );
}
