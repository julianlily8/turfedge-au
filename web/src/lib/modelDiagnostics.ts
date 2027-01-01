import type { AuditFactor, RaceDoc, SettlementDoc, ShadowV1Settlement } from './types';
import { getSettlementModelVersion } from './profitability';
import { FACTOR_DEFINITIONS } from './localScorer23pt';
import {
  computeEquityXAxisTicks,
  computeNiceDollarAxis,
  formatShortTrackCode,
  type EquityPoint,
} from './resultsAnalytics';

const FACTOR_WEIGHT_MAP: Record<string, number> = (() => {
  const m: Record<string, number> = {};
  for (const def of FACTOR_DEFINITIONS) {
    m[def.key] = def.weight;
  }
  m.news_rss_intel = m.turf_press_intel ?? 2.93;
  m.injury_vet_history = m.injury_history ?? 2.93;
  return m;
})();

/** Canonical paired-race target for version significance & factor tuning across Model views. */
export const MODEL_SIGNIFICANCE_TARGET = 400;

function round1(n: number): number {
  const s = n < 0 ? -1 : 1;
  return (s * Math.round(Math.abs(n) * 10)) / 10 || 0;
}

/** Published 2026 Betfair Australia thoroughbred Market Base Rates: NSW/ACT 10%, other AU 8%, NZ/Intl 6%. */
export function getBetfairCommissionRate(state?: string | null): number {
  const st = (state || '').trim().toUpperCase();
  if (st === 'NSW' || st === 'ACT') return 0.1;
  if (!st || st === 'VIC' || st === 'QLD' || st === 'SA' || st === 'WA' || st === 'TAS' || st === 'NT') {
    return 0.08;
  }
  return 0.06;
}

function round2(n: number): number {
  const s = n < 0 ? -1 : 1;
  return (s * Math.round(Math.abs(n) * 100)) / 100 || 0;
}

function round3(n: number): number {
  const s = n < 0 ? -1 : 1;
  return (s * Math.round(Math.abs(n) * 1000)) / 1000 || 0;
}

function clampProb(p: number): number {
  return Math.max(0.001, Math.min(0.999, p));
}

function binaryLogLoss(p: number, y: 0 | 1): number {
  const pc = clampProb(p);
  return -(y * Math.log(pc) + (1 - y) * Math.log(1 - pc));
}

function binaryBrier(p: number, y: 0 | 1): number {
  const pc = clampProb(p);
  return (pc - y) * (pc - y);
}

export interface CalibrationBin {
  key: string;
  label: string;
  minProb: number;
  maxProb: number;
  midPct: number;
  count: number;
  wins: number;
  meanPredictedPct: number | null;
  actualWinPct: number | null;
  isLowSample: boolean;
}

export interface CalibrationReport {
  mode: 'top_picks' | 'all_runners';
  sampleCount: number;
  totalWins: number;
  ecePct: number | null;
  logLoss: number | null;
  brier: number | null;
  bins: CalibrationBin[];
}

const CALIBRATION_BUCKETS: { key: string; label: string; min: number; max: number; midPct: number }[] = [
  { key: '0-10', label: '0–10%', min: 0.0, max: 0.1, midPct: 5 },
  { key: '10-20', label: '10–20%', min: 0.1, max: 0.2, midPct: 15 },
  { key: '20-30', label: '20–30%', min: 0.2, max: 0.3, midPct: 25 },
  { key: '30-40', label: '30–40%', min: 0.3, max: 0.4, midPct: 35 },
  { key: '40+', label: '40%+', min: 0.4, max: 1.01, midPct: 50 },
];

export function computeCalibrationReport(
  settlements: SettlementDoc[],
  options: {
    mode: 'top_picks' | 'all_runners';
    auditRaces?: RaceDoc[];
  }
): CalibrationReport {
  const { mode, auditRaces = [] } = options;
  const raceById = new Map<string, RaceDoc>();
  for (const r of auditRaces) {
    if (r.race_id) raceById.set(r.race_id, r);
  }

  const pairs: { p: number; y: 0 | 1 }[] = [];

  if (mode === 'top_picks') {
    for (const s of settlements) {
      if (s.kind !== 'race') continue;
      const w = s.win_all;
      if (!w || w.void || w.scratched || w.skipped || w.stake <= 0) continue;
      const raceDoc = s.race_id ? raceById.get(s.race_id) : undefined;
      let p: number | null = null;
      if (raceDoc?.scored_runners) {
        const matched = raceDoc.scored_runners.find((r) => r.runner_number === w.runner_number);
        if (matched && typeof matched.probabilities?.win === 'number' && matched.probabilities.win > 0) {
          p = matched.probabilities.win;
        }
      }
      if (p === null && typeof w.rated_price === 'number' && w.rated_price > 1.0) {
        p = 1 / w.rated_price;
      }
      if (p !== null && Number.isFinite(p) && p > 0) {
        pairs.push({ p: clampProb(p), y: w.won ? 1 : 0 });
      }
    }
  } else {
    const settledIds = new Set(
      settlements.filter((s) => s.kind === 'race' && s.race_id).map((s) => s.race_id!)
    );
    for (const race of auditRaces) {
      if (!race.race_id) continue;
      if (settledIds.size > 0 && !settledIds.has(race.race_id)) continue;
      if (!race.results || race.results.length === 0) continue;
      const winnerNums = new Set(
        race.results.filter((res) => res.position === 1).map((res) => res.runner_number)
      );
      if (winnerNums.size === 0) continue;

      for (const sr of race.scored_runners || []) {
        if (sr.is_scratched) continue;
        let p: number | null = null;
        if (typeof sr.probabilities?.win === 'number' && sr.probabilities.win > 0) {
          p = sr.probabilities.win;
        } else if (typeof sr.rated_price === 'number' && sr.rated_price > 1.0 && sr.rated_price < 151) {
          p = 1 / sr.rated_price;
        }
        if (p !== null && Number.isFinite(p) && p > 0) {
          pairs.push({ p: clampProb(p), y: winnerNums.has(sr.runner_number) ? 1 : 0 });
        }
      }
    }
  }

  const buckets = CALIBRATION_BUCKETS.map((b) => ({
    ...b,
    count: 0,
    wins: 0,
    predSum: 0,
  }));

  let llSum = 0;
  let brierSum = 0;
  let totalWins = 0;

  for (const { p, y } of pairs) {
    llSum += binaryLogLoss(p, y);
    brierSum += binaryBrier(p, y);
    totalWins += y;

    const bucket =
      buckets.find((b) => p >= b.min && p < b.max) || buckets[buckets.length - 1];
    bucket.count += 1;
    bucket.wins += y;
    bucket.predSum += p;
  }

  const n = pairs.length;
  let eceAccum = 0;
  const bins: CalibrationBin[] = buckets.map((b) => {
    const meanPred = b.count > 0 ? b.predSum / b.count : null;
    const actualWin = b.count > 0 ? b.wins / b.count : null;
    if (n > 0 && b.count > 0 && meanPred !== null && actualWin !== null) {
      eceAccum += (b.count / n) * Math.abs(actualWin - meanPred);
    }
    return {
      key: b.key,
      label: b.label,
      minProb: b.min,
      maxProb: b.max,
      midPct: b.midPct,
      count: b.count,
      wins: b.wins,
      meanPredictedPct: meanPred !== null ? round1(meanPred * 100) : null,
      actualWinPct: actualWin !== null ? round1(actualWin * 100) : null,
      isLowSample: b.count < 10,
    };
  });

  return {
    mode,
    sampleCount: n,
    totalWins,
    ecePct: n > 0 ? round1(eceAccum * 100) : null,
    logLoss: n > 0 ? round3(llSum / n) : null,
    brier: n > 0 ? round3(brierSum / n) : null,
    bins,
  };
}

