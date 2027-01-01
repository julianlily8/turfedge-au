import { useEffect, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { BET_TYPE_LABELS, getVisibleExotics, getVisibleMeetingMultis } from '../lib/betVisibility';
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

  const visibleExotics = getVisibleExotics();
  const visibleMultis = getVisibleMeetingMultis();
  const hasVisibleRaceExotic = visibleExotics.some((k) => Boolean(race.exotics?.[k]));
  const hasVisibleQuaddie = visibleMultis.includes('quaddie') && Boolean(meeting.quaddie_ticket);
  const hasVisibleEarlyQuaddie =
    visibleMultis.includes('early_quaddie') && Boolean(meeting.early_quaddie_ticket);

  if (!hasVisibleRaceExotic && !hasVisibleQuaddie && !hasVisibleEarlyQuaddie) return null;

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
          {visibleExotics.map((k) => {
            const ex = race.exotics?.[k];
            if (!ex) return null;
            return (
              <div
                key={k}
                className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2.5 text-xs"
              >
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="w-16 shrink-0 font-semibold text-[var(--ink)]">
                    {BET_TYPE_LABELS[k] || ex.type}
                  </span>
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

          {hasVisibleQuaddie && meeting.quaddie_ticket && (
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2.5 text-xs">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="w-16 shrink-0 font-semibold text-[var(--ink)]">Quaddie</span>
                <span className="break-all font-mono font-semibold text-[var(--rated-text)]">
                  {meeting.quaddie_ticket.display}
                </span>
              </div>
              <span className="min-w-0 break-words text-[11px] text-[var(--ink-muted)] tabular-nums">
                {(meeting.quaddie_ticket.quaddie_races?.length ?? 0) > 0
                  ? `R${meeting.quaddie_ticket.quaddie_races!.join('–R')} · `
                  : ''}
                {meeting.quaddie_ticket.combinations} combos ·{' '}
                {meeting.quaddie_ticket.flexi_pct.toFixed(0)}% flexi
              </span>
            </div>
          )}

          {hasVisibleEarlyQuaddie && meeting.early_quaddie_ticket && (
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2.5 text-xs">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="w-20 shrink-0 font-semibold text-[var(--ink)]">Early Quaddie</span>
                <span className="break-all font-mono font-semibold text-[var(--rated-text)]">
                  {meeting.early_quaddie_ticket.display}
                </span>
              </div>
              <span className="min-w-0 break-words text-[11px] text-[var(--ink-muted)] tabular-nums">
                {(meeting.early_quaddie_ticket.quaddie_races?.length ?? 0) > 0
                  ? `R${meeting.early_quaddie_ticket.quaddie_races!.join('–R')} · `
                  : ''}
                {meeting.early_quaddie_ticket.combinations} combos ·{' '}
                {meeting.early_quaddie_ticket.flexi_pct.toFixed(0)}% flexi
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
