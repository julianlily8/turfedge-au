import type { RaceDoc, ScoredRunner } from '../lib/types';
import {
  buildBioSummary,
  cleanSpeedmapData,
  computeCareerSummary,
  formatFormStatValue,
  formatStatBucket,
  getActiveConditionStatKey,
  inferPrepRunNumber,
} from '../lib/formCardHelpers';
import { formatRunnerFlucStrip, normalizeApostropheCasing, normalizePersonName } from '../lib/plainLabels';
import { resolveRunnerComment, getDisplayCompositeScore } from '../lib/topFour';
import { groupStartsByPrep, mapLegacyTrialsToRecentStarts } from '../lib/recentStarts';
import { RecentStartsList } from './RecentStartsList';

interface FullFormCardProps {
  runner: ScoredRunner;
  race: RaceDoc;
  trackCondition?: string;
  onOpenBreakdown: (runner: ScoredRunner) => void;
  compact?: boolean;
}

/**
 * Strips stray literal square brackets and list-item quotes from gear strings
 * (e.g. `"[Tongue Tie]"` -> `"Tongue Tie"`, `"['Blinkers', 'Tongue Tie']"` -> `"Blinkers, Tongue Tie"`).
 */
export function sanitizeGearLabel(raw?: string | null): string {
  if (!raw) return '';
  return raw
    .replace(/[[\]]/g, '')
    .split(',')
    .map((part) => part.trim().replace(/^['"]+|['"]+$/g, '').trim())
    .filter(Boolean)
    .join(', ');
}

export function FullFormCard({
  runner,
  race,
  trackCondition,
  onOpenBreakdown,
  compact = false,
}: FullFormCardProps) {
  const bioSummary = buildBioSummary(runner);
  const career = computeCareerSummary(runner);
  const compositeInt = getDisplayCompositeScore(runner);
  const sm = cleanSpeedmapData(runner.speedmap_label, runner.settling_lengths);
  const flucStrip = formatRunnerFlucStrip(runner);
  const blurb = resolveRunnerComment(runner, { trackCondition });

  const rawStarts =
    Array.isArray(runner.recent_history) && runner.recent_history.length > 0
      ? runner.recent_history
      : mapLegacyTrialsToRecentStarts(runner.trial_runs);
  const grouped = groupStartsByPrep(rawStarts, race.date || '', {
    isDebutant: runner.is_debutant,
    careerStarts: runner.career_starts,
    lastTwentyStarts: runner.last_twenty_starts,
  });
  const daysSince =
    grouped.daysSinceLastRace !== null
      ? grouped.daysSinceLastRace
      : runner.days_since_last_run != null && runner.days_since_last_run >= 0
      ? runner.days_since_last_run
      : null;

  const activePrepNum = inferPrepRunNumber(runner, daysSince);
  const activeCondKey = getActiveConditionStatKey(trackCondition || race.track_condition);
  const fs = runner.form_stats;

  // Standardized S: W-2-3 on both Desktop and Mobile
  const jckyHorseVal = formatStatBucket(runner.past_performance_stats?.jockey);
  const jckyTrnrVal = formatStatBucket(runner.jockey_stats?.trainer);

  const firstUpVal = formatFormStatValue(fs?.first_up);
  const secondUpVal = formatFormStatValue(fs?.second_up);
  const thirdUpVal = formatFormStatValue(fs?.third_up);
  const fourthUpVal = formatFormStatValue(fs?.fourth_up);
  const hasThirdUp = thirdUpVal !== '—';
  const hasFourthUp = fourthUpVal !== '—';

  const formatPrepOrdinal = (n: number): string => {
    if (n === 1) return '1st Up';
    if (n === 2) return '2nd Up';
    if (n === 3) return '3rd Up';
    return `${n}th Up`;
  };

  // Header rating badge (null-safe so missing rating/price never prints NaN or dangling separators)
  const hasComposite = Number.isFinite(compositeInt) && compositeInt > 0;
  const hasRatedPrice =
    typeof runner.rated_price === 'number' &&
    Number.isFinite(runner.rated_price) &&
    runner.rated_price > 1;
  const headerRatingText =
    hasComposite && hasRatedPrice
      ? `Formline Rating ${compositeInt} / 100 · Rated $${runner.rated_price.toFixed(2)}`
      : hasComposite
      ? `Formline Rating ${compositeInt} / 100`
      : hasRatedPrice
      ? `Rated $${runner.rated_price.toFixed(2)}`
      : null;

  const jumpsRecordVal = formatFormStatValue(fs?.jumps_record);
  const hasJumpsRecord = jumpsRecordVal !== '—';

  // Prep & optional Jumps stat-card boxes rendered BELOW Going (zero fabricated 0: 0-0-0 boxes)
  const prepCards: Array<{ key: string; label: string; value: string; active: boolean }> = [
    { key: 'first_up', label: '1st Up', value: firstUpVal, active: activePrepNum === 1 },
    { key: 'second_up', label: '2nd Up', value: secondUpVal, active: activePrepNum === 2 },
    ...(hasThirdUp
      ? [{ key: 'third_up', label: '3rd Up', value: thirdUpVal, active: activePrepNum === 3 }]
      : []),
    ...(hasFourthUp
      ? [{ key: 'fourth_up', label: '4th Up', value: fourthUpVal, active: activePrepNum === 4 }]
      : []),
    ...(hasJumpsRecord
      ? [{ key: 'jumps', label: 'Jumps', value: jumpsRecordVal, active: false }]
      : []),
  ];

  // Uniform 3×5 Career & Conditions Profile Grid (zero col-span overrides, exact Row 1–3 order)
  const statTiles: Array<{
    key: string;
    label: string;
    value: string;
    highlight?: boolean;
  }> = [
    // Row 1: CAREER · WIN % · PLACE % · PRIZEMONEY · AVG $
    { key: 'career', label: 'Career', value: career.careerText },
    { key: 'win', label: 'Win %', value: career.winPctText },
    { key: 'place', label: 'Place %', value: career.placePctText },
    { key: 'prize', label: 'Prizemoney', value: career.prizeMoneyText },
    { key: 'avg', label: 'Avg $', value: career.avgPrizeText },
    // Row 2: TRK/DIST · TRACK · DISTANCE · JCKY / HORSE · JCKY / TRNR
    { key: 'trk_dist', label: 'Trk/Dist', value: formatFormStatValue(fs?.track_distance), highlight: true },
    { key: 'track', label: 'Track', value: formatFormStatValue(fs?.track), highlight: true },
    { key: 'distance', label: 'Distance', value: formatFormStatValue(fs?.distance), highlight: true },
    { key: 'jcky_horse', label: 'Jcky / Horse', value: jckyHorseVal, highlight: true },
    { key: 'jcky_trnr', label: 'Jcky / Trnr', value: jckyTrnrVal },
    // Row 3: FIRM · GOOD · SOFT · HEAVY · SYNTHETIC
    { key: 'firm', label: 'Firm', value: formatFormStatValue(fs?.firm), highlight: activeCondKey === 'firm' },
    { key: 'good', label: 'Good', value: formatFormStatValue(fs?.good), highlight: activeCondKey === 'good' },
    { key: 'soft', label: 'Soft', value: formatFormStatValue(fs?.soft), highlight: activeCondKey === 'soft' },
    { key: 'heavy', label: 'Heavy', value: formatFormStatValue(fs?.heavy), highlight: activeCondKey === 'heavy' },
    { key: 'synthetic', label: 'Synthetic', value: formatFormStatValue(fs?.synthetic), highlight: activeCondKey === 'synthetic' },
  ];

  const gearText = sanitizeGearLabel(runner.gear);
  const sireText = normalizeApostropheCasing(runner.sire) || '—';
  const damText = normalizeApostropheCasing(runner.dam) || '—';
  const jockeyText = normalizePersonName(runner.jockey) || 'TBC';
  const trainerText = normalizePersonName(runner.trainer) || '—';
  const trainerLocText = (runner.trainer_location || '').trim() || '—';

  return (
    <div
      data-testid="full-form-card"
      onClick={(e) => e.stopPropagation()}
      className={`border-t border-[var(--hairline)]/70 bg-[var(--surface-band)]/75 space-y-3 text-xs ${
        compact ? 'px-3 py-3' : 'px-4 py-3.5'
      }`}
    >
      {/* Header action bar with quick jump to 25-factor Model Breakdown */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
          Full Form · #{runner.runner_number} {normalizeApostropheCasing(runner.name)}
        </span>
        <button
          type="button"
          data-testid="full-form-model-breakdown-btn"
          onClick={(e) => {
            e.stopPropagation();
            onOpenBreakdown(runner);
          }}
          className="inline-flex min-h-[32px] items-center rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--rated-text)] transition hover:bg-[var(--brand-petrol-btn)] hover:text-white"
        >
          Rating Breakdown →
        </button>
      </div>

      {/* 1. Bio & Connections Header (3x2 Desktop / 2-col Mobile) */}
      <div className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5 md:grid-cols-3">
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">Bio</div>
          <div className="mt-0.5 truncate font-semibold text-[var(--ink)]">{bioSummary}</div>
        </div>
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">Sire</div>
          <div className="mt-0.5 truncate font-semibold text-[var(--ink)]">{sireText}</div>
        </div>
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">Dam</div>
          <div className="mt-0.5 truncate font-semibold text-[var(--ink)]">{damText}</div>
        </div>
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">Jockey</div>
          <div className="mt-0.5 truncate font-semibold text-[var(--ink)]">
            {jockeyText}
            {runner.apprentice_claim_kg > 0 ? ` (-${runner.apprentice_claim_kg}kg)` : ''}
          </div>
        </div>
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">Trainer</div>
          <div className="mt-0.5 truncate font-semibold text-[var(--ink)]">{trainerText}</div>
        </div>
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            Trainer Location
          </div>
          <div className="mt-0.5 truncate font-semibold text-[var(--ink)]">{trainerLocText}</div>
        </div>
      </div>

      {/* 2. Runner Comments + Gear / Blinkers Pill */}
      <div className="space-y-1.5 rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
            Runner Comments
          </span>
          {gearText && (
            <span
              data-testid="runner-gear-pill"
              className="inline-flex max-w-full items-start gap-1.5 rounded border border-[#E05A2B]/35 bg-[var(--value-tint)] px-2 py-0.5 text-[10.5px] font-semibold leading-snug text-[var(--brand-coral-text)]"
            >
              <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-[#E05A2B]" />
              <span className="whitespace-normal break-words">Gear: {gearText}</span>
            </span>
          )}
        </div>
        <p className="leading-relaxed text-[var(--ink)]">{blurb}</p>
        {flucStrip && (
          <div className="pt-0.5 text-[11px] font-medium text-[var(--ink-muted)] tabular-nums">
            <span className="font-semibold text-[var(--ink)]">Flucs: </span>
            {flucStrip}
          </div>
        )}
      </div>

      {/* 3. Career & Conditions Profile (Header Rating + Inline Prep Strip + Uniform 3×5 Grid) */}
      <div>
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span>Career &amp; Conditions Profile</span>
            {headerRatingText && (
              <span
                data-testid="full-form-rating-badge"
                className="rounded bg-[var(--rated-bg)] px-2 py-0.5 text-[10.5px] font-bold normal-case tracking-normal tabular-nums text-[var(--rated-text)]"
              >
                {headerRatingText}
              </span>
            )}
            {activePrepNum !== null && (
              <span
                data-testid="today-prep-stage-badge"
                className="rounded bg-[var(--value-tint)] px-1.5 py-0.5 text-[10px] font-bold normal-case tracking-normal text-[var(--brand-coral-text)]"
              >
                Today: {formatPrepOrdinal(activePrepNum)}
              </span>
            )}
          </div>
          <span className="normal-case tracking-normal text-[10.5px]">
            Highlighted = today&apos;s track, distance, prep &amp; going
          </span>
        </div>

        {/* Uniform 3×5 Equal-Width Stat Grid */}
        <div
          data-testid="career-conditions-grid"
          className="grid grid-cols-2 gap-1.5 sm:grid-cols-3 md:grid-cols-5"
        >
          {statTiles.map((t) => {
            const isZeroStat = t.value === '—' || /^0\s*:\s*0-0-0$/.test(t.value.trim());
            const isHighlighted = Boolean(t.highlight && !isZeroStat);
            const hideOrphanSyntheticMobile =
              t.key === 'synthetic' && isZeroStat && activeCondKey !== 'synthetic';
            const spanFullSyntheticMobile =
              t.key === 'synthetic' && !hideOrphanSyntheticMobile;
            return (
              <div
                key={t.key}
                data-testid={`stat-tile-${t.key}`}
                data-highlighted={isHighlighted ? 'true' : 'false'}
                className={`min-w-0 rounded border px-2.5 py-1.5 tabular-nums ${
                  hideOrphanSyntheticMobile
                    ? 'hidden md:block'
                    : spanFullSyntheticMobile
                    ? 'col-span-2 sm:col-span-1 md:col-span-1'
                    : ''
                } ${
                  isHighlighted
                    ? 'border-[#E05A2B]/40 bg-[var(--surface)] ring-1 ring-inset ring-[#E05A2B]/20'
                    : 'border-[var(--hairline)] bg-[var(--surface)]'
                }`}
              >
                <div
                  className={`truncate text-[9.5px] font-semibold uppercase tracking-wide ${
                    isHighlighted ? 'text-[var(--brand-coral-text)]' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  {t.label}
                </div>
                <div className="mt-0.5 truncate text-[11.5px] font-bold text-[var(--ink)] md:text-xs">
                  {t.value}
                </div>
              </div>
            );
          })}
        </div>

        {/* Prep Stat Cards (balanced grid matching card count so no empty holes sit on row 4) */}
        <div
          data-testid="prep-stat-cards"
          className={`mt-1.5 grid grid-cols-2 gap-1.5 ${
            prepCards.length <= 2
              ? 'md:grid-cols-2'
              : prepCards.length === 3
              ? 'sm:grid-cols-3 md:grid-cols-3'
              : prepCards.length === 4
              ? 'sm:grid-cols-2 md:grid-cols-4'
              : 'sm:grid-cols-3 md:grid-cols-5'
          }`}
        >
          {prepCards.map((p, idx) => {
            const isZeroPrep = p.value === '—' || /^0\s*:\s*0-0-0$/.test(p.value.trim());
            const isHighlighted = Boolean(p.active && !isZeroPrep);
            const spanOddMobile =
              prepCards.length % 2 === 1 && idx === prepCards.length - 1
                ? 'col-span-2 sm:col-span-1 md:col-span-1'
                : '';
            return (
              <div
                key={p.key}
                data-testid={`prep-item-${p.key}`}
                data-highlighted={isHighlighted ? 'true' : 'false'}
                className={`min-w-0 rounded border px-2.5 py-1.5 tabular-nums ${spanOddMobile} ${
                  isHighlighted
                    ? 'border-[#E05A2B]/40 bg-[var(--surface)] ring-1 ring-inset ring-[#E05A2B]/20'
                    : 'border-[var(--hairline)] bg-[var(--surface)]'
                }`}
              >
                <div
                  className={`truncate text-[9.5px] font-semibold uppercase tracking-wide ${
                    isHighlighted ? 'text-[var(--brand-coral-text)]' : 'text-[var(--ink-muted)]'
                  }`}
                >
                  {p.label}
                </div>
                <div className="mt-0.5 truncate text-[11.5px] font-bold text-[var(--ink)] md:text-xs">
                  {p.value}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 4. Expected Settling Position Visual Bar */}
      <div className="rounded-md border border-[var(--hairline)] bg-[var(--surface)] px-3 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
            Expected Settling Position
          </span>
          <span
            className={`rounded border border-[var(--hairline)] bg-[var(--surface-band)] px-2 py-0.5 text-[11px] font-bold ${
              sm.hasData ? 'text-[var(--ink)]' : 'italic font-medium text-[var(--ink-muted)]'
            }`}
          >
            {sm.label}
          </span>
        </div>
        {sm.hasData && sm.normT !== null ? (
          <div className="mt-2.5">
            <div className="relative h-2.5 w-full rounded-full border border-[var(--hairline)] bg-[var(--surface-band)]">
              {[25, 50, 75].map((tick) => (
                <span
                  key={tick}
                  style={{ left: `${tick}%` }}
                  className="absolute top-0 bottom-0 w-px bg-[var(--hairline)]"
                />
              ))}
              <div
                style={{ width: `calc(7px + (100% - 14px) * ${sm.normT})` }}
                className="h-full rounded-full bg-gradient-to-r from-[#0D3B4C]/35 to-[#E05A2B]/70"
              />
              <span
                style={{ left: `calc(7px + (100% - 14px) * ${sm.normT})` }}
                className="absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-[#E05A2B] shadow-sm"
              />
            </div>
            <div
              data-testid="speedmap-label-grid"
              className="mt-1 grid grid-cols-5 text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]"
            >
              <span className="text-left">Back</span>
              <span className="text-center">
                <span className="hidden sm:inline">Off Mid</span>
              </span>
              <span className="text-center">Midfield</span>
              <span className="text-center">
                <span className="hidden sm:inline">Off Pace</span>
              </span>
              <span className="text-right">Lead</span>
            </div>
          </div>
        ) : (
          <div className="mt-2 flex items-center gap-2">
            <div className="h-px flex-1 border-t border-dashed border-[var(--hairline)]" />
            <span className="text-[10.5px] italic text-[var(--ink-muted)]">No settling data</span>
            <div className="h-px flex-1 border-t border-dashed border-[var(--hairline)]" />
          </div>
        )}
      </div>

      {/* 5. Recent Starts (all stored starts expandable + View Long Form) */}
      <div>
        <RecentStartsList
          runner={runner}
          raceDateIso={race.date || ''}
          compact
          showHeader
          singleLineDesktop
          expandableDetails
        />
      </div>
    </div>
  );
}