export interface StrategySideStats {
  bets: number;
  wins: number;
  strikeRatePct: number;
  staked: number;
  returned: number;
  netProfit: number;
  potPct: number;
  avgWinOdds: number | null;
}

export interface FlippedRaceRow {
  settlementId: string;
  raceId?: string;
  date: string;
  meetingSlug: string;
  meetingName: string;
  raceNumber: number;
  v12Runner: string;
  v12Odds: number;
  v12Won: boolean;
  v12Profit: number;
  legacyRunner: string;
  legacyOdds: number;
  legacyWon: boolean;
  legacyProfit: number;
  winnerSide: 'v1.2' | 'legacy' | 'neither';
}

export interface ShadowHeadToHeadReport {
  pairedCount: number;
  totalStakedCurrentCount: number;
  skippedByLegacyCount: number;
  allPaired: {
    v12: StrategySideStats;
    legacy: StrategySideStats;
  };
  agreed: {
    count: number;
    v12Ll: number | null;
    legacyLl: number | null;
    llDelta: number | null;
    v12Brier: number | null;
    legacyBrier: number | null;
    brierDelta: number | null;
  };
  flipped: {
    count: number;
    v12: StrategySideStats;
    legacy: StrategySideStats;
    races: FlippedRaceRow[];
  };
  dualCurve: EquityPoint[];
  bspComparison: {
    sampleCount: number;
    netProfit: number | null;
    potPct: number | null;
    estNetProfit: number | null;
    estNetPotPct: number | null;
  };
}

function finalizeSideStats(
  bets: number,
  wins: number,
  staked: number,
  returned: number,
  winOddsSum: number,
  winOddsCount: number
): StrategySideStats {
  const netProfit = round2(returned - staked);
  const potPct = staked > 0 ? round1((netProfit / staked) * 100) : 0;
  const strikeRatePct = bets > 0 ? round1((wins / bets) * 100) : 0;
  return {
    bets,
    wins,
    strikeRatePct,
    staked: round2(staked),
    returned: round2(returned),
    netProfit,
    potPct,
    avgWinOdds: winOddsCount > 0 ? round2(winOddsSum / winOddsCount) : null,
  };
}

