import type { LegacyTrialRun, RecentStart } from './types';

/** Fallback gap between actual race starts (in days) that marks a spell break */
export const SPELL_GAP_DAYS = 42;
/** Any consecutive start-to-start gap (RACE, TRIAL, or JUMPOUT) >= 60d inserts a spell divider */
export const CONSECUTIVE_SPELL_GAP_DAYS = 60;
/** Maximum combined recent starts (races + trials + jumpouts) shown */
export const MAX_RECENT_STARTS = 10;

export interface PrepGroup {
  label: string;
  /** Optional spell divider shown ABOVE this prep when resuming 1st-up after a spell */
  topSpellBanner?: string | null;
  /** Optional spell divider shown BELOW this prep separating it from the previous prep */
  spellBeforeBanner?: string | null;
  starts: RecentStart[];
}

export type RecentStartsStatus =
  | 'debutant_no_trials'
  | 'debutant_with_trials'
  | 'raced'
  | 'empty';

export interface GroupedRecentStarts {
  status: RecentStartsStatus;
  bannerText: string | null;
  /** Number of combined starts included (<= 10) */
  totalShown: number;
  /** True if more than 10 pre-race starts were provided and capped at 10 */
  wasCapped: boolean;
  /** Actual most recent RACE date before raceDate (never a trial/jumpout date) */
  lastRaceDate: string | null;
  /** Days since actual last RACE before raceDate (never a trial/jumpout date) */
  daysSinceLastRace: number | null;
  /** True when the horse is resuming 1st-up (>= SPELL_GAP_DAYS since last actual race) */
  isFirstUp: boolean;
  preps: PrepGroup[];
}

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function daysBetweenIso(earlierIso: string, laterIso: string): number | null {
  if (!ISO_DATE_RE.test(earlierIso) || !ISO_DATE_RE.test(laterIso)) return null;
  const [y1, m1, d1] = earlierIso.split('-').map(Number);
  const [y2, m2, d2] = laterIso.split('-').map(Number);
  const t1 = Date.UTC(y1, m1 - 1, d1);
  const t2 = Date.UTC(y2, m2 - 1, d2);
  if (Number.isNaN(t1) || Number.isNaN(t2)) return null;
  return Math.round((t2 - t1) / 86_400_000);
}

export function formatSpellLabel(days: number | null, prefix?: string): string {
  if (days === null || days <= 0) {
    return prefix ? `${prefix} — Spell` : 'Spell';
  }
  const weeksPart = days >= 28 ? ` · ~${Math.round(days / 7)} wks` : '';
  const core = `Spelled ${days} days${weeksPart}`;
  return prefix ? `${prefix} — ${core}` : core;
}

function splitPrepsOnConsecutiveGaps(preps: PrepGroup[]): PrepGroup[] {
  const out: PrepGroup[] = [];
  for (const prep of preps) {
    if (prep.starts.length <= 1) {
      out.push(prep);
      continue;
    }
    // Walk newest -> oldest; split whenever ANY two consecutive starts (RACE, TRIAL, or JUMPOUT) are >= 60d apart
    const chunks: { starts: RecentStart[]; gapAfter: number | null }[] = [];
    let current: RecentStart[] = [prep.starts[0]];
    for (let i = 1; i < prep.starts.length; i++) {
      const newer = prep.starts[i - 1];
      const older = prep.starts[i];
      const gap = daysBetweenIso(older.date, newer.date);
      if (gap !== null && gap >= CONSECUTIVE_SPELL_GAP_DAYS) {
        chunks.push({ starts: current, gapAfter: gap });
        current = [older];
      } else {
        current.push(older);
      }
    }
    chunks.push({ starts: current, gapAfter: null });

    if (chunks.length === 1) {
      out.push(prep);
      continue;
    }

    chunks.forEach((ch, idx) => {
      const isFirst = idx === 0;
      const isLast = idx === chunks.length - 1;
      const allNonRace = ch.starts.every((s) => s.type !== 'race');
      const label = isFirst
        ? prep.label
        : allNonRace
        ? formatTrialJumpoutHeading(ch.starts).replace(/^Recent\s+/i, 'Earlier ')
        : 'Prior Prep';
      out.push({
        label,
        topSpellBanner: isFirst ? prep.topSpellBanner : null,
        spellBeforeBanner: !isLast
          ? formatSpellLabel(ch.gapAfter)
          : prep.spellBeforeBanner ?? null,
        starts: ch.starts,
      });
    });
  }
  return out;
}

