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

interface Props {
  settlements: SettlementDoc[];
  auditMeetings?: MeetingDoc[];
  auditRaces?: RaceDoc[];
  selectedDate?: string;
  loading?: boolean;
  onOpenRatingsHelp?: () => void;
}

const CORE_BET_KEY_SET = new Set<string>(CORE_PROFITABLE_CATEGORIES);
const RETIRED_SRM_KEY_SET = new Set<string>(RETIRED_SRM_CATEGORIES);
const V12_WITH_PASSIVE_CATEGORIES = [...CORE_PROFITABLE_CATEGORIES, ...PASSIVE_SHADOW_CATEGORIES];

const LEDGER_BET_FILTERS: { key: string; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'win_all', label: 'Top Picks' },
  { key: 'win_overlay', label: 'Value Plays' },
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
            {legIdx > 0 && <span className="text-[#52646D]"> / </span>}
            {leg.split(',').map((tok, tokIdx) => {
              const clean = tok.trim();
              const isScr = scrSet.has(clean);
              return (
                <React.Fragment key={tokIdx}>
                  {tokIdx > 0 && ','}
                  {isScr ? (
                    <span title={`#${clean} Scratched`} className="text-[#C0392B] line-through">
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
          className="rounded border border-[#C0392B]/25 bg-[#FEF2F2] px-1 py-0.5 font-sans text-[9px] font-semibold text-[#C0392B]"
        >
          #{rn} Scr
        </span>
      ))}
    </span>
  );
}

function renderStateMetricCell(metric: StateBetMetric) {
  if (metric.bets <= 0) {
    return <span className="text-[#52646D]/60">—</span>;
  }
  return (
    <span className={`font-semibold tabular-nums ${metric.potPct >= 0 ? 'text-[#147D55]' : 'text-[#C0392B]'}`}>
      {metric.potPct >= 0 ? '+' : ''}
      {metric.potPct.toFixed(1)}%{' '}
      <span className="font-normal text-[#52646D]">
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

  // Default to Live Picks (v1.2) whenever Live Picks exist; fall back cleanly to All only if none exist (e.g. demo data)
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

  const allowedCategoryKeys = useMemo(() => {
    if (modelView === 'v1.2' || coreOnly) {
      return showTrackedExotics ? V12_WITH_PASSIVE_CATEGORIES : CORE_PROFITABLE_CATEGORIES;
    }
    return showTrackedExotics
      ? undefined
      : [...CORE_PROFITABLE_CATEGORIES, ...RETIRED_SRM_CATEGORIES];
  }, [coreOnly, showTrackedExotics, modelView]);

  const allowedCategorySet = useMemo(
    () => (allowedCategoryKeys ? new Set<string>(allowedCategoryKeys) : null),
    [allowedCategoryKeys]
  );

  const stats = useMemo(
    () => computeProfitability(filtered, overrides, selectedCombinedKeys, allowedCategoryKeys, auditRaces),
    [filtered, overrides, selectedCombinedKeys, allowedCategoryKeys, auditRaces]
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

  const winOverlay = stats.categories.find((c) => c.key === 'win_overlay');
  const totalPending = overallAudit.missingRaces.length + overallAudit.missingQuaddies.length;

  const renderSortIcon = (col: SortColumn) => {
    if (sortCol !== col) return <ArrowUpDown className="ml-1 inline h-3 w-3 opacity-45" />;
    return sortDir === 'asc' ? (
      <ArrowUp className="ml-1 inline h-3 w-3 text-[#0D3B4C]" />
    ) : (
      <ArrowDown className="ml-1 inline h-3 w-3 text-[#0D3B4C]" />
    );
  };

  if (!loading && settlements.length === 0) {
    return (
      <div className="rounded-lg border border-[#DDE4E9] bg-white px-6 py-12 text-center">
        <h2 className="text-base font-bold text-[#112027]">No Settled Results Yet</h2>
        <p className="mx-auto mt-1.5 max-w-md text-xs text-[#52646D]">
          Results populate automatically after each race finishes and official dividends are posted.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Compact Top Filter Bar */}
      <div className="rounded-lg border border-[#DDE4E9] bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2.5">
            {/* Main Tracks vs All Toggle */}
            <div className="inline-flex rounded-md border border-[#DDE4E9] bg-[#F2F5F7] p-0.5 text-xs">
              <button
                type="button"
                onClick={() => applyCoreOnlyScope(true)}
                className={`rounded px-3 py-1 font-semibold transition ${
                  coreOnly ? 'bg-[#0D3B4C] text-white' : 'text-[#52646D] hover:text-[#112027]'
                }`}
              >
                Main Tracks
              </button>
              <button
                type="button"
                onClick={() => applyCoreOnlyScope(false)}
                className={`rounded px-3 py-1 font-semibold transition ${
                  !coreOnly ? 'bg-[#0D3B4C] text-white' : 'text-[#52646D] hover:text-[#112027]'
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
              className="rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs font-medium text-[#112027] tabular-nums focus:border-[#0D3B4C] focus:outline-none"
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
              className="rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs font-medium text-[#112027] focus:border-[#0D3B4C] focus:outline-none"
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
              <label htmlFor="history-version-select" className="text-[11px] font-medium text-[#52646D]">
                History
              </label>
              <select
                id="history-version-select"
                value={modelView}
                onChange={(e) => handleSelectModelView(e.target.value as ModelVersionView)}
                className="rounded-md border border-[#DDE4E9] bg-[#F2F5F7] px-2.5 py-1.5 text-xs font-semibold text-[#112027] focus:border-[#0D3B4C] focus:bg-white focus:outline-none"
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
                  ? 'border-[#0D3B4C] bg-[#0D3B4C]/5 text-[#0D3B4C]'
                  : 'border-[#DDE4E9] bg-white text-[#52646D] hover:text-[#112027]'
              }`}
            >
              <span>Tracked Exotics</span>
              <span
                className={`h-2 w-2 rounded-full ${
                  showTrackedExotics ? 'bg-[#E05A2B]' : 'bg-[#CBD5DC]'
                }`}
              />
            </button>

            <button
              type="button"
              onClick={() => setShowMoreFilters((v) => !v)}
              className="inline-flex items-center gap-1 rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs font-medium text-[#52646D] hover:text-[#112027]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              <span>Filters</span>
            </button>
          </div>
        </div>

        {/* Quiet Context Sub-Line */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#DDE4E9] bg-[#F2F5F7]/50 px-4 py-2 text-[11px] text-[#52646D]">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              <strong className="font-semibold text-[#112027]">
                {coreOnly ? 'Main Tracks' : 'All Tracks'}
              </strong>{' '}
              ({coreOnly ? 'VIC, NSW, QLD, WA, SA' : 'All 8 AU states'}) · Flat{' '}
              <span className="tabular-nums font-medium text-[#112027]">$10</span> units
            </span>
            {headToHead.racesCount > 0 && modelView === 'v1.2' && (
              <span className="tabular-nums">
                vs Legacy baseline ({headToHead.racesCount} races):{' '}
                <strong className={headToHead.v11WinPotPct >= 0 ? 'text-[#147D55]' : 'text-[#C0392B]'}>
                  {headToHead.v11WinPotPct >= 0 ? '+' : ''}
                  {headToHead.v11WinPotPct.toFixed(1)}%
                </strong>{' '}
                vs{' '}
                <strong className={headToHead.v10WinPotPct >= 0 ? 'text-[#147D55]' : 'text-[#C0392B]'}>
                  {headToHead.v10WinPotPct >= 0 ? '+' : ''}
                  {headToHead.v10WinPotPct.toFixed(1)}%
                </strong>
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 tabular-nums">
            <span>
              {overallAudit.trackedSettled}/{overallAudit.trackedFinished} settled
              {totalPending > 0 ? ` · ${totalPending} pending` : ''}
            </span>
            {onOpenRatingsHelp && (
              <button
                type="button"
                onClick={onOpenRatingsHelp}
                className="font-medium text-[#0D3B4C] underline-offset-2 hover:underline"
              >
                How ratings work
              </button>
            )}
          </div>
        </div>

        {/* Expandable Secondary Filters */}
        {showMoreFilters && (
          <div className="space-y-3 border-t border-[#DDE4E9] px-4 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-[11px] font-semibold text-[#52646D]">States</span>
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
                      ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                      : 'border-[#DDE4E9] bg-white text-[#52646D] hover:text-[#112027]'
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
                          ? 'border-[#0D3B4C] bg-[#0D3B4C]/10 text-[#0D3B4C]'
                          : 'border-[#DDE4E9] bg-white text-[#52646D] hover:text-[#112027]'
                      }`}
                    >
                      {st}
                    </button>
                  );
                })}
              </div>

              <div className="inline-flex items-center gap-1 rounded-md border border-[#DDE4E9] bg-[#F2F5F7] p-0.5 text-[11px]">
                {ROLLING_WINDOW_OPTIONS.map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setRollingWindow(opt.key)}
                    className={`rounded px-2 py-0.5 font-semibold transition ${
                      rollingWindow === opt.key
                        ? 'bg-[#0D3B4C] text-white'
                        : 'text-[#52646D] hover:text-[#112027]'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[#52646D]">Surface</label>
                <select
                  value={filters.trackCondition}
                  onChange={(e) => setFilters({ ...filters, trackCondition: e.target.value })}
                  className="w-full rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs text-[#112027] focus:border-[#0D3B4C] focus:outline-none"
                >
                  {['All', 'Firm', 'Good', 'Soft', 'Heavy', 'Synthetic'].map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[#52646D]">Distance</label>
                <select
                  value={filters.distanceBand}
                  onChange={(e) => setFilters({ ...filters, distanceBand: e.target.value })}
                  className="w-full rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs text-[#112027] focus:border-[#0D3B4C] focus:outline-none"
                >
                  <option value="All">All Distances</option>
                  <option value="Sprint">Sprint (≤1200m)</option>
                  <option value="Middle">Middle (1201–1600m)</option>
                  <option value="Staying">Staying (&gt;1600m)</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[#52646D]">Market Move</label>
                <select
                  value={filters.flucDirection}
                  onChange={(e) => setFilters({ ...filters, flucDirection: e.target.value })}
                  className="w-full rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs text-[#112027] focus:border-[#0D3B4C] focus:outline-none"
                >
                  {['All', 'Firmer', 'Steady', 'Drifter'].map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-[#52646D]">Track Class</label>
                <select
                  value={filters.tier}
                  onChange={(e) => setFilters({ ...filters, tier: e.target.value })}
                  className="w-full rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1.5 text-xs text-[#112027] focus:border-[#0D3B4C] focus:outline-none"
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

      {/* 4 Calm Broker-Style KPI Tiles: Bets · Strike Rate · Net P/L · POT */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-lg border border-[#DDE4E9] bg-white px-4 py-3.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">Bets</div>
          <div className="font-display mt-1 text-3xl font-extrabold leading-none text-[#112027] tabular-nums">
            {stats.overall.bets}
          </div>
          <div className="mt-1.5 text-xs text-[#52646D] tabular-nums">
            {winOverlay ? `${winOverlay.bets} Value Play${winOverlay.bets === 1 ? '' : 's'}` : 'Top Picks'}
          </div>
        </div>

        <div className="rounded-lg border border-[#DDE4E9] bg-white px-4 py-3.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">Strike Rate</div>
          <div className="font-display mt-1 text-3xl font-extrabold leading-none text-[#112027] tabular-nums">
            {stats.overall.strikeRatePct.toFixed(1)}%
          </div>
          <div className="mt-1.5 text-xs text-[#52646D] tabular-nums">
            {stats.overall.wins} / {stats.overall.bets} won
          </div>
        </div>

        <div className="rounded-lg border border-[#DDE4E9] bg-white px-4 py-3.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">Net P/L</div>
          <div
            className={`font-display mt-1 text-3xl font-extrabold leading-none tabular-nums ${
              stats.overall.netProfit > 0
                ? 'text-[#147D55]'
                : stats.overall.netProfit < 0
                ? 'text-[#C0392B]'
                : 'text-[#112027]'
            }`}
          >
            {fmtSignedDollar(stats.overall.netProfit)}
          </div>
          <div className="mt-1.5 text-xs text-[#52646D] tabular-nums">
            Staked {fmtStakeDollar(stats.overall.totalStaked)} · Ret ${stats.overall.totalReturn.toFixed(2)}
          </div>
        </div>

        <div className="rounded-lg border border-[#DDE4E9] bg-white px-4 py-3.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">POT</div>
          <div
            className={`font-display mt-1 text-3xl font-extrabold leading-none tabular-nums ${
              stats.overall.potPct > 0
                ? 'text-[#147D55]'
                : stats.overall.potPct < 0
                ? 'text-[#C0392B]'
                : 'text-[#112027]'
            }`}
          >
            {stats.overall.potPct > 0 ? '+' : ''}
            {stats.overall.potPct.toFixed(1)}%
          </div>
          <div className="mt-1.5 text-xs text-[#52646D] tabular-nums">
            Value Plays:{' '}
            <strong
              className={
                (winOverlay?.potPct || 0) >= 0 ? 'text-[#147D55]' : 'text-[#C0392B]'
              }
            >
              {(winOverlay?.potPct || 0) > 0 ? '+' : ''}
              {(winOverlay?.potPct || 0).toFixed(1)}%
            </strong>
          </div>
        </div>
      </div>

      {/* Clean Thin-Stroke Cumulative P/L Line Chart */}
      <div className="rounded-lg border border-[#DDE4E9] bg-white p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-[#112027]">Cumulative Profit &amp; Loss</h2>
            <p className="text-xs text-[#52646D]">Standardised $10 flat unit returns over time</p>
          </div>
          <span className="text-xs text-[#52646D] tabular-nums">
            {stats.settledRaceCount} resulted race{stats.settledRaceCount === 1 ? '' : 's'}
          </span>
        </div>

        {stats.cumulative.length === 0 ? (
          <div className="py-12 text-center text-xs text-[#52646D]">
            No settled bets match the current filters.
          </div>
        ) : (
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={stats.cumulative} margin={{ top: 6, right: 12, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 3" stroke="#DDE4E9" vertical={false} />
                <XAxis
                  dataKey="label"
                  tick={{ fill: '#52646D', fontSize: 11 }}
                  axisLine={{ stroke: '#DDE4E9' }}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: '#52646D', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v) => `$${v}`}
                  width={54}
                />
                <ReferenceLine y={0} stroke="#CBD5DC" strokeWidth={1} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#FFFFFF',
                    border: '1px solid #DDE4E9',
                    borderRadius: '6px',
                    fontSize: '12px',
                    color: '#112027',
                    boxShadow: '0 4px 12px rgba(17, 32, 39, 0.08)',
                  }}
                  formatter={(value: number | string | Array<number | string>) => {
                    const num = typeof value === 'number' ? value : Number(value);
                    return Number.isFinite(num) ? fmtSignedDollar(num) : String(value);
                  }}
                />
                <Legend wrapperStyle={{ fontSize: '12px', paddingTop: '8px' }} />
                <Line
                  type="monotone"
                  dataKey="winAllCum"
                  name="Top Picks"
                  stroke="#0D3B4C"
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 3.5, fill: '#0D3B4C' }}
                />
                <Line
                  type="monotone"
                  dataKey="winOverlayCum"
                  name="Value Plays"
                  stroke="#E05A2B"
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 3.5, fill: '#E05A2B' }}
                />
                {showTrackedExotics && (
                  <>
                    <Line
                      type="monotone"
                      dataKey="exactaCum"
                      name="Exacta"
                      stroke="#147D55"
                      strokeWidth={1.5}
                      strokeDasharray="4 3"
                      dot={false}
                    />
                    <Line
                      type="monotone"
                      dataKey="trifectaCum"
                      name="Trifecta"
                      stroke="#64748B"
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
      <div className="overflow-hidden rounded-lg border border-[#DDE4E9] bg-white">
        <div className="flex items-center justify-between border-b border-[#DDE4E9] px-4 py-3">
          <h2 className="text-sm font-bold text-[#112027]">Summary by Play Type</h2>
          <span className="text-xs text-[#52646D]">Flat $10 units</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[#DDE4E9] bg-[#F2F5F7]/70 text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">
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
            <tbody className="divide-y divide-[#DDE4E9] tabular-nums">
              {stats.categories.map((c) => (
                <tr key={c.key} className="hover:bg-[#F7FAFC]">
                  <td className="px-4 py-2.5 font-semibold text-[#112027]">
                    {PLAIN_CATEGORY_LABELS[c.key] || c.label}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#52646D]">{c.bets}</td>
                  <td className="px-4 py-2.5 text-right text-[#52646D]">{c.wins}</td>
                  <td className="px-4 py-2.5 text-right text-[#52646D]">{c.strikeRatePct.toFixed(1)}%</td>
                  <td className="px-4 py-2.5 text-right text-[#52646D]">${c.totalStaked.toFixed(2)}</td>
                  <td className="px-4 py-2.5 text-right text-[#112027]">${c.totalReturn.toFixed(2)}</td>
                  <td
                    className={`px-4 py-2.5 text-right font-semibold ${
                      c.netProfit > 0 ? 'text-[#147D55]' : c.netProfit < 0 ? 'text-[#C0392B]' : 'text-[#52646D]'
                    }`}
                  >
                    {fmtSignedDollar(c.netProfit)}
                  </td>
                  <td
                    className={`px-4 py-2.5 text-right font-bold ${
                      c.potPct > 0 ? 'text-[#147D55]' : c.potPct < 0 ? 'text-[#C0392B]' : 'text-[#52646D]'
                    }`}
                  >
                    {c.potPct > 0 ? '+' : ''}
                    {c.potPct.toFixed(1)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Sortable Results Ledger Table */}
      <div className="overflow-hidden rounded-lg border border-[#DDE4E9] bg-white">
        <div className="border-b border-[#DDE4E9] px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-[#112027]">Results Ledger</h2>
              <p className="text-xs text-[#52646D]">
                Click any row to view ticket details or enter actual dividend overrides.
              </p>
            </div>
            {Object.keys(overrides).length > 0 && (
              <button
                type="button"
                onClick={resetAllOverrides}
                className="inline-flex items-center gap-1 rounded-md border border-[#DDE4E9] bg-white px-2.5 py-1 text-xs font-medium text-[#52646D] hover:text-[#112027]"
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
                      ? 'border-[#0D3B4C] bg-[#0D3B4C] text-white'
                      : 'border-[#DDE4E9] bg-white text-[#52646D] hover:text-[#112027]'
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
                  ? 'border-[#147D55] bg-[#ECFDF5] text-[#147D55]'
                  : 'border-[#DDE4E9] bg-white text-[#52646D] hover:text-[#112027]'
              }`}
            >
              Winners Only
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[#DDE4E9] bg-[#F2F5F7]/70 text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">
              <tr>
                <th className="px-4 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort('date')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[#112027]"
                  >
                    Date {renderSortIcon('date')}
                  </button>
                </th>
                <th className="px-4 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort('track')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[#112027]"
                  >
                    Track / Race {renderSortIcon('track')}
                  </button>
                </th>
                <th className="px-4 py-2.5">
                  <button
                    type="button"
                    onClick={() => toggleSort('selection')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[#112027]"
                  >
                    Selection {renderSortIcon('selection')}
                  </button>
                </th>
                <th className="px-4 py-2.5">Outcomes</th>
                <th className="px-4 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('odds')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[#112027]"
                  >
                    Odds {renderSortIcon('odds')}
                  </button>
                </th>
                <th className="px-4 py-2.5 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('net')}
                    className="inline-flex items-center uppercase tracking-wider hover:text-[#112027]"
                  >
                    Net P/L {renderSortIcon('net')}
                  </button>
                </th>
                <th className="w-8 px-2 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-[#DDE4E9] tabular-nums">
              {sortedLedgerRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-xs text-[#52646D]">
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
                        className={`cursor-pointer transition hover:bg-[#F7FAFC] ${
                          isOpen ? 'bg-[#F7FAFC]' : ''
                        }`}
                      >
                        <td className="whitespace-nowrap px-4 py-2.5 text-[#52646D]">
                          <div>{s.date}</div>
                          {modelView === 'all' && (
                            <span className="mt-0.5 inline-block rounded bg-[#EEF2F4] px-1.5 py-0.5 text-[9px] font-semibold uppercase text-[#52646D]">
                              {formatVersionBadge(ver)}
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="font-semibold text-[#112027]">
                            {s.meeting_name} {s.kind === 'quaddie' ? 'Quaddie' : `R${s.race_number}`}
                          </div>
                          <div className="text-[11px] text-[#52646D]">
                            {formatTrackCondition(s.track_condition)} · {s.distance_band}
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          {s.kind === 'quaddie' && s.quaddie ? (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-mono font-semibold text-[#0D3B4C]">
                                {s.quaddie.display}
                              </span>
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  s.quaddie.void || s.quaddie.status === 'VOID'
                                    ? 'bg-[#EEF2F4] text-[#52646D]'
                                    : s.quaddie.won
                                    ? 'bg-[#ECFDF5] text-[#147D55]'
                                    : 'bg-[#EEF2F4] text-[#52646D]'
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
                              <span className="font-semibold text-[#112027]">
                                #{s.win_all.runner_number} {s.win_all.runner_name}
                              </span>
                              <span
                                className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                  s.win_all.void || s.win_all.scratched
                                    ? 'bg-[#EEF2F4] text-[#52646D]'
                                    : s.win_all.won
                                    ? 'bg-[#ECFDF5] text-[#147D55]'
                                    : 'bg-[#EEF2F4] text-[#52646D]'
                                }`}
                              >
                                {s.win_all.won
                                  ? '1st'
                                  : formatOrdinal(s.win_all.finish_position, s.win_all.void, s.win_all.scratched)}
                              </span>
                            </div>
                          ) : s.win_skipped_reason ? (
                            <span className="rounded border border-[#DDE4E9] bg-[#EEF2F4] px-1.5 py-0.5 text-[10px] font-semibold text-[#52646D]">
                              {formatSkipLabel(s.win_skipped_reason)}
                            </span>
                          ) : (
                            <span className="text-[#52646D]">—</span>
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
                                  className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
                                    isWin
                                      ? 'border-[#147D55]/30 bg-[#ECFDF5] text-[#147D55]'
                                      : isVoid
                                      ? 'border-[#DDE4E9] bg-[#EEF2F4] text-[#52646D]'
                                      : b.betKey === 'win_overlay'
                                      ? 'border-[#E05A2B]/35 bg-[#FFF2EC] text-[#C2461B]'
                                      : 'border-[#DDE4E9] bg-white text-[#52646D]'
                                  }`}
                                >
                                  <span>{tagLabel}</span>
                                  <span>{isWin ? 'W' : isVoid ? 'Void' : 'L'}</span>
                                  {b.isPartial && (
                                    <span className="text-[9px] text-[#C2461B]">
                                      ({fmtStakeDollar(b.stake)})
                                    </span>
                                  )}
                                  {b.hasOverride && (
                                    <span className="h-1.5 w-1.5 rounded-full bg-[#0D3B4C]" title="Override applied" />
                                  )}
                                </span>
                              );
                            })}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-semibold text-[#112027]">
                          {primaryOdds > 0 ? `$${primaryOdds.toFixed(2)}` : '—'}
                        </td>
                        <td
                          className={`whitespace-nowrap px-4 py-2.5 text-right font-bold ${
                            rowNet > 0 ? 'text-[#147D55]' : rowNet < 0 ? 'text-[#C0392B]' : 'text-[#52646D]'
                          }`}
                        >
                          {fmtSignedDollar(rowNet)}
                        </td>
                        <td className="px-2 py-2.5 text-[#52646D]">
                          {isOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                        </td>
                      </tr>

                      {isOpen && (
                        <tr>
                          <td colSpan={7} className="bg-[#F2F5F7]/70 px-4 py-3">
                            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                              <span className="font-semibold text-[#112027]">
                                Ticket Details &amp; Dividend Overrides — {s.meeting_name}{' '}
                                {s.kind === 'quaddie' ? 'Quaddie' : `R${s.race_number}`}
                              </span>
                              {s.top4_order && s.top4_order.length > 0 && (
                                <span className="text-[11px] text-[#52646D]">
                                  Official Top 4:{' '}
                                  <strong className="text-[#112027]">{s.top4_order.join(' - ')}</strong>
                                </span>
                              )}
                            </div>

                            <div className="divide-y divide-[#DDE4E9] rounded-md border border-[#DDE4E9] bg-white">
                              {allBets.map((b) => (
                                <div
                                  key={b.betKey}
                                  className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5 text-xs"
                                >
                                  <div className="min-w-0">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="font-semibold text-[#112027]">
                                        {PLAIN_CATEGORY_LABELS[b.betKey] || b.label}
                                      </span>
                                      <span
                                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                          b.status === 'W'
                                            ? 'bg-[#ECFDF5] text-[#147D55]'
                                            : b.status === 'VOID'
                                            ? 'bg-[#EEF2F4] text-[#52646D]'
                                            : 'bg-[#EEF2F4] text-[#52646D]'
                                        }`}
                                      >
                                        {b.status === 'W' ? 'Won' : b.status === 'VOID' ? 'Void' : 'Lost'}
                                      </span>
                                      {b.isPartial && (
                                        <span className="rounded border border-[#E05A2B]/35 bg-[#FFF2EC] px-1.5 py-0.5 text-[10px] font-semibold text-[#C2461B]">
                                          Partial Refund
                                        </span>
                                      )}
                                      {b.hasSubstitutions && (
                                        <span className="rounded border border-[#0D3B4C]/25 bg-[#F2F5F7] px-1.5 py-0.5 text-[10px] font-semibold text-[#0D3B4C]">
                                          Sub Applied
                                        </span>
                                      )}
                                    </div>
                                    <div className="mt-0.5 font-mono text-[11px] text-[#52646D]">
                                      {renderComboWithScratchings(b.comboText, b.scratchedRunners)}
                                    </div>
                                    {b.subText && (
                                      <div className="mt-0.5 text-[10px] text-[#52646D]">{b.subText}</div>
                                    )}
                                  </div>

                                  <div className="flex flex-wrap items-center gap-3">
                                    <div className="text-right text-[11px] text-[#52646D]">
                                      Stake {fmtStakeDollar(b.stake)}
                                      {b.isPartial && b.refund ? ` (+$${b.refund.toFixed(2)} ref)` : ''} →{' '}
                                      <strong className="text-[#112027]">${b.effectiveReturn.toFixed(2)}</strong>{' '}
                                      <span
                                        className={
                                          b.profit > 0
                                            ? 'font-semibold text-[#147D55]'
                                            : b.profit < 0
                                            ? 'font-semibold text-[#C0392B]'
                                            : ''
                                        }
                                      >
                                        ({fmtSignedDollar(b.profit)})
                                      </span>
                                    </div>

                                    {b.status !== 'VOID' && b.betKey !== 'win_overlay' && (
                                      <div className="flex items-center gap-1">
                                        <span className="text-[10px] text-[#52646D]">
                                          {b.isFlexi ? 'Div $' : 'Odds $'}
                                        </span>
                                        <input
                                          type="number"
                                          step={b.isFlexi ? '0.5' : '0.05'}
                                          placeholder={b.officialOdds ? b.officialOdds.toFixed(2) : 'Override'}
                                          value={overrides[b.overrideKey] ?? ''}
                                          onClick={(e) => e.stopPropagation()}
                                          onChange={(e) => updateOverrideByKey(b.overrideKey, e.target.value)}
                                          className="w-20 rounded border border-[#DDE4E9] bg-[#F2F5F7] px-2 py-0.5 text-right text-[11px] text-[#112027] tabular-nums focus:border-[#0D3B4C] focus:bg-white focus:outline-none"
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

      {/* Quiet Collapsible State Breakdown */}
      {stateBreakdown.length > 0 && (
        <div className="overflow-hidden rounded-lg border border-[#DDE4E9] bg-white">
          <button
            type="button"
            onClick={() => setShowTrackBreakdown((v) => !v)}
            className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold text-[#112027] hover:bg-[#F7FAFC]"
          >
            <span>Performance by State ({stateBreakdown.length})</span>
            <span className="inline-flex items-center gap-1 text-[#52646D]">
              {showTrackBreakdown ? 'Hide' : 'Show'}
              {showTrackBreakdown ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </span>
          </button>

          {showTrackBreakdown && (
            <div className="overflow-x-auto border-t border-[#DDE4E9]">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[#DDE4E9] bg-[#F2F5F7]/70 text-[11px] font-semibold uppercase tracking-wider text-[#52646D]">
                  <tr>
                    <th className="px-4 py-2">State</th>
                    <th className="px-4 py-2 text-right">Races</th>
                    <th className="px-4 py-2 text-right">Top Picks POT</th>
                    <th className="px-4 py-2 text-right">Value Plays POT</th>
                    {showTrackedExotics && (
                      <>
                        <th className="px-4 py-2 text-right">Exacta POT</th>
                        <th className="px-4 py-2 text-right">Trifecta POT</th>
                      </>
                    )}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#DDE4E9] tabular-nums">
                  {stateBreakdown.map((row) => (
                    <tr key={row.state} className="hover:bg-[#F7FAFC]">
                      <td className="px-4 py-2 font-bold text-[#112027]">{row.state}</td>
                      <td className="px-4 py-2 text-right text-[#52646D]">{row.raceCount}</td>
                      <td className="px-4 py-2 text-right">{renderStateMetricCell(row.winAll)}</td>
                      <td className="px-4 py-2 text-right">{renderStateMetricCell(row.winOverlay)}</td>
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
