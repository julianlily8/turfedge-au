import { useEffect, useMemo, useState } from 'react';
import type { MeetingDoc, RaceDoc, SettlementDoc } from '../lib/types';
import {
  CORE_PROFITABLE_STATES,
  buildStateLookup,
  filterSettlements,
  type ProfitabilityFilters,
} from '../lib/profitability';
import {
  applyHistoryScopeToSettlements,
  type HistoryScope,
} from '../lib/historyScope';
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
  historyScope?: HistoryScope;
  onHistoryScopeChange?: (next: HistoryScope) => void;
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
  historyScope: controlledHistoryScope,
  onHistoryScopeChange,
  loadingSettlements = false,
  loadingAuditRaces = false,
  onRequestAuditRaces,
  isDark = false,
  onOpenRace,
  onNavigateResults,
}: Props) {
  const isMdUp = useIsMdUp();
  const [internalHistoryScope, setInternalHistoryScope] = useState<HistoryScope>('v1.2_live');
  const historyScope = controlledHistoryScope ?? internalHistoryScope;
  const [coreOnly, setCoreOnly] = useState<boolean>(true);
  const [calibrationMode, setCalibrationMode] = useState<'top_picks' | 'all_runners'>('top_picks');

  const handleSelectHistoryScope = (next: HistoryScope) => {
    setInternalHistoryScope(next);
    onHistoryScopeChange?.(next);
  };

  const stateLookup = useMemo(
    () => buildStateLookup(auditMeetings, auditRaces),
    [auditMeetings, auditRaces]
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

  const scopedSettlements = useMemo(
    () => applyHistoryScopeToSettlements(trackScopedAll, historyScope),
    [trackScopedAll, historyScope]
  );

  const calibration = useMemo(
    () =>
      computeCalibrationReport(scopedSettlements, {
        mode: calibrationMode,
        auditRaces,
      }),
    [scopedSettlements, calibrationMode, auditRaces]
  );

  const shadow = useMemo(() => computeShadowHeadToHead(scopedSettlements), [scopedSettlements]);

  const factorHealth = useMemo(
    () => computeFactorHealth(scopedSettlements, auditRaces),
    [scopedSettlements, auditRaces]
  );

  const hygiene = useMemo(
    () => computeDataHygiene(scopedSettlements, auditRaces),
    [scopedSettlements, auditRaces]
  );

  const sharedProps = {
    historyScope,
    onHistoryScopeChange: handleSelectHistoryScope,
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
