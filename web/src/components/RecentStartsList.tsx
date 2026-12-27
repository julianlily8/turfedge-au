import type { ScoredRunner } from '../lib/types';
import {
  buildRecentStartsCaption,
  formatStartMargin,
  groupStartsByPrep,
  mapLegacyTrialsToRecentStarts,
} from '../lib/recentStarts';
import { formatFormString, normalizePersonName } from '../lib/plainLabels';

interface RecentStartsListProps {
  runner: ScoredRunner;
  raceDateIso: string;
  maxStarts?: number;
  compact?: boolean;
  showHeader?: boolean;
  /** Render all start fields on a single clean horizontal line at md+/lg+ (used in Desktop Expand Form) */
  singleLineDesktop?: boolean;
}

/**
 * Shared Recent Starts renderer used in both RunnerAuditDrawer (up to 10 starts)
 * and Expand Form on Desktop & Mobile Racecards (latest 5 starts, compact).
 * Zero horizontal overflow at 360px/390px/768px/1024px/1440px.
 */
export function RecentStartsList({
  runner,
  raceDateIso,
  maxStarts = 10,
  compact = false,
  showHeader = false,
  singleLineDesktop = false,
}: RecentStartsListProps) {
  const hasStructuredHistory = Array.isArray(runner.recent_history) && runner.recent_history.length > 0;
  const rawStarts = hasStructuredHistory
    ? runner.recent_history!.slice(0, maxStarts)
    : mapLegacyTrialsToRecentStarts(runner.trial_runs).slice(0, maxStarts);

  const grouped = groupStartsByPrep(rawStarts, raceDateIso, {
    isDebutant: runner.is_debutant,
    careerStarts: runner.career_starts,
    lastTwentyStarts: runner.last_twenty_starts,
  });

  const isLegacyFallback = !hasStructuredHistory;
  const formStr = formatFormString(runner.last_twenty_starts);
  const caption = buildRecentStartsCaption(grouped, {
    hasStructuredHistory,
    lastTwentyStarts: runner.last_twenty_starts,
  });

  return (
    <div data-testid={compact ? 'expand-recent-starts' : 'drawer-recent-starts'} className="min-w-0">
      {showHeader && (
        <div className="mb-2 flex items-center justify-between gap-2">
          <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--rated-text)]">
            Recent Starts
          </h4>
          {grouped.daysSinceLastRace !== null && (
            <span className="text-[11px] font-medium text-[var(--ink-muted)] tabular-nums">
              {grouped.daysSinceLastRace}d since last race
            </span>
          )}
        </div>
      )}

      {grouped.status === 'debutant_no_trials' ? (
        <div className="rounded-md border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-3 py-2 text-xs font-semibold text-[var(--rated-text)]">
          {grouped.bannerText}
        </div>
      ) : (
        <div className={compact ? 'space-y-2' : 'space-y-3'}>
          {isLegacyFallback && (formStr || runner.days_since_last_run != null || runner.last_run_date) && (
            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-xs text-[var(--ink-muted)] tabular-nums">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  Recent form: <strong className="font-mono text-[var(--ink)]">{formStr || '—'}</strong>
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

          {grouped.preps.map((prep, pIdx) => (
            <div key={`${prep.label}-${pIdx}`} className="space-y-1">
              {prep.topSpellBanner && (
                <div className="rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--rated-text)] tabular-nums">
                  {prep.topSpellBanner}
                </div>
              )}

              {(prep.starts.length > 0 || grouped.status === 'debutant_with_trials') && (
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
                      if (st.jockey) extraBits.push(normalizePersonName(st.jockey));
                      if (st.starting_price !== undefined && st.starting_price > 1) {
                        extraBits.push(`SP $${st.starting_price.toFixed(2)}`);
                      }

                      return (
                        <div
                          key={`${st.date}-${st.track}-${sIdx}`}
                          data-testid={singleLineDesktop ? 'recent-start-row-singleline' : 'recent-start-row'}
                          className={`${compact ? 'px-2.5 py-1.5' : 'px-2.5 py-2'} min-w-0 text-xs tabular-nums`}
                        >
                          <div className="flex items-center justify-between gap-3">
                            <div
                              className={`flex min-w-0 items-center gap-x-1.5 gap-y-0.5 ${
                                singleLineDesktop
                                  ? 'flex-wrap md:flex-nowrap md:overflow-hidden'
                                  : 'flex-wrap'
                              }`}
                            >
                              <span
                                className={`shrink-0 rounded px-1.5 py-0.5 text-center text-[9.5px] font-bold leading-none ${
                                  singleLineDesktop ? 'w-[54px]' : ''
                                } ${
                                  st.type === 'race'
                                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                                    : 'border border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                }`}
                              >
                                {typeLabel}
                              </span>
                              <span className="shrink-0 text-[11px] text-[var(--ink-muted)]">{st.date}</span>
                              <span className="shrink-0 font-semibold text-[var(--ink)]">{st.track}</span>
                              {st.distance_m !== undefined && (
                                <span className="shrink-0 text-[11px] text-[var(--ink-muted)]">{st.distance_m}m</span>
                              )}
                              {st.track_condition && (
                                <span className="shrink-0 text-[11px] text-[var(--ink-muted)]">{st.track_condition}</span>
                              )}
                              {st.class_label && (
                                <span className="shrink-0 rounded bg-[var(--surface-band)] px-1 py-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
                                  {st.class_label}
                                </span>
                              )}
                              {singleLineDesktop && extraBits.length > 0 && (
                                <span className="hidden min-w-0 truncate text-[11px] text-[var(--ink-muted)] md:inline">
                                  · {extraBits.join(' · ')}
                                </span>
                              )}
                            </div>

                            {(posText || marginText) && (
                              <div className="shrink-0 whitespace-nowrap text-right">
                                {posText && (
                                  <span
                                    className={`font-bold ${
                                      st.finish_pos === 1 ? 'text-[var(--pos)]' : 'text-[var(--ink)]'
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
                            <div
                              className={`mt-0.5 break-words text-[10.5px] text-[var(--ink-muted)] ${
                                singleLineDesktop ? 'md:hidden' : ''
                              }`}
                            >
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

          {caption && (
            <p
              className={`text-[11px] leading-snug text-[var(--ink-muted)] tabular-nums ${
                isLegacyFallback ? 'italic' : ''
              }`}
            >
              {caption}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
