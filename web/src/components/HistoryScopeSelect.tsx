import { HISTORY_SCOPE_OPTIONS, type HistoryScope } from '../lib/historyScope';

interface Props {
  value: HistoryScope;
  onChange: (next: HistoryScope) => void;
  showLabel?: boolean;
  compact?: boolean;
  className?: string;
}

export function HistoryScopeSelect({
  value,
  onChange,
  showLabel = false,
  compact = false,
  className = '',
}: Props) {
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
          {compact ? opt.shortLabel : opt.label}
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
