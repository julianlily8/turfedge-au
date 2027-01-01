import type { DeductionStatus, RaceDoc, ScoredRunner } from './types';
import type { RunnerNoVigEdge } from './modelMetrics';
import { formatStartMargin } from './recentStarts';

export type RunnerSortMode = 'number' | 'composite' | 'rating' | 'market' | 'edge';

export interface FavouriteSummary {
  /** Active non-scratched runner numbers tied for the shortest valid live_win (> 1.0) */
  numbers: Set<number>;
  /** 'FAV' for a sole favourite, '=FAV' for 2+ equal favourites, or null when no valid odds exist */
  label: 'FAV' | '=FAV' | null;
  /** Shortest active live_win price, or null when none */
  minPrice: number | null;
}

export interface PartitionedRunners {
  active: ScoredRunner[];
  scratched: ScoredRunner[];
  /** Primary lowest-priced active runner (live_win > 1.0); tie-breaks by win prob desc then runner_number asc */
  favRunnerNumber: number | null;
  /** All active runners tied at the shortest live_win (> 1.0) within 0.001 tolerance */
  favRunnerNumbers: Set<number>;
  /** Badge text for market favourites: 'FAV' (sole) or '=FAV' (2+ tied) */
  favBadgeLabel: 'FAV' | '=FAV' | null;
}

const FAV_PRICE_TOLERANCE = 0.001;

/**
 * Identifies the shortest-priced active (non-scratched) runner(s) with valid live_win > 1.0.
 * When 2+ active runners tie within 0.001, returns label '=FAV' and all tied runner numbers.
 */
export function getFavouriteNumbers(runners: ScoredRunner[] = []): FavouriteSummary {
  const numbers = new Set<number>();
  let minPrice = Number.POSITIVE_INFINITY;

  for (const r of runners) {
    if (r.is_scratched) continue;
    const price = r.live_win;
    if (typeof price !== 'number' || !Number.isFinite(price) || price <= 1.0) continue;
    if (price < minPrice) {
      minPrice = price;
    }
  }

  if (!Number.isFinite(minPrice)) {
    return { numbers, label: null, minPrice: null };
  }

  for (const r of runners) {
    if (r.is_scratched) continue;
    const price = r.live_win;
    if (typeof price !== 'number' || !Number.isFinite(price) || price <= 1.0) continue;
    if (Math.abs(price - minPrice) < FAV_PRICE_TOLERANCE) {
      numbers.add(r.runner_number);
    }
  }

  const label = numbers.size >= 2 ? '=FAV' : numbers.size === 1 ? 'FAV' : null;
  return { numbers, label, minPrice };
}

function compositeScoreOf(r: ScoredRunner): number {
  if (typeof r.locked_composite_score === 'number' && Number.isFinite(r.locked_composite_score)) {
    return r.locked_composite_score;
  }
  return typeof r.composite_score === 'number' && Number.isFinite(r.composite_score)
    ? r.composite_score
    : Number.NEGATIVE_INFINITY;
}

function winProbOf(r: ScoredRunner): number {
  const p = r.probabilities?.win;
  if (typeof p === 'number' && Number.isFinite(p) && p > 0) return p;
  return r.rated_price > 0 ? 1 / r.rated_price : 0;
}

/**
 * Separates active vs. scratched runners, identifies the true market favourite (`Fav`),
 * and sorts active runners cleanly by the selected sort mode.
 */
