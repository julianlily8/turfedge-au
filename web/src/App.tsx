import { useEffect, useRef, useState } from 'react';
import { CalendarClock, Cloud, HelpCircle, Moon, RefreshCw, Sun } from 'lucide-react';
import {
  fetchAllMeetingsForAudit,
  fetchAllRacesForAudit,
  fetchAvailableDates,
  fetchMeetingsByDate,
  fetchRacesByDate,
  fetchSettlements,
  isFirebaseConfigured,
} from './lib/firebase';
import { loadRaceDayWithGuard } from './lib/raceDayLoader';
import { buildDemoPreviewData } from './lib/sampleData';
import type { MeetingDoc, RaceDoc, SettlementDoc } from './lib/types';
import { TabUpcoming } from './components/TabUpcoming';
import { TabProfitability } from './components/TabProfitability';
import { FormlineLogo } from './components/FormlineLogo';
import { HowRatingsWorkModal } from './components/HowRatingsWorkModal';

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

export default function App() {
  const todayIso = getTodaySydneyIso();
  const [activeTab, setActiveTab] = useState<'upcoming' | 'profitability'>('upcoming');
  const [showRatingsModal, setShowRatingsModal] = useState<boolean>(false);
  const [isDark, setIsDark] = useState<boolean>(getInitialDarkMode);
  const [dates, setDates] = useState<string[]>([todayIso]);
  const [selectedDate, setSelectedDate] = useState<string>(todayIso);
  const [meetings, setMeetings] = useState<MeetingDoc[]>([]);
  const [races, setRaces] = useState<RaceDoc[]>([]);
  const [manualRaces, setManualRaces] = useState<RaceDoc[]>([]);
  const [settlements, setSettlements] = useState<SettlementDoc[]>([]);
  const [auditMeetings, setAuditMeetings] = useState<MeetingDoc[]>([]);
  const [auditRaces, setAuditRaces] = useState<RaceDoc[]>([]);
  const [loadingRaces, setLoadingRaces] = useState<boolean>(true);
  const [loadingSettlements, setLoadingSettlements] = useState<boolean>(false);
  const [loadingAuditRaces, setLoadingAuditRaces] = useState<boolean>(false);
  const [fallbackDateNotice, setFallbackDateNotice] = useState<string | null>(null);
  const [raceDayError, setRaceDayError] = useState<string | null>(null);
  const [settlementError, setSettlementError] = useState<string | null>(null);
  const hasAutoSelectedRef = useRef<boolean>(false);
  const skipNextFetchDateRef = useRef<string | null>(null);
  const datesLoadedRef = useRef<boolean>(false);
  const demoErrorSimulatedRef = useRef<boolean>(false);
  const settlementsRequestedRef = useRef<boolean>(false);
  const auditRacesRequestedRef = useRef<boolean>(false);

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

  const loadAuditRaces = async () => {
    if (!isFirebaseConfigured) return;
    setLoadingAuditRaces(true);
    try {
      const allR = await fetchAllRacesForAudit();
      setAuditRaces(allR);
    } catch (err) {
      console.error('Firestore audit races read error:', err);
    } finally {
      setLoadingAuditRaces(false);
    }
  };

  const handleRequestAuditRaces = () => {
    if (!auditRacesRequestedRef.current) {
      auditRacesRequestedRef.current = true;
      void loadAuditRaces();
    }
  };

  const loadSettlements = async () => {
    setLoadingSettlements(true);
    setSettlementError(null);
    if (!isFirebaseConfigured) {
      const demo = buildDemoPreviewData();
      setSettlements(demo.settlements);
      setAuditMeetings(demo.meetings);
      setAuditRaces(demo.races);
      setLoadingSettlements(false);
      return;
    }
    try {
      // Load lightweight settlements & meetings first so Results renders quickly
      const [sList, allM] = await Promise.all([
        fetchSettlements(),
        fetchAllMeetingsForAudit(),
      ]);
      setSettlements(sList);
      setAuditMeetings(allM);
    } catch (err) {
      console.error('Firestore settlements read error:', err);
      setSettlementError('Could not load results right now. Try refreshing in a moment.');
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
      const demo = buildDemoPreviewData(targetDate);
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

  useEffect(() => {
    window.scrollTo({ top: 0 });
    if (activeTab === 'profitability') {
      if (!settlementsRequestedRef.current) {
        settlementsRequestedRef.current = true;
        void loadSettlements();
      }
    }
  }, [activeTab]);

  useEffect(() => {
    if (skipNextFetchDateRef.current === selectedDate) {
      skipNextFetchDateRef.current = null;
      return;
    }
    const allowAuto = !hasAutoSelectedRef.current && selectedDate === todayIso;
    hasAutoSelectedRef.current = true;
    loadRaceDay(selectedDate, allowAuto);
  }, [selectedDate]);

  const handleRefreshAll = () => {
    if (activeTab === 'upcoming') {
      void loadRaceDay(selectedDate, false, true);
      return;
    }
    settlementsRequestedRef.current = true;
    void loadSettlements();
    if (auditRacesRequestedRef.current) {
      void loadAuditRaces();
    }
  };

  const combinedRaces = [...races, ...manualRaces];
  const loading =
    activeTab === 'upcoming' ? loadingRaces : loadingSettlements || loadingAuditRaces;

  return (
    <div className="min-h-screen bg-[var(--canvas)] text-[var(--ink)]">
      {/* Solid Deep Petrol Navigation Header — ultra-compact on mobile, max-w-[1440px] on desktop */}
      <header className="sticky top-0 z-30 border-b border-[#092A37] bg-[#0D3B4C]">
        <div className="mx-auto flex max-w-[1440px] items-center justify-between gap-2 px-3 sm:gap-4 sm:px-4">
          <div className="flex min-w-0 items-center gap-6">
            <button
              type="button"
              onClick={() => setActiveTab('upcoming')}
              className="inline-flex shrink-0 items-center py-2.5 text-left focus:outline-none sm:py-3"
            >
              <FormlineLogo variant="onPetrol" />
            </button>

            <nav className="hidden items-stretch gap-1 sm:flex" aria-label="Primary">
              <button
                type="button"
                onClick={() => setActiveTab('upcoming')}
                className={`relative px-3.5 py-4 text-sm font-semibold transition ${
                  activeTab === 'upcoming' ? 'text-white' : 'text-white/70 hover:text-white'
                }`}
              >
                Racecards
                {activeTab === 'upcoming' && (
                  <span className="absolute inset-x-0 bottom-0 h-[3px] bg-[#E05A2B]" />
                )}
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('profitability')}
                className={`relative inline-flex items-center gap-2 px-3.5 py-4 text-sm font-semibold transition ${
                  activeTab === 'profitability' ? 'text-white' : 'text-white/70 hover:text-white'
                }`}
              >
                <span>Results</span>
                {activeTab === 'profitability' && (
                  <span className="absolute inset-x-0 bottom-0 h-[3px] bg-[#E05A2B]" />
                )}
              </button>
            </nav>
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
              <span className="hidden md:inline">How Ratings Work</span>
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

        {/* Clean Mobile Sub-Nav Row (<640px) */}
        <nav
          className="grid grid-cols-2 border-t border-white/10 bg-[#0A2F3D] sm:hidden"
          aria-label="Primary mobile"
        >
          <button
            type="button"
            onClick={() => setActiveTab('upcoming')}
            className={`relative min-h-[40px] py-2 text-center text-xs font-semibold tracking-wide transition ${
              activeTab === 'upcoming' ? 'text-white' : 'text-white/70'
            }`}
          >
            Racecards
            {activeTab === 'upcoming' && (
              <span className="absolute inset-x-0 bottom-0 h-[3px] bg-[#E05A2B]" />
            )}
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('profitability')}
            className={`relative min-h-[40px] py-2 text-center text-xs font-semibold tracking-wide transition ${
              activeTab === 'profitability' ? 'text-white' : 'text-white/70'
            }`}
          >
            Results
            {activeTab === 'profitability' && (
              <span className="absolute inset-x-0 bottom-0 h-[3px] bg-[#E05A2B]" />
            )}
          </button>
        </nav>
      </header>

      {/* Subtle Status Banners */}
      {!isFirebaseConfigured && (
        <div className="border-b border-[var(--hairline)] bg-[var(--value-tint)] px-4 py-2 text-center text-xs text-[var(--brand-coral-text)]">
          <Cloud className="mr-1.5 inline h-3.5 w-3.5" />
          Local preview mode — showing sample Australian cards and results.
        </div>
      )}

      {isFirebaseConfigured && activeTab === 'upcoming' && fallbackDateNotice && (
        <div className="border-b border-[var(--hairline)] bg-[var(--surface)] px-4 py-2 text-center text-xs text-[var(--ink-muted)]">
          <CalendarClock className="mr-1.5 inline h-3.5 w-3.5 text-[var(--rated-text)]" />
          {fallbackDateNotice}
        </div>
      )}

      {settlementError && activeTab === 'profitability' && (
        <div className="border-b border-[var(--neg-border)] bg-[var(--neg-bg)] px-4 py-2 text-center text-xs text-[var(--neg)]">
          {settlementError}
        </div>
      )}

      {/* Main Content */}
      <main className="mx-auto max-w-[1440px] px-3 py-3 sm:px-4 sm:py-3.5">
        {activeTab === 'upcoming' && (
          <div key="tab-upcoming">
            <TabUpcoming
              dates={dates}
              selectedDate={selectedDate}
              onDateChange={setSelectedDate}
              meetings={meetings}
              races={combinedRaces}
              loading={loadingRaces}
              error={raceDayError}
              onRetry={() => void loadRaceDay(selectedDate, false, true)}
              onManualRaceAdded={(r) => setManualRaces((prev) => [r, ...prev])}
              onOpenRatingsHelp={() => setShowRatingsModal(true)}
            />
          </div>
        )}
        {activeTab === 'profitability' && (
          <div key="tab-profitability">
            <TabProfitability
              settlements={settlements}
              auditMeetings={auditMeetings}
              auditRaces={auditRaces}
              selectedDate={selectedDate}
              loading={loadingSettlements}
              loadingAuditRaces={loadingAuditRaces}
              onRequestAuditRaces={handleRequestAuditRaces}
              isDark={isDark}
              onOpenRatingsHelp={() => setShowRatingsModal(true)}
            />
          </div>
        )}
      </main>

      <footer className="mt-8 border-t border-[var(--hairline)] bg-[var(--surface)] py-4 text-center text-xs text-[var(--ink-muted)]">
        Formline · Australian Racecards, Rated Prices &amp; Results
      </footer>

      <HowRatingsWorkModal open={showRatingsModal} onClose={() => setShowRatingsModal(false)} />
    </div>
  );
}
