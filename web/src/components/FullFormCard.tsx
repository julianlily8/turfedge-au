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
import { buildRunnerSelectionBlurb, getDisplayCompositeScore } from '../lib/topFour';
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
  const blurb = buildRunnerSelectionBlurb(runner, { trackCondition });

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

  const thirdUpVal = formatFormStatValue(fs?.third_up);
  const fourthUpVal = formatFormStatValue(fs?.fourth_up);
  const hasThirdUpTile = thirdUpVal !== '—';
  const hasFourthUpTile = fourthUpVal !== '—';
  const extraPrepCount = (hasThirdUpTile ? 1 : 0) + (hasFourthUpTile ? 1 : 0);
  // Dynamically fill the entire bottom row cleanly on BOTH 6-col desktop and 4-col mobile!
  // Preceding desktop slots: 12 (rows 1-2) + 7 + extraPrepCount = 19 + extraPrepCount -> remaining cols = 6 - ((19 + extra) % 6)
  // extra=0 -> 19 -> rem 1 -> md:col-span-5; extra=1 -> 20 -> rem 2 -> md:col-span-4; extra=2 -> 21 -> rem 3 -> md:col-span-3
  const formlineMdSpan =
    extraPrepCount === 0 ? 'md:col-span-5' : extraPrepCount === 1 ? 'md:col-span-4' : 'md:col-span-3';
  // Preceding mobile slots (all 1-col): 17 + extraPrepCount -> rem mod 4: extra=0 -> 17 (rem 1 -> col-span-3), extra=1 -> 18 (rem 2 -> col-span-2), extra=2 -> 19 (rem 3 -> col-span-1)
  const formlineMobileSpan =
    extraPrepCount === 0 ? 'col-span-3' : extraPrepCount === 1 ? 'col-span-2' : 'col-span-1';

  const formatPrepOrdinal = (n: number): string => {
    if (n === 1) return '1st Up';
    if (n === 2) return '2nd Up';
    if (n === 3) return '3rd Up';
    return `${n}th Up`;
  };
  const showPrepHeaderBadge =
    activePrepNum !== null &&
    ((activePrepNum === 3 && !hasThirdUpTile) ||
      (activePrepNum === 4 && !hasFourthUpTile) ||
      activePrepNum >= 5);

  const statTiles: Array<{
    key: string;
    label: string;
    mobileLabel?: string;
    value: string;
    mobileValue?: string;
    highlight?: boolean;
    formlineSlot?: boolean;
    spanClass?: string;
  }> = [
    { key: 'career', label: 'Career', value: career.careerText, spanClass: 'md:col-span-2' },
    { key: 'win', label: 'Win', value: career.winPctText },
    { key: 'place', label: 'Place', value: career.placePctText },
    { key: 'prize', label: 'Prizemoney', value: career.prizeMoneyText, spanClass: 'md:col-span-2' },
    { key: 'avg', label: 'Avg $', value: career.avgPrizeText },
    { key: 'track', label: 'Track', value: formatFormStatValue(fs?.track), highlight: true },
    { key: 'distance', label: 'Distance', value: formatFormStatValue(fs?.distance), highlight: true },
    { key: 'trk_dist', label: 'Trk/Dist', value: formatFormStatValue(fs?.track_distance), highlight: true },
    { key: 'jcky_horse', label: 'Jcky/Horse', value: jckyHorseVal, highlight: true },
    { key: 'jcky_trnr', label: 'Jcky/Trnr', value: jckyTrnrVal },
    { key: 'first_up', label: '1st Up', value: formatFormStatValue(fs?.first_up), highlight: activePrepNum === 1 },
    { key: 'second_up', label: '2nd Up', value: formatFormStatValue(fs?.second_up), highlight: activePrepNum === 2 },
    ...(hasThirdUpTile
      ? [{ key: 'third_up', label: '3rd Up', value: thirdUpVal, highlight: activePrepNum === 3 }]
      : []),
    ...(hasFourthUpTile
      ? [{ key: 'fourth_up', label: '4th Up', value: fourthUpVal, highlight: activePrepNum === 4 }]
      : []),
    { key: 'firm', label: 'Firm', value: formatFormStatValue(fs?.firm), highlight: activeCondKey === 'firm' },
    { key: 'good', label: 'Good', value: formatFormStatValue(fs?.good), highlight: activeCondKey === 'good' },
    { key: 'soft', label: 'Soft', value: formatFormStatValue(fs?.soft), highlight: activeCondKey === 'soft' },
    { key: 'heavy', label: 'Heavy', value: formatFormStatValue(fs?.heavy), highlight: activeCondKey === 'heavy' },
    { key: 'synthetic', label: 'Synthetic', value: formatFormStatValue(fs?.synthetic), highlight: activeCondKey === 'synthetic' },
    {
      key: 'formline',
      label: 'Formline Rating',
      mobileLabel: 'Rating',
      value: `${compositeInt} / 100 · Rated $${runner.rated_price.toFixed(2)}`,
      mobileValue: `${compositeInt} / 100`,
      formlineSlot: true,
      spanClass: `${formlineMobileSpan} ${formlineMdSpan}`,
    },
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
          className="inline-flex min-h-[32px] items-center rounded border border-[var(--rated-border)] bg-[var(--rated-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--rated-text)] transition hover:bg-[#0D3B4C] hover:text-white"
        >
          Model Breakdown →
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
            <span className="inline-flex max-w-full items-center gap-1 rounded border border-[#E05A2B]/35 bg-[var(--value-tint)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--brand-coral-text)]">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#E05A2B]" />
              <span className="truncate">Gear: {gearText}</span>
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

      {/* 3. Career & Conditions Stat Grid (6-col Desktop / 4-col Mobile) */}
      <div>
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span>Career &amp; Conditions Profile</span>
            {showPrepHeaderBadge && activePrepNum !== null && (
              <span
                data-testid="today-prep-stage-badge"
                className="rounded border border-[var(--rated-border)]/60 bg-[var(--rated-bg)] px-1.5 py-0.5 text-[9.5px] font-bold normal-case tracking-normal text-[var(--rated-text)]"
              >
                Today: {formatPrepOrdinal(activePrepNum)}
              </span>
            )}
          </div>
          <span className="normal-case tracking-normal text-[10.5px]">
            Highlighted = today&apos;s track, distance, prep &amp; going
          </span>
        </div>
        <div className="grid grid-cols-4 gap-1.5 md:grid-cols-6">
          {statTiles.map((t) => {
            const isHighlighted = Boolean(t.highlight && t.value !== '—');
            return (
            <div
              key={t.key}
              data-testid={`stat-tile-${t.key}`}
              data-highlighted={isHighlighted ? 'true' : 'false'}
              className={`min-w-0 rounded border px-2 py-1.5 tabular-nums ${t.spanClass || ''} ${
                t.formlineSlot
                  ? 'border-[var(--rated-border)] bg-[var(--rated-bg)]'
                  : isHighlighted
                  ? 'border-[var(--rated-border)]/70 bg-[var(--surface)] ring-1 ring-inset ring-[var(--rated-border)]/25'
                  : 'border-[var(--hairline)] bg-[var(--surface)]'
              }`}
            >
              <div
                className={`truncate text-[9.5px] font-semibold uppercase tracking-wide ${
                  t.formlineSlot
                    ? 'text-[var(--rated-text)]'
                    : isHighlighted
                    ? 'text-[var(--brand-coral-text)]'
                    : 'text-[var(--ink-muted)]'
                }`}
              >
                {t.mobileLabel ? (
                  <>
                    <span className="md:hidden">{t.mobileLabel}</span>
                    <span className="hidden md:inline">{t.label}</span>
                  </>
                ) : (
                  t.label
                )}
              </div>
              <div
                className={`mt-0.5 truncate text-[11.5px] font-bold md:text-xs ${
                  t.formlineSlot ? 'text-[var(--rated-text)]' : 'text-[var(--ink)]'
                }`}
              >
                {t.mobileValue ? (
                  <>
                    <span className="md:hidden">{t.mobileValue}</span>
                    <span className="hidden md:inline">{t.value}</span>
                  </>
                ) : (
                  t.value
                )}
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
              {[20, 40, 60, 80].map((tick) => (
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
            <div className="mt-1 flex justify-between text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              <span>Back</span>
              <span className="hidden sm:inline">Off Mid</span>
              <span>Midfield</span>
              <span className="hidden sm:inline">Off Pace</span>
              <span>Lead</span>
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

      {/* 5. Recent Starts (6 single-line expandable rows + View Long Form) */}
      <div>
        <RecentStartsList
          runner={runner}
          raceDateIso={race.date || ''}
          maxStarts={6}
          compact
          showHeader
          singleLineDesktop
          expandableDetails
        />
      </div>
    </div>
  );
}