function formatShortDate(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (Number.isNaN(dt.getTime())) return iso;
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${d} ${months[dt.getUTCMonth()]}`;
}

export function computeShadowHeadToHead(settlements: SettlementDoc[]): ShadowHeadToHeadReport {
  const ordered = settlements
    .filter((s) => s.kind === 'race' && getSettlementModelVersion(s) !== 'v1.0')
    .sort(
      (a, b) =>
        (a.date || '').localeCompare(b.date || '') ||
        (a.meeting_slug || '').localeCompare(b.meeting_slug || '') ||
        (a.race_number || 0) - (b.race_number || 0)
    );

  let allV12Bets = 0, allV12Wins = 0, allV12Staked = 0, allV12Ret = 0, allV12OddsSum = 0, allV12OddsN = 0;
  let allLegBets = 0, allLegWins = 0, allLegStaked = 0, allLegRet = 0, allLegOddsSum = 0, allLegOddsN = 0;

  let agCount = 0, agV12Ll = 0, agLegLl = 0, agV12Br = 0, agLegBr = 0;

  let flV12Bets = 0, flV12Wins = 0, flV12Staked = 0, flV12Ret = 0, flV12OddsSum = 0, flV12OddsN = 0;
  let flLegBets = 0, flLegWins = 0, flLegStaked = 0, flLegRet = 0, flLegOddsSum = 0, flLegOddsN = 0;

  let bspN = 0, bspStaked = 0, bspRet = 0, bspEstNetProfitSum = 0;
  let totalStakedCurrentCount = 0;
  let skippedByLegacyCount = 0;

  const flippedRaces: FlippedRaceRow[] = [];
  const dualCurve: EquityPoint[] = [];
  let v12Cum = 0;
  let legCum = 0;

  const uniqueDates = new Set(ordered.map((s) => s.date).filter(Boolean));
  const multiDay = uniqueDates.size > 1;

  for (const s of ordered) {
    const w = s.win_all;
    const sh = s.shadow_v1_0?.win_all;
    if (!w || w.void || w.scratched || w.skipped || w.stake <= 0) continue;
    totalStakedCurrentCount += 1;

    if (typeof w.betfair_bsp === 'number' && w.betfair_bsp > 1.0) {
      bspN += 1;
      bspStaked += w.stake;
      bspRet += w.won ? round2(w.stake * w.betfair_bsp) : 0;
      const commRate =
        typeof w.bsp_commission_rate === 'number' && Number.isFinite(w.bsp_commission_rate)
          ? w.bsp_commission_rate
          : getBetfairCommissionRate(s.state);
      const netProfitRow =
        typeof w.bsp_profit_net === 'number' && Number.isFinite(w.bsp_profit_net)
          ? w.bsp_profit_net
          : w.won
          ? round2((w.betfair_bsp - 1) * w.stake * (1 - commRate))
          : round2(-w.stake);
      bspEstNetProfitSum = round2(bspEstNetProfitSum + netProfitRow);
    }

    if (!sh || sh.void || sh.scratched || sh.skipped || sh.stake <= 0) {
      if (sh && sh.skipped) skippedByLegacyCount += 1;
      continue;
    }

    const v12Odds = w.settled_odds || w.tote_sp || w.live_price || 0;
    const legOdds = sh.settled_odds || sh.tote_sp || sh.live_price || 0;

    allV12Bets += 1;
    allV12Staked += w.stake;
    allV12Ret += w.return;
    if (w.won) {
      allV12Wins += 1;
      if (v12Odds > 1) { allV12OddsSum += v12Odds; allV12OddsN += 1; }
    }

    allLegBets += 1;
    allLegStaked += sh.stake;
    allLegRet += sh.return;
    if (sh.won) {
      allLegWins += 1;
      if (legOdds > 1) { allLegOddsSum += legOdds; allLegOddsN += 1; }
    }

    v12Cum = round2(v12Cum + w.profit);
    legCum = round2(legCum + sh.profit);

    const trackCode = formatShortTrackCode(s.meeting_name);
    dualCurve.push({
      index: dualCurve.length + 1,
      settlementId: s.settlement_id,
      date: s.date,
      shortLabel: multiDay ? formatShortDate(s.date) : `${trackCode ? `${trackCode} ` : ''}R${s.race_number ?? ''}`,
      raceLabel: `${s.meeting_name} R${s.race_number ?? ''}`,
      pickLabel: `#${w.runner_number} ${w.runner_name}`,
      odds: v12Odds,
      outcome: w.won ? 'W' : 'L',
      raceProfit: round2(w.profit),
      cumProfit: v12Cum,
      legacyRaceProfit: round2(sh.profit),
      legacyCumProfit: legCum,
    });

    if (w.runner_number === sh.runner_number) {
      if (
        typeof w.rated_price === 'number' &&
        w.rated_price > 1.0 &&
        typeof sh.rated_price === 'number' &&
        sh.rated_price > 1.0
      ) {
        const y: 0 | 1 = w.won ? 1 : 0;
        const pV = 1 / w.rated_price;
        const pL = 1 / sh.rated_price;
        agV12Ll += binaryLogLoss(pV, y);
        agLegLl += binaryLogLoss(pL, y);
        agV12Br += binaryBrier(pV, y);
        agLegBr += binaryBrier(pL, y);
        agCount += 1;
      }
    } else {
      flV12Bets += 1;
      flV12Staked += w.stake;
      flV12Ret += w.return;
      if (w.won) {
        flV12Wins += 1;
        if (v12Odds > 1) { flV12OddsSum += v12Odds; flV12OddsN += 1; }
      }
      flLegBets += 1;
      flLegStaked += sh.stake;
      flLegRet += sh.return;
      if (sh.won) {
        flLegWins += 1;
        if (legOdds > 1) { flLegOddsSum += legOdds; flLegOddsN += 1; }
      }

      flippedRaces.push({
        settlementId: s.settlement_id,
        raceId: s.race_id,
        date: s.date,
        meetingSlug: s.meeting_slug,
        meetingName: s.meeting_name,
        raceNumber: s.race_number || 0,
        v12Runner: `#${w.runner_number} ${w.runner_name}`,
        v12Odds,
        v12Won: w.won,
        v12Profit: round2(w.profit),
        legacyRunner: `#${sh.runner_number} ${sh.runner_name}`,
        legacyOdds: legOdds,
        legacyWon: sh.won,
        legacyProfit: round2(sh.profit),
        winnerSide: w.won ? 'v1.2' : sh.won ? 'legacy' : 'neither',
      });
    }
  }

  const bspNet = bspN > 0 ? round2(bspRet - bspStaked) : null;
  const bspPot = bspN > 0 && bspStaked > 0 && bspNet !== null ? round1((bspNet / bspStaked) * 100) : null;
  const bspEstNet = bspN > 0 ? round2(bspEstNetProfitSum) : null;
  const bspEstNetPot =
    bspN > 0 && bspStaked > 0 && bspEstNet !== null ? round1((bspEstNet / bspStaked) * 100) : null;

  return {
    pairedCount: allV12Bets,
    totalStakedCurrentCount,
    skippedByLegacyCount,
    allPaired: {
      v12: finalizeSideStats(allV12Bets, allV12Wins, allV12Staked, allV12Ret, allV12OddsSum, allV12OddsN),
      legacy: finalizeSideStats(allLegBets, allLegWins, allLegStaked, allLegRet, allLegOddsSum, allLegOddsN),
    },
    agreed: {
      count: agCount,
      v12Ll: agCount > 0 ? round3(agV12Ll / agCount) : null,
      legacyLl: agCount > 0 ? round3(agLegLl / agCount) : null,
      llDelta: agCount > 0 ? round3((agV12Ll - agLegLl) / agCount) : null,
      v12Brier: agCount > 0 ? round3(agV12Br / agCount) : null,
      legacyBrier: agCount > 0 ? round3(agLegBr / agCount) : null,
      brierDelta: agCount > 0 ? round3((agV12Br - agLegBr) / agCount) : null,
    },
    flipped: {
      count: flV12Bets,
      v12: finalizeSideStats(flV12Bets, flV12Wins, flV12Staked, flV12Ret, flV12OddsSum, flV12OddsN),
      legacy: finalizeSideStats(flLegBets, flLegWins, flLegStaked, flLegRet, flLegOddsSum, flLegOddsN),
      races: flippedRaces.reverse(),
    },
    dualCurve,
    bspComparison: {
      sampleCount: bspN,
      netProfit: bspNet,
      potPct: bspPot,
      estNetProfit: bspEstNet,
      estNetPotPct: bspEstNetPot,
    },
  };
}

