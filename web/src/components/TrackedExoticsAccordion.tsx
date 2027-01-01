import { useEffect, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { normalizeApostropheCasing } from '../lib/plainLabels';
import type { MeetingDoc, RaceDoc } from '../lib/types';

interface TrackedExoticsAccordionProps {
  race: RaceDoc;
  meeting: MeetingDoc;
  compact?: boolean;
  defaultOpen?: boolean;
}

export function TrackedExoticsAccordion({
  race,
  meeting,
  compact = false,
  defaultOpen = false,
}: TrackedExoticsAccordionProps) {
  const [open, setOpen] = useState(defaultOpen);

  useEffect(() => {
    setOpen(defaultOpen);
  }, [race.race_id, defaultOpen]);

  const isV12Race = Boolean(
    race.model_version === 'v1.2' || (race.date && race.date >= '2026-12-22')
  );

  const hasLegacySrms = !isV12Race && (race.srm_combos || []).length > 0;
  const hasAny = Boolean(
    race.exotics?.exacta ||
      race.exotics?.trifecta ||
      race.exotics?.first4 ||
      meeting.quaddie_ticket ||
      hasLegacySrms
  );

  if (!hasAny) return null;

  const padX = compact ? 'px-3' : 'px-4';

  return (
    <div
      data-testid="tracked-exotics-accordion"
      className="card-lift overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)]"
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={`flex min-h-[40px] w-full items-center justify-between gap-2 bg-[var(--surface-band)] ${padX} py-2.5 text-left text-xs font-semibold text-[var(--ink-muted)] transition hover:text-[var(--ink)]`}
      >
        <span>Tracked Exotics</span>
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium">
          {open ? 'Hide' : 'Show'}
          {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </span>
      </button>

      {open && (
        <div
          className={`divide-y divide-[var(--hairline)] border-t border-[var(--hairline)] bg-[var(--surface)] ${padX}`}
        >
          {(['exacta', 'trifecta', 'first4'] as const).map((k) => {
            const ex = race.exotics?.[k];
            if (!ex) return null;
            return (
              <div
                key={k}
                className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2.5 text-xs"
              >
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="w-16 shrink-0 font-semibold text-[var(--ink)]">{ex.type}</span>
                  {ex.skipped ? (
                    <span className="rounded border border-[var(--hairline)] bg-[var(--market-pill)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ink-muted)]">
                      Skipped
                    </span>
                  ) : (
                    <span className="break-all font-mono font-semibold text-[var(--rated-text)]">
                      {ex.display}
                    </span>
                  )}
                </div>
                <span className="min-w-0 break-words text-[11px] text-[var(--ink-muted)] tabular-nums">
                  {ex.skipped
                    ? ex.skip_reason || 'Below minimum threshold'
                    : `${ex.combinations} combos · ${ex.flexi_pct.toFixed(0)}% flexi`}
                </span>
              </div>
            );
          })}

          {meeting.quaddie_ticket && (
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2.5 text-xs">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="w-16 shrink-0 font-semibold text-[var(--ink)]">Quaddie</span>
                <span className="break-all font-mono font-semibold text-[var(--rated-text)]">
                  {meeting.quaddie_ticket.display}
                </span>
              </div>
              <span className="min-w-0 break-words text-[11px] text-[var(--ink-muted)] tabular-nums">
                R{meeting.quaddie_ticket.quaddie_races.join('–R')} ·{' '}
                {meeting.quaddie_ticket.combinations} combos ·{' '}
                {meeting.quaddie_ticket.flexi_pct.toFixed(0)}% flexi
              </span>
            </div>
          )}

          {hasLegacySrms && (
            <div className="py-2.5 text-xs text-[var(--ink-muted)]">
              <div className="mb-1.5 font-semibold text-[var(--ink)]">Legacy Same Race Multis</div>
              <div className="space-y-1.5">
                {(race.srm_combos || []).map((srm) => (
                  <div
                    key={srm.leg_count}
                    className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5"
                  >
                    <span className="min-w-0 break-words">
                      {srm.label}:{' '}
                      {srm.legs
                        .map((l) => `#${l.runner_number} ${normalizeApostropheCasing(l.name)}`)
                        .join(', ')}
                    </span>
                    <span className="shrink-0 tabular-nums font-semibold text-[var(--ink)]">
                      {srm.skipped ? 'Skipped' : `$${srm.estimated_odds.toFixed(2)}`}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
