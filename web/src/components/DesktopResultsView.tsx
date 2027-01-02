import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Calendar,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  RotateCcw,
  Search,
  X,
} from 'lucide-react';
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
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { JockeySilk } from './JockeySilk';
import { EXOTIC_SERIES_COLORS, ExoticsEquityChart, ResultsEquityChart } from './ResultsEquityChart';

export interface ActiveSliceFilter {
  state: string[];
  oddsBand: string[];
  conditionBand: string[];
  distanceBand: string[];
  date: string | null;
}

export interface PassiveExoticSummaryItem {
  key: string;
  label: string;
  bets: number;
  wins: number;
  staked: number;
  netProfit: number;
  potPct: number;
}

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
}

type SortCol = 'date' | 'track' | 'selection' | 'odds' | 'net';
type SortDir = 'asc' | 'desc';

const SETTLED_PAGE_SIZES = [25, 50, 100] as const;
type SettledPageSize = (typeof SETTLED_PAGE_SIZES)[number];

function buildSettledPriceMeta(row: SettledTicketRow): string {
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

function getVisiblePageNumbers(current: number, total: number): (number | 'ellipsis')[] {
  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const pages: (number | 'ellipsis')[] = [1];
  const left = Math.max(2, current - 1);
  const right = Math.min(total - 1, current + 1);
  if (left > 2) pages.push('ellipsis');
  for (let p = left; p <= right; p += 1) pages.push(p);
  if (right < total - 1) pages.push('ellipsis');
  pages.push(total);
  return pages;
}

const TIMEFRAME_PILLS: { key: ResultsTimeframe; label: string }[] = [
  { key: 'today', label: 'Today' },
  { key: '7d', label: '7D' },
  { key: '30d', label: '30D' },
  { key: 'all', label: 'All' },
];

const DIMENSION_TABS: { key: BreakdownDimension; label: string }[] = [
  { key: 'state', label: 'State' },
  { key: 'odds', label: 'Odds Band' },
  { key: 'condition', label: 'Condition' },
  { key: 'distance', label: 'Distance' },
];

const OUTCOME_PILLS: { key: ResultOutcomeFilter; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'won', label: 'Won' },
  { key: 'lost', label: 'Lost' },
  { key: 'skipped', label: 'Skipped' },
];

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

function formatReconciledLine(s: ReconciledReturnsSummary): string {
  const raceWord = s.resultedRaces === 1 ? 'resulted race' : 'resulted races';
  const betWord = s.stakedBets === 1 ? 'staked bet' : 'staked bets';
  const extras: string[] = [];
  if (s.skippedCount > 0) extras.push(`${s.skippedCount} skipped`);
  if (s.voidCount > 0) extras.push(`${s.voidCount} void`);
  return `${s.resultedRaces} ${raceWord} · ${s.stakedBets} ${betWord}${
    extras.length > 0 ? ` (${extras.join(', ')})` : ''
  }`;
}

