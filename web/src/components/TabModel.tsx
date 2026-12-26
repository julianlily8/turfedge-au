import { useEffect, useMemo, useState } from 'react';
import type { MeetingDoc, RaceDoc, SettlementDoc } from '../lib/types';
import {
  CORE_PROFITABLE_STATES,
  applyModelVersionView,
  buildStateLookup,
  filterSettlements,
  getSettlementModelVersion,
  type ProfitabilityFilters,
} from '../lib/profitability';
import {
  computeCalibrationReport,
  computeDataHygiene,
  computeFactorHealth,
  computeShadowHeadToHead,
} from '../lib/modelDiagnostics';
import { DesktopModelView } from './DesktopModelView';
import { MobileModelView } from './MobileModelView';

interface Props {
  settlements: SettlementDoc[];
  auditMeetings?: MeetingDoc[];
  auditRaces?: RaceDoc[];
  loadingSettlements?: boolean;
  loadingAuditRaces?: boolean;
  onRequestAuditRaces?: () => void;
  isDark?: boolean;
  onOpenRace?: (date: string, meetingSlug: string, raceId?: string) => void;
  onNavigateResults?: () => void;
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

export function TabModel({
  settlements,
  auditMeetings = [],
  auditRaces = [],
  loadingSettlements = false,
  loadingAuditRaces = false,
  onRequestAuditRaces,
  isDark = false,
  onOpenRace,
  onNavigateResults,
}: Props) {
  const isMdUp = useIsMdUp();
  const [coreOnly, setCoreOnly] = useState<boolean>(true);
  const [calibrationMode, setCalibrationMode] = useState<'top_picks' | 'all_runners'>('top_picks');

  const stateLookup = useMemo(
    () => buildStateLookup(auditMeetings, auditRaces),
    [auditMeetings, auditRaces]
  );

  // Focus Model diagnostics primarily on v1.2 when available (falling back cleanly to all if no v1.2)
  const hasV12 = useMemo(
    () => settlements.some((s) => getSettlementModelVersion(s) === 'v1.2'),
    [settlements]
  );

  const trackScopedAll = useMemo(() => {
    const pf: ProfitabilityFilters = {
      states: coreOnly ? [...CORE_PROFITABLE_STATES] : [],
      trackCondition: 'All',
      distanceBand: 'All',
      flucDirection: 'All',
      tier: 'All',
    };
    return filterSettlements(settlements, pf, stateLookup);
  }, [settlements, coreOnly, stateLookup]);

  const v12Scoped = useMemo(
    () => (hasV12 ? applyModelVersionView(trackScopedAll, 'v1.2') : trackScopedAll),
    [trackScopedAll, hasV12]
  );

  const calibration = useMemo(
    () =>
      computeCalibrationReport(v12Scoped, {
        mode: calibrationMode,
        auditRaces,
      }),
    [v12Scoped, calibrationMode, auditRaces]
  );

  const shadow = useMemo(() => computeShadowHeadToHead(v12Scoped), [v12Scoped]);

  const factorHealth = useMemo(
    () => computeFactorHealth(v12Scoped, auditRaces),
    [v12Scoped, auditRaces]
  );

  const hygiene = useMemo(
    () => computeDataHygiene(v12Scoped, auditRaces),
    [v12Scoped, auditRaces]
  );

  const sharedProps = {
    coreOnly,
    onToggleCoreOnly: setCoreOnly,
    calibrationMode,
    onCalibrationModeChange: setCalibrationMode,
    calibration,
    shadow,
    factorHealth,
    hygiene,
    loadingSettlements,
    loadingAuditRaces,
    auditRacesLoaded: auditRaces.length > 0,
    onRequestAuditRaces,
    isDark,
    onOpenRace,
    onNavigateResults,
  };

  return isMdUp ? <DesktopModelView {...sharedProps} /> : <MobileModelView {...sharedProps} />;
}