/**
 * Computes average winning odds for v1.2 and Legacy purely from the flipped-race rows.
 * Returns null for a side when it has 0 winners (or no valid >1.0 winning odds).
 */
export function computeFlippedAvgWinOdds(races: FlippedRaceRow[]): {
  v12AvgWinOdds: number | null;
  legacyAvgWinOdds: number | null;
} {
  let v12Sum = 0;
  let v12Count = 0;
  let legSum = 0;
  let legCount = 0;

  for (const r of races) {
    if (r.v12Won && typeof r.v12Odds === 'number' && Number.isFinite(r.v12Odds) && r.v12Odds > 1) {
      v12Sum += r.v12Odds;
      v12Count += 1;
    }
    if (
      r.legacyWon &&
      typeof r.legacyOdds === 'number' &&
      Number.isFinite(r.legacyOdds) &&
      r.legacyOdds > 1
    ) {
      legSum += r.legacyOdds;
      legCount += 1;
    }
  }

  return {
    v12AvgWinOdds: v12Count > 0 ? round2(v12Sum / v12Count) : null,
    legacyAvgWinOdds: legCount > 0 ? round2(legSum / legCount) : null,
  };
}

/**
 * Formats a compact plain-English summary of flipped wins + avg winning odds so users can
 * immediately see why a side with more flipped wins can still trail in flat-stake P/L.
 */
export function formatFlippedOddsSummary(
  v12Wins: number,
  v12AvgWinOdds: number | null,
  legacyWins: number,
  legacyAvgWinOdds: number | null,
  activeLabel: string = 'v2.0'
): string {
  const activePart =
    v12Wins > 0 && v12AvgWinOdds !== null
      ? `${activeLabel}: ${v12Wins}W (avg $${v12AvgWinOdds.toFixed(2)})`
      : `${activeLabel}: ${v12Wins}W`;
  const legPart =
    legacyWins > 0 && legacyAvgWinOdds !== null
      ? `Leg: ${legacyWins}W (avg $${legacyAvgWinOdds.toFixed(2)})`
      : `Leg: ${legacyWins}W`;
  return `${activePart} · ${legPart}`;
}

/**
 * Returns true when a settlement carries a genuinely populated `shadow_v1_0` backup record —
 * including races where v1.0 legitimately skipped an odds-on (< $1.50) pick (`win_all: null`
 * with `win_skipped_reason`). Rejects missing/null or empty `{}` objects.
 */
export function hasSavedShadowBackup(shadow?: ShadowV1Settlement | null): boolean {
  if (!shadow || typeof shadow !== 'object') return false;
  if (shadow.win_all && typeof shadow.win_all === 'object') return true;
  if (typeof shadow.win_skipped_reason === 'string' && shadow.win_skipped_reason.trim().length > 0) {
    return true;
  }
  if (typeof shadow.top_runner_number === 'number' && shadow.top_runner_number > 0) {
    return true;
  }
  if (
    shadow.quinella ||
    shadow.exacta ||
    shadow.trifecta ||
    shadow.first4 ||
    shadow.quaddie ||
    shadow.early_quaddie ||
    shadow.place_all ||
    shadow.each_way
  ) {
    return true;
  }
  if (Array.isArray(shadow.running_doubles) && shadow.running_doubles.length > 0) {
    return true;
  }
  return false;
}

export const FACTOR_LABELS: Record<string, string> = {
  weather_ground: 'Weather & Ground',
  rail_placement: 'Rail Placement',
  wind_impact: 'Wind Impact',
  current_meeting_bias: 'Current Meeting Bias',
  historical_track_bias: 'Historical Track Bias',
  barrier_geometry: 'Barrier Geometry',
  adjusted_sectionals: 'Adjusted Sectionals',
  recent_trials: 'Recent Trials & Jumpouts',
  speedmap_pace: 'Speedmap & Pace',
  days_since_run: 'Days Since Run',
  gear_changes: 'Gear Changes',
  weight_claims: 'Weight & Claims',
  jockey_form: 'Jockey Form',
  jockey_horse_affinity: 'Jockey–Horse Affinity',
  jockey_course_record: 'Jockey Course Record',
  trainer_form: 'Jockey–Trainer Combo',
  class_track_distance: 'Class, Track & Distance',
  target_race_prep: 'Target Race Prep',
  pedigree_suitability: 'Pedigree Suitability',
  injury_vet_history: 'Vet & Injury History',
  injury_history: 'Injury History',
  stewards_comments: 'Stewards Comments',
  trainer_jockey_commentary: 'Stable Commentary',
  youtube_transcripts: 'Podcast & Video Intel',
  news_rss_intel: 'Turf Press Intel',
  turf_press_intel: 'Turf Press Intel',
  market_fluc: 'Market Fluctuations',
};

