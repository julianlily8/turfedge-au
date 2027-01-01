import type { AuditFactor, RaceDoc, ScoredRunner, Top10Entry } from './types';

export const MIN_WIN_ODDS = 1.5;
export const MAX_WIN_ODDS = 15.0;
export const BENTER_A = 1.03;
export const BENTER_B = 0.24;
export const BENTER_COMPOSITE_CENTER = 50.0;
export const BENTER_COMPOSITE_SCALE = 10.0;
export const CONVEX_LAMBDA = 0.85;
export const SOFTMAX_TEMPERATURE = 0.95;
export const MIN_EXOTIC_ANCHOR_ODDS = 1.4;
export const MIN_FLEXI_PCT = 1.0;
export const MIN_EXOTIC_OFFICIAL_DIV: Record<string, number> = {
  Quinella: 5.0,
  Exacta: 10.0,
  Trifecta: 35.0,
  'First 4': 80.0,
};
export const NEUTRAL_SCORE = 5.0;
export const NO_DATA_LABEL = 'No data available';

export const FACTOR_DEFINITIONS: { key: string; label: string; weight: number; category: string }[] = [
  { key: 'weather_ground', label: 'Weather & Ground Forecast', weight: 5.28, category: 'Track & Conditions' },
  { key: 'rail_placement', label: 'Rail Placement', weight: 4.1, category: 'Track & Conditions' },
  { key: 'wind_impact', label: 'Wind Speed & Direction Impact', weight: 3.52, category: 'Track & Conditions' },
  { key: 'current_meeting_bias', label: 'Current Meeting Track Bias', weight: 5.87, category: 'Track & Conditions' },
  { key: 'historical_track_bias', label: 'Historical Race & Track Bias', weight: 4.1, category: 'Track & Conditions' },
  { key: 'barrier_geometry', label: 'Barrier Draw & Track Geometry', weight: 4.69, category: 'Track & Conditions' },
  { key: 'adjusted_sectionals', label: 'Adjusted Sectionals', weight: 8.8, category: 'Performance & Speed' },
  { key: 'recent_trials', label: 'Recent Trials & Jumpouts', weight: 4.69, category: 'Performance & Speed' },
  { key: 'speedmap_pace', label: 'Speedmap & Pace Position', weight: 7.62, category: 'Performance & Speed' },
  { key: 'days_since_run', label: 'Days Since Last Run / Trial', weight: 4.69, category: 'Profile & Fitness' },
  { key: 'gear_changes', label: 'Gear Changes', weight: 0.0, category: 'Profile & Fitness' },
  { key: 'weight_claims', label: 'Weight & Apprentice Claims', weight: 0.0, category: 'Profile & Fitness' },
  { key: 'jockey_form', label: 'Jockey Recent Form', weight: 2.05, category: 'Connections' },
  { key: 'jockey_horse_affinity', label: 'Jockey–Horse Affinity', weight: 2.93, category: 'Connections' },
  { key: 'jockey_course_record', label: 'Jockey Course & Track Record', weight: 0.0, category: 'Connections' },
  { key: 'trainer_form', label: 'Trainer Recent Form', weight: 5.28, category: 'Connections' },
  { key: 'pedigree_suitability', label: 'Pedigree & Sire/Dam Suitability', weight: 3.52, category: 'Profile & Fitness' },
  { key: 'target_race_prep', label: 'Target-Race Preparation Weighting', weight: 4.69, category: 'Profile & Fitness' },
  { key: 'class_track_distance', label: 'Class, Track & Distance Record', weight: 5.87, category: 'Performance & Speed' },
  { key: 'injury_history', label: 'Injury & Vet History', weight: 2.93, category: 'Qualitative & Intel' },
  { key: 'stewards_comments', label: 'Stewards Comments', weight: 4.1, category: 'Qualitative & Intel' },
  { key: 'trainer_jockey_commentary', label: 'Trainer & Jockey Commentary', weight: 0.0, category: 'Qualitative & Intel' },
  { key: 'youtube_transcripts', label: 'YouTube Preview Transcripts', weight: 2.93, category: 'Qualitative & Intel' },
  { key: 'turf_press_intel', label: 'Reputable Turf Press & Trackwork Intel', weight: 2.93, category: 'Qualitative & Intel' },
  { key: 'market_fluc', label: 'Live Market Firming / Drifting %', weight: 9.41, category: 'Market' },
];

export interface ManualRunnerInput {
  runner_number: number;
  name: string;
  barrier: number;
  weight?: number;
  claim_kg?: number;
  jockey?: string;
  trainer?: string;
  opening_win?: number;
  live_win?: number;
  speedmap?: string;
  last_five?: string;
  gear?: string;
  sire?: string;
  days_since_run?: number;
  stewards_comment?: string;
  trial_note?: string;
  vet_note?: string;
  trainer_comment?: string;
}

export interface ManualRaceInput {
  meeting_name: string;
  tier?: 'Metro' | 'Provincial';
  state?: string;
  date?: string;
  race_number: number;
  race_name: string;
  distance: number;
  track_condition?: string;
  rail_position?: string;
  wind_speed_kmh?: number;
  wind_effect?: string;
  runners: ManualRunnerInput[];
}

const clamp = (v: number, lo = 0.5, hi = 10) => Math.round(Math.max(lo, Math.min(hi, v)) * 100) / 100;
const round1 = (v: number) => Math.round(v * 10) / 10;
const round2 = (v: number) => Math.round(v * 100) / 100;
const round4 = (v: number) => Math.round(v * 10000) / 10000;