function prepHeading(index: number): string {
  if (index === 0) return 'Current Prep';
  if (index === 1) return 'Last Prep';
  return `${index} Preps Ago`;
}

const TYPE_SORT_RANK: Record<RecentStart['type'], number> = {
  race: 0,
  trial: 1,
  jumpout: 2,
};

function hasFormDigits(lastTwentyStarts?: string | null): boolean {
  return /[0-9]/.test(lastTwentyStarts || '');
}

/**
 * Formats a start margin cleanly and NEVER prints bogus `0.0L` when `finishPos > 1`
 * (e.g., Racing Australia jumpouts where beaten margins are omitted and defaulted to 0.0).
 */
export function formatStartMargin(marginL?: number | null, finishPos?: number | null): string | null {
  if (marginL === undefined || marginL === null || !Number.isFinite(marginL) || marginL < 0) {
    return null;
  }
  if (marginL === 0 && finishPos !== undefined && finishPos !== null && finishPos > 1) {
    return null;
  }
  return `${marginL.toFixed(1)}L`;
}

/**
 * Distinguishes winning margin (`1/10` -> `Won 0.6L` / `Won by 0.6L`) from beaten margin
 * (`2/12` -> `3.8L` / `Beaten 3.8L`) cleanly without cluttering compact mobile rows.
 */
export function formatStartMarginDisplay(
  marginL?: number | null,
  finishPos?: number | null,
  opts: { verbose?: boolean; isDeadHeat?: boolean } = {}
): string | null {
  if (marginL === undefined || marginL === null || !Number.isFinite(marginL) || marginL < 0) {
    return null;
  }
  if (finishPos === 1) {
    if (marginL === 0) {
      if (opts.isDeadHeat) return opts.verbose ? 'Won (dead heat)' : 'Won (DH)';
      return opts.verbose ? 'Won (dead heat / nose)' : 'Won';
    }
    if (marginL < 0.05) {
      return opts.verbose ? 'Won by a nose' : 'Won (Nse)';
    }
    const base = `${marginL.toFixed(1)}L`;
    return opts.verbose ? `Won by ${base}` : `Won ${base}`;
  }
  if (marginL === 0 && finishPos !== undefined && finishPos !== null && finishPos > 1) {
    return null;
  }
  if (marginL > 0 && marginL < 0.05) {
    return opts.verbose ? 'Beaten a nose' : 'Nse';
  }
  const base = `${marginL.toFixed(1)}L`;
  return opts.verbose ? `Beaten ${base}` : base;
}

function formatTrialJumpoutCount(starts: RecentStart[]): string {
  const n = starts.length;
  const hasJumpout = starts.some((s) => s.type === 'jumpout');
  const hasTrial = starts.some((s) => s.type === 'trial');
  if (hasJumpout && !hasTrial) {
    return `${n} ${n === 1 ? 'jumpout' : 'jumpouts'}`;
  }
  if (hasTrial && !hasJumpout) {
    return `${n} ${n === 1 ? 'trial' : 'trials'}`;
  }
  return `${n} ${n === 1 ? 'trial/jumpout' : 'trials/jumpouts'}`;
}

function formatTrialJumpoutHeading(starts: RecentStart[]): string {
  const hasJumpout = starts.some((s) => s.type === 'jumpout');
  const hasTrial = starts.some((s) => s.type === 'trial');
  if (hasJumpout && !hasTrial) return 'Recent Jumpouts';
  if (hasTrial && !hasJumpout) return 'Recent Trials';
  return 'Recent Trials & Jumpouts';
}

/**
 * Builds the accurate footer caption beneath Recent Starts so legacy docs lacking `recent_history`
 * never mislabel a single jumpout as "Showing 1 tracked start (races, trials & jumpouts)" when
 * `last_twenty_starts` shows prior race runs.
 */
