import type { AuditFactor, RaceDoc, ScoredRunner, SrmCombo, Top10Entry } from './types';

export const SRM_CORRELATION_HAIRCUT = 0.75;
export const SRM_HAIRCUT_BY_LEGS: Record<number, number> = { 2: 0.75, 3: 0.68, 4: 0.62 };
export const SRM_MIN_ODDS_BY_LEGS: Record<number, number> = { 2: 2.2, 3: 3.2, 4: 5.5 };
export const MIN_WIN_ODDS = 1.5;
export const MAX_WIN_ODDS = 15.0;
export const BENTER_A = 1.03;
export const BENTER_B = 0.24;
export const BENTER_COMPOSITE_CENTER = 50.0;
export const BENTER_COMPOSITE_SCALE = 10.0;
export const MIN_EXOTIC_ANCHOR_ODDS = 1.4;
export const MIN_EXOTIC_OFFICIAL_DIV: Record<string, number> = { Exacta: 10.0, Trifecta: 35.0, 'First 4': 80.0 };
export const NEUTRAL_SCORE = 5.0;
export const NO_DATA_LABEL = 'No data available';

export const FACTOR_DEFINITIONS: { key: string; label: string; weight: number; category: string }[] = [
  { key: 'weather_ground', label: 'Weather & Ground Forecast', weight: 5.15, category: 'Track & Conditions' },
  { key: 'rail_placement', label: 'Rail Placement', weight: 4.0, category: 'Track & Conditions' },
  { key: 'wind_impact', label: 'Wind Speed & Direction Impact', weight: 3.43, category: 'Track & Conditions' },
  { key: 'current_meeting_bias', label: 'Current Meeting Track Bias', weight: 5.72, category: 'Track & Conditions' },
  { key: 'historical_track_bias', label: 'Historical Race & Track Bias', weight: 4.0, category: 'Track & Conditions' },
  { key: 'barrier_geometry', label: 'Barrier Draw & Track Geometry', weight: 4.57, category: 'Track & Conditions' },
  { key: 'adjusted_sectionals', label: 'Adjusted Sectionals', weight: 8.58, category: 'Performance & Speed' },
  { key: 'recent_trials', label: 'Recent Trials & Jumpouts', weight: 4.57, category: 'Performance & Speed' },
  { key: 'speedmap_pace', label: 'Speedmap & Pace Position', weight: 7.43, category: 'Performance & Speed' },
  { key: 'days_since_run', label: 'Days Since Last Run / Trial', weight: 4.57, category: 'Profile & Fitness' },
  { key: 'gear_changes', label: 'Gear Changes', weight: 0.0, category: 'Profile & Fitness' },
  { key: 'weight_claims', label: 'Weight & Apprentice Claims', weight: 0.0, category: 'Profile & Fitness' },
  { key: 'jockey_form', label: 'Jockey Recent Form', weight: 2.0, category: 'Connections' },
  { key: 'jockey_horse_affinity', label: 'Jockey–Horse Affinity', weight: 2.86, category: 'Connections' },
  { key: 'jockey_course_record', label: 'Jockey Course & Track Record', weight: 2.5, category: 'Connections' },
  { key: 'trainer_form', label: 'Trainer Recent Form', weight: 5.15, category: 'Connections' },
  { key: 'pedigree_suitability', label: 'Pedigree & Sire/Dam Suitability', weight: 3.43, category: 'Profile & Fitness' },
  { key: 'target_race_prep', label: 'Target-Race Preparation Weighting', weight: 4.57, category: 'Profile & Fitness' },
  { key: 'class_track_distance', label: 'Class, Track & Distance Record', weight: 5.72, category: 'Performance & Speed' },
  { key: 'injury_history', label: 'Injury & Vet History', weight: 2.86, category: 'Qualitative & Intel' },
  { key: 'stewards_comments', label: 'Stewards Comments', weight: 4.0, category: 'Qualitative & Intel' },
  { key: 'trainer_jockey_commentary', label: 'Trainer & Jockey Commentary', weight: 0.0, category: 'Qualitative & Intel' },
  { key: 'youtube_transcripts', label: 'YouTube Preview Transcripts', weight: 2.86, category: 'Qualitative & Intel' },
  { key: 'turf_press_intel', label: 'Reputable Turf Press & Trackwork Intel', weight: 2.86, category: 'Qualitative & Intel' },
  { key: 'market_fluc', label: 'Live Market Firming / Drifting %', weight: 9.17, category: 'Market' },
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
  probabilities: {
    win: number;
    top2: number;
    top3: number;
    top4: number;
    top10: number;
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

  // v1.2 Benter log-pool + Harville pricing (exact parity with pipeline/src/engine/pricing.py)
  const pricedScored = priceScoredRunnersV12(scored);
  scored.length = 0;
  scored.push(...pricedScored);

  const top1 = scored[0];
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
    fluc_direction: r.market_fluc.direction,
    fluc_pct: r.market_fluc.fluc_pct,
    probabilities: r.probabilities,
  }));

  const makeLocalSrm = (
    legCount: number,
    label: string,
    legs: { runner_number: number; name: string; market: string; prob: number }[],
    raw: number,
    floor: number
  ): SrmCombo => {
    const haircut = SRM_HAIRCUT_BY_LEGS[legCount] ?? 0.62;
    const minOdds = SRM_MIN_ODDS_BY_LEGS[legCount] ?? 5.5;
    const est = Math.round(Math.max(floor, raw * haircut) * 100) / 100;
    let skipped = false;
    let skip_reason: string | null = null;
    let skip_badge: string | null = null;
    if (fieldSize < 5) {
      skipped = true;
      skip_reason = 'Skipped: Field size < 5 min for SRM';
      skip_badge = 'SKIP · MIN FIELD 5';
    } else if (fieldSize < 6 && legCount >= 3) {
      skipped = true;
      skip_reason = 'Skipped: Top 4 SRM requires 6+ runners';
      skip_badge = 'SKIP · MIN FIELD 6';
    } else if (est < minOdds) {
      skipped = true;
      skip_reason = `Skipped: Est. odds $${est.toFixed(2)} < $${minOdds.toFixed(2)} min (low payout)`;
      skip_badge = 'SKIP · LOW ODDS';
    }
    return {
      leg_count: legCount,
      label,
      legs,
      raw_harville_odds: Math.round(raw * 100) / 100,
      haircut_factor: haircut,
      min_odds_gate: minOdds,
      estimated_odds: est,
      unit_stake: skipped ? 0 : 10,
      skipped,
      skip_reason,
      skip_badge,
    };
  };

  const srm_combos: SrmCombo[] = [];
  if (scored.length >= 2) {
    const raw = 1 / Math.max(0.01, scored[0].probabilities.top2 * scored[1].probabilities.top3);
    srm_combos.push(
      makeLocalSrm(
        2,
        '2-Leg SRM',
        [
          { runner_number: scored[0].runner_number, name: scored[0].name, market: 'Top 2', prob: scored[0].probabilities.top2 },
          { runner_number: scored[1].runner_number, name: scored[1].name, market: 'Top 3', prob: scored[1].probabilities.top3 },
        ],
        raw,
        1.25
      )
    );
  }
  if (scored.length >= 3) {
    const raw =
      1 / Math.max(0.005, scored[0].probabilities.top2 * scored[1].probabilities.top3 * scored[2].probabilities.top4);
    srm_combos.push(
      makeLocalSrm(
        3,
        '3-Leg SRM',
        [
          { runner_number: scored[0].runner_number, name: scored[0].name, market: 'Top 2', prob: scored[0].probabilities.top2 },
          { runner_number: scored[1].runner_number, name: scored[1].name, market: 'Top 3', prob: scored[1].probabilities.top3 },
          { runner_number: scored[2].runner_number, name: scored[2].name, market: 'Top 4', prob: scored[2].probabilities.top4 },
        ],
        raw,
        1.5
      )
    );
  }
  if (scored.length >= 4) {
    const raw =
      1 /
      Math.max(
        0.002,
        scored[0].probabilities.top2 *
          scored[1].probabilities.top3 *
          scored[2].probabilities.top4 *
          scored[3].probabilities.top4
      );
    srm_combos.push(
      makeLocalSrm(
        4,
        '4-Leg SRM',
        [
          { runner_number: scored[0].runner_number, name: scored[0].name, market: 'Top 2', prob: scored[0].probabilities.top2 },
          { runner_number: scored[1].runner_number, name: scored[1].name, market: 'Top 3', prob: scored[1].probabilities.top3 },
          { runner_number: scored[2].runner_number, name: scored[2].name, market: 'Top 4', prob: scored[2].probabilities.top4 },
          { runner_number: scored[3].runner_number, name: scored[3].name, market: 'Top 4', prob: scored[3].probabilities.top4 },
        ],
        raw,
        1.5
      )
    );
  }

  const nums = scored.map((r) => r.runner_number);
  const nActive = nums.length;
  const slug = input.meeting_name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  const todayStr = input.date || new Date().toISOString().slice(0, 10);

  // Strictly live-market-priced normalized win probs for Harville exotic dividend gating (0.79 TAB pool factor)
  const liveEntries = scored.filter((r) => r.live_win > 1).map((r) => 1 / r.live_win);
  const fallbackP = liveEntries.length > 0 ? Math.min(...liveEntries) * 0.5 : 1 / Math.max(nActive, 1);
  const rawExMkt = scored.map((r) => (r.live_win > 1 ? 1 / r.live_win : Math.max(0.005, fallbackP)));
  const exMktSum = rawExMkt.reduce((a, b) => a + b, 0) || 1;
  const mktProbByNum = new Map<number, number>();
  const liveWinByNum = new Map<number, number>();
  scored.forEach((r, idx) => {
    mktProbByNum.set(r.runner_number, rawExMkt[idx] / exMktSum);
    liveWinByNum.set(r.runner_number, r.live_win);
  });

  const harvilleOrderProb = (order: number[]) => {
    let p = 1;
    let rem = 1;
    for (const rn of order) {
      const pr = Math.max(1e-5, mktProbByNum.get(rn) ?? 0.01);
      p *= pr / Math.max(rem, 1e-5);
      rem = Math.max(1e-4, rem - pr);
    }
    return Math.max(1e-6, Math.min(0.99, p));
  };

  const isShortFav = Boolean(scored[0] && scored[0].live_win > 1 && scored[0].live_win < 2.3);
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
    anchor: number[]
  ) => {
    const display = legs.map((l) => l.join(',')).join(' / ');
    const structure = isShortFav ? 'Banker (Short Fav)' : 'Standard';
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
    let estDiv = Math.round((0.79 / harvilleOrderProb(anchor)) * 100) / 100;
    const allCombos = enumerateCombos(legs);
    allCombos.forEach((c) => {
      const cd = Math.round((0.79 / harvilleOrderProb(c)) * 100) / 100;
      if (cd < estDiv) estDiv = cd;
    });
    const estRet = Math.round(estDiv * (10 / Math.max(combosCount, 1)) * 100) / 100;
    const flexiPct = Math.round((10 / Math.max(combosCount, 1)) * 10000) / 100;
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

  const exLegs = isShortFav ? [nums.slice(0, 1), nums.slice(1, 3)] : [nums.slice(0, 2), nums.slice(0, 3)];
  const triLegs = isShortFav
    ? [nums.slice(0, 1), nums.slice(1, 4), nums.slice(1, 4)]
    : [nums.slice(0, 2), nums.slice(0, 4), nums.slice(0, 5)];
  const f4Legs = isShortFav
    ? [nums.slice(0, 1), nums.slice(1, 3), nums.slice(1, 4), nums.slice(1, 5)]
    : [nums.slice(0, 2), nums.slice(0, 4), nums.slice(0, 4), nums.slice(0, 5)];

  const top1LowOdds = Boolean(top1 && top1.live_win > 1 && top1.live_win < MIN_WIN_ODDS);
  const top1HighOdds = Boolean(top1 && top1.live_win > MAX_WIN_ODDS);
  const top1WinSkipped = top1LowOdds || top1HighOdds;
  const top1SkipBadge = top1LowOdds
    ? 'SKIP · ODDS-ON < $1.50'
    : top1HighOdds
    ? 'SKIP · MAX ODDS > $15'
    : null;
  const top1SkipReason = top1LowOdds && top1
    ? `Skipped: Live odds $${top1.live_win.toFixed(2)} < $${MIN_WIN_ODDS.toFixed(2)} min (heavy odds-on)`
    : top1HighOdds && top1
    ? `Skipped: Live odds $${top1.live_win.toFixed(2)} > $${MAX_WIN_ODDS.toFixed(2)} max cap (longshot excluded)`
    : null;

  const localExacta = nActive >= 2 ? buildLocalExotic('Exacta', 6, exLegs, isShortFav ? 2 : 4, nums.slice(0, 2)) : null;
  const localTrifecta = nActive >= 3 ? buildLocalExotic('Trifecta', 7, triLegs, isShortFav ? 6 : 18, nums.slice(0, 3)) : null;
  const localFirst4 = nActive >= 4 ? buildLocalExotic('First 4', 8, f4Legs, isShortFav ? 8 : 24, nums.slice(0, 4)) : null;

  return {
    race_id: `manual-${slug}-r${input.race_number}-${Date.now()}`,
    model_version: 'v1.2',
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
    win_selection: top1
      ? {
          runner_number: top1.runner_number,
          name: top1.name,
          barrier: top1.barrier,
          jockey: top1.jockey,
          trainer: top1.trainer,
          composite_score: top1.composite_score,
          win_prob_pct: Math.round(top1.probabilities.win * 1000) / 10,
          rated_price: top1.rated_price,
          opening_price: top1.opening_win,
          live_price: top1.live_win,
          is_value_overlay: top1.is_value_overlay,
          edge_pct: top1.edge_pct,
          market_fluc: top1.market_fluc,
          unit_stake: top1WinSkipped ? 0 : 10,
          skipped: top1WinSkipped,
          skip_badge: top1SkipBadge,
          skip_reason: top1SkipReason,
        }
      : null,
    top_10,
    srm_combos: [],
    exotics: {
      exacta: localExacta ? { ...localExacta, passive_shadow: true } : null,
      trifecta: localTrifecta ? { ...localTrifecta, passive_shadow: true } : null,
      first4: localFirst4 ? { ...localFirst4, passive_shadow: true } : null,
    },
    pre_jump_analyzed: true,
    is_manual_upload: true,
  };
}