export interface PriceableRunnerInput {
  runner_number: number;
  name: string;
  composite_score: number;
  live_win?: number | null;
  opening_win?: number | null;
  is_scratched?: boolean;
}

export interface PricedRunnerResult {
  rank: number;
  runner_number: number;
  name: string;
  composite_score: number;
  opening_win: number;
  live_win: number;
  rated_price: number;
  is_value_overlay: boolean;
  edge_pct: number;
  no_vig_edge_pct?: number;
  probabilities: {
    win: number;
    top2: number;
    top3: number;
    top4: number;
    top10: number;
  };
}

export interface PricedV20Outcome<T extends PriceableRunnerInput> {
  runners: Array<T & PricedRunnerResult & { no_vig_edge_pct: number }>;
  win_selection_runner_number: number | null;
  win_selection_skipped: boolean;
  win_selection_skip_badge: string | null;
  win_selection_skip_reason: string | null;
  win_selection_no_vig_edge_pct: number;
  exotic_order: Array<T & PricedRunnerResult & { no_vig_edge_pct: number }>;
}

function softmaxProbs(scores: number[], temperature: number = SOFTMAX_TEMPERATURE): number[] {
  const n = scores.length;
  if (n === 0) return [];
  const mean = scores.reduce((a, b) => a + b, 0) / n;
  const std = Math.sqrt(scores.reduce((a, s) => a + (s - mean) ** 2, 0) / Math.max(n, 1));
  const scale = Math.max(std, 4.0) * Math.max(temperature, 0.25);
  const exps = scores.map((s) => Math.exp((s - mean) / scale));
  const sum = exps.reduce((a, b) => a + b, 0) || 1;
  return exps.map((e) => e / sum);
}

function computeHarvilleTopK(winProbs: number[]): PricedRunnerResult['probabilities'][] {
  const n = winProbs.length;
  return winProbs.map((pi, i) => {
    const p2nd = winProbs.reduce(
      (acc, pj, j) => (j === i ? acc : acc + pj * (pi / Math.max(1 - pj, 1e-9))),
      0
    );
    const top2 = Math.min(0.995, pi + p2nd);

    let top3: number;
    let top4: number;
    if (n <= 2) {
      top3 = 1;
      top4 = 1;
    } else {
      let p3rd = 0;
      for (let j = 0; j < n; j += 1) {
        if (j === i) continue;
        const pj = winProbs[j];
        const rem1 = Math.max(1 - pj, 1e-9);
        for (let k = 0; k < n; k += 1) {
          if (k === i || k === j) continue;
          const pk = winProbs[k];
          const rem2 = Math.max(1 - pj - pk, 1e-9);
          p3rd += pj * (pk / rem1) * (pi / rem2);
        }
      }
      top3 = Math.min(0.995, Math.max(top2, top2 + p3rd));
      if (n <= 4) {
        top4 = 1;
      } else {
        const ratio = Math.max(0.35, Math.min(0.96, (1 - top3) / Math.max(1 - top2, 1e-6)));
        top4 = Math.min(0.995, Math.max(top3, 1 - (1 - top3) * ratio));
      }
    }

    const top10 =
      n <= 10
        ? 1
        : Math.min(
            0.999,
            Math.max(top4, 1 - Math.max(1 - top4, 1e-6) * Math.pow((n - 10) / Math.max(n - 4, 1), 1.15))
          );

    return {
      win: round4(pi),
      top2: round4(top2),
      top3: round4(top3),
      top4: round4(top4),
      top10: round4(top10),
    };
  });
}

/**
 * Pure v2.0 Convex Log-Pool (lambda = 0.85) + Harville + No-Vig Edge > 0% Win Selector
 * matching `pipeline/src/engine/pricing.py` verbatim.
 */
