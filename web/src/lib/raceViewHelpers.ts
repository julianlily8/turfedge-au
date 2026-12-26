import type { RaceDoc, ScoredRunner } from './types';
import type { RunnerNoVigEdge } from './modelMetrics';
import { formatStartMargin } from './recentStarts';

export type RunnerSortMode = 'rating' | 'number' | 'market' | 'edge';

export interface PartitionedRunners {
  active: ScoredRunner[];
  scratched: ScoredRunner[];
  /** Lowest-priced active runner (live_win > 1.0); tie-breaks by win prob desc then runner_number asc */
  favRunnerNumber: number | null;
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

  // Market favourite: shortest live_win > 1.0 among active runners
  let favRunnerNumber: number | null = null;
  let bestOdds = Number.POSITIVE_INFINITY;
  let bestProb = -1;
  for (const r of activeRaw) {
    if (typeof r.live_win !== 'number' || r.live_win <= 1.0) continue;
    const p = winProbOf(r);
    if (
      r.live_win < bestOdds - 1e-6 ||
      (Math.abs(r.live_win - bestOdds) <= 1e-6 &&
        (p > bestProb + 1e-6 ||
          (Math.abs(p - bestProb) <= 1e-6 &&
            (favRunnerNumber === null || r.runner_number < favRunnerNumber))))
    ) {
      bestOdds = r.live_win;
      bestProb = p;
      favRunnerNumber = r.runner_number;
    }
  }

  const active = [...activeRaw].sort((a, b) => {
    if (sortMode === 'number') {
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

  return { active, scratched, favRunnerNumber };
}

export interface NormalizedScratchedRunner {
  runner_number: number;
  name: string;
  barrier: number | null;
  jockey: string;
  trainer: string;
  silk_url: string;
  winDeductionCents: number | null;
  placeDeductionCents: number | null;
  deductionSource: 'official' | 'estimated' | null;
  scratchTimeLabel: string | null;
  /** Compact per-horse deduction text (e.g. "19c/$ win ded.", "0c/$ early scr.", or null when unavailable) */
  deductionBadge: string | null;
}

export interface RaceScratchingsSummary {
  runners: NormalizedScratchedRunner[];
  totalWinDeductionCents: number;
  hasAnyOfficialDeduction: boolean;
  /** Header summary text (e.g. "2 scratched · Total win deduction: 19c/$" or "2 scratched") */
  summaryText: string | null;
}

function formatScratchTimeSydney(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  try {
    return new Intl.DateTimeFormat('en-AU', {
      timeZone: 'Australia/Sydney',
      hour: 'numeric',
      minute: '2-digit',
      hour12: true,
    })
      .format(d)
      .replace(/\s+/g, ' ')
      .toUpperCase();
  } catch {
    return null;
  }
}

/**
 * Merges scratched runners cleanly across `race.scratched_runners[]`, `race.scored_runners[]`
 * (where `is_scratched === true`), and legacy `race.scratched_numbers[]` without duplicating
 * runner numbers or fabricating official deduction figures.
 */
export function buildScratchedRunnersSummary(race?: RaceDoc | null): RaceScratchingsSummary {
  if (!race) {
    return { runners: [], totalWinDeductionCents: 0, hasAnyOfficialDeduction: false, summaryText: null };
  }

  const byNum = new Map<number, NormalizedScratchedRunner>();

  const upsert = (entry: {
    runner_number: number;
    name?: string;
    barrier?: number | null;
    jockey?: string;
    trainer?: string;
    silk_url?: string;
    win_deduction_cents?: number | null;
    place_deduction_cents?: number | null;
    deduction_source?: 'official' | 'estimated' | null;
    scratch_time_utc?: string | null;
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
    const timeLbl = formatScratchTimeSydney(entry.scratch_time_utc) ?? prev?.scratchTimeLabel ?? null;
    const prefix = src === 'estimated' ? 'est. ' : '';
    let deductionBadge: string | null = null;
    if (winC !== null && winC > 0) {
      const plBit = plC !== null && plC > 0 ? ` · ${plC}c/$ pl.` : '';
      deductionBadge = `${prefix}${winC}c/$ win ded.${plBit}`;
    } else if (winC === 0) {
      deductionBadge = '0c/$ · early scr.';
    }

    const rawName = (entry.name || '').trim();
    const prevName = prev?.name || '';
    const bestName =
      rawName && !/^Runner #\d+$/i.test(rawName)
        ? rawName
        : prevName || rawName || `Runner #${rn}`;

    byNum.set(rn, {
      runner_number: rn,
      name: bestName,
      barrier: typeof entry.barrier === 'number' && entry.barrier > 0 ? entry.barrier : prev?.barrier ?? null,
      jockey: (entry.jockey || '').trim() && entry.jockey !== 'Unknown' ? entry.jockey!.trim() : prev?.jockey || '',
      trainer: (entry.trainer || '').trim() || prev?.trainer || '',
      silk_url: (entry.silk_url || '').trim() || prev?.silk_url || '',
      winDeductionCents: winC,
      placeDeductionCents: plC,
      deductionSource: src,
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
  const hasAnyOfficialDeduction = runners.some(
    (r) => r.winDeductionCents !== null && r.winDeductionCents > 0 && r.deductionSource === 'official'
  );

  let summaryText: string | null = null;
  if (runners.length > 0) {
    if (totalWinDeductionCents > 0) {
      summaryText = `${runners.length} scratched · Total win deduction: ${totalWinDeductionCents}c/$`;
    } else {
      summaryText = `${runners.length} scratched`;
    }
  }

  return {
    runners,
    totalWinDeductionCents,
    hasAnyOfficialDeduction,
    summaryText,
  };
}

export interface PodiumRow {
  position: number;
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
  label: string;
}

export interface RaceResultsPodiumData {
  podium: PodiumRow[];
  fullField: PodiumRow[];
  topPickOutcome: TopPickOutcomeSummary | null;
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

  const rows: PodiumRow[] = sorted.map((res) => {
    const matched = runnerByNum.get(res.runner_number) || null;
    const spRaw =
      race.final_sp_by_runner?.[String(res.runner_number)] ??
      race.final_sp_by_runner?.[res.runner_number as unknown as string];
    const placeRaw =
      res.place_dividend ??
      race.final_place_by_runner?.[String(res.runner_number)] ??
      race.final_place_by_runner?.[res.runner_number as unknown as string];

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

    return {
      position: res.position,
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
  const topNum = race.win_selection?.runner_number ?? null;
  const topName = race.win_selection?.name ?? '';
  if (topNum !== null && rows.length > 0) {
    const hit = rows.find((r) => r.runnerNumber === topNum);
    const pos = hit ? hit.position : null;
    const posLabel = pos !== null ? formatPositionMedal(pos) : 'Unplaced';
    topPickOutcome = {
      runnerNumber: topNum,
      name: topName || hit?.name || '',
      position: pos,
      label: `Top Pick #${topNum} · ${posLabel}`,
    };
  }

  return { podium, fullField, topPickOutcome };
}
