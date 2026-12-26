import { useState } from 'react';
import { AlertTriangle, Database } from 'lucide-react';
import type { ModelViewProps } from './DesktopModelView';
import { CalibrationChart } from './CalibrationChart';
import { ResultsEquityChart } from './ResultsEquityChart';

type MobileModelTab = 'calibration' | 'shadow' | 'factors' | 'hygiene';

function fmtSigned(val: number): string {
  const abs = Math.abs(val).toFixed(2);
  if (val > 0) return `+$${abs}`;
  if (val < 0) return `-$${abs}`;
  return '$0.00';
}

export function MobileModelView({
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
}: ModelViewProps) {
  const [subTab, setSubTab] = useState<MobileModelTab>('calibration');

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
      {/* Compact Scope + Audit Button */}
      <div className="flex items-center justify-between gap-2">
        <div
          className="inline-flex rounded-md border border-[var(--hairline)] bg-[var(--surface)] p-0.5"
          role="group"
          aria-label="Model track scope"
        >
          <button
            type="button"
            onClick={() => onToggleCoreOnly(true)}
            className={`min-h-[40px] rounded px-2.5 text-xs font-semibold ${
              coreOnly ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
            }`}
          >
            Main Tracks
          </button>
          <button
            type="button"
            onClick={() => onToggleCoreOnly(false)}
            className={`min-h-[40px] rounded px-2.5 text-xs font-semibold ${
              !coreOnly ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
            }`}
          >
            All Tracks
          </button>
        </div>

        {!auditRacesLoaded && onRequestAuditRaces && (
          <button
            type="button"
            disabled={loadingAuditRaces}
            onClick={onRequestAuditRaces}
            data-testid="load-full-audit-btn"
            className="inline-flex min-h-[40px] items-center gap-1 rounded-md border border-[#0D3B4C] bg-[var(--rated-bg)] px-2.5 text-[11px] font-semibold text-[var(--rated-text)]"
          >
            <Database className="h-3.5 w-3.5" />
            {loadingAuditRaces ? 'Loading…' : 'Full Audit'}
          </button>
        )}
      </div>

      {/* Early Sample Notice */}
      {shadow.pairedCount < 200 && (
        <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-1.5 text-[11px] text-[var(--ink-muted)]">
          Diagnostic view · Early sample ({shadow.pairedCount} paired v1.2 races)
        </div>
      )}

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
                active ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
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
            <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
              Reliability Diagram
            </h2>
            <div className="inline-flex rounded border border-[var(--hairline)] bg-[var(--surface-band)] p-0.5">
              <button
                type="button"
                onClick={() => onCalibrationModeChange('top_picks')}
                className={`min-h-[34px] rounded px-2 text-[11px] font-semibold ${
                  calibrationMode === 'top_picks' ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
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
                  calibrationMode === 'all_runners' ? 'bg-[#0D3B4C] text-white' : 'text-[var(--ink-muted)]'
                }`}
              >
                All
              </button>
            </div>
          </div>

          <div className="mt-2.5 grid grid-cols-3 gap-2 text-center tabular-nums">
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 py-1.5">
              <div className="text-[10px] text-[var(--ink-muted)]">ECE</div>
              <div className="text-sm font-bold text-[var(--ink)]">
                {calibration.ecePct !== null ? `${calibration.ecePct.toFixed(1)}%` : '—'}
              </div>
            </div>
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 py-1.5">
              <div className="text-[10px] text-[var(--ink-muted)]">Log-Loss</div>
              <div className="text-sm font-bold text-[var(--ink)]">
                {calibration.logLoss !== null ? calibration.logLoss.toFixed(3) : '—'}
              </div>
            </div>
            <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 py-1.5">
              <div className="text-[10px] text-[var(--ink-muted)]">Brier</div>
              <div className="text-sm font-bold text-[var(--ink)]">
                {calibration.brier !== null ? calibration.brier.toFixed(3) : '—'}
              </div>
            </div>
          </div>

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
            <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
              v1.2 vs. Legacy Shadow ({shadow.pairedCount} paired)
            </h2>

            <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs tabular-nums">
              <div className="rounded border border-[var(--rated-border)] bg-[var(--rated-bg)]/55 p-2.5">
                <div className="text-[10px] font-bold uppercase text-[var(--rated-text)]">
                  Shared ({shadow.agreed.count})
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
              </div>
              <div className="rounded border border-[var(--hairline)] bg-[var(--surface-band)]/75 p-2.5">
                <div className="text-[10px] font-bold uppercase text-[var(--ink-muted)]">
                  Flipped ({shadow.flipped.count})
                </div>
                <div className="mt-1 text-xs font-bold text-[var(--ink)]">
                  v1.2 {shadow.flipped.v12.wins}W vs Leg {shadow.flipped.legacy.wins}W
                </div>
                <div className="text-[11px] text-[var(--ink-muted)]">
                  {fmtSigned(shadow.flipped.v12.netProfit)} vs {fmtSigned(shadow.flipped.legacy.netProfit)}
                </div>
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
          </section>

          {shadow.flipped.races.length > 0 && (
            <section
              data-testid="flipped-races-panel"
              className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
            >
              <h3 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
                Flipped Races ({shadow.flipped.races.length})
              </h3>
              <div className="mt-2 space-y-2">
                {shadow.flipped.races.slice(0, 10).map((r) => (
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
                        v1.2: {r.v12Runner}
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
            </section>
          )}
        </div>
      )}

      {/* 3. FACTOR HEALTH */}
      {subTab === 'factors' && (
        <section
          data-testid="factor-health-section"
          className="card-lift rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
              Factor Health ({factorHealth.factors.length})
            </h2>
            <span className="text-[10px] text-[var(--ink-muted)]">
              {factorHealth.source === 'full_field' ? 'Full Field' : 'Top Picks'}
            </span>
          </div>

          <div className="mt-2.5 space-y-2">
            {factorHealth.factors.length === 0 ? (
              <p className="py-6 text-center text-xs text-[var(--ink-muted)]">
                Tap Full Audit above to load runner-level factor telemetry.
              </p>
            ) : (
              factorHealth.factors.map((f) => (
                <div
                  key={f.key}
                  className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)]/55 p-2.5 text-xs tabular-nums"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-[var(--ink)]">{f.label}</span>
                    {f.isConstant ? (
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
                      Mean {f.meanScore !== null ? f.meanScore.toFixed(2) : '—'} ±{' '}
                      {f.stdDev !== null ? f.stdDev.toFixed(2) : '—'}
                    </span>
                    <span>
                      Hit Δ{' '}
                      {f.winRateDeltaPp !== null
                        ? `${f.winRateDeltaPp > 0 ? '+' : ''}${f.winRateDeltaPp.toFixed(1)}pp`
                        : '—'}
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      )}

      {/* 4. DATA HYGIENE */}
      {subTab === 'hygiene' && (
        <section
          data-testid="data-hygiene-section"
          className="card-lift space-y-2.5 rounded-lg border border-[var(--hairline)] bg-[var(--surface)] p-3.5"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="font-display text-xs font-bold uppercase tracking-wide text-[var(--ink)]">
              Data Hygiene
            </h2>
            <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">
              v1.2: {hygiene.versionCounts.v12}
              {hygiene.versionCounts.v10 > 0 ? ` · v1.0: ${hygiene.versionCounts.v10}` : ''}
            </span>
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
