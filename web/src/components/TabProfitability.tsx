import React, { useMemo, useState } from 'react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from 'recharts';
import {
  SlidersHorizontal,
  TrendingUp,
  DollarSign,
  Target,
  Edit3,
  RotateCcw,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Trophy,
  CheckCircle2,
  ShieldCheck,
  GitBranch,
  Sparkles,
  Activity,
} from 'lucide-react';
import type { MeetingDoc, RaceDoc, SettlementDoc } from '../lib/types';
import {
  ALL_AU_STATES,
  COMBINED_CATEGORY_OPTIONS,
  CORE_PROFITABLE_CATEGORIES,
  CORE_PROFITABLE_STATES,
  CORE_UNIQUE_ROLLUP_CATEGORIES,
  MIN_SAMPLE_WINS_FOR_TUNING,
  PASSIVE_SHADOW_CATEGORIES,
  RETIRED_SRM_CATEGORIES,
  V1_1_START_DATE,
  V1_2_START_DATE,
  applyModelVersionView,
  applyRollingWindow,
  buildStateLookup,
  computeCoverageAudit,
  computeHeadToHeadComparison,
  computeProfitability,
  computeStateCoverageBreakdown,
  computeTopFlucOverlayBenchmark,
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

interface Props {
  settlements: SettlementDoc[];
  auditMeetings?: MeetingDoc[];
  auditRaces?: RaceDoc[];
  selectedDate?: string;
  loading?: boolean;
}

const LEDGER_BET_FILTERS: { key: string; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'win_all', label: 'Win' },
  { key: 'win_overlay', label: 'Win Overlay' },
  { key: 'srm_2leg', label: '2-Leg SRM' },
  { key: 'srm_3leg', label: '3-Leg SRM' },
  { key: 'srm_4leg', label: '4-Leg SRM' },
  { key: 'exacta', label: 'Exacta' },
  { key: 'trifecta', label: 'Trifecta' },
  { key: 'first4', label: 'First 4' },
  { key: 'quaddie', label: 'Quaddie' },
];

const MODEL_VERSION_OPTIONS: { key: ModelVersionView; label: string; subLabel: string }[] = [
  { key: 'v1.2', label: 'v1.2 Benter', subLabel: '2026-12-22+ (v1.2A Surgical · Benter log-pool · $15 cap · Core 5 ON)' },
  { key: 'v1.0', label: 'v1.0 Uncalibrated', subLabel: '2026-11-25→present (legacy 72/28 control + shadow)' },
  { key: 'v1.1', label: 'v1.1 Retired', subLabel: '2026-12-06→12-21 (archived +20% #23 test)' },
  { key: 'all', label: 'All-Time', subLabel: 'Full combined ledger (v1.0 + v1.1 + v1.2)' },
];

const BREAKDOWN_SECTIONS: { title: string; coreTitle?: string; keys: string[] }[] = [
  { title: 'Straight Win & Overlays', keys: ['win_all', 'win_overlay'] },
  { title: 'Same Race Multis', keys: ['srm_2leg', 'srm_3leg', 'srm_4leg'] },
  { title: 'Exotics & Quaddies', coreTitle: 'Passive Shadow Exotics & Quaddies', keys: ['exacta', 'trifecta', 'first4', 'quaddie'] },
];

const CORE_BET_KEY_SET = new Set<string>(CORE_PROFITABLE_CATEGORIES);
const RETIRED_SRM_KEY_SET = new Set<string>(RETIRED_SRM_CATEGORIES);
const V12_WITH_PASSIVE_CATEGORIES = [...CORE_PROFITABLE_CATEGORIES, ...PASSIVE_SHADOW_CATEGORIES];

type StateBetView = 'straight' | 'srm' | 'exotics';

const STATE_BET_VIEW_TABS: { key: StateBetView; label: string }[] = [
  { key: 'straight', label: 'Straight & Exacta' },
  { key: 'srm', label: 'Same Race Multis' },
  { key: 'exotics', label: 'Deep Exotics' },
];

const ROLLING_WINDOW_OPTIONS: { key: RollingWindow; label: string }[] = [
  { key: '25', label: 'Last 25' },
  { key: '50', label: 'Last 50' },
  { key: 'all', label: 'All-Time' },
];

