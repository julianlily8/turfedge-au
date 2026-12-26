import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
  ReferenceLine,
} from 'recharts';
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  ChevronUp,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react';
import type { MeetingDoc, RaceDoc, SettlementDoc } from '../lib/types';
import {
  ALL_AU_STATES,
  CORE_PROFITABLE_CATEGORIES,
  CORE_PROFITABLE_STATES,
  CORE_UNIQUE_ROLLUP_CATEGORIES,
  PASSIVE_SHADOW_CATEGORIES,
  RETIRED_SRM_CATEGORIES,
  applyModelVersionView,
  applyRollingWindow,
  buildStateLookup,
  computeCoverageAudit,
  computeHeadToHeadComparison,
  computeProfitability,
  computeStateCoverageBreakdown,
  filterSettlements,
  formatOrdinal,
  getLedgerBetDetails,
  getSettlementModelVersion,
  loadOddsOverrides,
  saveOddsOverrides,
  type ModelVersionView,
  type OddsOverrideMap,
  type ProfitabilityFilters,
  type RollingWindow,
  type StateBetMetric,
} from '../lib/profitability';
import {
  PLAIN_CATEGORY_LABELS,
  PLAIN_SHORT_TAGS,
  VERSION_HISTORY_OPTIONS,
  formatSkipLabel,
  formatTrackCondition,
  formatVersionBadge,
} from '../lib/plainLabels';
import { computeClvAndCalibration } from '../lib/modelMetrics';

interface Props {
  settlements: SettlementDoc[];
  auditMeetings?: MeetingDoc[];
  auditRaces?: RaceDoc[];
  selectedDate?: string;
  loading?: boolean;
  loadingAuditRaces?: boolean;
  onRequestAuditRaces?: () => void;
  isDark?: boolean;
  onOpenRatingsHelp?: () => void;
}

const CORE_BET_KEY_SET = new Set<string>(CORE_PROFITABLE_CATEGORIES);
const RETIRED_SRM_KEY_SET = new Set<string>(RETIRED_SRM_CATEGORIES);
const V12_LIVE_CATEGORIES = ['win_all'];
const V12_LIVE_WITH_PASSIVE_CATEGORIES = ['win_all', ...PASSIVE_SHADOW_CATEGORIES];
const V12_WITH_PASSIVE_CATEGORIES = [...CORE_PROFITABLE_CATEGORIES, ...PASSIVE_SHADOW_CATEGORIES];

const LEDGER_BET_FILTERS: { key: string; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'win_all', label: 'Top Picks' },
  { key: 'win_overlay', label: 'Legacy Overlays' },
  { key: 'exacta', label: 'Exacta' },
  { key: 'trifecta', label: 'Trifecta' },
  { key: 'first4', label: 'First 4' },
  { key: 'quaddie', label: 'Quaddie' },
  { key: 'srm_2leg', label: '2-Leg Multi' },
  { key: 'srm_3leg', label: '3-Leg Multi' },
  { key: 'srm_4leg', label: '4-Leg Multi' },
];

const ROLLING_WINDOW_OPTIONS: { key: RollingWindow; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: '50', label: 'Last 50' },
  { key: '25', label: 'Last 25' },
];

type SortColumn = 'date' | 'track' | 'selection' | 'odds' | 'net';
type SortDir = 'asc' | 'desc';

function fmtSignedDollar(val: number): string {
  const abs = Math.abs(val).toFixed(2);
  if (val > 0) return `+$${abs}`;
  if (val < 0) return `-$${abs}`;
  return `$0.00`;
}

function fmtStakeDollar(val: number): string {
  return Math.abs(val - Math.round(val)) < 1e-6 ? `$${Math.round(val)}` : `$${val.toFixed(2)}`;
}

function renderComboWithScratchings(comboText: string, scratchedRunners?: number[]) {
  if (!scratchedRunners || scratchedRunners.length === 0) {
    return comboText;
  }
  const scrSet = new Set(scratchedRunners.map((n) => String(n)));
  const legs = comboText.split(' / ');
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span>
        {legs.map((leg, legIdx) => (
          <React.Fragment key={legIdx}>
            {legIdx > 0 && <span className="text-[var(--ink-muted)]"> / </span>}
            {leg.split(',').map((tok, tokIdx) => {
              const clean = tok.trim();
              const isScr = scrSet.has(clean);
              return (
                <React.Fragment key={tokIdx}>
                  {tokIdx > 0 && ','}
                  {isScr ? (
                    <span title={`#${clean} Scratched`} className="text-[var(--neg)] line-through">
                      {clean}
                    </span>
                  ) : (
                    <span>{clean}</span>
                  )}
                </React.Fragment>
              );
            })}
          </React.Fragment>
        ))}
      </span>
      {scratchedRunners.map((rn) => (
        <span
          key={rn}
          className="rounded border border-[var(--neg-border)] bg-[var(--neg-bg)] px-1 py-0.5 font-sans text-[9px] font-semibold text-[var(--neg)]"
        >
          #{rn} Scr
        </span>
      ))}
    </span>
  );
}

function renderStateMetricCell(metric: StateBetMetric) {
  if (metric.bets <= 0) {
    return <span className="text-[var(--ink-muted)]/60">—</span>;
  }
  return (
    <span className={`font-semibold tabular-nums ${metric.potPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'}`}>
      {metric.potPct >= 0 ? '+' : ''}
      {metric.potPct.toFixed(1)}%{' '}
      <span className="font-normal text-[var(--ink-muted)]">
        ({metric.wins}/{metric.bets})
      </span>
    </span>
  );
}