export function partitionAndSortRunners(
  runners: ScoredRunner[] = [],
  sortMode: RunnerSortMode = 'rating',
  noVigEdges?: Map<number, RunnerNoVigEdge>
): PartitionedRunners {
  const activeRaw: ScoredRunner[] = [];
  const scratched: ScoredRunner[] = [];

  for (const r of runners) {
    if (r.is_scratched) {
      scratched.push(r);
    } else {
      activeRaw.push(r);
    }
  }

  scratched.sort((a, b) => a.runner_number - b.runner_number);

  const favSummary = getFavouriteNumbers(activeRaw);

  // Primary favourite (backwards-compatible single runner_number tie-break: win prob desc, runner_number asc)
  let favRunnerNumber: number | null = null;
  let bestProb = -1;
  for (const r of activeRaw) {
    if (!favSummary.numbers.has(r.runner_number)) continue;
    const p = winProbOf(r);
    if (
      favRunnerNumber === null ||
      p > bestProb + 1e-6 ||
      (Math.abs(p - bestProb) <= 1e-6 && r.runner_number < favRunnerNumber)
    ) {
      bestProb = p;
      favRunnerNumber = r.runner_number;
    }
  }

  const active = [...activeRaw].sort((a, b) => {
    if (sortMode === 'number') {
      return a.runner_number - b.runner_number;
    }
    if (sortMode === 'composite') {
      const cDiff = compositeScoreOf(b) - compositeScoreOf(a);
      if (Math.abs(cDiff) > 1e-6) return cDiff;
      const pDiff = winProbOf(b) - winProbOf(a);
      if (Math.abs(pDiff) > 1e-9) return pDiff;
      return a.runner_number - b.runner_number;
    }
    if (sortMode === 'market') {
      const mA = a.live_win > 1 ? a.live_win : Number.POSITIVE_INFINITY;
      const mB = b.live_win > 1 ? b.live_win : Number.POSITIVE_INFINITY;
      if (Math.abs(mA - mB) > 1e-6) return mA - mB;
      return a.runner_number - b.runner_number;
    }
    if (sortMode === 'edge') {
      const eA = noVigEdges?.get(a.runner_number)?.edgePct ?? Number.NEGATIVE_INFINITY;
      const eB = noVigEdges?.get(b.runner_number)?.edgePct ?? Number.NEGATIVE_INFINITY;
      if (Math.abs(eB - eA) > 1e-6) return eB - eA;
      return winProbOf(b) - winProbOf(a) || a.runner_number - b.runner_number;
    }
    // Default: 'rating' -> unclipped win prob desc, then rank asc, then runner_number asc
    const pDiff = winProbOf(b) - winProbOf(a);
    if (Math.abs(pDiff) > 1e-9) return pDiff;
    const rA = a.rank > 0 ? a.rank : Number.POSITIVE_INFINITY;
    const rB = b.rank > 0 ? b.rank : Number.POSITIVE_INFINITY;
    if (rA !== rB) return rA - rB;
    return a.runner_number - b.runner_number;
  });

  return {
    active,
    scratched,
    favRunnerNumber,
    favRunnerNumbers: favSummary.numbers,
    favBadgeLabel: favSummary.label,
  };
}

export interface NormalizedScratchedRunner {
  runner_number: number;
  name: string;
  barrier: number | null;
  jockey: string;
  trainer: string;
  silk_url: string;
  silk_colours: string;
  winDeductionCents: number | null;
  placeDeductionCents: number | null;
  deductionSource: 'official' | 'estimated' | null;
  deductionStatus: DeductionStatus;
  scratchTimeLabel: string | null;
  /** Compact per-horse deduction text (legacy helper & accessibility summary) */
  deductionBadge: string | null;
}

export interface RaceScratchingsSummary {
  runners: NormalizedScratchedRunner[];
  totalWinDeductionCents: number;
  totalPlaceDeductionCents: number;
  hasAnyOfficialDeduction: boolean;
  hasAnyAppliedDeduction: boolean;
  /** Compact top header text when deductions exist (e.g. "Deductions: $0.22 win") or null if none */
  headerChipText: string | null;
  /** Full TAB-style footer bar summary (e.g. "4 scratched · Total deductions: $0.22 win · $0.21 place") */
  summaryText: string | null;
}

export function formatDeductionDollars(cents?: number | null): string {
  if (typeof cents !== 'number' || !Number.isFinite(cents) || cents < 0) return '—';
  return `$${(cents / 100).toFixed(2)}`;
}

