import { useState } from 'react';
import { ChevronDown, ChevronUp, ExternalLink } from 'lucide-react';
import type { RecentStart, ScoredRunner } from '../lib/types';
import {
  buildRecentStartsCaption,
  formatStartMarginDisplay,
  groupStartsByPrep,
  mapLegacyTrialsToRecentStarts,
} from '../lib/recentStarts';
import {
  formatFormString,
  formatTrackCondition,
  normalizeApostropheCasing,
  normalizePersonName,
} from '../lib/plainLabels';
import {
  buildRaLongFormUrl,
  buildRaceRestrictionPills,
  detectJumpsBadge,
  expandVenueCode,
  formatOrdinalPosition,
  formatRecentStartClassDisplay,
} from '../lib/formCardHelpers';
import { InfoPopover } from './InfoPopover';

interface RecentStartsListProps {
  runner: ScoredRunner;
  raceDateIso: string;
  maxStarts?: number;
  compact?: boolean;
  showHeader?: boolean;
  /** Render all start fields on a single clean horizontal line at md+/lg+ (used in Desktop Expand Form) */
  singleLineDesktop?: boolean;
  /** Enable Sportsbet-style expandable inset detail rows + View Long Form footer */
  expandableDetails?: boolean;
  /** Suppress inline `?` InfoPopover buttons on compact drawer rows */
  hideClassInfoIcon?: boolean;
}

interface DetailCell {
  label: string;
  value: string;
  info?: string;
}

function formatInRunning(st: RecentStart): string | null {
  const parts: string[] = [];
  if (st.pos_800m !== undefined && st.pos_800m > 0) {
    parts.push(`800m: ${formatOrdinalPosition(st.pos_800m)}`);
  }
  if (st.pos_400m !== undefined && st.pos_400m > 0) {
    parts.push(`400m: ${formatOrdinalPosition(st.pos_400m)}`);
  }
  return parts.length > 0 ? parts.join(' · ') : null;
}

function formatPlacedHorse(name?: string, weightKg?: number): string | null {
  const cleaned = normalizeApostropheCasing(name);
  if (!cleaned) return null;
  if (weightKg !== undefined && Number.isFinite(weightKg) && weightKg > 0) {
    return `${cleaned} (${weightKg.toFixed(1)}kg)`;
  }
  return cleaned;
}

export function buildExpandedDetailRows(st: RecentStart): {
  row1: DetailCell[];
  row2: DetailCell[];
  mobileLeft: DetailCell[];
  mobileRight: DetailCell[];
  footerNote: string | null;
} {
  const marginVal = formatStartMarginDisplay(st.margin_l, st.finish_pos, {
    verbose: true,
    isDeadHeat: st.is_dead_heat,
  });
  const jockeyBase = st.jockey ? normalizePersonName(st.jockey) : '';
  const jockeyVal = jockeyBase
    ? st.claim_kg && st.claim_kg > 0
      ? `${jockeyBase} (a${st.claim_kg}kg)`
      : jockeyBase
    : null;
  const weightVal = st.weight_kg !== undefined && st.weight_kg > 0 ? `${st.weight_kg.toFixed(1)}kg` : null;
  const barrierVal = st.barrier !== undefined && st.barrier > 0 ? String(st.barrier) : null;
  const spVal = st.starting_price !== undefined && st.starting_price > 1 ? `$${st.starting_price.toFixed(2)}` : null;

  const clsDisplay = formatRecentStartClassDisplay(st);
  const classVal = clsDisplay?.detailText || null;
  const timeVal = st.race_time?.trim() || null;
  const inRunningVal = formatInRunning(st);
  const last600Val = st.last_600m?.trim() || null;
  const firstVal = formatPlacedHorse(st.winner_name, st.winner_weight_kg);
  const secondVal = formatPlacedHorse(st.second_place_name, st.second_weight_kg);
  const prizeVal =
    st.prize_money !== undefined && Number.isFinite(st.prize_money) && st.prize_money > 0
      ? `$${Math.round(st.prize_money).toLocaleString('en-AU')}`
      : null;

  const row1: DetailCell[] = [];
  if (marginVal) row1.push({ label: 'Margin', value: marginVal });
  if (jockeyVal) row1.push({ label: 'Jockey', value: jockeyVal });
  if (weightVal) row1.push({ label: 'Weight', value: weightVal });
  if (barrierVal) row1.push({ label: 'Barrier', value: barrierVal });
  if (spVal) row1.push({ label: 'SP', value: spVal });

  const row2: DetailCell[] = [];
  if (classVal) row2.push({ label: 'Class', value: classVal, info: clsDisplay?.tooltip });
  if (timeVal) row2.push({ label: 'Time', value: timeVal });
  if (last600Val) {
    row2.push({ label: 'Last 600m', value: last600Val });
  } else if (inRunningVal) {
    row2.push({ label: 'In-Running', value: inRunningVal });
  }
  if (firstVal) row2.push({ label: '1st', value: firstVal });
  if (secondVal) row2.push({ label: '2nd', value: secondVal });

  const mobileLeft = [...row1];
  const mobileRight = [...row2];
  if (prizeVal) mobileRight.push({ label: 'Prize', value: prizeVal });

  const footerBits: string[] = [];
  if (prizeVal) footerBits.push(`Prize ${prizeVal}`);
  if (last600Val && inRunningVal) footerBits.push(`In-Running: ${inRunningVal}`);

  return {
    row1,
    row2,
    mobileLeft,
    mobileRight,
    footerNote: footerBits.length > 0 ? footerBits.join(' · ') : null,
  };
}

