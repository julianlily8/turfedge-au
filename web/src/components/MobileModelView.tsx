import { useMemo, useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronUp, Database } from 'lucide-react';
import type { ModelViewProps } from './DesktopModelView';
import {
  MODEL_SIGNIFICANCE_TARGET,
  buildModelVerdictSentence,
  computeFlippedAvgWinOdds,
  formatFlippedOddsSummary,
} from '../lib/modelDiagnostics';
import { CalibrationChart } from './CalibrationChart';
import { HistoryScopeSelect } from './HistoryScopeSelect';
import { InfoPopover } from './InfoPopover';
import { ResultsEquityChart } from './ResultsEquityChart';

type MobileModelTab = 'calibration' | 'shadow' | 'factors' | 'hygiene';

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

export type MobileModelViewProps = ModelViewProps & {
  initialSubTab?: MobileModelTab;
};

export function MobileModelView({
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
  initialSubTab = 'calibration',
}: MobileModelViewProps) {
  const [subTab, setSubTab] = useState<MobileModelTab>(initialSubTab);
  const [factorsExpanded, setFactorsExpanded] = useState<boolean>(false);
  const [showAllFlipped, setShowAllFlipped] = useState<boolean>(false);

  const activeVerLabel =
    historyScope === 'v2.0_live'
      ? 'v2.0'
      : historyScope === 'v1.2_archived'
      ? 'v1.2'
      : hygiene.versionCounts.v20 > 0
      ? 'v2.0'
      : 'v1.2';

  const verdictSentence = useMemo(() => buildModelVerdictSentence(shadow), [shadow]);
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
  const brokenFeedCount = useMemo(
    () => factorHealth.factors.filter((f) => !f.isZeroed && (f.coveragePct === 0 || f.isConstant)).length,
    [factorHealth.factors]
  );
  const feedTelemetry = useMemo(() => {
    const weighted = factorHealth.factors.filter((f) => !f.isZeroed);
    const total = weighted.length;
    if (total === 0) return { total: 0, active: 0, lowOrNeutral: 0, zeroedCount: factorHealth.factors.length };
    const active = weighted.filter((f) => f.coveragePct >= 20 && !f.isConstant).length;
    return { total, active, lowOrNeutral: total - active, zeroedCount: factorHealth.factors.length - total };
  }, [factorHealth.factors]);
  const raceGoalPct = Math.min(100, Math.round((shadow.pairedCount / MODEL_SIGNIFICANCE_TARGET) * 100));

  if (loadingSettlements && hygiene.totalSettledRaces === 0) {
    return (
      <div className="space-y-3">
        <div className="h-12 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
        <div className="h-64 animate-pulse rounded-lg border border-[var(--hairline)] bg-[var(--surface)]" />
      </div>
    );
  }

  return (
    <div className="space-y-3" data-testid="mobile-model-view">
      {/* Compact Scope + History + Audit Button */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div
          className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-0.5"
          role="group"
          aria-label="Model track scope"
        >
          <button
            type="button"
            onClick={() => onToggleCoreOnly(true)}
            className={`min-h-[38px] rounded px-2.5 text-xs font-semibold ${
              coreOnly ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
            }`}
          >
            Main Tracks
          </button>
          <button
            type="button"
            onClick={() => onToggleCoreOnly(false)}
            className={`min-h-[38px] rounded px-2.5 text-xs font-semibold ${
              !coreOnly ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
            }`}
          >
            All Tracks
          </button>
        </div>

        <div className="flex items-center gap-1.5">
          <HistoryScopeSelect
            value={historyScope}
            onChange={onHistoryScopeChange}
            compact
            variant="technical"
          />
          {!auditRacesLoaded && onRequestAuditRaces && (
            <button
              type="button"
              disabled={loadingAuditRaces}
              onClick={onRequestAuditRaces}
              data-testid="load-full-audit-btn"
              className="inline-flex min-h-[38px] items-center gap-1 rounded-md border border-[#0D3B4C] bg-[var(--rated-bg)] px-2.5 text-[11px] font-semibold text-[var(--rated-text)]"
            >
              <Database className="h-3.5 w-3.5" />
              {loadingAuditRaces ? 'Loading…' : 'Full Audit'}
            </button>
          )}
        </div>
      </div>

      {/* Plain-English Verdict Banner */}
      <div
        data-testid="model-verdict-banner"
        className="card-lift rounded-lg border border-[var(--rated-border)] bg-[var(--rated-bg)]/75 px-3 py-2.5 text-xs leading-relaxed text-[var(--ink)]"
      >
        <span className="mr-1.5 inline-block rounded bg-[var(--brand-petrol-btn)] px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-wider text-white">
          Verdict
        </span>
        {verdictSentence}
      </div>

      {/* 4-Way Segmented Mobile Sub-Tabs */}
      <div
        className="grid grid-cols-4 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-1"
        role="tablist"
        aria-label="Model diagnostic sections"
      >
        {(
          [
            { key: 'calibration', label: 'Calib.' },
            { key: 'shadow', label: 'Shadow' },
            { key: 'factors', label: 'Factors' },
            { key: 'hygiene', label: 'Hygiene' },
          ] as { key: MobileModelTab; label: string }[]
        ).map((tab) => {
          const active = subTab === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setSubTab(tab.key)}
              className={`min-h-[40px] rounded-md text-xs font-semibold transition ${
                active ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* 1. CALIBRATION */}
      {subTab === 'calibration' && (
        <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                Calibration &amp; Reliability
              </h2>
              <InfoPopover
                label="About Calibration and Reliability"
                content="Measures whether our win chances match reality. Dots sitting right on the dashed line mean our odds are accurate over time."
              />
            </div>
            <div className="inline-flex rounded border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5">
              <button
                type="button"
                onClick={() => onCalibrationModeChange('top_picks')}
                className={`min-h-[34px] rounded px-2 text-[11px] font-semibold ${
                  calibrationMode === 'top_picks' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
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
                className={`min-h-[34px] rounded px-2 text-[11px] font-semibold ${
                  calibrationMode === 'all_runners' ? 'bg-[var(--brand-petrol-btn)] text-white' : 'text-[var(--ink-muted)]'
                }`}
              >
                All
              </button>
            </div>
          </div>

          <div className="mt-2.5 grid grid-cols-3 gap-2 text-center tabular-nums">
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-1.5 py-1.5">
              <div className="flex items-center justify-center gap-0.5 text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                <span>ECE</span>
                <InfoPopover
                  label="What is ECE?"
                  iconClassName="h-3 w-3"
                  content="Expected Calibration Error: average gap between our predicted win % and actual win rate. 0% is perfect; under 5% is well calibrated."
                />
              </div>
              <div className="text-sm font-bold text-[var(--ink)]">
                {calibration.ecePct !== null ? `${calibration.ecePct.toFixed(1)}%` : '—'}
              </div>
              {calibration.ecePct !== null && (
                <div className="text-[9.5px] leading-tight text-[var(--ink-muted)]">
                  Odds off ~{calibration.ecePct.toFixed(1)}%
                </div>
              )}
            </div>
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-1.5 py-1.5">
              <div className="flex items-center justify-center gap-0.5 text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                <span>Log-Loss</span>
                <InfoPopover
                  label="What is Log-Loss?"
                  iconClassName="h-3 w-3"
                  content="Measures how sharp and honest our win probabilities are, penalising overconfident misses. A 50/50 coin flip scores 0.693 — lower is better."
                />
              </div>
              <div className="text-sm font-bold text-[var(--ink)]">
                {calibration.logLoss !== null ? calibration.logLoss.toFixed(3) : '—'}
              </div>
              <div className="text-[9.5px] leading-tight text-[var(--ink-muted)]">
                Coin flip 0.693
              </div>
            </div>
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-1.5 py-1.5">
              <div className="flex items-center justify-center gap-0.5 text-[10px] font-semibold uppercase text-[var(--ink-muted)]">
                <span>Brier</span>
                <InfoPopover
                  label="What is Brier Score?"
                  iconClassName="h-3 w-3"
                  content="Average squared error between predicted win chance and actual outcome. Pure 50/50 guessing scores 0.250 — lower is better."
                />
              </div>
              <div className="text-sm font-bold text-[var(--ink)]">
                {calibration.brier !== null ? calibration.brier.toFixed(3) : '—'}
              </div>
              <div className="text-[9.5px] leading-tight text-[var(--ink-muted)]">
                Guessing 0.250
              </div>
            </div>
          </div>

          <p className="mt-2 text-[11px] leading-snug text-[var(--ink-muted)]">
            When we say 30%, it should win ~3 in 10. Closer to the dashed line = more honest odds. Hollow dots = fewer than 10 races. Grey bars = number of races in each group.
          </p>

          <div className="mt-2.5">
            <CalibrationChart bins={calibration.bins} isDark={isDark} height={195} compact />
          </div>

          <div className="mt-2 grid grid-cols-5 gap-1 text-center text-[10px] tabular-nums">
            {calibration.bins.map((b) => (
              <div
                key={b.key}
                className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/60 py-1 text-[var(--ink-muted)]"
              >
                <div className="font-semibold text-[var(--ink)]">{b.label}</div>
                <div>n={b.count}</div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* 2. SHADOW A/B */}
      {subTab === 'shadow' && (
        <div className="space-y-2.5">
          <section className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center gap-1.5">
              <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                New vs. Old Version (A/B) (
                {shadow.skippedByLegacyCount > 0
                  ? `${shadow.pairedCount} of ${shadow.totalStakedCurrentCount} paired`
                  : `${shadow.pairedCount} paired`}
                )
              </h2>
              <InfoPopover
                label="About New vs. Old Version A/B test"
                content={`Side-by-side live test comparing ${activeVerLabel} ratings against the frozen original v1.0 baseline on the exact same settled races.`}
              />
            </div>

            {shadow.skippedByLegacyCount > 0 && (
              <p className="mt-1 text-[10.5px] text-[var(--ink-muted)] tabular-nums">
                {shadow.pairedCount} paired of {shadow.totalStakedCurrentCount} settled — {shadow.skippedByLegacyCount} skipped by old version
              </p>
            )}
            <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs tabular-nums">
              <div className="rounded border border-[var(--rated-border)] bg-[var(--rated-bg)]/55 p-2.5">
                <div className="flex items-center gap-1 text-[10px] font-bold uppercase text-[var(--rated-text)]">
                  <span>Shared Picks ({shadow.agreed.count})</span>
                  <InfoPopover
                    label="About Shared Picks accuracy"
                    iconClassName="h-3 w-3"
                    content="Races where both versions picked the same horse #1. Negative Log-Loss delta (LL Δ) means the new version priced that horse more accurately."
                  />
                </div>
                <div
                  data-testid="model-shared-ll-delta"
                  className={`mt-1 text-sm font-bold ${
                    shadow.agreed.llDelta !== null && shadow.agreed.llDelta <= 0
                      ? 'text-[var(--pos)]'
                      : 'text-[var(--neg)]'
                  }`}
                >
                  LL Δ{' '}
                  {shadow.agreed.llDelta !== null
                    ? `${shadow.agreed.llDelta > 0 ? '+' : ''}${shadow.agreed.llDelta.toFixed(3)}`
                    : '—'}
                </div>
                <div className="mt-0.5 text-[10px] leading-snug text-[var(--ink-muted)]">
                  {shadow.agreed.llDelta === null
                    ? 'Same-horse accuracy'
                    : shadow.agreed.llDelta <= 0
                    ? 'New version priced closer'
                    : 'Old version priced closer'}
                </div>
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 p-2.5">
                <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
                  Flipped ({shadow.flipped.count})
                </div>
                <div className="mt-1 text-xs font-bold text-[var(--ink)]">
                  {activeVerLabel} {shadow.flipped.v12.wins}W vs Leg {shadow.flipped.legacy.wins}W
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  {fmtSigned(shadow.flipped.v12.netProfit)} vs {fmtSigned(shadow.flipped.legacy.netProfit)}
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

            <div className="mt-2.5">
              <ResultsEquityChart
                points={shadow.dualCurve}
                netProfit={shadow.allPaired.v12.netProfit}
                showLegacy={true}
                hasLegacySeries={shadow.dualCurve.length > 0}
                isDark={isDark}
                height={180}
                compact
              />
            </div>

            {shadow.bspComparison.sampleCount > 0 &&
              shadow.bspComparison.netProfit !== null &&
              shadow.bspComparison.potPct !== null && (
                <div
                  data-testid="bsp-benchmark-summary-mobile"
                  className="mt-2.5 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-[var(--hairline)] pt-2 text-[11px] tabular-nums text-[var(--ink-muted)]"
                >
                  <span>Betfair BSP ({shadow.bspComparison.sampleCount}):</span>
                  <span>
                    Gross (pre-comm){' '}
                    <strong className={shadow.bspComparison.potPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'}>
                      {fmtSigned(shadow.bspComparison.netProfit)} ({fmtSignedPot(shadow.bspComparison.potPct)})
                    </strong>
                  </span>
                  {shadow.bspComparison.estNetProfit !== null && shadow.bspComparison.estNetPotPct !== null && (
                    <span>
                      · Est. Net (8%/10% AU comm){' '}
                      <strong className={shadow.bspComparison.estNetPotPct >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'}>
                        {fmtSigned(shadow.bspComparison.estNetProfit)} ({fmtSignedPot(shadow.bspComparison.estNetPotPct)})
                      </strong>
                    </span>
                  )}
                  <InfoPopover
                    label="How Betfair BSP Gross vs Net is calculated"
                    iconClassName="h-3 w-3"
                    content="Gross (pre-comm) settles wins at full Betfair SP before commission. Est. Net (8%/10% AU comm) applies published 2026 Betfair Australia thoroughbred Market Base Rates by meeting state (10% NSW/ACT, 8% VIC/QLD/SA/WA/TAS/NT, 6% NZ/Intl) on winning net profit."
                  />
                </div>
              )}
          </section>

          {shadow.flipped.races.length > 0 && (
            <section
              data-testid="flipped-races-panel"
              className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
            >
              <div className="flex items-center justify-between gap-2">
                <h3 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                  Flipped Races (
                  {shadow.flipped.races.length > 10 && !showAllFlipped
                    ? `10 of ${shadow.flipped.races.length}`
                    : shadow.flipped.races.length}
                  )
                </h3>
                {shadow.flipped.races.length > 10 && (
                  <button
                    type="button"
                    data-testid="mobile-flipped-expand-btn"
                    onClick={() => setShowAllFlipped((v) => !v)}
                    className="inline-flex min-h-[30px] items-center gap-0.5 rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 text-[11px] font-semibold text-[var(--rated-text)]"
                  >
                    {showAllFlipped ? (
                      <>
                        Show fewer <ChevronUp className="h-3 w-3" />
                      </>
                    ) : (
                      <>
                        Show all {shadow.flipped.races.length} <ChevronDown className="h-3 w-3" />
                      </>
                    )}
                  </button>
                )}
              </div>
              <div className="mt-2 space-y-2">
                {(showAllFlipped ? shadow.flipped.races : shadow.flipped.races.slice(0, 10)).map((r) => (
                  <button
                    key={r.settlementId}
                    type="button"
                    onClick={() => onOpenRace?.(r.date, r.meetingSlug, r.raceId)}
                    className="block w-full rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 p-2.5 text-left text-xs tabular-nums"
                  >
                    <div className="flex justify-between gap-2">
                      <span className="font-bold text-[var(--ink)]">
                        {r.meetingName} R{r.raceNumber}
                      </span>
                      <span className="text-[10px] text-[var(--ink-muted)]">{r.date}</span>
                    </div>
                    <div className="mt-1 flex justify-between gap-2">
                      <span className={r.v12Won ? 'font-bold text-[var(--pos)]' : 'text-[var(--ink)]'}>
                        {activeVerLabel}: {r.v12Runner}
                      </span>
                      <span className={r.v12Profit >= 0 ? 'font-bold text-[var(--pos)]' : 'text-[var(--neg)]'}>
                        {fmtSigned(r.v12Profit)}
                      </span>
                    </div>
                    <div className="mt-0.5 flex justify-between gap-2 text-[var(--ink-muted)]">
                      <span className={r.legacyWon ? 'font-bold text-[var(--pos)]' : ''}>
                        Leg: {r.legacyRunner}
                      </span>
                      <span>{fmtSigned(r.legacyProfit)}</span>
                    </div>
                  </button>
                ))}
              </div>
              {shadow.flipped.races.length > 10 && (
                <button
                  type="button"
                  onClick={() => setShowAllFlipped((v) => !v)}
                  className="mt-2.5 flex min-h-[38px] w-full items-center justify-center gap-1 rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/75 text-xs font-semibold text-[var(--ink)]"
                >
                  {showAllFlipped ? (
                    <>
                      Show fewer <ChevronUp className="h-3.5 w-3.5" />
                    </>
                  ) : (
                    <>
                      Show all {shadow.flipped.races.length} <ChevronDown className="h-3.5 w-3.5" />
                    </>
                  )}
                </button>
              )}
            </section>
          )}
        </div>
      )}

      {/* 3. FACTOR DIAGNOSTICS (Collapsed by default with sample-goal progress) */}
      {subTab === 'factors' && (
        <section
          data-testid="factor-health-section"
          className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
        >
          <button
            type="button"
            aria-expanded={factorsExpanded}
            data-testid="factor-diagnostics-toggle"
            onClick={() => setFactorsExpanded((v) => !v)}
            className="flex w-full items-start justify-between gap-2 text-left"
          >
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                  Factor Diagnostics ({factorHealth.factors.length || 25})
                </h2>
                {feedTelemetry.total === 0 ? (
                  <span
                    data-testid="factor-feed-status-badge"
                    className="rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-1.5 py-0.5 text-[9.5px] font-semibold text-[var(--ink-muted)]"
                  >
                    Awaiting audit
                  </span>
                ) : (
                  <>
                    <span
                      data-testid="factor-feed-status-badge"
                      className={`rounded border px-1.5 py-0.5 text-[9.5px] font-semibold tabular-nums ${
                        feedTelemetry.lowOrNeutral === 0
                          ? 'border-[var(--pos-border)] bg-[var(--pos-bg)] text-[var(--pos)]'
                          : 'border-[var(--hairline)] bg-[var(--surface-band)] text-[var(--ink-muted)]'
                      }`}
                    >
                      {feedTelemetry.active}/{feedTelemetry.total} active
                      {feedTelemetry.lowOrNeutral > 0
                        ? ` · ${feedTelemetry.lowOrNeutral} low/neutral`
                        : ''}
                    </span>
                    {brokenFeedCount > 0 && (
                      <span
                        data-testid="factor-feed-alert-badge"
                        className="inline-flex items-center gap-0.5 rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-1.5 py-0.5 text-[9.5px] font-bold text-[var(--brand-coral-text)]"
                      >
                        <AlertTriangle className="h-3 w-3" /> {brokenFeedCount} alert
                      </span>
                    )}
                  </>
                )}
              </div>
              <div
                data-testid="sample-goal-progress"
                className="mt-1 text-[11px] text-[var(--ink-muted)] tabular-nums"
              >
                <strong className="text-[var(--ink)]">
                  {shadow.pairedCount} / {MODEL_SIGNIFICANCE_TARGET}
                </strong>{' '}
                races for version check &amp; tuning
              </div>
              <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--hairline)]">
                <div
                  style={{ width: `${raceGoalPct}%` }}
                  className="h-full rounded-full bg-[var(--brand-petrol-btn)]"
                />
              </div>
            </div>

            <span className="inline-flex shrink-0 items-center gap-0.5 text-xs font-semibold text-[var(--rated-text)]">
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
          </button>

          {factorsExpanded && (
            <div className="mt-3 space-y-2 border-t border-[var(--hairline)] pt-2.5">
              {factorHealth.factors.length === 0 ? (
                <p className="py-6 text-center text-xs text-[var(--ink-muted)]">
                  Tap Full Audit above to load runner-level factor telemetry.
                </p>
              ) : (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-2.5 py-1.5 text-[10.5px] font-semibold text-[var(--ink-muted)]">
                    <span className="inline-flex items-center gap-1">
                      <span>Avg Score (Spread)</span>
                      <InfoPopover
                        label="About Avg Score and Spread"
                        iconClassName="h-3 w-3"
                        content="Average score out of 10 (5.0 = neutral). ± shows the typical spread around the average; SD 0.00 means the factor is stuck at a constant score."
                      />
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <span>Win Rate Gap</span>
                      <InfoPopover
                        label="About Win Rate Gap"
                        iconClassName="h-3 w-3"
                        content="Hit = win rate; Δ = difference (high-scoring group minus low-scoring group); pp = percentage points (e.g., +28.7pp = 28.7 percentage points higher win rate, not a relative %). Default split is ≥6.0 vs <6.0; a 'med' tag means a median split was used because scores cluster above 6.0. A dash (—) means too few races in either group to compare yet."
                      />
                    </span>
                  </div>
                  {factorHealth.factors.map((f) => (
                    <div
                      key={f.key}
                      className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 p-2.5 text-xs tabular-nums"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-[var(--ink)]">
                          {f.label}{' '}
                          <span className="font-normal text-[10px] text-[var(--ink-muted)]">
                            ({f.weight.toFixed(1)}%)
                          </span>
                        </span>
                        {f.isZeroed ? (
                          <span
                            data-testid="zeroed-factor-badge"
                            className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]"
                          >
                            Zeroed (v2.0)
                          </span>
                        ) : f.isConstant ? (
                          <span
                            data-testid="constant-factor-badge"
                            className="inline-flex items-center gap-1 rounded border border-[var(--brand-coral)]/50 bg-[var(--value-tint)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--brand-coral-text)]"
                          >
                            <AlertTriangle className="h-3 w-3" /> Constant
                          </span>
                        ) : (
                          <span className="font-semibold text-[var(--ink)]">
                            {f.coveragePct.toFixed(0)}%
                          </span>
                        )}
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-[var(--ink-muted)]">
                        <span>
                          Avg {f.meanScore !== null ? f.meanScore.toFixed(2) : '—'} ±{' '}
                          {f.stdDev !== null ? f.stdDev.toFixed(2) : '—'}
                        </span>
                        <span className="inline-flex items-center gap-1">
                          <span>
                            Gap{' '}
                            {f.winRateDeltaPp !== null
                              ? `${f.winRateDeltaPp > 0 ? '+' : ''}${f.winRateDeltaPp.toFixed(1)}pp`
                              : '—'}
                          </span>
                          {f.winRateDeltaPp !== null && f.splitMethod === 'median' && (
                            <span
                              data-testid="median-split-badge"
                              title={`Median split (at ${f.splitThreshold?.toFixed(2) ?? 'median'}) used because scores cluster above 6.0`}
                              className="rounded border border-[var(--hairline)] bg-[var(--surface)] px-1 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-[var(--ink-muted)]"
                            >
                              med
                            </span>
                          )}
                        </span>
                      </div>
                    </div>
                  ))}
                </>
              )}
            </div>
          )}
        </section>
      )}

      {/* 4. DATA HYGIENE & CLV */}
      {subTab === 'hygiene' && (
        <section
          data-testid="data-hygiene-section"
          className="card-lift space-y-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                CLV &amp; Data Hygiene
              </h2>
              {hygiene.skippedVoidCount > 0 && (
                <p data-testid="hygiene-skipped-void-note" className="text-[10.5px] text-[var(--ink-muted)] tabular-nums">
                  {hygiene.stakedRacesCount} staked · {hygiene.skippedVoidCount} skipped/void
                </p>
              )}
            </div>
            <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
              {[
                hygiene.versionCounts.v20 > 0 ? `v2.0: ${hygiene.versionCounts.v20}` : null,
                hygiene.versionCounts.v12 > 0 || hygiene.versionCounts.v20 === 0 ? `v1.2: ${hygiene.versionCounts.v12}` : null,
                hygiene.versionCounts.v10 > 0 ? `v1.0: ${hygiene.versionCounts.v10}` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </div>

          {/* Mobile CLV Strip */}
          <div data-testid="model-clv-strip" className="grid grid-cols-3 gap-1.5 text-center tabular-nums">
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-1.5 py-2">
              <div className="text-[9.5px] font-bold uppercase text-[var(--ink-muted)]">CLV SP</div>
              <div className="mt-0.5 text-xs font-bold text-[var(--ink)]">
                {hygiene.clvSummary.avgClvSpPct !== null
                  ? `${hygiene.clvSummary.avgClvSpPct > 0 ? '+' : ''}${hygiene.clvSummary.avgClvSpPct.toFixed(1)}%`
                  : '—'}
              </div>
            </div>
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-1.5 py-2">
              <div className="text-[9.5px] font-bold uppercase text-[var(--ink-muted)]">CLV BSP</div>
              <div className="mt-0.5 text-xs font-bold text-[var(--ink)]">
                {hygiene.clvSummary.avgClvBspPct !== null
                  ? `${hygiene.clvSummary.avgClvBspPct > 0 ? '+' : ''}${hygiene.clvSummary.avgClvBspPct.toFixed(1)}%`
                  : '— (BSP)'}
              </div>
            </div>
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 px-1.5 py-2">
              <div className="text-[9.5px] font-bold uppercase text-[var(--ink-muted)]">Lock</div>
              <div className="mt-0.5 text-xs font-bold text-[var(--ink)]">
                {hygiene.clvSummary.avgMinutesToJump !== null
                  ? `T-${hygiene.clvSummary.avgMinutesToJump.toFixed(0)}m`
                  : '—'}
              </div>
            </div>
          </div>

          <div className="space-y-2">
            {hygiene.metrics.map((m) => {
              const barColor =
                m.status === 'good'
                  ? 'bg-[#15803D]'
                  : m.status === 'warn'
                  ? 'bg-[#D97706]'
                  : 'bg-[#64748B]';
              return (
                <div
                  key={m.key}
                  className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 p-2.5"
                >
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-bold text-[var(--ink)]">{m.label}</span>
                    <span className="font-bold tabular-nums text-[var(--ink-muted)]">
                      {m.pct !== null ? `${m.pct.toFixed(0)}%` : 'Lazy'}
                    </span>
                  </div>
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--hairline)]">
                    <div
                      style={{ width: `${Math.min(100, Math.max(0, m.pct ?? 0))}%` }}
                      className={`h-full rounded-full ${barColor}`}
                    />
                  </div>
                  <div className="mt-1 text-[11px] text-[var(--ink-muted)]">{m.note}</div>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
