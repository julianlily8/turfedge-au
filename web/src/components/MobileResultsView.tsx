import { useEffect, useMemo, useState } from 'react';
import { Calendar, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, RotateCcw, Search, X } from 'lucide-react';
import type { OddsOverrideMap } from '../lib/profitability';
import type { HistoryScope } from '../lib/historyScope';
import { normalizeApostropheCasing } from '../lib/plainLabels';
import {
  computeSelectedExoticsSummary,
  type AllDimensionBreakdowns,
  type BreakdownDimension,
  type DailyPnlEntry,
  type EquitySeriesResult,
  type ExoticSeriesKey,
  type ExoticsEquitySeriesResult,
  type ReconciledReturnsSummary,
  type ResultOutcomeFilter,
  type ResultsTimeframe,
  type SettledTicketRow,
} from '../lib/resultsAnalytics';
import type { ActiveSliceFilter, PassiveExoticSummaryItem } from './DesktopResultsView';
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';
import { EXOTIC_SERIES_COLORS, ExoticsEquityChart, ResultsEquityChart } from './ResultsEquityChart';

type MobileSubTab = 'overview' | 'breakdowns' | 'settled';

interface Props {
  historyScope: HistoryScope;
  onHistoryScopeChange: (v: HistoryScope) => void;
  coreOnly: boolean;
  onToggleCoreOnly: (enable: boolean) => void;
  timeframe: ResultsTimeframe;
  onTimeframeChange: (tf: ResultsTimeframe) => void;
  timeframeCounts: Record<ResultsTimeframe, number>;
  showLegacyOverlay: boolean;
  onToggleLegacyOverlay: () => void;
  showTrackedExotics: boolean;
  onToggleTrackedExotics: () => void;
  passiveExotics: PassiveExoticSummaryItem[];
  exoticsEquitySeries: ExoticsEquitySeriesResult | null;
  summary: ReconciledReturnsSummary;
  equitySeries: EquitySeriesResult;
  breakdowns: AllDimensionBreakdowns;
  dailyEntries: DailyPnlEntry[];
  ticketRows: SettledTicketRow[];
  totalRaceCountInScope: number;
  outcomeFilter: ResultOutcomeFilter;
  onOutcomeFilterChange: (f: ResultOutcomeFilter) => void;
  sliceFilter: ActiveSliceFilter;
  onToggleSlice: (dim: BreakdownDimension | 'date', value: string) => void;
  onClearAllFilters: () => void;
  searchQuery: string;
  onSearchQueryChange: (q: string) => void;
  overrides: OddsOverrideMap;
  onUpdateOverride: (oKey: string, val: string) => void;
  onResetOverrides: () => void;
  isDark: boolean;
  onOpenRatingsHelp?: () => void;
  onNavigateModel?: () => void;
  initialChartMode?: 'top_picks' | 'exotics';
  initialSubTab?: MobileSubTab;
}

const TIMEFRAME_PILLS: { key: ResultsTimeframe; label: string }[] = [
  { key: 'today', label: 'Today' },
  { key: '7d', label: '7D' },
  { key: '30d', label: '30D' },
  { key: 'all', label: 'All' },
];

const DIMENSION_TABS: { key: BreakdownDimension; label: string }[] = [
  { key: 'state', label: 'State' },
  { key: 'odds', label: 'Odds' },
  { key: 'condition', label: 'Cond' },
  { key: 'distance', label: 'Dist' },
];

const OUTCOME_PILLS: { key: ResultOutcomeFilter; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'won', label: 'Won' },
  { key: 'lost', label: 'Lost' },
  { key: 'skipped', label: 'Skipped' },
];

const SETTLED_PAGE_SIZES = [25, 50, 100] as const;
type SettledPageSize = (typeof SETTLED_PAGE_SIZES)[number];

function buildMobilePriceMeta(row: SettledTicketRow): string {
  const parts: string[] = [];
  if (row.livePrice) parts.push(`Market $${row.livePrice.toFixed(2)}`);
  if (row.spPrice) parts.push(`SP $${row.spPrice.toFixed(2)}`);
  const toteDiv =
    row.onePoolWinDiv && (!row.spPrice || Math.abs(row.onePoolWinDiv - row.spPrice) >= 0.01)
      ? row.onePoolWinDiv
      : row.toteSpSource === 'one_pool' &&
        row.settledOdds &&
        row.spPrice &&
        Math.abs(row.settledOdds - row.spPrice) >= 0.01
      ? row.settledOdds
      : null;
  if (toteDiv) parts.push(`Tote $${toteDiv.toFixed(2)}`);
  if (row.hasDeduction) parts.push('(ded.)');
  if (row.ratedPrice) parts.push(`Rated $${row.ratedPrice.toFixed(2)}`);
  return parts.join(' · ');
}