function formatFullTrackCondition(raw?: string | null): string | null {
  const full = formatTrackCondition(raw || '');
  if (!full || full === 'Track TBC') return null;
  return full;
}

function formatCompactMobileSp(price?: number): string | null {
  if (price === undefined || !Number.isFinite(price) || price <= 1) return null;
  if (Math.abs(price - Math.round(price)) < 0.005) {
    return `$${Math.round(price)}`;
  }
  return `$${price.toFixed(2)}`;
}

function abbreviateMobileJockey(rawName?: string): string {
  const norm = rawName ? normalizePersonName(rawName) : '';
  if (!norm) return '';
  const parts = norm.split(/\s+/).filter(Boolean);
  if (parts.length < 2) return norm;
  const first = parts[0];
  if (/^[A-Za-z]\.?$/.test(first)) return norm;
  return `${first[0].toUpperCase()}. ${parts.slice(1).join(' ')}`;
}

function finishPillClass(pos?: number, isTrial?: boolean): string {
  if (isTrial) return 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]';
  if (pos === 1) return 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]';
  if (pos === 2) return 'border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] text-[var(--rated-text)]';
  if (pos === 3) return 'border-[#E05A2B]/40 bg-[var(--value-tint)] text-[var(--brand-coral-text)]';
  return 'border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]';
}

/**
 * Shared Recent Starts renderer used in RunnerAuditDrawer and FullFormCard on Desktop & Mobile Racecards.
 * Displays ALL stored starts by default (no truncation toggle) with Desktop 1-line & Mobile sleek 2-line layouts.
 */
