import { useEffect } from 'react';
import { X } from 'lucide-react';
import { FormlineLogo } from './FormlineLogo';

interface HowRatingsWorkModalProps {
  open: boolean;
  onClose: () => void;
}

export function HowRatingsWorkModal({ open, onClose }: HowRatingsWorkModalProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#112027]/45 p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="how-ratings-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-lg border border-[#DDE4E9] bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[#DDE4E9] px-5 py-4">
          <div className="flex items-center gap-3">
            <FormlineLogo variant="onLight" />
            <span className="h-4 w-px bg-[#DDE4E9]" />
            <h2 id="how-ratings-title" className="text-sm font-semibold text-[#112027]">
              How Ratings Work
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-md p-1 text-[#52646D] hover:bg-[#F2F5F7] hover:text-[#112027]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 px-5 py-4 text-sm leading-relaxed text-[#52646D]">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#0D3B4C]">
              Rated Prices vs. Market Odds
            </h3>
            <p className="mt-1">
              Every runner on a racecard gets a <strong className="text-[#112027]">Rated</strong> price built from
              live betting markets adjusted for sectional speed, recent barrier trials, track and barrier draw
              suitability, jockey and trainer form, stewards reports, pre-race media, and genuine market moves.
            </p>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="rounded-md border border-[#DDE4E9] bg-[#F2F5F7]/60 p-3">
              <div className="text-xs font-semibold text-[#112027]">Top Picks</div>
              <p className="mt-1 text-xs text-[#52646D]">
                The top-rated runner in each race between <span className="tabular-nums font-medium text-[#112027]">$1.50</span> and{' '}
                <span className="tabular-nums font-medium text-[#112027]">$15.00</span>. Longshots above{' '}
                <span className="tabular-nums font-medium text-[#112027]">$15.00</span> are labelled{' '}
                <strong className="text-[#112027]">Over $15 · Watch</strong> and excluded from unit staking.
              </p>
            </div>
            <div className="rounded-md border border-[#E05A2B]/35 bg-[#FFF2EC] p-3">
              <div className="text-xs font-semibold text-[#C2461B]">Value Plays</div>
              <p className="mt-1 text-xs text-[#52646D]">
                Highlighted whenever the live <strong className="text-[#112027]">Market</strong> price is longer than
                Formline’s <strong className="text-[#C2461B]">Rated</strong> price — indicating positive value against
                the market.
              </p>
            </div>
          </div>

          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#0D3B4C]">
              Main Tracks &amp; Results Ledger
            </h3>
            <p className="mt-1">
              Live Results default to <strong className="text-[#112027]">Main Tracks</strong> (VIC, NSW, QLD, WA, SA)
              using flat <span className="tabular-nums font-medium text-[#112027]">$10</span> win units locked before
              jump. Exacta, Trifecta, First 4, and Quaddie outcomes are stored quietly under{' '}
              <strong className="text-[#112027]">Tracked Exotics</strong> when toggled on.
            </p>
          </div>
        </div>

        <div className="flex justify-end border-t border-[#DDE4E9] px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md bg-[#0D3B4C] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#0A2E3B]"
          >
            Got it
          </button>
        </div>
      </div>
    </div>
  );
}