function formatScratchTimeAU(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  try {
    const parts = new Intl.DateTimeFormat('en-AU', {
      timeZone: 'Australia/Sydney',
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(d);
    const get = (type: string) => parts.find((p) => p.type === type)?.value || '';
    const day = get('day');
    const month = get('month');
    const hour = get('hour');
    const minute = get('minute');
    if (day && month && hour && minute) {
      return `${day} ${month} ${hour}:${minute}`;
    }
    return null;
  } catch {
    return null;
  }
}

function cleanPersonLabel(raw?: string | null): string {
  const s = (raw || '').trim();
  if (!s) return '';
  if (/^(unknown|tba|not notified|none|n\/a)$/i.test(s)) return '';
  return s;
}

/**
 * Merges scratched runners cleanly across `race.scratched_runners[]`, `race.scored_runners[]`
 * (where `is_scratched === true`), and legacy `race.scratched_numbers[]` without duplicating
 * runner numbers or fabricating official deduction figures.
 */
export function buildScratchedRunnersSummary(race?: RaceDoc | null): RaceScratchingsSummary {
  if (!race) {
    return {
      runners: [],
      totalWinDeductionCents: 0,
      totalPlaceDeductionCents: 0,
      hasAnyOfficialDeduction: false,
      hasAnyAppliedDeduction: false,
      headerChipText: null,
      summaryText: null,
    };
  }

  const byNum = new Map<number, NormalizedScratchedRunner>();

  const upsert = (entry: {
    runner_number: number;
    name?: string;
    barrier?: number | null;
    jockey?: string;
    trainer?: string;
    silk_url?: string;
    silk_colours?: string;
    win_deduction_cents?: number | null;
    place_deduction_cents?: number | null;
    deduction_source?: 'official' | 'estimated' | null;
    deduction_status?: DeductionStatus;
    scratch_time_utc?: string | null;
    pre_scratch_win_odds?: number | null;
    live_win?: number | null;
  }) => {
    const rn = Number(entry.runner_number);
    if (!Number.isFinite(rn) || rn <= 0) return;
    const prev = byNum.get(rn);
    const winC =
      typeof entry.win_deduction_cents === 'number' && Number.isFinite(entry.win_deduction_cents) && entry.win_deduction_cents >= 0
        ? Math.round(entry.win_deduction_cents)
        : prev?.winDeductionCents ?? null;
    const plC =
      typeof entry.place_deduction_cents === 'number' && Number.isFinite(entry.place_deduction_cents) && entry.place_deduction_cents >= 0
        ? Math.round(entry.place_deduction_cents)
        : prev?.placeDeductionCents ?? null;
    const src = entry.deduction_source ?? prev?.deductionSource ?? (winC !== null ? 'official' : null);
    const timeLbl = formatScratchTimeAU(entry.scratch_time_utc) ?? prev?.scratchTimeLabel ?? null;

    let deductionStatus: DeductionStatus;
    if (entry.deduction_status && ['applied', 'none', 'pre_market', 'unknown'].includes(entry.deduction_status)) {
      deductionStatus = entry.deduction_status;
    } else if ((winC !== null && winC > 0) || (plC !== null && plC > 0)) {
      deductionStatus = 'applied';
    } else if (prev?.deductionStatus && prev.deductionStatus !== 'unknown') {
      deductionStatus = prev.deductionStatus;
    } else if (winC === 0 || plC === 0) {
      const preOdds = Number(entry.pre_scratch_win_odds ?? entry.live_win ?? 0);
      deductionStatus = preOdds > 1 ? 'none' : 'pre_market';
    } else {
      deductionStatus = 'unknown';
    }

    let deductionBadge: string | null = null;
    if (deductionStatus === 'applied' && ((winC ?? 0) > 0 || (plC ?? 0) > 0)) {
      const parts: string[] = [];
      if (winC !== null && winC > 0) parts.push(`${formatDeductionDollars(winC)} win`);
      if (plC !== null && plC > 0) parts.push(`${formatDeductionDollars(plC)} place`);
      deductionBadge = parts.join(' · ');
    } else if (deductionStatus === 'none') {
      deductionBadge = 'No deductions';
    }

    const rawName = (entry.name || '').trim();
    const prevName = prev?.name || '';
    const bestName =
      rawName && !/^Runner #\d+$/i.test(rawName)
        ? rawName
        : prevName || rawName || `Runner #${rn}`;

    const cleanedJockey = cleanPersonLabel(entry.jockey);
    const cleanedTrainer = cleanPersonLabel(entry.trainer);

    byNum.set(rn, {
      runner_number: rn,
      name: bestName,
      barrier: typeof entry.barrier === 'number' && entry.barrier > 0 ? entry.barrier : prev?.barrier ?? null,
      jockey: cleanedJockey || prev?.jockey || '',
      trainer: cleanedTrainer || prev?.trainer || '',
      silk_url: (entry.silk_url || '').trim() || prev?.silk_url || '',
      silk_colours: (entry.silk_colours || '').trim() || prev?.silk_colours || '',
      winDeductionCents: winC,
      placeDeductionCents: plC,
      deductionSource: src,
      deductionStatus,
      scratchTimeLabel: timeLbl,
      deductionBadge,
    });
  };

  for (const sr of race.scored_runners || []) {
    if (sr.is_scratched) upsert(sr);
  }
  for (const scr of race.scratched_runners || []) {
    upsert(scr);
  }
  for (const num of race.scratched_numbers || []) {
    const rn = Number(num);
    if (Number.isFinite(rn) && rn > 0 && !byNum.has(rn)) {
      upsert({ runner_number: rn, name: `Runner #${rn}` });
    }
  }

  const runners = Array.from(byNum.values()).sort((a, b) => a.runner_number - b.runner_number);
  const totalWinDeductionCents = runners.reduce(
    (sum, r) => sum + (r.winDeductionCents !== null && r.winDeductionCents > 0 ? r.winDeductionCents : 0),
    0
  );
  const totalPlaceDeductionCents = runners.reduce(
    (sum, r) => sum + (r.placeDeductionCents !== null && r.placeDeductionCents > 0 ? r.placeDeductionCents : 0),
    0
  );
  const hasAnyOfficialDeduction = runners.some(
    (r) =>
      ((r.winDeductionCents !== null && r.winDeductionCents > 0) ||
        (r.placeDeductionCents !== null && r.placeDeductionCents > 0)) &&
      r.deductionSource === 'official'
  );
  const hasAnyAppliedDeduction = runners.some((r) => r.deductionStatus === 'applied');
  const hasAnyKnownZero = runners.some((r) => r.deductionStatus === 'none' || r.deductionStatus === 'pre_market');

  let headerChipText: string | null = null;
  let summaryText: string | null = null;
  if (runners.length > 0) {
    if (totalWinDeductionCents > 0 || totalPlaceDeductionCents > 0) {
      const dedParts: string[] = [];
      if (totalWinDeductionCents > 0) dedParts.push(`${formatDeductionDollars(totalWinDeductionCents)} win`);
      if (totalPlaceDeductionCents > 0) dedParts.push(`${formatDeductionDollars(totalPlaceDeductionCents)} place`);
      summaryText = `${runners.length} scratched · Total deductions: ${dedParts.join(' · ')}`;
      headerChipText =
        totalWinDeductionCents > 0
          ? `Deductions: ${formatDeductionDollars(totalWinDeductionCents)} win`
          : `Deductions: ${formatDeductionDollars(totalPlaceDeductionCents)} place`;
    } else if (hasAnyKnownZero) {
      summaryText = `${runners.length} scratched · No deductions applied`;
    } else {
      summaryText = `${runners.length} scratched`;
    }
  }

  return {
    runners,
    totalWinDeductionCents,
    totalPlaceDeductionCents,
    hasAnyOfficialDeduction,
    hasAnyAppliedDeduction,
    headerChipText,
    summaryText,
  };
}

export interface PodiumRow {
  position: number;
  /** True when 2+ runners share this finishing position in `race.results` */
  isDeadHeat: boolean;
  /** Total runners tied at this finishing position (1 when no tie) */
  deadHeatCount: number;
  /** Display badge such as `'1st'`, `'2nd ='`, `'4th ='` */
  positionLabel: string;
  runnerNumber: number;
  name: string;
  barrier: number;
  jockey: string;
  trainer: string;
  silkUrl?: string;
  /** Formatted margin (omitted if missing or bogus 0.0L on non-winners) */
  marginText: string | null;
  /** Official SP / Win dividend if stored, else live_win */
  winOdds: number | null;
  winOddsLabel: 'SP' | 'Win';
  /** Stored official place dividend ONLY (never fabricated!) */
  placeOdds: number | null;
  runner: ScoredRunner | null;
}

export interface TopPickOutcomeSummary {
  runnerNumber: number;
  name: string;
  position: number | null;
  isDeadHeat: boolean;
  label: string;
}

export interface RaceResultsPodiumData {
  podium: PodiumRow[];
  fullField: PodiumRow[];
  topPickOutcome: TopPickOutcomeSummary | null;
  /** Sorted distinct positions where 2+ runners tied (e.g. `[2]` or `[1, 4]`) */
  deadHeatPositions: number[];
  /** Human-readable header label such as `'Dead Heat for 2nd'` or `'Dead Heat for 1st & 4th'` */
  deadHeatSummary: string | null;
}

export function formatPositionMedal(pos: number): string {
  if (pos === 1) return '1st';
  if (pos === 2) return '2nd';
  if (pos === 3) return '3rd';
  return `${pos}th`;
}

/**
 * Extracts 1st–4th podium + optional 5+ full-field finishing order from stored `race.results`.
 * Never fabricates `0.0L` for non-winners or fake Place dividends when absent.
 */
export function extractRaceResultsPodium(race: RaceDoc): RaceResultsPodiumData {
  const results = Array.isArray(race.results) ? race.results : [];
  const runnerByNum = new Map<number, ScoredRunner>();
  for (const sr of race.scored_runners || []) {
    runnerByNum.set(sr.runner_number, sr);
  }

  const sorted = [...results]
    .filter((r) => typeof r.position === 'number' && r.position > 0 && r.runner_number > 0)
    .sort((a, b) => a.position - b.position || a.runner_number - b.runner_number);

  // Client-side Dead Heat detection directly from tied `position` values in `race.results`
  const positionCounts = new Map<number, number>();
  for (const r of sorted) {
    positionCounts.set(r.position, (positionCounts.get(r.position) || 0) + 1);
  }
  const deadHeatPositions = Array.from(positionCounts.entries())
    .filter(([, count]) => count >= 2)
    .map(([pos]) => pos)
    .sort((a, b) => a - b);
  const deadHeatSummary =
    deadHeatPositions.length > 0
      ? `Dead Heat for ${deadHeatPositions.map((p) => formatPositionMedal(p)).join(' & ')}`
      : null;

  const rows: PodiumRow[] = sorted.map((res) => {
    const matched = runnerByNum.get(res.runner_number) || null;
    const spRaw =
      race.final_sp_by_runner?.[String(res.runner_number)] ??
      race.final_sp_by_runner?.[res.runner_number as unknown as string];
    const placeRaw =
      res.place_dividend ??
      race.final_place_by_runner?.[String(res.runner_number)] ??
      race.final_place_by_runner?.[res.runner_number as unknown as string] ??
      race.final_place_sp_by_runner?.[String(res.runner_number)] ??
      race.final_place_sp_by_runner?.[res.runner_number as unknown as string];

    let winOdds: number | null = null;
    let winOddsLabel: 'SP' | 'Win' = 'Win';
    if (typeof res.win_dividend === 'number' && res.win_dividend > 1) {
      winOdds = res.win_dividend;
      winOddsLabel = 'SP';
    } else if (typeof spRaw === 'number' && spRaw > 1) {
      winOdds = spRaw;
      winOddsLabel = 'SP';
    } else if (matched && matched.live_win > 1) {
      winOdds = matched.live_win;
      winOddsLabel = 'Win';
    }

    const placeOdds = typeof placeRaw === 'number' && placeRaw > 1 ? placeRaw : null;
    const dhCount = positionCounts.get(res.position) || 1;
    const isDeadHeat = dhCount >= 2;
    const positionLabel = isDeadHeat ? `${formatPositionMedal(res.position)} =` : formatPositionMedal(res.position);

    return {
      position: res.position,
      isDeadHeat,
      deadHeatCount: dhCount,
      positionLabel,
      runnerNumber: res.runner_number,
      name: res.name || matched?.name || `Runner #${res.runner_number}`,
      barrier: res.barrier || matched?.barrier || 0,
      jockey: matched?.jockey || '',
      trainer: matched?.trainer || '',
      silkUrl: matched?.silk_url,
      marginText:
        res.position === 1 ? null : formatStartMargin(res.margin_length, res.position),
      winOdds,
      winOddsLabel,
      placeOdds,
      runner: matched,
    };
  });

  const podium = rows.filter((r) => r.position <= 4);
  const fullField = rows.filter((r) => r.position >= 5);

  let topPickOutcome: TopPickOutcomeSummary | null = null;
  const isNoOverlaySkipped = Boolean(
    race.win_selection?.skipped && race.win_selection?.skip_reason === 'no_qualifying_overlay'
  );
  const topNum = !isNoOverlaySkipped ? (race.win_selection?.runner_number ?? null) : null;
  const topName = race.win_selection?.name ?? '';
  if (topNum !== null && rows.length > 0) {
    const hit = rows.find((r) => r.runnerNumber === topNum);
    const pos = hit ? hit.position : null;
    const isDh = Boolean(hit?.isDeadHeat);
    const posLabel =
      pos !== null
        ? isDh
          ? `${formatPositionMedal(pos)} = (DH)`
          : formatPositionMedal(pos)
        : 'Unplaced';
    topPickOutcome = {
      runnerNumber: topNum,
      name: topName || hit?.name || '',
      position: pos,
      isDeadHeat: isDh,
      label: `Top Pick #${topNum} · ${posLabel}`,
    };
  }

  return { podium, fullField, topPickOutcome, deadHeatPositions, deadHeatSummary };
}