export function buildRecentStartsCaption(
  grouped: GroupedRecentStarts,
  opts: {
    hasStructuredHistory: boolean;
    lastTwentyStarts?: string | null;
    showAll?: boolean;
  }
): string | null {
  if (grouped.status === 'debutant_no_trials') return null;

  if (opts.hasStructuredHistory) {
    if (grouped.totalShown > 0 && (opts.showAll || grouped.totalShown < MAX_RECENT_STARTS)) {
      const allShown = grouped.preps.flatMap((p) => p.starts);
      const racesShown = allShown.filter((s) => s.type === 'race');
      const nonRaces = allShown.filter((s) => s.type !== 'race');
      if (racesShown.length === 0 && nonRaces.length > 0) {
        return `Showing ${formatTrialJumpoutCount(nonRaces)} on record`;
      }
      if (nonRaces.length > 0) {
        const raceWord = racesShown.length === 1 ? 'race' : 'races';
        return `Last ${racesShown.length} ${raceWord} + ${formatTrialJumpoutCount(nonRaces)}`;
      }
      const runWord = grouped.totalShown === 1 ? 'race' : 'races';
      return `Last ${grouped.totalShown} ${runWord}`;
    }
    return null;
  }

  // Legacy fallback (runner doc predates structured `recent_history`)
  if (grouped.status === 'debutant_with_trials') {
    return null;
  }

  const allShown = grouped.preps.flatMap((p) => p.starts);
  const nonRaces = allShown.filter((s) => s.type !== 'race');
  const hasRaceForm = hasFormDigits(opts.lastTwentyStarts);

  if (hasRaceForm) {
    if (nonRaces.length > 0) {
      return `Showing ${formatTrialJumpoutCount(nonRaces)} on record · Full per-start race rows (date, track, class, SP, margin) will appear once start-history ingestion is live.`;
    }
    return 'Full per-start race rows (date, track, class, SP, margin) will appear once start-history ingestion is live.';
  }

  return 'Detailed start history available on newly ingested cards.';
}

/**
 * Converts legacy `runner.trial_runs` entries into `RecentStart` objects for graceful fallback
 * on runner docs ingested before `recent_history` persistence.
 */
export function mapLegacyTrialsToRecentStarts(trialRuns?: LegacyTrialRun[]): RecentStart[] {
  if (!Array.isArray(trialRuns) || trialRuns.length === 0) return [];
  const out: RecentStart[] = [];
  for (const t of trialRuns) {
    const dt = (t.date || '').trim().slice(0, 10);
    if (!ISO_DATE_RE.test(dt)) continue;
    const kindLower = `${t.kind || ''} ${t.source || ''}`.toLowerCase();
    const type: RecentStart['type'] = kindLower.includes('jump') ? 'jumpout' : 'trial';
    const pos = typeof t.position === 'number' && t.position > 0 ? t.position : undefined;
    const rawMargin =
      typeof t.margin === 'number' && !Number.isNaN(t.margin) && t.margin >= 0 ? t.margin : undefined;
    const cleanMargin = rawMargin === 0 && pos !== undefined && pos > 1 ? undefined : rawMargin;
    out.push({
      type,
      date: dt,
      track: (t.venue || (type === 'jumpout' ? 'Jumpout' : 'Trial')).trim(),
      distance_m: typeof t.distance === 'number' && t.distance > 0 ? t.distance : undefined,
      track_condition: t.track_condition || undefined,
      finish_pos: pos,
      field_size: typeof t.starters === 'number' && t.starters > 0 ? t.starters : undefined,
      margin_l: cleanMargin,
    });
  }
  return out;
}

function trialRichnessScore(s: RecentStart): number {
  let score = 0;
  if (typeof s.distance_m === 'number' && s.distance_m > 0) score += 4;
  if (typeof s.field_size === 'number' && s.field_size > 0) score += 4;
  if (s.track_condition) score += 2;
  if (typeof s.finish_pos === 'number' && s.finish_pos > 0) score += 1;
  return score;
}

/**
 * Deduplicates trial/jumpout entries sharing the exact same `date` and `margin_l`
 * (e.g., `2026-12-15 Rosehill Gardens #4 3.7L` vs. `2026-12-15 RHIL 1030m 4/7 3.7L`),
 * keeping the richer row carrying distance and field size (`4/7`).
 */