export function normalizeFactorLabel(key: string, explicitLabel?: string): string {
  if (FACTOR_LABELS[key]) return FACTOR_LABELS[key];
  const src = (explicitLabel && !explicitLabel.includes('_') ? explicitLabel : key.replace(/_/g, ' ')).trim();
  return src
    .split(/\s+/)
    .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : ''))
    .join(' ');
}

function fmtWholeSignedDollars(val: number): string {
  const rounded = Math.round(val);
  if (rounded > 0) return `+$${rounded}`;
  if (rounded < 0) return `-$${Math.abs(rounded)}`;
  return '$0';
}

/**
 * Generates a concise 1-sentence plain-English Verdict Banner for the Model tab
 * directly from real shadow head-to-head counts.
 */
export function buildModelVerdictSentence(shadow: ShadowHeadToHeadReport): string {
  if (shadow.pairedCount === 0) {
    return 'No paired live vs. old-version races have settled in this scope yet — check back after the next card finishes.';
  }

  const v12Net = shadow.allPaired.v12.netProfit;
  const legNet = shadow.allPaired.legacy.netProfit;
  const diff = round2(v12Net - legNet);
  const absDollars = Math.round(Math.abs(diff));
  const pairBracket = `(${fmtWholeSignedDollars(v12Net)} vs. ${fmtWholeSignedDollars(legNet)})`;

  let comparisonClause: string;
  if (Math.abs(diff) < 0.5) {
    comparisonClause = `the new model is level with the old one ${pairBracket}`;
  } else if (v12Net < 0 && legNet < 0) {
    comparisonClause =
      diff > 0
        ? `the new model is losing $${absDollars} less than the old one ${pairBracket}`
        : `the new model is losing $${absDollars} more than the old one ${pairBracket}`;
  } else if (diff > 0) {
    comparisonClause = `the new model is $${absDollars} ahead of the old one ${pairBracket}`;
  } else {
    comparisonClause = `the new model is $${absDollars} behind the old one ${pairBracket}`;
  }

  const flippedClause =
    shadow.flipped.count > 0
      ? ` — winning ${shadow.flipped.v12.wins} of ${shadow.flipped.count} ${
          shadow.flipped.count === 1 ? 'race' : 'races'
        } where they disagreed (vs. ${shadow.flipped.legacy.wins} of ${shadow.flipped.count})`
      : ' — with both versions agreeing on every race so far';

  const sampleTail =
    shadow.pairedCount < MODEL_SIGNIFICANCE_TARGET
      ? ` Early days (aim for ${MODEL_SIGNIFICANCE_TARGET}+ races).`
      : ' Sample is now large enough for a solid version check.';

  return `Across ${shadow.pairedCount} paired ${
    shadow.pairedCount === 1 ? 'race' : 'races'
  }, ${comparisonClause}${flippedClause}.${sampleTail}`;
}

export interface FactorHealthRow {
  key: string;
  label: string;
  weight: number;
  isZeroed: boolean;
  totalEvaluated: number;
  populatedCount: number;
  coveragePct: number;
  meanScore: number | null;
  stdDev: number | null;
  isConstant: boolean;
  highCount: number;
  highWinRatePct: number | null;
  lowCount: number;
  lowWinRatePct: number | null;
  winRateDeltaPp: number | null;
  splitMethod: 'fixed_6' | 'median' | 'none';
  splitThreshold: number | null;
  isLowSample: boolean;
}

export interface FactorHealthReport {
  source: 'full_field' | 'top_picks';
  evaluatedEntities: number;
  factors: FactorHealthRow[];
}