export function priceScoredRunnersV20<T extends PriceableRunnerInput>(
  runners: T[],
  options: {
    convexLambda?: number;
    temperature?: number;
    minWinOdds?: number;
    maxWinOdds?: number | null;
  } = {}
): PricedV20Outcome<T> {
  const {
    convexLambda = CONVEX_LAMBDA,
    temperature = SOFTMAX_TEMPERATURE,
    minWinOdds = MIN_WIN_ODDS,
    maxWinOdds = MAX_WIN_ODDS,
  } = options;

  const active = runners.filter((r) => !r.is_scratched);
  const n = active.length;
  if (n === 0) {
    return {
      runners: [],
      win_selection_runner_number: null,
      win_selection_skipped: true,
      win_selection_skip_badge: 'SKIP · NO EDGE',
      win_selection_skip_reason: 'no_qualifying_overlay',
      win_selection_no_vig_edge_pct: 0,
      exotic_order: [],
    };
  }

  const composites = active.map((r) =>
    Number.isFinite(Number(r.composite_score)) ? Number(r.composite_score) : BENTER_COMPOSITE_CENTER
  );
  const pFunds = softmaxProbs(composites, temperature);
  const rawMkt = active.map((r) => {
    const lv = Number(r.live_win ?? 0);
    return lv > 1 ? 1 / lv : 0;
  });
  const mktSum = rawMkt.reduce((a, b) => a + b, 0);
  const useConvex = mktSum > 0.5;

  let winProbs: number[];
  if (useConvex) {
    const posMkt = rawMkt.filter((v) => v > 0).map((v) => v / mktSum);
    const fallbackP = posMkt.length > 0 ? Math.max(1e-6, Math.min(...posMkt) * 0.5) : 1e-4;
    const lam = Math.max(0, Math.min(1, convexLambda));
    const etas = active.map((_, i) => {
      const pMkt = rawMkt[i] > 0 ? rawMkt[i] / mktSum : fallbackP;
      const pf = pFunds[i];
      return lam * Math.log(Math.max(pMkt, 1e-12)) + (1 - lam) * Math.log(Math.max(pf, 1e-12));
    });
    const maxEta = Math.max(...etas);
    const exps = etas.map((e) => Math.exp(Math.max(-500, Math.min(500, e - maxEta))));
    const expSum = exps.reduce((a, b) => a + b, 0) || 1;
    winProbs = exps.map((e) => e / expSum);
  } else {
    const fundSum = pFunds.reduce((a, b) => a + b, 0) || 1;
    winProbs = pFunds.map((p) => p / fundSum);
  }

  const harville = computeHarvilleTopK(winProbs);
  const nvMktProbs = rawMkt.map((rm) => (useConvex && rm > 0 ? rm / mktSum : 0));

  const internal = active.map((r, i) => {
    const piRaw = winProbs[i];
    const h = harville[i];
    const pNv = nvMktProbs[i];
    const pForPrice = useConvex ? piRaw : h.win;
    const liveWin = round2(Number(r.live_win ?? 0));
    const openingWin = round2(Number(r.opening_win ?? 0));
    const ratedPrice = round2(Math.min(151, Math.max(1.05, 1 / Math.max(pForPrice, 1e-4))));
    const unclippedFair = pForPrice > 1e-9 ? 1 / pForPrice : Number.POSITIVE_INFINITY;
    const isOverlay = Boolean(
      liveWin >= minWinOdds && pForPrice > 0 && pForPrice > 1 / liveWin + 1e-9 && liveWin > unclippedFair
    );
    const edgePct = liveWin > 1 && pForPrice > 0 ? round1((pForPrice * liveWin - 1) * 100) : 0;
    const noVigEdgeRaw = pNv > 1e-9 && pForPrice > 0 ? pForPrice / pNv - 1 : 0;
    const noVigEdgePct = pNv > 1e-9 && pForPrice > 0 ? round1(noVigEdgeRaw * 100) : 0;

    return {
      runner: {
        ...r,
        rank: i + 1,
        opening_win: openingWin,
        live_win: liveWin,
        rated_price: ratedPrice,
        is_value_overlay: isOverlay,
        edge_pct: edgePct,
        no_vig_edge_pct: noVigEdgePct,
        probabilities: h,
      },
      noVigEdgeRaw,
    };
  });

  internal.sort((a, b) => b.runner.probabilities.win - a.runner.probabilities.win);
  internal.forEach((item, idx) => {
    item.runner.rank = idx + 1;
  });

  const inBand = internal.filter(
    (item) =>
      item.runner.live_win >= minWinOdds &&
      (maxWinOdds === null || item.runner.live_win <= maxWinOdds)
  );
  const qualifying = inBand.filter((item) => item.noVigEdgeRaw > 1e-9);

  const runnersOut = internal.map((x) => x.runner);

  if (qualifying.length > 0) {
    const chosen = [...qualifying].sort(
      (a, b) =>
        b.noVigEdgeRaw - a.noVigEdgeRaw ||
        Number(b.runner.composite_score) - Number(a.runner.composite_score) ||
        b.runner.probabilities.win - a.runner.probabilities.win ||
        a.runner.runner_number - b.runner.runner_number
    )[0];
    const exoticOrder = [
      chosen.runner,
      ...runnersOut.filter((r) => r.runner_number !== chosen.runner.runner_number),
    ];
    return {
      runners: runnersOut,
      win_selection_runner_number: chosen.runner.runner_number,
      win_selection_skipped: false,
      win_selection_skip_badge: null,
      win_selection_skip_reason: null,
      win_selection_no_vig_edge_pct: chosen.runner.no_vig_edge_pct,
      exotic_order: exoticOrder,
    };
  }

  const ratingPool = inBand.length > 0 ? inBand : internal;
  const ratingAnchor = [...ratingPool].sort(
    (a, b) =>
      Number(b.runner.composite_score) - Number(a.runner.composite_score) ||
      b.runner.probabilities.win - a.runner.probabilities.win ||
      a.runner.runner_number - b.runner.runner_number
  )[0];
  const exoticOrder = [
    ratingAnchor.runner,
    ...runnersOut.filter((r) => r.runner_number !== ratingAnchor.runner.runner_number),
  ];

  return {
    runners: runnersOut,
    win_selection_runner_number: runnersOut[0].runner_number,
    win_selection_skipped: true,
    win_selection_skip_badge: 'SKIP · NO EDGE',
    win_selection_skip_reason: 'no_qualifying_overlay',
    win_selection_no_vig_edge_pct: runnersOut[0].no_vig_edge_pct,
    exotic_order: exoticOrder,
  };
}

/**
 * Pure v1.2 Benter log-pool + Harville pricing kernel matching `pipeline/src/engine/pricing.py`.
 * Excludes any `is_scratched` runners from market-vig normalization and probability calculation.
 */
