import { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  CalendarClock,
  Cloud,
  Flame,
  HelpCircle,
  LayoutList,
  Moon,
  RefreshCw,
  Sun,
} from 'lucide-react';
import {
  createFullHistoryLoader,
  fetchAllMeetingsForAudit,
  fetchAllRacesForAudit,
  fetchAvailableDates,
  fetchMeetingsByDate,
  fetchRacesByDate,
  fetchSettlements,
  isFirebaseConfigured,
  mergeMeetingsById,
  mergeSettlementsById,
  scopeRequiresFullHistory,
  type FullHistoryLoader,
} from './lib/firebase';
import { loadRaceDayWithGuard } from './lib/raceDayLoader';
import type { MeetingDoc, RaceDoc, SettlementDoc } from './lib/types';
import {
  V2_0_LIVE_START_DATE,
  V1_2_LIVE_START_DATE,
  filterDatesForHistoryScope,
  type HistoryScope,
} from './lib/historyScope';
import { TabToday } from './components/TabToday';
import type { RaceDeepLinkTarget } from './components/TabUpcoming';
import { FormlineLogo } from './components/FormlineLogo';
import type { TodayTierFilter } from './components/DesktopTodayView';

const TabUpcoming = lazy(() =>
  import('./components/TabUpcoming').then((m) => ({ default: m.TabUpcoming }))
);
const TabProfitability = lazy(() =>
  import('./components/TabProfitability').then((m) => ({ default: m.TabProfitability }))
);
const TabModel = lazy(() =>
  import('./components/TabModel').then((m) => ({ default: m.TabModel }))
);
const HowRatingsWorkModal = lazy(() =>
  import('./components/HowRatingsWorkModal').then((m) => ({ default: m.HowRatingsWorkModal }))
);

let demoPreviewModulePromise: Promise<typeof import('./lib/sampleData')> | null = null;
async function loadDemoPreviewData(targetDate?: string) {
  if (!demoPreviewModulePromise) {
    demoPreviewModulePromise = import('./lib/sampleData');
  }
  const mod = await demoPreviewModulePromise;
  return mod.buildDemoPreviewData(targetDate);
}

function TabLoadingFallback() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-[420px] items-center justify-center rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-8 text-sm text-[var(--ink-muted)]"
    >
      Loading view…
    </div>
  );
}

type AppTab = 'today' | 'upcoming' | 'profitability' | 'model';

const THEME_STORAGE_KEY = 'formline_theme';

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

function getInitialTab(): AppTab {
  if (typeof window === 'undefined') return 'today';
  const raw = new URLSearchParams(window.location.search).get('tab')?.toLowerCase();
  if (raw === 'racecards' || raw === 'upcoming') return 'upcoming';
  if (raw === 'results' || raw === 'profitability') return 'profitability';
  if (raw === 'model') return 'model';
  return 'today';
}

function getInitialDarkMode(): boolean {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'dark') return true;
    if (saved === 'light') return false;
  } catch {
    // ignore storage errors
  }
  if (typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  }
  return false;
}

