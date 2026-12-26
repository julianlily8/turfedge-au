import {
  ResponsiveContainer,
  ComposedChart,
  Line,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts';
import type { CalibrationBin } from '../lib/modelDiagnostics';

interface Props {
  bins: CalibrationBin[];
  isDark: boolean;
  height?: number;
  compact?: boolean;
}

interface CalPoint {
  label: string;
  predictedPct: number;
  perfectPct: number;
  actualWinPct: number | null;
  count: number;
  wins: number;
  isLowSample: boolean;
}

function CalTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: { payload?: CalPoint }[];
}) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0]?.payload;
  if (!pt) return null;

  return (
    <div className="min-w-[175px] rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2 text-xs shadow-lg tabular-nums">
      <div className="flex items-center justify-between gap-2">
        <span className="font-bold text-[var(--ink)]">{pt.label} Bucket</span>
        <span className="text-[11px] text-[var(--ink-muted)]">n = {pt.count}</span>
      </div>
      {pt.count === 0 ? (
        <div className="mt-1 text-[11px] text-[var(--ink-muted)]">No samples in this bin</div>
      ) : (
        <div className="mt-1.5 space-y-1 border-t border-[var(--hairline)] pt-1.5">
          <div className="flex justify-between gap-3">
            <span className="text-[var(--ink-muted)]">Predicted Win</span>
            <span className="font-semibold text-[var(--ink)]">{pt.predictedPct.toFixed(1)}%</span>
          </div>
          <div className="flex justify-between gap-3">
            <span className="text-[var(--ink-muted)]">Actual Win</span>
            <span className="font-bold text-[var(--rated-text)]">
              {pt.actualWinPct !== null ? `${pt.actualWinPct.toFixed(1)}%` : '—'} ({pt.wins}/{pt.count})
            </span>
          </div>
          {pt.isLowSample && (
            <div className="text-[10px] font-medium text-[var(--brand-coral-text)]">
              Low sample (&lt;10) — high variance
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function CalibrationChart({ bins, isDark, height = 220, compact = false }: Props) {
  const hasData = bins.some((b) => b.count > 0);
  if (!hasData) {
    return (
      <div
        style={{ height }}
        className="flex flex-col items-center justify-center rounded-md border border-dashed border-[var(--hairline)] bg-[var(--surface-band)]/60 px-4 text-center"
      >
        <p className="text-xs font-semibold text-[var(--ink)]">No calibration samples available</p>
        <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
          Settled races with rated prices are required to plot calibration.
        </p>
      </div>
    );
  }

  const maxCount = Math.max(1, ...bins.map((b) => b.count));
  const data: CalPoint[] = bins.map((b) => ({
    label: b.label,
    predictedPct: b.meanPredictedPct ?? b.midPct,
    perfectPct: b.meanPredictedPct ?? b.midPct,
    actualWinPct: b.actualWinPct,
    count: b.count,
    wins: b.wins,
    isLowSample: b.isLowSample,
  }));

  const maxProbVal = Math.max(
    50,
    ...data.map((d) => Math.max(d.predictedPct, d.actualWinPct ?? 0))
  );
  const probCeiling = maxProbVal > 80 ? 100 : maxProbVal > 60 ? 80 : 60;
  const probTicks =
    probCeiling === 100
      ? [0, 25, 50, 75, 100]
      : probCeiling === 80
      ? [0, 20, 40, 60, 80]
      : [0, 15, 30, 45, 60];

  const gridStroke = isDark ? 'rgba(148, 163, 184, 0.14)' : 'rgba(13, 59, 76, 0.10)';
  const tickColor = isDark ? '#9BB2BD' : '#465963';
  const perfectStroke = isDark ? '#94A3B8' : '#64748B';
  const actualStroke = isDark ? '#F06E3E' : '#0D3B4C';
  const barFill = isDark ? 'rgba(148, 163, 184, 0.22)' : 'rgba(13, 59, 76, 0.12)';

  return (
    <div className="w-full min-w-0" style={{ height }} data-testid="calibration-chart">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart
          data={data}
          margin={{
            top: 10,
            right: compact ? 16 : 22,
            left: compact ? 0 : 4,
            bottom: 2,
          }}
        >
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={gridStroke} />
          <XAxis
            dataKey="label"
            tick={{ fontSize: 10, fill: tickColor }}
            axisLine={false}
            tickLine={false}
          />
          <YAxis
            yAxisId="prob"
            domain={[0, probCeiling]}
            ticks={probTicks}
            tickFormatter={(v: number) => `${v}%`}
            tick={{ fontSize: 10, fill: tickColor }}
            axisLine={false}
            tickLine={false}
            width={compact ? 38 : 44}
          />
          <YAxis
            yAxisId="cnt"
            orientation="right"
            domain={[0, Math.max(10, Math.ceil(maxCount * 2.5))]}
            hide
          />
          <Tooltip content={<CalTooltip />} />
          <Bar
            yAxisId="cnt"
            dataKey="count"
            barSize={compact ? 22 : 30}
            fill={barFill}
            radius={[3, 3, 0, 0]}
            isAnimationActive={false}
          />
          <Line
            yAxisId="prob"
            type="linear"
            dataKey="perfectPct"
            name="Perfect Calibration (y=x)"
            stroke={perfectStroke}
            strokeWidth={1.5}
            strokeDasharray="4 4"
            dot={false}
            isAnimationActive={false}
          />
          <Line
            yAxisId="prob"
            type="monotone"
            dataKey="actualWinPct"
            name="Actual Win %"
            stroke={actualStroke}
            strokeWidth={2.5}
            connectNulls
            isAnimationActive={false}
            dot={(props: { cx?: number; cy?: number; payload?: CalPoint }) => {
              const { cx, cy, payload } = props;
              if (cx === undefined || cy === undefined || !payload || payload.actualWinPct === null) {
                return <g key={`empty-${cx}`} />;
              }
              return (
                <circle
                  key={`dot-${payload.label}`}
                  cx={cx}
                  cy={cy}
                  r={payload.isLowSample ? 4 : 5.5}
                  fill={payload.isLowSample ? (isDark ? '#0C1B22' : '#FFFFFF') : actualStroke}
                  stroke={actualStroke}
                  strokeWidth={2}
                  opacity={payload.isLowSample ? 0.7 : 1}
                />
              );
            }}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
