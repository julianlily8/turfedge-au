import { HISTORY_SCOPE_OPTIONS, type HistoryScope } from '../lib/historyScope';

const PLAIN_SCOPE_LABELS: Record<HistoryScope, { label: string; shortLabel: string }> = {
  v2_0_live: { label: 'Current', shortLabel: 'Current' },
  v1_2_archived: { label: 'Earlier Archive', shortLabel: 'Earlier' },
  v1_0_legacy: { label: 'Previous Model', shortLabel: 'Previous' },
  all: { label: 'All History', shortLabel: 'All History' },
} as unknown as Record<HistoryScope, { label: string; shortLabel: string }>;

function getScopeOptionLabel(
  key: HistoryScope,
  variant: 'plain' | 'technical',
  compact: boolean,
  fallbackLabel: string,
  fallbackShort: string
): string {
  if (variant === 'technical') return compact ? fallbackShort : fallbackLabel;
  if (key === 'v2.0_live') return 'Current';
  if (key === 'v1.2_archived') return compact ? 'Earlier' : 'Earlier Archive';
  if (key === 'v1.0_legacy') return compact ? 'Previous' : 'Previous Model';
  return 'All History';
}

interface Props {
  value: HistoryScope;
  onChange: (next: HistoryScope) => void;
  showLabel?: boolean;
  compact?: boolean;
  /** 'plain' (default on Today/Racecards/Results) uses plain-English labels; 'technical' (Model tab) shows v2.0 Live / Legacy (v1.0). */
  variant?: 'plain' | 'technical';
  className?: string;
}

export function HistoryScopeSelect({
  value,
  onChange,
  showLabel = false,
  compact = false,
  variant = 'plain',
  className = '',
}: Props) {
  void PLAIN_SCOPE_LABELS;
  const selectEl = (
    <select
      aria-label="History scope"
      data-testid="history-scope-select"
      value={value}
      onChange={(e) => onChange(e.target.value as HistoryScope)}
      className={`rounded-md border border-[var(--hairline)] bg-[var(--surface)] font-semibold text-[var(--ink)] focus:border-[#0D3B4C] focus:outline-none ${
        compact
          ? 'min-h-[38px] max-w-[168px] truncate px-2 py-1 text-[11.5px] sm:min-h-[32px] sm:max-w-none sm:text-xs'
          : 'min-h-[40px] px-2.5 py-1 text-xs xl:min-h-[32px]'
      } ${className}`}
    >
      {HISTORY_SCOPE_OPTIONS.map((opt) => (
        <option key={opt.key} value={opt.key}>
          {getScopeOptionLabel(opt.key, variant, compact, opt.label, opt.shortLabel)}
        </option>
      ))}
    </select>
  );

  if (!showLabel) return selectEl;

  return (
    <label className="inline-flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
      <span className="font-medium">History</span>
      {selectEl}
    </label>
  );
}
