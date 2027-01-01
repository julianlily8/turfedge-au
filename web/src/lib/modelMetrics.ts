import type { RaceDoc, ScoredRunner, SettlementDoc } from './types';
import { getSettlementModelVersion } from './profitability';

/** Minimum edge vs. 100% no-vig fair market (%) to show a quiet Model Lean indicator */
export const MODEL_LEAN_MIN_EDGE_PCT = 2.0;
/** Minimum 100% no-vig fair market probability (<= $100 fair) to avoid micro-probability rounding noise */
export const MODEL_LEAN_MIN_NO_VIG_PROB = 0.01;

export interface RunnerNoVigEdge {
  runnerNumber: number;
  pNoVig: number;
  fairOdds: number;
  pModel: number;
  edgePct: number;
  /** True Betting EV against live bookmaker odds: (pModel * live_win - 1) * 100 */
  trueEvPct: number;
  isPositiveEv: boolean;
  probDiffPp: number;
  overroundPct: number;
  isModelLean: boolean;
}

/**
 * Computes exact multiplicative 100% no-vig market probabilities (identical to pipeline/src/engine/pricing.py)
 * and compares them strictly against each runner's unclipped `probabilities.win` (never the capped $151 rated_price).
 */
export function computeRaceNoVigEdges(runners: ScoredRunner[] = []): Map<number, RunnerNoVigEdge> {
  const result = new Map<number, RunnerNoVigEdge>();
  const active = runners.filter((r) => !r.is_scratched && typeof r.live_win === 'number' && r.live_win > 1.0);
  if (active.length === 0) return result;

  const overround = active.reduce((acc, r) => acc + 1 / r.live_win, 0);
  if (overround <= 0) return result;

  const overroundPct = Math.round(overround * 1000) / 10;

  for (const r of active) {
    const pNoVig = 1 / r.live_win / overround;
    if (pNoVig <= 0) continue;

    // Strictly use unclipped probabilities.win whenever present (immune to the $151 rated_price cap)
    let pModel: number | null = null;
    if (typeof r.probabilities?.win === 'number' && r.probabilities.win > 0) {
      pModel = r.probabilities.win;
    } else if (typeof r.rated_price === 'number' && r.rated_price > 1.0 && r.rated_price < 151.0) {
      pModel = 1 / r.rated_price;
    }
    if (pModel === null || pModel <= 0) continue;

    const fairOdds = Math.round((1 / pNoVig) * 100) / 100;
    const edgePct = Math.round(((pModel / pNoVig) - 1) * 1000) / 10;
    const trueEvPct = Math.round(((pModel * r.live_win) - 1) * 1000) / 10;
    const isPositiveEv = trueEvPct > 0;
    const probDiffPp = Math.round((pModel - pNoVig) * 1000) / 10;
    const isModelLean =
      pNoVig >= MODEL_LEAN_MIN_NO_VIG_PROB && edgePct >= MODEL_LEAN_MIN_EDGE_PCT;

    result.set(r.runner_number, {
      runnerNumber: r.runner_number,
      pNoVig,
      fairOdds,
      pModel,
      edgePct,
      trueEvPct,
      isPositiveEv,
      probDiffPp,
      overroundPct,
      isModelLean,
    });
  }

  return result;
}