export function deduplicateRecentTrials(starts: RecentStart[]): RecentStart[] {
  const bestIdxByKey = new Map<string, { idx: number; richness: number }>();
  const dropIndices = new Set<number>();

  starts.forEach((s, idx) => {
    if (s.type === 'race') return;
    if (typeof s.margin_l !== 'number' || !Number.isFinite(s.margin_l)) return;
    const key = `${s.date}|${s.margin_l.toFixed(1)}`;
    const richness = trialRichnessScore(s);
    const existing = bestIdxByKey.get(key);
    if (!existing) {
      bestIdxByKey.set(key, { idx, richness });
    } else if (richness > existing.richness) {
      dropIndices.add(existing.idx);
      bestIdxByKey.set(key, { idx, richness });
    } else {
      dropIndices.add(idx);
    }
  });

  if (dropIndices.size === 0) return starts;
  return starts.filter((_, idx) => !dropIndices.has(idx));
}

/**
 * Groups up to 10 combined recent starts (races, trials & jumpouts) into Preps:
 * - Strictly excludes any entry on or after `raceDate` (zero-lookahead safety check).
 * - Deduplicates duplicate trials/jumpouts sharing `(date, margin)` keeping the richer row.
 * - Never splits a prep on a trial/jumpout gap and never treats a trial/jumpout as the last race.
 * - Buildup trials/jumpouts leading into a return run sit at the top of that returning prep,
 *   below the spell divider banner (e.g., "1st-up — Spelled ~112 days · 16 wks since last race").
 */