export function priceScoredRunnersV12<T extends PriceableRunnerInput>(
  runners: T[]
): Array<T & PricedRunnerResult> {
  const active = runners.filter((r) => !r.is_scratched);
  const n = active.length;
  if (n === 0) return [];

  const rawMkt = active.map((r) => {
    const lv = Number(r.live_win ?? 0);
    return lv > 1 ? 1 / lv : 0;
  });
  const mktSum = rawMkt.reduce((a, b) => a + b, 0);
  const useBenter = mktSum > 0.5;

  let winProbs: number[];
  if (useBenter) {
    const posMkt = rawMkt.filter((v) => v > 0).map((v) => v / mktSum);
    const fallbackP = posMkt.length > 0 ? Math.max(1e-6, Math.min(...posMkt) * 0.5) : 1e-4;
    const etas = active.map((r, i) => {
      const pMkt = rawMkt[i] > 0 ? rawMkt[i] / mktSum : fallbackP;
      const comp = Number.isFinite(Number(r.composite_score)) ? Number(r.composite_score) : BENTER_COMPOSITE_CENTER;
      return (
        BENTER_A * Math.log(Math.max(pMkt, 1e-12)) +
        BENTER_B * ((comp - BENTER_COMPOSITE_CENTER) / BENTER_COMPOSITE_SCALE)
      );
    });
    const maxEta = Math.max(...etas);
    const exps = etas.map((e) => Math.exp(Math.max(-500, Math.min(500, e - maxEta))));
    const expSum = exps.reduce((a, b) => a + b, 0) || 1;
    winProbs = exps.map((e) => e / expSum);
  } else {
    const mean = active.reduce((a, r) => a + Number(r.composite_score), 0) / n;
    const std = Math.max(
      4.0,
      Math.sqrt(active.reduce((a, r) => a + (Number(r.composite_score) - mean) ** 2, 0) / Math.max(n, 1))
    );
    const exps = active.map((r) => Math.exp((Number(r.composite_score) - mean) / (std * 0.95)));
    const expSum = exps.reduce((a, b) => a + b, 0) || 1;
    winProbs = exps.map((e) => e / expSum);
  }

  const priced = active.map((r, i) => {
    const pi = winProbs[i];
    const p2nd = winProbs.reduce(
      (acc, pj, j) => (j === i ? acc : acc + pj * (pi / Math.max(1 - pj, 1e-9))),
      0
    );
    const top2 = Math.min(0.995, pi + p2nd);

    let top3: number;
    let top4: number;
    if (n <= 2) {
      top3 = 1;
      top4 = 1;
    } else {
      let p3rd = 0;
      for (let j = 0; j < n; j += 1) {
        if (j === i) continue;
        const pj = winProbs[j];
        const rem1 = Math.max(1 - pj, 1e-9);
        for (let k = 0; k < n; k += 1) {
          if (k === i || k === j) continue;
          const pk = winProbs[k];
          const rem2 = Math.max(1 - pj - pk, 1e-9);
          p3rd += pj * (pk / rem1) * (pi / rem2);
        }
      }
      top3 = Math.min(0.995, Math.max(top2, top2 + p3rd));
      if (n <= 4) {
        top4 = 1;
      } else {
        const ratio = Math.max(0.35, Math.min(0.96, (1 - top3) / Math.max(1 - top2, 1e-6)));
        top4 = Math.min(0.995, Math.max(top3, 1 - (1 - top3) * ratio));
      }
    }

    const top10 =
      n <= 10
        ? 1
        : Math.min(
            0.999,
            Math.max(top4, 1 - Math.max(1 - top4, 1e-6) * Math.pow((n - 10) / Math.max(n - 4, 1), 1.15))
          );

    const winRounded = round4(pi);
    const pForPrice = useBenter ? pi : winRounded;
    const liveWin = round2(Number(r.live_win ?? 0));
    const openingWin = round2(Number(r.opening_win ?? 0));
    const ratedPrice = round2(Math.min(151, Math.max(1.05, 1 / Math.max(pForPrice, 1e-4))));
    const unclippedFair = pForPrice > 1e-9 ? 1 / pForPrice : Number.POSITIVE_INFINITY;
    const isOverlay = Boolean(
      liveWin >= MIN_WIN_ODDS && pForPrice > 0 && pForPrice > 1 / liveWin + 1e-9 && liveWin > unclippedFair
    );
    const edgePct = liveWin > 1 && pForPrice > 0 ? round1((pForPrice * liveWin - 1) * 100) : 0;

    return {
      ...r,
      rank: i + 1,
      opening_win: openingWin,
      live_win: liveWin,
      rated_price: ratedPrice,
      is_value_overlay: isOverlay,
      edge_pct: edgePct,
      probabilities: {
        win: winRounded,
        top2: round4(top2),
        top3: round4(top3),
        top4: round4(top4),
        top10: round4(top10),
      },
    };
  });

  priced.sort((a, b) => b.probabilities.win - a.probabilities.win);
  priced.forEach((r, idx) => {
    r.rank = idx + 1;
  });
  return priced;
}

