import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { FormlineLogo } from './FormlineLogo';

interface HowRatingsWorkModalProps {
  open: boolean;
  onClose: () => void;
}

export function HowRatingsWorkModal({ open, onClose }: HowRatingsWorkModalProps) {
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const prevFocused = document.activeElement as HTMLElement | null;
    closeBtnRef.current?.focus();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      prevFocused?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#061116]/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="how-ratings-title"
      onClick={onClose}
    >
      <div
        className="flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-lg border border-[var(--hairline)] bg-[var(--surface)] shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between border-b border-[var(--hairline)] px-5 py-4">
          <div className="flex items-center gap-3">
            <FormlineLogo variant="onSurface" />
            <span className="h-4 w-px bg-[var(--hairline)]" />
            <h2 id="how-ratings-title" className="text-sm font-semibold text-[var(--ink)]">
              How Ratings Work
            </h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-md p-1 text-[var(--ink-muted)] hover:bg-[var(--surface-subtle)] hover:text-[var(--ink)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-sm leading-relaxed text-[var(--ink-muted)]">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--rated-text)]">
              Rated Prices vs. Market Odds
            </h3>
            <p className="mt-1">
              Every runner on a racecard gets a <strong className="text-[var(--ink)]">v2.0 Rated</strong> price built
              by combining live no-vig market probabilities with our 21 active racing factors via a convex log-pool
              (λ = 0.85) — covering sectional speed, recent trials, pace &amp; barrier geometry, track bias, jockey and
              trainer form, stewards notes, preview media, and deduction-adjusted market moves.
            </p>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface-band)] p-3">
              <div className="text-xs font-semibold text-[var(--ink)]">Top Picks (vs No-Vig &gt; 0%)</div>
              <p className="mt-1 text-xs text-[var(--ink-muted)]">
                In <strong className="text-[var(--ink)]">v2.0</strong>, the Win pick is the runner between{' '}
                <span className="tabular-nums font-medium text-[var(--ink)]">$1.50</span> and{' '}
                <span className="tabular-nums font-medium text-[var(--ink)]">$15.00</span> with the highest positive{' '}
                <strong className="text-[var(--ink)]">vs No-Vig</strong> lean (shown alongside True EV). When no runner qualifies, the race is
                marked <strong className="text-[var(--ink)]">No lean</strong> and skipped cleanly.
              </p>
            </div>
            <div className="rounded-md border border-[var(--tag-stewards-border)] bg-[var(--tag-stewards-bg)] p-3">
              <div className="text-xs font-semibold text-[var(--rated-text)]">vs. No-Vig (Model Lean)</div>
              <p className="mt-1 text-xs text-[var(--ink-muted)]">
                Because corporate bookmakers build roughly{' '}
                <span className="tabular-nums font-medium text-[var(--ink)]">20–24%</span> margin into live odds,{' '}
                <strong className="text-[var(--ink)]">+X% edge</strong> compares Formline’s calibrated win chance
                against the <strong className="text-[var(--ink)]">100% no-vig fair market</strong>.
              </p>
            </div>
          </div>

          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--rated-text)]">
              Main Tracks, Prominent Exotics &amp; CLV
            </h3>
            <p className="mt-1">
              Live Results default to <strong className="text-[var(--ink)]">v2.0 Live</strong> on{' '}
              <strong className="text-[var(--ink)]">Main Tracks</strong> (VIC, NSW, QLD, WA, SA) with flat{' '}
              <span className="tabular-nums font-medium text-[var(--ink)]">$10</span> win units locked before jump,
              plus prominent <strong className="text-[var(--ink)]">Trifecta</strong> and{' '}
              <strong className="text-[var(--ink)]">First 4</strong> flexi tickets shown directly on racecards and
              results. Alongside returns, Formline tracks{' '}
              <strong className="text-[var(--ink)]">CLV vs. Closing SP &amp; BSP</strong> and full-field{' '}
              <strong className="text-[var(--ink)]">Calibration</strong> (Log-Loss, Brier &amp; ECE) against the frozen
              Legacy v1.0 baseline.
            </p>
          </div>
        </div>

        <div className="flex shrink-0 justify-end border-t border-[var(--hairline)] px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md bg-[var(--brand-petrol-btn)] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[var(--brand-petrol-hover)]"
          >
            Got it
          </button>
        </div>
      </div>
    </div>
  );
}
