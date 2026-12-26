import { useEffect, useMemo, useRef, useState } from 'react';
import type { MeetingDoc, RaceDoc, SettlementDoc } from '../lib/types';
import {
  CORE_PROFITABLE_STATES,
  PASSIVE_SHADOW_CATEGORIES,
  applyModelVersionView,
  buildStateLookup,
  computeProfitability,
  filterSettlements,
  getSettlementModelVersion,
  loadOddsOverrides,
  saveOddsOverrides,
  type ModelVersionView,
  type OddsOverrideMap,
  type ProfitabilityFilters,
} from '../lib/profitability';
import { PLAIN_CATEGORY_LABELS } from '../lib/plainLabels';
import { computeClvAndCalibration } from '../lib/modelMetrics';
import {
  buildEquityCurveSeries,
  buildSettledTicketRows,
  computeDailyPnlEntries,
  computeDimensionBreakdowns,
  computeReconciledSummary,
  filterSettlementsByTimeframe,
  filterTicketRows,
  getTimeframeCounts,
  type BreakdownDimension,
  type ResultOutcomeFilter,
  type ResultsTimeframe,
} from '../lib/resultsAnalytics';
import {
  DesktopResultsView,
  type ActiveSliceFilter,
  type PassiveExoticSummaryItem,
} from './DesktopResultsView';
import { MobileResultsView } from './MobileResultsView';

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

function getTodaySydneyIso(): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Australia/Sydney',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