function fmtSigned(val: number): string {
  const abs = Math.abs(val).toLocaleString('en-AU', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (val > 0) return `+$${abs}`;
  if (val < 0) return `-$${abs}`;
  return '$0.00';
}

function fmtSignedPot(val: number): string {
  const sign = val > 0 ? '+' : '';
  return `${sign}${val.toFixed(1)}%`;
}

function fmtWholeOrDec(val: number): string {
  return Math.abs(val - Math.round(val)) < 1e-6
    ? `$${Math.round(val).toLocaleString('en-AU')}`
    : `$${val.toLocaleString('en-AU', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function MobileResultsView({
  historyScope,
  onHistoryScopeChange,
  coreOnly,
  onToggleCoreOnly,
  timeframe,
  onTimeframeChange,
  timeframeCounts,
  showLegacyOverlay,
  onToggleLegacyOverlay,
  showTrackedExotics,
  onToggleTrackedExotics,
  passiveExotics,
  exoticsEquitySeries,
  summary,
  equitySeries,
  breakdowns,
  dailyEntries,
  ticketRows,
  totalRaceCountInScope,
  outcomeFilter,
  onOutcomeFilterChange,
  sliceFilter,
  onToggleSlice,
  onClearAllFilters,
  searchQuery,
  onSearchQueryChange,
  overrides,
  onUpdateOverride,
  onResetOverrides,
  isDark,
  onOpenRatingsHelp,
  onNavigateModel,
  initialChartMode = 'top_picks',
  initialSubTab = 'overview',
}: Props) {
  const [subTab, setSubTab] = useState<MobileSubTab>(initialSubTab);
  const [activeDimension, setActiveDimension] = useState<BreakdownDimension>('state');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [pageSize, setPageSize] = useState<SettledPageSize>(25);
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [chartMode, setChartMode] = useState<'top_picks' | 'exotics'>(initialChartMode);
  const [exoticsViewMode, setExoticsViewMode] = useState<'individual' | 'bundled'>('individual');
  const [selectedExoticTypes, setSelectedExoticTypes] = useState<ExoticSeriesKey[] | null>(null);

  const isV20Scope = historyScope === 'v2.0_live';
  const showSingleModelOnlyTag = historyScope !== 'v1.0_legacy';
  const singleModelOnlyLabel = isV20Scope ? 'Current only' : 'Earlier only';
  const effectiveExoticsVisible = isV20Scope || showTrackedExotics;

  const effectiveChartMode: 'top_picks' | 'exotics' =
    effectiveExoticsVisible && exoticsEquitySeries && exoticsEquitySeries.availableTypes.length > 0
      ? chartMode
      : 'top_picks';

  const availableExoticKeys = useMemo<ExoticSeriesKey[]>(
    () => exoticsEquitySeries?.availableTypes ?? [],
    [exoticsEquitySeries]
  );

  const activeExoticKeys = useMemo<ExoticSeriesKey[]>(() => {
    if (availableExoticKeys.length === 0) return [];
    if (!selectedExoticTypes) return availableExoticKeys;
    const valid = selectedExoticTypes.filter((k) => availableExoticKeys.includes(k));
    return valid.length > 0 ? valid : availableExoticKeys;
  }, [availableExoticKeys, selectedExoticTypes]);

  const activeExoticsSummary = useMemo(() => {
    if (!exoticsEquitySeries) return null;
    return computeSelectedExoticsSummary(exoticsEquitySeries, exoticsViewMode, activeExoticKeys);
  }, [exoticsEquitySeries, exoticsViewMode, activeExoticKeys]);

  const handleToggleExoticCard = (rawKey: string) => {
    const key = rawKey as ExoticSeriesKey;
    if (!availableExoticKeys.includes(key)) return;
    if (effectiveChartMode !== 'exotics' || exoticsViewMode === 'bundled') {
      setChartMode('exotics');
      setExoticsViewMode('individual');
      setSelectedExoticTypes([key]);
      return;
    }
    const current = selectedExoticTypes ?? availableExoticKeys;
    const isPresent = current.includes(key);
    if (isPresent) {
      const next = current.filter((k) => k !== key);
      setSelectedExoticTypes(next.length === 0 ? null : next);
    } else {
      const next = [...current, key];
      setSelectedExoticTypes(next.length >= availableExoticKeys.length ? null : next);
    }
  };

  const bestDay = useMemo(() => {
    if (dailyEntries.length === 0) return null;
    return dailyEntries.reduce((best, cur) => (cur.netProfit > best.netProfit ? cur : best), dailyEntries[0]);
  }, [dailyEntries]);

  const activeFilterChips = useMemo(() => {
    const chips: { dim: BreakdownDimension | 'date'; label: string; value: string }[] = [];
    sliceFilter.state.forEach((v) => chips.push({ dim: 'state', label: v, value: v }));
    sliceFilter.oddsBand.forEach((v) => chips.push({ dim: 'odds', label: v, value: v }));
    sliceFilter.conditionBand.forEach((v) => chips.push({ dim: 'condition', label: v, value: v }));
    sliceFilter.distanceBand.forEach((v) => chips.push({ dim: 'distance', label: v, value: v }));
    if (sliceFilter.date) chips.push({ dim: 'date', label: sliceFilter.date, value: sliceFilter.date });
    return chips;
  }, [sliceFilter]);

  const hasAnyActiveFilter =
    activeFilterChips.length > 0 || outcomeFilter !== 'all' || searchQuery.trim().length > 0;

  const overrideCount = Object.keys(overrides).length;
  const activeDimRows = breakdowns[activeDimension];

  const handleTapSlice = (dim: BreakdownDimension | 'date', value: string) => {
    onToggleSlice(dim, value);
  };

  const isSliceSelected = (dim: BreakdownDimension, key: string): boolean => {
    if (dim === 'state') return sliceFilter.state.includes(key);
    if (dim === 'odds') return sliceFilter.oddsBand.includes(key);
    if (dim === 'condition') return sliceFilter.conditionBand.includes(key);
    return sliceFilter.distanceBand.includes(key);
  };

  const activeDimSelectionCount =
    activeDimension === 'state'
      ? sliceFilter.state.length
      : activeDimension === 'odds'
      ? sliceFilter.oddsBand.length
      : activeDimension === 'condition'
      ? sliceFilter.conditionBand.length
      : sliceFilter.distanceBand.length;

  const sortedTickets = useMemo(
    () =>
      [...ticketRows].sort(
        (a, b) =>
          b.date.localeCompare(a.date) ||
          a.meetingName.localeCompare(b.meetingName) ||
          b.raceNumber - a.raceNumber
      ),
    [ticketRows]
  );

  useEffect(() => {
    setCurrentPage(1);
  }, [historyScope, coreOnly, timeframe, outcomeFilter, searchQuery, sliceFilter, pageSize, sortedTickets.length]);

  const totalPages = Math.max(1, Math.ceil(sortedTickets.length / pageSize));
  const safePage = Math.min(currentPage, totalPages);
  const pageStartIdx = (safePage - 1) * pageSize;
  const pageEndIdx = Math.min(sortedTickets.length, pageStartIdx + pageSize);
  const paginatedTickets = useMemo(
    () => sortedTickets.slice(pageStartIdx, pageEndIdx),
    [sortedTickets, pageStartIdx, pageEndIdx]
  );

  return (
    <div className="space-y-3" data-testid="mobile-results-view">
      {/* Compact Scope + History Bar */}
      <div className="flex items-center justify-between gap-2">
        <div
          className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-0.5"
          role="group"
          aria-label="Track scope"
        >
          <button
            type="button"
            onClick={() => onToggleCoreOnly(true)}
            className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition ${
              coreOnly ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
            }`}
          >
            Main Tracks
          </button>
          <button
            type="button"
            onClick={() => onToggleCoreOnly(false)}
            className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition ${
              !coreOnly ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
            }`}
          >
            All Tracks
          </button>
        </div>

        <HistoryScopeSelect
          value={historyScope}
          onChange={onHistoryScopeChange}
          compact
        />
      </div>

      {/* Active Dashboard Cross-Filter Chips (visible across Overview, Breakdowns & Settled) */}
      {activeFilterChips.length > 0 && (
        <div
          data-testid="active-crossfilter-bar"
          className="flex flex-wrap items-center gap-1.5 rounded-lg border border-[var(--brand-coral)]/40 bg-[var(--value-tint)]/75 px-3 py-2"
        >
          <span className="text-[10px] font-bold uppercase tracking-wide text-[var(--brand-coral-text)]">
            Filtered:
          </span>
          {activeFilterChips.map((chip) => (
            <button
              key={`mob-hero-${chip.dim}-${chip.value}`}
              type="button"
              onClick={() => onToggleSlice(chip.dim, chip.value)}
              className="inline-flex min-h-[32px] items-center gap-1 rounded-full border border-[var(--brand-coral)]/50 bg-[var(--surface)] px-2.5 text-[11px] font-semibold text-[var(--brand-coral-text)]"
            >
              {chip.label}
              <X className="h-3 w-3" />
            </button>
          ))}
          <button
            type="button"
            onClick={onClearAllFilters}
            className="ml-auto min-h-[32px] px-1.5 text-xs font-semibold text-[var(--brand-coral-text)]"
          >
            Clear
          </button>
        </div>
      )}

      {/* Compact Hero P/L + Equity Chart Card */}
      <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
        <div className="flex items-start justify-between gap-2">
          <div>
            {effectiveChartMode === 'exotics' && exoticsEquitySeries && activeExoticsSummary ? (
              <>
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  <span data-testid="exotics-hero-label">
                    {activeExoticsSummary.title} · {activeExoticsSummary.stakeVerb}{' '}
                    {fmtWholeOrDec(activeExoticsSummary.staked)}
                  </span>
                  {showSingleModelOnlyTag && !activeExoticsSummary.hasLegacy && (
                    <span
                      data-testid="exotics-single-model-tag"
                      className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1 py-0.5 text-[9.5px] normal-case"
                    >
                      {singleModelOnlyLabel}
                    </span>
                  )}
                </div>
                <div className="mt-0.5 flex flex-wrap items-baseline gap-2">
                  <span
                    data-testid="hero-net-pnl"
                    className={`font-display text-2xl font-bold tracking-tight tabular-nums ${
                      activeExoticsSummary.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                    }`}
                  >
                    {fmtSigned(activeExoticsSummary.netProfit)}
                  </span>
                  <span
                    data-testid="hero-pot"
                    className={`rounded border px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${
                      activeExoticsSummary.potPct >= 0
                        ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                        : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                    }`}
                  >
                    {fmtSignedPot(activeExoticsSummary.potPct)} POT
                  </span>
                </div>
              </>
            ) : (
              <>
                <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  Top Picks · $10 Flat
                </div>
                <div className="mt-0.5 flex flex-wrap items-baseline gap-2">
                  <span
                    data-testid="hero-net-pnl"
                    className={`font-display text-2xl font-bold tracking-tight tabular-nums ${
                      summary.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                    }`}
                  >
                    {fmtSigned(summary.netProfit)}
                  </span>
                  <span
                    data-testid="hero-pot"
                    className={`rounded border px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${
                      summary.potPct >= 0
                        ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                        : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                    }`}
                  >
                    {fmtSignedPot(summary.potPct)} POT
                  </span>
                </div>
              </>
            )}
          </div>

          {effectiveExoticsVisible && exoticsEquitySeries && availableExoticKeys.length > 0 && (
            <div
              className="inline-flex shrink-0 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
              role="group"
              aria-label="Chart mode"
              data-testid="chart-mode-switcher"
            >
              <button
                type="button"
                onClick={() => setChartMode('top_picks')}
                className={`min-h-[34px] rounded px-2 text-[11px] font-semibold ${
                  effectiveChartMode === 'top_picks' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                }`}
              >
                Top Picks
              </button>
              <button
                type="button"
                onClick={() => setChartMode('exotics')}
                className={`min-h-[34px] rounded px-2 text-[11px] font-semibold ${
                  effectiveChartMode === 'exotics' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                }`}
              >
                Exotics
              </button>
            </div>
          )}
        </div>

        <p
          data-testid="reconciled-count"
          className="mt-1 text-[11px] tabular-nums text-[var(--ink-muted)]"
        >
          {effectiveChartMode === 'exotics' && exoticsEquitySeries && activeExoticsSummary
            ? `${activeExoticsSummary.bets} tickets · ${activeExoticsSummary.wins} wins · Ret ${fmtWholeOrDec(
                activeExoticsSummary.returned
              )}`
            : `${summary.resultedRaces} resulted · ${summary.stakedBets} staked${
                summary.skippedCount > 0 ? ` (${summary.skippedCount} skipped)` : ''
              }`}
        </p>

        {/* Individual vs Bundled Sub-Control + Legend on Mobile Exotics (persists across Overview / Breakdowns / Settled) */}
        {effectiveChartMode === 'exotics' &&
          exoticsEquitySeries &&
          availableExoticKeys.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5 text-[10.5px]">
              <div className="flex flex-wrap items-center gap-1">
                {exoticsViewMode === 'individual' &&
                  availableExoticKeys.map((k) => {
                    const active = activeExoticKeys.includes(k);
                    const color = isDark ? EXOTIC_SERIES_COLORS[k].dark : EXOTIC_SERIES_COLORS[k].light;
                    return (
                      <button
                        key={k}
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleToggleExoticCard(k)}
                        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-semibold ${
                          active
                            ? 'bg-[var(--surface-band)] text-[var(--ink)]'
                            : 'text-[var(--ink-muted)]/60'
                        }`}
                      >
                        <span
                          className="h-1.5 w-1.5 rounded-full"
                          style={{ backgroundColor: color, opacity: active ? 1 : 0.35 }}
                        />
                        {exoticsEquitySeries.byType[k].label}
                      </button>
                    );
                  })}
              </div>
              <div className="inline-flex rounded border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5">
                <button
                  type="button"
                  data-testid="exotics-mode-individual"
                  aria-pressed={exoticsViewMode === 'individual'}
                  onClick={() => {
                    setExoticsViewMode('individual');
                    setSelectedExoticTypes(null);
                  }}
                  className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                    exoticsViewMode === 'individual' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  Lines
                </button>
                <button
                  type="button"
                  data-testid="exotics-mode-bundled"
                  aria-pressed={exoticsViewMode === 'bundled'}
                  onClick={() => setExoticsViewMode('bundled')}
                  className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                    exoticsViewMode === 'bundled' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  Bundled
                </button>
              </div>
            </div>
          )}

        {/* Touch-Friendly Equity Curve (persists across Overview, Breakdowns & Settled) */}
        <div className="mt-2.5" data-testid="mobile-results-chart-container">
            {effectiveChartMode === 'exotics' && exoticsEquitySeries ? (
              exoticsViewMode === 'bundled' ? (
                <ResultsEquityChart
                  points={exoticsEquitySeries.points}
                  netProfit={exoticsEquitySeries.netProfit}
                  showLegacy={showLegacyOverlay}
                  hasLegacySeries={exoticsEquitySeries.hasLegacySeries}
                  isDark={isDark}
                  height={172}
                  compact
                />
              ) : (
                <ExoticsEquityChart
                  points={exoticsEquitySeries.multiPoints}
                  activeKeys={activeExoticKeys}
                  showLegacy={showLegacyOverlay}
                  isDark={isDark}
                  height={172}
                  compact
                />
              )
            ) : (
              <ResultsEquityChart
                points={equitySeries.points}
                netProfit={summary.netProfit}
                showLegacy={showLegacyOverlay}
                hasLegacySeries={equitySeries.hasLegacySeries}
                isDark={isDark}
                height={172}
                compact
              />
            )}
          </div>

        {/* Horizontal Chart Control Row: Timeframe Pills + inline vs. Legacy Toggle */}
        <div className="no-scrollbar mt-2.5 flex items-center gap-1.5 overflow-x-auto">
          <div className="flex flex-1 items-center gap-1" role="group" aria-label="Timeframe">
            {TIMEFRAME_PILLS.map((tf) => {
              const count = timeframeCounts[tf.key];
              const active = timeframe === tf.key;
              const disabled = tf.key !== 'all' && count === 0;
              return (
                <button
                  key={tf.key}
                  type="button"
                  disabled={disabled}
                  onClick={() => onTimeframeChange(tf.key)}
                  className={`min-h-[40px] flex-1 rounded-md border px-2 text-xs font-semibold transition ${
                    active
                      ? 'border-[#0D3B4C] bg-[var(--brand-petrol-btn)] text-white'
                      : disabled
                      ? 'cursor-not-allowed border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]/40'
                      : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                  }`}
                >
                  {tf.label}
                </button>
              );
            })}
          </div>

          {equitySeries.hasLegacySeries && (
            <button
              type="button"
              data-testid="mobile-results-compare-toggle"
              onClick={onToggleLegacyOverlay}
              aria-pressed={showLegacyOverlay}
              className={`inline-flex min-h-[40px] shrink-0 items-center gap-1 rounded-md border px-2.5 text-[11px] font-semibold transition ${
                showLegacyOverlay
                  ? 'border-[#0D3B4C] bg-[var(--rated-bg)] text-[var(--rated-text)]'
                  : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
              }`}
            >
              <span className="inline-block h-0.5 w-2.5 border-t-2 border-dashed border-current" />
              Previous Model
            </button>
          )}
        </div>
      </section>

      {/* 3-Way Segmented Sub-Tabs: Overview | Breakdowns | Settled */}
      <div
        className="grid grid-cols-3 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-1"
        role="tablist"
        aria-label="Results sections"
      >
        {(
          [
            { key: 'overview', label: 'Overview' },
            { key: 'breakdowns', label: 'Breakdowns' },
            { key: 'settled', label: `Settled (${sortedTickets.length})` },
          ] as { key: MobileSubTab; label: string }[]
        ).map((tab) => {
          const active = subTab === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setSubTab(tab.key)}
              className={`min-h-[42px] rounded-md text-xs font-semibold transition ${
                active
                  ? 'bg-[var(--brand-petrol-btn)] text-white shadow-xs'
                  : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* SUB-TAB 1: OVERVIEW */}
      {subTab === 'overview' && (
        <div className="space-y-3">
          {/* Plain-English Returns Snapshot (zero modelling jargon) */}
          <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                Returns Snapshot
              </h2>
              <span className="text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                $10 Flat
              </span>
            </div>

            <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs tabular-nums">
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-2">
                <div className="text-[10px] text-[var(--ink-muted)]">Strike Rate</div>
                <div className="font-bold text-[var(--ink)]">
                  {summary.strikeRatePct.toFixed(1)}%{' '}
                  <span className="font-normal text-[var(--ink-muted)]">
                    ({summary.wins}/{summary.stakedBets})
                  </span>
                </div>
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-2">
                <div className="text-[10px] text-[var(--ink-muted)]">Avg Win Odds</div>
                <div className="font-bold text-[var(--ink)]">
                  {summary.avgWinOdds !== null ? `$${summary.avgWinOdds.toFixed(2)}` : '—'}
                </div>
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-2">
                <div className="text-[10px] text-[var(--ink-muted)]">Best Day</div>
                <div
                  className={`font-bold ${
                    bestDay && bestDay.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                  }`}
                >
                  {bestDay ? fmtSigned(bestDay.netProfit) : '—'}
                </div>
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-2">
                <div className="text-[10px] text-[var(--ink-muted)]">Biggest Win</div>
                <div className="font-bold text-[var(--pos)]">
                  {summary.biggestWin ? fmtSigned(summary.biggestWin.netProfit) : '—'}
                </div>
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-2">
                <div className="text-[10px] text-[var(--ink-muted)]">Staked / Ret</div>
                <div className="font-semibold text-[var(--ink)]">
                  {fmtWholeOrDec(summary.totalStaked)} / {fmtWholeOrDec(summary.totalReturn)}
                </div>
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-2">
                <div className="text-[10px] text-[var(--ink-muted)]">Longest Run</div>
                <div className="font-bold text-[var(--ink)]">
                  {summary.longestLosingRun} {summary.longestLosingRun === 1 ? 'loss' : 'losses'}
                </div>
              </div>
            </div>

            {onNavigateModel && (
              <div className="mt-2.5 border-t border-[var(--hairline)] pt-2 text-[11px]">
                <button
                  type="button"
                  onClick={onNavigateModel}
                  data-testid="results-to-model-link"
                  className="text-left font-medium text-[var(--ink-muted)]"
                >
                  Want accuracy &amp; version comparisons?{' '}
                  <span className="font-semibold text-[var(--rated-text)]">View Model tab →</span>
                </button>
              </div>
            )}
          </section>

          {/* Recent Form Strip */}
          {equitySeries.recentForm.length > 0 && (
            <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Recent Form
                </span>
                <div className="flex items-center gap-1">
                  {equitySeries.recentForm.slice(-10).map((pill) => (
                    <span
                      key={pill.id}
                      className={`inline-flex h-5 w-5 items-center justify-center rounded text-[10px] font-bold ${
                        pill.outcome === 'W'
                          ? 'border border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                          : pill.outcome === 'L'
                          ? 'border border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                          : 'border border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                      }`}
                    >
                      {pill.outcome}
                    </span>
                  ))}
                </div>
              </div>
            </section>
          )}

          {/* Compact Daily P/L Grid */}
          <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Calendar className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                  Daily P/L
                </h2>
              </div>
              <span className="text-[11px] text-[var(--ink-muted)]">Tap day to filter</span>
            </div>

            {dailyEntries.length === 0 ? (
              <p className="mt-2 text-xs text-[var(--ink-muted)]">No daily results yet.</p>
            ) : (
              <div className="mt-2.5 grid grid-cols-3 gap-2" data-testid="daily-pnl-grid">
                {dailyEntries.slice(0, 9).map((d) => {
                  const selected = sliceFilter.date === d.date;
                  const isPos = d.netProfit > 0;
                  const isNeg = d.netProfit < 0;
                  return (
                    <button
                      key={d.date}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => handleTapSlice('date', d.date)}
                      className={`min-h-[62px] rounded-md border p-2 text-left transition ${
                        selected
                          ? 'border-[var(--brand-coral)] ring-2 ring-[var(--brand-coral)]/35'
                          : `${sliceFilter.date ? 'opacity-60 ' : ''}${
                              isPos
                                ? 'border-[var(--pos-border)] bg-[var(--pos-bg)]/70'
                                : isNeg
                                ? 'border-[var(--neg-border)] bg-[var(--neg-bg)]/70'
                                : 'border-[var(--hairline)] bg-[var(--surface-band)]/70'
                            }`
                      }`}
                    >
                      <div className="flex items-center justify-between text-[10px] font-semibold text-[var(--ink-muted)]">
                        <span>{d.shortDate}</span>
                        <span>{d.weekday}</span>
                      </div>
                      <div
                        className={`mt-1 text-xs font-bold tabular-nums ${
                          isPos
                            ? 'text-[var(--pos)]'
                            : isNeg
                            ? 'text-[var(--neg)]'
                            : 'text-[var(--ink-muted)]'
                        }`}
                      >
                        {fmtSigned(d.netProfit)}
                      </div>
                      <div className="text-[10px] tabular-nums text-[var(--ink-muted)]">
                        {d.wins}W/{d.bets}B
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {/* Quiet Exotics Toggle (archived/legacy scopes only; v2.0 Live shows prominent exotics directly) + Help */}
          <div className="flex items-center justify-between gap-2 px-1">
            {!isV20Scope ? (
              <button
                type="button"
                onClick={onToggleTrackedExotics}
                aria-pressed={showTrackedExotics}
                className={`min-h-[40px] rounded-md border px-3 text-xs font-semibold ${
                  showTrackedExotics
                    ? 'border-[var(--brand-coral)] bg-[var(--value-tint)] text-[var(--brand-coral-text)]'
                    : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                }`}
              >
                Tracked Exotics {showTrackedExotics ? 'On' : 'Off'}
              </button>
            ) : (
              <span />
            )}
            {onOpenRatingsHelp && (
              <button
                type="button"
                onClick={onOpenRatingsHelp}
                className="min-h-[40px] px-2 text-xs font-medium text-[var(--ink-muted)] underline-offset-2 hover:underline"
              >
                How ratings work
              </button>
            )}
          </div>

          {effectiveExoticsVisible && passiveExotics.length > 0 && (
            <section
              data-testid="results-exotics-strip"
              className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-bold uppercase tracking-wide text-[var(--ink)]">
                  {isV20Scope ? 'Prominent Exotics' : 'Tracked Exotics'}
                </span>
                <span data-testid="exotics-strip-hint" className="text-[10.5px] text-[var(--ink-muted)]">
                  {effectiveChartMode === 'exotics' ? 'Tap card to toggle curve' : 'Tap card to chart'}
                </span>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {passiveExotics.map((item) => {
                  const exKey = item.key as ExoticSeriesKey;
                  const isCardSelected =
                    effectiveChartMode === 'exotics' &&
                    exoticsViewMode === 'individual' &&
                    activeExoticKeys.includes(exKey);
                  const swatchColor = EXOTIC_SERIES_COLORS[exKey]
                    ? isDark
                      ? EXOTIC_SERIES_COLORS[exKey].dark
                      : EXOTIC_SERIES_COLORS[exKey].light
                    : undefined;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      data-testid={`exotic-card-${item.key}`}
                      aria-pressed={isCardSelected}
                      onClick={() => handleToggleExoticCard(item.key)}
                      className={`rounded border p-2 text-left text-xs tabular-nums transition ${
                        isCardSelected
                          ? 'border-[#0D3B4C] bg-[var(--surface)] ring-1 ring-inset ring-[#0D3B4C]/25 dark:border-sky-400/60'
                          : 'border-[var(--hairline)] bg-[var(--surface-band)]/70'
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold text-[var(--ink)]">
                        {swatchColor && (
                          <span
                            className="h-2 w-2 shrink-0 rounded-full"
                            style={{
                              backgroundColor: swatchColor,
                              opacity: effectiveChartMode !== 'exotics' || isCardSelected ? 1 : 0.35,
                            }}
                          />
                        )}
                        {item.label}
                      </div>
                      <div
                        className={`mt-0.5 font-bold ${
                          item.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                        }`}
                      >
                        {fmtSigned(item.netProfit)} ({item.wins}/{item.bets})
                      </div>
                    </button>
                  );
                })}
              </div>
            </section>
          )}
        </div>
      )}

      {/* SUB-TAB 2: BREAKDOWNS */}
      {subTab === 'breakdowns' && (
        <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
          <div className="grid grid-cols-4 gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5">
            {DIMENSION_TABS.map((dim) => {
              const active = activeDimension === dim.key;
              return (
                <button
                  key={dim.key}
                  type="button"
                  onClick={() => setActiveDimension(dim.key)}
                  className={`min-h-[40px] rounded text-xs font-semibold transition ${
                    active ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  {dim.label}
                </button>
              );
            })}
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <p className="text-[11px] text-[var(--ink-muted)]">
              Tap one or more rows to combine · Tap again to remove
            </p>
            {activeDimSelectionCount > 0 && (
              <button
                type="button"
                data-testid="breakdown-clear-dim"
                onClick={() => onToggleSlice(activeDimension, '__ALL__')}
                className="rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--brand-coral)]"
              >
                All ({activeDimSelectionCount} selected)
              </button>
            )}
          </div>

          <div className="mt-2.5 space-y-2" data-testid="breakdown-rows">
            {activeDimRows.length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--hairline)] py-6 text-center text-xs text-[var(--ink-muted)]">
                <p>No staked bets match active filters.</p>
                {activeFilterChips.length > 0 && (
                  <button
                    type="button"
                    onClick={onClearAllFilters}
                    className="mt-2 min-h-[38px] rounded-md bg-[var(--brand-petrol-btn)] px-3 text-xs font-semibold text-white"
                  >
                    Clear Filters
                  </button>
                )}
              </div>
            ) : (
              activeDimRows.map((row) => {
                const selected = isSliceSelected(activeDimension, row.key);
                const hasDimSelection = activeDimRows.some((r) => isSliceSelected(activeDimension, r.key));
                const isPos = row.potPct >= 0;
                return (
                  <div
                    key={row.key}
                    role="button"
                    tabIndex={0}
                    aria-pressed={selected}
                    onClick={() => handleTapSlice(activeDimension, row.key)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        handleTapSlice(activeDimension, row.key);
                      }
                    }}
                    className={`relative flex min-h-[48px] w-full cursor-pointer items-center justify-between gap-2 overflow-hidden rounded-md border px-3 py-2 text-left transition ${
                      selected
                        ? 'border-[var(--brand-coral)] bg-[var(--value-tint)]/80 ring-1 ring-[var(--brand-coral)]/45'
                        : hasDimSelection
                        ? 'border-[var(--hairline)] bg-[var(--surface)] opacity-60'
                        : 'border-[var(--hairline)] bg-[var(--surface)]'
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      style={{ width: `${row.barPct}%` }}
                      className={`pointer-events-none absolute inset-y-0 left-0 opacity-[0.09] ${
                        isPos ? 'bg-[#15803D]' : 'bg-[#B91C1C]'
                      }`}
                    />
                    <div className="relative min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate text-xs font-bold text-[var(--ink)]">
                          {row.label}
                        </span>
                        {row.isSmallSample && (
                          <span
                            data-testid="small-sample-pill"
                            title="Fewer than 10 bets in this group — results can swing widely."
                            className="inline-flex shrink-0 items-center rounded border border-[var(--rated-border)]/45 bg-[var(--rated-bg)]/55 px-1.5 py-0.5 text-[10px] font-medium text-[var(--rated-text)]"
                          >
                            Small sample
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                        {row.wins}/{row.bets} wins · {row.strikeRatePct.toFixed(0)}% SR
                      </div>
                    </div>

                    <div className="relative shrink-0 text-right tabular-nums">
                      <div
                        className={`text-xs font-bold ${
                          isPos ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                        }`}
                      >
                        {fmtSigned(row.netProfit)}
                      </div>
                      <div
                        className={`text-[11px] font-semibold ${
                          isPos ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                        }`}
                      >
                        {fmtSignedPot(row.potPct)}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>
      )}

      {/* SUB-TAB 3: SETTLED TICKETS (Sportsbet My Bets style) */}
      {subTab === 'settled' && (
        <div className="space-y-2.5">
          {/* Outcome Filter Pills */}
          <div className="no-scrollbar flex items-center gap-1.5 overflow-x-auto">
            {OUTCOME_PILLS.map((pill) => {
              const active = outcomeFilter === pill.key;
              return (
                <button
                  key={pill.key}
                  type="button"
                  onClick={() => onOutcomeFilterChange(pill.key)}
                  className={`min-h-[40px] shrink-0 rounded-md border px-3 text-xs font-semibold ${
                    active
                      ? 'border-[#0D3B4C] bg-[var(--brand-petrol-btn)] text-white'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                  }`}
                >
                  {pill.label}
                </button>
              );
            })}
          </div>

          {/* Search + Active Chips */}
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--ink-muted)]" />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => onSearchQueryChange(e.target.value)}
                placeholder="Search track or horse…"
                aria-label="Filter settled tickets"
                className="min-h-[40px] w-full rounded-md border border-[var(--hairline)] bg-[var(--surface)] py-1 pr-3 pl-8 text-xs text-[var(--ink)] placeholder:text-[var(--ink-muted)] focus:border-[#0D3B4C] focus:outline-none"
              />
            </div>
            {overrideCount > 0 && (
              <button
                type="button"
                onClick={onResetOverrides}
                className="inline-flex min-h-[40px] shrink-0 items-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 text-xs font-semibold text-[var(--ink-muted)]"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Reset ({overrideCount})
              </button>
            )}
          </div>

          {hasAnyActiveFilter && (
            <div className="flex flex-wrap items-center gap-1.5">
              {activeFilterChips.map((chip) => (
                <button
                  key={`${chip.dim}-${chip.value}`}
                  type="button"
                  onClick={() => onToggleSlice(chip.dim, chip.value)}
                  className="inline-flex min-h-[32px] items-center gap-1 rounded-full border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-2.5 text-[11px] font-semibold text-[var(--brand-coral-text)]"
                >
                  {chip.label}
                  <X className="h-3 w-3" />
                </button>
              ))}
              <button
                type="button"
                onClick={onClearAllFilters}
                className="ml-auto min-h-[32px] px-1 text-xs font-semibold text-[var(--brand-coral-text)]"
              >
                Clear Filters
              </button>
            </div>
          )}

          {/* Ticket Cards List */}
          {sortedTickets.length === 0 ? (
            <div className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-4 py-8 text-center">
              <p className="text-sm font-semibold text-[var(--ink)]">No matching settled tickets</p>
              <p className="mt-1 text-xs text-[var(--ink-muted)]">
                Showing 0 of {totalRaceCountInScope} resulted races.
              </p>
              {hasAnyActiveFilter && (
                <button
                  type="button"
                  onClick={onClearAllFilters}
                  className="mt-3 min-h-[40px] rounded-md bg-[var(--brand-petrol-btn)] px-4 text-xs font-semibold text-white"
                >
                  Clear Filters
                </button>
              )}
            </div>
          ) : (
            <div className="space-y-2" data-testid="mobile-ticket-list">
              {paginatedTickets.map((row) => {
                const isExpanded = expandedId === row.settlementId;
                const priceMeta = buildMobilePriceMeta(row);
                const visibleChips = (row.prominentExoticChips ?? []).filter((c) => !c.isVoid);
                return (
                  <div
                    key={row.settlementId}
                    className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
                  >
                    <button
                      type="button"
                      onClick={() => setExpandedId(isExpanded ? null : row.settlementId)}
                      className="flex min-h-[76px] w-full items-start justify-between gap-2.5 p-3 text-left"
                    >
                      <div className="flex min-w-0 items-start gap-2.5">
                        {row.runnerNumber !== null && (
                          <JockeySilk
                            runnerName={row.runnerName}
                            runnerNumber={row.runnerNumber}
                            silkUrl={row.silkUrl}
                            neutralFallback
                            size={30}
                          />
                        )}
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="truncate text-xs font-bold text-[var(--ink)]">
                              {row.runnerNumber !== null ? `#${row.runnerNumber} ` : ''}
                              {normalizeApostropheCasing(row.runnerName)}
                            </span>
                            <span
                              data-testid={row.outcome === 'W' && row.isDeadHeat ? 'settled-dh-win-pill' : undefined}
                              className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${
                                row.outcome === 'W'
                                  ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                                  : row.outcome === 'L'
                                  ? 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                                  : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                              }`}
                            >
                              {row.outcome === 'W'
                                ? row.isDeadHeat
                                  ? 'DH WIN'
                                  : 'WON'
                                : row.outcome === 'L'
                                ? `LOST · ${row.finishLabel}`
                                : row.outcome === 'VOID'
                                ? 'VOID'
                                : 'SKIPPED'}
                            </span>
                            {visibleChips.map((chip) => (
                              <span
                                key={chip.key}
                                data-testid={`settled-exotic-chip-${chip.key}`}
                                data-exotic-status={chip.skipped ? 'skipped' : chip.won ? 'won' : 'lost'}
                                className={`rounded border px-1 py-0.5 text-[9.5px] font-bold ${
                                  chip.skipped || chip.isVoid
                                    ? 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                                    : chip.won
                                    ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : 'border-[var(--neg-border)]/60 bg-[var(--neg-bg)]/60 text-[var(--neg)]'
                                }`}
                              >
                                {chip.shortTag}
                              </span>
                            ))}
                          </div>
                          <div className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                            {row.meetingName} R{row.raceNumber} · {row.date} · {row.state}
                          </div>
                          <div className="mt-1 text-[11px] tabular-nums text-[var(--ink-muted)]">
                            {priceMeta}
                            {row.skipLabel ? `${priceMeta ? ' · ' : ''}${row.skipLabel}` : ''}
                          </div>
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-col items-end tabular-nums">
                        <span
                          className={`text-sm font-bold ${
                            row.outcome === 'SKIPPED' || row.outcome === 'VOID'
                              ? 'text-[var(--ink-muted)]'
                              : row.netProfit >= 0
                              ? 'text-[var(--pos)]'
                              : 'text-[var(--neg)]'
                          }`}
                        >
                          {row.outcome === 'SKIPPED' || row.outcome === 'VOID'
                            ? '—'
                            : fmtSigned(row.netProfit)}
                        </span>
                        <span className="mt-0.5 inline-flex items-center gap-0.5 text-[10px] text-[var(--ink-muted)]">
                          {row.settledOdds ? `@ $${row.settledOdds.toFixed(2)}` : ''}
                          {isExpanded ? (
                            <ChevronUp className="h-3 w-3" />
                          ) : (
                            <ChevronDown className="h-3 w-3" />
                          )}
                        </span>
                      </div>
                    </button>

                    {isExpanded && (
                      <div className="border-t border-[var(--hairline)] bg-[var(--surface-band)]/65 px-3 py-2.5 text-xs">
                        <div className="text-[11px] text-[var(--ink-muted)]">
                          {row.trackCondition} · {row.distanceBand} · Stake {fmtWholeOrDec(row.stake)} · Ret{' '}
                          {fmtWholeOrDec(row.effectiveReturn)}
                        </div>
                        {row.settlement.top4_order?.length ? (
                          <div className="mt-1 text-[11px] tabular-nums text-[var(--ink-muted)]">
                            Result: {row.settlement.top4_order.map((n) => `#${n}`).join(' - ')}
                          </div>
                        ) : null}
                        {visibleChips.length > 0 && (
                          <div
                            data-testid="expanded-settled-exotics"
                            className="mt-1.5 space-y-1 tabular-nums"
                          >
                            {visibleChips.map((chip) => (
                              <div
                                key={chip.key}
                                className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1 text-[10.5px]"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <span className="font-bold text-[var(--ink)]">{chip.label}</span>
                                  <span
                                    className={
                                      chip.skipped || chip.isVoid
                                        ? 'text-[var(--ink-muted)]'
                                        : chip.won
                                        ? 'font-bold text-[var(--pos)]'
                                        : 'font-semibold text-[var(--neg)]'
                                    }
                                  >
                                    {chip.skipped
                                      ? 'Skipped'
                                      : chip.won
                                      ? `WON ${fmtSigned(chip.profit)}`
                                      : `LOST ${fmtSigned(chip.profit)}`}
                                  </span>
                                </div>
                                {!chip.skipped && chip.display && (
                                  <div className="font-mono text-[10px] font-semibold text-[var(--rated-text)]">
                                    {chip.display}
                                  </div>
                                )}
                                {!chip.skipped && (
                                  <div className="text-[10px] text-[var(--ink-muted)]">
                                    Stake {fmtWholeOrDec(chip.stake)}
                                    {chip.combinations ? ` · ${chip.combinations} combos` : ''}
                                    {chip.flexiPct ? ` · ${chip.flexiPct.toFixed(1)}%` : ''}
                                    {` · Ret ${fmtWholeOrDec(chip.returnAmt)}`}
                                  </div>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                        {row.outcome !== 'SKIPPED' && row.outcome !== 'VOID' && (
                          <div className="mt-2 flex items-center justify-between gap-2">
                            <label
                              htmlFor={`override-mobile-${row.overrideKey}`}
                              className="text-[11px] font-medium text-[var(--ink-muted)]"
                            >
                              Dividend override ($)
                            </label>
                            <input
                              id={`override-mobile-${row.overrideKey}`}
                              type="number"
                              step="0.05"
                              min="1.01"
                              placeholder={row.settledOdds ? row.settledOdds.toFixed(2) : '2.50'}
                              value={row.overrideValue ?? ''}
                              onChange={(e) => onUpdateOverride(row.overrideKey, e.target.value)}
                              className="min-h-[40px] w-24 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2 text-xs tabular-nums text-[var(--ink)]"
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}

              {/* Mobile Settled Pagination Footer */}
              <div
                data-testid="settled-pagination"
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs"
              >
                <div className="flex items-center gap-2">
                  <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                    {pageStartIdx + 1}–{pageEndIdx} of {sortedTickets.length}
                  </span>
                  <select
                    data-testid="settled-page-size-select"
                    aria-label="Settled rows per page"
                    value={pageSize}
                    onChange={(e) => setPageSize(Number(e.target.value) as SettledPageSize)}
                    className="min-h-[34px] rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 text-xs font-semibold tabular-nums text-[var(--ink)]"
                  >
                    {SETTLED_PAGE_SIZES.map((sz) => (
                      <option key={sz} value={sz}>
                        {sz} / page
                      </option>
                    ))}
                  </select>
                </div>
                {totalPages > 1 && (
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={safePage <= 1}
                      onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                      className="inline-flex min-h-[36px] items-center gap-0.5 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 text-xs font-semibold text-[var(--ink)] disabled:opacity-40"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Prev
                    </button>
                    <span className="text-[11px] font-semibold tabular-nums text-[var(--ink-muted)]">
                      {safePage}/{totalPages}
                    </span>
                    <button
                      type="button"
                      disabled={safePage >= totalPages}
                      onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                      className="inline-flex min-h-[36px] items-center gap-0.5 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 text-xs font-semibold text-[var(--ink)] disabled:opacity-40"
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