export function computeFactorHealth(
  settlements: SettlementDoc[],
  auditRaces: RaceDoc[] = []
): FactorHealthReport {
  type Acc = {
    label: string;
    total: number;
    pop: number;
    entries: { score: number; won: 0 | 1 }[];
    hiN: number;
    hiW: number;
    loN: number;
    loW: number;
  };

  const map = new Map<string, Acc>();
  const ensure = (key: string, label?: string): Acc => {
    let a = map.get(key);
    if (!a) {
      a = {
        label: normalizeFactorLabel(key, label),
        total: 0,
        pop: 0,
        entries: [],
        hiN: 0,
        hiW: 0,
        loN: 0,
        loW: 0,
      };
      map.set(key, a);
    }
    return a;
  };

  // Prefer full-field locked_audit_23pt / audit_23pt if auditRaces are loaded with results & audits
  const settledIds = new Set(
    settlements.filter((s) => s.kind === 'race' && s.race_id).map((s) => s.race_id!)
  );
  const fullFieldRaces = auditRaces.filter(
    (r) =>
      r.race_id &&
      (settledIds.size === 0 || settledIds.has(r.race_id)) &&
      Array.isArray(r.results) &&
      r.results.length > 0 &&
      r.scored_runners?.some((sr) => (sr.locked_audit_23pt?.length || sr.audit_23pt?.length || 0) > 0)
  );

  let source: 'full_field' | 'top_picks' = 'top_picks';
  let evaluatedEntities = 0;

  if (fullFieldRaces.length > 0) {
    source = 'full_field';
    for (const race of fullFieldRaces) {
      const winners = new Set(
        (race.results || []).filter((res) => res.position === 1).map((res) => res.runner_number)
      );
      for (const sr of race.scored_runners || []) {
        if (sr.is_scratched) continue;
        const factors: AuditFactor[] =
          sr.locked_audit_23pt && sr.locked_audit_23pt.length > 0
            ? sr.locked_audit_23pt
            : sr.audit_23pt || [];
        if (factors.length === 0) continue;
        evaluatedEntities += 1;
        const won = winners.has(sr.runner_number) ? 1 : 0;

        for (const f of factors) {
          const acc = ensure(f.key, FACTOR_LABELS[f.key] || f.label);
          acc.total += 1;
          const isPop = Boolean(f.populated ?? f.has_data);
          if (isPop && typeof f.score === 'number' && Number.isFinite(f.score)) {
            acc.pop += 1;
            acc.entries.push({ score: f.score, won });
            if (f.score >= 6.0) {
              acc.hiN += 1;
              acc.hiW += won;
            } else {
              acc.loN += 1;
              acc.loW += won;
            }
          }
        }
      }
    }
  } else {
    // Zero-extra-read path: read top_runner_factor_scores & top_runner_factor_populated straight from Settlements!
    for (const s of settlements) {
      if (s.kind !== 'race') continue;
      const w = s.win_all;
      if (!w || w.void || w.scratched || w.skipped || w.stake <= 0) continue;
      const scores = s.top_runner_factor_scores;
      const popMap = s.top_runner_factor_populated;
      if (!scores && !popMap) continue;
      evaluatedEntities += 1;
      const won = w.won ? 1 : 0;

      const keys = new Set<string>([
        ...Object.keys(scores || {}),
        ...Object.keys(popMap || {}),
      ]);
      for (const key of keys) {
        const acc = ensure(key);
        acc.total += 1;
        const sc = scores?.[key];
        const isPop = popMap ? Boolean(popMap[key]) : typeof sc === 'number' && sc !== 5.0;
        if (isPop && typeof sc === 'number' && Number.isFinite(sc)) {
          acc.pop += 1;
          acc.entries.push({ score: sc, won });
          if (sc >= 6.0) {
            acc.hiN += 1;
            acc.hiW += won;
          } else {
            acc.loN += 1;
            acc.loW += won;
          }
        }
      }
    }
  }

  const factors: FactorHealthRow[] = Array.from(map.entries()).map(([key, acc]) => {
    const coveragePct = acc.total > 0 ? round1((acc.pop / acc.total) * 100) : 0;
    const scores = acc.entries.map((e) => e.score);
    let meanScore: number | null = null;
    let stdDev: number | null = null;
    if (scores.length > 0) {
      const mean = scores.reduce((s, v) => s + v, 0) / scores.length;
      const variance = scores.reduce((s, v) => s + (v - mean) * (v - mean), 0) / scores.length;
      meanScore = round2(mean);
      stdDev = round2(Math.sqrt(variance));
    }
    const weight = FACTOR_WEIGHT_MAP[key] ?? 0;
    const isZeroed = weight === 0;
    const isConstant = acc.pop >= 2 && stdDev !== null && stdDev < 0.05;

    let highCount = acc.hiN;
    let lowCount = acc.loN;
    let highWinRatePct = acc.hiN >= 3 ? round1((acc.hiW / acc.hiN) * 100) : null;
    let lowWinRatePct = acc.loN >= 3 ? round1((acc.loW / acc.loN) * 100) : null;
    let splitMethod: 'fixed_6' | 'median' | 'none' =
      highWinRatePct !== null && lowWinRatePct !== null ? 'fixed_6' : 'none';
    let splitThreshold: number | null = splitMethod === 'fixed_6' ? 6.0 : null;

    // Adaptive median-split fallback when fixed 6.0 lacks >= 3 picks on either side (e.g., clustered intercepts)
    if (splitMethod === 'none' && !isConstant && acc.entries.length >= 6) {
      const sortedScores = [...scores].sort((a, b) => a - b);
      const minScore = sortedScores[0];
      const maxScore = sortedScores[sortedScores.length - 1];
      if (maxScore - minScore > 1e-6) {
        const mid = Math.floor(sortedScores.length / 2);
        const median =
          sortedScores.length % 2 === 1
            ? sortedScores[mid]
            : (sortedScores[mid - 1] + sortedScores[mid]) / 2;

        const tryPartition = (strictAbove: boolean) => {
          let hN = 0;
          let hW = 0;
          let lN = 0;
          let lW = 0;
          for (const e of acc.entries) {
            const isHigh = strictAbove ? e.score > median : e.score >= median;
            if (isHigh) {
              hN += 1;
              hW += e.won;
            } else {
              lN += 1;
              lW += e.won;
            }
          }
          return { hN, hW, lN, lW };
        };

        let part = tryPartition(false);
        if (part.hN < 3 || part.lN < 3) {
          part = tryPartition(true);
        }
        if (part.hN >= 3 && part.lN >= 3) {
          highCount = part.hN;
          lowCount = part.lN;
          highWinRatePct = round1((part.hW / part.hN) * 100);
          lowWinRatePct = round1((part.lW / part.lN) * 100);
          splitMethod = 'median';
          splitThreshold = round2(median);
        }
      }
    }

    const winRateDeltaPp =
      highWinRatePct !== null && lowWinRatePct !== null
        ? round1(highWinRatePct - lowWinRatePct)
        : null;

    return {
      key,
      label: acc.label,
      weight,
      isZeroed,
      totalEvaluated: acc.total,
      populatedCount: acc.pop,
      coveragePct,
      meanScore,
      stdDev,
      isConstant,
      highCount,
      highWinRatePct,
      lowCount,
      lowWinRatePct,
      winRateDeltaPp,
      splitMethod,
      splitThreshold,
      isLowSample: acc.pop < 100,
    };
  });

  factors.sort(
    (a, b) =>
      Number(a.isZeroed) - Number(b.isZeroed) ||
      Number(b.isConstant) - Number(a.isConstant) ||
      b.coveragePct - a.coveragePct
  );

  return {
    source,
    evaluatedEntities,
    factors,
  };
}

export interface HygieneMetric {
  key: string;
  label: string;
  populated: number;
  total: number;
  pct: number | null;
  status: 'good' | 'warn' | 'pending' | 'deferred';
  note: string;
}

export interface ClvDiagnosticsSummary {
  spSampleCount: number;
  avgClvSpPct: number | null;
  positiveClvSpPct: number | null;
  bspSampleCount: number;
  avgClvBspPct: number | null;
  positiveClvBspPct: number | null;
  minutesToJumpSampleCount: number;
  avgMinutesToJump: number | null;
}