function useIsMdUp(): boolean {
  const [isMdUp, setIsMdUp] = useState<boolean>(() =>
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(min-width: 768px)').matches
      : true
  );
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(min-width: 768px)');
    const onChange = (e: MediaQueryListEvent) => setIsMdUp(e.matches);
    setIsMdUp(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return isMdUp;
}

const EMPTY_SLICE: ActiveSliceFilter = {
  state: null,
  oddsBand: null,
  conditionBand: null,
  distanceBand: null,
  date: null,
};

export function TabProfitability({
  settlements,
  auditMeetings = [],
  auditRaces = [],
  loading = false,
  isDark = false,
  onOpenRatingsHelp,
}: Props) {
  const isMdUp = useIsMdUp();
  const todayIso = useMemo(() => getTodaySydneyIso(), []);

  const [modelView, setModelView] = useState<ModelVersionView>('v1.2');
  const [coreOnly, setCoreOnly] = useState<boolean>(true);
  const [timeframe, setTimeframe] = useState<ResultsTimeframe>('all');
  const [showLegacyOverlay, setShowLegacyOverlay] = useState<boolean>(false);
  const [showTrackedExotics, setShowTrackedExotics] = useState<boolean>(false);

  const [outcomeFilter, setOutcomeFilter] = useState<ResultOutcomeFilter>('all');
  const [sliceFilter, setSliceFilter] = useState<ActiveSliceFilter>(EMPTY_SLICE);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [overrides, setOverrides] = useState<OddsOverrideMap>(() => loadOddsOverrides());

  const initializedViewRef = useRef<boolean>(false);

  useEffect(() => {
    if (initializedViewRef.current || settlements.length === 0) return;
    initializedViewRef.current = true;
    const hasV12 = settlements.some((s) => getSettlementModelVersion(s) === 'v1.2');
    if (!hasV12) {
      setModelView('all');
      setCoreOnly(true);
    }
  }, [settlements]);

  const handleSelectModelView = (nextView: ModelVersionView) => {
    setModelView(nextView);
    setTimeframe('all');
    setSliceFilter(EMPTY_SLICE);
    setOutcomeFilter('all');
    setSearchQuery('');
    if (nextView === 'v1.2') {
      setCoreOnly(true);
    } else {
      setCoreOnly(false);
    }
  };

  const handleToggleCoreOnly = (enable: boolean) => {
    setCoreOnly(enable);
    setSliceFilter(EMPTY_SLICE);
  };

  const handleTimeframeChange = (tf: ResultsTimeframe) => {
    setTimeframe(tf);
    setSliceFilter((prev) => ({ ...prev, date: null }));
  };

  const handleToggleSlice = (dim: BreakdownDimension | 'date', value: string) => {
    setSliceFilter((prev) => {
      if (dim === 'state') return { ...prev, state: prev.state === value ? null : value };
      if (dim === 'odds') return { ...prev, oddsBand: prev.oddsBand === value ? null : value };
      if (dim === 'condition') {
        return { ...prev, conditionBand: prev.conditionBand === value ? null : value };
      }
      if (dim === 'distance') {
        return { ...prev, distanceBand: prev.distanceBand === value ? null : value };
      }
      return { ...prev, date: prev.date === value ? null : value };
    });
  };

  const handleClearAllFilters = () => {
    setSliceFilter(EMPTY_SLICE);
    setOutcomeFilter('all');
    setSearchQuery('');
  };

  const handleUpdateOverride = (oKey: string, val: string) => {
    setOverrides((prev) => {
      const next = { ...prev };
      const parsed = Number.parseFloat(val);
      if (!val.trim() || !Number.isFinite(parsed) || parsed <= 1.0) {
        delete next[oKey];
      } else {
        next[oKey] = Math.round(parsed * 100) / 100;
      }
      saveOddsOverrides(next);
      return next;
    });
  };

  const handleResetOverrides = () => {
    setOverrides({});
    saveOddsOverrides({});
  };

  const stateLookup = useMemo(
    () => buildStateLookup(auditMeetings, auditRaces),
    [auditMeetings, auditRaces]
  );

  // 1. Model version scope (v1.2 / v1.0 / v1.1 / all)
  const versionScoped = useMemo(
    () => applyModelVersionView(settlements, modelView),
    [settlements, modelView]
  );

  // 2. Track scope (Main Tracks Core 5 vs All Tracks)
  const trackScoped = useMemo(() => {
    const pf: ProfitabilityFilters = {
      states: coreOnly ? [...CORE_PROFITABLE_STATES] : [],
      trackCondition: 'All',
      distanceBand: 'All',
      flucDirection: 'All',
      tier: 'All',
    };
    return filterSettlements(versionScoped, pf, stateLookup);
  }, [versionScoped, coreOnly, stateLookup]);

  // 3. Timeframe counts (in-memory, 0 extra Firestore reads)
  const timeframeCounts = useMemo(
    () => getTimeframeCounts(trackScoped, todayIso),
    [trackScoped, todayIso]
  );

  // Auto-recover if the active timeframe becomes empty after changing scope/version
  const effectiveTimeframe: ResultsTimeframe =
    timeframe !== 'all' && timeframeCounts[timeframe] === 0 ? 'all' : timeframe;

  // 4. Timeframe-sliced settlements
  const timeScoped = useMemo(
    () => filterSettlementsByTimeframe(trackScoped, effectiveTimeframe, todayIso),
    [trackScoped, effectiveTimeframe, todayIso]
  );

  // 5. Reconciled returns summary (exact resulted vs staked vs skipped)
  const summary = useMemo(
    () => computeReconciledSummary(timeScoped, overrides),
    [timeScoped, overrides]
  );

  // 6. Model Health (CLV vs Closing SP + Log-Loss & Brier vs Legacy shadow)
  const clvCal = useMemo(
    () =>
      computeClvAndCalibration(timeScoped, {
        compareShadow: modelView === 'v1.2' || modelView === 'v1.1',
        auditRaces,
      }),
    [timeScoped, modelView, auditRaces]
  );

  // 7. Equity Curve + Legacy paired benchmark + Recent Form strip
  const equitySeries = useMemo(
    () =>
      buildEquityCurveSeries(
        timeScoped,
        overrides,
        modelView === 'v1.2' || modelView === 'v1.1'
      ),
    [timeScoped, overrides, modelView]
  );

  // 8. Multi-dimension Breakdowns (State / Odds Band / Track Condition / Distance)
  const breakdowns = useMemo(
    () => computeDimensionBreakdowns(timeScoped, stateLookup, overrides),
    [timeScoped, stateLookup, overrides]
  );

  // 9. Daily P/L calendar entries
  const dailyEntries = useMemo(
    () => computeDailyPnlEntries(timeScoped, overrides),
    [timeScoped, overrides]
  );

  // 10. Optional Passive Exotics summary (only computed when toggle is ON)
  const passiveExotics = useMemo<PassiveExoticSummaryItem[]>(() => {
    if (!showTrackedExotics) return [];
    const prof = computeProfitability(
      timeScoped,
      overrides,
      [...PASSIVE_SHADOW_CATEGORIES],
      [...PASSIVE_SHADOW_CATEGORIES],
      auditRaces
    );
    return prof.categories
      .filter((c) => PASSIVE_SHADOW_CATEGORIES.includes(c.key) && c.bets > 0)
      .map((c) => ({
        key: c.key,
        label: PLAIN_CATEGORY_LABELS[c.key] || c.label,
        bets: c.bets,
        wins: c.wins,
        netProfit: c.netProfit,
        potPct: c.potPct,
      }));
  }, [showTrackedExotics, timeScoped, overrides, auditRaces]);

  // 11. Unified Settled Ticket Rows + Active Ledger Filters
  const allTicketRows = useMemo(
    () => buildSettledTicketRows(timeScoped, stateLookup, overrides, auditRaces),
    [timeScoped, stateLookup, overrides, auditRaces]
  );

  const filteredTicketRows = useMemo(
    () =>
      filterTicketRows(allTicketRows, {
        outcome: outcomeFilter,
        state: sliceFilter.state,
        oddsBand: sliceFilter.oddsBand,
        conditionBand: sliceFilter.conditionBand,
        distanceBand: sliceFilter.distanceBand,
        date: sliceFilter.date,
        query: searchQuery,
      }),
    [allTicketRows, outcomeFilter, sliceFilter, searchQuery]
  );

  if (loading && settlements.length === 0) {
    return (
      <div className="space-y-3.5">
        <div className="h-12 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
        <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-[minmax(0,1fr)_350px]">
          <div className="h-72 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          <div className="h-72 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
        </div>
        <div className="h-56 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
      </div>
    );
  }

  const sharedProps = {
    modelView,
    onSelectModelView: handleSelectModelView,
    coreOnly,
    onToggleCoreOnly: handleToggleCoreOnly,
    timeframe: effectiveTimeframe,
    onTimeframeChange: handleTimeframeChange,
    timeframeCounts,
    showLegacyOverlay,
    onToggleLegacyOverlay: () => setShowLegacyOverlay((v) => !v),
    showTrackedExotics,
    onToggleTrackedExotics: () => setShowTrackedExotics((v) => !v),
    passiveExotics,
    summary,
    clvCal,
    equitySeries,
    breakdowns,
    dailyEntries,
    ticketRows: filteredTicketRows,
    totalRaceCountInScope: allTicketRows.length,
    outcomeFilter,
    onOutcomeFilterChange: setOutcomeFilter,
    sliceFilter,
    onToggleSlice: handleToggleSlice,
    onClearAllFilters: handleClearAllFilters,
    searchQuery,
    onSearchQueryChange: setSearchQuery,
    overrides,
    onUpdateOverride: handleUpdateOverride,
    onResetOverrides: handleResetOverrides,
    isDark,
    onOpenRatingsHelp,
  };

  return isMdUp ? (
    <DesktopResultsView {...sharedProps} />
  ) : (
    <MobileResultsView {...sharedProps} />
  );
}
