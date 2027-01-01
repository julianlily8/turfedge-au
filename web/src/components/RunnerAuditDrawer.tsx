import { useEffect, useRef } from 'react';
import { ArrowRight, X } from 'lucide-react';
import type { AuditFactor, RaceDoc, ScoredRunner } from '../lib/types';
import { FACTOR_DEFINITIONS, NEUTRAL_SCORE, NO_DATA_LABEL } from '../lib/localScorer23pt';
import {
  FORM_GROUP_ORDER,
  classifyRunnerMarketMove,
  cleanFactorReason,
  formatFlucStepTooltip,
  formatFormString,
  formatRunnerFlucStrip,
  getFormGroupForFactor,
  getPlainFactorLabel,
  getRunnerFlucSteps,
  normalizeApostropheCasing,
  normalizePersonName,
  type FormGroupName,
} from '../lib/plainLabels';
import { computeRaceNoVigEdges } from '../lib/modelMetrics';
import {
  buildRunnerSelectionBlurb,
  cleanEditorialBlurb,
  normalizeRunnerGenderPronouns,
} from '../lib/topFour';
import { JockeySilk } from './JockeySilk';
import { RecentStartsList } from './RecentStartsList';

interface RunnerAuditDrawerProps {
  runner: ScoredRunner | null;
  race?: RaceDoc | null;
  onClose: () => void;
  onExpandFullForm?: (runnerNumber: number) => void;
}

