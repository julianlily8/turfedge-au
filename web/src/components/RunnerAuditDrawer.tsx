import { useEffect } from 'react';
import { ArrowRight, X } from 'lucide-react';
import type { AuditFactor, RaceDoc, ScoredRunner } from '../lib/types';
import { FACTOR_DEFINITIONS, NEUTRAL_SCORE, NO_DATA_LABEL } from '../lib/localScorer23pt';
import {
  FORM_GROUP_ORDER,
  cleanFactorReason,
  formatFormString,
  getFormGroupForFactor,
  getPlainFactorLabel,
  type FormGroupName,
} from '../lib/plainLabels';
import { computeRaceNoVigEdges } from '../lib/modelMetrics';
import { JockeySilk } from './JockeySilk';

interface RunnerAuditDrawerProps {
  runner: ScoredRunner | null;
  race?: RaceDoc | null;
  onClose: () => void;
}

export function RunnerAuditDrawer({ runner, race, onClose }: RunnerAuditDrawerProps) {
  useEffect(() => {
    if (!runner) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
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

  const flucDir = runner.market_fluc?.direction || 'Steady';
  const flucPct = runner.market_fluc?.fluc_pct ?? 0;
  const noVigEdge = race?.scored_runners?.length
    ? computeRaceNoVigEdges(race.scored_runners).get(runner.runner_number) ?? null
    : null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-[#061116]/60"
      role="dialog"
      aria-modal="true"
      aria-label={`Form Breakdown for ${runner.name}`}
      onClick={onClose}
    >
      <div
        className="flex h-full w-full max-w-md flex-col border-l border-[var(--hairline)] bg-[var(--surface)] shadow-2xl"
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
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 tabular-nums">
              <div>
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  Open
                </div>
                <div className="font-display text-base font-bold text-[var(--ink-muted)]">
                  {openPrice ? `$${openPrice.toFixed(2)}` : '—'}
                </div>
              </div>
              <ArrowRight className="h-3.5 w-3.5 text-[var(--ink-muted)]/60" />
              <div>
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  Current
                </div>
                <div className="font-display text-base font-bold text-[var(--ink)]">
                  {currentPrice ? `$${currentPrice.toFixed(2)}` : '—'}
                </div>
              </div>
              <ArrowRight className="h-3.5 w-3.5 text-[var(--ink-muted)]/60" />
              <div>
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  SP
                </div>
                <div className="font-display text-base font-bold text-[var(--ink)]">
                  {spPrice ? `$${spPrice.toFixed(2)}` : '—'}
                </div>
              </div>
            </div>

            <div className="flex items-center gap-2 tabular-nums">
              <div className="text-right">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  Rated
                </div>
                <div className="font-display rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2 py-0.5 text-base font-bold leading-tight text-[var(--rated-text)]">
                  ${runner.rated_price.toFixed(2)}
                </div>
              </div>
            </div>
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-muted)] tabular-nums">
            <span>
              Market move:{' '}
              <strong
                className={
                  flucDir === 'Firmer'
                    ? 'text-[var(--pos)]'
                    : flucDir === 'Drifter'
                    ? 'text-[var(--neg)]'
                    : 'text-[var(--ink)]'
                }
              >
                {flucDir}
                {Math.abs(flucPct) >= 1 ? ` (${flucPct > 0 ? '+' : ''}${flucPct.toFixed(0)}%)` : ''}
              </strong>
            </span>
            <span>
              Rating <strong className="text-[var(--ink)]">{runner.composite_score.toFixed(1)}</strong> / 100 · Win{' '}
              <strong className="text-[var(--ink)]">{(runner.probabilities.win * 100).toFixed(0)}%</strong>
            </span>
          </div>

          {noVigEdge && (
            <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-[11px] text-[var(--ink-muted)] tabular-nums">
              <span>
                vs. No-Vig (100% fair{' '}
                <strong className="text-[var(--ink)]">${noVigEdge.fairOdds.toFixed(2)}</strong>):{' '}
                <strong className={noVigEdge.isModelLean ? 'text-[var(--rated-text)]' : 'text-[var(--ink)]'}>
                  {noVigEdge.edgePct > 0 ? '+' : ''}
                  {noVigEdge.edgePct.toFixed(1)}%
                </strong>
              </span>
              <span className="text-[10px] text-[var(--ink-muted)]/85">
                {noVigEdge.isModelLean ? 'Model lean · ex-margin' : 'Fair market comparison'}
              </span>
            </div>
          )}

          {runner.ai_note && (
            <p className="mt-2 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-xs leading-snug text-[var(--ink)]">
              {runner.ai_note}
            </p>
          )}
        </div>

        {/* Plain-English 8-Group Breakdown List */}
        <div className="flex-1 overflow-y-auto px-5 py-4">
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
                      return (
                        <div key={f.key} className="text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-[var(--ink)]">
                              {getPlainFactorLabel(f.key, f.label)}
                            </span>
                            <span className="shrink-0 tabular-nums font-semibold text-[var(--ink)]">
                              {f.score.toFixed(1)}
                              <span className="font-normal text-[var(--ink-muted)]">/10</span>
                            </span>
                          </div>
                          <div className="my-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--market-pill)]">
                            <div className={`h-full rounded-full ${barColor}`} style={{ width: `${pct}%` }} />
                          </div>
                          <p className="text-[11px] leading-snug text-[var(--ink-muted)]">
                            {cleanFactorReason(f.reason, hasData)}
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