function useIsSmUp(): boolean {
  const [isSmUp, setIsSmUp] = useState<boolean>(() =>
    typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(min-width: 640px)').matches
      : true
  );
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(min-width: 640px)');
    const onChange = (e: MediaQueryListEvent) => setIsSmUp(e.matches);
    setIsSmUp(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return isSmUp;
}

const NAV_ITEMS: { key: AppTab; label: string; icon: typeof Flame }[] = [
  { key: 'today', label: 'Today', icon: Flame },
  { key: 'upcoming', label: 'Racecards', icon: LayoutList },
  { key: 'profitability', label: 'Results', icon: BarChart3 },
  { key: 'model', label: 'Model', icon: Activity },
];

export default function App() {
  const todayIso = getTodaySydneyIso();
  const isSmUp = useIsSmUp();
  const [activeTab, setActiveTab] = useState<AppTab>(getInitialTab);
  const [showRatingsModal, setShowRatingsModal] = useState<boolean>(false);
  const [isDark, setIsDark] = useState<boolean>(getInitialDarkMode);
  const [dates, setDates] = useState<string[]>([todayIso]);
  const [selectedDate, setSelectedDate] = useState<string>(todayIso);
  const [historyScope, setHistoryScope] = useState<HistoryScope>('v2.0_live');
  const [tierFilter, setTierFilter] = useState<TodayTierFilter>('All');
  const [deepLinkTarget, setDeepLinkTarget] = useState<RaceDeepLinkTarget | null>(null);
  const [meetings, setMeetings] = useState<MeetingDoc[]>([]);
  const [races, setRaces] = useState<RaceDoc[]>([]);
  const [settlements, setSettlements] = useState<SettlementDoc[]>([]);
  const [auditMeetings, setAuditMeetings] = useState<MeetingDoc[]>([]);
  const [auditRaces, setAuditRaces] = useState<RaceDoc[]>([]);
  const [loadingRaces, setLoadingRaces] = useState<boolean>(true);
  const [loadingSettlements, setLoadingSettlements] = useState<boolean>(false);
  const [loadingFullHistory, setLoadingFullHistory] = useState<boolean>(false);
  const [loadingAuditRaces, setLoadingAuditRaces] = useState<boolean>(false);
  const [fallbackDateNotice, setFallbackDateNotice] = useState<string | null>(null);
  const [raceDayError, setRaceDayError] = useState<string | null>(null);
  const [settlementError, setSettlementError] = useState<string | null>(null);
  const hasAutoSelectedRef = useRef<boolean>(false);
  const skipNextFetchDateRef = useRef<string | null>(null);
  const datesLoadedRef = useRef<boolean>(false);
  const demoErrorSimulatedRef = useRef<boolean>(false);
  const settlementsRequestedRef = useRef<boolean>(false);
  const fullHistoryLoaderRef = useRef<FullHistoryLoader<{
    settlements: SettlementDoc[];
    meetings: MeetingDoc[];
  }> | null>(null);
  const auditRacesRequestedRef = useRef<boolean>(false);
  const auditRacesFullLoadedRef = useRef<boolean>(false);

  if (!fullHistoryLoaderRef.current) {
    fullHistoryLoaderRef.current = createFullHistoryLoader(async () => {
      const [sList, allM] = await Promise.all([
        fetchSettlements(),
        fetchAllMeetingsForAudit(),
      ]);
      return { settlements: sList, meetings: allM };
    });
  }

  // Sync html.dark class + listen to system preference when no explicit override is saved
  useEffect(() => {
    document.documentElement.classList.toggle('dark', isDark);
  }, [isDark]);

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = (e: MediaQueryListEvent) => {
      try {
        const saved = localStorage.getItem(THEME_STORAGE_KEY);
        if (saved !== 'light' && saved !== 'dark') {
          setIsDark(e.matches);
        }
      } catch {
        setIsDark(e.matches);
      }
    };
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const toggleTheme = () => {
    setIsDark((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(THEME_STORAGE_KEY, next ? 'dark' : 'light');
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };

  const loadAuditRaces = async (scopeOverride?: HistoryScope) => {
    const effScope = scopeOverride ?? historyScope;
    const isLiveOnly = effScope === 'v2.0_live';
    setLoadingAuditRaces(true);
    if (!isFirebaseConfigured) {
      const demo = await loadDemoPreviewData();
      setAuditRaces(demo.auditRaces);
      auditRacesFullLoadedRef.current = true;
      setLoadingAuditRaces(false);
      return;
    }
    try {
      const allR = await fetchAllRacesForAudit(
        isLiveOnly ? { minDate: V2_0_LIVE_START_DATE } : undefined
      );
      setAuditRaces(allR);
      if (!isLiveOnly) {
        auditRacesFullLoadedRef.current = true;
      }
    } catch (err) {
      console.error('Firestore audit races read error:', err);
    } finally {
      setLoadingAuditRaces(false);
    }
  };

  const handleRequestAuditRaces = () => {
    if (!auditRacesRequestedRef.current) {
      auditRacesRequestedRef.current = true;
      void loadAuditRaces(historyScope);
    }
  };

  // If the user already requested Full-Field Factor Audit under v2.0 Live and later switches
  // to v1.2 Archive, Legacy (v1.0), or All, seamlessly upgrade from date-scoped to full history.
  useEffect(() => {
    if (
      auditRacesRequestedRef.current &&
      !auditRacesFullLoadedRef.current &&
      historyScope !== 'v2.0_live'
    ) {
      void loadAuditRaces(historyScope);
    }
  }, [historyScope]);

  const ensureFullHistory = async () => {
    const loader = fullHistoryLoaderRef.current;
    if (!loader || loader.isLoaded()) return;

    if (!isFirebaseConfigured) {
      const demo = await loadDemoPreviewData();
      setSettlements(demo.settlements);
      setAuditMeetings(demo.meetings);
      loader.markLoaded();
      return;
    }

    setLoadingFullHistory(true);
    setLoadingSettlements(true);
    setSettlementError(null);
    try {
      const result = await loader.ensure();
      if (result) {
        setSettlements((prev) => mergeSettlementsById(prev, result.settlements));
        setAuditMeetings((prev) => mergeMeetingsById(prev, result.meetings));
      }
    } catch (err) {
      console.error('Firestore full-history settlements read error:', err);
      setSettlementError(
        settlements.length > 0
          ? 'Could not connect to load earlier history. Check your connection and tap Retry — loaded v2.0 Live results remain visible.'
          : 'Could not connect to load race results history. Check your connection and tap Retry to try again.'
      );
    } finally {
      setLoadingFullHistory(false);
      setLoadingSettlements(false);
    }
  };

  const loadSettlements = async (scopeOverride?: HistoryScope) => {
    const effScope = scopeOverride ?? historyScope;
    const loader = fullHistoryLoaderRef.current;

    if (scopeRequiresFullHistory(effScope) || loader?.isLoaded()) {
      await ensureFullHistory();
      return;
    }

    setLoadingSettlements(true);
    setSettlementError(null);
    if (!isFirebaseConfigured) {
      const demo = await loadDemoPreviewData();
      setSettlements(demo.settlements);
      setAuditMeetings(demo.meetings);
      loader?.markLoaded();
      setLoadingSettlements(false);
      return;
    }
    try {
      // Default v2.0 Live load scopes both settlements and audit meetings to >= V2_0_LIVE_START_DATE
      // (single-field inequality + orderBy on `date`, zero new composite indexes needed).
      const [sList, mList] = await Promise.all([
        fetchSettlements({ minDate: V2_0_LIVE_START_DATE }),
        fetchAllMeetingsForAudit({ minDate: V2_0_LIVE_START_DATE }),
      ]);
      setSettlements((prev) => mergeSettlementsById(prev, sList));
      setAuditMeetings((prev) => mergeMeetingsById(prev, mList));
    } catch (err) {
      console.error('Firestore settlements read error:', err);
      settlementsRequestedRef.current = false;
      setSettlementError(
        'Could not connect to load v2.0 Live results. Check your connection and tap Retry to try again.'
      );
    } finally {
      setLoadingSettlements(false);
    }
  };

  const loadRaceDay = async (
    targetDate: string,
    allowAutoFallback: boolean,
    forceRefreshDates: boolean = false
  ) => {
    setLoadingRaces(true);
    setFallbackDateNotice(null);
    setRaceDayError(null);

    if (!isFirebaseConfigured) {
      // Allow local-preview-only simulated error once (for zero-read E2E Retry test)
      const params =
        typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null;
      if (params?.get('demo_error') === '1' && !demoErrorSimulatedRef.current) {
        demoErrorSimulatedRef.current = true;
        setMeetings([]);
        setRaces([]);
        setRaceDayError('Racecards took too long to respond. Tap Retry to reload.');
        setLoadingRaces(false);
        return;
      }
      const demo = await loadDemoPreviewData(targetDate);
      setDates(demo.availableDates);
      setMeetings(demo.meetings);
      setRaces(demo.races);
      setLoadingRaces(false);
      return;
    }

    try {
      const shouldFetchDates = !datesLoadedRef.current || forceRefreshDates;
      const outcome = await loadRaceDayWithGuard({
        targetDate,
        todayIso,
        allowAutoFallback,
        shouldFetchDates,
        fetchers: {
          fetchAvailableDates,
          fetchMeetingsByDate,
          fetchRacesByDate,
        },
      });

      if (outcome.dates !== null) {
        datesLoadedRef.current = true;
        setDates(outcome.dates);
      }

      if (!outcome.ok) {
        setMeetings([]);
        setRaces([]);
        setRaceDayError(outcome.error);
        return;
      }

      if (outcome.fallbackUsed) {
        skipNextFetchDateRef.current = outcome.selectedDate;
        setSelectedDate(outcome.selectedDate);
        setFallbackDateNotice(outcome.fallbackNotice);
      }

      setMeetings(outcome.meetings);
      setRaces(outcome.races);
    } catch (err) {
      console.error('Firestore meetings/races read error:', err);
      setMeetings([]);
      setRaces([]);
      setRaceDayError('Could not load racecards right now. Tap Retry to try again.');
    } finally {
      setLoadingRaces(false);
    }
  };

  // Lazy-load Settlements ONLY when user opens Results or Model (0 Settlement reads on Today / Racecards mount!)
  useEffect(() => {
    window.scrollTo({ top: 0 });
    if (activeTab === 'profitability' || activeTab === 'model') {
      if (!settlementsRequestedRef.current) {
        settlementsRequestedRef.current = true;
        void loadSettlements(historyScope);
      } else if (scopeRequiresFullHistory(historyScope)) {
        void ensureFullHistory();
      }
    }
  }, [activeTab]);

  // Idempotently expand from v1.2 Live to full history (once per session) when user selects
  // Reassessed (All) or Legacy (v1.0) on Results or Model.
  useEffect(() => {
    if (
      scopeRequiresFullHistory(historyScope) &&
      (activeTab === 'profitability' || activeTab === 'model' || settlementsRequestedRef.current)
    ) {
      settlementsRequestedRef.current = true;
      void ensureFullHistory();
    }
  }, [historyScope, activeTab]);

  useEffect(() => {
    if (skipNextFetchDateRef.current === selectedDate) {
      skipNextFetchDateRef.current = null;
      return;
    }
    const allowAuto = !hasAutoSelectedRef.current && selectedDate === todayIso;
    hasAutoSelectedRef.current = true;
    setTierFilter('All');
    loadRaceDay(selectedDate, allowAuto);
  }, [selectedDate]);

  const handleRefreshAll = () => {
    if (activeTab === 'today' || activeTab === 'upcoming') {
      void loadRaceDay(selectedDate, false, true);
      return;
    }
    settlementsRequestedRef.current = true;
    const shouldRefreshFull =
      scopeRequiresFullHistory(historyScope) || Boolean(fullHistoryLoaderRef.current?.isLoaded());
    if (shouldRefreshFull) {
      fullHistoryLoaderRef.current?.reset();
      void ensureFullHistory();
    } else {
      void loadSettlements('v2.0_live');
    }
    if (auditRacesRequestedRef.current) {
      void loadAuditRaces();
    }
  };

  const navigateTab = (nextTab: AppTab) => {
    setDeepLinkTarget(null);
    setActiveTab(nextTab);
  };

  const handleJumpToRace = (meetingSlug: string, raceId: string, runnerNumber?: number) => {
    setDeepLinkTarget({
      meetingSlug,
      raceId,
      runnerNumber,
      nonce: Date.now() + Math.random(),
    });
    setActiveTab('upcoming');
  };

  const scopedDates = useMemo(
    () => filterDatesForHistoryScope(dates, historyScope),
    [dates, historyScope]
  );
  const hiddenEarlierDatesCount = Math.max(0, dates.length - scopedDates.length);

  const handleHistoryScopeChange = (next: HistoryScope) => {
    setHistoryScope(next);
    if (next === 'v2.0_live' && selectedDate < V2_0_LIVE_START_DATE) {
      const liveDates = filterDatesForHistoryScope(dates, 'v2.0_live');
      const fallback = liveDates[0] || todayIso;
      if (fallback && fallback !== selectedDate) {
        setSelectedDate(fallback);
      }
    }
  };

  const handleOpenRaceFromModel = (date: string, meetingSlug: string, raceId?: string) => {
    if (date && date < V2_0_LIVE_START_DATE && historyScope === 'v2.0_live') {
      setHistoryScope(date >= V1_2_LIVE_START_DATE ? 'v1.2_archived' : 'all');
    }
    if (date && date !== selectedDate && dates.includes(date)) {
      setSelectedDate(date);
    }
    setDeepLinkTarget({
      meetingSlug,
      raceId: raceId || '',
      nonce: Date.now() + Math.random(),
    });
    setActiveTab('upcoming');
  };

  const loading =
    activeTab === 'today' || activeTab === 'upcoming'
      ? loadingRaces
      : loadingSettlements || loadingAuditRaces;

  return (
    <div className="min-h-screen bg-[var(--canvas)] text-[var(--ink)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-[var(--brand-petrol-btn)] focus:px-3 focus:py-2 focus:text-xs focus:font-semibold focus:text-white focus:shadow-lg"
      >
        Skip to main content
      </a>
      {/* Solid Deep Petrol Navigation Header — crisp on Mobile, max-w-[1440px] on Desktop/Tablet */}
      <header className="sticky top-0 z-30 border-b border-[#092A37] bg-[#0D3B4C]">
        <div className="mx-auto flex max-w-[1440px] items-center justify-between gap-2 px-3 sm:gap-4 sm:px-4">
          <div className="flex min-w-0 items-center gap-5 md:gap-6">
            <button
              type="button"
              onClick={() => navigateTab('today')}
              className="inline-flex shrink-0 items-center py-2.5 text-left focus:outline-none sm:py-3"
            >
              <FormlineLogo variant="onPetrol" />
            </button>

            {isSmUp && (
              <nav className="flex items-stretch gap-0.5 md:gap-1" aria-label="Primary">
                {NAV_ITEMS.map((item) => {
                  const active = activeTab === item.key;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      aria-current={active ? 'page' : undefined}
                      onClick={() => navigateTab(item.key)}
                      className={`relative min-h-[44px] whitespace-nowrap px-3 py-4 text-sm font-semibold transition md:px-3.5 ${
                        active ? 'text-white' : 'text-white/70 hover:text-white'
                      }`}
                    >
                      {item.label}
                      {active && (
                        <span className="absolute inset-x-0 bottom-0 h-[3px] bg-[#E05A2B]" />
                      )}
                    </button>
                  );
                })}
              </nav>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
            <button
              type="button"
              onClick={() => setShowRatingsModal(true)}
              aria-label="How Ratings Work"
              title="How Ratings Work"
              className="inline-flex items-center gap-1.5 rounded-md border border-white/15 bg-white/5 px-2 py-1.5 text-xs font-medium text-white/90 transition hover:bg-white/15 hover:text-white sm:border-transparent sm:bg-transparent sm:px-2.5"
            >
              <HelpCircle className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
              <span className="hidden lg:inline">How Ratings Work</span>
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              title={isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode'}
              aria-label={isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode'}
              className="rounded-md border border-white/15 bg-white/5 p-1.5 text-white/90 transition hover:bg-white/15 hover:text-white"
            >
              {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            <button
              type="button"
              onClick={handleRefreshAll}
              title="Refresh data"
              aria-label="Refresh data"
              className="rounded-md border border-white/15 bg-white/5 p-1.5 text-white/90 transition hover:bg-white/15 hover:text-white"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin text-[#E05A2B]' : ''}`} />
            </button>
          </div>
        </div>
      </header>

      {/* Subtle Status Banners */}
      {!isFirebaseConfigured && (
        <div className="border-b border-[var(--hairline)] bg-[var(--value-tint)] px-4 py-2 text-center text-xs text-[var(--brand-coral-text)]">
          <Cloud className="mr-1.5 inline h-3.5 w-3.5" />
          Local preview mode — showing sample Australian cards, results, and diagnostics.
        </div>
      )}

      {isFirebaseConfigured &&
        (activeTab === 'today' || activeTab === 'upcoming') &&
        fallbackDateNotice && (
          <div className="border-b border-[var(--hairline)] bg-[var(--surface)] px-4 py-2 text-center text-xs text-[var(--ink-muted)]">
            <CalendarClock className="mr-1.5 inline h-3.5 w-3.5 text-[var(--rated-text)]" />
            {fallbackDateNotice}
          </div>
        )}

      {loadingFullHistory && (activeTab === 'profitability' || activeTab === 'model') && (
        <div
          role="status"
          aria-live="polite"
          className="border-b border-[var(--hairline)] bg-[var(--surface)] px-4 py-2 text-center text-xs text-[var(--ink-muted)]"
        >
          <RefreshCw className="mr-1.5 inline h-3.5 w-3.5 animate-spin text-[var(--brand-coral-text)]" />
          Loading earlier history (25 Nov+)…
        </div>
      )}

      {settlementError && (activeTab === 'profitability' || activeTab === 'model') && (
        <div className="border-b border-[var(--neg-border)] bg-[var(--neg-bg)] px-4 py-2 text-center text-xs text-[var(--neg)]">
          <span>{settlementError}</span>
          <button
            type="button"
            onClick={() => {
              if (scopeRequiresFullHistory(historyScope)) {
                void ensureFullHistory();
              } else {
                settlementsRequestedRef.current = true;
                void loadSettlements(historyScope);
              }
            }}
            className="ml-2.5 inline-flex items-center rounded border border-[var(--neg-border)] bg-[var(--surface)] px-2 py-0.5 text-[11px] font-semibold text-[var(--neg)] transition hover:opacity-85"
          >
            Retry
          </button>
        </div>
      )}

      {/* Main Content */}
      <main id="main-content" className="mx-auto max-w-[1440px] px-3 py-3 sm:px-4 sm:py-3.5">
        {activeTab === 'today' && (
          <div key="tab-today">
            <TabToday
              dates={scopedDates}
              selectedDate={selectedDate}
              onDateChange={setSelectedDate}
              historyScope={historyScope}
              onHistoryScopeChange={handleHistoryScopeChange}
              hiddenEarlierDatesCount={hiddenEarlierDatesCount}
              tierFilter={tierFilter}
              onTierFilterChange={setTierFilter}
              meetings={meetings}
              races={races}
              loading={loadingRaces}
              error={raceDayError}
              onRetry={() => void loadRaceDay(selectedDate, false, true)}
              onJumpToRace={handleJumpToRace}
              onNavigateTab={(t) => navigateTab(t)}
            />
          </div>
        )}
        {activeTab === 'upcoming' && (
          <div key="tab-upcoming">
            <Suspense fallback={<TabLoadingFallback />}>
              <TabUpcoming
                dates={scopedDates}
                selectedDate={selectedDate}
                onDateChange={setSelectedDate}
                historyScope={historyScope}
                onHistoryScopeChange={handleHistoryScopeChange}
                hiddenEarlierDatesCount={hiddenEarlierDatesCount}
                tierFilter={tierFilter}
                onTierFilterChange={setTierFilter}
                deepLinkTarget={deepLinkTarget}
                onConsumeDeepLink={() => setDeepLinkTarget(null)}
                meetings={meetings}
                races={races}
                loading={loadingRaces}
                error={raceDayError}
                onRetry={() => void loadRaceDay(selectedDate, false, true)}
                onOpenRatingsHelp={() => setShowRatingsModal(true)}
              />
            </Suspense>
          </div>
        )}
        {activeTab === 'profitability' && (
          <div key="tab-profitability">
            <Suspense fallback={<TabLoadingFallback />}>
              <TabProfitability
                settlements={settlements}
                races={races}
                auditMeetings={auditMeetings}
                auditRaces={auditRaces}
                selectedDate={selectedDate}
                historyScope={historyScope}
                onHistoryScopeChange={handleHistoryScopeChange}
                loading={loadingSettlements}
                loadingAuditRaces={loadingAuditRaces}
                onRequestAuditRaces={handleRequestAuditRaces}
                isDark={isDark}
                onOpenRatingsHelp={() => setShowRatingsModal(true)}
                onNavigateModel={() => navigateTab('model')}
              />
            </Suspense>
          </div>
        )}
        {activeTab === 'model' && (
          <div key="tab-model">
            <Suspense fallback={<TabLoadingFallback />}>
              <TabModel
                settlements={settlements}
                auditMeetings={auditMeetings}
                auditRaces={auditRaces}
                historyScope={historyScope}
                onHistoryScopeChange={handleHistoryScopeChange}
                loadingSettlements={loadingSettlements}
                loadingAuditRaces={loadingAuditRaces}
                onRequestAuditRaces={handleRequestAuditRaces}
                isDark={isDark}
                onOpenRace={handleOpenRaceFromModel}
                onNavigateResults={() => navigateTab('profitability')}
              />
            </Suspense>
          </div>
        )}
      </main>

      <footer className="mt-8 border-t border-[var(--hairline)] bg-[var(--surface)] pt-4 pb-20 text-center text-xs text-[var(--ink-muted)] sm:pb-4">
        Formline · Australian Racecards, Rated Prices &amp; Results
      </footer>

      {/* Fixed Thumb-Zone Mobile Bottom Tab Bar (< 640px) — Sportsbet/TAB ergonomics with safe-area padding */}
      {!isSmUp && (
        <nav
          aria-label="Primary mobile"
          className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-4 border-t border-[#092A37] bg-[#0D3B4C] shadow-[0_-2px_10px_rgba(9,42,55,0.28)]"
          style={{ paddingBottom: 'env(safe-area-inset-bottom, 0px)' }}
        >
          {NAV_ITEMS.map((item) => {
            const active = activeTab === item.key;
            const Icon = item.icon;
            return (
              <button
                key={item.key}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => navigateTab(item.key)}
                className={`relative flex min-h-[54px] flex-col items-center justify-center gap-0.5 px-1 text-[11px] font-semibold tracking-tight transition ${
                  active ? 'text-white' : 'text-white/65'
                }`}
              >
                {active && (
                  <span className="absolute inset-x-3 top-0 h-[3px] rounded-b bg-[#E05A2B]" />
                )}
                <Icon className={`h-4 w-4 ${active ? 'text-[#F06E3E]' : 'text-white/75'}`} />
                <span className="whitespace-nowrap">{item.label}</span>
              </button>
            );
          })}
        </nav>
      )}

      {showRatingsModal && (
        <Suspense fallback={null}>
          <HowRatingsWorkModal open={showRatingsModal} onClose={() => setShowRatingsModal(false)} />
        </Suspense>
      )}
    </div>
  );
}