export interface ClvAndCalibrationSummary {
  /** Closing Line Value against official Closing SP (tote_sp) */
  clvSampleCount: number;
  meanClvPct: number | null;
  beatCloseCount: number;
  beatClosePct: number | null;
  /** Optional full-field 100% no-vig SP CLV when auditRaces with final_sp_by_runner are available */
  noVigClvSampleCount: number;
  meanNoVigClvPct: number | null;
  /** Top-pick win probability calibration (Log-Loss & Brier Score) */
  calibrationSampleCount: number;
  logLoss: number | null;
  brier: number | null;
  /** Paired Legacy (shadow_v1_0) comparison on identical races (negative delta = lower error = better) */
  pairedShadowCount: number;
  shadowLogLoss: number | null;
  shadowBrier: number | null;
  logLossDelta: number | null;
  brierDelta: number | null;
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

/**
 * Computes CLV vs. Closing SP and Log-Loss / Brier calibration directly from settled records
 * (zero extra Firestore reads required), optionally enriching with full-field no-vig SP CLV
 * and exact unclipped `probabilities.win` if `auditRaces` have been loaded.
 */
export function computeClvAndCalibration(
  settlements: SettlementDoc[],
  options: {
    compareShadow?: boolean;
    auditRaces?: RaceDoc[];
  } = {}
): ClvAndCalibrationSummary {
  const { compareShadow = false, auditRaces = [] } = options;

  const raceById = new Map<string, RaceDoc>();
  for (const r of auditRaces) {
    if (r.race_id) raceById.set(r.race_id, r);
  }

  let clvSum = 0;
  let clvSampleCount = 0;
  let beatCloseCount = 0;

  let noVigClvSum = 0;
  let noVigClvSampleCount = 0;

  let llSum = 0;
  let brierSum = 0;
  let calibrationSampleCount = 0;

  let pairedActiveLlSum = 0;
  let pairedActiveBrierSum = 0;
  let pairedShadowLlSum = 0;
  let pairedShadowBrierSum = 0;
  let pairedShadowCount = 0;

  for (const s of settlements) {
    if (s.kind !== 'race') continue;
    const w = s.win_all;
    if (!w || w.void || w.scratched || w.skipped || w.stake <= 0) continue;

    // 1. CLV vs. official Closing SP (only when genuine tote_sp > 1.0 and live_price > 1.0 exist)
    const livePrice = typeof w.live_price === 'number' && w.live_price > 1.0 ? w.live_price : null;
    const closingSp = typeof w.tote_sp === 'number' && w.tote_sp > 1.0 ? w.tote_sp : null;
    if (livePrice !== null && closingSp !== null) {
      const clvPct = ((livePrice / closingSp) - 1) * 100;
      clvSum += clvPct;
      clvSampleCount += 1;
      if (livePrice > closingSp) beatCloseCount += 1;
    }

    // Optional full-field 100% No-Vig Closing SP CLV when auditRaces is loaded
    const raceDoc = s.race_id ? raceById.get(s.race_id) : undefined;
    if (raceDoc && raceDoc.final_sp_by_runner && raceDoc.scored_runners?.length) {
      const spMap = raceDoc.final_sp_by_runner;
      const activeRunners = raceDoc.scored_runners.filter(
        (r) => !r.is_scratched && typeof r.live_win === 'number' && r.live_win > 1.0
      );
      const spEntries = activeRunners
        .map((r) => {
          const spVal = spMap[String(r.runner_number)];
          return { rn: r.runner_number, lv: r.live_win, sp: typeof spVal === 'number' && spVal > 1.0 ? spVal : null };
        })
        .filter((e): e is { rn: number; lv: number; sp: number } => e.sp !== null);

      // Require full-field SP coverage (>= 80% of active runners) for valid no-vig SP overround
      if (activeRunners.length >= 2 && spEntries.length >= Math.ceil(activeRunners.length * 0.8)) {
        const lvOver = spEntries.reduce((acc, e) => acc + 1 / e.lv, 0);
        const spOver = spEntries.reduce((acc, e) => acc + 1 / e.sp, 0);
        const target = spEntries.find((e) => e.rn === w.runner_number);
        if (target && lvOver > 0 && spOver > 0) {
          const pNvLv = 1 / target.lv / lvOver;
          const pNvSp = 1 / target.sp / spOver;
          if (pNvLv > 0) {
            noVigClvSum += ((pNvSp / pNvLv) - 1) * 100;
            noVigClvSampleCount += 1;
          }
        }
      }
    }

    // 2. Top-Pick Probability Calibration (Log-Loss & Brier)
    const y: 0 | 1 = w.won ? 1 : 0;
    let pActive: number | null = null;
    if (raceDoc?.scored_runners) {
      const matched = raceDoc.scored_runners.find((r) => r.runner_number === w.runner_number);
      if (matched && typeof matched.probabilities?.win === 'number' && matched.probabilities.win > 0) {
        pActive = matched.probabilities.win;
      }
    }
    if (pActive === null && typeof w.rated_price === 'number' && w.rated_price > 1.0) {
      pActive = 1 / w.rated_price;
    }

    if (pActive !== null) {
      const ll = binaryLogLoss(pActive, y);
      const br = binaryBrier(pActive, y);
      llSum += ll;
      brierSum += br;
      calibrationSampleCount += 1;

      // 3. Paired Legacy (shadow_v1_0) comparison when viewing v1.2 / v1.1.
      // Proper binary scoring rules (Log-Loss / Brier) are only apples-to-apples on the SAME horse/event;
      // comparing different horses penalizes whichever model picks more mid-priced winners (y=1 at p<0.5).
      if (compareShadow && getSettlementModelVersion(s) !== 'v1.0') {
        const shW = s.shadow_v1_0?.win_all;
        if (
          shW &&
          shW.runner_number === w.runner_number &&
          !shW.void &&
          !shW.scratched &&
          !shW.skipped &&
          shW.stake > 0 &&
          typeof shW.rated_price === 'number' &&
          shW.rated_price > 1.0
        ) {
          const ySh: 0 | 1 = shW.won ? 1 : 0;
          const pSh = 1 / shW.rated_price;
          pairedActiveLlSum += ll;
          pairedActiveBrierSum += br;
          pairedShadowLlSum += binaryLogLoss(pSh, ySh);
          pairedShadowBrierSum += binaryBrier(pSh, ySh);
          pairedShadowCount += 1;
        }
      }
    }
  }

  const meanClvPct = clvSampleCount > 0 ? Math.round((clvSum / clvSampleCount) * 10) / 10 : null;
  const beatClosePct =
    clvSampleCount > 0 ? Math.round((beatCloseCount / clvSampleCount) * 1000) / 10 : null;
  const meanNoVigClvPct =
    noVigClvSampleCount > 0 ? Math.round((noVigClvSum / noVigClvSampleCount) * 10) / 10 : null;

  const logLoss =
    calibrationSampleCount > 0 ? Math.round((llSum / calibrationSampleCount) * 1000) / 1000 : null;
  const brier =
    calibrationSampleCount > 0 ? Math.round((brierSum / calibrationSampleCount) * 1000) / 1000 : null;

  const pairedActiveLl = pairedShadowCount > 0 ? pairedActiveLlSum / pairedShadowCount : null;
  const pairedActiveBrier = pairedShadowCount > 0 ? pairedActiveBrierSum / pairedShadowCount : null;
  const shadowLogLoss =
    pairedShadowCount > 0 ? Math.round((pairedShadowLlSum / pairedShadowCount) * 1000) / 1000 : null;
  const shadowBrier =
    pairedShadowCount > 0 ? Math.round((pairedShadowBrierSum / pairedShadowCount) * 1000) / 1000 : null;
  const logLossDelta =
    pairedActiveLl !== null && pairedShadowCount > 0
      ? Math.round((pairedActiveLl - pairedShadowLlSum / pairedShadowCount) * 1000) / 1000
      : null;
  const brierDelta =
    pairedActiveBrier !== null && pairedShadowCount > 0
      ? Math.round((pairedActiveBrier - pairedShadowBrierSum / pairedShadowCount) * 1000) / 1000
      : null;

  return {
    clvSampleCount,
    meanClvPct,
    beatCloseCount,
    beatClosePct,
    noVigClvSampleCount,
    meanNoVigClvPct,
    calibrationSampleCount,
    logLoss,
    brier,
    pairedShadowCount,
    shadowLogLoss,
    shadowBrier,
    logLossDelta,
    brierDelta,
  };
}
