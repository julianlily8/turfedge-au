import { useId } from 'react';
import {
  ResponsiveContainer,
  ComposedChart,
  Area,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  ReferenceLine,
} from 'recharts';
import {
  EXOTIC_SERIES_LABELS,
  computeEquityXAxisTicks,
  computeNiceDollarAxis,
  type EquityPoint,
  type ExoticMultiPoint,
  type ExoticSeriesKey,
} from '../lib/resultsAnalytics';

export const EXOTIC_SERIES_COLORS: Record<ExoticSeriesKey, { light: string; dark: string }> = {
  trifecta: { light: '#E05A2B', dark: '#FB923C' },
  first4: { light: '#4F46E5', dark: '#818CF8' },
  exacta: { light: '#0D9488', dark: '#2DD4BF' },
  quinella: { light: '#0284C7', dark: '#38BDF8' },
  quaddie: { light: '#D97706', dark: '#FBBF24' },
  early_quaddie: { light: '#059669', dark: '#34D399' },
  running_double: { light: '#DB2777', dark: '#F472B6' },
};

const EXOTIC_DATA_KEY: Record<ExoticSeriesKey, keyof ExoticMultiPoint> = {
  trifecta: 'trifectaCum',
  first4: 'first4Cum',
  exacta: 'exactaCum',
  quinella: 'quinellaCum',
  quaddie: 'quaddieCum',
  early_quaddie: 'early_quaddieCum',
  running_double: 'running_doubleCum',
};

const EXOTIC_LEGACY_KEY: Record<ExoticSeriesKey, keyof ExoticMultiPoint> = {
  trifecta: 'trifectaLegacyCum',
  first4: 'first4LegacyCum',
  exacta: 'exactaLegacyCum',
  quinella: 'quinellaLegacyCum',
  quaddie: 'quaddieLegacyCum',
  early_quaddie: 'early_quaddieLegacyCum',
  running_double: 'running_doubleLegacyCum',
};

interface Props {
  points: EquityPoint[];
  netProfit: number;
  showLegacy: boolean;
  hasLegacySeries: boolean;
  isDark: boolean;
  height?: number;
  compact?: boolean;
}

function fmtSigned(val: number): string {
  const abs = Math.abs(val).toFixed(2);
  if (val > 0) return `+$${abs}`;
  if (val < 0) return `-$${abs}`;
  return '$0.00';
}

function fmtAxisDollar(val: number): string {
  if (val === 0) return '$0';
  const sign = val > 0 ? '+' : '-';
  const abs = Math.abs(val);
  return abs >= 1000 ? `${sign}$${(abs / 1000).toFixed(1)}k` : `${sign}$${Math.round(abs)}`;
}

interface TooltipPayloadItem {
  payload?: EquityPoint;
}

