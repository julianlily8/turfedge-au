import { useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowUpDown,
  ChevronDown,
  ChevronUp,
  Database,
  GitCompare,
  Layers,
} from 'lucide-react';
import {
  MODEL_SIGNIFICANCE_TARGET,
  buildModelVerdictSentence,
  computeFlippedAvgWinOdds,
  formatFlippedOddsSummary,
  type CalibrationReport,
  type DataHygieneReport,
  type FactorHealthReport,
  type ShadowHeadToHeadReport,
} from '../lib/modelDiagnostics';
import type { HistoryScope } from '../lib/historyScope';
import { CalibrationChart } from './CalibrationChart';
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { ResultsEquityChart } from './ResultsEquityChart';

export interface ModelViewProps {
  historyScope: HistoryScope;
  onHistoryScopeChange: (next: HistoryScope) => void;
  coreOnly: boolean;
  onToggleCoreOnly: (enable: boolean) => void;
  calibrationMode: 'top_picks' | 'all_runners';
  onCalibrationModeChange: (m: 'top_picks' | 'all_runners') => void;
  calibration: CalibrationReport;
  shadow: ShadowHeadToHeadReport;
  factorHealth: FactorHealthReport;
  hygiene: DataHygieneReport;
  loadingSettlements: boolean;
  loadingAuditRaces: boolean;
  auditRacesLoaded: boolean;
  onRequestAuditRaces?: () => void;
  isDark: boolean;
  onOpenRace?: (date: string, meetingSlug: string, raceId?: string) => void;
  onNavigateResults?: () => void;
}

type FactorSortKey = 'coverage' | 'mean' | 'delta' | 'constant';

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
  return `${val > 0 ? '+' : ''}${val.toFixed(1)}%`;
}

