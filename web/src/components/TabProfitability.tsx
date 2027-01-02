import { useEffect, useMemo, useRef, useState } from 'react';
import type { MeetingDoc, RaceDoc, SettlementDoc } from '../lib/types';
import { fetchRacesByDate, isFirebaseConfigured } from '../lib/firebase';
import {
  CORE_PROFITABLE_STATES,
  buildStateLookup,
  filterSettlements,
  loadOddsOverrides,
  saveOddsOverrides,
  type OddsOverrideMap,
  type ProfitabilityFilters,
} from '../lib/profitability';
import {
  applyHistoryScopeToSettlements,
  type HistoryScope,
} from '../lib/historyScope';
import { getVisibleExotics, getVisibleMeetingMultis } from '../lib/betVisibility';
import { useIsMdUp } from '../lib/useIsMdUp';
import {
  buildEquityCurveSeries,
  buildExoticsEquitySeries,
  buildSettledTicketRows,
  computeCrossFilteredBreakdowns,
  computeDailyPnlEntries,
  computeReconciledSummary,
  filterSettlementsBySlice,
  filterSettlementsByTimeframe,
  filterTicketRows,
  getTimeframeCounts,
  type BreakdownDimension,
  type ExoticSeriesKey,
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
  races?: RaceDoc[];
  auditMeetings?: MeetingDoc[];
  auditRaces?: RaceDoc[];
  selectedDate?: string;
  historyScope?: HistoryScope;
  onHistoryScopeChange?: (next: HistoryScope) => void;
  loading?: boolean;
  loadingAuditRaces?: boolean;
  onRequestAuditRaces?: () => void;
  isDark?: boolean;
  onOpenRatingsHelp?: () => void;
  onNavigateModel?: () => void;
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

const EMPTY_SLICE: ActiveSliceFilter = {
  state: [],
  oddsBand: [],
  conditionBand: [],
  distanceBand: [],
  date: null,
};

export function TabProfitability({
  settlements,
  races = [],
  auditMeetings = [],
  auditRaces = [],
  historyScope: controlledHistoryScope,
  onHistoryScopeChange,
  loading = false,
  isDark = false,
  onOpenRatingsHelp,
  onNavigateModel,
}: Props) {
  const isMdUp = useIsMdUp();
  const todayIso = useMemo(() => getTodaySydneyIso(), []);

  const [internalHistoryScope, setInternalHistoryScope] = useState<HistoryScope>('v2.0_live');
  const historyScope = controlledHistoryScope ?? internalHistoryScope;
  const isV20Scope = historyScope === 'v2.0_live';
  const [coreOnly, setCoreOnly] = useState<boolean>(true);
  const [timeframe, setTimeframe] = useState<ResultsTimeframe>('all');
  const [showLegacyOverlay, setShowLegacyOverlay] = useState<boolean>(false);
  const [showTrackedExotics, setShowTrackedExotics] = useState<boolean>(false);

  const [outcomeFilter, setOutcomeFilter] = useState<ResultOutcomeFilter>('all');
  const [sliceFilter, setSliceFilter] = useState<ActiveSliceFilter>(EMPTY_SLICE);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [overrides, setOverrides] = useState<OddsOverrideMap>(() => loadOddsOverrides());

  const prevScopeRef = useRef<HistoryScope>(historyScope);
  useEffect(() => {
    if (prevScopeRef.current === historyScope) return;
    prevScopeRef.current = historyScope;
    setTimeframe('all');
    setSliceFilter(EMPTY_SLICE);
    setOutcomeFilter('all');
    setSearchQuery('');
  }, [historyScope]);

  const handleSelectHistoryScope = (nextScope: HistoryScope) => {
    setInternalHistoryScope(nextScope);
    onHistoryScopeChange?.(nextScope);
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
    const toggleList = (cur: string[], val: string) =>
      val === '__ALL__' ? [] : cur.includes(val) ? cur.filter((x) => x !== val) : [...cur, val];
    setSliceFilter((prev) => {
      if (dim === 'state') return { ...prev, state: toggleList(prev.state, value) };
      if (dim === 'odds') return { ...prev, oddsBand: toggleList(prev.oddsBand, value) };
      if (dim === 'condition') return { ...prev, conditionBand: toggleList(prev.conditionBand, value) };
      if (dim === 'distance') return { ...prev, distanceBand: toggleList(prev.distanceBand, value) };
      return { ...prev, date: value === '__ALL__' || prev.date === value ? null : value };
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

  const stateLookup = useMemo(() => {
    const base = buildStateLookup(auditMeetings, auditRaces);
    // Seed direct `settlement.state` (including OPP-14 quaddie_doc.state) so state filters work
    // even before deferred auditMeetings/auditRaces finish loading.
    for (const s of settlements) {
      const st = (s.state || '').trim().toUpperCase();
      if (!st || st === 'AUS') continue;
      if (s.race_id && !base.has(s.race_id)) base.set(s.race_id, st);
      if (s.date && s.meeting_slug && !base.has(`${s.date}_${s.meeting_slug}`)) {
        base.set(`${s.date}_${s.meeting_slug}`, st);
      }
      if (s.meeting_slug && !base.has(s.meeting_slug.toLowerCase())) {
        base.set(s.meeting_slug.toLowerCase(), st);
      }
    }
    return base;
  }, [auditMeetings, auditRaces, settlements]);

  // 1. Unified history scope (v2.0 Live 1 Jan+ / v1.2 Archive 23–31 Dec / Legacy v1.0 / All)
  const versionScoped = useMemo(
    () => applyHistoryScopeToSettlements(settlements, historyScope),
    [settlements, historyScope]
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

  // 4. Timeframe-sliced settlements (baseline before breakdown/date cross-filters)
  const timeScoped = useMemo(
    () => filterSettlementsByTimeframe(trackScoped, effectiveTimeframe, todayIso),
    [trackScoped, effectiveTimeframe, todayIso]
  );

  // 4b. Full-dashboard cross-filtered cohort (State / Odds Band / Condition / Distance / Date)
  const dashboardScoped = useMemo(
    () => filterSettlementsBySlice(timeScoped, sliceFilter, stateLookup),
    [timeScoped, sliceFilter, stateLookup]
  );

  // 5. Reconciled returns summary (exact resulted vs staked vs skipped)
  const summary = useMemo(
    () => computeReconciledSummary(dashboardScoped, overrides),
    [dashboardScoped, overrides]
  );

  // 6. Equity Curve + Legacy paired benchmark + Recent Form strip
  const showPairedLegacy = historyScope !== 'v1.0_legacy';
  const equitySeries = useMemo(
    () => buildEquityCurveSeries(dashboardScoped, overrides, showPairedLegacy),
    [dashboardScoped, overrides, showPairedLegacy]
  );

  // 6b. Dedicated Exotics Equity Series (isolated from Top Picks Win).
  // Under v2.0 Live, prominent exotics (`trifecta`, `first4`) are visible directly by default
  // without requiring a `Tracked Exotics On` toggle; silent types remain hidden.
  // Under archived/legacy scopes, non-SRM exotics are toggleable via `showTrackedExotics`.
  const exoticsVisible = isV20Scope || showTrackedExotics;
  const allowedExoticSeriesKeys = useMemo<ExoticSeriesKey[] | undefined>(() => {
    if (!isV20Scope) return undefined;
    return [...getVisibleExotics(), ...getVisibleMeetingMultis()];
  }, [isV20Scope]);

  const exoticsEquitySeries = useMemo(
    () =>
      exoticsVisible
        ? buildExoticsEquitySeries(dashboardScoped, showPairedLegacy, allowedExoticSeriesKeys)
        : null,
    [exoticsVisible, dashboardScoped, showPairedLegacy, allowedExoticSeriesKeys]
  );

  // 8. Multi-dimension Breakdowns (cross-filter semantics: own filter excluded so sibling rows stay visible for toggling)
  const breakdowns = useMemo(
    () => computeCrossFilteredBreakdowns(timeScoped, sliceFilter, stateLookup, overrides),
    [timeScoped, sliceFilter, stateLookup, overrides]
  );

  // 9. Daily P/L calendar entries (excludes own date filter so sibling days remain toggleable while reflecting State/Odds/Cond/Dist)
  const dailyEntries = useMemo(() => {
    const forDaily = filterSettlementsBySlice(timeScoped, sliceFilter, stateLookup, 'date');
    return computeDailyPnlEntries(forDaily, overrides);
  }, [timeScoped, sliceFilter, stateLookup, overrides]);

  // 10. Separate Exotics summary cards (prominent exotics directly on v2.0 Live; toggleable on archived scopes)
  const passiveExotics = useMemo<PassiveExoticSummaryItem[]>(() => {
    if (!exoticsVisible || !exoticsEquitySeries) return [];
    return exoticsEquitySeries.availableTypes
      .map((k) => exoticsEquitySeries.byType[k])
      .filter((t) => t && t.bets > 0)
      .map((t) => ({
        key: t.key,
        label: t.label,
        bets: t.bets,
        wins: t.wins,
        staked: t.staked,
        netProfit: t.netProfit,
        potPct: t.potPct,
      }));
  }, [exoticsVisible, exoticsEquitySeries]);

  const [lazySilkRacesByDate, setLazySilkRacesByDate] = useState<Record<string, RaceDoc[]>>({});
  const attemptedSilkDatesRef = useRef<Set<string>>(new Set());

  const silkRaces = useMemo(() => {
    const byId = new Map<string, RaceDoc>();
    for (const r of auditRaces) {
      if (r.race_id) byId.set(r.race_id, r);
    }
    for (const batch of Object.values(lazySilkRacesByDate)) {
      for (const r of batch) {
        if (r.race_id) byId.set(r.race_id, r);
      }
    }
    for (const r of races) {
      if (r.race_id) byId.set(r.race_id, r);
    }
    return Array.from(byId.values());
  }, [races, auditRaces, lazySilkRacesByDate]);

  useEffect(() => {
    if (!isFirebaseConfigured || dashboardScoped.length === 0) return;
    const loadedDates = new Set<string>();
    const loadedRaceIds = new Set<string>();
    for (const r of silkRaces) {
      if (r.race_id) loadedRaceIds.add(r.race_id);
      if (r.date) loadedDates.add(r.date.slice(0, 10));
    }

    const missingDates: string[] = [];
    for (const s of dashboardScoped) {
      if (s.kind !== 'race' || !s.date) continue;
      const d = s.date.slice(0, 10);
      if (!d || attemptedSilkDatesRef.current.has(d)) continue;
      if (s.win_silk_url || s.win_all?.silk_url) continue;
      if (s.race_id && loadedRaceIds.has(s.race_id)) continue;
      if (loadedDates.has(d)) continue;
      if (!missingDates.includes(d)) missingDates.push(d);
    }

    if (missingDates.length === 0) return;
    // Cap lazy silk fetches to visible newest dates (max 4 unique dates per scope change, 1 batch per date)
    const datesToFetch = missingDates.sort((a, b) => b.localeCompare(a)).slice(0, 4);
    datesToFetch.forEach((d) => attemptedSilkDatesRef.current.add(d));

    let cancelled = false;
    Promise.all(
      datesToFetch.map(async (d) => {
        try {
          const fetched = await fetchRacesByDate(d);
          return [d, fetched] as const;
        } catch {
          return [d, [] as RaceDoc[]] as const;
        }
      })
    ).then((results) => {
      if (cancelled) return;
      setLazySilkRacesByDate((prev) => {
        const next = { ...prev };
        let changed = false;
        for (const [d, fetched] of results) {
          if (fetched.length > 0) {
            next[d] = fetched;
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    });

    return () => {
      cancelled = true;
    };
  }, [dashboardScoped, silkRaces]);

  // 11. Unified Settled Ticket Rows + Ledger-local Outcome/Search Filters
  const allTicketRows = useMemo(
    () => buildSettledTicketRows(dashboardScoped, stateLookup, overrides, silkRaces),
    [dashboardScoped, stateLookup, overrides, silkRaces]
  );

  const filteredTicketRows = useMemo(
    () =>
      filterTicketRows(allTicketRows, {
        outcome: outcomeFilter,
        query: searchQuery,
      }),
    [allTicketRows, outcomeFilter, searchQuery]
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
    historyScope,
    onHistoryScopeChange: handleSelectHistoryScope,
    coreOnly,
    onToggleCoreOnly: handleToggleCoreOnly,
    timeframe: effectiveTimeframe,
    onTimeframeChange: handleTimeframeChange,
    timeframeCounts,
    showLegacyOverlay,
    onToggleLegacyOverlay: () => setShowLegacyOverlay((v) => !v),
    showTrackedExotics: exoticsVisible,
    onToggleTrackedExotics: () => setShowTrackedExotics((v) => !v),
    passiveExotics,
    exoticsEquitySeries,
    summary,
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
    onNavigateModel,
  };

  return isMdUp ? (
    <DesktopResultsView {...sharedProps} />
  ) : (
    <MobileResultsView {...sharedProps} />
  );
}