export function RecentStartsList({
  runner,
  raceDateIso,
  maxStarts,
  compact = false,
  showHeader = false,
  singleLineDesktop = false,
  expandableDetails = false,
  hideClassInfoIcon = false,
}: RecentStartsListProps) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null);

  const hasStructuredHistory = Array.isArray(runner.recent_history) && runner.recent_history.length > 0;
  const fullPool = hasStructuredHistory
    ? runner.recent_history!
    : mapLegacyTrialsToRecentStarts(runner.trial_runs);

  const capLimit = typeof maxStarts === 'number' && maxStarts > 0 ? maxStarts : null;
  const rawStarts = capLimit !== null ? fullPool.slice(0, capLimit) : fullPool;

  const grouped = groupStartsByPrep(rawStarts, raceDateIso, {
    isDebutant: runner.is_debutant,
    careerStarts: runner.career_starts,
    lastTwentyStarts: runner.last_twenty_starts,
    maxStarts: capLimit,
  });

  const isLegacyFallback = !hasStructuredHistory;
  const formStr = formatFormString(runner.last_twenty_starts);
  const caption = buildRecentStartsCaption(grouped, {
    hasStructuredHistory,
    lastTwentyStarts: runner.last_twenty_starts,
    showAll: capLimit === null,
  });
  const longFormUrl = buildRaLongFormUrl(runner.ra_horsecode);

  return (
    <div data-testid={compact ? 'expand-recent-starts' : 'drawer-recent-starts'} className="min-w-0">
      {showHeader && (
        <div className="mb-2 flex items-center justify-between gap-2">
          <h4 className="text-xs font-bold uppercase tracking-wider text-[var(--rated-text)]">
            Recent Starts
          </h4>
          {grouped.daysSinceLastRace !== null && (
            <span className="text-[11px] font-medium text-[var(--ink-muted)] tabular-nums">
              {grouped.daysSinceLastRace} days since last race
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
                  <div className="divide-y divide-[var(--hairline)] overflow-hidden rounded-md border border-[var(--hairline)] bg-[var(--surface)]">
                    {prep.starts.map((st, sIdx) => {
                      const rowKey = `${pIdx}-${st.date}-${st.track}-${sIdx}`;
                      const isTrial = st.type !== 'race';
                      const jumpsBadge = !isTrial ? detectJumpsBadge(st) : null;
                      const typeLabel =
                        st.type === 'race'
                          ? jumpsBadge || 'RACE'
                          : st.type === 'jumpout'
                          ? 'JUMPOUT'
                          : 'TRIAL';
                      const isRowDeadHeat = Boolean(
                        !isTrial && (st.is_dead_heat || (st.finish_pos === 1 && st.margin_l === 0))
                      );
                      const protestOutcome = st.protest_outcome || null;
                      const posText =
                        st.finish_pos !== undefined
                          ? st.field_size !== undefined
                            ? `${st.finish_pos}/${st.field_size}`
                            : `#${st.finish_pos}`
                          : null;
                      const mobilePosText =
                        st.finish_pos !== undefined
                          ? isTrial
                            ? `${st.type === 'jumpout' ? 'Jumpout' : 'Trial'} ${st.finish_pos}${st.field_size ? `/${st.field_size}` : ''}`
                            : `${formatOrdinalPosition(st.finish_pos)}${st.field_size ? `/${st.field_size}` : ''}`
                          : isTrial
                          ? st.type === 'jumpout'
                            ? 'Jumpout'
                            : 'Trial'
                          : null;
                      const marginText = formatStartMarginDisplay(st.margin_l, st.finish_pos, {
                        isDeadHeat: st.is_dead_heat,
                      });
                      const trackCondFull = formatFullTrackCondition(st.track_condition);
                      const restrictionPills = !isTrial ? buildRaceRestrictionPills(st) : null;
                      const plainClassText = restrictionPills
                        ? [restrictionPills.agePill, restrictionPills.sexPill, restrictionPills.classPill]
                            .filter(Boolean)
                            .join(' ')
                        : '';
                      const spShort =
                        st.starting_price !== undefined && st.starting_price > 1
                          ? `$${st.starting_price.toFixed(2)}`
                          : null;
                      const venueFull = expandVenueCode(st.track);

                      const details = buildExpandedDetailRows(st);
                      const hasDetailCells = details.row1.length > 0 || details.row2.length > 0;
                      const isExpanded = expandableDetails && hasDetailCells && expandedKey === rowKey;

                      const desktopMetaBits: string[] = [];
                      if (st.barrier !== undefined && st.barrier > 0) desktopMetaBits.push(`Br ${st.barrier}`);
                      if (st.weight_kg !== undefined && st.weight_kg > 0) desktopMetaBits.push(`${st.weight_kg.toFixed(1)}kg`);
                      if (st.jockey) desktopMetaBits.push(normalizePersonName(st.jockey));
                      if (spShort) desktopMetaBits.push(`SP ${spShort}`);

                      // Mobile Line 2: plain muted text combining Class + Br + kg + Jockey + SP (zero nested pills)
                      const mobileLine2Bits: string[] = [];
                      if (plainClassText) mobileLine2Bits.push(plainClassText);
                      mobileLine2Bits.push(...desktopMetaBits);

                      // Structured < md FullFormCard Line 2 pieces so Going/Class/Br/kg & SP stay shrink-0 while ONLY jockey truncates
                      const mobilePrefixBits: string[] = [];
                      if (plainClassText) mobilePrefixBits.push(plainClassText);
                      if (st.barrier !== undefined && st.barrier > 0) mobilePrefixBits.push(`Br ${st.barrier}`);
                      if (st.weight_kg !== undefined && st.weight_kg > 0) mobilePrefixBits.push(`${st.weight_kg.toFixed(1)}kg`);
                      const mobileJockeyShort = abbreviateMobileJockey(st.jockey);
                      const mobileSpShort = formatCompactMobileSp(st.starting_price);
                      const hasMobilePrefix = Boolean(trackCondFull || mobilePrefixBits.length > 0);

                      const rightEndBadges = (
                        <div className="flex shrink-0 items-center gap-1.5 whitespace-nowrap text-right">
                          {isRowDeadHeat && (
                            <span
                              data-testid="recent-start-dh-pill"
                              title="Dead Heat"
                              className="rounded bg-amber-500/15 px-1 py-0.5 text-[9px] font-bold leading-none text-amber-800 dark:text-amber-300"
                            >
                              DH
                            </span>
                          )}
                          {protestOutcome === 'promoted' && (
                            <span
                              data-testid="recent-start-protest-pill"
                              title="Promoted on protest"
                              className="rounded bg-[var(--pos-bg)] px-1 py-0.5 text-[9px] font-bold leading-none text-[var(--pos)]"
                            >
                              PROTEST ↑
                            </span>
                          )}
                          {protestOutcome === 'relegated' && (
                            <span
                              data-testid="recent-start-protest-pill"
                              title="Relegated on protest"
                              className="rounded bg-[var(--neg-bg)] px-1 py-0.5 text-[9px] font-bold leading-none text-[var(--neg)]"
                            >
                              PROTEST ↓
                            </span>
                          )}
                          {!mobilePosText && posText && (
                            <span
                              className={`font-bold ${
                                st.finish_pos === 1 ? 'text-[var(--pos)]' : 'text-[var(--ink)]'
                              }`}
                            >
                              {posText}
                            </span>
                          )}
                          {marginText && (
                            <span
                              className={`text-[11px] ${
                                st.finish_pos === 1
                                  ? 'font-semibold text-[var(--pos)]'
                                  : 'text-[var(--ink-muted)]'
                              }`}
                            >
                              {marginText}
                            </span>
                          )}
                          {expandableDetails && hasDetailCells && (
                            <span className="text-[var(--ink-muted)]">
                              {isExpanded ? (
                                <ChevronUp className="h-3.5 w-3.5" />
                              ) : (
                                <ChevronDown className="h-3.5 w-3.5" />
                              )}
                            </span>
                          )}
                        </div>
                      );

                      const rowContent = (
                        <div className="min-w-0">
                          {/* Desktop >= md Single-Line Horizontal Row (FullFormCard) */}
                          {singleLineDesktop && (
                            <div
                              data-testid="recent-start-desktop-line"
                              className="hidden min-w-0 items-center justify-between gap-2 md:flex"
                            >
                              <div className="flex min-w-0 flex-1 items-center gap-x-1.5 overflow-hidden">
                                {mobilePosText && (
                                  <span
                                    data-testid="recent-start-finish-pill"
                                    className={`inline-flex shrink-0 items-center justify-center rounded border px-1.5 py-0.5 text-[10px] font-bold leading-none ${finishPillClass(
                                      st.finish_pos,
                                      isTrial
                                    )}`}
                                  >
                                    {mobilePosText}
                                  </span>
                                )}
                                {jumpsBadge && (
                                  <span
                                    data-testid="recent-start-jumps-badge"
                                    className="shrink-0 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[9.5px] font-bold leading-none text-amber-800 dark:text-amber-300"
                                  >
                                    {typeLabel}
                                  </span>
                                )}
                                <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--ink-muted)]">
                                  {st.date}
                                </span>
                                <span className="shrink-0 whitespace-nowrap font-semibold text-[11.5px] text-[var(--ink)]">
                                  {venueFull}
                                </span>
                                {st.distance_m !== undefined && (
                                  <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--ink-muted)]">
                                    {st.distance_m}m
                                  </span>
                                )}
                                {trackCondFull && (
                                  <span
                                    data-testid="recent-start-going-badge"
                                    className="shrink-0 whitespace-nowrap rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold leading-none text-[var(--ink-muted)]"
                                  >
                                    {trackCondFull}
                                  </span>
                                )}
                                {restrictionPills && (
                                  <span className="inline-flex shrink-0 items-center gap-1">
                                    {restrictionPills.agePill && (
                                      <span
                                        data-testid="recent-start-age-pill"
                                        className="inline-block whitespace-nowrap rounded bg-[var(--surface-band)] px-1 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--ink-muted)]"
                                      >
                                        {restrictionPills.agePill}
                                      </span>
                                    )}
                                    {restrictionPills.sexPill && (
                                      <span
                                        data-testid="recent-start-sex-pill"
                                        className="inline-block whitespace-nowrap rounded bg-[var(--surface-band)] px-1 py-0.5 text-[9.5px] font-semibold leading-none text-[var(--ink-muted)]"
                                      >
                                        {restrictionPills.sexPill}
                                      </span>
                                    )}
                                    {restrictionPills.classPill && (
                                      <span
                                        data-testid="recent-start-class-pill"
                                        title={restrictionPills.tooltip}
                                        className={`inline-block max-w-[130px] truncate whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] leading-none ${
                                          restrictionPills.isRawFallback
                                            ? 'bg-[var(--surface-band)] font-medium text-[var(--ink)]'
                                            : 'bg-[#0D3B4C]/10 font-semibold text-[var(--ink)] dark:bg-sky-400/15 dark:text-sky-100'
                                        }`}
                                      >
                                        {restrictionPills.classPill}
                                      </span>
                                    )}
                                    {!hideClassInfoIcon && !(expandableDetails && hasDetailCells) && restrictionPills.tooltip && (
                                      <InfoPopover
                                        label="Class condition explained"
                                        content={restrictionPills.tooltip}
                                      />
                                    )}
                                  </span>
                                )}
                                {desktopMetaBits.length > 0 && (
                                  <span
                                    data-testid="recent-start-desktop-meta"
                                    className="min-w-0 truncate text-[10.5px] text-[var(--ink-muted)]"
                                    title={desktopMetaBits.join(' · ')}
                                  >
                                    · {desktopMetaBits.join(' · ')}
                                  </span>
                                )}
                              </div>
                              {rightEndBadges}
                            </div>
                          )}

                          {/* Mobile < md (and narrow Drawer) Strict 2-Line Layout — zero 3-line Going wrap or blocky class pills */}
                          <div className={singleLineDesktop ? 'space-y-0.5 md:hidden' : 'space-y-0.5'}>
                            {/* Line 1: Finish · Date · Venue · Dist | Margin (flex-nowrap so Going never drops to a middle line) */}
                            <div
                              data-testid="recent-start-mobile-line1"
                              className="flex min-w-0 items-center justify-between gap-2"
                            >
                              <div className="flex min-w-0 flex-nowrap items-center gap-x-1.5 overflow-hidden">
                                {mobilePosText && (
                                  <span
                                    data-testid={singleLineDesktop ? 'recent-start-mobile-finish-pill' : 'recent-start-finish-pill'}
                                    className={`inline-flex shrink-0 items-center justify-center rounded border px-1.5 py-0.5 text-[10px] font-bold leading-none ${finishPillClass(
                                      st.finish_pos,
                                      isTrial
                                    )}`}
                                  >
                                    {mobilePosText}
                                  </span>
                                )}
                                {jumpsBadge && (
                                  <span
                                    data-testid={singleLineDesktop ? undefined : 'recent-start-jumps-badge'}
                                    className="shrink-0 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[9.5px] font-bold leading-none text-amber-800 dark:text-amber-300"
                                  >
                                    {typeLabel}
                                  </span>
                                )}
                                <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--ink-muted)]">
                                  {st.date}
                                </span>
                                <span
                                  title={venueFull}
                                  className="min-w-0 truncate font-semibold text-[11.5px] text-[var(--ink)]"
                                >
                                  {venueFull}
                                </span>
                                {st.distance_m !== undefined && (
                                  <span className="shrink-0 whitespace-nowrap text-[11px] text-[var(--ink-muted)]">
                                    {st.distance_m}m
                                  </span>
                                )}
                              </div>
                              {rightEndBadges}
                            </div>

                            {/* Line 2: Going · Class · Br X · XXkg · Jockey · SP $X */}
                            {(trackCondFull || mobileLine2Bits.length > 0) &&
                              (singleLineDesktop ? (
                                <div
                                  data-testid="recent-start-meta-line"
                                  className="flex min-w-0 items-center gap-1 overflow-hidden whitespace-nowrap text-[10.5px] leading-snug text-[var(--ink-muted)]"
                                  title={[trackCondFull, ...mobileLine2Bits].filter(Boolean).join(' · ')}
                                >
                                  {hasMobilePrefix && (
                                    <span data-testid="recent-start-mobile-prefix" className="shrink-0">
                                      {trackCondFull && (
                                        <span
                                          data-testid="recent-start-mobile-going"
                                          className="font-medium text-[var(--ink)]/85"
                                        >
                                          {trackCondFull}
                                        </span>
                                      )}
                                      {trackCondFull && mobilePrefixBits.length > 0 && ' · '}
                                      {mobilePrefixBits.join(' · ')}
                                    </span>
                                  )}
                                  {mobileJockeyShort && (
                                    <span data-testid="recent-start-mobile-jockey" className="min-w-0 truncate">
                                      {hasMobilePrefix && '· '}
                                      {mobileJockeyShort}
                                    </span>
                                  )}
                                  {mobileSpShort && (
                                    <span data-testid="recent-start-mobile-sp" className="shrink-0">
                                      {(hasMobilePrefix || mobileJockeyShort) && '· '}
                                      SP {mobileSpShort}
                                    </span>
                                  )}
                                  {!hideClassInfoIcon &&
                                    !(expandableDetails && hasDetailCells) &&
                                    restrictionPills?.tooltip && (
                                      <InfoPopover
                                        label="Class condition explained"
                                        content={restrictionPills.tooltip}
                                      />
                                    )}
                                </div>
                              ) : (
                                <div
                                  data-testid="recent-start-meta-line"
                                  className="flex min-w-0 items-center gap-1 text-[10.5px] leading-snug text-[var(--ink-muted)]"
                                  title={[trackCondFull, ...mobileLine2Bits].filter(Boolean).join(' · ')}
                                >
                                  <span className="min-w-0 truncate">
                                    {trackCondFull && (
                                      <span
                                        data-testid="recent-start-mobile-going"
                                        className="font-medium text-[var(--ink)]/85"
                                      >
                                        {trackCondFull}
                                      </span>
                                    )}
                                    {trackCondFull && mobileLine2Bits.length > 0 && ' · '}
                                    {mobileLine2Bits.join(' · ')}
                                  </span>
                                  {!hideClassInfoIcon &&
                                    !(expandableDetails && hasDetailCells) &&
                                    restrictionPills?.tooltip && (
                                      <InfoPopover
                                        label="Class condition explained"
                                        content={restrictionPills.tooltip}
                                      />
                                    )}
                                </div>
                              ))}
                          </div>
                        </div>
                      );

                      return (
                        <div
                          key={rowKey}
                          data-testid={singleLineDesktop ? 'recent-start-row-singleline' : 'recent-start-row'}
                          className="min-w-0 text-xs tabular-nums"
                        >
                          {expandableDetails && hasDetailCells ? (
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              onClick={(e) => {
                                e.stopPropagation();
                                setExpandedKey(isExpanded ? null : rowKey);
                              }}
                              className="block w-full px-2.5 py-1.5 text-left transition hover:bg-[var(--surface-subtle)]"
                            >
                              {rowContent}
                            </button>
                          ) : (
                            <div className="px-2.5 py-1.5">
                              {rowContent}
                            </div>
                          )}

                          {/* Sportsbet-Style Expanded Inset Labeled Key-Value Grid */}
                          {isExpanded && (
                            <div
                              data-testid="recent-start-expanded-panel"
                              onClick={(e) => e.stopPropagation()}
                              className="border-t border-dashed border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5"
                            >
                              {/* Desktop >= md: 5-column x 2-row labeled grid */}
                              <div className="hidden space-y-2 md:block">
                                {details.row1.length > 0 && (
                                  <div className="grid grid-cols-5 gap-x-3 gap-y-1">
                                    {details.row1.map((cell) => (
                                      <div key={cell.label} className="min-w-0">
                                        <div className="text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                                          {cell.label}
                                        </div>
                                        <div className="mt-0.5 truncate text-[11.5px] font-semibold text-[var(--ink)]">
                                          {cell.value}
                                        </div>
                                      </div>
                                    ))}
                                  </div>
                                )}
                                {details.row2.length > 0 && (
                                  <div className="grid grid-cols-5 gap-x-3 gap-y-1">
                                    {details.row2.map((cell) => (
                                      <div key={cell.label} className="min-w-0">
                                        <div className="inline-flex items-center gap-1 text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                                          <span>{cell.label}</span>
                                          {cell.info && (
                                            <InfoPopover
                                              label="Class condition explained"
                                              content={cell.info}
                                            />
                                          )}
                                        </div>
                                        <div className="mt-0.5 truncate text-[11.5px] font-semibold text-[var(--ink)]">
                                          {cell.value}
                                        </div>
                                      </div>
                                    ))}
                                  </div>
                                )}
                                {details.footerNote && (
                                  <div className="border-t border-[var(--hairline)]/60 pt-1.5 text-[10.5px] font-medium text-[var(--ink-muted)]">
                                    {details.footerNote}
                                  </div>
                                )}
                              </div>

                              {/* Mobile < md: 2-column labeled grid inside rounded muted card */}
                              <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-2.5 md:hidden">
                                <div className="space-y-1.5">
                                  {details.mobileLeft.map((cell) => (
                                    <div key={cell.label} className="min-w-0">
                                      <div className="text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                                        {cell.label}
                                      </div>
                                      <div className="truncate text-[11px] font-semibold text-[var(--ink)]">
                                        {cell.value}
                                      </div>
                                    </div>
                                  ))}
                                </div>
                                <div className="space-y-1.5">
                                  {details.mobileRight.map((cell) => (
                                    <div key={cell.label} className="min-w-0">
                                      <div className="inline-flex items-center gap-1 text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                                        <span>{cell.label}</span>
                                        {cell.info && (
                                          <InfoPopover
                                            label="Class condition explained"
                                            content={cell.info}
                                          />
                                        )}
                                      </div>
                                      <div className="truncate text-[11px] font-semibold text-[var(--ink)]">
                                        {cell.value}
                                      </div>
                                    </div>
                                  ))}
                                </div>
                                {details.footerNote && (
                                  <div className="col-span-2 border-t border-[var(--hairline)]/60 pt-1.5 text-[10px] font-medium text-[var(--ink-muted)]">
                                    {details.footerNote}
                                  </div>
                                )}
                              </div>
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

          {/* Footer: caption + View Long Form link (all stored starts shown by default) */}
          {(caption || (expandableDetails && longFormUrl)) && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px] text-[var(--ink-muted)] tabular-nums">
              {caption ? (
                <span className={isLegacyFallback ? 'italic' : ''}>{caption}</span>
              ) : (
                <span />
              )}
              {expandableDetails && longFormUrl && (
                <a
                  href={longFormUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={(e) => e.stopPropagation()}
                  className="inline-flex items-center gap-1 font-semibold text-[var(--rated-text)] hover:underline"
                >
                  View Long Form
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