function computeFluc(opening: number, live: number) {
  if (opening <= 1 || live <= 1) {
    return {
      opening_win: opening,
      live_win: live,
      opening_implied_prob: 0,
      live_implied_prob: 0,
      implied_prob_delta_pct: 0,
      fluc_pct: 0,
      direction: 'Steady' as const,
    };
  }
  const pOpen = 1 / opening;
  const pLive = 1 / live;
  const deltaPp = (pLive - pOpen) * 100;
  const relPct = ((pLive - pOpen) / pOpen) * 100;
  const direction =
    relPct >= 6 || deltaPp >= 1.8
      ? ('Firmer' as const)
      : relPct <= -6 || deltaPp <= -1.8
      ? ('Drifter' as const)
      : ('Steady' as const);
  return {
    opening_win: Math.round(opening * 100) / 100,
    live_win: Math.round(live * 100) / 100,
    opening_implied_prob: Math.round(pOpen * 10000) / 100,
    live_implied_prob: Math.round(pLive * 10000) / 100,
    implied_prob_delta_pct: Math.round(deltaPp * 100) / 100,
    fluc_pct: Math.round(relPct * 10) / 10,
    direction,
  };
}

function scoreLastFive(form: string): number {
  const digits = (form || '').replace(/[^0-9]/g, '').slice(-4).split('');
  if (!digits.length) return NEUTRAL_SCORE;
  let pts = 0;
  digits.forEach((d) => {
    const pos = d === '0' ? 10 : Number(d);
    if (pos === 1) pts += 9.2;
    else if (pos === 2) pts += 7.8;
    else if (pos === 3) pts += 6.8;
    else if (pos <= 5) pts += 5.4;
    else pts += 3.5;
  });
  return clamp(pts / digits.length);
}

