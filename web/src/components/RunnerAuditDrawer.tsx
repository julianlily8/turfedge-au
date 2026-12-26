import { useEffect } from 'react';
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
  type FormGroupName,
} from '../lib/plainLabels';
import { computeRaceNoVigEdges } from '../lib/modelMetrics';
import {
  buildRecentStartsCaption,
  formatStartMargin,
  groupStartsByPrep,
  mapLegacyTrialsToRecentStarts,
  type GroupedRecentStarts,
} from '../lib/recentStarts';
import { JockeySilk } from './JockeySilk';

interface RunnerAuditDrawerProps {
  runner: ScoredRunner | null;
  race?: RaceDoc | null;
  onClose: () => void;
}

export function RunnerAuditDrawer({ runner, race, onClose }: RunnerAuditDrawerProps) {
  useEffect(() => {
    if (!runner) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', onKeyDown);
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

  const marketMove = classifyRunnerMarketMove(runner);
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

  const hasStructuredHistory = Array.isArray(runner.recent_history);
  const raceDateIso = race?.date || '';
  const recentGrouped: GroupedRecentStarts = hasStructuredHistory
    ? groupStartsByPrep(runner.recent_history, raceDateIso, {
        isDebutant: runner.is_debutant,
        careerStarts: runner.career_starts,
        lastTwentyStarts: runner.last_twenty_starts,
      })
    : groupStartsByPrep(mapLegacyTrialsToRecentStarts(runner.trial_runs), raceDateIso, {
        isDebutant: runner.is_debutant,
        careerStarts: runner.career_starts,
        lastTwentyStarts: runner.last_twenty_starts,
      });

  const isLegacyFallback = !hasStructuredHistory && recentGrouped.status !== 'debutant_no_trials';
  const recentStartsCaption = buildRecentStartsCaption(recentGrouped, {
    hasStructuredHistory,
    lastTwentyStarts: runner.last_twenty_starts,
  });

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-end bg-[#061116]/60 sm:items-stretch"
      role="dialog"
      aria-modal="true"
      aria-label={`Form Breakdown for ${runner.name}`}
      onClick={onClose}
    >
      <div
        className="flex h-[92dvh] w-full flex-col overflow-hidden rounded-t-xl border-t border-[var(--hairline)] bg-[var(--surface)] shadow-2xl sm:h-full sm:max-w-md sm:rounded-none sm:border-t-0 sm:border-l"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Slide-over Header */}
        <div className="flex items-start justify-between gap-3 border-b border-[#092A37] bg-[#0D3B4C] px-5 py-4 text-white">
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
              <h3 className="font-display truncate text-xl font-bold tracking-wide text-white">
                {runner.runner_number}. {runner.name}{' '}
                <span className="font-sans text-xs font-normal text-white/75">({runner.barrier})</span>
              </h3>
              <p className="truncate text-xs text-white/80">
                {runner.jockey || 'TBC'} · {runner.trainer || 'TBC'} ·{' '}
                <span className="tabular-nums">
                  {runner.weight_carried.toFixed(1)}kg
                  {runner.apprentice_claim_kg > 0 ? ` (-${runner.apprentice_claim_kg}kg)` : ''}
                </span>
                {formStr ? ` · ${formStr}` : ''}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close form breakdown"
            className="rounded-md p-1 text-white/75 hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Open -> Current -> SP Movement Strip + Rated Summary */}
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
            <span title={marketMove.tooltip}>
              Market move:{' '}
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
                  ? ` (${marketMove.movePct > 0 ? '+' : ''}${marketMove.movePct.toFixed(0)}%)`
                  : ''}
              </strong>
            </span>
            <span>
              Rating <strong className="text-[var(--ink)]">{runner.composite_score.toFixed(1)}</strong> / 100 · Win{' '}
              <strong className="text-[var(--ink)]">{(runner.probabilities.win * 100).toFixed(0)}%</strong>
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
              title="Compares our rated price to the market after removing bookie margin"
              className="mt-1.5 flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-[11px] text-[var(--ink-muted)] tabular-nums"
            >
              <span>
                vs. market (margin removed,{' '}
                <strong className="text-[var(--ink)]">${noVigEdge.fairOdds.toFixed(2)}</strong>):{' '}
                <strong className={noVigEdge.isModelLean ? 'text-[var(--rated-text)]' : 'text-[var(--ink)]'}>
                  {noVigEdge.edgePct > 0 ? '+' : ''}
                  {noVigEdge.edgePct.toFixed(1)}%
                </strong>
              </span>
              <span className="text-[10px] text-[var(--ink-muted)]/85">
                {noVigEdge.isModelLean ? 'Shorter than market' : 'Market comparison'}
              </span>
            </div>
          )}

          {runner.ai_note && (
            <p className="mt-2 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-xs leading-snug text-[var(--ink)]">
              {runner.ai_note}
            </p>
          )}
        </div>

        {/* Scrollable Body: Recent Starts (Grouped by Prep) + 8-Group Form Breakdown */}
        <div className="flex-1 overflow-y-auto px-5 py-4">
          {/* Recent Starts Section (up to 10 combined races / trials / jumpouts) */}
          <section className="mb-5 border-b border-[var(--hairline)] pb-4">
            <div className="mb-2.5 flex items-center justify-between gap-2">
              <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--rated-text)]">
                Recent Starts
              </h4>
              {recentGrouped.daysSinceLastRace !== null && (
                <span className="text-[11px] font-medium text-[var(--ink-muted)] tabular-nums">
                  {recentGrouped.daysSinceLastRace}d since last race
                </span>
              )}
            </div>

            {recentGrouped.status === 'debutant_no_trials' ? (
              <div className="rounded-md border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-3 py-2.5 text-xs font-semibold text-[var(--rated-text)]">
                {recentGrouped.bannerText}
              </div>
            ) : (
              <div className="space-y-3">
                {/* Graceful legacy race summary strip when recent_history is not yet persisted */}
                {isLegacyFallback && (formStr || runner.days_since_last_run != null || runner.last_run_date) && (
                  <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-2 text-xs text-[var(--ink-muted)] tabular-nums">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span>
                        Recent form:{' '}
                        <strong className="font-mono text-[var(--ink)]">{formStr || '—'}</strong>
                      </span>
                      {runner.days_since_last_run != null && runner.days_since_last_run >= 0 ? (
                        <span>
                          Last race:{' '}
                          <strong className="text-[var(--ink)]">
                            {runner.days_since_last_run}d ago
                            {runner.last_run_date ? ` (${runner.last_run_date})` : ''}
                          </strong>
                        </span>
                      ) : runner.last_run_date ? (
                        <span>
                          Last race: <strong className="text-[var(--ink)]">{runner.last_run_date}</strong>
                        </span>
                      ) : null}
                    </div>
                  </div>
                )}

                {recentGrouped.preps.map((prep, pIdx) => (
                  <div key={`${prep.label}-${pIdx}`} className="space-y-1.5">
                    {prep.topSpellBanner && (
                      <div className="rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--rated-text)] tabular-nums">
                        {prep.topSpellBanner}
                      </div>
                    )}

                    {(prep.starts.length > 0 || recentGrouped.status === 'debutant_with_trials') && (
                      <>
                        <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                          {prep.label}
                        </div>
                        <div className="divide-y divide-[var(--hairline)] rounded-md border border-[var(--hairline)] bg-[var(--surface)]">
                          {prep.starts.map((st, sIdx) => {
                            const typeLabel =
                              st.type === 'race' ? 'RACE' : st.type === 'jumpout' ? 'JUMPOUT' : 'TRIAL';
                            const posText =
                              st.finish_pos !== undefined
                                ? st.field_size !== undefined
                                  ? `${st.finish_pos}/${st.field_size}`
                                  : `#${st.finish_pos}`
                                : null;
                            const marginText = formatStartMargin(st.margin_l, st.finish_pos);
                            const extraBits: string[] = [];
                            if (st.barrier !== undefined) extraBits.push(`Br ${st.barrier}`);
                            if (st.weight_kg !== undefined) extraBits.push(`${st.weight_kg.toFixed(1)}kg`);
                            if (st.jockey) extraBits.push(st.jockey);
                            if (st.starting_price !== undefined && st.starting_price > 1) {
                              extraBits.push(`SP $${st.starting_price.toFixed(2)}`);
                            }

                            return (
                              <div key={`${st.date}-${st.track}-${sIdx}`} className="px-2.5 py-2 text-xs tabular-nums">
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                                    <span
                                      className={`shrink-0 rounded px-1.5 py-0.5 text-[9.5px] font-bold leading-none ${
                                        st.type === 'race'
                                          ? 'bg-[var(--brand-petrol-btn)] text-white'
                                          : 'border border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                      }`}
                                    >
                                      {typeLabel}
                                    </span>
                                    <span className="text-[11px] text-[var(--ink-muted)]">{st.date}</span>
                                    <span className="font-semibold text-[var(--ink)]">{st.track}</span>
                                    {st.distance_m !== undefined && (
                                      <span className="text-[11px] text-[var(--ink-muted)]">
                                        {st.distance_m}m
                                      </span>
                                    )}
                                    {st.track_condition && (
                                      <span className="text-[11px] text-[var(--ink-muted)]">
                                        {st.track_condition}
                                      </span>
                                    )}
                                    {st.class_label && (
                                      <span className="rounded bg-[var(--surface-band)] px-1 py-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
                                        {st.class_label}
                                      </span>
                                    )}
                                  </div>

                                  {(posText || marginText) && (
                                    <div className="shrink-0 text-right">
                                      {posText && (
                                        <span
                                          className={`font-bold ${
                                            st.finish_pos === 1
                                              ? 'text-[var(--pos)]'
                                              : 'text-[var(--ink)]'
                                          }`}
                                        >
                                          {posText}
                                        </span>
                                      )}
                                      {marginText && (
                                        <span className="ml-1.5 text-[11px] text-[var(--ink-muted)]">
                                          {marginText}
                                        </span>
                                      )}
                                    </div>
                                  )}
                                </div>

                                {extraBits.length > 0 && (
                                  <div className="mt-0.5 text-[10.5px] text-[var(--ink-muted)]">
                                    {extraBits.join(' · ')}
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </>
                    )}

                    {prep.spellBeforeBanner && (
                      <div className="flex items-center gap-2 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)] tabular-nums">
                        <span className="h-px flex-1 bg-[var(--hairline)]" />
                        <span>{prep.spellBeforeBanner}</span>
                        <span className="h-px flex-1 bg-[var(--hairline)]" />
                      </div>
                    )}
                  </div>
                ))}

                {recentStartsCaption && (
                  <p
                    className={`text-[11px] leading-snug text-[var(--ink-muted)] tabular-nums ${
                      isLegacyFallback ? 'italic' : ''
                    }`}
                  >
                    {recentStartsCaption}
                  </p>
                )}
              </div>
            )}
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
  );
}