export interface DataHygieneReport {
  metrics: HygieneMetric[];
  versionCounts: { v20: number; v12: number; v11: number; v10: number };
  totalSettledRaces: number;
  stakedRacesCount: number;
  skippedVoidCount: number;
  clvSummary: ClvDiagnosticsSummary;
  auditRacesLoaded: boolean;
}

export function computeDataHygiene(
  settlements: SettlementDoc[],
  auditRaces: RaceDoc[] = []
): DataHygieneReport {
  const races = settlements.filter((s) => s.kind === 'race');
  const stakedRaces = races.filter(
    (s) => s.win_all && !s.win_all.void && !s.win_all.scratched && !s.win_all.skipped && s.win_all.stake > 0
  );
  const skippedVoidCount = Math.max(0, races.length - stakedRaces.length);

  let spCount = 0;
  let bspCount = 0;
  let shadowEligible = 0;
  let shadowPop = 0;
  let podcastPop = 0;
  let podcastTotal = 0;
  const versionCounts = { v20: 0, v12: 0, v11: 0, v10: 0 };

  let clvSpSum = 0;
  let clvSpN = 0;
  let clvSpPos = 0;
  let clvBspSum = 0;
  let clvBspN = 0;
  let clvBspPos = 0;
  let mtjSum = 0;
  let mtjN = 0;

  for (const s of races) {
    const v = getSettlementModelVersion(s);
    if (v === 'v2.0') versionCounts.v20 += 1;
    else if (v === 'v1.2') versionCounts.v12 += 1;
    else if (v === 'v1.1') versionCounts.v11 += 1;
    else versionCounts.v10 += 1;

    if (v !== 'v1.0') {
      shadowEligible += 1;
      if (hasSavedShadowBackup(s.shadow_v1_0)) shadowPop += 1;
    }

    if (s.top_runner_factor_populated && 'youtube_transcripts' in s.top_runner_factor_populated) {
      podcastTotal += 1;
      if (s.top_runner_factor_populated.youtube_transcripts) podcastPop += 1;
    }
  }

  for (const s of stakedRaces) {
    const w = s.win_all!;
    if (typeof w.tote_sp === 'number' && w.tote_sp > 1.0) spCount += 1;
    if (typeof w.betfair_bsp === 'number' && w.betfair_bsp > 1.0) bspCount += 1;

    let clvSp: number | null =
      typeof w.clv_sp_pct === 'number' && Number.isFinite(w.clv_sp_pct) ? w.clv_sp_pct : null;
    if (clvSp === null && typeof w.live_price === 'number' && w.live_price > 1 && typeof w.tote_sp === 'number' && w.tote_sp > 1) {
      clvSp = round2(((w.live_price / w.tote_sp) - 1) * 100);
    }
    if (clvSp !== null) {
      clvSpSum += clvSp;
      clvSpN += 1;
      if (clvSp > 0) clvSpPos += 1;
    }

    let clvBsp: number | null =
      typeof w.clv_bsp_pct === 'number' && Number.isFinite(w.clv_bsp_pct) ? w.clv_bsp_pct : null;
    if (clvBsp === null && typeof w.live_price === 'number' && w.live_price > 1 && typeof w.betfair_bsp === 'number' && w.betfair_bsp > 1) {
      clvBsp = round2(((w.live_price / w.betfair_bsp) - 1) * 100);
    }
    if (clvBsp !== null) {
      clvBspSum += clvBsp;
      clvBspN += 1;
      if (clvBsp > 0) clvBspPos += 1;
    }

    const mtj =
      typeof w.minutes_to_jump === 'number' && Number.isFinite(w.minutes_to_jump)
        ? w.minutes_to_jump
        : typeof s.minutes_to_jump === 'number' && Number.isFinite(s.minutes_to_jump)
        ? s.minutes_to_jump
        : null;
    if (mtj !== null && mtj >= 0) {
      mtjSum += mtj;
      mtjN += 1;
    }
  }

  const clvSummary: ClvDiagnosticsSummary = {
    spSampleCount: clvSpN,
    avgClvSpPct: clvSpN > 0 ? round2(clvSpSum / clvSpN) : null,
    positiveClvSpPct: clvSpN > 0 ? round1((clvSpPos / clvSpN) * 100) : null,
    bspSampleCount: clvBspN,
    avgClvBspPct: clvBspN > 0 ? round2(clvBspSum / clvBspN) : null,
    positiveClvBspPct: clvBspN > 0 ? round1((clvBspPos / clvBspN) * 100) : null,
    minutesToJumpSampleCount: mtjN,
    avgMinutesToJump: mtjN > 0 ? round1(mtjSum / mtjN) : null,
  };

  // Runner-level checks (#10 integrity & recent_history rollout) strictly scoped to the active cohort's races
  const inScopeRaceIds = new Set(races.map((s) => s.race_id || s.settlement_id).filter(Boolean));
  const scopedAuditRaces =
    inScopeRaceIds.size > 0
      ? auditRaces.filter((r) => inScopeRaceIds.has(r.race_id))
      : auditRaces;
  const auditRacesLoaded = auditRaces.length > 0;
  let activeRunners = 0;
  let recentHistoryPop = 0;
  let nonDebutantTotal = 0;
  let daysSinceRunValid = 0;
  let daysSinceRunAnomalies = 0;

  if (auditRacesLoaded) {
    for (const r of scopedAuditRaces) {
      for (const sr of r.scored_runners || []) {
        if (sr.is_scratched) continue;
        activeRunners += 1;
        if (Array.isArray(sr.recent_history) && sr.recent_history.length > 0) {
          recentHistoryPop += 1;
        }
        const formStr = (sr.last_twenty_starts || '').trim();
        const hasRaceDigits = /\d/.test(formStr);
        const isDebutant =
          sr.is_debutant === true ||
          sr.career_starts === 0 ||
          (!hasRaceDigits && sr.days_since_last_run == null && !sr.last_run_date);
        if (!isDebutant) {
          nonDebutantTotal += 1;
          const audList =
            sr.locked_audit_23pt && sr.locked_audit_23pt.length > 0
              ? sr.locked_audit_23pt
              : sr.audit_23pt || [];
          const d10Aud = audList.find((a) => a.key === 'days_since_run');
          const d10Reason = (d10Aud?.reason || '').toLowerCase();
          const hasStoredDays =
            typeof sr.days_since_last_run === 'number' &&
            Number.isFinite(sr.days_since_last_run);
          const isResuming = Boolean(
            (hasStoredDays && (sr.days_since_last_run as number) > 90) ||
              formStr.toLowerCase().endsWith('x')
          );
          const isMidPrepTrialOverwrite =
            d10Reason.includes('pre-race trial') && hasRaceDigits && !isResuming;
          const hasBadStoredDays =
            hasStoredDays &&
            ((sr.days_since_last_run as number) <= 0 || (sr.days_since_last_run as number) >= 1200);

          if (isMidPrepTrialOverwrite || hasBadStoredDays) {
            daysSinceRunAnomalies += 1;
          } else if (
            (hasStoredDays && (sr.days_since_last_run as number) > 0 && (sr.days_since_last_run as number) < 1200) ||
            Boolean(d10Aud && (d10Aud.populated ?? d10Aud.has_data))
          ) {
            daysSinceRunValid += 1;
          }
        }
      }
    }
  }

  const pct = (a: number, b: number) => (b > 0 ? round1((a / b) * 100) : 0);
  const spPct = pct(spCount, stakedRaces.length);
  const bspPct = pct(bspCount, stakedRaces.length);
  const shadowPct = pct(shadowPop, shadowEligible);
  const podPct = podcastTotal > 0 ? pct(podcastPop, podcastTotal) : null;
  const rhPct = auditRacesLoaded && activeRunners > 0 ? pct(recentHistoryPop, activeRunners) : null;
  const dsrPct = auditRacesLoaded && nonDebutantTotal > 0 ? pct(daysSinceRunValid, nonDebutantTotal) : null;

  const skippedNote = skippedVoidCount > 0 ? ` (${skippedVoidCount} skipped/void)` : '';

  const metrics: HygieneMetric[] = [
    {
      key: 'tote_sp',
      label: 'Official closing price',
      populated: spCount,
      total: stakedRaces.length,
      pct: stakedRaces.length > 0 ? spPct : null,
      status: spPct >= 90 ? 'good' : spPct >= 50 ? 'warn' : 'pending',
      note:
        spCount < stakedRaces.length
          ? `${stakedRaces.length - spCount} races awaiting final starting price${skippedNote}`
          : `Full official closing price coverage${skippedNote}`,
    },
    {
      key: 'shadow_v1_0',
      label: 'Old version backup saved',
      populated: shadowPop,
      total: shadowEligible,
      pct: shadowEligible > 0 ? shadowPct : null,
      status: shadowPct >= 95 ? 'good' : shadowPct >= 50 ? 'warn' : 'pending',
      note:
        shadowEligible > 0
          ? `${shadowPop}/${shadowEligible} live races paired with old version`
          : 'No live version races in scope',
    },
    {
      key: 'betfair_bsp',
      label:
        bspCount === 0
          ? 'Exchange starting price (archived)'
          : 'Exchange starting price (Betfair BSP)',
      populated: bspCount,
      total: stakedRaces.length,
      pct: stakedRaces.length > 0 ? bspPct : null,
      status: bspCount === 0 ? 'pending' : bspPct >= 90 ? 'good' : 'warn',
      note:
        bspCount === 0
          ? `Unavailable from cloud CI (archived · 0 / ${stakedRaces.length})`
          : `${bspCount}/${stakedRaces.length} races matched to Betfair exchange`,
    },
    {
      key: 'podcast_intel',
      label: '#23 Podcast / Video Intel',
      populated: podcastPop,
      total: podcastTotal,
      pct: podPct,
      status: podPct === null ? 'pending' : podPct >= 50 ? 'good' : 'pending',
      note:
        podcastTotal > 0
          ? `${podcastPop}/${podcastTotal} top picks with pre-race intel`
          : 'No factor flags on selected cohort',
    },
    {
      key: 'days_since_run',
      label: '#10 Days Since Run Integrity',
      populated: daysSinceRunValid,
      total: nonDebutantTotal,
      pct: dsrPct,
      status: !auditRacesLoaded
        ? 'deferred'
        : daysSinceRunAnomalies > 0
        ? 'warn'
        : (dsrPct ?? 0) >= 85
        ? 'good'
        : 'warn',
      note: !auditRacesLoaded
        ? 'Load Full-Field Audit to check runner-level #10 dates'
        : daysSinceRunAnomalies > 0
        ? `${daysSinceRunValid}/${nonDebutantTotal} valid · ${daysSinceRunAnomalies} trial-overwrite or stale anomalies`
        : `${daysSinceRunValid}/${nonDebutantTotal} non-debutants valid in scope`,
    },
    {
      key: 'recent_history',
      label: 'Recent History Rollout',
      populated: recentHistoryPop,
      total: activeRunners,
      pct: rhPct,
      status: !auditRacesLoaded
        ? 'deferred'
        : (rhPct ?? 0) >= 80
        ? 'good'
        : 'pending',
      note: !auditRacesLoaded
        ? 'Load Full-Field Audit to inspect rollout %'
        : recentHistoryPop === 0
        ? 'Pending pipeline recent-history backfill (0%)'
        : `${recentHistoryPop}/${activeRunners} runners in scope populated`,
    },
  ];

  return {
    metrics,
    versionCounts,
    totalSettledRaces: races.length,
    stakedRacesCount: stakedRaces.length,
    skippedVoidCount,
    clvSummary,
    auditRacesLoaded,
  };
}

export { computeEquityXAxisTicks, computeNiceDollarAxis };