export function scoreManualRace(input: ManualRaceInput): RaceDoc {
  const runnersIn = input.runners.filter((r) => r.name);
  const fieldSize = Math.max(runnersIn.length, 1);
  const avgWeight =
    runnersIn.reduce((acc, r) => acc + (Number(r.weight) || 57) - (Number(r.claim_kg) || 0), 0) / fieldSize;
  const cond = input.track_condition || 'Good4';
  const condBand = cond.toLowerCase().includes('heavy')
    ? 'Heavy'
    : cond.toLowerCase().includes('soft')
    ? 'Soft'
    : cond.toLowerCase().includes('firm')
    ? 'Firm'
    : 'Good';
  const distBand = input.distance <= 1200 ? 'Sprint' : input.distance <= 1600 ? 'Middle' : 'Staying';
  const railOut = Number((input.rail_position || '').match(/(\d+)/)?.[1] || 0);

  const scored: ScoredRunner[] = runnersIn.map((r) => {
    const open = Number(r.opening_win) || Number(r.live_win) || 8.0;
    const live = Number(r.live_win) || open;
    const fluc = computeFluc(open, live);
    const barPct = (r.barrier || 5) / fieldSize;
    const sm = (r.speedmap || '').toLowerCase();
    const onPace = sm.includes('lead') || sm.includes('pace') || sm.includes('handy');
    const carried = Math.max(48, (Number(r.weight) || 57) - (Number(r.claim_kg) || 0));
    const formScore = scoreLastFive(r.last_five || '');

    const map: Record<string, { score: number; has_data: boolean; reason: string }> = {
      weather_ground: { score: condBand === 'Good' ? 5.6 : 5.2, has_data: true, reason: `${cond} track rating.` },
      rail_placement: {
        score: railOut >= 5 ? (onPace && barPct <= 0.5 ? 7.2 : 4.6) : 5.4,
        has_data: true,
        reason: `Rail ${input.rail_position || 'True'}.`,
      },
      wind_impact: {
        score: (input.wind_speed_kmh || 0) >= 15 ? (onPace ? 4.8 : 6.0) : 5.0,
        has_data: Boolean(input.wind_speed_kmh),
        reason: input.wind_speed_kmh ? `${input.wind_speed_kmh} km/h (${input.wind_effect || 'Breeze'})` : 'Calm/unspecified wind.',
      },
      current_meeting_bias: { score: NEUTRAL_SCORE, has_data: false, reason: 'Manual upload — no live bias sample.' },
      historical_track_bias: { score: onPace ? 6.0 : 5.2, has_data: true, reason: 'Standard Australian track baseline.' },
      adjusted_sectionals: { score: formScore, has_data: Boolean(r.last_five), reason: r.last_five ? `Recent form '${r.last_five}'.` : NO_DATA_LABEL },
      recent_trials: r.trial_note
        ? { score: 6.8, has_data: true, reason: r.trial_note }
        : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      pedigree_suitability: r.sire
        ? { score: 5.8, has_data: true, reason: `Sire: ${r.sire}` }
        : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      jockey_form: { score: r.jockey ? 5.8 : NEUTRAL_SCORE, has_data: Boolean(r.jockey), reason: r.jockey ? `Jockey: ${r.jockey}` : NO_DATA_LABEL },
      trainer_form: { score: r.trainer ? 5.6 : NEUTRAL_SCORE, has_data: Boolean(r.trainer), reason: r.trainer ? `Trainer: ${r.trainer}` : NO_DATA_LABEL },
      weight_claims: {
        score: clamp(5.2 + (avgWeight - carried) * 0.45 + (r.claim_kg || 0) * 0.3),
        has_data: true,
        reason: `Carries ${carried.toFixed(1)}kg (avg ${avgWeight.toFixed(1)}kg).`,
      },
      jockey_horse_affinity: { score: NEUTRAL_SCORE, has_data: false, reason: '0 prior rides for booked jockey on this runner (neutral 5.0).' },
      jockey_course_record: { score: NEUTRAL_SCORE, has_data: false, reason: 'No course-specific jockey record available (neutral 5.0).' },
      speedmap_pace: r.speedmap
        ? { score: onPace ? 6.9 : 5.3, has_data: true, reason: `Maps ${r.speedmap}.` }
        : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      days_since_run:
        r.days_since_run !== undefined
          ? {
              score: r.days_since_run >= 10 && r.days_since_run <= 24 ? 7.0 : 5.5,
              has_data: true,
              reason: `${r.days_since_run} days since last run.`,
            }
          : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      gear_changes: r.gear
        ? { score: r.gear.toLowerCase().includes('first') ? 6.8 : 5.3, has_data: true, reason: r.gear }
        : { score: NEUTRAL_SCORE, has_data: false, reason: 'No gear change listed.' },
      injury_history: r.vet_note
        ? { score: 3.5, has_data: true, reason: r.vet_note }
        : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      stewards_comments: r.stewards_comment
        ? { score: 6.4, has_data: true, reason: r.stewards_comment }
        : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      trainer_jockey_commentary: r.trainer_comment
        ? { score: 6.2, has_data: true, reason: r.trainer_comment }
        : { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      target_race_prep: { score: 5.5, has_data: true, reason: 'Standard target prep.' },
      youtube_transcripts: { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      turf_press_intel: { score: NEUTRAL_SCORE, has_data: false, reason: NO_DATA_LABEL },
      market_fluc: {
        score: clamp(5.5 + fluc.fluc_pct / 8),
        has_data: open > 1 && live > 1,
        reason: `${fluc.direction} (${fluc.fluc_pct >= 0 ? '+' : ''}${fluc.fluc_pct}%): $${open.toFixed(2)} -> $${live.toFixed(2)}.`,
      },
      barrier_geometry: {
        score: barPct <= 0.35 ? 7.0 : barPct <= 0.7 ? 5.6 : 4.2,
        has_data: r.barrier > 0,
        reason: `Barrier ${r.barrier}/${fieldSize}.`,
      },
      class_track_distance: { score: formScore, has_data: Boolean(r.last_five), reason: `Form index ${formScore.toFixed(1)}/10.` },
    };

    const audit_23pt: AuditFactor[] = FACTOR_DEFINITIONS.map((f) => {
      const m = map[f.key];
      const weighted_points = Math.round(((m.score / 10) * f.weight) * 1000) / 1000;
      return { ...f, ...m, populated: m.has_data, weighted_points };
    });

    const composite = Math.round(audit_23pt.reduce((acc, a) => acc + a.weighted_points, 0) * 100) / 100;

    return {
      rank: 0,
      runner_number: r.runner_number,
      name: r.name,
      barrier: r.barrier,
      jockey: r.jockey || 'TBA',
      trainer: r.trainer || 'Unknown',
      apprentice_claim_kg: Number(r.claim_kg) || 0,
      weight_allocated: Number(r.weight) || 57,
      weight_carried: carried,
      gear: r.gear || '',
      sire: r.sire || '',
      dam: '',
      last_twenty_starts: r.last_five || '',
      opening_win: open,
      live_win: live,
      rated_price: 0,
      is_value_overlay: false,
      edge_pct: 0,
      speedmap_label: r.speedmap || 'Midfield',
      composite_score: composite,
      market_fluc: fluc,
      probabilities: { win: 0, top2: 0, top3: 0, top4: 0, top10: 1 },
      audit_23pt,
    };
  });

  // v2.0 Convex Log-Pool (lambda=0.85) + Harville + No-Vig Edge selector (exact parity with pricing.py)
  const pricedV20 = priceScoredRunnersV20(scored);
  scored.length = 0;
  scored.push(...pricedV20.runners);

  const chosenWinRunner =
    pricedV20.win_selection_runner_number !== null
      ? scored.find((r) => r.runner_number === pricedV20.win_selection_runner_number) || scored[0]
      : scored[0];
  const top_10: Top10Entry[] = scored.slice(0, 10).map((r) => ({
    rank: r.rank,
    runner_number: r.runner_number,
    name: r.name,
    barrier: r.barrier,
    jockey: r.jockey,
    composite_score: r.composite_score,
    rated_price: r.rated_price,
    live_price: r.live_win,
    is_value_overlay: r.is_value_overlay,
    no_vig_edge_pct: r.no_vig_edge_pct,
    fluc_direction: r.market_fluc.direction,
    fluc_pct: r.market_fluc.fluc_pct,
    probabilities: r.probabilities,
  }));

  const exoticRunners = pricedV20.exotic_order;
  const nums = exoticRunners.map((r) => r.runner_number);
  const nActive = nums.length;
  const slug = input.meeting_name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  const todayStr = input.date || new Date().toISOString().slice(0, 10);

  // Strictly live-market-priced normalized win probs for Harville exotic dividend gating (0.79 TAB pool factor)
  const liveEntries = exoticRunners.filter((r) => r.live_win > 1).map((r) => 1 / r.live_win);
  const fallbackP = liveEntries.length > 0 ? Math.min(...liveEntries) * 0.5 : 1 / Math.max(nActive, 1);
  const rawExMkt = exoticRunners.map((r) => (r.live_win > 1 ? 1 / r.live_win : Math.max(0.005, fallbackP)));
  const exMktSum = rawExMkt.reduce((a, b) => a + b, 0) || 1;
  const mktProbByNum = new Map<number, number>();
  const liveWinByNum = new Map<number, number>();
  exoticRunners.forEach((r, idx) => {
    mktProbByNum.set(r.runner_number, rawExMkt[idx] / exMktSum);
    liveWinByNum.set(r.runner_number, r.live_win);
  });

  const harvilleOrderProb = (order: number[]) => {
    let p = 1;
    let rem = 1;
    for (const rn of order) {
      const pr = Math.max(0.004, Math.min(0.95, mktProbByNum.get(rn) ?? 0.03));
      p *= Math.min(0.98, pr / Math.max(rem, 1e-4));
      rem = Math.max(1e-4, rem - pr);
    }
    return Math.max(1e-6, Math.min(0.99, p));
  };

  const harvilleQuinellaProb = (a: number, b: number) =>
    Math.min(0.99, harvilleOrderProb([a, b]) + harvilleOrderProb([b, a]));

  const isShortFav = Boolean(exoticRunners[0] && exoticRunners[0].live_win > 1 && exoticRunners[0].live_win < 2.3);
  const enumerateCombos = (legs: number[][]): number[][] => {
    const out: number[][] = [];
    const dfs = (depth: number, acc: number[]) => {
      if (depth === legs.length) {
        out.push([...acc]);
        return;
      }
      for (const rn of legs[depth]) {
        if (!acc.includes(rn)) {
          acc.push(rn);
          dfs(depth + 1, acc);
          acc.pop();
        }
      }
    };
    dfs(0, []);
    return out;
  };

  const buildLocalExotic = (
    type: string,
    minRunners: number,
    legs: number[][],
    combosCount: number,
    anchor: number[],
    unorderedPair: boolean = false
  ) => {
    const display =
      unorderedPair && legs.length === 1
        ? `Box ${legs[0].join(',')}`
        : legs.map((l) => l.join(',')).join(' / ');
    const structure = isShortFav ? 'Banker (Short Fav)' : unorderedPair ? 'Boxed' : 'Standard';
    if (nActive < minRunners) {
      return {
        type,
        legs,
        combinations: combosCount,
        flexi_pct: 0,
        unit_stake: 0,
        display,
        structure,
        est_anchor_div: null,
        est_anchor_return: null,
        skipped: true,
        skip_badge: `SKIP · MIN FIELD ${minRunners}`,
        skip_reason: `Skipped: Only ${nActive} active runners (min ${minRunners} required for ${type})`,
      };
    }
    const flexiPct = Math.round((10 / Math.max(combosCount, 1)) * 10000) / 100;
    if (flexiPct < MIN_FLEXI_PCT) {
      return {
        type,
        legs,
        combinations: combosCount,
        flexi_pct: flexiPct,
        unit_stake: 0,
        display,
        structure,
        est_anchor_div: null,
        est_anchor_return: null,
        skipped: true,
        skip_badge: 'SKIP · MIN FLEXI',
        skip_reason: `Skipped: Flexi ${flexiPct.toFixed(2)}% < ${MIN_FLEXI_PCT.toFixed(1)}% AU operator minimum (${combosCount} combos)`,
      };
    }
    let estDiv = Math.round(
      (0.79 / (unorderedPair ? harvilleQuinellaProb(anchor[0], anchor[1]) : harvilleOrderProb(anchor))) * 100
    ) / 100;
    if (!unorderedPair) {
      const allCombos = enumerateCombos(legs);
      allCombos.forEach((c) => {
        const cd = Math.round((0.79 / harvilleOrderProb(c)) * 100) / 100;
        if (cd < estDiv) estDiv = cd;
      });
    } else {
      const seenPairs = new Set<string>();
      const legA = legs[0] || [];
      const legB = legs[1] || legA;
      legA.forEach((a) => {
        legB.forEach((b) => {
          if (a === b) return;
          const key = a < b ? `${a}-${b}` : `${b}-${a}`;
          if (seenPairs.has(key)) return;
          seenPairs.add(key);
          const cd = Math.round((0.79 / harvilleQuinellaProb(a, b)) * 100) / 100;
          if (cd < estDiv) estDiv = cd;
        });
      });
    }
    const estRet = Math.round(estDiv * (10 / Math.max(combosCount, 1)) * 100) / 100;
    const minDiv = MIN_EXOTIC_OFFICIAL_DIV[type] ?? 10.0;

    const leg1Lives = (legs[0] || [])
      .map((rn) => liveWinByNum.get(rn) ?? 0)
      .filter((lv) => lv > 1);
    const minAnchorLive = leg1Lives.length > 0 ? Math.min(...leg1Lives) : 0;

    if (minAnchorLive > 1 && minAnchorLive < MIN_EXOTIC_ANCHOR_ODDS) {
      return {
        type,
        legs,
        combinations: combosCount,
        flexi_pct: flexiPct,
        unit_stake: 0,
        display,
        structure,
        est_anchor_div: estDiv,
        est_anchor_return: estRet,
        min_official_div: minDiv,
        skipped: true,
        skip_badge: 'SKIP · ODDS-ON ANCHOR',
        skip_reason: `Skipped: Anchor odds $${minAnchorLive.toFixed(2)} < $${MIN_EXOTIC_ANCHOR_ODDS.toFixed(2)} min (Est. $1 div $${estDiv.toFixed(2)})`,
      };
    }
    if (estDiv < minDiv) {
      return {
        type,
        legs,
        combinations: combosCount,
        flexi_pct: flexiPct,
        unit_stake: 0,
        display,
        structure,
        est_anchor_div: estDiv,
        est_anchor_return: estRet,
        min_official_div: minDiv,
        skipped: true,
        skip_badge: 'SKIP · LOW DIV',
        skip_reason: `Skipped: Est. $1 div $${estDiv.toFixed(2)} < $${minDiv.toFixed(2)} min (${isShortFav ? 'short fav / ' : ''}${combosCount} combos)`,
      };
    }
    return {
      type,
      legs,
      combinations: combosCount,
      flexi_pct: flexiPct,
      unit_stake: 10,
      display,
      structure,
      est_anchor_div: estDiv,
      est_anchor_return: estRet,
      min_official_div: minDiv,
      skipped: false,
      skip_badge: null,
      skip_reason: null,
    };
  };

  const qLegs = isShortFav && nActive >= 3 ? [nums.slice(0, 1), nums.slice(1, 3)] : [nums.slice(0, Math.min(3, nActive))];
  const qCombosCount = isShortFav && nActive >= 3 ? 2 : nActive >= 3 ? 3 : 1;
  const exLegs = isShortFav ? [nums.slice(0, 1), nums.slice(1, 3)] : [nums.slice(0, 2), nums.slice(0, 3)];
  const triLegs = isShortFav
    ? [nums.slice(0, 1), nums.slice(1, 4), nums.slice(1, 4)]
    : [nums.slice(0, 2), nums.slice(0, 4), nums.slice(0, 5)];
  const f4Legs = isShortFav
    ? [nums.slice(0, 1), nums.slice(1, 3), nums.slice(1, 4), nums.slice(1, 5)]
    : [nums.slice(0, 2), nums.slice(0, 4), nums.slice(0, 4), nums.slice(0, 5)];

  const localQuinella = nActive >= 2 ? buildLocalExotic('Quinella', 5, qLegs, qCombosCount, nums.slice(0, 2), true) : null;
  const localExacta = nActive >= 2 ? buildLocalExotic('Exacta', 6, exLegs, isShortFav ? 2 : 4, nums.slice(0, 2)) : null;
  const localTrifecta = nActive >= 3 ? buildLocalExotic('Trifecta', 7, triLegs, isShortFav ? 6 : 18, nums.slice(0, 3)) : null;
  const localFirst4 = nActive >= 4 ? buildLocalExotic('First 4', 8, f4Legs, isShortFav ? 8 : 24, nums.slice(0, 4)) : null;

  return {
    race_id: `manual-${slug}-r${input.race_number}-${Date.now()}`,
    model_version: 'v2.0',
    date: todayStr,
    meeting_slug: slug,
    meeting_name: input.meeting_name,
    state: input.state || 'NSW',
    tier: input.tier || 'Metro',
    race_number: input.race_number,
    name: input.race_name,
    status: 'Open',
    advertised_start: new Date(Date.now() + 25 * 60000).toISOString(),
    distance: input.distance,
    distance_band: distBand,
    track_condition: cond,
    track_condition_band: condBand,
    rail_position: input.rail_position || 'True',
    weather: {
      source: 'Manual Input',
      temperature_c: 21,
      rain_chance_pct: 10,
      rain_expected_mm: 0,
      wind_speed_kmh: input.wind_speed_kmh || 8,
      wind_from_deg: 180,
      wind_compass: 'S',
      home_straight_bearing: 0,
      headwind_kmh: 0,
      crosswind_kmh: 0,
      effect: input.wind_effect || 'Light Breeze',
      pace_bias: 'Neutral',
      summary: `${cond}, ${input.wind_speed_kmh || 8} km/h wind`,
    },
    meeting_bias: {
      sample_size: 0,
      pace_bias: 'Neutral',
      barrier_bias: 'Neutral',
      summary: 'Manual race upload — scored locally in-browser.',
    },
    scored_runners: scored,
    win_selection: chosenWinRunner
      ? {
          runner_number: chosenWinRunner.runner_number,
          name: chosenWinRunner.name,
          barrier: chosenWinRunner.barrier,
          jockey: chosenWinRunner.jockey,
          trainer: chosenWinRunner.trainer,
          composite_score: chosenWinRunner.composite_score,
          win_prob_pct: Math.round(chosenWinRunner.probabilities.win * 1000) / 10,
          rated_price: chosenWinRunner.rated_price,
          opening_price: chosenWinRunner.opening_win,
          live_price: chosenWinRunner.live_win,
          is_value_overlay: chosenWinRunner.is_value_overlay,
          edge_pct: chosenWinRunner.edge_pct,
          no_vig_edge_pct: chosenWinRunner.no_vig_edge_pct,
          selection_rule: 'no_vig_edge',
          market_fluc: chosenWinRunner.market_fluc,
          unit_stake: pricedV20.win_selection_skipped ? 0 : 10,
          skipped: pricedV20.win_selection_skipped,
          skip_badge: pricedV20.win_selection_skip_badge,
          skip_reason: pricedV20.win_selection_skip_reason,
        }
      : null,
    top_10,
    exotics: {
      quinella: localQuinella,
      exacta: localExacta,
      trifecta: localTrifecta,
      first4: localFirst4,
    },
    pre_jump_analyzed: true,
    is_manual_upload: true,
  };
}