function EquityTooltip({
  active,
  payload,
  showLegacy,
}: {
  active?: boolean;
  payload?: TooltipPayloadItem[];
  showLegacy: boolean;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;

  return (
    <div className="min-w-[190px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs shadow-lg">
      <div className="flex items-center justify-between gap-3">
        <span className="font-semibold text-[var(--ink)]">{pt.raceLabel}</span>
        <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">{pt.date}</span>
      </div>
      <div className="mt-0.5 truncate text-[11px] text-[var(--ink-muted)]">
        {pt.pickLabel}
        {pt.odds > 0 ? ` · $${pt.odds.toFixed(2)}` : ''}
      </div>
      <div className="mt-1.5 space-y-1 border-t border-[var(--hairline)] pt-1.5 tabular-nums">
        <div className="flex items-center justify-between gap-3">
          <span className="text-[11px] text-[var(--ink-muted)]">Race P/L</span>
          <span
            className={`font-semibold ${
              pt.raceProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
            }`}
          >
            {fmtSigned(pt.raceProfit)}
          </span>
        </div>
        <div className="flex items-center justify-between gap-3">
          <span className="text-[11px] text-[var(--ink-muted)]">Cumulative</span>
          <span
            className={`font-bold ${
              pt.cumProfit >= 0 ? 'text-[var(--pos)]' : 'text-[var(--neg)]'
            }`}
          >
            {fmtSigned(pt.cumProfit)}
          </span>
        </div>
        {showLegacy && pt.legacyCumProfit !== null && (
          <div className="flex items-center justify-between gap-3">
            <span className="text-[11px] text-[var(--ink-muted)]">Legacy</span>
            <span className="font-semibold text-[var(--ink-muted)]">
              {fmtSigned(pt.legacyCumProfit)}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

export function ResultsEquityChart({
  points,
  netProfit,
  showLegacy,
  hasLegacySeries,
  isDark,
  height = 228,
  compact = false,
}: Props) {
  const rawId = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const gradId = `eq-fill-${rawId}`;

  if (points.length === 0) {
    return (
      <div
        style={{ height }}
        className="flex flex-col items-center justify-center rounded-md border border-dashed border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 text-center"
      >
        <p className="text-xs font-semibold text-[var(--ink)]">No staked bets in this range</p>
        <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
          Try selecting a wider timeframe or clearing active filters.
        </p>
      </div>
    );
  }

  const isPositive = netProfit >= 0;
  const strokeColor = isPositive
    ? isDark
      ? '#4ADE80'
      : '#15803D'
    : isDark
    ? '#F87171'
    : '#B91C1C';
  const legacyStroke = isDark ? '#94A3B8' : '#64748B';
  const gridStroke = isDark ? 'rgba(148, 163, 184, 0.14)' : 'rgba(13, 59, 76, 0.10)';
  const zeroStroke = isDark ? 'rgba(148, 163, 184, 0.42)' : 'rgba(13, 59, 76, 0.35)';
  const tickColor = isDark ? '#9BB2BD' : '#465963';

  const values: number[] = [0];
  for (const p of points) {
    values.push(p.cumProfit);
    if (showLegacy && hasLegacySeries && p.legacyCumProfit !== null) {
      values.push(p.legacyCumProfit);
    }
  }
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const yAxis = computeNiceDollarAxis(minVal, maxVal);

  const maxXTicks = compact ? 4 : 6;
  const xTicks = computeEquityXAxisTicks(points, maxXTicks);
  const labelByIndex = new Map<number, string>();
  for (const p of points) {
    labelByIndex.set(p.index, p.shortLabel);
  }
  const xDomainMax = Math.max(1, points[points.length - 1]?.index ?? 1);
  const xDomain: [number, number] = points.length === 1 ? [0.5, 1.5] : [1, xDomainMax];

  return (
    <div className="w-full min-w-0" style={{ height }} data-testid="results-equity-chart">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart
          data={points}
          margin={{
            top: 8,
            right: compact ? 22 : 24,
            left: compact ? 2 : 4,
            bottom: 2,
          }}
        >
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={strokeColor} stopOpacity={isDark ? 0.28 : 0.2} />
              <stop offset="100%" stopColor={strokeColor} stopOpacity={0.01} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={gridStroke} />
          <XAxis
            dataKey="index"
            type="number"
            domain={xDomain}
            ticks={xTicks}
            tickFormatter={(val: number) => labelByIndex.get(val) ?? ''}
            tick={{ fontSize: 10, fill: tickColor }}
            axisLine={false}
            tickLine={false}
            interval="preserveStartEnd"
            padding={{ left: 6, right: 12 }}
          />
          <YAxis
            domain={yAxis.domain}
            ticks={yAxis.ticks}
            tickFormatter={fmtAxisDollar}
            tick={{ fontSize: 10, fill: tickColor }}
            axisLine={false}
            tickLine={false}
            width={compact ? 48 : 54}
          />
          <ReferenceLine y={0} stroke={zeroStroke} strokeDasharray="4 4" strokeWidth={1.2} />
          <Tooltip
            content={<EquityTooltip showLegacy={showLegacy && hasLegacySeries} />}
            cursor={{
              stroke: isDark ? 'rgba(240, 110, 62, 0.55)' : 'rgba(13, 59, 76, 0.35)',
              strokeWidth: 1,
              strokeDasharray: '3 3',
            }}
          />
          {showLegacy && hasLegacySeries && (
            <Line
              type="monotone"
              dataKey="legacyCumProfit"
              name="Legacy"
              stroke={legacyStroke}
              strokeWidth={1.75}
              strokeDasharray="4 4"
              dot={false}
              activeDot={{ r: 3.5, fill: legacyStroke }}
              isAnimationActive={false}
              connectNulls
            />
          )}
          <Area
            type="monotone"
            dataKey="cumProfit"
            name="Cumulative P/L"
            stroke={strokeColor}
            strokeWidth={2.25}
            fill={`url(#${gradId})`}
            dot={points.length <= 2 ? { r: 4, fill: strokeColor, strokeWidth: 0 } : false}
            activeDot={{ r: 4.5, fill: strokeColor, stroke: isDark ? '#0C1B22' : '#FFFFFF', strokeWidth: 2 }}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

interface ExoticsTooltipProps {
  active?: boolean;
  payload?: { payload?: ExoticMultiPoint }[];
  activeKeys: ExoticSeriesKey[];
  showLegacy: boolean;
  isDark: boolean;
}

function ExoticsMultiTooltip({
  active,
  payload,
  activeKeys,
  showLegacy,
  isDark,
}: ExoticsTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;

  return (
    <div className="min-w-[200px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs shadow-lg">
      <div className="flex items-center justify-between gap-3">
        <span className="font-semibold text-[var(--ink)]">{pt.raceLabel}</span>
        <span className="text-[11px] tabular-nums text-[var(--ink-muted)]">{pt.date}</span>
      </div>
      {pt.eventSummary && (
        <div className="mt-0.5 text-[10.5px] text-[var(--ink-muted)]">{pt.eventSummary}</div>
      )}
      <div className="mt-1.5 space-y-1 border-t border-[var(--hairline)] pt-1.5 tabular-nums">
        {activeKeys.map((k) => {
          const v = pt[EXOTIC_DATA_KEY[k]] as number | null;
          const leg = pt[EXOTIC_LEGACY_KEY[k]] as number | null;
          if (v === null) return null;
          const color = isDark ? EXOTIC_SERIES_COLORS[k].dark : EXOTIC_SERIES_COLORS[k].light;
          return (
            <div key={k} className="flex items-center justify-between gap-3">
              <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--ink-muted)]">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color }} />
                {EXOTIC_SERIES_LABELS[k]}
              </span>
              <span className="font-semibold text-[var(--ink)]">
                {fmtSigned(v)}
                {showLegacy && leg !== null && (
                  <span className="ml-1 font-normal text-[var(--ink-muted)]">
                    (Leg {fmtSigned(leg)})
                  </span>
                )}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface ExoticsChartProps {
  points: ExoticMultiPoint[];
  activeKeys: ExoticSeriesKey[];
  showLegacy: boolean;
  isDark: boolean;
  height?: number;
  compact?: boolean;
}

/**
 * Multi-series Recharts equity chart strictly for individual Tracked Exotics curves
 * (`Trifecta`, `First 4`, `Exacta`, `Quinella`, `Quaddie`, `Early Quaddie`, `Running Double`)
 * with parallel dashed `shadow_v1_0` overlays. Stays strictly inside the lazy `vendor-charts` chunk.
 */
export function ExoticsEquityChart({
  points,
  activeKeys,
  showLegacy,
  isDark,
  height = 228,
  compact = false,
}: ExoticsChartProps) {
  if (points.length === 0 || activeKeys.length === 0) {
    return (
      <div
        style={{ height }}
        className="flex flex-col items-center justify-center rounded-md border border-dashed border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 text-center"
      >
        <p className="text-xs font-semibold text-[var(--ink)]">No exotic tickets in this range</p>
        <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
          Toggle an exotic card below or pick a wider timeframe.
        </p>
      </div>
    );
  }

  const gridStroke = isDark ? 'rgba(148, 163, 184, 0.14)' : 'rgba(13, 59, 76, 0.10)';
  const zeroStroke = isDark ? 'rgba(148, 163, 184, 0.42)' : 'rgba(13, 59, 76, 0.35)';
  const tickColor = isDark ? '#9BB2BD' : '#465963';

  const values: number[] = [0];
  for (const p of points) {
    for (const k of activeKeys) {
      const v = p[EXOTIC_DATA_KEY[k]] as number | null;
      if (v !== null) values.push(v);
      if (showLegacy) {
        const leg = p[EXOTIC_LEGACY_KEY[k]] as number | null;
        if (leg !== null) values.push(leg);
      }
    }
  }
  const yAxis = computeNiceDollarAxis(Math.min(...values), Math.max(...values));

  const maxXTicks = compact ? 4 : 6;
  const xTicks = computeEquityXAxisTicks(
    points.map((p) => ({
      index: p.index,
      settlementId: String(p.index),
      date: p.date,
      shortLabel: p.shortLabel,
      raceLabel: p.raceLabel,
      pickLabel: p.eventSummary,
      odds: 0,
      outcome: 'W',
      raceProfit: 0,
      cumProfit: p.bundledCum,
      legacyRaceProfit: null,
      legacyCumProfit: p.bundledLegacyCum,
    })),
    maxXTicks
  );
  const labelByIndex = new Map<number, string>();
  for (const p of points) {
    labelByIndex.set(p.index, p.shortLabel);
  }
  const xDomainMax = Math.max(1, points[points.length - 1]?.index ?? 1);
  const xDomain: [number, number] = points.length === 1 ? [0.5, 1.5] : [1, xDomainMax];

  return (
    <div className="w-full min-w-0" style={{ height }} data-testid="exotics-multi-equity-chart">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart
          data={points}
          margin={{
            top: 8,
            right: compact ? 22 : 24,
            left: compact ? 2 : 4,
            bottom: 2,
          }}
        >
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={gridStroke} />
          <XAxis
            dataKey="index"
            type="number"
            domain={xDomain}
            ticks={xTicks}
            tickFormatter={(val: number) => labelByIndex.get(val) ?? ''}
            tick={{ fontSize: 10, fill: tickColor }}
            axisLine={false}
            tickLine={false}
            interval="preserveStartEnd"
            padding={{ left: 6, right: 12 }}
          />
          <YAxis
            domain={yAxis.domain}
            ticks={yAxis.ticks}
            tickFormatter={fmtAxisDollar}
            tick={{ fontSize: 10, fill: tickColor }}
            axisLine={false}
            tickLine={false}
            width={compact ? 48 : 54}
          />
          <ReferenceLine y={0} stroke={zeroStroke} strokeDasharray="4 4" strokeWidth={1.2} />
          <Tooltip
            content={
              <ExoticsMultiTooltip
                activeKeys={activeKeys}
                showLegacy={showLegacy}
                isDark={isDark}
              />
            }
            cursor={{
              stroke: isDark ? 'rgba(240, 110, 62, 0.55)' : 'rgba(13, 59, 76, 0.35)',
              strokeWidth: 1,
              strokeDasharray: '3 3',
            }}
          />
          {showLegacy &&
            activeKeys.map((k) => {
              const hasAnyLeg = points.some((p) => p[EXOTIC_LEGACY_KEY[k]] !== null);
              if (!hasAnyLeg) return null;
              const stroke = isDark ? EXOTIC_SERIES_COLORS[k].dark : EXOTIC_SERIES_COLORS[k].light;
              return (
                <Line
                  key={`${k}-legacy`}
                  type="monotone"
                  dataKey={EXOTIC_LEGACY_KEY[k]}
                  name={`${EXOTIC_SERIES_LABELS[k]} (Legacy)`}
                  stroke={stroke}
                  strokeOpacity={0.55}
                  strokeWidth={1.5}
                  strokeDasharray="4 4"
                  dot={false}
                  isAnimationActive={false}
                  connectNulls
                />
              );
            })}
          {activeKeys.map((k) => {
            const stroke = isDark ? EXOTIC_SERIES_COLORS[k].dark : EXOTIC_SERIES_COLORS[k].light;
            return (
              <Line
                key={k}
                type="monotone"
                dataKey={EXOTIC_DATA_KEY[k]}
                name={EXOTIC_SERIES_LABELS[k]}
                stroke={stroke}
                strokeWidth={2.15}
                dot={points.length <= 2 ? { r: 3.5, fill: stroke, strokeWidth: 0 } : false}
                activeDot={{
                  r: 4,
                  fill: stroke,
                  stroke: isDark ? '#0C1B22' : '#FFFFFF',
                  strokeWidth: 1.5,
                }}
                isAnimationActive={false}
                connectNulls
              />
            );
          })}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