export function TabProfitability({
  settlements,
  auditMeetings = [],
  auditRaces = [],
  loading = false,
  loadingAuditRaces = false,
  onRequestAuditRaces,
  isDark = false,
  onOpenRatingsHelp,
}: Props) {
  const [modelView, setModelView] = useState<ModelVersionView>('v1.2');
  const [coreOnly, setCoreOnly] = useState<boolean>(true);
  const [showTrackedExotics, setShowTrackedExotics] = useState<boolean>(false);
  const [showMoreFilters, setShowMoreFilters] = useState<boolean>(false);
  const [showTrackBreakdown, setShowTrackBreakdown] = useState<boolean>(false);

  const [dateFilter, setDateFilter] = useState<string>('All');
  const [trackFilter, setTrackFilter] = useState<string>('All');
  const [filters, setFilters] = useState<ProfitabilityFilters>({
    states: [...CORE_PROFITABLE_STATES],
    trackCondition: 'All',
    distanceBand: 'All',
    flucDirection: 'All',
    tier: 'All',
  });
  const [overrides, setOverrides] = useState<OddsOverrideMap>(() => loadOddsOverrides());
  const [selectedCombinedKeys, setSelectedCombinedKeys] = useState<string[]>([
    ...CORE_UNIQUE_ROLLUP_CATEGORIES,
  ]);
  const [ledgerBetFilter, setLedgerBetFilter] = useState<string>('all');
  const [wonOnly, setWonOnly] = useState<boolean>(false);
  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const [rollingWindow, setRollingWindow] = useState<RollingWindow>('all');
  const [sortCol, setSortCol] = useState<SortColumn>('date');
  const [sortDir, setSortDir] = useState<SortDir>('desc');

  const initializedViewRef = useRef<boolean>(false);

  useEffect(() => {
    if (initializedViewRef.current || settlements.length === 0) return;
    initializedViewRef.current = true;
    const hasV12 = settlements.some((s) => getSettlementModelVersion(s) === 'v1.2');
    if (!hasV12) {
      setModelView('all');
      setCoreOnly(true);
      setFilters((prev) => ({ ...prev, states: [...CORE_PROFITABLE_STATES] }));
    }
  }, [settlements]);

  const applyCoreOnlyScope = (enable: boolean) => {
    setCoreOnly(enable);
    if (enable) {
      setFilters((prev) => ({ ...prev, states: [...CORE_PROFITABLE_STATES] }));
      setSelectedCombinedKeys([...CORE_UNIQUE_ROLLUP_CATEGORIES]);
      setLedgerBetFilter((prev) =>
        prev === 'all' ||
        CORE_BET_KEY_SET.has(prev) ||
        (showTrackedExotics && PASSIVE_SHADOW_CATEGORIES.includes(prev))
          ? prev
          : 'all'
      );
    } else {
      setFilters((prev) => ({ ...prev, states: [] }));
      setSelectedCombinedKeys(['win_all']);
    }
  };

  const handleSelectModelView = (nextView: ModelVersionView) => {
    setModelView(nextView);
    setDateFilter('All');
    setTrackFilter('All');
    if (nextView === 'v1.2') {
      setShowTrackedExotics(false);
      applyCoreOnlyScope(true);
    } else {
      setShowTrackedExotics(false);
      applyCoreOnlyScope(false);
    }
  };

  const toggleStatePill = (st: string) => {
    setFilters((prev) => {
      const exists = prev.states.includes(st);
      const next = exists ? prev.states.filter((x) => x !== st) : [...prev.states, st];
      if (coreOnly) {
        const coreSubset = next.filter((x) => CORE_PROFITABLE_STATES.includes(x));
        return { ...prev, states: coreSubset.length > 0 ? coreSubset : [...CORE_PROFITABLE_STATES] };
      }
      return { ...prev, states: next };
    });
  };

  const toggleSort = (col: SortColumn) => {
    if (sortCol === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortCol(col);
      setSortDir(col === 'track' || col === 'selection' ? 'asc' : 'desc');
    }
  };

  const versionScoped = useMemo(
    () => applyModelVersionView(settlements, modelView),
    [settlements, modelView]
  );

  const availableDates = useMemo(
    () =>
      Array.from(new Set(versionScoped.map((s) => s.date).filter(Boolean))).sort((a, b) =>
        b.localeCompare(a)
      ),
    [versionScoped]
  );

  const availableTracks = useMemo(
    () =>
      Array.from(new Set(versionScoped.map((s) => s.meeting_name).filter(Boolean))).sort((a, b) =>
        a.localeCompare(b)
      ),
    [versionScoped]
  );

  const stateLookup = useMemo(
    () => buildStateLookup(auditMeetings, auditRaces),
    [auditMeetings, auditRaces]
  );

  const effectiveFilters = useMemo<ProfitabilityFilters>(() => {
    if (!coreOnly) return filters;
    const validCore = filters.states.filter((st) => CORE_PROFITABLE_STATES.includes(st));
    return {
      ...filters,
      states: validCore.length > 0 ? validCore : [...CORE_PROFITABLE_STATES],
    };
  }, [filters, coreOnly]);

  const filteredBase = useMemo(() => {
    let base = filterSettlements(versionScoped, effectiveFilters, stateLookup);
    if (dateFilter !== 'All') {
      base = base.filter((s) => s.date === dateFilter);
    }
    if (trackFilter !== 'All') {
      base = base.filter((s) => s.meeting_name === trackFilter);
    }
    if (!showTrackedExotics && (coreOnly || modelView === 'v1.2')) {
      base = base.filter((s) => s.kind === 'race');
    }
    return base;
  }, [versionScoped, effectiveFilters, stateLookup, dateFilter, trackFilter, coreOnly, showTrackedExotics, modelView]);

  const filtered = useMemo(
    () => applyRollingWindow(filteredBase, rollingWindow),
    [filteredBase, rollingWindow]
  );

  const isLiveV12 = modelView === 'v1.2';

  const allowedCategoryKeys = useMemo(() => {
    if (isLiveV12) {
      return showTrackedExotics ? V12_LIVE_WITH_PASSIVE_CATEGORIES : V12_LIVE_CATEGORIES;
    }
    if (coreOnly) {
      return showTrackedExotics ? V12_WITH_PASSIVE_CATEGORIES : CORE_PROFITABLE_CATEGORIES;
    }
    return showTrackedExotics
      ? undefined
      : [...CORE_PROFITABLE_CATEGORIES, ...RETIRED_SRM_CATEGORIES];
  }, [coreOnly, showTrackedExotics, isLiveV12]);

  const allowedCategorySet = useMemo(
    () => (allowedCategoryKeys ? new Set<string>(allowedCategoryKeys) : null),
    [allowedCategoryKeys]
  );

  const stats = useMemo(
    () => computeProfitability(filtered, overrides, selectedCombinedKeys, allowedCategoryKeys, auditRaces),
    [filtered, overrides, selectedCombinedKeys, allowedCategoryKeys, auditRaces]
  );

  const clvCal = useMemo(
    () =>
      computeClvAndCalibration(filtered, {
        compareShadow: modelView === 'v1.2' || modelView === 'v1.1',
        auditRaces,
      }),
    [filtered, modelView, auditRaces]
  );

  const stateBreakdown = useMemo(
    () => computeStateCoverageBreakdown(filtered, auditMeetings, auditRaces, overrides),
    [filtered, auditMeetings, auditRaces, overrides]
  );

  const overallAudit = useMemo(
    () => computeCoverageAudit(auditMeetings, auditRaces, settlements),
    [auditMeetings, auditRaces, settlements]
  );

  const headToHead = useMemo(() => {
    const base = filterSettlements(settlements, effectiveFilters, stateLookup);
    const windowed = applyRollingWindow(base, rollingWindow);
    const target: 'v1.1' | 'v1.2' | undefined =
      modelView === 'v1.2' ? 'v1.2' : modelView === 'v1.1' ? 'v1.1' : undefined;
    return computeHeadToHeadComparison(windowed, overrides, target);
  }, [settlements, effectiveFilters, stateLookup, rollingWindow, modelView, overrides]);

  const visibleStateOptions: readonly string[] = coreOnly ? CORE_PROFITABLE_STATES : ALL_AU_STATES;

  const visibleLedgerFilters = useMemo(
    () =>
      allowedCategorySet
        ? LEDGER_BET_FILTERS.filter((bf) => bf.key === 'all' || allowedCategorySet.has(bf.key))
        : LEDGER_BET_FILTERS.filter((bf) =>
            modelView === 'v1.2' ? !RETIRED_SRM_KEY_SET.has(bf.key) : true
          ),
    [allowedCategorySet, modelView]
  );

  const sortedLedgerRows = useMemo(() => {
    const rows = filtered
      .map((s) => {
        const rawBets = getLedgerBetDetails(s, overrides);
        const allBets = allowedCategorySet
          ? rawBets.filter((b) => allowedCategorySet.has(b.betKey))
          : modelView === 'v1.2'
          ? rawBets.filter((b) => !RETIRED_SRM_KEY_SET.has(b.betKey))
          : rawBets;
        const matchingBets =
          ledgerBetFilter === 'all' ? allBets : allBets.filter((b) => b.betKey === ledgerBetFilter);

        const hasWinAll = matchingBets.some((b) => b.betKey === 'win_all');
        const rowNet = matchingBets
          .filter((b) => !(hasWinAll && b.betKey === 'win_overlay'))
          .reduce((acc, b) => acc + b.profit, 0);

        const primaryBet =
          matchingBets.find((b) => b.betKey === 'win_all') ||
          matchingBets.find((b) => b.betKey === 'win_overlay') ||
          matchingBets[0] ||
          null;
        const primaryOdds =
          (primaryBet ? overrides[primaryBet.overrideKey] : undefined) ?? primaryBet?.officialOdds ?? 0;
        const selectionName =
          s.kind === 'quaddie'
            ? `Quaddie (${s.quaddie?.display || ''})`
            : s.win_all
            ? `#${s.win_all.runner_number} ${s.win_all.runner_name}`
            : s.win_skipped_reason
            ? formatSkipLabel(s.win_skipped_reason)
            : '—';

        return { settlement: s, allBets, matchingBets, rowNet, primaryOdds, selectionName };
      })
      .filter(({ matchingBets }) => {
        if (matchingBets.length === 0) return false;
        if (wonOnly) return matchingBets.some((b) => b.status === 'W');
        return true;
      });

    const mult = sortDir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      if (sortCol === 'date') {
        const cmp = a.settlement.date.localeCompare(b.settlement.date);
        if (cmp !== 0) return cmp * mult;
        return ((a.settlement.race_number || 0) - (b.settlement.race_number || 0)) * mult;
      }
      if (sortCol === 'track') {
        const cmp = (a.settlement.meeting_name || '').localeCompare(b.settlement.meeting_name || '');
        if (cmp !== 0) return cmp * mult;
        return ((a.settlement.race_number || 0) - (b.settlement.race_number || 0)) * mult;
      }
      if (sortCol === 'selection') {
        return a.selectionName.localeCompare(b.selectionName) * mult;
      }
      if (sortCol === 'odds') {
        return (a.primaryOdds - b.primaryOdds) * mult;
      }
      return (a.rowNet - b.rowNet) * mult;
    });
    return rows;
  }, [filtered, overrides, ledgerBetFilter, wonOnly, allowedCategorySet, modelView, sortCol, sortDir]);

  const updateOverrideByKey = (oKey: string, val: string) => {
    const next = { ...overrides };
    const num = Number(val);
    if (!val.trim() || Number.isNaN(num) || num <= 0) {
      delete next[oKey];
    } else {
      next[oKey] = num;
    }
    setOverrides(next);
    saveOddsOverrides(next);
  };

  const resetAllOverrides = () => {
    setOverrides({});
    saveOddsOverrides({});
  };

  const visibleCategories = useMemo(
    () =>
      stats.categories.filter((c) => {
        if (modelView === 'v1.2' && RETIRED_SRM_KEY_SET.has(c.key)) return false;
        if (allowedCategorySet) return allowedCategorySet.has(c.key);
        return true;
      }),
    [stats.categories, allowedCategorySet, modelView]
  );

  const winOverlay = stats.categories.find((c) => c.key === 'win_overlay');
  const totalPending = overallAudit.missingRaces.length + overallAudit.missingQuaddies.length;

  const chartPalette = isDark
    ? {
        grid: '#1F3946',
        axis: '#93A8B4',
        zero: '#33586B',
        tooltipBg: '#132630',
        tooltipBorder: '#2A4B5C',
        tooltipText: '#E8F0F4',
        topPicks: '#7EC4DC',
        valuePlays: '#FF8E63',
        exacta: '#38B27A',
        trifecta: '#93A8B4',
      }
    : {
        grid: '#DDE4E9',
        axis: '#52646D',
        zero: '#CBD5DC',
        tooltipBg: '#FFFFFF',
        tooltipBorder: '#DDE4E9',
        tooltipText: '#112027',
        topPicks: '#0D3B4C',
        valuePlays: '#E05A2B',
        exacta: '#147D55',
        trifecta: '#64748B',
      };

  const renderSortIcon = (col: SortColumn) => {
    if (sortCol !== col) return <ArrowUpDown className="ml-1 inline h-3 w-3 opacity-45" />;
    return sortDir === 'asc' ? (
      <ArrowUp className="ml-1 inline h-3 w-3 text-[var(--rated-text)]" />
    ) : (
      <ArrowDown className="ml-1 inline h-3 w-3 text-[var(--rated-text)]" />
    );
  };

  if (loading && settlements.length === 0) {
    return (
      <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-6 py-12 text-center">
        <p className="text-sm font-medium text-[var(--ink-muted)]">Loading results…</p>
      </div>
    );
  }

  if (!loading && settlements.length === 0) {
    return (
      <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-6 py-12 text-center">
        <h2 className="text-base font-bold text-[var(--ink)]">No Settled Results Yet</h2>
        <p className="mx-auto mt-1.5 max-w-md text-xs text-[var(--ink-muted)]">
          Results populate automatically after each race finishes and official dividends are posted.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Compact Top Filter Bar */}
      <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        <div className="flex flex-wrap items-center justify-between gap-2.5 px-3 py-3 sm:px-4">
          <div className="flex flex-wrap items-center gap-2">
            {/* Main Tracks vs All Toggle */}
            <div className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5 text-xs">
              <button
                type="button"
                onClick={() => applyCoreOnlyScope(true)}
                className={`rounded px-2.5 py-1 font-semibold transition sm:px-3 ${
                  coreOnly
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                Main Tracks
              </button>
              <button
                type="button"
                onClick={() => applyCoreOnlyScope(false)}
                className={`rounded px-2.5 py-1 font-semibold transition sm:px-3 ${
                  !coreOnly
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                All Tracks
              </button>
            </div>

            {/* Date Filter */}
            <select
              aria-label="Filter by date"
              value={dateFilter}
              onChange={(e) => setDateFilter(e.target.value)}
              className="rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2 py-1.5 text-xs font-medium text-[var(--ink)] tabular-nums focus:border-[var(--rated-border)] focus:outline-none sm:px-2.5"
            >
              <option value="All">All Dates</option>
              {availableDates.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>

            {/* Track Filter */}
            <select
              aria-label="Filter by track"
              value={trackFilter}
              onChange={(e) => setTrackFilter(e.target.value)}
              className="max-w-[160px] rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2 py-1.5 text-xs font-medium text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none sm:max-w-none sm:px-2.5"
            >
              <option value="All">All Venues</option>
              {availableTracks.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>

            {/* Quiet History Version Dropdown */}
            <div className="flex items-center gap-1.5">
              <label htmlFor="history-version-select" className="text-[11px] font-medium text-[var(--ink-muted)]">
                History
              </label>
              <select
                id="history-version-select"
                value={modelView}
                onChange={(e) => handleSelectModelView(e.target.value as ModelVersionView)}
                className="rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2 py-1.5 text-xs font-semibold text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none sm:px-2.5"
              >
                {VERSION_HISTORY_OPTIONS.map((opt) => (
                  <option key={opt.key} value={opt.key}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Quiet Tracked Exotics Toggle */}
            <button
              type="button"
              role="switch"
              aria-checked={showTrackedExotics}
              onClick={() => {
                const next = !showTrackedExotics;
                setShowTrackedExotics(next);
                if (!next && PASSIVE_SHADOW_CATEGORIES.includes(ledgerBetFilter)) {
                  setLedgerBetFilter('all');
                }
              }}
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition ${
                showTrackedExotics
                  ? 'border-[var(--rated-border)] bg-[var(--surface-subtle)] text-[var(--ink)]'
                  : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              <span>Tracked Exotics</span>
              <span
                className={`h-2 w-2 rounded-full ${
                  showTrackedExotics ? 'bg-[#E05A2B]' : 'bg-[var(--hairline)]'
                }`}
              />
            </button>

            <button
              type="button"
              onClick={() => setShowMoreFilters((v) => !v)}
              className="inline-flex items-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-muted)] hover:text-[var(--ink)]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              <span>Filters</span>
            </button>
          </div>
        </div>

        {/* Quiet Context Sub-Line */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--hairline)] bg-[var(--surface-band)] px-3 py-2 text-[11px] text-[var(--ink-muted)] sm:px-4">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              <strong className="font-semibold text-[var(--ink)]">
                {coreOnly ? 'Main Tracks' : 'All Tracks'}
              </strong>{' '}
              ({coreOnly ? 'VIC, NSW, QLD, WA, SA' : 'All 8 AU states'}) · Flat{' '}
              <span className="tabular-nums font-medium text-[var(--ink)]">$10</span> units
            </span>
            {headToHead.racesCount > 0 && modelView === 'v1.2' && (
              <span className="tabular-nums">
                vs Legacy baseline ({headToHead.racesCount} races):{' '}
                <strong className={headToHead.v11WinPotPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'}>
                  {headToHead.v11WinPotPct >= 0 ? '+' : ''}
                  {headToHead.v11WinPotPct.toFixed(1)}%
                </strong>{' '}
                vs{' '}
                <strong className={headToHead.v10WinPotPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'}>
                  {headToHead.v10WinPotPct >= 0 ? '+' : ''}
                  {headToHead.v10WinPotPct.toFixed(1)}%
                </strong>
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 tabular-nums">
            {overallAudit.trackedFinished > 0 && (
              <span>
                {overallAudit.trackedSettled}/{overallAudit.trackedFinished} settled
                {totalPending > 0 ? ` · ${totalPending} pending` : ''}
              </span>
            )}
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

        {/* Expandable Secondary Filters */}
        {showMoreFilters && (
          <div className="space-y-3 border-t border-[var(--hairline)] px-3 py-3 sm:px-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-[11px] font-semibold text-[var(--ink-muted)]">States</span>
                <button
                  type="button"
                  onClick={() =>
                    setFilters((prev) => ({
                      ...prev,
                      states: coreOnly ? [...CORE_PROFITABLE_STATES] : [],
                    }))
                  }
                  className={`rounded border px-2 py-0.5 text-[11px] font-semibold transition ${
                    (coreOnly && effectiveFilters.states.length === CORE_PROFITABLE_STATES.length) ||
                    (!coreOnly && filters.states.length === 0)
                      ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  {coreOnly ? 'All Main' : 'All'}
                </button>
                {visibleStateOptions.map((st) => {
                  const active = effectiveFilters.states.includes(st);
                  return (
                    <button
                      key={st}
                      type="button"
                      onClick={() => toggleStatePill(st)}
                      className={`rounded border px-2 py-0.5 text-[11px] font-semibold transition ${
                        active
                          ? 'border-[var(--rated-border)] bg-[var(--surface-subtle)] text-[var(--ink)]'
                          : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                      }`}
                    >
                      {st}
                    </button>
                  );
                })}
              </div>

              <div className="inline-flex items-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5 text-[11px]">
                {ROLLING_WINDOW_OPTIONS.map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setRollingWindow(opt.key)}
                    className={`rounded px-2 py-0.5 font-semibold transition ${
                      rollingWindow === opt.key
                        ? 'bg-[var(--brand-petrol-btn)] text-white'
                        : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[var(--ink-muted)]">Surface</label>
                <select
                  value={filters.trackCondition}
                  onChange={(e) => setFilters({ ...filters, trackCondition: e.target.value })}
                  className="w-full rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2.5 py-1.5 text-xs text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none"
                >
                  {['All', 'Firm', 'Good', 'Soft', 'Heavy', 'Synthetic'].map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[var(--ink-muted)]">Distance</label>
                <select
                  value={filters.distanceBand}
                  onChange={(e) => setFilters({ ...filters, distanceBand: e.target.value })}
                  className="w-full rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2.5 py-1.5 text-xs text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none"
                >
                  <option value="All">All Distances</option>
                  <option value="Sprint">Sprint (≤1200m)</option>
                  <option value="Middle">Middle (1201–1600m)</option>
                  <option value="Staying">Staying (&gt;1600m)</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[var(--ink-muted)]">Market Move</label>
                <select
                  value={filters.flucDirection}
                  onChange={(e) => setFilters({ ...filters, flucDirection: e.target.value })}
                  className="w-full rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2.5 py-1.5 text-xs text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none"
                >
                  {['All', 'Firmer', 'Steady', 'Drifter'].map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[var(--ink-muted)]">Track Class</label>
                <select
                  value={filters.tier}
                  onChange={(e) => setFilters({ ...filters, tier: e.target.value })}
                  className="w-full rounded-md border border-[var(--hairline)] bg-[var(--input-bg)] px-2.5 py-1.5 text-xs text-[var(--ink)] focus:border-[var(--rated-border)] focus:outline-none"
                >
                  {['All', 'Metro', 'Provincial', 'Country Feature'].map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* 4 Calm Broker-Style KPI Tiles: Top Picks POT · Net P/L · CLV vs. Closing SP · Calibration */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-3.5 sm:px-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            Top Picks POT
          </div>
          <div
            className={`font-display mt-1 text-3xl font-extrabold leading-none tabular-nums ${
              stats.overall.bets <= 0
                ? 'text-[var(--ink-muted)]'
                : stats.overall.potPct > 0
                ? 'text-[var(--pos)]'
                : stats.overall.potPct < 0
                ? 'text-[var(--neg)]'
                : 'text-[var(--ink)]'
            }`}
          >
            {stats.overall.bets > 0
              ? `${stats.overall.potPct > 0 ? '+' : ''}${stats.overall.potPct.toFixed(1)}%`
              : '—'}
          </div>
          <div className="mt-1.5 text-xs text-[var(--ink-muted)] tabular-nums">
            {stats.overall.wins} / {stats.overall.bets} won ({stats.overall.strikeRatePct.toFixed(1)}%)
          </div>
        </div>

        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-3.5 sm:px-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">Net P/L</div>
          <div
            className={`font-display mt-1 text-3xl font-extrabold leading-none tabular-nums ${
              stats.overall.netProfit > 0
                ? 'text-[var(--pos)]'
                : stats.overall.netProfit < 0
                ? 'text-[var(--neg)]'
                : 'text-[var(--ink)]'
            }`}
          >
            {fmtSignedDollar(stats.overall.netProfit)}
          </div>
          <div className="mt-1.5 truncate text-xs text-[var(--ink-muted)] tabular-nums">
            Staked {fmtStakeDollar(stats.overall.totalStaked)} · Ret ${stats.overall.totalReturn.toFixed(2)}
          </div>
        </div>

        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-3.5 sm:px-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            CLV vs. Closing SP
          </div>
          <div
            className={`font-display mt-1 text-3xl font-extrabold leading-none tabular-nums ${
              clvCal.meanClvPct === null
                ? 'text-[var(--ink-muted)]'
                : clvCal.meanClvPct > 0
                ? 'text-[var(--pos)]'
                : clvCal.meanClvPct < 0
                ? 'text-[var(--neg)]'
                : 'text-[var(--ink)]'
            }`}
          >
            {clvCal.meanClvPct !== null
              ? `${clvCal.meanClvPct > 0 ? '+' : ''}${clvCal.meanClvPct.toFixed(1)}%`
              : '—'}
          </div>
          <div className="mt-1.5 text-xs text-[var(--ink-muted)] tabular-nums">
            {clvCal.clvSampleCount > 0 ? (
              <>
                <span>
                  Beat SP {clvCal.beatClosePct?.toFixed(0)}% ({clvCal.beatCloseCount}/{clvCal.clvSampleCount})
                </span>
                {clvCal.noVigClvSampleCount > 0 && clvCal.meanNoVigClvPct !== null && (
                  <span className="mt-0.5 block text-[11px] text-[var(--ink-muted)]/85">
                    No-Vig SP: {clvCal.meanNoVigClvPct > 0 ? '+' : ''}
                    {clvCal.meanNoVigClvPct.toFixed(1)}% ({clvCal.noVigClvSampleCount})
                  </span>
                )}
              </>
            ) : (
              'Awaiting closing SP data'
            )}
          </div>
        </div>

        <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-3.5 sm:px-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            Log-Loss · Brier
          </div>
          <div className="font-display mt-1 text-3xl font-extrabold leading-none text-[var(--ink)] tabular-nums">
            {clvCal.logLoss !== null ? clvCal.logLoss.toFixed(3) : '—'}
          </div>
          <div className="mt-1.5 text-xs text-[var(--ink-muted)] tabular-nums">
            {clvCal.brier !== null ? (
              <>
                <span>
                  Brier {clvCal.brier.toFixed(3)} · {clvCal.calibrationSampleCount} races
                </span>
                {clvCal.pairedShadowCount > 0 && clvCal.logLossDelta !== null && (
                  <span className="mt-0.5 block text-[11px]">
                    vs. Legacy:{' '}
                    <strong
                      className={
                        clvCal.logLossDelta <= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }
                    >
                      {clvCal.logLossDelta > 0 ? '+' : ''}
                      {clvCal.logLossDelta.toFixed(3)}
                    </strong>{' '}
                    LL
                  </span>
                )}
              </>
            ) : (
              'Awaiting settled ratings'
            )}
          </div>
        </div>
      </div>

      {/* Clean Thin-Stroke Cumulative P/L Line Chart */}
      <div className="rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-[var(--ink)]">Cumulative Profit &amp; Loss</h2>
            <p className="text-xs text-[var(--ink-muted)]">Standardised $10 flat unit returns over time</p>
          </div>
          <span className="text-xs text-[var(--ink-muted)] tabular-nums">
            {stats.settledRaceCount} resulted race{stats.settledRaceCount === 1 ? '' : 's'}
          </span>
        </div>

        {stats.cumulative.length === 0 ? (
          <div className="py-12 text-center text-xs text-[var(--ink-muted)]">
            No settled bets match the current filters.
          </div>
        ) : (
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={stats.cumulative} margin={{ top: 6, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 3" stroke={chartPalette.grid} vertical={false} />
                <XAxis
                  dataKey="label"
                  tick={{ fill: chartPalette.axis, fontSize: 11 }}
                  axisLine={{ stroke: chartPalette.grid }}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: chartPalette.axis, fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v) => (Number(v) < 0 ? `-$${Math.abs(Number(v))}` : `$${v}`)}
                  width={56}
                />
                <ReferenceLine y={0} stroke={chartPalette.zero} strokeWidth={1} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: chartPalette.tooltipBg,
                    border: `1px solid ${chartPalette.tooltipBorder}`,
                    borderRadius: '6px',
                    fontSize: '12px',
                    color: chartPalette.tooltipText,
                    boxShadow: '0 4px 12px rgba(0, 0, 0, 0.16)',
                  }}
                  labelStyle={{ color: chartPalette.tooltipText, fontWeight: 600 }}
                  formatter={(value: number | string | Array<number | string>) => {
                    const num = typeof value === 'number' ? value : Number(value);
                    return Number.isFinite(num) ? fmtSignedDollar(num) : String(value);
                  }}
                />
                <Legend wrapperStyle={{ fontSize: '12px', paddingTop: '8px', color: chartPalette.axis }} />
                <Line
                  type="monotone"
                  dataKey="winAllCum"
                  name="Top Picks"
                  stroke={chartPalette.topPicks}
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 3.5, fill: chartPalette.topPicks }}
                />
                {!isLiveV12 && winOverlay && winOverlay.bets > 0 && (
                  <Line
                    type="monotone"
                    dataKey="winOverlayCum"
                    name="Legacy Overlays"
                    stroke={chartPalette.valuePlays}
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 3.5, fill: chartPalette.valuePlays }}
                  />
                )}
                {showTrackedExotics && (
                  <>
                    <Line
                      type="monotone"
                      dataKey="exactaCum"
                      name="Exacta"
                      stroke={chartPalette.exacta}
                      strokeWidth={1.5}
                      strokeDasharray="4 3"
                      dot={false}
                    />
                    <Line
                      type="monotone"
                      dataKey="trifectaCum"
                      name="Trifecta"
                      stroke={chartPalette.trifecta}
                      strokeWidth={1.5}
                      strokeDasharray="4 3"
                      dot={false}
                    />
                  </>
                )}
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      {/* Play Type Summary Table */}
      <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        <div className="flex items-center justify-between border-b border-[var(--hairline)] px-4 py-3">
          <h2 className="text-sm font-bold text-[var(--ink)]">Summary by Play Type</h2>
          <span className="text-xs text-[var(--ink-muted)]">Flat $10 units</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--hairline)] bg-[var(--surface-band)] text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              <tr>
                <th className="px-4 py-2.5">Category</th>
                <th className="px-4 py-2.5 text-right">Bets</th>
                <th className="px-4 py-2.5 text-right">Wins</th>
                <th className="px-4 py-2.5 text-right">Strike Rate</th>
                <th className="px-4 py-2.5 text-right">Staked</th>
                <th className="px-4 py-2.5 text-right">Return</th>
                <th className="px-4 py-2.5 text-right">Net P/L</th>
                <th className="px-4 py-2.5 text-right">POT</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--hairline)] tabular-nums">
              {visibleCategories.map((c) => (
                <tr key={c.key} className="hover:bg-[var(--surface-subtle)]">
                  <td className="whitespace-nowrap px-4 py-2.5 font-semibold text-[var(--ink)]">
                    {PLAIN_CATEGORY_LABELS[c.key] || c.label}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[var(--ink-muted)]">{c.bets}</td>
                  <td className="px-4 py-2.5 text-right text-[var(--ink-muted)]">{c.wins}</td>
                  <td className="px-4 py-2.5 text-right text-[var(--ink-muted)]">
                    {c.bets > 0 ? `${c.strikeRatePct.toFixed(1)}%` : '—'}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[var(--ink-muted)]">${c.totalStaked.toFixed(2)}</td>
                  <td className="px-4 py-2.5 text-right text-[var(--ink)]">${c.totalReturn.toFixed(2)}</td>
                  <td
                    className={`px-4 py-2.5 text-right font-semibold ${
                      c.bets <= 0
                        ? 'text-[var(--ink-muted)]'
                        : c.netProfit > 0
                        ? 'text-[var(--pos)]'
                        : c.netProfit < 0
                        ? 'text-[var(--neg)]'
                        : 'text-[var(--ink-muted)]'
                    }`}
                  >
                    {fmtSignedDollar(c.netProfit)}
                  </td>
                  <td
                    className={`px-4 py-2.5 text-right ${
                      c.bets <= 0
                        ? 'font-medium text-[var(--ink-muted)]'
                        : c.potPct > 0
                        ? 'font-bold text-[var(--pos)]'
                        : c.potPct < 0
                        ? 'font-bold text-[var(--neg)]'
                        : 'font-bold text-[var(--ink-muted)]'
                    }`}
                  >
                    {c.bets > 0 ? `${c.potPct > 0 ? '+' : ''}${c.potPct.toFixed(1)}%` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Sortable Results Ledger Table */}
      <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
        <div className="border-b border-[var(--hairline)] px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-[var(--ink)]">Results Ledger</h2>
              <p className="text-xs text-[var(--ink-muted)]">
                Click any row to view ticket details or enter actual dividend overrides.
              </p>
            </div>
            {Object.keys(overrides).length > 0 && (
              <button
                type="button"
                onClick={resetAllOverrides}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--ink-muted)] hover:text-[var(--ink)]"
              >
                <RotateCcw className="h-3.5 w-3.5" /> Reset Overrides ({Object.keys(overrides).length})
              </button>
            )}
          </div>

          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {visibleLedgerFilters.map((bf) => (
                <button
                  key={bf.key}
                  type="button"
                  onClick={() => setLedgerBetFilter(bf.key)}
                  className={`rounded-md border px-2.5 py-1 text-xs font-semibold transition ${
                    ledgerBetFilter === bf.key
                      ? 'border-[var(--brand-petrol-btn)] bg-[var(--brand-petrol-btn)] text-white'
                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  {bf.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => setWonOnly((v) => !v)}
              className={`rounded-md border px-2.5 py-1 text-xs font-semibold transition ${
                wonOnly
                  ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                  : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              Winners Only
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--hairline)] bg-[var(--surface-band)] text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              <tr>
                <th className="whitespace-nowrap px-4 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort('date')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[var(--ink)]"
                  >
                    Date {renderSortIcon('date')}
                  </button>
                </th>
                <th className="whitespace-nowrap px-4 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort('track')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[var(--ink)]"
                  >
                    Track / Race {renderSortIcon('track')}
                  </button>
                </th>
                <th className="whitespace-nowrap px-4 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort('selection')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[var(--ink)]"
                  >
                    Selection {renderSortIcon('selection')}
                  </button>
                </th>
                <th className="whitespace-nowrap px-4 py-2.5">Outcomes</th>
                <th className="whitespace-nowrap px-4 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('odds')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[var(--ink)]"
                  >
                    Odds {renderSortIcon('odds')}
                  </button>
                </th>
                <th className="whitespace-nowrap px-4 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('net')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[var(--ink)]"
                  >
                    Net P/L {renderSortIcon('net')}
                  </button>
                </th>
                <th className="w-8 px-2 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--hairline)] tabular-nums">
              {sortedLedgerRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-xs text-[var(--ink-muted)]">
                    No settled bets match this filter.
                  </td>
                </tr>
              ) : (
                sortedLedgerRows.map(({ settlement: s, allBets, matchingBets, rowNet, primaryOdds }) => {
                  const isOpen = expandedRowId === s.settlement_id;
                  const ver = getSettlementModelVersion(s);

                  return (
                    <React.Fragment key={s.settlement_id}>
                      <tr
                        onClick={() => setExpandedRowId(isOpen ? null : s.settlement_id)}
                        className={`cursor-pointer transition hover:bg-[var(--surface-subtle)] ${
                          isOpen ? 'bg-[var(--surface-subtle)]' : ''
                        }`}
                      >
                        <td className="whitespace-nowrap px-4 py-2.5 text-[var(--ink-muted)]">
                          <div>{s.date}</div>
                          {modelView === 'all' && (
                            <span className="mt-0.5 inline-block rounded bg-[var(--market-pill)] px-1.5 py-0.5 text-[9px] font-semibold uppercase text-[var(--ink-muted)]">
                              {formatVersionBadge(ver)}
                            </span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5">
                          <div className="font-semibold text-[var(--ink)]">
                            {s.meeting_name} {s.kind === 'quaddie' ? 'Quaddie' : `R${s.race_number}`}
                          </div>
                          <div className="text-[11px] text-[var(--ink-muted)]">
                            {formatTrackCondition(s.track_condition)} · {s.distance_band}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5">
                          {s.kind === 'quaddie' && s.quaddie ? (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-mono font-semibold text-[var(--rated-text)]">
                                {s.quaddie.display}
                              </span>
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  s.quaddie.void || s.quaddie.status === 'VOID'
                                    ? 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                    : s.quaddie.won
                                    ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                }`}
                              >
                                {s.quaddie.void || s.quaddie.status === 'VOID'
                                  ? 'Void'
                                  : s.quaddie.won
                                  ? 'Won'
                                  : `${s.quaddie.legs_won ?? 0}/4`}
                              </span>
                            </div>
                          ) : s.win_all ? (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold text-[var(--ink)]">
                                #{s.win_all.runner_number} {s.win_all.runner_name}
                              </span>
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  s.win_all.void || s.win_all.scratched
                                    ? 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                    : s.win_all.won
                                    ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                    : 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                }`}
                              >
                                {s.win_all.won
                                  ? '1st'
                                  : formatOrdinal(s.win_all.finish_position, s.win_all.void, s.win_all.scratched)}
                              </span>
                            </div>
                          ) : s.win_skipped_reason ? (
                            <span className="rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                              {formatSkipLabel(s.win_skipped_reason)}
                            </span>
                          ) : (
                            <span className="text-[var(--ink-muted)]">—</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex flex-wrap gap-1">
                            {matchingBets.map((b) => {
                              const tagLabel = PLAIN_SHORT_TAGS[b.betKey] || b.shortTag;
                              const isWin = b.status === 'W';
                              const isVoid = b.status === 'VOID';
                              return (
                                <span
                                  key={b.betKey}
                                  className={`inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
                                    isWin
                                      ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                                      : isVoid
                                      ? 'border-[var(--hairline)] bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                      : b.betKey === 'win_overlay'
                                      ? 'border-[#E05A2B]/40 bg-[var(--value-tint)] text-[var(--brand-coral-text)]'
                                      : 'border-[var(--hairline)] bg-[var(--surface)] text-[var(--ink-muted)]'
                                  }`}
                                >
                                  <span>{tagLabel}</span>
                                  <span>{isWin ? 'W' : isVoid ? 'Void' : 'L'}</span>
                                  {b.isPartial && (
                                    <span className="text-[9px] text-[var(--brand-coral-text)]">
                                      ({fmtStakeDollar(b.stake)})
                                    </span>
                                  )}
                                  {b.hasOverride && (
                                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--rated-text)]" title="Override applied" />
                                  )}
                                </span>
                              );
                            })}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-semibold text-[var(--ink)]">
                          {primaryOdds > 0 ? `$${primaryOdds.toFixed(2)}` : '—'}
                        </td>
                        <td
                          className={`whitespace-nowrap px-4 py-2.5 text-right font-bold ${
                            rowNet > 0
                              ? 'text-[var(--pos)]'
                              : rowNet < 0
                              ? 'text-[var(--neg)]'
                              : 'text-[var(--ink-muted)]'
                          }`}
                        >
                          {fmtSignedDollar(rowNet)}
                        </td>
                        <td className="px-2 py-2.5 text-[var(--ink-muted)]">
                          {isOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                        </td>
                      </tr>

                      {isOpen && (
                        <tr>
                          <td colSpan={7} className="bg-[var(--surface-band)] px-4 py-3">
                            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                              <span className="font-semibold text-[var(--ink)]">
                                Ticket Details &amp; Dividend Overrides — {s.meeting_name}{' '}
                                {s.kind === 'quaddie' ? 'Quaddie' : `R${s.race_number}`}
                              </span>
                              {s.top4_order && s.top4_order.length > 0 && (
                                <span className="text-[11px] text-[var(--ink-muted)]">
                                  Official Top 4:{' '}
                                  <strong className="text-[var(--ink)]">{s.top4_order.join(' - ')}</strong>
                                </span>
                              )}
                            </div>

                            <div className="divide-y divide-[var(--hairline)] rounded-md border border-[var(--hairline)] bg-[var(--surface)]">
                              {allBets.map((b) => (
                                <div
                                  key={b.betKey}
                                  className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5 text-xs"
                                >
                                  <div className="min-w-0">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="font-semibold text-[var(--ink)]">
                                        {PLAIN_CATEGORY_LABELS[b.betKey] || b.label}
                                      </span>
                                      <span
                                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                          b.status === 'W'
                                            ? 'bg-[var(--pos-bg)] text-[var(--pos)]'
                                            : 'bg-[var(--market-pill)] text-[var(--ink-muted)]'
                                        }`}
                                      >
                                        {b.status === 'W' ? 'Won' : b.status === 'VOID' ? 'Void' : 'Lost'}
                                      </span>
                                      {b.isPartial && (
                                        <span className="rounded border border-[#E05A2B]/40 bg-[var(--value-tint)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--brand-coral-text)]">
                                          Partial Refund
                                        </span>
                                      )}
                                      {b.hasSubstitutions && (
                                        <span className="rounded border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--tag-stewards-text)]">
                                          Sub Applied
                                        </span>
                                      )}
                                    </div>
                                    <div className="mt-0.5 font-mono text-[11px] text-[var(--ink-muted)]">
                                      {renderComboWithScratchings(b.comboText, b.scratchedRunners)}
                                    </div>
                                    {b.subText && (
                                      <div className="mt-0.5 text-[10px] text-[var(--ink-muted)]">
                                        {b.subText.replace(/\s*\(raw Harville[^)]*\)/gi, '')}
                                      </div>
                                    )}
                                  </div>

                                  <div className="flex flex-wrap items-center gap-3">
                                    <div className="text-right text-[11px] text-[var(--ink-muted)]">
                                      Stake {fmtStakeDollar(b.stake)}
                                      {b.isPartial && b.refund ? ` (+$${b.refund.toFixed(2)} ref)` : ''} →{' '}
                                      <strong className="text-[var(--ink)]">${b.effectiveReturn.toFixed(2)}</strong>{' '}
                                      <span
                                        className={
                                          b.profit > 0
                                            ? 'font-semibold text-[var(--pos)]'
                                            : b.profit < 0
                                            ? 'font-semibold text-[var(--neg)]'
                                            : ''
                                        }
                                      >
                                        ({fmtSignedDollar(b.profit)})
                                      </span>
                                    </div>

                                    {b.status !== 'VOID' && b.betKey !== 'win_overlay' && (
                                      <div className="flex items-center gap-1">
                                        <span className="text-[10px] text-[var(--ink-muted)]">
                                          {b.isFlexi ? 'Div $' : 'Odds $'}
                                        </span>
                                        <input
                                          type="number"
                                          step={b.isFlexi ? '0.5' : '0.05'}
                                          placeholder={b.officialOdds ? b.officialOdds.toFixed(2) : 'Override'}
                                          value={overrides[b.overrideKey] ?? ''}
                                          onClick={(e) => e.stopPropagation()}
                                          onChange={(e) => updateOverrideByKey(b.overrideKey, e.target.value)}
                                          className="w-20 rounded border border-[var(--hairline)] bg-[var(--input-bg)] px-2 py-0.5 text-right text-[11px] text-[var(--ink)] tabular-nums focus:border-[var(--rated-border)] focus:outline-none"
                                        />
                                      </div>
                                    )}
                                  </div>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Quiet Collapsible State Breakdown (lazy-loads auditRaces only when expanded) */}
      {stateBreakdown.length > 0 && (
        <div className="overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]">
          <button
            type="button"
            onClick={() => {
              const next = !showTrackBreakdown;
              setShowTrackBreakdown(next);
              if (next) onRequestAuditRaces?.();
            }}
            className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold text-[var(--ink)] hover:bg-[var(--surface-subtle)]"
          >
            <span>Performance by State ({stateBreakdown.length})</span>
            <span className="inline-flex items-center gap-1.5 text-[var(--ink-muted)]">
              {showTrackBreakdown && loadingAuditRaces && auditRaces.length === 0 && (
                <span className="text-[11px] font-normal text-[var(--ink-muted)]">Syncing…</span>
              )}
              {showTrackBreakdown ? 'Hide' : 'Show'}
              {showTrackBreakdown ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </span>
          </button>

          {showTrackBreakdown && (
            <div className="overflow-x-auto border-t border-[var(--hairline)]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[var(--hairline)] bg-[var(--surface-band)] text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  <tr>
                    <th className="px-4 py-2">State</th>
                    <th className="px-4 py-2 text-right">Races</th>
                    <th className="px-4 py-2 text-right">Top Picks POT</th>
                    {!isLiveV12 && <th className="px-4 py-2 text-right">Legacy Overlays POT</th>}
                    {showTrackedExotics && (
                      <>
                        <th className="px-4 py-2 text-right">Exacta POT</th>
                        <th className="px-4 py-2 text-right">Trifecta POT</th>
                      </>
                    )}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--hairline)] tabular-nums">
                  {stateBreakdown.map((row) => (
                    <tr key={row.state} className="hover:bg-[var(--surface-subtle)]">
                      <td className="px-4 py-2 font-bold text-[var(--ink)]">{row.state}</td>
                      <td className="px-4 py-2 text-right text-[var(--ink-muted)]">{row.raceCount}</td>
                      <td className="px-4 py-2 text-right">{renderStateMetricCell(row.winAll)}</td>
                      {!isLiveV12 && (
                        <td className="px-4 py-2 text-right">{renderStateMetricCell(row.winOverlay)}</td>
                      )}
                      {showTrackedExotics && (
                        <>
                          <td className="px-4 py-2 text-right">{renderStateMetricCell(row.exacta)}</td>
                          <td className="px-4 py-2 text-right">{renderStateMetricCell(row.trifecta)}</td>
                        </>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