export function groupStartsByPrep(
  starts: RecentStart[] | undefined | null,
  raceDate: string,
  opts: {
    isDebutant?: boolean | null;
    careerStarts?: number | null;
    lastTwentyStarts?: string | null;
    /** Optional cap on starts returned (`null` = show all stored starts; omitted defaults to MAX_RECENT_STARTS) */
    maxStarts?: number | null;
  } = {}
): GroupedRecentStarts {
  const validRaceDate = ISO_DATE_RE.test((raceDate || '').trim()) ? raceDate.trim() : '';

  const filteredRaw = (Array.isArray(starts) ? starts : [])
    .filter((s) => {
      if (!s || !s.date || !ISO_DATE_RE.test(s.date.trim())) return false;
      if (validRaceDate && s.date.trim() >= validRaceDate) return false;
      return s.type === 'race' || s.type === 'trial' || s.type === 'jumpout';
    })
    .map((s) => ({ ...s, date: s.date.trim() }))
    .sort((a, b) => {
      const cmp = b.date.localeCompare(a.date);
      if (cmp !== 0) return cmp;
      return (TYPE_SORT_RANK[a.type] ?? 3) - (TYPE_SORT_RANK[b.type] ?? 3);
    });

  const filtered = deduplicateRecentTrials(filteredRaw);

  const effectiveCap =
    opts.maxStarts === null
      ? null
      : typeof opts.maxStarts === 'number' && opts.maxStarts > 0
      ? opts.maxStarts
      : MAX_RECENT_STARTS;
  const wasCapped = effectiveCap !== null && filtered.length > effectiveCap;
  const capped = effectiveCap !== null ? filtered.slice(0, effectiveCap) : filtered;

  const raceEntriesDesc = capped.filter((s) => s.type === 'race');
  const nonRaceEntriesDesc = capped.filter((s) => s.type !== 'race');
  const explicitlyDebutant = opts.isDebutant === true || opts.careerStarts === 0;
  const noPriorFormDigits = !hasFormDigits(opts.lastTwentyStarts);

  // Debutant with ZERO trials/jumpouts and zero races
  if (capped.length === 0) {
    if (explicitlyDebutant && noPriorFormDigits) {
      return {
        status: 'debutant_no_trials',
        bannerText: 'First run ever — Debutant (no trials or jumpouts on record)',
        totalShown: 0,
        wasCapped: false,
        lastRaceDate: null,
        daysSinceLastRace: null,
        isFirstUp: false,
        preps: [],
      };
    }
    return {
      status: 'empty',
      bannerText: null,
      totalShown: 0,
      wasCapped: false,
      lastRaceDate: null,
      daysSinceLastRace: null,
      isFirstUp: false,
      preps: [],
    };
  }

  // Debutant WITH trials/jumpouts (0 actual races)
  if (raceEntriesDesc.length === 0 && nonRaceEntriesDesc.length > 0 && (explicitlyDebutant || noPriorFormDigits)) {
    const countLabel = formatTrialJumpoutCount(nonRaceEntriesDesc);
    return {
      status: 'debutant_with_trials',
      bannerText: `Debutant — ${countLabel.replace(/^(\d+)\s+/, '$1 prior ')}`,
      totalShown: nonRaceEntriesDesc.length,
      wasCapped,
      lastRaceDate: null,
      daysSinceLastRace: null,
      isFirstUp: false,
      preps: splitPrepsOnConsecutiveGaps([
        {
          label: `Debutant — ${countLabel.replace(/^(\d+)\s+/, '$1 prior ')}`,
          starts: nonRaceEntriesDesc,
        },
      ]),
    };
  }

  // If only trials/jumpouts exist for a non-debutant (e.g., fallback on legacy doc)
  if (raceEntriesDesc.length === 0) {
    return {
      status: 'raced',
      bannerText: null,
      totalShown: capped.length,
      wasCapped,
      lastRaceDate: null,
      daysSinceLastRace: null,
      isFirstUp: false,
      preps: splitPrepsOnConsecutiveGaps([
        {
          label: formatTrialJumpoutHeading(nonRaceEntriesDesc),
          starts: nonRaceEntriesDesc,
        },
      ]),
    };
  }

  // Horse has >= 1 actual race start. Work oldest -> newest to identify exact race-to-race spells.
  const racesAsc = [...raceEntriesDesc].reverse();
  const lastRace = racesAsc[racesAsc.length - 1];
  const lastRaceDate = lastRace.date;
  const daysSinceLastRace = validRaceDate ? daysBetweenIso(lastRaceDate, validRaceDate) : null;
  const isFirstUp = daysSinceLastRace !== null && daysSinceLastRace >= SPELL_GAP_DAYS;

  // Build chronological race preps: each prep has a list of races and an optional spellDays before its first race
  interface ChronoPrep {
    races: RecentStart[];
    trials: RecentStart[];
    spellDaysBefore: number | null;
    explicitSpellBefore: boolean;
  }

  const chronoPreps: ChronoPrep[] = [];
  for (let i = 0; i < racesAsc.length; i++) {
    const r = racesAsc[i];
    if (i === 0) {
      chronoPreps.push({
        races: [r],
        trials: [],
        spellDaysBefore: null,
        explicitSpellBefore: Boolean(r.is_spell_before),
      });
      continue;
    }
    const prevRace = racesAsc[i - 1];
    const gap = daysBetweenIso(prevRace.date, r.date);
    const isSpell =
      r.is_spell_before === true ||
      (r.is_spell_before !== false && gap !== null && gap >= SPELL_GAP_DAYS);

    if (isSpell) {
      chronoPreps.push({
        races: [r],
        trials: [],
        spellDaysBefore: gap,
        explicitSpellBefore: Boolean(r.is_spell_before),
      });
    } else {
      chronoPreps[chronoPreps.length - 1].races.push(r);
    }
  }

  // If resuming 1st-up (gap from last race to today >= SPELL_GAP_DAYS), create a new returning prep for buildup trials
  let returningCurrentPrep: ChronoPrep | null = null;
  if (isFirstUp) {
    returningCurrentPrep = {
      races: [],
      trials: [],
      spellDaysBefore: daysSinceLastRace,
      explicitSpellBefore: false,
    };
  }

  // Assign each trial/jumpout to the right prep WITHOUT ever splitting a prep on a trial gap
  const trialsAsc = [...nonRaceEntriesDesc].reverse();
  for (const t of trialsAsc) {
    // 1. After the most recent race (leading into today's run)
    if (t.date > lastRaceDate) {
      if (returningCurrentPrep) {
        // Check if this trial occurred right after lastRace (end of last prep) vs buildup for today
        const gapFromLastRace = daysBetweenIso(lastRaceDate, t.date);
        const gapToRaceDay = validRaceDate ? daysBetweenIso(t.date, validRaceDate) : null;
        if (
          gapFromLastRace !== null &&
          gapToRaceDay !== null &&
          gapToRaceDay >= SPELL_GAP_DAYS &&
          gapFromLastRace < gapToRaceDay
        ) {
          chronoPreps[chronoPreps.length - 1].trials.push(t);
        } else {
          returningCurrentPrep.trials.push(t);
        }
      } else {
        // In-prep maintenance trial/jumpout -> belongs to current active race prep
        chronoPreps[chronoPreps.length - 1].trials.push(t);
      }
      continue;
    }

    // 2. Earlier than the oldest race in our 10-start window -> buildup trial for that oldest race's prep
    const firstPrepStart = chronoPreps[0].races[0].date;
    if (t.date <= firstPrepStart) {
      chronoPreps[0].trials.push(t);
      continue;
    }

    // 3. Strictly between two races in chronoPreps
    let assigned = false;
    for (let pIdx = 0; pIdx < chronoPreps.length; pIdx++) {
      const prep = chronoPreps[pIdx];
      const prepFirst = prep.races[0].date;
      const prepLast = prep.races[prep.races.length - 1].date;

      // Inside an existing prep's date span -> stays in that same prep
      if (t.date >= prepFirst && t.date <= prepLast) {
        prep.trials.push(t);
        assigned = true;
        break;
      }

      // Between prep[pIdx - 1] and prep[pIdx] (across a spell boundary)
      if (pIdx > 0 && t.date > chronoPreps[pIdx - 1].races[chronoPreps[pIdx - 1].races.length - 1].date && t.date < prepFirst) {
        const prevEnd = chronoPreps[pIdx - 1].races[chronoPreps[pIdx - 1].races.length - 1].date;
        const gapFromPrev = daysBetweenIso(prevEnd, t.date);
        const gapToNext = daysBetweenIso(t.date, prepFirst);
        // Default: buildup trial for the returning prep (prep[pIdx]) unless clearly right after prevEnd before a >=42d spell
        if (
          gapFromPrev !== null &&
          gapToNext !== null &&
          gapToNext >= SPELL_GAP_DAYS &&
          gapFromPrev < gapToNext
        ) {
          chronoPreps[pIdx - 1].trials.push(t);
        } else {
          prep.trials.push(t);
        }
        assigned = true;
        break;
      }
    }
    if (!assigned) {
      chronoPreps[chronoPreps.length - 1].trials.push(t);
    }
  }

  // Assemble preps newest-first
  const finalPreps: PrepGroup[] = [];

  if (returningCurrentPrep) {
    const firstUpBanner = `${formatSpellLabel(daysSinceLastRace, '1st-up')} since last race`;
    const buildupStarts = [...returningCurrentPrep.trials].sort((a, b) =>
      b.date.localeCompare(a.date) || (TYPE_SORT_RANK[a.type] ?? 3) - (TYPE_SORT_RANK[b.type] ?? 3)
    );
    finalPreps.push({
      label: 'Current Prep',
      topSpellBanner: firstUpBanner,
      starts: buildupStarts,
    });
  }

  const descChrono = [...chronoPreps].reverse();
  descChrono.forEach((cp, idx) => {
    const prepIdx = returningCurrentPrep ? idx + 1 : idx;
    const combined = [...cp.races, ...cp.trials].sort((a, b) => {
      const cmp = b.date.localeCompare(a.date);
      if (cmp !== 0) return cmp;
      return (TYPE_SORT_RANK[a.type] ?? 3) - (TYPE_SORT_RANK[b.type] ?? 3);
    });
    const hasOlderPrepBelow = idx < descChrono.length - 1;
    const spellBanner =
      hasOlderPrepBelow && (cp.spellDaysBefore !== null || cp.explicitSpellBefore)
        ? formatSpellLabel(cp.spellDaysBefore)
        : null;

    finalPreps.push({
      label: prepHeading(prepIdx),
      spellBeforeBanner: spellBanner,
      starts: combined,
    });
  });

  return {
    status: 'raced',
    bannerText: isFirstUp ? `${formatSpellLabel(daysSinceLastRace, '1st-up')} since last race` : null,
    totalShown: capped.length,
    wasCapped,
    lastRaceDate,
    daysSinceLastRace,
    isFirstUp,
    preps: splitPrepsOnConsecutiveGaps(finalPreps),
  };
}