export function DesktopModelView({
  historyScope,
  onHistoryScopeChange,
  coreOnly,
  onToggleCoreOnly,
  calibrationMode,
  onCalibrationModeChange,
  calibration,
  shadow,
  factorHealth,
  hygiene,
  loadingSettlements,
  loadingAuditRaces,
  auditRacesLoaded,
  onRequestAuditRaces,
  isDark,
  onOpenRace,
  onNavigateResults,
}: ModelViewProps) {
  const [showFlippedList, setShowFlippedList] = useState<boolean>(false);
  const [factorsExpanded, setFactorsExpanded] = useState<boolean>(false);
  const [factorSort, setFactorSort] = useState<FactorSortKey>('coverage');
  const [factorAsc, setFactorAsc] = useState<boolean>(false);

  const activeVerLabel =
    historyScope === 'v2.0_live'
      ? 'v2.0'
      : historyScope === 'v1.2_archived'
      ? 'v1.2'
      : hygiene.versionCounts.v20 > 0
      ? 'v2.0'
      : 'v1.2';

  const verdictSentence = useMemo(() => buildModelVerdictSentence(shadow), [shadow]);
  const brokenFeedCount = useMemo(
    () => factorHealth.factors.filter((f) => !f.isZeroed && (f.coveragePct === 0 || f.isConstant)).length,
    [factorHealth.factors]
  );
  const feedTelemetry = useMemo(() => {
    const weighted = factorHealth.factors.filter((f) => !f.isZeroed);
    const total = weighted.length;
    if (total === 0) return { total: 0, active: 0, lowOrNeutral: 0, zeroedCount: factorHealth.factors.length };
    const active = weighted.filter((f) => f.coveragePct >= 20 && !f.isConstant).length;
    const zeroedCount = factorHealth.factors.length - total;
    return { total, active, lowOrNeutral: total - active, zeroedCount };
  }, [factorHealth.factors]);
  const raceGoalPct = Math.min(100, Math.round((shadow.pairedCount / MODEL_SIGNIFICANCE_TARGET) * 100));
  const flippedAvgOdds = useMemo(
    () => computeFlippedAvgWinOdds(shadow.flipped.races),
    [shadow.flipped.races]
  );
  const flippedOddsSummary = useMemo(
    () =>
      formatFlippedOddsSummary(
        shadow.flipped.v12.wins,
        flippedAvgOdds.v12AvgWinOdds,
        shadow.flipped.legacy.wins,
        flippedAvgOdds.legacyAvgWinOdds,
        activeVerLabel
      ),
    [shadow.flipped.v12.wins, shadow.flipped.legacy.wins, flippedAvgOdds, activeVerLabel]
  );

  const toggleFactorSort = (k: FactorSortKey) => {
    if (factorSort === k) setFactorAsc((a) => !a);
    else {
      setFactorSort(k);
      setFactorAsc(false);
    }
  };

  const sortedFactors = useMemo(() => {
    const list = [...factorHealth.factors];
    list.sort((a, b) => {
      let cmp = 0;
      if (factorSort === 'constant') {
        cmp = Number(a.isConstant) - Number(b.isConstant) || a.coveragePct - b.coveragePct;
      } else if (factorSort === 'mean') {
        cmp = (a.meanScore ?? 0) - (b.meanScore ?? 0);
      } else if (factorSort === 'delta') {
        cmp = (a.winRateDeltaPp ?? -999) - (b.winRateDeltaPp ?? -999);
      } else {
        cmp = a.coveragePct - b.coveragePct;
      }
      return factorAsc ? cmp : -cmp;
    });
    return list;
  }, [factorHealth.factors, factorSort, factorAsc]);

  if (loadingSettlements && hygiene.totalSettledRaces === 0) {
    return (
      <div className="space-y-3.5">
        <div className="h-12 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
        <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
          <div className="h-80 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
          <div className="h-80 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
        </div>
      </div>
    );
  }

  const isEarlySample = shadow.pairedCount < MODEL_SIGNIFICANCE_TARGET;

  return (
    <div className="space-y-3.5" data-testid="desktop-model-view">
      {/* Top Control Bar */}
      <div className="card-lift flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <div
            className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
            role="group"
            aria-label="Model track scope"
          >
            <button
              type="button"
              onClick={() => onToggleCoreOnly(true)}
              className={`min-h-[40px] rounded px-3 text-xs font-semibold transition xl:min-h-[32px] ${
                coreOnly ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              Main Tracks
            </button>
            <button
              type="button"
              onClick={() => onToggleCoreOnly(false)}
              className={`min-h-[40px] rounded px-3 text-xs font-semibold transition xl:min-h-[32px] ${
                !coreOnly ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
              }`}
            >
              All Tracks
            </button>
          </div>

          <HistoryScopeSelect
            value={historyScope}
            onChange={onHistoryScopeChange}
            showLabel
            variant="technical"
          />

          {historyScope === 'v1.2_archived' && (
            <span
              data-testid="archived-scope-pill"
              className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ink-muted)]"
            >
              v1.2 Archive
            </span>
          )}

          {isEarlySample && (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-muted)]">
              Early Sample ({shadow.pairedCount} paired races · target ≥{MODEL_SIGNIFICANCE_TARGET} for significance)
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!auditRacesLoaded && onRequestAuditRaces && (
            <button
              type="button"
              disabled={loadingAuditRaces}
              onClick={onRequestAuditRaces}
              data-testid="load-full-audit-btn"
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-[#0D3B4C] bg-[var(--rated-bg)] px-3 text-xs font-semibold text-[var(--rated-text)] transition hover:bg-[var(--brand-petrol-btn)] hover:text-white disabled:opacity-60 xl:min-h-[32px]"
            >
              <Database className="h-3.5 w-3.5" />
              {loadingAuditRaces ? 'Loading Full-Field Audit…' : 'Load Full-Field Factor Audit'}
            </button>
          )}
          {onNavigateResults && (
            <button
              type="button"
              onClick={onNavigateResults}
              className="min-h-[40px] rounded-md px-2 text-xs font-semibold text-[var(--ink-muted)] hover:text-[var(--ink)] hover:underline xl:min-h-[32px]"
            >
              Open Results →
            </button>
          )}
        </div>
      </div>

      {/* Top Plain-English Verdict Banner */}
      <div
        data-testid="model-verdict-banner"
        className="card-lift rounded-lg border border-[var(--rated-border)] bg-[var(--rated-bg)]/75 px-4 py-3 text-xs leading-relaxed text-[var(--ink)]"
      >
        <span className="mr-1.5 inline-block rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
          Verdict
        </span>
        {verdictSentence}
      </div>

      {/* HERO ROW: Calibration Reliability Diagram | v1.2 vs Legacy Head-to-Head */}
      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
        {/* 1. Calibration Reliability Diagram */}
        <section className="card-lift min-w-0 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex items-center gap-1.5">
                <Activity className="h-4 w-4 text-[var(--rated-text)]" />
                <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                  Calibration &amp; Reliability
                </h2>
                <InfoPopover
                  label="About Calibration and Reliability"
                  content="Measures whether our win chances match reality. Dots sitting right on the dashed line mean our odds are accurate over time."
                />
              </div>
              <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                When we say 30%, it should win ~3 in 10. Closer to the dashed line = more honest odds. Hollow dots = fewer than 10 races. Grey bars = number of races in each group.
              </p>
            </div>

            <div
              className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5"
              role="group"
              aria-label="Calibration cohort"
            >
              <button
                type="button"
                onClick={() => onCalibrationModeChange('top_picks')}
                className={`min-h-[36px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[30px] ${
                  calibrationMode === 'top_picks'
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                Top Picks
              </button>
              <button
                type="button"
                onClick={() => {
                  if (!auditRacesLoaded && onRequestAuditRaces) onRequestAuditRaces();
                  onCalibrationModeChange('all_runners');
                }}
                className={`min-h-[36px] rounded px-2.5 text-xs font-semibold transition xl:min-h-[30px] ${
                  calibrationMode === 'all_runners'
                    ? 'bg-[var(--brand-petrol-btn)] text-white'
                    : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                }`}
              >
                All Runners
              </button>
            </div>
          </div>

          {/* ECE / Log-Loss / Brier KPI Strip */}
          <div className="mt-3 grid grid-cols-3 gap-2 tabular-nums">
            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2">
              <div className="flex items-center gap-1 text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                <span>ECE</span>
                <InfoPopover
                  label="What is ECE?"
                  iconClassName="h-3 w-3"
                  content="Expected Calibration Error: average gap between our predicted win % and actual win rate. 0% is perfect; under 5% is well calibrated."
                />
              </div>
              <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                {calibration.ecePct !== null ? `${calibration.ecePct.toFixed(1)}%` : '—'}
              </div>
              {calibration.ecePct !== null && (
                <div className="text-[10px] leading-snug text-[var(--ink-muted)]">
                  Odds off by ~{calibration.ecePct.toFixed(1)}% on average
                </div>
              )}
            </div>
            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2">
              <div className="flex items-center gap-1 text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                <span>Log-Loss</span>
                <InfoPopover
                  label="What is Log-Loss?"
                  iconClassName="h-3 w-3"
                  content="Measures how sharp and honest our win probabilities are, penalising overconfident misses. A 50/50 coin flip scores 0.693 — lower is better."
                />
              </div>
              <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                {calibration.logLoss !== null ? calibration.logLoss.toFixed(3) : '—'}
              </div>
              <div className="text-[10px] leading-snug text-[var(--ink-muted)]">
                Coin flip = 0.693 · lower is better
              </div>
            </div>
            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2">
              <div className="flex items-center gap-1 text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                <span>Brier</span>
                <InfoPopover
                  label="What is Brier Score?"
                  iconClassName="h-3 w-3"
                  content="Average squared error between predicted win chance and actual outcome. Pure 50/50 guessing scores 0.250 — lower is better."
                />
              </div>
              <div className="mt-0.5 text-base font-bold text-[var(--ink)]">
                {calibration.brier !== null ? calibration.brier.toFixed(3) : '—'}
              </div>
              <div className="text-[10px] leading-snug text-[var(--ink-muted)]">
                Guessing = 0.250 · lower is better
              </div>
            </div>
          </div>

          <div className="mt-3">
            {calibrationMode === 'all_runners' && loadingAuditRaces && calibration.sampleCount === 0 ? (
              <div className="flex h-[220px] items-center justify-center rounded-md border border-dashed border-[var(--hairline)] text-xs text-[var(--ink-muted)]">
                Loading full-field runner probabilities…
              </div>
            ) : (
              <CalibrationChart bins={calibration.bins} isDark={isDark} height={220} />
            )}
          </div>

          {/* Per-Bin Sample Counts Strip */}
          <div className="mt-2.5 grid grid-cols-5 gap-1.5 border-t border-[var(--hairline)] pt-2.5 text-center text-[10px] tabular-nums">
            {calibration.bins.map((b) => (
              <div
                key={b.key}
                className={`rounded border px-1.5 py-1 ${
                  b.count === 0 || b.isLowSample
                    ? 'border-[var(--hairline)] bg-[var(--surface-band)]/50 text-[var(--ink-muted)]'
                    : 'border-[var(--rated-border)] bg-[var(--rated-bg)]/60 text-[var(--ink)]'
                }`}
              >
                <div className="font-semibold">{b.label}</div>
                <div>
                  n={b.count}
                  {b.count > 0 ? ` (${b.wins}W)` : ''}
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 2. v1.2 vs shadow_v1_0 Head-to-Head */}
        <section className="card-lift min-w-0 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4">
          <div className="flex items-start justify-between gap-2">
            <div>
              <div className="flex items-center gap-1.5">
                <GitCompare className="h-4 w-4 text-[var(--brand-coral)]" />
                <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                  New vs. Old Version (A/B)
                </h2>
                <InfoPopover
                  label="About New vs. Old Version A/B test"
                  content={`Side-by-side live test comparing ${activeVerLabel} ratings against the frozen original v1.0 baseline on the exact same settled races.`}
                />
              </div>
              <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
                Solid line = {activeVerLabel} · Dashed line = frozen v1.0 (
                {shadow.skippedByLegacyCount > 0
                  ? `${shadow.pairedCount} paired of ${shadow.totalStakedCurrentCount} settled — ${shadow.skippedByLegacyCount} skipped by old version`
                  : `${shadow.pairedCount} same-race pairs`}
                )
              </p>
            </div>
          </div>

          {/* 3-Bucket Split: All Paired | Agreed (Shared Picks) | Flipped Picks */}
          <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3 tabular-nums">
            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 p-2.5">
              <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
                All Paired ({shadow.pairedCount})
              </div>
              <div className="mt-1 text-xs">
                <span className="font-semibold text-[var(--ink)]">{activeVerLabel}: </span>
                <span
                  className={`font-bold ${
                    shadow.allPaired.v12.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                  }`}
                >
                  {fmtSigned(shadow.allPaired.v12.netProfit)}
                </span>{' '}
                <span className="text-[11px] text-[var(--ink-muted)]">
                  ({shadow.allPaired.v12.wins}W)
                </span>
              </div>
              <div className="mt-0.5 text-xs">
                <span className="font-semibold text-[var(--ink-muted)]">Leg: </span>
                <span className="font-semibold text-[var(--ink-muted)]">
                  {fmtSigned(shadow.allPaired.legacy.netProfit)} ({shadow.allPaired.legacy.wins}W)
                </span>
              </div>
            </div>

            <div className="rounded-md border border-[var(--rated-border)] bg-[var(--rated-bg)]/55 p-2.5">
              <div className="flex items-center gap-1 text-[10px] font-bold uppercase text-[var(--rated-text)]">
                <span>Shared Picks ({shadow.agreed.count})</span>
                <InfoPopover
                  label="About Shared Picks accuracy"
                  iconClassName="h-3 w-3"
                  content="Races where both versions picked the same horse #1. Negative Log-Loss delta (LL Δ) means the new version priced that horse more accurately."
                />
              </div>
              <div className="mt-1 text-xs font-bold">
                <span className="text-[var(--ink-muted)]">LL Δ </span>
                <span
                  data-testid="model-shared-ll-delta"
                  className={
                    shadow.agreed.llDelta === null
                      ? 'text-[var(--ink-muted)]'
                      : shadow.agreed.llDelta <= 0
                      ? 'text-[var(--pos)]'
                      : 'text-[var(--neg)]'
                  }
                >
                  {shadow.agreed.llDelta !== null
                    ? `${shadow.agreed.llDelta > 0 ? '+' : ''}${shadow.agreed.llDelta.toFixed(3)}`
                    : '—'}
                </span>
              </div>
              <div className="mt-0.5 text-[10.5px] leading-snug text-[var(--ink-muted)]">
                {shadow.agreed.llDelta === null
                  ? 'Same-horse accuracy check'
                  : shadow.agreed.llDelta <= 0
                  ? 'New version priced more accurately'
                  : 'Old version priced slightly closer'}
              </div>
            </div>

            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 p-2.5">
              <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
                Flipped Picks ({shadow.flipped.count})
              </div>
              <div className="mt-1 text-xs">
                <span className="font-semibold text-[var(--ink)]">{activeVerLabel}: </span>
                <span
                  className={`font-bold ${
                    shadow.flipped.v12.netProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                  }`}
                >
                  {shadow.flipped.v12.wins}W ({fmtSigned(shadow.flipped.v12.netProfit)})
                </span>
              </div>
              <div className="mt-0.5 text-xs text-[var(--ink-muted)]">
                Leg: {shadow.flipped.legacy.wins}W ({fmtSigned(shadow.flipped.legacy.netProfit)})
              </div>
              {shadow.flipped.count > 0 && (
                <div
                  data-testid="flipped-avg-win-odds"
                  title="Average winning odds on flipped races — helps explain why more wins can still trail in flat-stake P/L"
                  className="mt-1 text-[10px] leading-snug text-[var(--ink-muted)] tabular-nums"
                >
                  {flippedOddsSummary}
                </div>
              )}
            </div>
          </div>

          <div className="mt-3">
            <ResultsEquityChart
              points={shadow.dualCurve}
              netProfit={shadow.allPaired.v12.netProfit}
              showLegacy={true}
              hasLegacySeries={shadow.dualCurve.length > 0}
              isDark={isDark}
              height={212}
            />
          </div>

          {/* Optional Real Betfair BSP Benchmark + Expandable Flipped Races Toggle */}
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--hairline)] pt-2.5 text-xs">
            {shadow.bspComparison.sampleCount > 0 &&
            shadow.bspComparison.netProfit !== null &&
            shadow.bspComparison.potPct !== null ? (
              <span
                data-testid="bsp-benchmark-summary"
                className="inline-flex flex-wrap items-center gap-1.5 tabular-nums text-[var(--ink-muted)]"
              >
                <span>Betfair BSP ({shadow.bspComparison.sampleCount}):</span>
                <span>
                  Gross (pre-comm){' '}
                  <strong
                    className={
                      shadow.bspComparison.potPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                    }
                  >
                    {fmtSigned(shadow.bspComparison.netProfit)} ({fmtSignedPot(shadow.bspComparison.potPct)})
                  </strong>
                </span>
                {shadow.bspComparison.estNetProfit !== null && shadow.bspComparison.estNetPotPct !== null && (
                  <span>
                    · Est. Net (8%/10% AU comm){' '}
                    <strong
                      className={
                        shadow.bspComparison.estNetPotPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }
                    >
                      {fmtSigned(shadow.bspComparison.estNetProfit)} ({fmtSignedPot(shadow.bspComparison.estNetPotPct)})
                    </strong>
                  </span>
                )}
                <InfoPopover
                  label="How Betfair BSP Gross vs Net is calculated"
                  iconClassName="h-3.5 w-3.5"
                  content="Gross (pre-comm) settles winning bets at full official Betfair Starting Price before exchange commission. Est. Net (8%/10% AU comm) applies published 2026 Betfair Australia thoroughbred Market Base Rates by meeting state (10% NSW/ACT, 8% VIC/QLD/SA/WA/TAS/NT, 6% NZ/Intl) on winning net profit; actual account commission may vary by loyalty tier."
                />
              </span>
            ) : (
              <span className="text-[11px] text-[var(--ink-muted)]">
                Betfair BSP benchmark activates automatically once BSP data is populated
              </span>
            )}

            {shadow.flipped.races.length > 0 && (
              <button
                type="button"
                onClick={() => setShowFlippedList((v) => !v)}
                data-testid="toggle-flipped-races"
                className="inline-flex min-h-[34px] items-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-2.5 text-xs font-semibold text-[var(--ink)] hover:border-[#0D3B4C]"
              >
                {showFlippedList ? 'Hide' : 'Inspect'} {shadow.flipped.races.length} Flipped Races
                {showFlippedList ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </button>
            )}
          </div>
        </section>
      </div>

      {/* CLV & Pre-Jump Timing Strip (Prominent from Day 1) */}
      <section
        data-testid="model-clv-strip"
        className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
              Closing Line Value (CLV) &amp; Pre-Jump Timing
            </h2>
            <InfoPopover
              label="About Closing Line Value (CLV)"
              iconClassName="h-3.5 w-3.5"
              content="CLV measures whether our locked pre-jump odds beat the official closing Starting Price (SP) or Betfair BSP: ((live / closing) - 1) × 100. Positive CLV is the strongest early leading indicator of genuine edge before 400+ races accumulate."
            />
          </div>
          <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
            {hygiene.stakedRacesCount} staked races
            {hygiene.skippedVoidCount > 0 ? ` · ${hygiene.skippedVoidCount} skipped/void` : ''}
          </span>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-3 tabular-nums">
          <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
            <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
              CLV vs. Closing SP ({hygiene.clvSummary.spSampleCount})
            </div>
            <div
              data-testid="clv-sp-value"
              className={`mt-0.5 text-base font-bold ${
                hygiene.clvSummary.avgClvSpPct === null
                  ? 'text-[var(--ink-muted)]'
                  : hygiene.clvSummary.avgClvSpPct >= 0
                  ? 'text-[var(--pos)]'
                  : 'text-[var(--neg)]'
              }`}
            >
              {hygiene.clvSummary.avgClvSpPct !== null
                ? `${hygiene.clvSummary.avgClvSpPct > 0 ? '+' : ''}${hygiene.clvSummary.avgClvSpPct.toFixed(2)}%`
                : '—'}
            </div>
            <div className="text-[10.5px] text-[var(--ink-muted)]">
              {hygiene.clvSummary.positiveClvSpPct !== null
                ? `${hygiene.clvSummary.positiveClvSpPct.toFixed(0)}% beat closing SP`
                : 'Awaiting settled SP races'}
            </div>
          </div>

          <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
            <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
              CLV vs. Betfair BSP ({hygiene.clvSummary.bspSampleCount})
            </div>
            <div
              data-testid="clv-bsp-value"
              className={`mt-0.5 text-base font-bold ${
                hygiene.clvSummary.avgClvBspPct === null
                  ? 'text-[var(--ink-muted)]'
                  : hygiene.clvSummary.avgClvBspPct >= 0
                  ? 'text-[var(--pos)]'
                  : 'text-[var(--neg)]'
              }`}
            >
              {hygiene.clvSummary.avgClvBspPct !== null
                ? `${hygiene.clvSummary.avgClvBspPct > 0 ? '+' : ''}${hygiene.clvSummary.avgClvBspPct.toFixed(2)}%`
                : '— (BSP blocked)'}
            </div>
            <div className="text-[10.5px] text-[var(--ink-muted)]">
              {hygiene.clvSummary.positiveClvBspPct !== null
                ? `${hygiene.clvSummary.positiveClvBspPct.toFixed(0)}% beat exchange BSP`
                : 'Unavailable from cloud CI (archived)'}
            </div>
          </div>

          <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-3 py-2.5">
            <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
              Avg Pre-Jump Lock Timing
            </div>
            <div data-testid="avg-minutes-to-jump" className="mt-0.5 text-base font-bold text-[var(--ink)]">
              {hygiene.clvSummary.avgMinutesToJump !== null
                ? `T-${hygiene.clvSummary.avgMinutesToJump.toFixed(1)}m`
                : '—'}
            </div>
            <div className="text-[10.5px] text-[var(--ink-muted)]">
              {hygiene.clvSummary.minutesToJumpSampleCount > 0
                ? `Across ${hygiene.clvSummary.minutesToJumpSampleCount} locked races`
                : 'Recorded automatically on v2.0 locks'}
            </div>
          </div>
        </div>
      </section>

      {/* Expandable Flipped Races Table */}
      {showFlippedList && shadow.flipped.races.length > 0 && (
        <section
          data-testid="flipped-races-panel"
          className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
        >
          <h3 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
            Flipped Races — Where {activeVerLabel} Disagreed With Legacy ({shadow.flipped.races.length})
          </h3>
          <div className="mt-2.5 overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--hairline)] bg-[var(--surface-band)]/75 text-[11px] uppercase text-[var(--ink-muted)]">
                  <th className="px-3 py-2">Race</th>
                  <th className="px-3 py-2">{activeVerLabel} Selection</th>
                  <th className="px-3 py-2">Legacy Selection</th>
                  <th className="px-3 py-2 text-right">{activeVerLabel} P/L</th>
                  <th className="px-3 py-2 text-right">Legacy P/L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--hairline)] tabular-nums">
                {shadow.flipped.races.map((r) => (
                  <tr key={r.settlementId} className="hover:bg-[var(--surface-band)]/50">
                    <td className="px-3 py-2">
                      {onOpenRace ? (
                        <button
                          type="button"
                          onClick={() => onOpenRace(r.date, r.meetingSlug, r.raceId)}
                          className="font-semibold text-[var(--ink)] hover:underline"
                        >
                          {r.meetingName} R{r.raceNumber}
                        </button>
                      ) : (
                        <span className="font-semibold text-[var(--ink)]">
                          {r.meetingName} R{r.raceNumber}
                        </span>
                      )}
                      <div className="text-[10px] text-[var(--ink-muted)]">{r.date}</div>
                    </td>
                    <td className="px-3 py-2">
                      <span className={r.v12Won ? 'font-bold text-[var(--pos)]' : 'text-[var(--ink)]'}>
                        {r.v12Runner}
                      </span>{' '}
                      <span className="text-[var(--ink-muted)]">@ ${r.v12Odds.toFixed(2)}</span>
                      {r.v12Won && (
                        <span className="ml-1.5 rounded bg-[var(--pos-bg)] px-1 py-0.5 text-[10px] font-bold text-[var(--pos)]">
                          WON
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <span className={r.legacyWon ? 'font-bold text-[var(--pos)]' : 'text-[var(--ink-muted)]'}>
                        {r.legacyRunner}
                      </span>{' '}
                      <span className="text-[var(--ink-muted)]">@ ${r.legacyOdds.toFixed(2)}</span>
                      {r.legacyWon && (
                        <span className="ml-1.5 rounded bg-[var(--pos-bg)] px-1 py-0.5 text-[10px] font-bold text-[var(--pos)]">
                          WON
                        </span>
                      )}
                    </td>
                    <td
                      className={`px-3 py-2 text-right font-bold ${
                        r.v12Profit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }`}
                    >
                      {fmtSigned(r.v12Profit)}
                    </td>
                    <td
                      className={`px-3 py-2 text-right font-semibold ${
                        r.legacyProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                      }`}
                    >
                      {fmtSigned(r.legacyProfit)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* 3. DATA HYGIENE & PIPELINE COVERAGE */}
      <section
        data-testid="data-hygiene-section"
        className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
              Data Hygiene &amp; Pipeline Coverage
            </h2>
            <p className="text-[11px] text-[var(--ink-muted)]">
              Honest real-data telemetry across {hygiene.totalSettledRaces} settled races in scope
              {hygiene.skippedVoidCount > 0 && (
                <span
                  data-testid="hygiene-skipped-void-note"
                  title="Closing-price and BSP denominators count staked races only; skipped (odds-on / over-$15 / no-overlay) and void races are excluded from stake denominators."
                  className="ml-1 font-medium text-[var(--ink)]"
                >
                  ({hygiene.stakedRacesCount} staked · {hygiene.skippedVoidCount} skipped/void)
                </span>
              )}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
            {hygiene.versionCounts.v20 > 0 && (
              <span className="rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2 py-0.5 font-semibold text-[var(--rated-text)]">
                v2.0: {hygiene.versionCounts.v20}
              </span>
            )}
            {(hygiene.versionCounts.v12 > 0 || hygiene.versionCounts.v20 === 0) && (
              <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 font-semibold text-[var(--ink-muted)]">
                v1.2: {hygiene.versionCounts.v12}
              </span>
            )}
            {hygiene.versionCounts.v11 > 0 && (
              <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[var(--ink-muted)]">
                v1.1: {hygiene.versionCounts.v11}
              </span>
            )}
            {hygiene.versionCounts.v10 > 0 && (
              <span className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[var(--ink-muted)]">
                v1.0: {hygiene.versionCounts.v10}
              </span>
            )}
          </div>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-2.5 md:grid-cols-2 lg:grid-cols-3">
          {hygiene.metrics.map((m) => {
            const barColor =
              m.status === 'good'
                ? 'bg-[#15803D]'
                : m.status === 'warn'
                ? 'bg-[#D97706]'
                : 'bg-[#64748B]';
            const badgeClass =
              m.status === 'good'
                ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                : m.status === 'warn'
                ? 'border-[#D97706]/40 bg-[#FEF3C7]/60 text-[#B45309] dark:bg-[#78350F]/30 dark:text-[#FBBF24]'
                : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]';

            return (
              <div
                key={m.key}
                className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-[var(--ink)]">{m.label}</span>
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${badgeClass}`}
                  >
                    {m.pct !== null ? `${m.pct.toFixed(0)}%` : m.status === 'deferred' ? 'Lazy' : '—'}
                  </span>
                </div>

                <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--hairline)]">
                  <div
                    style={{ width: `${Math.min(100, Math.max(0, m.pct ?? 0))}%` }}
                    className={`h-full rounded-full transition-all ${barColor}`}
                  />
                </div>

                <div className="mt-1.5 text-[11px] text-[var(--ink-muted)]">{m.note}</div>
              </div>
            );
          })}
        </div>
      </section>

      {/* 4. COLLAPSED-BY-DEFAULT FACTOR DIAGNOSTICS (25) WITH SAMPLE-GOAL PROGRESS */}
      <section
        data-testid="factor-health-section"
        className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 p-4">
          <button
            type="button"
            aria-expanded={factorsExpanded}
            data-testid="factor-diagnostics-toggle"
            onClick={() => setFactorsExpanded((v) => !v)}
            className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-3 text-left"
          >
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <Layers className="h-4 w-4 text-[var(--ink-muted)]" />
                <h2 className="font-display text-sm font-bold uppercase tracking-wide text-[var(--ink)]">
                  Factor Diagnostics ({factorHealth.factors.length || 25})
                </h2>
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--rated-text)]">
                  {factorsExpanded ? (
                    <>
                      Collapse <ChevronUp className="h-3.5 w-3.5" />
                    </>
                  ) : (
                    <>
                      Expand <ChevronDown className="h-3.5 w-3.5" />
                    </>
                  )}
                </span>
                {feedTelemetry.total === 0 ? (
                  <span
                    data-testid="factor-feed-status-badge"
                    className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                  >
                    Awaiting audit telemetry
                  </span>
                ) : (
                  <>
                    <span
                      data-testid="factor-feed-status-badge"
                      className={`rounded border px-2 py-0.5 text-[10px] font-semibold tabular-nums ${
                        feedTelemetry.lowOrNeutral === 0
                          ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                          : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                      }`}
                    >
                      {feedTelemetry.active}/{feedTelemetry.total} active
                      {feedTelemetry.lowOrNeutral > 0
                        ? ` · ${feedTelemetry.lowOrNeutral} neutral/low-coverage`
                        : ''}
                    </span>
                    {brokenFeedCount > 0 && (
                      <span
                        data-testid="factor-feed-alert-badge"
                        className="inline-flex items-center gap-1 rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-2 py-0.5 text-[10px] font-bold text-[var(--brand-coral-text)]"
                      >
                        <AlertTriangle className="h-3 w-3" />
                        {brokenFeedCount} feed {brokenFeedCount === 1 ? 'alert' : 'alerts'}
                      </span>
                    )}
                  </>
                )}
              </div>

              <div className="mt-1.5 flex flex-wrap items-center gap-2.5 text-[11px] text-[var(--ink-muted)] tabular-nums">
                <span data-testid="sample-goal-progress">
                  <strong className="text-[var(--ink)]">
                    {shadow.pairedCount} / {MODEL_SIGNIFICANCE_TARGET}
                  </strong>{' '}
                  races for version check &amp; factor tuning
                </span>
                <div className="h-1.5 w-28 overflow-hidden rounded-full bg-[var(--hairline)]">
                  <div
                    style={{ width: `${raceGoalPct}%` }}
                    className="h-full rounded-full bg-[var(--brand-petrol-btn)]"
                  />
                </div>
                <span className="rounded bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                  {shadow.pairedCount < MODEL_SIGNIFICANCE_TARGET
                    ? 'Phase: Feed Check'
                    : 'Phase: Tuning Ready'}
                </span>
              </div>
            </div>
          </button>

          {factorsExpanded && !auditRacesLoaded && onRequestAuditRaces && (
            <button
              type="button"
              disabled={loadingAuditRaces}
              onClick={onRequestAuditRaces}
              className="min-h-[36px] rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] px-3 text-xs font-semibold text-[var(--ink)] hover:border-[#0D3B4C]"
            >
              {loadingAuditRaces ? 'Loading…' : 'Upgrade to Full-Field Runners'}
            </button>
          )}
        </div>

        {factorsExpanded && (
          <div className="border-t border-[var(--hairline)] px-4 pb-4 pt-3">
            {sortedFactors.length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--hairline)] py-8 text-center text-xs text-[var(--ink-muted)]">
                <p>No factor audit telemetry loaded for this scope yet.</p>
                {!auditRacesLoaded && onRequestAuditRaces && (
                  <button
                    type="button"
                    onClick={onRequestAuditRaces}
                    className="mt-2.5 min-h-[38px] rounded-md bg-[var(--brand-petrol-btn)] px-3.5 text-xs font-semibold text-white"
                  >
                    Load Full-Field Factor Audit
                  </button>
                )}
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--hairline)] bg-[var(--surface-band)]/75 text-[11px] font-semibold uppercase text-[var(--ink-muted)]">
                      <th className="px-3 py-2">Factor</th>
                      <th className="px-3 py-2 text-right">Wt</th>
                      <th className="px-3 py-2 text-right">
                        <button
                          type="button"
                          onClick={() => toggleFactorSort('coverage')}
                          className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                        >
                          Coverage <ArrowUpDown className="h-3 w-3 opacity-60" />
                        </button>
                      </th>
                      <th className="px-3 py-2 text-right">
                        <span className="inline-flex items-center justify-end gap-1">
                          <button
                            type="button"
                            onClick={() => toggleFactorSort('mean')}
                            className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                          >
                            Avg Score (Spread) <ArrowUpDown className="h-3 w-3 opacity-60" />
                          </button>
                          <InfoPopover
                            label="About Avg Score and Spread"
                            iconClassName="h-3 w-3"
                            content="Average score out of 10 (5.0 = neutral). ± shows the typical spread around the average; SD 0.00 means the factor is stuck at a constant score."
                          />
                        </span>
                      </th>
                      <th className="px-3 py-2">Feed Status</th>
                      <th className="px-3 py-2 text-right">
                        <span className="inline-flex items-center justify-end gap-1">
                          <button
                            type="button"
                            onClick={() => toggleFactorSort('delta')}
                            className="inline-flex items-center gap-1 hover:text-[var(--ink)]"
                          >
                            Win Rate Gap <ArrowUpDown className="h-3 w-3 opacity-60" />
                          </button>
                          <InfoPopover
                            label="About Win Rate Gap"
                            iconClassName="h-3 w-3"
                            content="Hit = win rate; Δ = difference (high-scoring group minus low-scoring group); pp = percentage points (e.g., +28.7pp = 28.7 percentage points higher win rate, not a relative %). Default split is ≥6.0 vs <6.0; a 'med' tag means a median split was used because scores cluster above 6.0. A dash (—) means too few races in either group to compare yet."
                          />
                        </span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--hairline)] tabular-nums">
                    {sortedFactors.map((f) => (
                      <tr
                        key={f.key}
                        className={`hover:bg-[var(--surface-band)]/50 ${f.isZeroed ? 'opacity-65' : ''}`}
                      >
                        <td className="px-3 py-2 font-semibold text-[var(--ink)]">{f.label}</td>
                        <td className="px-3 py-2 text-right text-[11px] font-semibold text-[var(--ink-muted)]">
                          {f.weight.toFixed(2)}%
                        </td>
                        <td className="px-3 py-2 text-right">
                          <span className="font-semibold text-[var(--ink)]">
                            {f.coveragePct.toFixed(0)}%
                          </span>{' '}
                          <span className="text-[11px] text-[var(--ink-muted)]">
                            ({f.populatedCount}/{f.totalEvaluated})
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right text-[var(--ink-muted)]">
                          {f.meanScore !== null
                            ? `${f.meanScore.toFixed(2)} ± ${f.stdDev?.toFixed(2) ?? '0.00'}`
                            : '—'}
                        </td>
                        <td className="px-3 py-2">
                          {f.isZeroed ? (
                            <span
                              data-testid="zeroed-factor-badge"
                              className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                            >
                              Zeroed (v2.0)
                            </span>
                          ) : f.isConstant ? (
                            <span
                              data-testid="constant-factor-badge"
                              className="inline-flex items-center gap-1 rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--brand-coral-text)]"
                            >
                              <AlertTriangle className="h-3 w-3" />
                              Constant
                            </span>
                          ) : f.coveragePct === 0 ? (
                            <span className="inline-flex items-center gap-1 rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--brand-coral-text)]">
                              <AlertTriangle className="h-3 w-3" />
                              0% Feed
                            </span>
                          ) : (
                            <span className="rounded border border-[var(--pos-border)] bg-[var(--pos-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--pos)]">
                              Active
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right">
                          {f.winRateDeltaPp !== null ? (
                            <span className="inline-flex items-center justify-end gap-1">
                              <span
                                className={`font-semibold ${
                                  f.winRateDeltaPp >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
                                }`}
                              >
                                {f.winRateDeltaPp > 0 ? '+' : ''}
                                {f.winRateDeltaPp.toFixed(1)}pp
                              </span>
                              {f.splitMethod === 'median' && (
                                <span
                                  data-testid="median-split-badge"
                                  title={`Median split (at ${f.splitThreshold?.toFixed(2) ?? 'median'}) used because scores cluster above 6.0`}
                                  className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1 py-0.5 text-[9.5px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]"
                                >
                                  med
                                </span>
                              )}
                            </span>
                          ) : (
                            <span className="text-[var(--ink-muted)]">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