function fmtSignedDollar(val: number): string {
  const abs = Math.abs(val).toFixed(2);
  if (val > 0) return `+$${abs}`;
  if (val < 0) return `-$${abs}`;
  return `+$0.00`;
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
            {legIdx > 0 && <span className="text-slate-500"> / </span>}
            {leg.split(',').map((tok, tokIdx) => {
              const clean = tok.trim();
              const isScr = scrSet.has(clean);
              return (
                <React.Fragment key={tokIdx}>
                  {tokIdx > 0 && ','}
                  {isScr ? (
                    <span
                      title={`#${clean} Scratched`}
                      className="text-rose-400/80 line-through decoration-rose-400"
                    >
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
          className="rounded bg-rose-500/15 px-1 py-0.2 font-sans text-[9px] font-bold text-rose-300 ring-1 ring-rose-500/30"
        >
          #{rn} SCR
        </span>
      ))}
    </span>
  );
}

function renderStateMetricCell(metric: StateBetMetric) {
  if (metric.bets <= 0) {
    return <span className="text-slate-500">—</span>;
  }
  return (
    <span className={`font-bold ${metric.potPct >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
      {metric.potPct >= 0 ? '+' : ''}
      {metric.potPct.toFixed(1)}%{' '}
      <span className="font-normal text-slate-500">
        ({metric.wins}/{metric.bets})
      </span>
    </span>
  );
}

export function TabProfitability({
  settlements,
  auditMeetings = [],
  auditRaces = [],
  selectedDate,
  loading = false,
}: Props) {
  const [modelView, setModelView] = useState<ModelVersionView>('all');
  const [coreOnly, setCoreOnly] = useState<boolean>(false);
  const [showPassiveExotics, setShowPassiveExotics] = useState<boolean>(false);
  const [filters, setFilters] = useState<ProfitabilityFilters>({
    states: [],
    trackCondition: 'All',
    distanceBand: 'All',
    flucDirection: 'All',
    tier: 'All',
  });
  const [overrides, setOverrides] = useState<OddsOverrideMap>(() => loadOddsOverrides());
  const [selectedCombinedKeys, setSelectedCombinedKeys] = useState<string[]>(['win_all']);
  const [ledgerBetFilter, setLedgerBetFilter] = useState<string>('all');
  const [wonOnly, setWonOnly] = useState<boolean>(false);
  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const [auditScope, setAuditScope] = useState<'overall' | 'selected'>('overall');
  const [rollingWindow, setRollingWindow] = useState<RollingWindow>('all');
  const [stateBetView, setStateBetView] = useState<StateBetView>('straight');

  const applyCoreOnlyScope = (enable: boolean) => {
    setCoreOnly(enable);
    if (enable) {
      setShowPassiveExotics(false);
      setFilters((prev) => ({ ...prev, states: [...CORE_PROFITABLE_STATES] }));
      // Default combined KPI rollup to Win (All) so Win (Overlays) is never double-counted
      // while remaining visible in its own KPI card & breakdown row.
      setSelectedCombinedKeys([...CORE_UNIQUE_ROLLUP_CATEGORIES]);
      setLedgerBetFilter((prev) => (prev === 'all' || CORE_BET_KEY_SET.has(prev) ? prev : 'all'));
      setStateBetView('straight');
    } else {
      setFilters((prev) => ({ ...prev, states: [] }));
      setSelectedCombinedKeys(['win_all']);
    }
  };

  const handleSelectModelView = (nextView: ModelVersionView) => {
    setModelView(nextView);
    if (nextView === 'v1.2') {
      applyCoreOnlyScope(true);
    } else {
      applyCoreOnlyScope(false);
      setShowPassiveExotics(false);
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

  const versionCounts = useMemo(() => {
    let v10 = 0;
    let v11 = 0;
    let v12 = 0;
    let v10Shadow = 0;
    settlements.forEach((s) => {
      if (s.kind !== 'race') return;
      const ver = getSettlementModelVersion(s);
      if (ver === 'v1.2') {
        v12 += 1;
        if (s.shadow_v1_0) v10Shadow += 1;
      } else if (ver === 'v1.1') {
        v11 += 1;
        if (s.shadow_v1_0) v10Shadow += 1;
      } else {
        v10 += 1;
      }
    });
    return { v10, v11, v12, v10Shadow };
  }, [settlements]);

  const versionScoped = useMemo(
    () => applyModelVersionView(settlements, modelView),
    [settlements, modelView]
  );

  const overallAudit = useMemo(
    () => computeCoverageAudit(auditMeetings, auditRaces, settlements),
    [auditMeetings, auditRaces, settlements]
  );
  const dateAudit = useMemo(
    () => computeCoverageAudit(auditMeetings, auditRaces, settlements, selectedDate),
    [auditMeetings, auditRaces, settlements, selectedDate]
  );
  const activeAudit = auditScope === 'selected' && selectedDate ? dateAudit : overallAudit;
  const totalMissing = activeAudit.missingRaces.length + activeAudit.missingQuaddies.length;

  const toggleCombinedKey = (key: string) => {
    setSelectedCombinedKeys((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]
    );
  };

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
    const base = filterSettlements(versionScoped, effectiveFilters, stateLookup);
    return coreOnly && !showPassiveExotics ? base.filter((s) => s.kind === 'race') : base;
  }, [versionScoped, effectiveFilters, stateLookup, coreOnly, showPassiveExotics]);

  const filtered = useMemo(
    () => applyRollingWindow(filteredBase, rollingWindow),
    [filteredBase, rollingWindow]
  );
  const allowedCategoryKeys = useMemo(() => {
    if (coreOnly) {
      return showPassiveExotics ? V12_WITH_PASSIVE_CATEGORIES : CORE_PROFITABLE_CATEGORIES;
    }
    if (modelView === 'v1.2') {
      return V12_WITH_PASSIVE_CATEGORIES;
    }
    return undefined;
  }, [coreOnly, showPassiveExotics, modelView]);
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
  const topFlucBenchmark = useMemo(
    () => computeTopFlucOverlayBenchmark(filtered, auditRaces, overrides),
    [filtered, auditRaces, overrides]
  );
  const headToHeadScoped = useMemo(() => {
    const base = filterSettlements(settlements, effectiveFilters, stateLookup);
    return applyRollingWindow(base, rollingWindow);
  }, [settlements, effectiveFilters, stateLookup, rollingWindow]);
  const h2hTarget: 'v1.1' | 'v1.2' | undefined =
    modelView === 'v1.2' ? 'v1.2' : modelView === 'v1.1' ? 'v1.1' : undefined;
  const headToHead = useMemo(
    () => computeHeadToHeadComparison(headToHeadScoped, overrides, h2hTarget),
    [headToHeadScoped, overrides, h2hTarget]
  );
  const avgStakePerRace =
    stats.settledRaceCount > 0 ? stats.overall.totalStaked / stats.settledRaceCount : 0;

  const visibleStateOptions: readonly string[] = coreOnly ? CORE_PROFITABLE_STATES : ALL_AU_STATES;
  const visibleCategoryOptions = useMemo(
    () =>
      allowedCategorySet
        ? COMBINED_CATEGORY_OPTIONS.filter((opt) => allowedCategorySet.has(opt.key))
        : COMBINED_CATEGORY_OPTIONS,
    [allowedCategorySet]
  );
  const visibleLedgerFilters = useMemo(
    () =>
      allowedCategorySet
        ? LEDGER_BET_FILTERS.filter((bf) => bf.key === 'all' || allowedCategorySet.has(bf.key))
        : LEDGER_BET_FILTERS,
    [allowedCategorySet]
  );

  const ledgerRows = useMemo(() => {
    return filtered
      .map((s) => {
        const rawBets = getLedgerBetDetails(s, overrides);
        const allBets = allowedCategorySet
          ? rawBets.filter((b) => allowedCategorySet.has(b.betKey))
          : modelView === 'v1.2'
          ? rawBets.filter((b) => !RETIRED_SRM_KEY_SET.has(b.betKey))
          : rawBets;
        const matchingBets =
          ledgerBetFilter === 'all' ? allBets : allBets.filter((b) => b.betKey === ledgerBetFilter);
        return { settlement: s, allBets, matchingBets };
      })
      .filter(({ matchingBets }) => {
        if (matchingBets.length === 0) return false;
        if (wonOnly) return matchingBets.some((b) => b.status === 'W');
        return true;
      });
  }, [filtered, overrides, ledgerBetFilter, wonOnly, allowedCategorySet, modelView]);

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

  const winAll = stats.categories.find((c) => c.key === 'win_all');
  const winOverlay = stats.categories.find((c) => c.key === 'win_overlay');
  const populatedFactorCount = stats.factorDiagnostics.filter((f) => f.populatedCount > 0).length;
  const unpopulatedFactorCount = stats.factorDiagnostics.length - populatedFactorCount;
  const avgPopulatedPct =
    stats.factorDiagnostics.length > 0
      ? stats.factorDiagnostics.reduce((acc, f) => acc + f.populatedPct, 0) /
        stats.factorDiagnostics.length
      : 0;

  if (!loading && settlements.length === 0) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-10 text-center">
        <h2 className="text-base font-bold text-white">No Settled Races in Firestore Yet</h2>
        <p className="mx-auto mt-2 max-w-md text-xs text-slate-400">
          Only races with locked 25-Point selections are settled here. Once races finish,{' '}
          <code>post-race-settle.yml</code> automatically records official tote dividends and Betfair BSPs every 45 minutes.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* Model Version / View Switcher & Core Only Scope Toggle */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/85 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="flex items-center gap-1.5 text-xs font-bold text-slate-100">
              <GitBranch className="h-4 w-4 text-emerald-400" />
              <span>Model Version View</span>
            </div>
            <div className="inline-flex flex-wrap rounded-xl border border-slate-800 bg-slate-950 p-1 text-xs">
              {MODEL_VERSION_OPTIONS.map((opt) => {
                const active = modelView === opt.key;
                const countBadge =
                  opt.key === 'all'
                    ? versionCounts.v10 + versionCounts.v11 + versionCounts.v12
                    : opt.key === 'v1.0'
                    ? versionCounts.v10 + versionCounts.v10Shadow
                    : opt.key === 'v1.2'
                    ? versionCounts.v12
                    : versionCounts.v11;
                return (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => handleSelectModelView(opt.key)}
                    title={opt.subLabel}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
                      active
                        ? 'bg-emerald-500 text-slate-950 shadow-sm'
                        : 'text-slate-300 hover:bg-slate-900 hover:text-white'
                    }`}
                  >
                    <span>{opt.label}</span>
                    <span
                      className={`rounded-full px-1.5 py-0.2 text-[10px] font-bold tabular-nums ${
                        active ? 'bg-slate-950/20 text-slate-950' : 'bg-slate-800 text-slate-400'
                      }`}
                    >
                      {countBadge}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              role="switch"
              aria-checked={coreOnly}
              onClick={() => applyCoreOnlyScope(!coreOnly)}
              title="Restrict dashboard to Core 5 scope: VIC, NSW, QLD, WA, SA and Win (All) + Win (Overlays) (TAS/ACT/NT and passive Exotics/Quaddie remain settled in Firestore)"
              className={`inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-bold transition ${
                coreOnly
                  ? 'border-emerald-400/70 bg-emerald-500/20 text-emerald-200 shadow-sm shadow-emerald-500/15'
                  : 'border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-600 hover:text-white'
              }`}
            >
              <Sparkles className={`h-3.5 w-3.5 ${coreOnly ? 'text-emerald-300' : 'text-slate-400'}`} />
              <span>Core 5 (VIC/NSW/QLD/WA/SA · Win &amp; Overlays)</span>
              <span
                className={`inline-flex h-4 w-7 items-center rounded-full p-0.5 transition ${
                  coreOnly ? 'bg-emerald-400 justify-end' : 'bg-slate-700 justify-start'
                }`}
              >
                <span className="h-3 w-3 rounded-full bg-slate-950 shadow" />
              </span>
            </button>
            {coreOnly && (
              <button
                type="button"
                onClick={() => setShowPassiveExotics((v) => !v)}
                className={`rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold transition ${
                  showPassiveExotics
                    ? 'border-sky-400/60 bg-sky-500/15 text-sky-200'
                    : 'border-slate-800 bg-slate-950 text-slate-400 hover:border-slate-700 hover:text-slate-200'
                }`}
              >
                {showPassiveExotics ? 'Hide Passive Exotics' : '+ Passive Exotics/Quaddie'}
              </button>
            )}
          </div>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-2.5 text-[11px] text-slate-400">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-slate-950 px-2 py-0.5 text-slate-300 ring-1 ring-slate-800">
              v1.2 Active from <strong className="text-emerald-300">{V1_2_START_DATE}</strong> (v1.2A Surgical · Benter log-pool a=1.03, b=0.24 · $1.50–$15.00 · SRMs retired · v1.1 retired {V1_1_START_DATE}→12-21)
            </span>
            {headToHead.racesCount > 0 ? (
              <span className="rounded bg-emerald-500/10 px-2 py-0.5 text-emerald-200 ring-1 ring-emerald-500/30 tabular-nums">
                Head-to-Head{coreOnly ? ' · Core 5' : ''} ({headToHead.racesCount} races · {headToHead.rankChangedCount} #1 rank change{headToHead.rankChangedCount === 1 ? '' : 's'}): Win POT%{' '}
                <strong>
                  {headToHead.activeVersion} {headToHead.v11WinPotPct >= 0 ? '+' : ''}
                  {headToHead.v11WinPotPct.toFixed(1)}%
                </strong>{' '}
                vs{' '}
                <strong>
                  v1.0 Shadow {headToHead.v10WinPotPct >= 0 ? '+' : ''}
                  {headToHead.v10WinPotPct.toFixed(1)}%
                </strong>
              </span>
            ) : (
              <span className="text-slate-500">
                Parallel frozen v1.0 (legacy 72/28) shadow tracking runs automatically at $0 API cost on every race from {V1_2_START_DATE} onward.
              </span>
            )}
          </div>
          {coreOnly && (
            <span className="font-semibold text-emerald-300">
              Core 5 Scope Active · TAS/ACT/NT &amp; retired SRMs hidden{showPassiveExotics ? ' · Passive Exotics shown' : ' · Passive Exotics/Quaddie hidden'}
            </span>
          )}
        </div>
      </div>

      {/* Coverage & Integrity Audit Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/80 px-4 py-3">
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <div className="flex items-center gap-1.5 font-bold text-slate-100">
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
            <span>Coverage &amp; Integrity Audit</span>
          </div>

          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setAuditScope('overall')}
              className={`rounded-md px-2.5 py-0.5 font-semibold transition ${
                auditScope === 'overall' ? 'bg-slate-800 text-white' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Overall
            </button>
            {selectedDate && (
              <button
                type="button"
                onClick={() => setAuditScope('selected')}
                className={`rounded-md px-2.5 py-0.5 font-semibold transition ${
                  auditScope === 'selected' ? 'bg-slate-800 text-white' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {selectedDate}
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 tabular-nums">
            <span className="rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1 text-slate-300">
              Tracked Races Settled:{' '}
              <strong className="text-white">
                {activeAudit.trackedSettled} / {activeAudit.trackedFinished}
              </strong>
            </span>
            <span className="rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1 text-slate-300">
              Quaddies Settled:{' '}
              <strong className="text-white">
                {activeAudit.quaddiesSettled} / {activeAudit.quaddiesEligible}
              </strong>
            </span>
            <span
              className="rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1 text-slate-400"
              title="Historical FINAL · NO PICK races finished without a TurfEdge selection and excluded from POT%."
            >
              Untracked (No Pick): <strong className="text-slate-200">{activeAudit.untrackedNoPick}</strong>
            </span>
            {activeAudit.upcomingTracked > 0 && (
              <span className="rounded-lg border border-sky-500/25 bg-sky-500/10 px-2.5 py-1 text-sky-300">
                Upcoming Tracked: <strong>{activeAudit.upcomingTracked}</strong>
              </span>
            )}
            {activeAudit.abandonedCount > 0 && (
              <span
                className="rounded-lg border border-slate-800 bg-slate-950/60 px-2.5 py-1 text-slate-400"
                title="Abandoned races are excluded from Upcoming Tracked, Awaiting Settlement, and POT%."
              >
                Abandoned: <strong className="text-slate-300">{activeAudit.abandonedCount}</strong>
              </span>
            )}
          </div>
        </div>

        {totalMissing === 0 ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-3 py-1 text-xs font-bold text-emerald-300">
            <CheckCircle2 className="h-3.5 w-3.5" /> 0 Missing
          </span>
        ) : (
          <span
            title={`Awaiting settlement: ${[...activeAudit.missingRaces, ...activeAudit.missingQuaddies].join(', ')}`}
            className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/45 bg-amber-500/15 px-3 py-1 text-xs font-bold text-amber-300"
          >
            <AlertTriangle className="h-3.5 w-3.5" /> {totalMissing} Awaiting Settlement
          </span>
        )}
      </div>

      {/* Weight-Tuning Filters Bar */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-emerald-400" />
            <h2 className="text-sm font-bold text-white">
              Standardized $10 Unit Profitability &amp; Weight-Tuning Filters
            </h2>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
              <span className="px-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-500">Window</span>
              {ROLLING_WINDOW_OPTIONS.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setRollingWindow(opt.key)}
                  className={`rounded-md px-2.5 py-0.5 font-semibold transition ${
                    rollingWindow === opt.key
                      ? 'bg-emerald-500 text-slate-950'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <span className="text-xs text-slate-400">
              Showing <strong className="text-slate-100">{filtered.length}</strong> settled record(s) · SRM haircuts 0.75x/0.68x/0.62x
            </span>
          </div>
        </div>

        {/* Individually Toggleable State / Jurisdiction Pills (Core 3 when Core Only ON, All 8 when OFF) */}
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              {coreOnly
                ? `Core States (${effectiveFilters.states.length}/3)`
                : `States (${filters.states.length === 0 ? 'All 8' : `${filters.states.length} selected`})`}
            </span>
            <button
              type="button"
              onClick={() =>
                setFilters((prev) => ({
                  ...prev,
                  states: coreOnly ? [...CORE_PROFITABLE_STATES] : [],
                }))
              }
              className={`rounded-md px-2 py-0.5 text-[11px] font-semibold transition ${
                coreOnly
                  ? effectiveFilters.states.length === CORE_PROFITABLE_STATES.length
                    ? 'bg-emerald-500 text-slate-950'
                    : 'border border-slate-800 bg-slate-900 text-slate-400 hover:border-slate-700 hover:text-slate-200'
                  : filters.states.length === 0
                  ? 'bg-emerald-500 text-slate-950'
                  : 'border border-slate-800 bg-slate-900 text-slate-400 hover:border-slate-700 hover:text-slate-200'
              }`}
            >
              {coreOnly ? 'All Core (VIC/NSW/SA)' : 'All States'}
            </button>
            {visibleStateOptions.map((st) => {
              const active = effectiveFilters.states.includes(st);
              return (
                <button
                  key={st}
                  type="button"
                  onClick={() => toggleStatePill(st)}
                  className={`rounded-md px-2 py-0.5 text-[11px] font-semibold transition ${
                    active
                      ? 'border border-emerald-400/70 bg-emerald-500/20 text-emerald-200'
                      : 'border border-slate-800 bg-slate-900 text-slate-400 hover:border-slate-700 hover:text-slate-200'
                  }`}
                >
                  {st}
                </button>
              );
            })}
          </div>
          {!coreOnly && filters.states.length > 0 && (
            <button
              type="button"
              onClick={() => setFilters((prev) => ({ ...prev, states: [] }))}
              className="text-[11px] text-slate-400 underline-offset-2 hover:text-slate-200 hover:underline"
            >
              Clear states
            </button>
          )}
        </div>

        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-400">Track Condition</label>
            <select
              value={filters.trackCondition}
              onChange={(e) => setFilters({ ...filters, trackCondition: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              {['All', 'Firm', 'Good', 'Soft', 'Heavy', 'Synthetic'].map((o) => (
                <option key={o} value={o}>{o}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-400">Distance Band</label>
            <select
              value={filters.distanceBand}
              onChange={(e) => setFilters({ ...filters, distanceBand: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              <option value="All">All Distances</option>
              <option value="Sprint">Sprint (≤1200m)</option>
              <option value="Middle">Middle (1201–1600m)</option>
              <option value="Staying">Staying (&gt;1600m)</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-400">Market Direction</label>
            <select
              value={filters.flucDirection}
              onChange={(e) => setFilters({ ...filters, flucDirection: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              {['All', 'Firmer', 'Steady', 'Drifter'].map((o) => (
                <option key={o} value={o}>{o}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-semibold uppercase text-slate-400">Meeting Tier</label>
            <select
              value={filters.tier}
              onChange={(e) => setFilters({ ...filters, tier: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
            >
              {['All', 'Metro', 'Provincial', 'Country Feature'].map((o) => (
                <option key={o} value={o}>{o}</option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* Combined KPI Rollup Selector Checkboxes */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            {coreOnly
              ? 'Combined KPI Rollup Categories (Core: Win All + Exacta + Trifecta · Overlays never double-counted)'
              : 'Combined KPI Rollup Categories (defaults to Win All)'}
          </span>
          <div className="flex flex-wrap items-center gap-2">
            {visibleCategoryOptions.map((opt) => {
              const checked = selectedCombinedKeys.includes(opt.key);
              return (
                <label
                  key={opt.key}
                  className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition ${
                    checked
                      ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-200'
                      : 'border-slate-800 bg-slate-950/70 text-slate-400 hover:border-slate-700 hover:text-slate-200'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleCombinedKey(opt.key)}
                    className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 accent-emerald-500"
                  />
                  <span>{opt.shortLabel}</span>
                </label>
              );
            })}
          </div>
        </div>
      </div>

      {/* Top KPI Cards */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Combined Net P/L ($10 Units)</span>
            <DollarSign className="h-4 w-4 text-emerald-400" />
          </div>
          <div
            className={`mt-1 text-2xl font-black tabular-nums ${
              stats.overall.netProfit >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {fmtSignedDollar(stats.overall.netProfit)}
          </div>
          <div className="mt-1 text-xs text-slate-400 tabular-nums">
            Staked {fmtStakeDollar(stats.overall.totalStaked)} · Return ${stats.overall.totalReturn.toFixed(2)} ({stats.effectiveRollupCount} unique vehicle{stats.effectiveRollupCount === 1 ? '' : 's'})
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Combined POT%</span>
            <TrendingUp className="h-4 w-4 text-sky-400" />
          </div>
          <div
            className={`mt-1 text-2xl font-black tabular-nums ${
              stats.overall.potPct >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {stats.overall.potPct >= 0 ? '+' : ''}
            {stats.overall.potPct.toFixed(1)}%
          </div>
          <div className="mt-1 text-xs text-slate-400 tabular-nums">
            {stats.overall.wins}/{stats.overall.bets} bets won ({stats.overall.strikeRatePct.toFixed(1)}% SR)
          </div>
        </div>

        <div className="rounded-2xl border border-amber-500/30 bg-amber-950/15 p-4">
          <div className="flex items-center justify-between text-xs text-amber-300">
            <span>Top Vehicle (POT%)</span>
            <Trophy className="h-4 w-4 text-amber-400" />
          </div>
          {stats.topVehicle ? (
            <>
              <div
                className={`mt-1 text-2xl font-black tabular-nums ${
                  stats.topVehicle.potPct >= 0 ? 'text-emerald-300' : 'text-amber-300'
                }`}
              >
                {stats.topVehicle.potPct >= 0 ? '+' : ''}
                {stats.topVehicle.potPct.toFixed(1)}% POT
              </div>
              <div className="mt-1 truncate text-xs text-slate-200 tabular-nums" title={stats.topVehicle.label}>
                <strong className="text-amber-200">
                  {stats.topVehicle.label
                    .replace(' ($10 Flexi)', '')
                    .replace(/\s·\s0\.\d+x/, '')}
                </strong>
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400 tabular-nums">
                Net {fmtSignedDollar(stats.topVehicle.netProfit)} · {stats.topVehicle.wins}/{stats.topVehicle.bets} bets
              </div>
            </>
          ) : (
            <div className="mt-2 text-xs text-slate-500">No settled bets</div>
          )}
        </div>

        <div className="rounded-2xl border border-emerald-500/30 bg-emerald-950/20 p-4">
          <div className="flex items-center justify-between text-xs text-emerald-300">
            <span>Win (Value Overlays Only)</span>
            <Target className="h-4 w-4 text-emerald-400" />
          </div>
          <div
            className={`mt-1 text-2xl font-black tabular-nums ${
              (winOverlay?.potPct || 0) >= 0 ? 'text-emerald-300' : 'text-rose-400'
            }`}
          >
            {(winOverlay?.potPct || 0) >= 0 ? '+' : ''}
            {(winOverlay?.potPct || 0).toFixed(1)}% POT
          </div>
          <div className="mt-1 text-xs text-slate-300 tabular-nums">
            Net {fmtSignedDollar(winOverlay?.netProfit || 0)} · SR{' '}
            {(winOverlay?.strikeRatePct || 0).toFixed(1)}% ({winOverlay?.bets || 0} bets)
          </div>
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Win (All #1 Selections)</span>
            <Target className="h-4 w-4 text-slate-400" />
          </div>
          <div
            className={`mt-1 text-2xl font-black tabular-nums ${
              (winAll?.potPct || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {(winAll?.potPct || 0) >= 0 ? '+' : ''}
            {(winAll?.potPct || 0).toFixed(1)}% POT
          </div>
          <div className="mt-1 text-xs text-slate-400 tabular-nums">
            Net {fmtSignedDollar(winAll?.netProfit || 0)} · SR{' '}
            {(winAll?.strikeRatePct || 0).toFixed(1)}% ({winAll?.bets || 0} bets)
          </div>
        </div>
      </div>

      {/* Passive Top Fluc vs. Fixed SP Execution Benchmark (Win Value Overlays Only) */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-sky-400" />
            <div>
              <h3 className="text-xs font-bold text-white">
                Top Fluc vs. Fixed SP — Win (Value Overlays) Execution Benchmark
              </h3>
              <p className="text-[11px] text-slate-400">
                Passive informational comparison using strictly pre-jump Top Fluc · Does not alter picks, filters, or $10 flat staking.
              </p>
            </div>
          </div>
          <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-sky-300">
            Passive Benchmark
          </span>
        </div>

        {topFlucBenchmark.bets === 0 ? (
          <div className="mt-2.5 text-xs text-slate-500">
            No settled Win (Value Overlay) bets in the current {modelView === 'v1.2' ? 'v1.2 Benter' : modelView === 'v1.1' ? 'v1.1 Retired' : 'filtered'} view yet.
          </div>
        ) : (
          <div className="mt-3 grid gap-2.5 sm:grid-cols-3 tabular-nums">
            <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Fixed SP / Best Tote (Live Ledger)
              </div>
              <div className="mt-1 flex items-baseline justify-between gap-2">
                <span
                  className={`text-base font-black ${
                    topFlucBenchmark.fixedSpPotPct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                  }`}
                >
                  {topFlucBenchmark.fixedSpPotPct >= 0 ? '+' : ''}
                  {topFlucBenchmark.fixedSpPotPct.toFixed(1)}% POT
                </span>
                <span className="text-xs font-semibold text-slate-200">
                  {fmtSignedDollar(topFlucBenchmark.fixedSpNet)}
                </span>
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                {topFlucBenchmark.wins}/{topFlucBenchmark.bets} won · Avg Win SP ${topFlucBenchmark.avgWinFixedSp.toFixed(2)}
              </div>
            </div>

            <div className="rounded-xl border border-sky-500/30 bg-sky-950/20 px-3 py-2">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-sky-300">
                Pre-Jump Top Fluc (Passive Benchmark)
              </div>
              <div className="mt-1 flex items-baseline justify-between gap-2">
                <span
                  className={`text-base font-black ${
                    topFlucBenchmark.topFlucPotPct >= 0 ? 'text-emerald-300' : 'text-rose-400'
                  }`}
                >
                  {topFlucBenchmark.topFlucPotPct >= 0 ? '+' : ''}
                  {topFlucBenchmark.topFlucPotPct.toFixed(1)}% POT
                </span>
                <span className="text-xs font-semibold text-slate-100">
                  {fmtSignedDollar(topFlucBenchmark.topFlucNet)}
                </span>
              </div>
              <div className="mt-0.5 text-[11px] text-slate-300">
                Return ${topFlucBenchmark.topFlucReturn.toFixed(2)} · Avg Win Top Fluc ${topFlucBenchmark.avgWinTopFluc.toFixed(2)}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Execution Lift (Top Fluc − Fixed SP)
              </div>
              <div className="mt-1 flex items-baseline justify-between gap-2">
                <span
                  className={`text-base font-black ${
                    topFlucBenchmark.potDeltaPct >= 0 ? 'text-emerald-400' : 'text-amber-300'
                  }`}
                >
                  {topFlucBenchmark.potDeltaPct >= 0 ? '+' : ''}
                  {topFlucBenchmark.potDeltaPct.toFixed(1)}pp
                </span>
                <span
                  className={`text-xs font-bold ${
                    topFlucBenchmark.netDelta >= 0 ? 'text-emerald-300' : 'text-amber-300'
                  }`}
                >
                  {fmtSignedDollar(topFlucBenchmark.netDelta)}
                </span>
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                {topFlucBenchmark.upgradedWinCount}/{topFlucBenchmark.wins} winning overlays beat SP pre-jump
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Category Breakdown Table (Grouped by Vehicle Type + Dynamic Selected Rollup Footer) */}
      <div className="overflow-hidden rounded-2xl border border-slate-800 bg-slate-900/70">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
          <h3 className="text-sm font-bold text-white">
            Profitability Breakdown by Bet Type ($10 Standardized Units){coreOnly ? ' · Core Scope' : ''}
          </h3>
          <span className="text-[11px] text-slate-400">
            Bottom rollup sums {stats.effectiveRollupCount} unique checked vehicle{stats.effectiveRollupCount === 1 ? '' : 's'}
            {stats.dedupedOverlay ? ' (Win Overlays subset deduplicated)' : ''}
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 bg-slate-950/60 text-[11px] uppercase tracking-wider text-slate-400">
              <tr>
                <th className="px-4 py-2.5">Bet Category</th>
                <th className="px-4 py-2.5 text-right">Bets</th>
                <th className="px-4 py-2.5 text-right">Wins</th>
                <th className="px-4 py-2.5 text-right">Strike Rate</th>
                <th className="px-4 py-2.5 text-right">Total Staked</th>
                <th className="px-4 py-2.5 text-right">Total Return</th>
                <th className="px-4 py-2.5 text-right">Net P/L</th>
                <th className="px-4 py-2.5 text-right">POT%</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70 tabular-nums">
              {BREAKDOWN_SECTIONS.map((sec) => {
                const visibleKeys = coreOnly ? sec.keys.filter((k) => CORE_BET_KEY_SET.has(k)) : sec.keys;
                const sectionRows = visibleKeys
                  .map((k) => stats.categories.find((c) => c.key === k))
                  .filter((c): c is NonNullable<typeof c> => Boolean(c));
                if (sectionRows.length === 0) return null;
                return (
                  <React.Fragment key={sec.title}>
                    <tr className="bg-slate-950/80">
                      <td
                        colSpan={8}
                        className="px-4 py-1.5 text-[10px] font-bold uppercase tracking-wider text-emerald-400/90"
                      >
                        {coreOnly && sec.coreTitle ? sec.coreTitle : sec.title}
                      </td>
                    </tr>
                    {sectionRows.map((c) => {
                      const isIncluded =
                        selectedCombinedKeys.includes(c.key) &&
                        !(c.key === 'win_overlay' && selectedCombinedKeys.includes('win_all'));
                      return (
                        <tr
                          key={c.key}
                          className={`hover:bg-slate-800/40 ${isIncluded ? 'bg-emerald-950/15' : ''}`}
                        >
                          <td className="px-4 py-2.5 font-semibold text-slate-100">
                            <span className="inline-flex items-center gap-2">
                              <span
                                className={`h-1.5 w-1.5 rounded-full ${
                                  isIncluded ? 'bg-emerald-400' : 'bg-slate-700'
                                }`}
                                title={
                                  c.key === 'win_overlay' && selectedCombinedKeys.includes('win_all')
                                    ? 'Subset of Win (All) — excluded from rollup sum to prevent double-counting'
                                    : isIncluded
                                    ? 'Included in Selected Rollup Total'
                                    : 'Not selected in rollup'
                                }
                              />
                              {c.label}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 text-right text-slate-300">{c.bets}</td>
                          <td className="px-4 py-2.5 text-right text-slate-300">{c.wins}</td>
                          <td className="px-4 py-2.5 text-right text-slate-300">{c.strikeRatePct.toFixed(1)}%</td>
                          <td className="px-4 py-2.5 text-right text-slate-300">${c.totalStaked.toFixed(2)}</td>
                          <td className="px-4 py-2.5 text-right text-slate-200">${c.totalReturn.toFixed(2)}</td>
                          <td
                            className={`px-4 py-2.5 text-right font-bold ${
                              c.netProfit > 0 ? 'text-emerald-400' : c.netProfit < 0 ? 'text-rose-400' : 'text-slate-400'
                            }`}
                          >
                            {fmtSignedDollar(c.netProfit)}
                          </td>
                          <td className="px-4 py-2.5 text-right">
                            <span
                              className={`inline-block rounded-full px-2 py-0.5 text-[11px] font-bold ${
                                c.potPct > 0
                                  ? 'bg-emerald-500/15 text-emerald-300'
                                  : c.potPct < 0
                                  ? 'bg-rose-500/15 text-rose-300'
                                  : 'bg-slate-800 text-slate-400'
                              }`}
                            >
                              {c.potPct >= 0 ? '+' : ''}
                              {c.potPct.toFixed(1)}%
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </React.Fragment>
                );
              })}
            </tbody>
            <tfoot className="border-t-2 border-slate-700 bg-slate-950/90 tabular-nums">
              <tr>
                <td className="px-4 py-3 font-extrabold text-white">
                  Selected Rollup Total ({stats.effectiveRollupCount} unique vehicle{stats.effectiveRollupCount === 1 ? '' : 's'} · avg ${avgStakePerRace.toFixed(1)}/race)
                </td>
                <td className="px-4 py-3 text-right font-bold text-slate-200">{stats.overall.bets}</td>
                <td className="px-4 py-3 text-right font-bold text-slate-200">{stats.overall.wins}</td>
                <td className="px-4 py-3 text-right font-bold text-slate-200">{stats.overall.strikeRatePct.toFixed(1)}%</td>
                <td className="px-4 py-3 text-right font-bold text-slate-100">${stats.overall.totalStaked.toFixed(2)}</td>
                <td className="px-4 py-3 text-right font-bold text-slate-100">${stats.overall.totalReturn.toFixed(2)}</td>
                <td
                  className={`px-4 py-3 text-right font-extrabold ${
                    stats.overall.netProfit > 0
                      ? 'text-emerald-400'
                      : stats.overall.netProfit < 0
                      ? 'text-rose-400'
                      : 'text-slate-300'
                  }`}
                >
                  {fmtSignedDollar(stats.overall.netProfit)}
                </td>
                <td className="px-4 py-3 text-right">
                  <span
                    className={`inline-block rounded-full px-2.5 py-0.5 text-[11px] font-extrabold ${
                      stats.overall.potPct > 0
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : stats.overall.potPct < 0
                        ? 'bg-rose-500/20 text-rose-300'
                        : 'bg-slate-800 text-slate-300'
                    }`}
                  >
                    {stats.overall.potPct >= 0 ? '+' : ''}
                    {stats.overall.potPct.toFixed(1)}%
                  </span>
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>

      {/* Performance by State & Factor Coverage Summary */}
      {stateBreakdown.length > 0 && (
        <div className="overflow-hidden rounded-2xl border border-slate-800 bg-slate-900/70">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
            <div>
              <h3 className="text-sm font-bold text-white">Performance by State &amp; Factor Coverage</h3>
              <p className="text-[11px] text-slate-400">
                Jurisdiction-level factor depth (NSW includes FreeFields Trials &amp; Stewards intel vs Core Form + Turf Press RSS in non-NSW states).
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {!coreOnly && (
                <div className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
                  <span className="px-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-500">Bet View</span>
                  {STATE_BET_VIEW_TABS.map((tab) => (
                    <button
                      key={tab.key}
                      type="button"
                      onClick={() => setStateBetView(tab.key)}
                      className={`rounded-md px-2.5 py-0.5 font-semibold transition ${
                        stateBetView === tab.key
                          ? 'bg-emerald-500 text-slate-950'
                          : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
              )}
              <span className="text-[11px] text-slate-400">
                {stateBreakdown.length} {coreOnly ? 'core ' : ''}state(s)
              </span>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 bg-slate-950/60 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-2">State</th>
                  <th className="px-4 py-2">Avg Live Factors</th>
                  <th className="px-4 py-2 text-right">Settled Races</th>
                  {coreOnly ? (
                    <>
                      <th className="px-4 py-2 text-right">Win (All) POT%</th>
                      <th className="px-4 py-2 text-right">Win Overlay POT%</th>
                      <th className="px-4 py-2 text-right">Exacta POT%</th>
                      <th className="px-4 py-2 text-right">Trifecta POT%</th>
                    </>
                  ) : (
                    <>
                      {stateBetView === 'straight' && (
                        <>
                          <th className="px-4 py-2 text-right">Win (All) POT%</th>
                          <th className="px-4 py-2 text-right">Win Overlay POT%</th>
                          <th className="px-4 py-2 text-right">Exacta POT%</th>
                        </>
                      )}
                      {stateBetView === 'srm' && (
                        <>
                          <th className="px-4 py-2 text-right">2-Leg SRM POT%</th>
                          <th className="px-4 py-2 text-right">3-Leg SRM POT%</th>
                          <th className="px-4 py-2 text-right">4-Leg SRM POT%</th>
                        </>
                      )}
                      {stateBetView === 'exotics' && (
                        <>
                          <th className="px-4 py-2 text-right">Trifecta POT%</th>
                          <th className="px-4 py-2 text-right">First 4 POT%</th>
                          <th className="px-4 py-2 text-right">Quaddie POT%</th>
                        </>
                      )}
                    </>
                  )}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 tabular-nums">
                {stateBreakdown.map((row) => (
                  <tr key={row.state} className="hover:bg-slate-800/40">
                    <td className="px-4 py-2.5 font-bold text-white">
                      <span className="inline-flex items-center gap-2">
                        <span>{row.state}</span>
                        {row.hasTrialsAndStewards ? (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-bold uppercase text-emerald-300 ring-1 ring-emerald-500/30">
                            Trials &amp; Stewards
                          </span>
                        ) : (
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-slate-400 ring-1 ring-slate-700">
                            Core Form
                          </span>
                        )}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-slate-200">
                      <span className="font-semibold text-emerald-300">
                        {row.avgLiveFactors.toFixed(1)}/{row.totalFactors} Live
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-right text-slate-300">{row.raceCount}</td>
                    {coreOnly ? (
                      <>
                        <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.winAll)}</td>
                        <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.winOverlay)}</td>
                        <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.exacta)}</td>
                        <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.trifecta)}</td>
                      </>
                    ) : (
                      <>
                        {stateBetView === 'straight' && (
                          <>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.winAll)}</td>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.winOverlay)}</td>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.exacta)}</td>
                          </>
                        )}
                        {stateBetView === 'srm' && (
                          <>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.srm2)}</td>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.srm3)}</td>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.srm4)}</td>
                          </>
                        )}
                        {stateBetView === 'exotics' && (
                          <>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.trifecta)}</td>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.first4)}</td>
                            <td className="px-4 py-2.5 text-right">{renderStateMetricCell(row.quaddie)}</td>
                          </>
                        )}
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Split Cumulative Net P/L Curves: Chart 1 (Win & SRMs / Core Win) + Chart 2 (Exotics) */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <h3 className="mb-3 text-sm font-bold text-white">
            {coreOnly ? 'Win & Value Overlay Cumulative P/L ($10 Units)' : 'Win & Same Race Multi Cumulative P/L ($10 Units)'}
          </h3>
          {stats.cumulative.length === 0 ? (
            <p className="py-12 text-center text-xs text-slate-500">No settled bets match the current filters.</p>
          ) : (
            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={stats.cumulative}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="label" tick={{ fill: '#94a3b8', fontSize: 11 }} />
                  <YAxis tick={{ fill: '#94a3b8', fontSize: 11 }} tickFormatter={(v) => `$${v}`} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0f172a',
                      border: '1px solid #334155',
                      borderRadius: '10px',
                      fontSize: '12px',
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Line type="monotone" dataKey="winAllCum" name="Win (All)" stroke="#38bdf8" strokeWidth={2} dot={{ r: 2 }} />
                  <Line type="monotone" dataKey="winOverlayCum" name="Win (Overlays)" stroke="#10b981" strokeWidth={2.5} dot={{ r: 2.5 }} />
                  {!coreOnly && (
                    <>
                      <Line type="monotone" dataKey="srm2Cum" name="2-Leg SRM" stroke="#a78bfa" strokeWidth={2} dot={{ r: 2 }} />
                      <Line type="monotone" dataKey="srm3Cum" name="3-Leg SRM" stroke="#f472b6" strokeWidth={2} dot={{ r: 2 }} />
                      <Line type="monotone" dataKey="srm4Cum" name="4-Leg SRM" stroke="#fb923c" strokeWidth={2} dot={{ r: 2 }} />
                    </>
                  )}
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <h3 className="mb-3 text-sm font-bold text-white">
            {coreOnly ? 'Core Exotics (Exacta & Trifecta) Cumulative P/L ($10 Flexi Units)' : 'Exotics Cumulative P/L ($10 Flexi Units)'}
          </h3>
          {stats.cumulative.length === 0 ? (
            <p className="py-12 text-center text-xs text-slate-500">No settled bets match the current filters.</p>
          ) : (
            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={stats.cumulative}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="label" tick={{ fill: '#94a3b8', fontSize: 11 }} />
                  <YAxis tick={{ fill: '#94a3b8', fontSize: 11 }} tickFormatter={(v) => `$${v}`} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#0f172a',
                      border: '1px solid #334155',
                      borderRadius: '10px',
                      fontSize: '12px',
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: '11px' }} />
                  <Line type="monotone" dataKey="exactaCum" name="Exacta" stroke="#f59e0b" strokeWidth={2} dot={{ r: 2 }} />
                  <Line type="monotone" dataKey="trifectaCum" name="Trifecta" stroke="#22d3ee" strokeWidth={2} dot={{ r: 2 }} />
                  {!coreOnly && (
                    <>
                      <Line type="monotone" dataKey="first4Cum" name="First 4" stroke="#34d399" strokeWidth={2.5} dot={{ r: 2.5 }} />
                      <Line type="monotone" dataKey="quaddieCum" name="Quaddie" stroke="#c084fc" strokeWidth={2} dot={{ r: 2 }} />
                    </>
                  )}
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* All-25 Factor Attribution (Populated % including valid neutral readings + 100 #1 Wins progress bar) */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-white">25-Factor Attribution (Weight Tuning)</h3>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-nums">
                {populatedFactorCount}/{stats.factorDiagnostics.length} POPULATED · {avgPopulatedPct.toFixed(0)}% AVG COVERAGE
              </span>
              {unpopulatedFactorCount > 0 && (
                <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[10px] font-bold text-slate-400 tabular-nums">
                  {unpopulatedFactorCount} MISSING
                </span>
              )}
              {stats.totalWinCount < MIN_SAMPLE_WINS_FOR_TUNING ? (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-300">
                  <AlertTriangle className="h-3 w-3" /> {stats.totalWinCount} / {MIN_SAMPLE_WINS_FOR_TUNING} #1 Wins
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300">
                  <CheckCircle2 className="h-3 w-3" /> {stats.totalWinCount} / {MIN_SAMPLE_WINS_FOR_TUNING} #1 Wins (Tuning Active)
                </span>
              )}
            </div>
          </div>

          {/* Statistical Significance Progress Bar (XX / 100 #1 Wins) */}
          <div className="mt-2.5 rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2">
            <div className="mb-1 flex items-center justify-between text-[11px] tabular-nums">
              <span className="font-semibold text-slate-300">
                Weight-Tuning Sample Progress:{' '}
                <strong className={stats.totalWinCount >= MIN_SAMPLE_WINS_FOR_TUNING ? 'text-emerald-300' : 'text-amber-300'}>
                  {stats.totalWinCount} / {MIN_SAMPLE_WINS_FOR_TUNING} #1 Wins
                </strong>
              </span>
              <span className="text-[10px] text-slate-400">
                {Math.min(100, Math.round((stats.totalWinCount / MIN_SAMPLE_WINS_FOR_TUNING) * 100))}% of minimum threshold
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
              <div
                className={`h-full rounded-full transition-all ${
                  stats.totalWinCount >= MIN_SAMPLE_WINS_FOR_TUNING ? 'bg-emerald-500' : 'bg-amber-400'
                }`}
                style={{ width: `${Math.min(100, (stats.totalWinCount / MIN_SAMPLE_WINS_FOR_TUNING) * 100)}%` }}
              />
            </div>
          </div>

          <p className="mb-2.5 mt-2 text-[11px] text-slate-400">
            All 25 factors shown. <strong>Populated %</strong> tracks genuine underlying input data (including valid neutral 5.0 readings such as fair tracks or standard spacing) separately from missing fallbacks. Signals unlock at 100+ #1 Wins (Δ ≥ +0.5 → Boost, ≤ −0.5 → Trim).
          </p>
          <div className="max-h-80 overflow-y-auto pr-1">
            <table className="w-full text-left text-[11px]">
              <thead className="sticky top-0 bg-slate-900 text-slate-400">
                <tr>
                  <th className="py-1.5">Factor (25)</th>
                  <th className="py-1.5">Source</th>
                  <th className="py-1.5 text-right">Populated %</th>
                  <th className="py-1.5 text-right">Win vs Loss</th>
                  <th className="py-1.5 text-right">Signal</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 tabular-nums">
                {stats.factorDiagnostics.map((f) => (
                  <tr key={f.key} className={f.populatedCount === 0 ? 'opacity-65' : ''}>
                    <td className="py-1.5 pr-2 font-medium text-slate-200">{f.label}</td>
                    <td className="py-1.5 pr-2">
                      {f.populatedCount > 0 ? (
                        <span className="rounded bg-emerald-500/15 px-1.5 py-0.2 text-[9px] font-bold uppercase text-emerald-300 ring-1 ring-emerald-500/30">
                          POPULATED
                        </span>
                      ) : (
                        <span className="rounded bg-slate-800 px-1.5 py-0.2 text-[9px] font-bold uppercase text-slate-400 ring-1 ring-slate-700">
                          MISSING
                        </span>
                      )}
                    </td>
                    <td className="py-1.5 pr-2 text-right text-slate-300">
                      <span
                        className={
                          f.populatedPct >= 50
                            ? 'font-semibold text-emerald-300'
                            : f.populatedPct > 0
                            ? 'text-sky-300'
                            : 'text-slate-500'
                        }
                      >
                        {f.populatedPct.toFixed(0)}%
                      </span>
                      <span className="ml-1 text-[10px] text-slate-500">({f.populatedCount})</span>
                    </td>
                    <td className="py-1.5 pr-2 text-right text-slate-300">
                      {f.populatedCount > 0 ? (
                        <>
                          {f.avgWinScore.toFixed(1)} vs {f.avgLossScore.toFixed(1)}{' '}
                          <span className={f.edgeDelta >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                            ({f.edgeDelta >= 0 ? '+' : ''}
                            {f.edgeDelta.toFixed(1)})
                          </span>
                        </>
                      ) : (
                        <span className="text-slate-500">—</span>
                      )}
                    </td>
                    <td className="py-1.5 text-right">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          f.recommendation === 'Boost Weight'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : f.recommendation === 'Trim Weight'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'bg-slate-800 text-slate-400'
                        }`}
                      >
                        {f.recommendation}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
      </div>

      {/* Settled Bets Ledger — All 9 Bet Types, Filters & Expandable Overrides */}
      <div className="overflow-hidden rounded-2xl border border-slate-800 bg-slate-900/70">
        <div className="border-b border-slate-800 px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-1.5 text-sm font-bold text-white">
                <Edit3 className="h-4 w-4 text-emerald-400" /> Settled Bets Ledger &amp; Manual Actual-Dividend Overrides
              </h3>
              <p className="text-xs text-slate-400">
                {coreOnly
                  ? 'Showing Core Profitable scope (VIC, NSW, SA · Win, Overlays, Exacta, Trifecta). Click any row to inspect combos or override dividends.'
                  : 'Click any row to inspect full combos/returns and override actual bookmaker odds or exotic dividends for all 9 bet types.'}
              </p>
            </div>
            {Object.keys(overrides).length > 0 && (
              <button
                type="button"
                onClick={resetAllOverrides}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-700"
              >
                <RotateCcw className="h-3.5 w-3.5" /> Reset Overrides ({Object.keys(overrides).length})
              </button>
            )}
          </div>

          {/* Bet Type Filter Pills + Won Only Toggle */}
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {visibleLedgerFilters.map((bf) => (
                <button
                  key={bf.key}
                  type="button"
                  onClick={() => setLedgerBetFilter(bf.key)}
                  className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${
                    ledgerBetFilter === bf.key
                      ? 'bg-emerald-500 text-slate-950'
                      : 'border border-slate-800 bg-slate-950/70 text-slate-400 hover:border-slate-700 hover:text-slate-200'
                  }`}
                >
                  {bf.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => setWonOnly((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1 text-[11px] font-bold transition ${
                wonOnly
                  ? 'border-emerald-500 bg-emerald-500/20 text-emerald-300'
                  : 'border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200'
              }`}
            >
              <Trophy className="h-3.5 w-3.5" /> Won Only {wonOnly ? 'ON' : 'OFF'}
            </button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 bg-slate-950/60 text-[11px] uppercase tracking-wider text-slate-400">
              <tr>
                <th className="px-3 py-2.5">Date / Race</th>
                <th className="px-3 py-2.5">Conditions</th>
                <th className="px-3 py-2.5">#1 Selection / Quaddie</th>
                <th className="px-3 py-2.5">All Bet Outcomes (Click Row for Combos &amp; Overrides)</th>
                <th className="px-3 py-2.5 text-right">Row Net</th>
                <th className="px-3 py-2.5"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70 tabular-nums">
              {ledgerRows.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-xs text-slate-500">
                    No settled bets match this bet type / Won Only filter.
                  </td>
                </tr>
              ) : (
                ledgerRows.map(({ settlement: s, allBets, matchingBets }) => {
                  const isOpen = expandedRowId === s.settlement_id;
                  // Row Net sums matching non-overlapping bets (exclude win_overlay if win_all is also in matchingBets)
                  const hasWinAll = matchingBets.some((b) => b.betKey === 'win_all');
                  const rowNet = matchingBets
                    .filter((b) => !(hasWinAll && b.betKey === 'win_overlay'))
                    .reduce((acc, b) => acc + b.profit, 0);

                  return (
                    <React.Fragment key={s.settlement_id}>
                      <tr
                        onClick={() => setExpandedRowId(isOpen ? null : s.settlement_id)}
                        className={`cursor-pointer transition hover:bg-slate-800/45 ${
                          isOpen ? 'bg-slate-800/35' : ''
                        }`}
                      >
                        <td className="px-3 py-2.5">
                          <div className="font-semibold text-slate-100">
                            {s.meeting_name} {s.kind === 'quaddie' ? 'Quaddie' : `R${s.race_number}`}
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                            <span>
                              {s.date} · {s.tier}
                            </span>
                            <span
                              className={`rounded px-1 py-0.2 text-[9px] font-bold uppercase ${
                                getSettlementModelVersion(s) === 'v1.2'
                                  ? 'bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40'
                                  : getSettlementModelVersion(s) === 'v1.1'
                                  ? 'bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/30'
                                  : 'bg-slate-800 text-slate-400'
                              }`}
                            >
                              {getSettlementModelVersion(s)}
                            </span>
                            {modelView !== 'v1.0' && s.shadow_v1_0?.rank_changed && (
                              <span
                                title={`Shadow v1.0 #1 pick was #${s.shadow_v1_0.top_runner_number} ${s.shadow_v1_0.top_runner_name || ''}`}
                                className="rounded bg-sky-500/15 px-1 py-0.2 text-[9px] font-semibold text-sky-300 ring-1 ring-sky-500/30"
                              >
                                ≠ v1.0 (#{s.shadow_v1_0.top_runner_number})
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-[11px] text-slate-300">
                          {s.track_condition} · {s.distance_band} · {s.fluc_direction}
                        </td>
                        <td className="px-3 py-2.5">
                          {s.kind === 'quaddie' && s.quaddie ? (
                            <div>
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-mono text-xs font-bold text-emerald-300">
                                  {s.quaddie.display}
                                </span>
                                <span
                                  className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                    s.quaddie.void || s.quaddie.status === 'VOID'
                                      ? 'bg-amber-500/20 text-amber-300'
                                      : s.quaddie.won
                                      ? 'bg-emerald-500/20 text-emerald-300'
                                      : 'bg-rose-500/15 text-rose-300'
                                  }`}
                                >
                                  {s.quaddie.void || s.quaddie.status === 'VOID'
                                    ? 'VOID'
                                    : s.quaddie.won
                                    ? 'W'
                                    : 'L'}
                                </span>
                                {s.quaddie.legs_won !== undefined && !s.quaddie.void && s.quaddie.status !== 'VOID' && (
                                  <span className="text-[10px] text-slate-400">
                                    ({s.quaddie.legs_won}/4 legs)
                                  </span>
                                )}
                                {(s.quaddie.has_substitutions || (s.quaddie.substitutions && s.quaddie.substitutions.length > 0)) && (
                                  <span
                                    title={(s.quaddie.substitutions || [])
                                      .map(
                                        (sub) =>
                                          `${sub.race_number ? `R${sub.race_number}` : `Leg ${sub.leg}`}: #${sub.scratched} SCR → ${
                                            sub.sub !== null && sub.sub !== undefined ? `#${sub.sub}` : 'UNRESOLVED'
                                          }${sub.duplicate_share ? ' (2× share)' : ''}`
                                      )
                                      .join(' | ')}
                                    className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[9px] font-bold uppercase text-sky-300 ring-1 ring-sky-500/30"
                                  >
                                    SUB
                                    {(s.quaddie.substitutions || []).some((sub) => sub.duplicate_share)
                                      ? ' · 2× SHARE'
                                      : ''}
                                  </span>
                                )}
                                {(s.quaddie.abandoned_legs && s.quaddie.abandoned_legs.length > 0 && !s.quaddie.void) && (
                                  <span
                                    title={`Abandoned FD legs: ${s.quaddie.abandoned_legs.map((r) => `R${r}`).join(', ')}`}
                                    className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-bold uppercase text-amber-300 ring-1 ring-amber-500/30"
                                  >
                                    FD · {s.quaddie.abandoned_legs.map((r) => `R${r}`).join(',')} ABAND
                                  </span>
                                )}
                              </div>
                            </div>
                          ) : s.win_all ? (
                            <div>
                              <span className="font-semibold text-slate-100">
                                #{s.win_all.runner_number} {s.win_all.runner_name}
                              </span>{' '}
                              <span
                                className={`ml-1 rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                  s.win_all.void || s.win_all.scratched
                                    ? 'bg-amber-500/20 text-amber-300'
                                    : s.win_all.won
                                    ? 'bg-emerald-500/20 text-emerald-300'
                                    : 'bg-slate-800 text-slate-400'
                                }`}
                              >
                                {s.win_all.won
                                  ? '1st · WON'
                                  : formatOrdinal(s.win_all.finish_position, s.win_all.void, s.win_all.scratched)}
                              </span>
                            </div>
                          ) : s.win_skipped_reason ? (
                            <span
                              title={s.win_skipped_reason}
                              className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold uppercase text-amber-300 ring-1 ring-amber-500/30"
                            >
                              SKIP · ODDS-ON &lt; $1.50
                            </span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="px-3 py-2.5">
                          <div className="flex flex-wrap gap-1.5">
                            {matchingBets.map((b) => {
                              const isUnderStakeWin = b.status === 'W' && b.profit < 0;
                              const pillStyle = isUnderStakeWin
                                ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                                : b.status === 'W'
                                ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200'
                                : b.status === 'VOID'
                                ? 'border-amber-500/35 bg-amber-500/10 text-amber-300'
                                : 'border-slate-800 bg-slate-950/70 text-slate-400';
                              return (
                                <span
                                  key={b.betKey}
                                  className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${pillStyle}`}
                                  title={
                                    b.betKey === 'win_overlay'
                                      ? `Subset of Win bets meeting the Live > Rated value overlay threshold (not double-staked $10 in Row Net). ${b.comboText}`
                                      : `${b.label}: ${b.comboText}${
                                          isUnderStakeWin
                                            ? ` (Under-stake hit: returned $${b.effectiveReturn.toFixed(2)} on ${fmtStakeDollar(b.stake)})`
                                            : ''
                                        }`
                                  }
                                >
                                  <span>{b.shortTag}</span>
                                  <strong
                                    className={
                                      isUnderStakeWin
                                        ? 'text-amber-300'
                                        : b.status === 'W'
                                        ? 'text-emerald-300'
                                        : b.status === 'VOID'
                                        ? 'text-amber-300'
                                        : 'text-slate-500'
                                    }
                                  >
                                    {b.status}
                                  </strong>
                                  {b.isPartial && (
                                    <span
                                      className="rounded bg-amber-500/20 px-1 py-0.2 text-[9px] font-bold text-amber-300"
                                      title={`Partial scratching refund: ${b.combosLive ?? '?'}/${b.combosOrig ?? '?'} live · $${b.stake.toFixed(2)} staked · $${(b.refund ?? 0).toFixed(2)} ref`}
                                    >
                                      PARTIAL ${b.stake.toFixed(2)}
                                    </span>
                                  )}
                                  {b.abandonedLegs && b.abandonedLegs.length > 0 && b.status !== 'VOID' && (
                                    <span
                                      className="rounded bg-amber-500/20 px-1 py-0.2 text-[9px] font-bold text-amber-300"
                                      title={`Abandoned FD legs: ${b.abandonedLegs.map((r) => `R${r}`).join(', ')}`}
                                    >
                                      FD
                                    </span>
                                  )}
                                  {b.hasSubstitutions && (
                                    <span
                                      className="rounded bg-sky-500/20 px-1 py-0.2 text-[9px] font-bold text-sky-300"
                                      title={b.subText || 'Substitute runner applied'}
                                    >
                                      SUB{(b.substitutions || []).some((sub) => sub.duplicate_share) ? ' 2×' : ''}
                                    </span>
                                  )}
                                  {b.status === 'W' && b.effectiveReturn > 0 && (
                                    <span className={isUnderStakeWin ? 'text-amber-300' : 'text-emerald-300'}>
                                      ${b.effectiveReturn.toFixed(isUnderStakeWin ? 2 : 0)}
                                    </span>
                                  )}
                                  {b.status !== 'W' && b.officialOdds && b.status !== 'VOID' && (
                                    <span className="text-slate-500">
                                      ${b.officialOdds.toFixed(1)}
                                    </span>
                                  )}
                                  {b.hasOverride && (
                                    <span className="h-1.5 w-1.5 rounded-full bg-sky-400" title="Manual override applied" />
                                  )}
                                </span>
                              );
                            })}
                          </div>
                        </td>
                        <td
                          className={`px-3 py-2.5 text-right font-bold ${
                            rowNet > 0 ? 'text-emerald-400' : rowNet < 0 ? 'text-rose-400' : 'text-slate-400'
                          }`}
                        >
                          {fmtSignedDollar(rowNet)}
                        </td>
                        <td className="px-3 py-2.5 text-slate-400">
                          {isOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                        </td>
                      </tr>

                      {isOpen && (
                        <tr>
                          <td colSpan={6} className="bg-slate-950/90 p-4">
                            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                              <span className="font-bold text-slate-100">
                                Full Bet Breakdown &amp; Actual-Dividend Overrides — {s.meeting_name}{' '}
                                {s.kind === 'quaddie' ? 'Quaddie' : `R${s.race_number}`}
                              </span>
                              {s.top4_order && s.top4_order.length > 0 && (
                                <span className="text-[11px] text-slate-400">
                                  Official Top 4: <strong className="text-slate-200">{s.top4_order.join(' - ')}</strong>
                                </span>
                              )}
                            </div>

                            <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                              {allBets.map((b) => (
                                <div
                                  key={b.betKey}
                                  className="rounded-xl border border-slate-800 bg-slate-900/75 p-3 text-xs"
                                >
                                  <div className="flex items-center justify-between gap-2">
                                    <div className="flex flex-wrap items-center gap-1.5">
                                      <span className="font-bold text-slate-100">{b.label}</span>
                                      {b.hasSubstitutions && (
                                        <span className="rounded bg-sky-500/20 px-1.5 py-0.5 text-[9px] font-bold uppercase text-sky-300 ring-1 ring-sky-500/30">
                                          SUB{(b.substitutions || []).some((sub) => sub.duplicate_share) ? ' · 2× SHARE' : ''}
                                        </span>
                                      )}
                                      {b.abandonedLegs && b.abandonedLegs.length > 0 && b.status !== 'VOID' && (
                                        <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[9px] font-bold uppercase text-amber-300 ring-1 ring-amber-500/30">
                                          FD · {b.abandonedLegs.map((r) => `R${r}`).join(',')} ABAND
                                        </span>
                                      )}
                                    </div>
                                    <div className="flex flex-wrap items-center justify-end gap-1">
                                      {b.isPartial && (
                                        <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold uppercase text-amber-300 ring-1 ring-amber-500/30">
                                          PARTIAL REFUND
                                        </span>
                                      )}
                                      <span
                                        className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                          b.status === 'W' && b.profit < 0
                                            ? 'bg-amber-500/20 text-amber-300'
                                            : b.status === 'W'
                                            ? 'bg-emerald-500/20 text-emerald-300'
                                            : b.status === 'VOID'
                                            ? 'bg-amber-500/20 text-amber-300'
                                            : 'bg-slate-800 text-slate-400'
                                        }`}
                                      >
                                        {b.status === 'W' && b.profit < 0
                                          ? 'WON (UNDER STAKE)'
                                          : b.status === 'W'
                                          ? 'WON'
                                          : b.status === 'VOID'
                                          ? 'VOID ($0)'
                                          : 'LOST'}
                                      </span>
                                    </div>
                                  </div>
                                  <div className="mt-1 font-mono text-[11px] text-slate-200">
                                    {renderComboWithScratchings(b.comboText, b.scratchedRunners)}
                                  </div>
                                  {b.subText && <div className="mt-0.5 text-[10px] text-slate-400">{b.subText}</div>}
                                  {b.hasSubstitutions && b.substitutions && b.substitutions.length > 0 && (
                                    <div className="mt-1.5 rounded-lg border border-sky-500/25 bg-sky-950/20 px-2 py-1 text-[10px] text-sky-200">
                                      <span className="font-bold uppercase tracking-wide text-sky-300">
                                        Quaddie Substitutes:
                                      </span>{' '}
                                      {b.substitutions
                                        .map((sub) => {
                                          const legLbl = sub.race_number ? `R${sub.race_number}` : `Leg ${sub.leg}`;
                                          const subLbl =
                                            sub.sub !== null && sub.sub !== undefined
                                              ? `#${sub.sub}${sub.sub_name ? ` ${sub.sub_name}` : ''}`
                                              : 'UNRESOLVED';
                                          return `${legLbl}: #${sub.scratched} SCR → ${subLbl}${
                                            sub.duplicate_share ? ' (2× share)' : ''
                                          }`;
                                        })
                                        .join(' · ')}
                                    </div>
                                  )}

                                  <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-slate-800 pt-2">
                                    <div className="text-[11px] text-slate-300">
                                      Stake {fmtStakeDollar(b.stake)}
                                      {b.isPartial && b.refund ? ` (+$${b.refund.toFixed(2)} ref)` : ''} → Return{' '}
                                      <strong className="text-white">${b.effectiveReturn.toFixed(2)}</strong>{' '}
                                      <span className={b.profit >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                                        ({fmtSignedDollar(b.profit)})
                                      </span>
                                    </div>
                                    {b.status !== 'VOID' && b.betKey !== 'win_overlay' && (
                                      <div className="flex items-center gap-1">
                                        <span className="text-[10px] text-slate-500">
                                          {b.isFlexi ? 'Div $' : 'Odds $'}
                                        </span>
                                        <input
                                          type="number"
                                          step={b.isFlexi ? '0.5' : '0.05'}
                                          placeholder={b.officialOdds ? b.officialOdds.toFixed(2) : 'Override'}
                                          value={overrides[b.overrideKey] ?? ''}
                                          onClick={(e) => e.stopPropagation()}
                                          onChange={(e) => updateOverrideByKey(b.overrideKey, e.target.value)}
                                          className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-right text-[11px] text-slate-100 focus:border-emerald-500 focus:outline-none"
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
    </div>
  );
}