export function DesktopResultsView({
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
}: Props) {
  const [activeDimension, setActiveDimension] = useState<BreakdownDimension>('state');
  const [showAllDays, setShowAllDays] = useState<boolean>(false);
  const [sortCol, setSortCol] = useState<SortCol>('date');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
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

  const activeFilterChips = useMemo(() => {
    const chips: { dim: BreakdownDimension | 'date'; label: string; value: string }[] = [];
    sliceFilter.state.forEach((v) => chips.push({ dim: 'state', label: `State: ${v}`, value: v }));
    sliceFilter.oddsBand.forEach((v) => chips.push({ dim: 'odds', label: `Odds: ${v}`, value: v }));
    sliceFilter.conditionBand.forEach((v) => chips.push({ dim: 'condition', label: `Track: ${v}`, value: v }));
    sliceFilter.distanceBand.forEach((v) => chips.push({ dim: 'distance', label: `Dist: ${v}`, value: v }));
    if (sliceFilter.date) chips.push({ dim: 'date', label: `Date: ${sliceFilter.date}`, value: sliceFilter.date });
    return chips;
  }, [sliceFilter]);

  const hasAnyActiveFilter =
    activeFilterChips.length > 0 || outcomeFilter !== 'all' || searchQuery.trim().length > 0;

  const activeDimRows = breakdowns[activeDimension];
  const visibleDaily = showAllDays ? dailyEntries : dailyEntries.slice(0, 9);
  const overrideCount = Object.keys(overrides).length;
  const bestDay = useMemo(() => {
    if (dailyEntries.length === 0) return null;
    return dailyEntries.reduce((best, cur) => (cur.netProfit > best.netProfit ? cur : best), dailyEntries[0]);
  }, [dailyEntries]);

  const toggleSort = (col: SortCol) => {
    if (sortCol === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortCol(col);
      setSortDir(col === 'track' || col === 'selection' ? 'asc' : 'desc');
    }
  };

  const sortedTickets = useMemo(() => {
    const list = [...ticketRows];
    list.sort((a, b) => {
      let cmp = 0;
      if (sortCol === 'date') {
        cmp = a.date.localeCompare(b.date) || a.meetingName.localeCompare(b.meetingName) || a.raceNumber - b.raceNumber;
      } else if (sortCol === 'track') {
        cmp = a.meetingName.localeCompare(b.meetingName) || a.raceNumber - b.raceNumber;
      } else if (sortCol === 'selection') {
        cmp = a.runnerName.localeCompare(b.runnerName);
      } else if (sortCol === 'odds') {
        cmp = (a.settledOdds ?? a.livePrice ?? 0) - (b.settledOdds ?? b.livePrice ?? 0);
      } else {
        cmp = a.netProfit - b.netProfit;
      }
      return sortDir === 'asc' ? cmp : -cmp;
    });
    return list;
  }, [ticketRows, sortCol, sortDir]);

  // Reset pagination to page 1 whenever any filter, search, scope, sort, or page size changes
  useEffect(() => {
    setCurrentPage(1);
  }, [historyScope, coreOnly, timeframe, outcomeFilter, searchQuery, sliceFilter, pageSize, sortCol, sortDir, sortedTickets.length]);

  const totalPages = Math.max(1, Math.ceil(sortedTickets.length / pageSize));
  const safePage = Math.min(currentPage, totalPages);
  const pageStartIdx = (safePage - 1) * pageSize;
  const pageEndIdx = Math.min(sortedTickets.length, pageStartIdx + pageSize);
  const paginatedTickets = useMemo(
    () => sortedTickets.slice(pageStartIdx, pageEndIdx),
    [sortedTickets, pageStartIdx, pageEndIdx]
  );
  const pageNumbers = useMemo(
    () => getVisiblePageNumbers(safePage, totalPages),
    [safePage, totalPages]
  );

  const renderSortIcon = (col: SortCol) => {
    if (sortCol !== col) return <ArrowUpDown className="h-3 w-3 opacity-45" />;
    return sortDir === 'asc' ? (
      <ArrowUp className="h-3 w-3 text-[var(--brand-coral)]" />
    ) : (
      <ArrowDown className="h-3 w-3 text-[var(--brand-coral)]" />
    );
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

  return (
    <div className="space-y-3.5" data-testid="desktop-results-view">
      {/* Top Control Strip */}
      <div className="card-lift flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          {/* Track Scope Segmented Control */}
          <div
            className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
            role="group"
            aria-label="Track scope"
          >
            <button
              type="button"
              onClick={() => onToggleCoreOnly(true)}
              className={`min-h-[40px] rounded px-3 text-xs font-semibold transition xl:min-h-[32px] ${
                coreOnly
                  ? 'bg-[var(--brand-petrol-btn)] text-white shadow-xs'
                  : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              Main Tracks
            </button>
            <button
              type="button"
              onClick={() => onToggleCoreOnly(false)}
              className={`min-h-[40px] rounded px-3 text-xs font-semibold transition xl:min-h-[32px] ${
                !coreOnly
                  ? 'bg-[var(--brand-petrol-btn)] text-white shadow-xs'
                  : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              All Tracks
            </button>
          </div>

          {/* Shared History Scope Select */}
          <HistoryScopeSelect
            value={historyScope}
            onChange={onHistoryScopeChange}
            showLabel
          />
          {historyScope === 'v1.2_archived' && (
            <span
              data-testid="archived-scope-pill"
              className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]"
            >
              Archived
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!isV20Scope && (
            <button
              type="button"
              onClick={onToggleTrackedExotics}
              aria-pressed={showTrackedExotics}
              className={`min-h-[40px] rounded-md border px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                showTrackedExotics
                  ? 'border-[var(--brand-coral)] bg-[var(--value-tint)] text-[var(--brand-coral-text)]'
                  : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              Tracked Exotics {showTrackedExotics ? 'On' : 'Off'}
            </button>
          )}

          {onOpenRatingsHelp && (
            <button
              type="button"
              onClick={onOpenRatingsHelp}
              className="min-h-[40px] rounded-md px-2 text-xs font-medium text-[var(--ink-muted)] underline-offset-2 hover:text-[var(--ink)] hover:underline xl:min-h-[32px]"
            >
              How ratings work
            </button>
          )}
        </div>
      </div>

      {/* Active Dashboard Cross-Filter Strip (shown prominently above Hero when any slice is active) */}
      {activeFilterChips.length > 0 && (
        <div
          data-testid="active-crossfilter-bar"
          className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--brand-coral)]/40 bg-[var(--value-tint)]/75 px-3.5 py-2"
        >
          <span className="text-[11px] font-semibold uppercase tracking-wide text-[var(--brand-coral-text)]">
            Dashboard Filtered:
          </span>
          {activeFilterChips.map((chip) => (
            <button
              key={`hero-${chip.dim}-${chip.value}`}
              type="button"
              onClick={() => onToggleSlice(chip.dim, chip.value)}
              className="inline-flex min-h-[30px] items-center gap-1 rounded-full border border-[var(--brand-coral)]/50 bg-[var(--surface)] px-2.5 text-xs font-semibold text-[var(--brand-coral-text)] transition hover:bg-[var(--value-tint)]"
            >
              {chip.label}
              <X className="h-3.5 w-3.5" />
            </button>
          ))}
          <button
            type="button"
            onClick={onClearAllFilters}
            className="ml-auto min-h-[30px] rounded-md px-2 text-xs font-semibold text-[var(--brand-coral-text)] hover:underline"
          >
            Clear
          </button>
        </div>
      )}

      {/* Hero Row: Equity Curve + Returns & Model Health Rail */}
      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-[minmax(0,1fr)_336px] xl:grid-cols-[minmax(0,1fr)_368px]">
        {/* Hero Equity Chart Card */}
        <section className="card-lift min-w-0 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              {effectiveChartMode === 'exotics' && exoticsEquitySeries && activeExoticsSummary ? (
                <>
                  <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                    <span data-testid="exotics-hero-label">
                      {activeExoticsSummary.title} · {activeExoticsSummary.stakeVerb}{' '}
                      {fmtWholeOrDec(activeExoticsSummary.staked)}
                    </span>
                    {showSingleModelOnlyTag && !activeExoticsSummary.hasLegacy && (
                      <span
                        data-testid="exotics-single-model-tag"
                        className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold normal-case text-[var(--ink-muted)]"
                      >
                        {singleModelOnlyLabel}
                      </span>
                    )}
                  </div>
                  <div className="mt-1 flex flex-wrap items-baseline gap-2.5">
                    <span
                      data-testid="hero-net-pnl"
                      className={`font-display text-3xl font-bold tracking-tight tabular-nums ${
                        activeExoticsSummary.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }`}
                    >
                      {fmtSigned(activeExoticsSummary.netProfit)}
                    </span>
                    <span
                      data-testid="hero-pot"
                      className={`rounded-md border px-2 py-0.5 text-xs font-bold tabular-nums ${
                        activeExoticsSummary.potPct >= 0
                          ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                          : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                      }`}
                    >
                      {fmtSignedPot(activeExoticsSummary.potPct)} POT
                    </span>
                  </div>
                  <p
                    data-testid="reconciled-count"
                    className="mt-1 text-xs text-[var(--ink-muted)] tabular-nums"
                  >
                    {activeExoticsSummary.bets} exotic tickets · {activeExoticsSummary.wins} wins ·
                    Staked {fmtWholeOrDec(activeExoticsSummary.staked)} · Ret{' '}
                    {fmtWholeOrDec(activeExoticsSummary.returned)}
                  </p>
                </>
              ) : (
                <>
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                    Top Picks Performance · $10 Flat Stake
                  </div>
                  <div className="mt-1 flex flex-wrap items-baseline gap-2.5">
                    <span
                      data-testid="hero-net-pnl"
                      className={`font-display text-3xl font-bold tracking-tight tabular-nums ${
                        summary.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }`}
                    >
                      {fmtSigned(summary.netProfit)}
                    </span>
                    <span
                      data-testid="hero-pot"
                      className={`rounded-md border px-2 py-0.5 text-xs font-bold tabular-nums ${
                        summary.potPct >= 0
                          ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                          : 'border-[var(--neg-border)] bg-[var(--neg-bg)] text-[var(--neg)]'
                      }`}
                    >
                      {fmtSignedPot(summary.potPct)} POT
                    </span>
                  </div>
                  <p
                    data-testid="reconciled-count"
                    className="mt-1 text-xs text-[var(--ink-muted)] tabular-nums"
                  >
                    {formatReconciledLine(summary)}
                  </p>
                </>
              )}
            </div>

            {/* Chart Mode Switcher (when Exotics visible & populated) + Timeframe Pills + Legacy Overlay Toggle */}
            <div className="flex flex-wrap items-center gap-2">
              {effectiveExoticsVisible && exoticsEquitySeries && availableExoticKeys.length > 0 && (
                <div
                  className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
                  role="group"
                  aria-label="Chart mode"
                  data-testid="chart-mode-switcher"
                >
                  <button
                    type="button"
                    onClick={() => setChartMode('top_picks')}
                    className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                      effectiveChartMode === 'top_picks'
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    Top Picks
                  </button>
                  <button
                    type="button"
                    onClick={() => setChartMode('exotics')}
                    className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                      effectiveChartMode === 'exotics'
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    Exotics
                  </button>
                </div>
              )}

              <div
                className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
                role="group"
                aria-label="Timeframe"
              >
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
                      className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                        active
                          ? 'bg-[var(--brand-petrol-btn)] text-white'
                          : disabled
                          ? 'cursor-not-allowed text-[var(--ink-muted)]/40'
                          : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                      }`}
                    >
                      {tf.label}
                    </button>
                  );
                })}
              </div>

              {(effectiveChartMode === 'exotics'
                ? Boolean(activeExoticsSummary?.hasLegacy)
                : equitySeries.hasLegacySeries) && (
                <button
                  type="button"
                  onClick={onToggleLegacyOverlay}
                  aria-pressed={showLegacyOverlay}
                  className={`inline-flex min-h-[40px] items-center gap-1.5 rounded-md border px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                    showLegacyOverlay
                      ? 'border-[#0D3B4C] bg-[var(--rated-bg)] text-[var(--rated-text)]'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  <span className="inline-block h-0.5 w-3 border-t-2 border-dashed border-current" />
                  Previous Model
                </button>
              )}
            </div>
          </div>

          {/* Individual vs. Bundled Sub-Controls + Color Legend (strictly in Exotics chart mode) */}
          {effectiveChartMode === 'exotics' && exoticsEquitySeries && availableExoticKeys.length > 0 && (
            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex flex-wrap items-center gap-1.5">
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
                        className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 font-semibold transition ${
                          active
                            ? 'bg-[var(--surface-band)] text-[var(--ink)] ring-1 ring-inset ring-[var(--hairline)]'
                            : 'text-[var(--ink-muted)]/60 hover:text-[var(--ink)]'
                        }`}
                      >
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: color, opacity: active ? 1 : 0.35 }}
                        />
                        {exoticsEquitySeries.byType[k].label}
                      </button>
                    );
                  })}
                {exoticsViewMode === 'bundled' && (
                  <span className="text-[var(--ink-muted)]">
                    Combined cumulative P/L across all tracked exotic types
                  </span>
                )}
              </div>

              <div
                className="inline-flex rounded border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
                role="group"
                aria-label="Exotics curve display mode"
              >
                <button
                  type="button"
                  data-testid="exotics-mode-individual"
                  aria-pressed={exoticsViewMode === 'individual'}
                  onClick={() => {
                    setExoticsViewMode('individual');
                    setSelectedExoticTypes(null);
                  }}
                  className={`rounded px-2 py-0.5 text-[10.5px] font-semibold transition ${
                    exoticsViewMode === 'individual'
                      ? 'bg-[var(--brand-petrol-btn)] text-white'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  All Lines
                </button>
                <button
                  type="button"
                  data-testid="exotics-mode-bundled"
                  aria-pressed={exoticsViewMode === 'bundled'}
                  onClick={() => setExoticsViewMode('bundled')}
                  className={`rounded px-2 py-0.5 text-[10.5px] font-semibold transition ${
                    exoticsViewMode === 'bundled'
                      ? 'bg-[var(--brand-petrol-btn)] text-white'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  Bundled
                </button>
              </div>
            </div>
          )}

          <div className="mt-3">
            {effectiveChartMode === 'exotics' && exoticsEquitySeries ? (
              exoticsViewMode === 'bundled' ? (
                <ResultsEquityChart
                  points={exoticsEquitySeries.points}
                  netProfit={exoticsEquitySeries.netProfit}
                  showLegacy={showLegacyOverlay}
                  hasLegacySeries={exoticsEquitySeries.hasLegacySeries}
                  isDark={isDark}
                  height={232}
                />
              ) : (
                <ExoticsEquityChart
                  points={exoticsEquitySeries.multiPoints}
                  activeKeys={activeExoticKeys}
                  showLegacy={showLegacyOverlay}
                  isDark={isDark}
                  height={232}
                />
              )
            ) : (
              <ResultsEquityChart
                points={equitySeries.points}
                netProfit={summary.netProfit}
                showLegacy={showLegacyOverlay}
                hasLegacySeries={equitySeries.hasLegacySeries}
                isDark={isDark}
                height={232}
              />
            )}
          </div>

          {/* Recent Form Strip + Legacy Paired Delta */}
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--hairline)] pt-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                Recent
              </span>
              {equitySeries.recentForm.length === 0 ? (
                <span className="text-xs text-[var(--ink-muted)]">—</span>
              ) : (
                equitySeries.recentForm.map((pill) => (
                  <span
                    key={pill.id}
                    title={pill.label}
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
                ))
              )}
            </div>

            {effectiveChartMode === 'top_picks' && showLegacyOverlay && equitySeries.hasLegacySeries && (
              <div className="text-[11px] text-[var(--ink-muted)] tabular-nums">
                Previous Model ({equitySeries.legacyPairedCount} paired):{' '}
                <span className="font-semibold text-[var(--ink)]">
                  {fmtSigned(equitySeries.legacyNetProfit)} ({fmtSignedPot(equitySeries.legacyPotPct)})
                </span>
              </div>
            )}
          </div>
        </section>

        {/* Right Panel: Plain-English Returns Summary (Zero modelling jargon — Model accuracy lives in Model tab) */}
        <section className="card-lift flex flex-col justify-between rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
          <div>
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                Returns Snapshot
              </h2>
              <span className="rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                $10 Flat
              </span>
            </div>

            <div className="mt-3 grid grid-cols-2 gap-2.5 tabular-nums">
              <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Strike Rate
                </div>
                <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                  {summary.strikeRatePct.toFixed(1)}%
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  {summary.wins}W – {summary.losses}L
                </div>
              </div>

              <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Staked / Ret
                </div>
                <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                  {fmtWholeOrDec(summary.totalStaked)}
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  Ret {fmtWholeOrDec(summary.totalReturn)}
                </div>
              </div>

              <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Avg Win Odds
                </div>
                <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                  {summary.avgWinOdds !== null ? `$${summary.avgWinOdds.toFixed(2)}` : '—'}
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  {summary.wins} {summary.wins === 1 ? 'winner' : 'winners'}
                </div>
              </div>

              <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Best Day
                </div>
                <div
                  className={`mt-0.5 text-base font-bold ${
                    bestDay && bestDay.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                  }`}
                >
                  {bestDay ? fmtSigned(bestDay.netProfit) : '—'}
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  {bestDay ? bestDay.shortDate : 'No days yet'}
                </div>
              </div>

              <div
                title={summary.biggestWin?.label}
                className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5"
              >
                <div className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Biggest Win
                </div>
                <div className="mt-0.5 text-base font-bold text-[var(--pos)]">
                  {summary.biggestWin ? fmtSigned(summary.biggestWin.netProfit) : '—'}
                </div>
                <div className="truncate text-[11px] text-[var(--ink-muted)]">
                  {summary.biggestWin ? `@ $${summary.biggestWin.odds.toFixed(2)}` : 'No winners yet'}
                </div>
              </div>

              <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                  Longest Run
                </div>
                <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                  {summary.longestLosingRun} {summary.longestLosingRun === 1 ? 'loss' : 'losses'}
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">Max losing streak</div>
              </div>
            </div>
          </div>

          {onNavigateModel && (
            <div className="mt-3 border-t border-[var(--hairline)] pt-2.5 text-xs">
              <button
                type="button"
                onClick={onNavigateModel}
                data-testid="results-to-model-link"
                className="font-medium text-[var(--ink-muted)] transition hover:text-[var(--rated-text)] hover:underline"
              >
                Want accuracy &amp; version comparisons?{' '}
                <span className="font-semibold text-[var(--rated-text)]">View Model tab →</span>
              </button>
            </div>
          )}
        </section>
      </div>

      {/* Prominent / Tracked Exotics Strip (direct by default on v2.0 Live; toggleable on archived scopes) */}
      {effectiveExoticsVisible && passiveExotics.length > 0 && (
        <section
          data-testid="results-exotics-strip"
          className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-4 py-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                {isV20Scope
                  ? 'Prominent Exotics (Separate From Top Picks)'
                  : 'Tracked Exotics (Separate From Top Picks)'}
              </span>
              {showSingleModelOnlyTag && exoticsEquitySeries && !exoticsEquitySeries.hasLegacySeries && (
                <span
                  data-testid="exotics-strip-single-model-tag"
                  className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                >
                  {singleModelOnlyLabel}
                </span>
              )}
            </div>
            <span data-testid="exotics-strip-hint" className="text-[11px] text-[var(--ink-muted)]">
              {effectiveChartMode === 'exotics'
                ? 'Click any exotic card below to toggle its curve'
                : 'Switch the chart above to Exotics (or click a card) to inspect cumulative P/L'}
            </span>
          </div>
          <div className="mt-2.5 grid grid-cols-2 gap-2 md:grid-cols-4 lg:grid-cols-5">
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
                  className={`rounded-md border px-3 py-2 text-left text-xs tabular-nums transition ${
                    isCardSelected
                      ? 'border-[#0D3B4C] bg-[var(--surface)] ring-1 ring-inset ring-[#0D3B4C]/25 dark:border-sky-400/60'
                      : 'border-[var(--hairline)] bg-[var(--surface-band)]/70 hover:border-[var(--ink-muted)]/50'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--ink)]">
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
                    </span>
                    <span className="text-[10.5px] text-[var(--ink-muted)]">
                      {fmtWholeOrDec(item.staked)} staked
                    </span>
                  </div>
                  <div className="mt-0.5 flex items-baseline justify-between gap-2">
                    <span className="text-[11px] text-[var(--ink-muted)]">
                      {item.wins}/{item.bets}
                    </span>
                    <span
                      className={`font-bold ${
                        item.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }`}
                    >
                      {fmtSigned(item.netProfit)} ({fmtSignedPot(item.potPct)})
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {/* Middle Analytics Row: Performance Breakdowns + Daily P/L Calendar */}
      <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 lg:grid-cols-12">
        {/* Multi-Dimension Performance Breakdowns */}
        <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="flex items-center gap-2">
                <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                  Performance Breakdown
                </h2>
                {activeDimSelectionCount > 0 && (
                  <button
                    type="button"
                    data-testid="breakdown-clear-dim"
                    onClick={() => onToggleSlice(activeDimension, '__ALL__')}
                    className="rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--brand-coral)] transition hover:bg-[var(--brand-coral)] hover:text-white"
                  >
                    All ({activeDimSelectionCount} selected)
                  </button>
                )}
              </div>
              <p className="text-[11px] text-[var(--ink-muted)]">
                Select one or more rows to combine · Click again to remove · Bars = POT %
              </p>
            </div>
            <div
              className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
              role="tablist"
              aria-label="Breakdown dimension"
            >
              {DIMENSION_TABS.map((dim) => {
                const active = activeDimension === dim.key;
                return (
                  <button
                    key={dim.key}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setActiveDimension(dim.key)}
                    className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                      active
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {dim.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="mt-3 space-y-1.5" data-testid="breakdown-rows">
            {activeDimRows.length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--hairline)] py-6 text-center text-xs text-[var(--ink-muted)]">
                <p>No staked bets match the active filters.</p>
                {activeFilterChips.length > 0 && (
                  <button
                    type="button"
                    onClick={onClearAllFilters}
                    className="mt-2 min-h-[34px] rounded-md bg-[var(--brand-petrol-btn)] px-3 text-xs font-semibold text-white"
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
                    onClick={() => onToggleSlice(activeDimension, row.key)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onToggleSlice(activeDimension, row.key);
                      }
                    }}
                    className={`group relative flex min-h-[44px] w-full cursor-pointer items-center justify-between gap-3 overflow-hidden rounded-md border px-3 py-2 text-left transition xl:min-h-[38px] ${
                      selected
                        ? 'border-[var(--brand-coral)] bg-[var(--value-tint)]/80 ring-1 ring-[var(--brand-coral)]/45'
                        : hasDimSelection
                        ? 'border-[var(--hairline)] bg-[var(--surface)] opacity-60 hover:bg-[var(--surface-band)]/75 hover:opacity-100'
                        : 'border-[var(--hairline)] bg-[var(--surface)] hover:bg-[var(--surface-band)]/75'
                    }`}
                  >
                    {/* Subtle proportional bar fill */}
                    <span
                      aria-hidden="true"
                      style={{ width: `${row.barPct}%` }}
                      className={`pointer-events-none absolute inset-y-0 left-0 opacity-[0.09] transition-all ${
                        isPos ? 'bg-[#15803D]' : 'bg-[#B91C1C]'
                      }`}
                    />
                    <div className="relative flex min-w-0 items-center gap-2">
                      <span className="truncate text-xs font-bold text-[var(--ink)]">
                        {row.label}
                      </span>
                      <span className="shrink-0 text-[11px] tabular-nums text-[var(--ink-muted)]">
                        {row.wins}/{row.bets} ({row.strikeRatePct.toFixed(0)}%)
                      </span>
                      {row.isSmallSample && (
                        <span
                          data-testid="small-sample-pill"
                          title="Fewer than 10 bets in this group — results can swing widely."
                          className="inline-flex shrink-0 items-center gap-0.5 rounded border border-[var(--rated-border)]/45 bg-[var(--rated-bg)]/55 px-1.5 py-0.5 text-[10px] font-medium text-[var(--rated-text)]"
                        >
                          <span>Small sample</span>
                          <InfoPopover
                            label="About small sample"
                            iconClassName="h-2.5 w-2.5"
                            content="Fewer than 10 bets in this group — results can swing widely."
                          />
                        </span>
                      )}
                    </div>

                    <div className="relative flex shrink-0 items-baseline gap-2.5 tabular-nums">
                      <span
                        className={`text-xs font-bold ${
                          isPos ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                        }`}
                      >
                        {fmtSigned(row.netProfit)}
                      </span>
                      <span
                        className={`w-14 text-right text-xs font-semibold ${
                          isPos ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                        }`}
                      >
                        {fmtSignedPot(row.potPct)}
                      </span>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>

        {/* Daily P/L Calendar Strip/Grid */}
        <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4 lg:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Calendar className="h-4 w-4 text-[var(--ink-muted)]" />
              <div>
                <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                  Daily P/L
                </h2>
                <p className="text-[11px] text-[var(--ink-muted)]">
                  Click a race day to filter dashboard
                </p>
              </div>
            </div>
            {sliceFilter.date && (
              <button
                type="button"
                onClick={() => onToggleSlice('date', sliceFilter.date!)}
                className="min-h-[34px] rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-2 text-[11px] font-semibold text-[var(--ink)] hover:border-[var(--brand-coral)]"
              >
                All days
              </button>
            )}
          </div>

          {dailyEntries.length === 0 ? (
            <div className="mt-3 rounded-md border border-dashed border-[var(--hairline)] py-6 text-center text-xs text-[var(--ink-muted)]">
              No daily totals in this range.
            </div>
          ) : (
            <>
              <div
                className="mt-3 grid grid-cols-3 gap-2"
                data-testid="daily-pnl-grid"
              >
                {visibleDaily.map((d) => {
                  const selected = sliceFilter.date === d.date;
                  const isPos = d.netProfit > 0;
                  const isNeg = d.netProfit < 0;
                  return (
                    <button
                      key={d.date}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => onToggleSlice('date', d.date)}
                      className={`min-h-[64px] rounded-md border p-2 text-left transition ${
                        selected
                          ? 'border-[var(--brand-coral)] ring-2 ring-[var(--brand-coral)]/35'
                          : `${sliceFilter.date ? 'opacity-60 hover:opacity-100 ' : ''}${
                              isPos
                                ? 'border-[var(--pos-border)] bg-[var(--pos-bg)]/65 hover:bg-[var(--pos-bg)]'
                                : isNeg
                                ? 'border-[var(--neg-border)] bg-[var(--neg-bg)]/65 hover:bg-[var(--neg-bg)]'
                                : 'border-[var(--hairline)] bg-[var(--surface-band)]/70 hover:bg-[var(--surface-band)]'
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
                      <div className="mt-0.5 text-[10px] tabular-nums text-[var(--ink-muted)]">
                        {d.wins}W/{d.bets}B
                        {d.skipped > 0 ? ` · ${d.skipped}S` : ''}
                      </div>
                    </button>
                  );
                })}
              </div>

              {dailyEntries.length > 9 && (
                <button
                  type="button"
                  onClick={() => setShowAllDays((v) => !v)}
                  className="mt-2.5 w-full min-h-[36px] rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)]"
                >
                  {showAllDays ? 'Show fewer days' : `Show all ${dailyEntries.length} days`}
                </button>
              )}
            </>
          )}
        </section>
      </div>

      {/* Settled Results Ledger */}
      <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        {/* Ledger Header & Controls */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[var(--hairline)] px-4 py-3">
          <div>
            <h2 className="font-display text-base font-bold uppercase tracking-wide text-[var(--ink)]">
              Settled Results
            </h2>
            <p data-testid="settled-count-summary" className="text-[11px] text-[var(--ink-muted)] tabular-nums">
              {sortedTickets.length === 0
                ? `Showing 0 of ${totalRaceCountInScope} resulted races`
                : `Showing ${pageStartIdx + 1}–${pageEndIdx} of ${sortedTickets.length}${
                    sortedTickets.length !== totalRaceCountInScope
                      ? ` filtered (${totalRaceCountInScope} resulted races)`
                      : ' resulted races'
                  }`}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Outcome Pills */}
            <div
              className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
              role="group"
              aria-label="Outcome filter"
            >
              {OUTCOME_PILLS.map((pill) => {
                const active = outcomeFilter === pill.key;
                return (
                  <button
                    key={pill.key}
                    type="button"
                    onClick={() => onOutcomeFilterChange(pill.key)}
                    className={`min-h-[40px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[32px] ${
                      active
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {pill.label}
                  </button>
                );
              })}
            </div>

            {/* Search Input */}
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--ink-muted)]" />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => onSearchQueryChange(e.target.value)}
                placeholder="Track or horse…"
                aria-label="Filter settled results"
                className="min-h-[40px] w-44 rounded-md border border-[var(--hairline)] bg-[var(--surface)] py-1 pr-2.5 pl-8 text-xs text-[var(--ink)] placeholder:text-[var(--ink-muted)] focus:border-[#0D3B4C] focus:outline-none xl:min-h-[32px] lg:w-52"
              />
            </div>

            {overrideCount > 0 && (
              <button
                type="button"
                onClick={onResetOverrides}
                className="inline-flex min-h-[40px] items-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-2.5 text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)] xl:min-h-[32px]"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Reset Overrides ({overrideCount})
              </button>
            )}
          </div>
        </div>

        {/* Active Slice Filter Chips */}
        {hasAnyActiveFilter && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 py-2">
            <span className="text-[11px] font-semibold text-[var(--ink-muted)]">Filtered by:</span>
            {activeFilterChips.map((chip) => (
              <button
                key={`${chip.dim}-${chip.value}`}
                type="button"
                onClick={() => onToggleSlice(chip.dim, chip.value)}
                className="inline-flex items-center gap-1 rounded-full border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--brand-coral-text)]"
              >
                {chip.label}
                <X className="h-3 w-3" />
              </button>
            ))}
            {outcomeFilter !== 'all' && (
              <button
                type="button"
                onClick={() => onOutcomeFilterChange('all')}
                className="inline-flex items-center gap-1 rounded-full border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--ink)]"
              >
                Outcome: {outcomeFilter}
                <X className="h-3 w-3" />
              </button>
            )}
            <button
              type="button"
              onClick={onClearAllFilters}
              className="ml-auto text-xs font-semibold text-[var(--brand-coral-text)] hover:underline"
            >
              Clear Filters
            </button>
          </div>
        )}

        {/* Empty State */}
        {sortedTickets.length === 0 ? (
          <div className="px-4 py-10 text-center">
            <p className="text-sm font-semibold text-[var(--ink)]">No matching settled races</p>
            <p className="mt-1 text-xs text-[var(--ink-muted)]">
              Adjust your search, timeframe, or active filters to see results.
            </p>
            {hasAnyActiveFilter && (
              <button
                type="button"
                onClick={onClearAllFilters}
                className="mt-3 min-h-[38px] rounded-md bg-[var(--brand-petrol-btn)] px-3.5 text-xs font-semibold text-white hover:bg-[var(--brand-petrol-hover)]"
              >
                Clear Filters
              </button>
            )}
          </div>
        ) : (
          <>
            {/* DESKTOP & LANDSCAPE TABLET (>= 1024px): Crisp Sortable Ledger Table */}
            <div className="hidden lg:block">
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--hairline)] bg-[var(--surface-band)]/75 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                      <th className="px-4 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort('date')}
                          className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                        >
                          Date {renderSortIcon('date')}
                        </button>
                      </th>
                      <th className="px-3 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort('track')}
                          className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                        >
                          Track / Race {renderSortIcon('track')}
                        </button>
                      </th>
                      <th className="px-3 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort('selection')}
                          className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                        >
                          Top Pick {renderSortIcon('selection')}
                        </button>
                      </th>
                      <th className="px-3 py-2.5">Outcome</th>
                      <th className="px-3 py-2.5 text-right">
                        <button
                          type="button"
                          onClick={() => toggleSort('odds')}
                          className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                        >
                          Odds {renderSortIcon('odds')}
                        </button>
                      </th>
                      <th className="px-4 py-2.5 text-right">
                        <button
                          type="button"
                          onClick={() => toggleSort('net')}
                          className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                        >
                          Net P/L {renderSortIcon('net')}
                        </button>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--hairline)]">
                    {paginatedTickets.map((row) => {
                      const isExpanded = expandedId === row.settlementId;
                      const priceMeta = buildSettledPriceMeta(row);
                      const visibleChips = (row.prominentExoticChips ?? []).filter((c) => !c.isVoid);
                      return (
                        <React.Fragment key={row.settlementId}>
                          <tr
                            onClick={() =>
                              setExpandedId(isExpanded ? null : row.settlementId)
                            }
                            className="cursor-pointer transition hover:bg-[var(--surface-band)]/55"
                          >
                            <td className="whitespace-nowrap px-4 py-2.5 tabular-nums text-[var(--ink-muted)]">
                              {row.date}
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="font-semibold text-[var(--ink)]">
                                {row.meetingName} R{row.raceNumber}
                              </div>
                              <div className="text-[11px] text-[var(--ink-muted)]">
                                {row.state} · {row.trackCondition} · {row.distanceBand}
                              </div>
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="flex items-center gap-2.5">
                                {row.runnerNumber !== null && (
                                  <JockeySilk
                                    runnerName={normalizeApostropheCasing(row.runnerName)}
                                    runnerNumber={row.runnerNumber}
                                    silkUrl={row.silkUrl}
                                    neutralFallback
                                    size={30}
                                  />
                                )}
                                <div className="min-w-0">
                                  <div className="truncate font-semibold text-[var(--ink)]">
                                    {row.runnerNumber !== null ? `#${row.runnerNumber} ` : ''}
                                    {normalizeApostropheCasing(row.runnerName)}
                                  </div>
                                  {priceMeta && (
                                    <div className="text-[11px] tabular-nums text-[var(--ink-muted)]">
                                      {priceMeta}
                                    </div>
                                  )}
                                </div>
                              </div>
                            </td>
                            <td className="whitespace-nowrap px-3 py-2.5">
                              <div className="flex flex-wrap items-center gap-1">
                                {row.outcome === 'W' ? (
                                  <span
                                    data-testid={row.isDeadHeat ? 'settled-dh-win-pill' : undefined}
                                    className="inline-flex rounded border border-[var(--pos-border)] bg-[var(--pos-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--pos)]"
                                  >
                                    {row.isDeadHeat ? 'DH WIN' : 'WON · 1st'}
                                  </span>
                                ) : row.outcome === 'L' ? (
                                  <span className="inline-flex rounded border border-[var(--neg-border)] bg-[var(--neg-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--neg)]">
                                    LOST · {row.finishLabel}
                                  </span>
                                ) : (
                                  <span className="inline-flex rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ink-muted)]">
                                    {row.outcome === 'VOID' ? 'VOID' : row.skipLabel || 'SKIPPED'}
                                  </span>
                                )}
                                {visibleChips.map((chip) => (
                                  <span
                                    key={chip.key}
                                    data-testid={`settled-exotic-chip-${chip.key}`}
                                    data-exotic-status={chip.skipped ? 'skipped' : chip.won ? 'won' : 'lost'}
                                    title={
                                      chip.skipped
                                        ? `${chip.label}: Skipped${chip.skipReason ? ` (${chip.skipReason})` : ''}`
                                        : `${chip.label}: ${fmtSigned(chip.profit)} (Stake ${fmtWholeOrDec(chip.stake)}, Ret ${fmtWholeOrDec(chip.returnAmt)})`
                                    }
                                    className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] font-bold tracking-wide ${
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
                            </td>
                            <td className="whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums text-[var(--ink)]">
                              <div>
                                {row.settledOdds ? `$${row.settledOdds.toFixed(2)}` : '—'}
                                {row.hasOverride && (
                                  <span className="ml-1 text-[10px] font-bold text-[var(--brand-coral-text)]">
                                    *
                                  </span>
                                )}
                              </div>
                              {row.toteSpSource === 'one_pool' &&
                                row.settledOdds &&
                                row.spPrice &&
                                Math.abs(row.settledOdds - row.spPrice) >= 0.01 && (
                                  <div className="text-[10px] font-medium text-[var(--ink-muted)]">
                                    Tote{row.hasDeduction ? ' (ded.)' : ''}
                                  </div>
                                )}
                            </td>
                            <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums">
                              <div className="inline-flex items-center gap-2">
                                <span
                                  className={`font-bold ${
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
                                {isExpanded ? (
                                  <ChevronUp className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                                ) : (
                                  <ChevronDown className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                                )}
                              </div>
                            </td>
                          </tr>

                          {isExpanded && (
                            <tr className="bg-[var(--surface-band)]/60">
                              <td colSpan={6} className="px-4 py-3">
                                <div className="flex flex-wrap items-center justify-between gap-4 text-xs">
                                  <div className="space-y-1 text-[var(--ink-muted)]">
                                    <div>
                                      <span className="font-semibold text-[var(--ink)]">
                                        {row.settlement.race_name || `Race ${row.raceNumber}`}
                                      </span>{' '}
                                      · {row.trackCondition} · {row.settlement.distance ? `${row.settlement.distance}m` : row.distanceBand}
                                    </div>
                                    <div className="tabular-nums">
                                      Stake {fmtWholeOrDec(row.stake)} · Return {fmtWholeOrDec(row.effectiveReturn)}
                                      {row.settlement.top4_order?.length
                                        ? ` · Result: ${row.settlement.top4_order.map((n) => `#${n}`).join(' - ')}`
                                        : ''}
                                    </div>
                                    {visibleChips.length > 0 && (
                                      <div
                                        data-testid="expanded-settled-exotics"
                                        className="mt-2 flex flex-wrap gap-2 pt-1 tabular-nums"
                                      >
                                        {visibleChips.map((chip) => (
                                          <div
                                            key={chip.key}
                                            className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-[11px]"
                                          >
                                            <div className="flex items-center gap-2">
                                              <span className="font-bold text-[var(--ink)]">{chip.label}</span>
                                              <span
                                                className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                                  chip.skipped || chip.isVoid
                                                    ? 'bg-[var(--surface-band)] text-[var(--ink-muted)]'
                                                    : chip.won
                                                    ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                                    : 'bg-[var(--neg-bg)]/70 text-[var(--neg)]'
                                                }`}
                                              >
                                                {chip.skipped
                                                  ? 'Skipped'
                                                  : chip.won
                                                  ? `WON ${fmtSigned(chip.profit)}`
                                                  : `LOST ${fmtSigned(chip.profit)}`}
                                              </span>
                                            </div>
                                            {!chip.skipped && chip.display && (
                                              <div className="mt-0.5 font-mono text-[10.5px] font-semibold text-[var(--rated-text)]">
                                                {chip.display}
                                              </div>
                                            )}
                                            {!chip.skipped && (
                                              <div className="mt-0.5 text-[10px] text-[var(--ink-muted)]">
                                                Stake {fmtWholeOrDec(chip.stake)}
                                                {chip.combinations ? ` · ${chip.combinations} combos` : ''}
                                                {chip.flexiPct ? ` · ${chip.flexiPct.toFixed(1)}% flexi` : ''}
                                                {` · Return ${fmtWholeOrDec(chip.returnAmt)}`}
                                              </div>
                                            )}
                                          </div>
                                        ))}
                                      </div>
                                    )}
                                  </div>

                                  {row.outcome !== 'SKIPPED' && row.outcome !== 'VOID' && (
                                    <div
                                      className="flex items-center gap-2"
                                      onClick={(e) => e.stopPropagation()}
                                    >
                                      <label
                                        htmlFor={`override-desktop-${row.overrideKey}`}
                                        className="text-[11px] font-medium text-[var(--ink-muted)]"
                                      >
                                        Dividend override ($):
                                      </label>
                                      <input
                                        id={`override-desktop-${row.overrideKey}`}
                                        type="number"
                                        step="0.05"
                                        min="1.01"
                                        placeholder={row.settledOdds ? row.settledOdds.toFixed(2) : '2.50'}
                                        value={row.overrideValue ?? ''}
                                        onChange={(e) =>
                                          onUpdateOverride(row.overrideKey, e.target.value)
                                        }
                                        className="w-24 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1 text-xs tabular-nums text-[var(--ink)] focus:border-[#0D3B4C] focus:outline-none"
                                      />
                                    </div>
                                  )}
                                </div>
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            {/* TABLET PORTRAIT (768px–1023px): Touch-Friendly 2-Column Settled Ticket Cards */}
            <div className="grid grid-cols-1 gap-2.5 p-3.5 md:grid-cols-2 lg:hidden">
              {paginatedTickets.map((row) => {
                const isExpanded = expandedId === row.settlementId;
                const priceMeta = buildSettledPriceMeta(row);
                const visibleChips = (row.prominentExoticChips ?? []).filter((c) => !c.isVoid);
                return (
                  <div
                    key={row.settlementId}
                    className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
                  >
                    <button
                      type="button"
                      onClick={() => setExpandedId(isExpanded ? null : row.settlementId)}
                      className="flex min-h-[76px] w-full items-start justify-between gap-2.5 p-3 text-left"
                    >
                      <div className="flex min-w-0 items-start gap-2.5">
                        {row.runnerNumber !== null && (
                          <JockeySilk
                            runnerName={normalizeApostropheCasing(row.runnerName)}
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

                      <div className="shrink-0 text-right tabular-nums">
                        <div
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
                        </div>
                        <div className="mt-0.5 text-[10px] text-[var(--ink-muted)]">
                          {row.settledOdds ? `@ $${row.settledOdds.toFixed(2)}` : ''}
                        </div>
                      </div>
                    </button>

                    {isExpanded && (
                      <div className="border-t border-[var(--hairline)] bg-[var(--surface-band)]/60 px-3 py-2.5 text-xs">
                        <div className="text-[11px] text-[var(--ink-muted)]">
                          {row.trackCondition} · {row.distanceBand} · Stake {fmtWholeOrDec(row.stake)} · Ret{' '}
                          {fmtWholeOrDec(row.effectiveReturn)}
                          {row.settlement.top4_order?.length
                            ? ` · Result: ${row.settlement.top4_order.map((n) => `#${n}`).join(' - ')}`
                            : ''}
                        </div>
                        {visibleChips.length > 0 && (
                          <div className="mt-1.5 space-y-1 tabular-nums">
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
                              htmlFor={`override-tablet-${row.overrideKey}`}
                              className="text-[11px] font-medium text-[var(--ink-muted)]"
                            >
                              Dividend override ($)
                            </label>
                            <input
                              id={`override-tablet-${row.overrideKey}`}
                              type="number"
                              step="0.05"
                              min="1.01"
                              placeholder={row.settledOdds ? row.settledOdds.toFixed(2) : '2.50'}
                              value={row.overrideValue ?? ''}
                              onChange={(e) => onUpdateOverride(row.overrideKey, e.target.value)}
                              className="min-h-[38px] w-24 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2 text-xs tabular-nums text-[var(--ink)]"
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
            {/* Settled Results Pagination Footer */}
            <div
              data-testid="settled-pagination"
              className="flex flex-wrap items-center justify-between gap-2.5 border-t border-[var(--hairline)] bg-[var(--surface-band)]/55 px-4 py-2.5 text-xs"
            >
              <div className="flex flex-wrap items-center gap-3">
                <span className="tabular-nums text-[var(--ink-muted)]">
                  Showing{' '}
                  <span className="font-semibold text-[var(--ink)]">
                    {pageStartIdx + 1}–{pageEndIdx}
                  </span>{' '}
                  of{' '}
                  <span className="font-semibold text-[var(--ink)]">{sortedTickets.length}</span>
                </span>
                <label className="inline-flex items-center gap-1.5 text-[11px] text-[var(--ink-muted)]">
                  <span>Per page</span>
                  <select
                    data-testid="settled-page-size-select"
                    aria-label="Settled rows per page"
                    value={pageSize}
                    onChange={(e) => setPageSize(Number(e.target.value) as SettledPageSize)}
                    className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 py-1 text-xs font-semibold tabular-nums text-[var(--ink)] focus:border-[#0D3B4C] focus:outline-none"
                  >
                    {SETTLED_PAGE_SIZES.map((sz) => (
                      <option key={sz} value={sz}>
                        {sz}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              {totalPages > 1 && (
                <div className="flex items-center gap-1" role="navigation" aria-label="Settled results pagination">
                  <button
                    type="button"
                    disabled={safePage <= 1}
                    onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                    className="inline-flex min-h-[34px] items-center gap-0.5 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 text-xs font-semibold text-[var(--ink)] transition hover:bg-[var(--surface-band)] disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    Prev
                  </button>
                  {pageNumbers.map((item, idx) =>
                    item === 'ellipsis' ? (
                      <span
                        key={`ell-${idx}`}
                        className="px-1.5 text-[var(--ink-muted)]"
                        aria-hidden="true"
                      >
                        …
                      </span>
                    ) : (
                      <button
                        key={item}
                        type="button"
                        aria-current={item === safePage ? 'page' : undefined}
                        onClick={() => setCurrentPage(item)}
                        className={`min-h-[34px] min-w-[32px] rounded border px-2 text-xs font-semibold tabular-nums transition ${
                          item === safePage
                            ? 'border-[#0D3B4C] bg-[var(--brand-petrol-btn)] text-white'
                            : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                        }`}
                      >
                        {item}
                      </button>
                    )
                  )}
                  <button
                    type="button"
                    disabled={safePage >= totalPages}
                    onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                    className="inline-flex min-h-[34px] items-center gap-0.5 rounded border border-[var(--hairline)] bg-[var(--surface)] px-2 text-xs font-semibold text-[var(--ink)] transition hover:bg-[var(--surface-band)] disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Next
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
            </div>
          </>
        )}
      </section>
    </div>
  );
}