export function RunnerAuditDrawer({ runner, race, onClose, onExpandFullForm }: RunnerAuditDrawerProps) {
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!runner) return;
    const prevFocused = document.activeElement as HTMLElement | null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closeBtnRef.current?.focus();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', onKeyDown);
      prevFocused?.focus?.();
    };
  }, [runner, onClose]);

  if (!runner) return null;

  const sourceAudit: AuditFactor[] =
    runner.locked_audit_23pt && runner.locked_audit_23pt.length > 0
      ? runner.locked_audit_23pt
      : runner.audit_23pt || [];

  const existingMap = new Map<string, AuditFactor>();
  sourceAudit.forEach((f) => existingMap.set(f.key, f));

  const factors: AuditFactor[] = FACTOR_DEFINITIONS.map((def) => {
    const found = existingMap.get(def.key);
    if (found) return found;
    return {
      key: def.key,
      label: def.label,
      category: def.category,
      weight: def.weight,
      score: NEUTRAL_SCORE,
      weighted_points: Math.round((NEUTRAL_SCORE / 10) * def.weight * 1000) / 1000,
      has_data: false,
      reason: NO_DATA_LABEL,
    };
  }).filter((f) => f.weight > 0);

  const grouped = new Map<FormGroupName, AuditFactor[]>();
  FORM_GROUP_ORDER.forEach((g) => grouped.set(g, []));
  factors.forEach((f) => {
    const grp = getFormGroupForFactor(f.key);
    grouped.get(grp)?.push(f);
  });

  const spRaw =
    race?.final_sp_by_runner?.[String(runner.runner_number)] ??
    race?.final_sp_by_runner?.[runner.runner_number as unknown as string];
  const spPrice = typeof spRaw === 'number' && spRaw > 1 ? spRaw : null;
  const openPrice = runner.opening_win > 1 ? runner.opening_win : null;
  const currentPrice = runner.live_win > 1 ? runner.live_win : null;
  const formStr = formatFormString(runner.last_twenty_starts);

  const marketMove = classifyRunnerMarketMove(runner, race?.scored_runners, race?.scratched_runners);
  const flucChain = formatRunnerFlucStrip(runner);
  const flucSeries = getRunnerFlucSteps(runner, { maxPoints: 6 });
  const isLockedOrResulted = Boolean(
    race?.settled ||
      race?.pre_jump_analyzed ||
      (race?.results && race.results.length > 0) ||
      (runner.locked_audit_23pt && runner.locked_audit_23pt.length > 0)
  );
  const noVigEdge = race?.scored_runners?.length
    ? computeRaceNoVigEdges(race.scored_runners).get(runner.runner_number) ?? null
    : null;
  const aiNoteCleaned = cleanEditorialBlurb(runner.ai_note, runner.name);
  const aiNoteTrimmed = aiNoteCleaned
    ? normalizeRunnerGenderPronouns(aiNoteCleaned, runner.sex)
    : '';
  const winProbPct = runner.probabilities.win * 100;
  const winProbLabel =
    winProbPct > 0 && winProbPct < 0.5 ? '<1%' : `${Math.round(winProbPct)}%`;
  const hasAdjOpen = Boolean(
    marketMove.effectiveDeductionCents > 0 &&
      marketMove.openingWinRaw !== null &&
      marketMove.openingWinAdj !== null &&
      Math.abs(marketMove.openingWinRaw - marketMove.openingWinAdj) >= 0.02
  );
  const fullFormBlurbRaw = buildRunnerSelectionBlurb(runner, {
    trackCondition: race?.track_condition,
    excludeAiNote: Boolean(aiNoteTrimmed),
  });
  // Deduplicate headline vs body: if fullFormBlurb still opens with ai_note (exact or case-insensitive prefix),
  // strip the repeated leading sentence so RunnerAuditDrawer never stacks identical text back-to-back!
  const normalizeCmp = (s: string) => s.toLowerCase().replace(/[^a-z0-9\s]/g, '').replace(/\s+/g, ' ').trim();
  const aiNorm = normalizeCmp(aiNoteTrimmed);
  let bodyBlurb = (fullFormBlurbRaw || '').trim();
  if (aiNoteTrimmed && bodyBlurb) {
    const bodyNorm = normalizeCmp(bodyBlurb);
    if (bodyNorm === aiNorm) {
      bodyBlurb = '';
    } else if (aiNorm.length >= 16 && bodyNorm.startsWith(aiNorm)) {
      // Strip the exact leading sentence that matches ai_note
      const firstSentEnd = bodyBlurb.search(/[.!?](?:\s+|$)/);
      bodyBlurb = firstSentEnd >= 0 ? bodyBlurb.slice(firstSentEnd + 1).trim() : '';
    }
  }
  const showFullBlurbSeparately = Boolean(bodyBlurb);
  const raceDateIso = race?.date || '';

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-end bg-[#061116]/60 sm:items-stretch"
      role="dialog"
      aria-modal="true"
      aria-label={`Form Breakdown for ${normalizeApostropheCasing(runner.name)}`}
      onClick={onClose}
    >
      <div
        className="flex h-[92dvh] w-full flex-col overflow-hidden rounded-t-xl border-t border-[var(--hairline)] bg-[var(--surface)] shadow-2xl sm:h-full sm:max-w-md sm:rounded-none sm:border-t-0 sm:border-l"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Slide-over Header (only compact top title/horse/close bar stays fixed) */}
        <div
          data-testid="drawer-sticky-header"
          className="shrink-0 flex items-start justify-between gap-3 border-b border-[#092A37] bg-[var(--brand-petrol-btn)] px-5 py-4 text-white"
        >
          <div className="flex min-w-0 items-center gap-3">
            <JockeySilk
              runnerName={runner.name}
              runnerNumber={runner.runner_number}
              silkUrl={runner.silk_url}
              size={34}
            />
            <div className="min-w-0">
              <div className="text-[11px] font-medium uppercase tracking-wider text-white/75">
                Form Breakdown
                {race ? ` · ${race.meeting_name} R${race.race_number}` : ''}
              </div>
              <h3 className="font-display text-xl font-bold leading-tight tracking-wide text-white">
                {runner.runner_number}. {normalizeApostropheCasing(runner.name)}{' '}
                <span className="font-sans text-xs font-normal text-white/75">({runner.barrier})</span>
              </h3>
              <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs leading-snug text-white/80">
                <span>{normalizePersonName(runner.jockey) || 'TBC'}</span>
                <span aria-hidden="true">·</span>
                <span>{normalizePersonName(runner.trainer) || 'TBC'}</span>
                <span aria-hidden="true">·</span>
                <span className="whitespace-nowrap tabular-nums">
                  {runner.weight_carried.toFixed(1)}kg
                  {runner.apprentice_claim_kg > 0 ? ` (-${runner.apprentice_claim_kg}kg)` : ''}
                </span>
                {formStr && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span className="whitespace-nowrap font-mono text-[11px]">{formStr}</span>
                  </>
                )}
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {onExpandFullForm && (
              <button
                type="button"
                data-testid="drawer-expand-full-form-btn"
                onClick={() => onExpandFullForm(runner.runner_number)}
                className="rounded-md border border-white/25 bg-white/10 px-2 py-1 text-[11px] font-semibold text-white transition hover:bg-white/20"
              >
                Expand Full Form
              </button>
            )}
            <button
              ref={closeBtnRef}
              type="button"
              onClick={onClose}
              aria-label="Close form breakdown"
              className="rounded-md p-1 text-white/75 hover:bg-white/10 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Scrollable Body: Price/Flucs/Summary + Recent Starts + 8-Group Form Breakdown */}
        <div data-testid="drawer-scroll-body" className="flex-1 overflow-y-auto">
          {/* Open -> Current -> SP Movement Strip + Rated Summary (scrolls with body) */}
          <div className="border-b border-[var(--hairline)] bg-[var(--surface-band)] px-5 py-3">
          <div className="flex items-end justify-between gap-2">
            <div
              data-testid="drawer-price-bar"
              className="grid grid-cols-[auto_16px_auto_16px_auto] items-center gap-x-1.5 gap-y-0.5 tabular-nums"
            >
              <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                Open
              </span>
              <span aria-hidden="true" />
              <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                Current
              </span>
              <span aria-hidden="true" />
              <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                SP
              </span>

              <span className="font-display whitespace-nowrap text-base font-bold leading-none text-[var(--ink-muted)]">
                {openPrice ? `$${openPrice.toFixed(2)}` : '—'}
              </span>
              <ArrowRight
                aria-hidden="true"
                className="mx-auto h-3.5 w-3.5 text-[var(--ink-muted)]/60"
              />
              <span className="font-display whitespace-nowrap text-base font-bold leading-none text-[var(--ink)]">
                {currentPrice ? `$${currentPrice.toFixed(2)}` : '—'}
              </span>
              <ArrowRight
                aria-hidden="true"
                className="mx-auto h-3.5 w-3.5 text-[var(--ink-muted)]/60"
              />
              <span className="font-display whitespace-nowrap text-base font-bold leading-none text-[var(--ink)]">
                {spPrice ? `$${spPrice.toFixed(2)}` : '—'}
              </span>
            </div>

            <div className="flex shrink-0 items-center gap-2 tabular-nums">
              <div className="text-right">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  Rated
                </div>
                <div className="font-display mt-0.5 rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2 py-0.5 text-base font-bold leading-tight text-[var(--rated-text)]">
                  ${runner.rated_price.toFixed(2)}
                </div>
              </div>
            </div>
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-muted)] tabular-nums">
            <span title={marketMove.tooltip} className="inline-flex flex-wrap items-center gap-1.5">
              <span>
                {hasAdjOpen ? 'Real move:' : 'Market move:'}{' '}
                <strong
                  data-testid="drawer-market-move"
                  className={
                    marketMove.direction === 'firming'
                      ? 'text-[var(--pos)]'
                      : marketMove.direction === 'drifting'
                      ? 'text-[var(--neg)]'
                      : 'text-[var(--ink)]'
                  }
                >
                  {marketMove.drawerLabel}
                  {Math.abs(marketMove.movePct) >= 1
                    ? ` (${marketMove.movePct > 0 ? '+' : ''}${Math.round(marketMove.movePct)}%)`
                    : ''}
                </strong>
              </span>
              {hasAdjOpen && (
                <span
                  data-testid="drawer-deduction-chip"
                  title={`Open $${marketMove.openingWinRaw!.toFixed(2)} adjusted to $${marketMove.openingWinAdj!.toFixed(2)} after ${marketMove.effectiveDeductionCents}¢ official win deductions`}
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                >
                  adj. ${marketMove.openingWinAdj!.toFixed(2)} · {marketMove.effectiveDeductionCents}¢ scr. ded. removed
                </span>
              )}
              {marketMove.isPriceCapped && (
                <span
                  data-testid="drawer-price-capped-chip"
                  title="Ladbrokes fixed-odds pre-jump price cap ($151.00)"
                  className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                >
                  Capped $151
                </span>
              )}
            </span>
            <span>
              Rating <strong className="text-[var(--ink)]">{runner.composite_score.toFixed(1)}</strong> / 100 · Win{' '}
              <strong data-testid="drawer-win-prob" className="text-[var(--ink)]">{winProbLabel}</strong>
            </span>
          </div>

          {flucSeries && flucSeries.steps.length >= 2 && (
            <div
              data-testid="drawer-fluc-chain"
              title={flucChain || undefined}
              className="mt-1.5 flex flex-wrap items-center gap-x-1 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-muted)] tabular-nums"
            >
              <span className="font-semibold text-[var(--ink)]">
                {flucSeries.hasExplicitOpen ? 'Flucs (Open):' : 'Flucs:'}
              </span>
              {flucSeries.steps.map((st, idx) => (
                <span key={`${st.price}-${idx}`} className="inline-flex items-center gap-1">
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
            </div>
          )}

          {noVigEdge && (
            <div
              data-testid="drawer-ev-strip"
              title="Compares our rated price to both the margin-removed market fair price (vs no-vig) and raw live bookmaker odds (True EV = p_rated × live_win − 1)"
              className="mt-1.5 flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-[11px] text-[var(--ink-muted)] tabular-nums"
            >
              <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <span>
                  vs. no-vig (fair{' '}
                  <strong className="text-[var(--ink)]">${noVigEdge.fairOdds.toFixed(2)}</strong>):{' '}
                  <strong className={noVigEdge.isModelLean ? 'text-[var(--rated-text)]' : 'text-[var(--ink)]'}>
                    {noVigEdge.edgePct > 0 ? '+' : ''}
                    {noVigEdge.edgePct.toFixed(1)}%
                  </strong>
                </span>
                <span aria-hidden="true">·</span>
                <span data-testid="drawer-true-ev">
                  EV{' '}
                  <strong
                    className={
                      noVigEdge.isPositiveEv
                        ? 'text-[var(--pos)]'
                        : noVigEdge.trueEvPct < 0
                        ? 'text-[var(--neg)]'
                        : 'text-[var(--ink)]'
                    }
                  >
                    {noVigEdge.trueEvPct > 0 ? '+' : ''}
                    {noVigEdge.trueEvPct.toFixed(1)}%
                  </strong>
                </span>
              </span>
              <span className="text-[10px] text-[var(--ink-muted)]/85">
                {noVigEdge.isPositiveEv
                  ? '+EV vs live odds'
                  : noVigEdge.isModelLean
                  ? 'Rated shorter than no-vig market'
                  : 'Market comparison'}
              </span>
            </div>
          )}

          {(aiNoteTrimmed || showFullBlurbSeparately) && (
            <div
              data-testid="drawer-form-summary"
              className="mt-2 space-y-1.5 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-2 text-xs leading-relaxed text-[var(--ink)]"
            >
              {aiNoteTrimmed && <p className="font-medium text-[var(--ink)]">{aiNoteTrimmed}</p>}
              {showFullBlurbSeparately && (
                <p className={aiNoteTrimmed ? 'text-[11.5px] text-[var(--ink-muted)]' : 'text-[var(--ink)]'}>
                  {bodyBlurb}
                </p>
              )}
            </div>
          )}
          </div>

          <div className="px-5 py-4">
            {/* Recent Starts Section (up to 10 combined races / trials / jumpouts) */}
            <section className="mb-5 border-b border-[var(--hairline)] pb-4">
            <RecentStartsList
              runner={runner}
              raceDateIso={raceDateIso}
              maxStarts={10}
              showHeader
              hideClassInfoIcon
            />
          </section>

          <div className="divide-y divide-[var(--hairline)]">
            {FORM_GROUP_ORDER.map((groupName) => {
              const items = grouped.get(groupName) || [];
              if (items.length === 0) return null;
              const avgScore = items.reduce((acc, item) => acc + item.score, 0) / items.length;
              return (
                <section key={groupName} className="py-3 first:pt-0 last:pb-0">
                  <div className="mb-2 flex items-center justify-between">
                    <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--rated-text)]">
                      {groupName}
                    </h4>
                    <span className="text-xs font-semibold text-[var(--ink-muted)] tabular-nums">
                      {avgScore.toFixed(1)} / 10
                    </span>
                  </div>
                  <div className="space-y-2.5">
                    {items.map((f) => {
                      const hasData = f.populated ?? f.has_data;
                      const pct = Math.min(100, Math.max(0, (f.score / 10) * 100));
                      const barColor = !hasData
                        ? 'bg-[var(--hairline)]'
                        : f.score >= 6.8
                        ? 'bg-[var(--pos)]'
                        : f.score >= 5.3
                        ? 'bg-[var(--accent-bar)]'
                        : f.score >= 4.5
                        ? 'bg-[var(--ink-muted)]'
                        : 'bg-[var(--neg)]';
                      const plainReason = cleanFactorReason(f.reason, hasData, f.key, f.score);
                      const showPreJumpTag = f.key === 'current_meeting_bias' && isLockedOrResulted;
                      const rawTooltip =
                        f.reason && f.reason.trim() !== plainReason ? f.reason.trim() : undefined;
                      return (
                        <div key={f.key} className="text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-[var(--ink)]">
                              {getPlainFactorLabel(f.key, f.label)}
                              {showPreJumpTag && (
                                <span className="ml-1 text-[10px] font-normal text-[var(--ink-muted)]">
                                  (at pre-jump lock)
                                </span>
                              )}
                            </span>
                            <span className="shrink-0 tabular-nums font-semibold text-[var(--ink)]">
                              {f.score.toFixed(1)}
                              <span className="font-normal text-[var(--ink-muted)]">/10</span>
                            </span>
                          </div>
                          <div className="my-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--market-pill)]">
                            <div className={`h-full rounded-full ${barColor}`} style={{ width: `${pct}%` }} />
                          </div>
                          <p
                            title={rawTooltip}
                            className="text-[11px] leading-snug text-[var(--ink-muted)]"
                          >
                            {plainReason}
                          </p>
                        </div>
                      );
                    })}
                  </div>
                </section>
              );
            })}
          </div>
          </div>
        </div>
      </div>
    </div>
  );
}
