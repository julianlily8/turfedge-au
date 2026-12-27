import type { MeetingDoc, QuaddieSubstitution, RaceDoc, SettledExoticBet, SettlementDoc } from './types';
import { FACTOR_DEFINITIONS } from './localScorer23pt';

export interface CoverageAuditStats {
  trackedSettled: number;
  trackedFinished: number;
  missingRaces: string[];
  quaddiesSettled: number;
  quaddiesEligible: number;
  missingQuaddies: string[];
  untrackedNoPick: number;
  upcomingTracked: number;
  abandonedCount: number;
}

function parseStartTimeMs(ts?: string): number | null {
  if (!ts) return null;
  let cleaned = ts.trim();
  if (cleaned.endsWith(' UTC')) {
    cleaned = cleaned.slice(0, -4).trim().replace(' ', 'T').replace(' +0000', 'Z');
  }
  const ms = Date.parse(cleaned);
  return Number.isNaN(ms) ? null : ms;
}

function isRaceAbandoned(r: RaceDoc): boolean {
  return (r.status || '').trim().toLowerCase() === 'abandoned';
}

function isRaceFinished(r: RaceDoc, nowMs: number): boolean {
  if (isRaceAbandoned(r)) return false;
  const st = (r.status || '').trim().toLowerCase();
  if (r.settled || ['final', 'settled', 'closed', 'paying'].includes(st)) return true;
  if (r.results && r.results.length > 0) return true;
  const startMs = parseStartTimeMs(r.advertised_start);
  if (startMs !== null && nowMs - startMs > 15 * 60 * 1000) return true;
  return false;
}

export function computeCoverageAudit(
  meetings: MeetingDoc[],
  races: RaceDoc[],
  settlements: SettlementDoc[],
  scopeDate?: string
): CoverageAuditStats {
  const nowMs = Date.now();
  const scopedRaces = scopeDate ? races.filter((r) => r.date === scopeDate) : races;
  const scopedMeetings = scopeDate ? meetings.filter((m) => m.date === scopeDate) : meetings;
  const scopedSettlements = scopeDate ? settlements.filter((s) => s.date === scopeDate) : settlements;

  const settledRaceIds = new Set(
    scopedSettlements.filter((s) => s.kind === 'race' && s.race_id).map((s) => s.race_id as string)
  );
  const settledQuaddieKeys = new Set(
    scopedSettlements
      .filter((s) => s.kind === 'quaddie')
      .map((s) => `${s.date}_${s.meeting_slug}`)
  );

  let trackedFinished = 0;
  let trackedSettled = 0;
  let untrackedNoPick = 0;
  let upcomingTracked = 0;
  let abandonedCount = 0;
  const missingRaces: string[] = [];

  const raceById = new Map<string, RaceDoc>();
  scopedRaces.forEach((r) => {
    raceById.set(r.race_id, r);
    if (isRaceAbandoned(r)) {
      abandonedCount += 1;
      return;
    }
    const isTracked = Boolean(r.pre_jump_analyzed || r.baseline_analyzed);
    const finished = isRaceFinished(r, nowMs);
    if (isTracked) {
      if (finished) {
        trackedFinished += 1;
        if (settledRaceIds.has(r.race_id)) {
          trackedSettled += 1;
        } else {
          missingRaces.push(`${r.meeting_name} R${r.race_number} (${r.date})`);
        }
      } else {
        upcomingTracked += 1;
      }
    } else if (finished) {
      untrackedNoPick += 1;
    }
  });

  let quaddiesEligible = 0;
  let quaddiesSettled = 0;
  const missingQuaddies: string[] = [];

  scopedMeetings.forEach((m) => {
    const mKey = `${m.date}_${m.meeting_slug}`;
    const hasSettledQ = settledQuaddieKeys.has(mKey);
    const legs = m.quaddie_ticket?.legs || [];
    const all4LegsTrackedAndFinished =
      legs.length === 4 &&
      legs.every((leg) => {
        const r = raceById.get(leg.race_id);
        return Boolean(r && !isRaceAbandoned(r) && (r.pre_jump_analyzed || r.baseline_analyzed) && isRaceFinished(r, nowMs));
      });

    if (all4LegsTrackedAndFinished || hasSettledQ) {
      quaddiesEligible += 1;
      if (hasSettledQ) {
        quaddiesSettled += 1;
      } else {
        missingQuaddies.push(`${m.display_name || m.name} (${m.date})`);
      }
    }
  });

  return {
    trackedSettled,
    trackedFinished,
    missingRaces,
    quaddiesSettled,
    quaddiesEligible,
    missingQuaddies,
    untrackedNoPick,
    upcomingTracked,
    abandonedCount,
  };
}

export type RollingWindow = 'all' | '50' | '25';
export type ModelVersionView = 'all' | 'v1.0' | 'v1.1' | 'v1.2';

export const V1_1_START_DATE = '2026-12-06';
export const V1_2_START_DATE = '2026-12-22';
export const ALL_AU_STATES = ['NSW', 'VIC', 'QLD', 'SA', 'WA', 'TAS', 'ACT', 'NT'] as const;
export const CORE_PROFITABLE_STATES: string[] = ['VIC', 'NSW', 'QLD', 'WA', 'SA'];
export const CORE_PROFITABLE_CATEGORIES: string[] = ['win_all', 'win_overlay'];
export const CORE_UNIQUE_ROLLUP_CATEGORIES: string[] = ['win_all'];
export const RETIRED_SRM_CATEGORIES: string[] = ['srm_2leg', 'srm_3leg', 'srm_4leg'];
export const PASSIVE_SHADOW_CATEGORIES: string[] = ['exacta', 'trifecta', 'first4', 'quaddie'];

export interface ProfitabilityFilters {
  states: string[];       // [] = All States; non-empty = subset of ALL_AU_STATES
  trackCondition: string; // 'All' | 'Firm' | 'Good' | 'Soft' | 'Heavy'
  distanceBand: string;   // 'All' | 'Sprint' | 'Middle' | 'Staying'
  flucDirection: string;  // 'All' | 'Firmer' | 'Steady' | 'Drifter'
  tier: string;           // 'All' | 'Metro' | 'Provincial' | 'Country Feature'
}

export function getSettlementModelVersion(s: SettlementDoc): 'v1.0' | 'v1.1' | 'v1.2' {
  if (s.model_version === 'v1.2') return 'v1.2';
  if (s.model_version === 'v1.1') return 'v1.1';
  if (s.model_version === 'v1.0') return 'v1.0';
  if (s.date && s.date >= V1_2_START_DATE) return 'v1.2';
  return s.date && s.date >= V1_1_START_DATE ? 'v1.1' : 'v1.0';
}

export function applyModelVersionView(
  settlements: SettlementDoc[],
  view: ModelVersionView
): SettlementDoc[] {
  if (view === 'all') return settlements;
  if (view === 'v1.2') {
    return settlements.filter((s) => getSettlementModelVersion(s) === 'v1.2');
  }
  if (view === 'v1.1') {
    return settlements.filter((s) => getSettlementModelVersion(s) === 'v1.1');
  }
  // 'v1.0' Uncalibrated control: keep historical <2026-12-06 records + project 2026-12-06+ (v1.1 & v1.2) via shadow_v1_0
  const out: SettlementDoc[] = [];
  for (const s of settlements) {
    if (getSettlementModelVersion(s) === 'v1.0') {
      out.push(s);
      continue;
    }
    const sh = s.shadow_v1_0;
    if (!sh) continue;
    if (s.kind === 'quaddie') {
      if (!sh.quaddie) continue;
      out.push({
        ...s,
        model_version: 'v1.0',
        quaddie: sh.quaddie,
      });
    } else {
      out.push({
        ...s,
        model_version: 'v1.0',
        fluc_direction: sh.fluc_direction || s.fluc_direction,
        win_all: sh.win_all ?? null,
        win_overlay: sh.win_overlay ?? null,
        win_skipped_reason: sh.win_skipped_reason ?? null,
        top_runner_won: sh.top_runner_won ?? null,
        srm: sh.srm || [],
        exacta: sh.exacta ?? null,
        trifecta: sh.trifecta ?? null,
        first4: sh.first4 ?? null,
        top_runner_factor_scores: sh.top_runner_factor_scores || s.top_runner_factor_scores,
        top_runner_factor_populated: sh.top_runner_factor_populated || s.top_runner_factor_populated,
      });
    }
  }
  return out;
}

export interface StateBetMetric {
  bets: number;
  wins: number;
  netProfit: number;
  potPct: number;
}

export interface StateCoverageRow {
  state: string;
  raceCount: number;
  avgLiveFactors: number;
  totalFactors: number;
  hasTrialsAndStewards: boolean;
  winAll: StateBetMetric;
  winOverlay: StateBetMetric;
  exacta: StateBetMetric;
  srm2: StateBetMetric;
  srm3: StateBetMetric;
  srm4: StateBetMetric;
  trifecta: StateBetMetric;
  first4: StateBetMetric;
  quaddie: StateBetMetric;
}

export interface BetCategoryMetrics {
  key: string;
  label: string;
  bets: number;
  wins: number;
  strikeRatePct: number;
  totalStaked: number;
  totalReturn: number;
  netProfit: number;
  potPct: number;
}

export interface CumulativePoint {
  label: string;
  date: string;
  winAllCum: number;
  winOverlayCum: number;
  srm2Cum: number;
  srm3Cum: number;
  srm4Cum: number;
  exactaCum: number;
  trifectaCum: number;
  first4Cum: number;
  quaddieCum: number;
}

const SHORT_VENUE_MAP: Record<string, string> = {
  mornington: 'Morn',
  hawkesbury: 'Hawk',
  geelong: 'Geel',
  ipswich: 'Ipsw',
  launceston: 'Laun',
  wyong: 'Wyong',
  flemington: 'Flem',
  randwick: 'Rand',
  rosehill: 'Rose',
  caulfield: 'Caul',
  sandown: 'Sand',
  doomben: 'Doom',
  'eagle farm': 'EF',
  'moonee valley': 'MV',
  'the valley': 'MV',
  'warwick farm': 'WF',
  canterbury: 'Cant',
  kensington: 'Kens',
  'kembla grange': 'Kembla',
  newcastle: 'Newc',
  gosford: 'Gosf',
  pakenham: 'Pak',
  cranbourne: 'Cran',
  bendigo: 'Bend',
  ballarat: 'Ball',
  morphettville: 'Morph',
  ascot: 'Ascot',
  belmont: 'Belm',
  'sunshine coast': 'SCst',
  'gold coast': 'GCst',
  hobart: 'Hob',
  canberra: 'Canb',
  warrnambool: 'Warrn',
  wodonga: 'Wod',
  traralgon: 'Trar',
  queanbeyan: 'Qbyn',
  albury: 'Alb',
  wagga: 'Wagga',
  scone: 'Scone',
  grafton: 'Graf',
};

export function formatShortVenue(meetingName: string): string {
  const cleaned = (meetingName || '')
    .replace(/^(ladbrokes|sportsbet|tab|royal|bet365|thomas farms|southside)\s+/i, '')
    .trim();
  const key = cleaned.toLowerCase();
  if (SHORT_VENUE_MAP[key]) return SHORT_VENUE_MAP[key];
  const firstWord = cleaned.split(/\s+/)[0] || cleaned;
  return firstWord.length <= 5 ? firstWord : firstWord.slice(0, 4);
}

export const MIN_SAMPLE_WINS_FOR_TUNING = 100;

export const COMBINED_CATEGORY_OPTIONS: { key: string; shortLabel: string }[] = [
  { key: 'win_all', shortLabel: 'Win (All)' },
  { key: 'win_overlay', shortLabel: 'Win (Overlays)' },
  { key: 'srm_2leg', shortLabel: '2-Leg SRM' },
  { key: 'srm_3leg', shortLabel: '3-Leg SRM' },
  { key: 'srm_4leg', shortLabel: '4-Leg SRM' },
  { key: 'exacta', shortLabel: 'Exacta' },
  { key: 'trifecta', shortLabel: 'Trifecta' },
  { key: 'first4', shortLabel: 'First 4' },
  { key: 'quaddie', shortLabel: 'Quaddie' },
];

export function formatOrdinal(
  pos?: number | null,
  isVoid?: boolean,
  isScratched?: boolean
): string {
  if (isScratched) return 'SCR';
  if (isVoid) return 'VOID';
  if (pos === null || pos === undefined || pos <= 0 || Number.isNaN(pos)) {
    return 'Unplaced';
  }
  const n = Math.trunc(pos);
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`;
  switch (n % 10) {
    case 1:
      return `${n}st`;
    case 2:
      return `${n}nd`;
    case 3:
      return `${n}rd`;
    default:
      return `${n}th`;
  }
}

export interface FactorDiagnostic {
  key: string;
  label: string;
  category: string;
  sampleCount: number;
  populatedCount: number;
  coveragePct: number;
  populatedPct: number;
  nonNeutralCount: number;
  hasLiveData: boolean;
  avgWinScore: number;
  avgLossScore: number;
  edgeDelta: number;
  highScorePotPct: number | null;
  recommendation: 'Boost Weight' | 'Keep' | 'Trim Weight' | 'Low Sample';
}

export interface LedgerBetDetail {
  betKey: string;
  shortTag: string;
  label: string;
  status: 'W' | 'L' | 'VOID';
  stake: number;
  officialOdds: number | null;
  effectiveReturn: number;
  profit: number;
  isFlexi: boolean;
  flexiPct?: number;
  isPartial?: boolean;
  refund?: number;
  combosOrig?: number;
  combosLive?: number;
  scratchedRunners?: number[];
  hasSubstitutions?: boolean;
  substitutions?: QuaddieSubstitution[];
  abandonedLegs?: number[];
  hitCount?: number;
  overrideKey: string;
  hasOverride: boolean;
  comboText: string;
  subText?: string;
}

export function isExoticVoid(bet?: SettledExoticBet | null): boolean {
  if (!bet) return true;
  if (bet.void || bet.skipped) return true;
  if ((bet.status || '').toUpperCase() === 'VOID') return true;
  if (typeof bet.combos_live === 'number' && bet.combos_live <= 0) return true;
  const eff = bet.effective_stake !== undefined && bet.effective_stake !== null ? bet.effective_stake : bet.stake;
  return typeof eff === 'number' && eff <= 0;
}

export function getEffectiveStake(bet?: SettledExoticBet | null): number {
  if (!bet || isExoticVoid(bet)) return 0;
  if (typeof bet.effective_stake === 'number' && !Number.isNaN(bet.effective_stake)) {
    return Math.round(bet.effective_stake * 100) / 100;
  }
  if (typeof bet.stake === 'number' && !Number.isNaN(bet.stake)) {
    return Math.round(bet.stake * 100) / 100;
  }
  return 10.0;
}

export function getLedgerBetDetails(
  s: SettlementDoc,
  overrides: OddsOverrideMap
): LedgerBetDetail[] {
  const items: LedgerBetDetail[] = [];

  if (s.win_all && !s.win_all.skipped) {
    const isVoid = Boolean(
      s.win_all.void ||
        s.win_all.scratched ||
        s.win_all.stake <= 0
    );
    const oKey = overrideKey(s.settlement_id, 'win_all');
    const ov = overrides[oKey];
    const ret = isVoid ? 0 : effectiveReturn(s.win_all.won, s.win_all.stake, s.win_all.return, ov);
    const stake = isVoid ? 0 : s.win_all.stake;
    items.push({
      betKey: 'win_all',
      shortTag: 'Win',
      label: 'Win (All)',
      status: isVoid ? 'VOID' : s.win_all.won ? 'W' : 'L',
      stake,
      officialOdds: s.win_all.settled_odds > 0 ? s.win_all.settled_odds : null,
      effectiveReturn: ret,
      profit: Math.round((ret - stake) * 100) / 100,
      isFlexi: false,
      overrideKey: oKey,
      hasOverride: ov !== undefined,
      comboText: `#${s.win_all.runner_number} ${s.win_all.runner_name} (${
        s.win_all.won
          ? '1st'
          : formatOrdinal(s.win_all.finish_position, isVoid, s.win_all.scratched)
      })`,
      subText: [
        `Rated $${s.win_all.rated_price?.toFixed(2) ?? '—'}`,
        `SP $${s.win_all.settled_odds.toFixed(2)}`,
        s.win_all.top_fluc ? `Top Fluc $${s.win_all.top_fluc.toFixed(2)}` : null,
        s.win_all.betfair_bsp ? `BSP $${s.win_all.betfair_bsp.toFixed(2)}` : null,
      ]
        .filter(Boolean)
        .join(' · '),
    });
  }

  if (s.win_overlay && !s.win_overlay.skipped) {
    const isVoid = Boolean(
      s.win_overlay.void ||
        s.win_overlay.scratched ||
        s.win_overlay.stake <= 0
    );
    const oKey = overrideKey(s.settlement_id, 'win_all');
    const ov = overrides[oKey];
    const ret = isVoid ? 0 : effectiveReturn(s.win_overlay.won, s.win_overlay.stake, s.win_overlay.return, ov);
    const stake = isVoid ? 0 : s.win_overlay.stake;
    items.push({
      betKey: 'win_overlay',
      shortTag: 'Overlay (Subset)',
      label: 'Win (Value Overlay — Subset)',
      status: isVoid ? 'VOID' : s.win_overlay.won ? 'W' : 'L',
      stake,
      officialOdds: s.win_overlay.settled_odds > 0 ? s.win_overlay.settled_odds : null,
      effectiveReturn: ret,
      profit: Math.round((ret - stake) * 100) / 100,
      isFlexi: false,
      overrideKey: oKey,
      hasOverride: ov !== undefined,
      comboText: `#${s.win_overlay.runner_number} ${s.win_overlay.runner_name} (Value Overlay)`,
      subText: [
        `Live $${s.win_overlay.live_price?.toFixed(2) ?? '—'} > Rated $${s.win_overlay.rated_price?.toFixed(2) ?? '—'}`,
        `SP $${s.win_overlay.settled_odds.toFixed(2)}`,
        s.win_overlay.top_fluc ? `Top Fluc $${s.win_overlay.top_fluc.toFixed(2)}` : null,
      ]
        .filter(Boolean)
        .join(' · '),
    });
  }

  (s.srm || []).forEach((srm) => {
    if (srm.skipped || (srm.stake <= 0 && !srm.void)) return;
    const betKey = `srm_${srm.leg_count}leg`;
    const isVoid = Boolean(srm.void || srm.stake <= 0);
    const oKey = overrideKey(s.settlement_id, betKey);
    const ov = overrides[oKey];
    const ret = isVoid ? 0 : effectiveReturn(srm.won, srm.stake, srm.return, ov);
    const stake = isVoid ? 0 : srm.stake;
    items.push({
      betKey,
      shortTag: `${srm.leg_count}L`,
      label: `${srm.leg_count}-Leg SRM`,
      status: isVoid ? 'VOID' : srm.won ? 'W' : 'L',
      stake,
      officialOdds: srm.settled_odds > 0 ? srm.settled_odds : null,
      effectiveReturn: ret,
      profit: Math.round((ret - stake) * 100) / 100,
      isFlexi: false,
      overrideKey: oKey,
      hasOverride: ov !== undefined,
      comboText: (srm.legs || []).map((l) => `#${l.runner_number} ${l.name} (${l.market})`).join(' + '),
      subText: `${(srm.haircut_factor ?? 0.75).toFixed(2)}x est. $${srm.settled_odds.toFixed(2)} (raw Harville $${srm.raw_harville_odds.toFixed(2)})`,
    });
  });

  const exoticSpecs: { key: 'exacta' | 'trifecta' | 'first4'; shortTag: string; label: string }[] = [
    { key: 'exacta', shortTag: 'Ex', label: 'Exacta' },
    { key: 'trifecta', shortTag: 'Tri', label: 'Trifecta' },
    { key: 'first4', shortTag: 'F4', label: 'First 4' },
  ];

  exoticSpecs.forEach(({ key, shortTag, label }) => {
    const bet = s[key];
    if (!bet || bet.skipped) return;
    const isVoid = isExoticVoid(bet);
    const effStake = isVoid ? 0 : getEffectiveStake(bet);
    const origStake = bet.original_stake ?? 10;
    const refundAmt =
      typeof bet.refund === 'number'
        ? Math.round(bet.refund * 100) / 100
        : isVoid
        ? Math.round(origStake * 100) / 100
        : effStake > 0 && effStake < origStake - 0.005
        ? Math.round((origStake - effStake) * 100) / 100
        : 0;
    const isPartial = Boolean(
      !isVoid &&
        (bet.partial_refund ||
          (bet.status || '').toUpperCase() === 'PARTIAL' ||
          (typeof bet.combos_orig === 'number' &&
            typeof bet.combos_live === 'number' &&
            bet.combos_live > 0 &&
            bet.combos_live < bet.combos_orig) ||
          refundAmt > 0.005 ||
          (effStake > 0 && effStake < origStake - 0.005))
    );
    const oKey = overrideKey(s.settlement_id, key);
    const ov = overrides[oKey];
    const ret = isVoid ? 0 : effectiveReturn(bet.won, effStake, bet.return, ov, bet.flexi_pct);
    const combosOrig = bet.combos_orig ?? bet.combinations;
    const combosLive = bet.combos_live ?? (isVoid ? 0 : bet.combinations);
    const subParts: string[] = [];
    if (isVoid) {
      subParts.push(`0/${combosOrig} live · $${refundAmt.toFixed(2)} refunded (all combos scratched)`);
    } else if (isPartial) {
      subParts.push(
        `${combosLive}/${combosOrig} live (${combosOrig} orig combos) · $${effStake.toFixed(2)} staked · $${refundAmt.toFixed(2)} ref · ${bet.flexi_pct.toFixed(1)}% flexi`
      );
    } else {
      subParts.push(`${combosOrig} combos · ${bet.flexi_pct.toFixed(1)}% flexi`);
    }
    if (bet.scratched_runners && bet.scratched_runners.length > 0) {
      subParts.push(`SCR: ${bet.scratched_runners.map((n) => `#${n}`).join(', ')}`);
    }
    if (bet.dividend) {
      subParts.push(`Official Div $${bet.dividend.toFixed(2)}`);
    }
    items.push({
      betKey: key,
      shortTag,
      label: `${label} ($10 Flexi)`,
      status: isVoid ? 'VOID' : bet.won ? 'W' : 'L',
      stake: effStake,
      officialOdds: bet.dividend && bet.dividend > 0 ? bet.dividend : null,
      effectiveReturn: ret,
      profit: Math.round((ret - effStake) * 100) / 100,
      isFlexi: true,
      flexiPct: bet.flexi_pct,
      isPartial,
      refund: refundAmt,
      combosOrig,
      combosLive,
      scratchedRunners: bet.scratched_runners,
      overrideKey: oKey,
      hasOverride: ov !== undefined,
      comboText: bet.display,
      subText: subParts.join(' · '),
    });
  });

  if (s.quaddie && !s.quaddie.skipped) {
    const q = s.quaddie;
    const isVoid = isExoticVoid(q);
    const effStake = isVoid ? 0 : getEffectiveStake(q);
    const refundAmt =
      typeof q.refund === 'number'
        ? Math.round(q.refund * 100) / 100
        : isVoid
        ? Math.round((q.original_stake ?? 10) * 100) / 100
        : 0;
    const hitCount = q.hit_count && q.hit_count > 1 ? q.hit_count : 1;
    const subs = q.substitutions || [];
    const hasSubs = Boolean(q.has_substitutions || subs.length > 0);
    const abandonedLegs = q.abandoned_legs || [];
    const oKey = overrideKey(s.settlement_id, 'quaddie');
    const ov = overrides[oKey];
    const ret = isVoid
      ? 0
      : effectiveReturn(q.won, effStake, q.return, ov, q.flexi_pct, hitCount);
    const subParts: string[] = [];
    if (isVoid) {
      subParts.push(`Abandoned Quaddie · $${refundAmt.toFixed(2)} refunded`);
    } else {
      subParts.push(`${q.legs_won ?? 0}/4 legs · ${q.combos_orig ?? q.combinations} combos · ${q.flexi_pct.toFixed(1)}% flexi`);
      if (abandonedLegs.length > 0) {
        subParts.push(`FD legs: ${abandonedLegs.map((r) => `R${r}`).join(', ')} abandoned`);
      }
      if (q.won && hitCount > 1) {
        subParts.push(`${hitCount}× duplicate share`);
      }
      if (q.dividend) {
        subParts.push(`Official Div $${q.dividend.toFixed(2)}`);
      }
    }
    if (hasSubs) {
      const subText = subs
        .map((sub) => {
          const legLbl = sub.race_number ? `R${sub.race_number}` : `L${sub.leg}`;
          const target = sub.sub !== null && sub.sub !== undefined ? `#${sub.sub}` : 'UNRESOLVED';
          return `${legLbl} #${sub.scratched}→${target}${sub.duplicate_share ? ' (2× share)' : ''}`;
        })
        .join(', ');
      subParts.push(`SUB: ${subText}`);
    }
    items.push({
      betKey: 'quaddie',
      shortTag: 'Quad',
      label: 'Quaddie ($10 Flexi)',
      status: isVoid ? 'VOID' : q.won ? 'W' : 'L',
      stake: effStake,
      officialOdds: q.dividend && q.dividend > 0 ? q.dividend : null,
      effectiveReturn: ret,
      profit: Math.round((ret - effStake) * 100) / 100,
      isFlexi: true,
      flexiPct: q.flexi_pct,
      refund: refundAmt,
      combosOrig: q.combos_orig ?? q.combinations,
      hasSubstitutions: hasSubs,
      substitutions: subs,
      abandonedLegs,
      hitCount,
      overrideKey: oKey,
      hasOverride: ov !== undefined,
      comboText: q.display,
      subText: subParts.join(' · '),
    });
  }

  return items;
}

const OVERRIDES_STORAGE_KEY = 'turfedge_actual_odds_overrides_v1';

export type OddsOverrideMap = Record<string, number>;

export function loadOddsOverrides(): OddsOverrideMap {
  try {
    const raw = localStorage.getItem(OVERRIDES_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as OddsOverrideMap) : {};
  } catch {
    return {};
  }
}

export function saveOddsOverrides(map: OddsOverrideMap): void {
  try {
    localStorage.setItem(OVERRIDES_STORAGE_KEY, JSON.stringify(map));
  } catch {
    // ignore storage quota issues
  }
}

export function overrideKey(settlementId: string, betKey: string): string {
  return `${settlementId}::${betKey}`;
}

const FALLBACK_VENUE_STATE: Record<string, string> = {
  wyong: 'NSW',
  hawkesbury: 'NSW',
  canterbury: 'NSW',
  'canterbury park': 'NSW',
  randwick: 'NSW',
  'royal randwick': 'NSW',
  rosehill: 'NSW',
  'warwick farm': 'NSW',
  newcastle: 'NSW',
  gosford: 'NSW',
  'kembla grange': 'NSW',
  geelong: 'VIC',
  'ladbrokes geelong': 'VIC',
  mornington: 'VIC',
  pakenham: 'VIC',
  flemington: 'VIC',
  caulfield: 'VIC',
  sandown: 'VIC',
  'moonee valley': 'VIC',
  cranbourne: 'VIC',
  bendigo: 'VIC',
  ballarat: 'VIC',
  ipswich: 'QLD',
  doomben: 'QLD',
  'eagle farm': 'QLD',
  'sunshine coast': 'QLD',
  'gold coast': 'QLD',
  launceston: 'TAS',
  hobart: 'TAS',
  morphettville: 'SA',
  ascot: 'WA',
  belmont: 'WA',
  warrnambool: 'VIC',
  wodonga: 'VIC',
  traralgon: 'VIC',
  queanbeyan: 'NSW',
  albury: 'NSW',
  wagga: 'NSW',
  scone: 'NSW',
  grafton: 'NSW',
  'coffs harbour': 'NSW',
  tamworth: 'NSW',
  dubbo: 'NSW',
  mudgee: 'NSW',
  rockhampton: 'QLD',
  townsville: 'QLD',
  toowoomba: 'QLD',
  kalgoorlie: 'WA',
  bunbury: 'WA',
  pinjarra: 'WA',
  devonport: 'TAS',
  canberra: 'ACT',
  darwin: 'NT',
  'fannie bay': 'NT',
  'alice springs': 'NT',
  'murray bridge': 'SA',
  gawler: 'SA',
  strathalbyn: 'SA',
};

export function buildStateLookup(
  auditMeetings: MeetingDoc[] = [],
  auditRaces: RaceDoc[] = []
): Map<string, string> {
  const map = new Map<string, string>();
  auditMeetings.forEach((m) => {
    const st = (m.state || '').trim().toUpperCase();
    if (!st) return;
    if (m.date && m.meeting_slug) map.set(`${m.date}_${m.meeting_slug}`, st);
    if (m.meeting_slug) map.set(m.meeting_slug.toLowerCase(), st);
    if (m.name) map.set(m.name.toLowerCase(), st);
    if (m.display_name) map.set(m.display_name.toLowerCase(), st);
  });
  auditRaces.forEach((r) => {
    const st = (r.state || '').trim().toUpperCase();
    if (!st) return;
    if (r.race_id) map.set(r.race_id, st);
    if (r.date && r.meeting_slug) map.set(`${r.date}_${r.meeting_slug}`, st);
    if (r.meeting_slug) map.set(r.meeting_slug.toLowerCase(), st);
    if (r.meeting_name) map.set(r.meeting_name.toLowerCase(), st);
  });
  return map;
}

export function resolveSettlementState(
  s: SettlementDoc,
  stateLookup: Map<string, string>
): string {
  if (s.race_id && stateLookup.has(s.race_id)) return stateLookup.get(s.race_id)!;
  if (s.date && s.meeting_slug && stateLookup.has(`${s.date}_${s.meeting_slug}`)) {
    return stateLookup.get(`${s.date}_${s.meeting_slug}`)!;
  }
  if (s.meeting_slug && stateLookup.has(s.meeting_slug.toLowerCase())) {
    return stateLookup.get(s.meeting_slug.toLowerCase())!;
  }
  const mName = (s.meeting_name || '').trim().toLowerCase();
  if (mName && stateLookup.has(mName)) return stateLookup.get(mName)!;
  if (mName && FALLBACK_VENUE_STATE[mName]) return FALLBACK_VENUE_STATE[mName];
  const slug = (s.meeting_slug || '').trim().toLowerCase();
  if (slug && FALLBACK_VENUE_STATE[slug]) return FALLBACK_VENUE_STATE[slug];
  return 'AUS';
}

export function filterSettlements(
  settlements: SettlementDoc[],
  filters: ProfitabilityFilters,
  stateLookup?: Map<string, string>
): SettlementDoc[] {
  const lookup = stateLookup || new Map<string, string>();
  const stateSet = filters.states && filters.states.length > 0 ? new Set(filters.states) : null;
  return settlements.filter((s) => {
    if (stateSet) {
      const st = resolveSettlementState(s, lookup);
      if (!stateSet.has(st)) return false;
    }
    if (filters.tier !== 'All' && s.tier !== filters.tier) return false;
    if (filters.trackCondition !== 'All' && s.track_condition_band !== filters.trackCondition) return false;
    // Quaddies span multiple distances/flucs, include them unless distance/fluc filter explicitly excludes
    if (s.kind === 'race') {
      if (filters.distanceBand !== 'All' && s.distance_band !== filters.distanceBand) return false;
      if (filters.flucDirection !== 'All' && s.fluc_direction !== filters.flucDirection) return false;
    }
    return true;
  });
}

export function applyRollingWindow(
  settlements: SettlementDoc[],
  window: RollingWindow
): SettlementDoc[] {
  if (window === 'all') return settlements;
  const limit = window === '25' ? 25 : 50;
  const raceDocs = settlements
    .filter((s) => s.kind === 'race')
    .sort(
      (a, b) =>
        (a.date || '').localeCompare(b.date || '') ||
        (a.meeting_slug || '').localeCompare(b.meeting_slug || '') ||
        (a.race_number || 0) - (b.race_number || 0)
    );
  const slicedRaces = raceDocs.slice(-limit);
  const includedRaceIds = new Set(slicedRaces.map((r) => r.settlement_id));
  const includedMeetingDates = new Set(slicedRaces.map((r) => `${r.date}_${r.meeting_slug}`));
  return settlements.filter((s) => {
    if (s.kind === 'race') return includedRaceIds.has(s.settlement_id);
    return includedMeetingDates.has(`${s.date}_${s.meeting_slug}`);
  });
}

function effectiveReturn(
  won: boolean,
  stake: number,
  defaultReturn: number,
  overrideOdds?: number,
  flexiPct?: number,
  hitCount: number = 1
): number {
  if (!won) return 0;
  if (overrideOdds && overrideOdds > 0) {
    if (flexiPct !== undefined) {
      // Exotic/Quaddie dividend override scaled by original flexi % (and duplicate hitCount for Quaddies)
      return Math.round(overrideOdds * (flexiPct / 100) * Math.max(1, hitCount) * 100) / 100;
    }
    return Math.round(stake * overrideOdds * 100) / 100;
  }
  return defaultReturn;
}

export function hasValidWeatherWind(weather?: RaceDoc['weather'] | null): boolean {
  if (!weather) return false;
  const src = (weather.source || '').trim().toLowerCase();
  if (!src || src === 'unavailable') return false;
  const eff = (weather.effect || '').trim().toLowerCase();
  if (eff === 'no data available' || eff === 'unavailable') return false;
  const raw = weather.wind_kph ?? weather.wind_speed_kmh;
  return typeof raw === 'number' && !Number.isNaN(raw) && raw >= 0;
}

export function computeProfitability(
  settlements: SettlementDoc[],
  overrides: OddsOverrideMap,
  selectedCombinedKeys: string[] = ['win_all'],
  allowedCategoryKeys?: string[],
  auditRaces: RaceDoc[] = []
): {
  categories: BetCategoryMetrics[];
  overall: BetCategoryMetrics;
  effectiveRollupCount: number;
  dedupedOverlay: boolean;
  topVehicle: BetCategoryMetrics | null;
  settledRaceCount: number;
  cumulative: CumulativePoint[];
  factorDiagnostics: FactorDiagnostic[];
  totalWinCount: number;
} {
  const buckets: Record<string, { label: string; bets: number; wins: number; staked: number; ret: number }> = {
    win_all: { label: 'Win (All)', bets: 0, wins: 0, staked: 0, ret: 0 },
    win_overlay: { label: 'Win (Value Overlays Only)', bets: 0, wins: 0, staked: 0, ret: 0 },
    srm_2leg: { label: 'Same Race Multi (2-Leg · 0.75x)', bets: 0, wins: 0, staked: 0, ret: 0 },
    srm_3leg: { label: 'Same Race Multi (3-Leg · 0.68x)', bets: 0, wins: 0, staked: 0, ret: 0 },
    srm_4leg: { label: 'Same Race Multi (4-Leg · 0.62x)', bets: 0, wins: 0, staked: 0, ret: 0 },
    exacta: { label: 'Exacta ($10 Flexi)', bets: 0, wins: 0, staked: 0, ret: 0 },
    trifecta: { label: 'Trifecta ($10 Flexi)', bets: 0, wins: 0, staked: 0, ret: 0 },
    first4: { label: 'First 4 ($10 Flexi)', bets: 0, wins: 0, staked: 0, ret: 0 },
    quaddie: { label: 'Quaddie ($10 Flexi)', bets: 0, wins: 0, staked: 0, ret: 0 },
  };

  const add = (key: string, stake: number, won: boolean, ret: number, isVoid?: boolean) => {
    const b = buckets[key];
    if (!b || isVoid || stake <= 0) return;
    b.bets += 1;
    if (won) b.wins += 1;
    b.staked += stake;
    b.ret += ret;
  };

  // Chronological order for cumulative chart
  const ordered = [...settlements].sort(
    (a, b) => (a.date || '').localeCompare(b.date || '') || (a.race_number || 0) - (b.race_number || 0)
  );
  const raceHasValidWind = new Set<string>();
  auditRaces.forEach((r) => {
    if (r.race_id && hasValidWeatherWind(r.weather)) {
      raceHasValidWind.add(r.race_id);
    }
  });

  let winAllCum = 0;
  let winOverlayCum = 0;
  let srm2Cum = 0;
  let srm3Cum = 0;
  let srm4Cum = 0;
  let exactaCum = 0;
  let trifectaCum = 0;
  let first4Cum = 0;
  let quaddieCum = 0;
  let totalWinCount = 0;
  let eligibleFactorRaces = 0;
  const cumulative: CumulativePoint[] = [];

  // Factor attribution accumulators (tracks explicit `populated` input data including valid neutral 5.0 readings)
  const factorStats: Record<
    string,
    {
      populatedCount: number;
      nonNeutralCount: number;
      winScores: number[];
      lossScores: number[];
      highStaked: number;
      highRet: number;
    }
  > = {};
  FACTOR_DEFINITIONS.forEach((f) => {
    factorStats[f.key] = {
      populatedCount: 0,
      nonNeutralCount: 0,
      winScores: [],
      lossScores: [],
      highStaked: 0,
      highRet: 0,
    };
  });

  ordered.forEach((s) => {
    const winVoid = Boolean(
      s.win_all &&
        (s.win_all.void ||
          s.win_all.scratched ||
          s.win_all.skipped ||
          s.win_all.stake <= 0)
    );
    let winRet = 0;

    if (s.win_all && !winVoid) {
      const ov = overrides[overrideKey(s.settlement_id, 'win_all')];
      winRet = effectiveReturn(s.win_all.won, s.win_all.stake, s.win_all.return, ov);
      add('win_all', s.win_all.stake, s.win_all.won, winRet, false);
      winAllCum = Math.round((winAllCum + winRet - s.win_all.stake) * 100) / 100;
      if (s.win_all.won) totalWinCount += 1;
    }

    // Factor attribution across all non-void settled races (including skipped odds-on races via top_runner_won)
    const isVoidRace = Boolean(s.win_all && (s.win_all.void || s.win_all.scratched));
    if (s.kind === 'race' && !isVoidRace && (s.top_runner_factor_scores || s.top_runner_factor_populated)) {
      const fScores = s.top_runner_factor_scores || {};
      const fPop = s.top_runner_factor_populated;
      const topWon =
        s.win_all && !winVoid
          ? s.win_all.won
          : typeof s.top_runner_won === 'boolean'
          ? s.top_runner_won
          : null;
      eligibleFactorRaces += 1;

      FACTOR_DEFINITIONS.forEach((f) => {
        const st = factorStats[f.key];
        const rawScore = fScores[f.key];
        const hasNumericScore = typeof rawScore === 'number' && !Number.isNaN(rawScore);
        const isNonNeutral = hasNumericScore && Math.abs(rawScore - 5.0) > 1e-6;
        let isPopulated =
          fPop && f.key in fPop ? Boolean(fPop[f.key]) : isNonNeutral;
        if (f.key === 'wind_impact' && !isPopulated) {
          const hasWindKph = typeof s.wind_kph === 'number' && !Number.isNaN(s.wind_kph) && s.wind_kph >= 0;
          if (hasWindKph || (s.race_id && raceHasValidWind.has(s.race_id))) {
            isPopulated = true;
          }
        }

        if (isNonNeutral) st.nonNeutralCount += 1;
        if (!isPopulated) return;

        st.populatedCount += 1;
        const effScore = hasNumericScore ? rawScore : 5.0;
        if (topWon === true) st.winScores.push(effScore);
        else if (topWon === false) st.lossScores.push(effScore);

        if (s.win_all && !winVoid && effScore >= 6.8) {
          st.highStaked += s.win_all.stake;
          st.highRet += winRet;
        }
      });
    }

    if (s.win_overlay && !s.win_overlay.skipped && !winVoid) {
      const ov = overrides[overrideKey(s.settlement_id, 'win_all')];
      const ret = effectiveReturn(s.win_overlay.won, s.win_overlay.stake, s.win_overlay.return, ov);
      add('win_overlay', s.win_overlay.stake, s.win_overlay.won, ret, s.win_overlay.void);
      winOverlayCum = Math.round((winOverlayCum + ret - s.win_overlay.stake) * 100) / 100;
    }

    (s.srm || []).forEach((srm) => {
      if (srm.void || srm.skipped || srm.stake <= 0) return;
      const key = `srm_${srm.leg_count}leg`;
      const ov = overrides[overrideKey(s.settlement_id, key)];
      const ret = effectiveReturn(srm.won, srm.stake, srm.return, ov);
      add(key, srm.stake, srm.won, ret, srm.void);
      const delta = ret - srm.stake;
      if (srm.leg_count === 2) {
        srm2Cum = Math.round((srm2Cum + delta) * 100) / 100;
      } else if (srm.leg_count === 3) {
        srm3Cum = Math.round((srm3Cum + delta) * 100) / 100;
      } else if (srm.leg_count === 4) {
        srm4Cum = Math.round((srm4Cum + delta) * 100) / 100;
      }
    });

    (['exacta', 'trifecta', 'first4'] as const).forEach((exKey) => {
      const bet = s[exKey];
      if (!bet || isExoticVoid(bet)) return;
      const effStake = getEffectiveStake(bet);
      if (effStake <= 0) return;
      const ov = overrides[overrideKey(s.settlement_id, exKey)];
      const ret = effectiveReturn(bet.won, effStake, bet.return, ov, bet.flexi_pct);
      add(exKey, effStake, bet.won, ret, false);
      const delta = ret - effStake;
      if (exKey === 'exacta') {
        exactaCum = Math.round((exactaCum + delta) * 100) / 100;
      } else if (exKey === 'trifecta') {
        trifectaCum = Math.round((trifectaCum + delta) * 100) / 100;
      } else if (exKey === 'first4') {
        first4Cum = Math.round((first4Cum + delta) * 100) / 100;
      }
    });

    if (s.quaddie && !isExoticVoid(s.quaddie)) {
      const effStake = getEffectiveStake(s.quaddie);
      if (effStake > 0) {
        const ov = overrides[overrideKey(s.settlement_id, 'quaddie')];
        const hitCount = s.quaddie.hit_count && s.quaddie.hit_count > 1 ? s.quaddie.hit_count : 1;
        const ret = effectiveReturn(s.quaddie.won, effStake, s.quaddie.return, ov, s.quaddie.flexi_pct, hitCount);
        add('quaddie', effStake, s.quaddie.won, ret, false);
        quaddieCum = Math.round((quaddieCum + ret - effStake) * 100) / 100;
      }
    }

    const shortVenue = formatShortVenue(s.meeting_name);
    cumulative.push({
      label: s.kind === 'quaddie' ? `${shortVenue} Q` : `${shortVenue} R${s.race_number}`,
      date: s.date,
      winAllCum,
      winOverlayCum,
      srm2Cum,
      srm3Cum,
      srm4Cum,
      exactaCum,
      trifectaCum,
      first4Cum,
      quaddieCum,
    });
  });

  const toMetrics = (key: string, b: { label: string; bets: number; wins: number; staked: number; ret: number }): BetCategoryMetrics => {
    const net = Math.round((b.ret - b.staked) * 100) / 100;
    const pot = b.staked > 0 ? Math.round((net / b.staked) * 1000) / 10 : 0;
    const sr = b.bets > 0 ? Math.round((b.wins / b.bets) * 1000) / 10 : 0;
    return {
      key,
      label: b.label,
      bets: b.bets,
      wins: b.wins,
      strikeRatePct: sr,
      totalStaked: Math.round(b.staked * 100) / 100,
      totalReturn: Math.round(b.ret * 100) / 100,
      netProfit: net,
      potPct: pot,
    };
  };

  const categories = Object.entries(buckets).map(([k, b]) => toMetrics(k, b));
  const allowedSet = allowedCategoryKeys && allowedCategoryKeys.length > 0 ? new Set(allowedCategoryKeys) : null;

  // Combined rollup respects user-selected bet category checkboxes (within allowed scope) and NEVER
  // double-counts Win (Value Overlays Only) when Win (All) is also selected (since Overlays is a strict subset).
  const scopedSelected = selectedCombinedKeys.filter((k) => !allowedSet || allowedSet.has(k));
  const hasWinAllSelected = scopedSelected.includes('win_all');
  const dedupedOverlay = hasWinAllSelected && scopedSelected.includes('win_overlay');
  const effectiveSelectedKeys = scopedSelected.filter((k) => !(hasWinAllSelected && k === 'win_overlay'));
  const selectedSet = new Set(effectiveSelectedKeys);

  const overallTotals = categories
    .filter((c) => selectedSet.has(c.key))
    .reduce(
      (acc, c) => ({
        bets: acc.bets + c.bets,
        wins: acc.wins + c.wins,
        staked: acc.staked + c.totalStaked,
        ret: acc.ret + c.totalReturn,
      }),
      { bets: 0, wins: 0, staked: 0, ret: 0 }
    );
  const overall = toMetrics('overall', { label: 'Selected Portfolios Combined', ...overallTotals });

  // Strict delta threshold + 100-win minimum sample-size guard:
  // Always return ALL 25 factors with accurate populatedPct (including valid neutral 5.0 inputs).
  const factorDiagnostics: FactorDiagnostic[] = FACTOR_DEFINITIONS.map((f) => {
    const st = factorStats[f.key];
    const populatedCount = st.populatedCount;
    const populatedPct =
      eligibleFactorRaces > 0 ? Math.round((populatedCount / eligibleFactorRaces) * 1000) / 10 : 0;
    const hasLiveData = populatedCount > 0;
    const avgWin = st.winScores.length
      ? st.winScores.reduce((a, b) => a + b, 0) / st.winScores.length
      : hasLiveData
      ? 0
      : 5.0;
    const avgLoss = st.lossScores.length
      ? st.lossScores.reduce((a, b) => a + b, 0) / st.lossScores.length
      : hasLiveData
      ? 0
      : 5.0;
    const edgeDelta =
      st.winScores.length > 0 && st.lossScores.length > 0
        ? Math.round((avgWin - avgLoss) * 100) / 100
        : 0;
    const highScorePotPct =
      st.highStaked > 0 ? Math.round(((st.highRet - st.highStaked) / st.highStaked) * 1000) / 10 : null;

    let recommendation: FactorDiagnostic['recommendation'] = 'Low Sample';
    if (
      !hasLiveData ||
      totalWinCount < MIN_SAMPLE_WINS_FOR_TUNING ||
      st.winScores.length === 0 ||
      st.lossScores.length === 0
    ) {
      recommendation = 'Low Sample';
    } else if (edgeDelta >= 0.5) {
      recommendation = 'Boost Weight';
    } else if (edgeDelta <= -0.5) {
      recommendation = 'Trim Weight';
    } else {
      recommendation = 'Keep';
    }

    return {
      key: f.key,
      label: f.label,
      category: f.category,
      sampleCount: populatedCount,
      populatedCount,
      coveragePct: populatedPct,
      populatedPct,
      nonNeutralCount: st.nonNeutralCount,
      hasLiveData,
      avgWinScore: Math.round(avgWin * 100) / 100,
      avgLossScore: Math.round(avgLoss * 100) / 100,
      edgeDelta,
      highScorePotPct,
      recommendation,
    };
  }).sort((a, b) => Number(b.hasLiveData) - Number(a.hasLiveData) || b.populatedPct - a.populatedPct || b.edgeDelta - a.edgeDelta);

  const settledRaceCount = settlements.filter((s) => s.kind === 'race').length;
  const activeCategories = categories.filter((c) => c.bets > 0 && (!allowedSet || allowedSet.has(c.key)));
  const topVehicle =
    activeCategories.length > 0
      ? [...activeCategories].sort(
          (a, b) => b.potPct - a.potPct || b.netProfit - a.netProfit || b.bets - a.bets
        )[0]
      : null;

  return {
    categories,
    overall,
    effectiveRollupCount: effectiveSelectedKeys.length,
    dedupedOverlay,
    topVehicle,
    settledRaceCount,
    cumulative,
    factorDiagnostics,
    totalWinCount,
  };
}

export function computeStateCoverageBreakdown(
  settlements: SettlementDoc[],
  auditMeetings: MeetingDoc[],
  auditRaces: RaceDoc[],
  overrides: OddsOverrideMap
): StateCoverageRow[] {
  const stateLookup = buildStateLookup(auditMeetings, auditRaces);
  const raceById = new Map<string, RaceDoc>();
  auditRaces.forEach((r) => raceById.set(r.race_id, r));

  type RawBucket = { bets: number; wins: number; staked: number; ret: number };
  const mkBucket = (): RawBucket => ({ bets: 0, wins: 0, staked: 0, ret: 0 });
  const pushBucket = (b: RawBucket, stake: number, won: boolean, ret: number) => {
    if (stake <= 0) return;
    b.bets += 1;
    if (won) b.wins += 1;
    b.staked += stake;
    b.ret += ret;
  };

  interface Acc {
    raceCount: number;
    liveFactorSum: number;
    liveFactorSamples: number;
    hasTrialsAndStewards: boolean;
    winAll: RawBucket;
    winOverlay: RawBucket;
    exacta: RawBucket;
    srm2: RawBucket;
    srm3: RawBucket;
    srm4: RawBucket;
    trifecta: RawBucket;
    first4: RawBucket;
    quaddie: RawBucket;
  }

  const byState = new Map<string, Acc>();
  const getAcc = (st: string): Acc => {
    let acc = byState.get(st);
    if (!acc) {
      acc = {
        raceCount: 0,
        liveFactorSum: 0,
        liveFactorSamples: 0,
        hasTrialsAndStewards: st === 'NSW',
        winAll: mkBucket(),
        winOverlay: mkBucket(),
        exacta: mkBucket(),
        srm2: mkBucket(),
        srm3: mkBucket(),
        srm4: mkBucket(),
        trifecta: mkBucket(),
        first4: mkBucket(),
        quaddie: mkBucket(),
      };
      byState.set(st, acc);
    }
    return acc;
  };

  settlements.forEach((s) => {
    const st = resolveSettlementState(s, stateLookup);
    const acc = getAcc(st);

    if (s.kind === 'quaddie') {
      if (s.quaddie && !isExoticVoid(s.quaddie)) {
        const effStake = getEffectiveStake(s.quaddie);
        if (effStake > 0) {
          const ov = overrides[overrideKey(s.settlement_id, 'quaddie')];
          const hitCount = s.quaddie.hit_count && s.quaddie.hit_count > 1 ? s.quaddie.hit_count : 1;
          const ret = effectiveReturn(
            s.quaddie.won,
            effStake,
            s.quaddie.return,
            ov,
            s.quaddie.flexi_pct,
            hitCount
          );
          pushBucket(acc.quaddie, effStake, s.quaddie.won, ret);
        }
      }
      return;
    }

    if (s.kind !== 'race') return;
    acc.raceCount += 1;

    const rDoc = s.race_id ? raceById.get(s.race_id) : undefined;
    if (rDoc && rDoc.scored_runners && rDoc.scored_runners.length > 0) {
      rDoc.scored_runners.forEach((sr) => {
        const audit =
          sr.locked_audit_23pt && sr.locked_audit_23pt.length > 0
            ? sr.locked_audit_23pt
            : sr.audit_23pt || [];
        if (audit.length > 0) {
          const live = audit.filter((a) => a.populated ?? a.has_data).length;
          acc.liveFactorSum += live;
          acc.liveFactorSamples += 1;
          if (
            audit.some(
              (a) => (a.key === 'recent_trials' || a.key === 'stewards_comments') && (a.populated ?? a.has_data)
            )
          ) {
            acc.hasTrialsAndStewards = true;
          }
        }
      });
    } else if (s.top_runner_factor_populated) {
      acc.liveFactorSum += Object.values(s.top_runner_factor_populated).filter(Boolean).length;
      acc.liveFactorSamples += 1;
      if (s.top_runner_factor_populated.recent_trials || s.top_runner_factor_populated.stewards_comments) {
        acc.hasTrialsAndStewards = true;
      }
    } else if (s.top_runner_factor_scores) {
      acc.liveFactorSum += Object.keys(s.top_runner_factor_scores).length;
      acc.liveFactorSamples += 1;
    }

    const winVoid = Boolean(
      s.win_all &&
        (s.win_all.void ||
          s.win_all.scratched ||
          s.win_all.skipped ||
          s.win_all.stake <= 0)
    );
    if (s.win_all && !winVoid) {
      const ov = overrides[overrideKey(s.settlement_id, 'win_all')];
      const ret = effectiveReturn(s.win_all.won, s.win_all.stake, s.win_all.return, ov);
      pushBucket(acc.winAll, s.win_all.stake, s.win_all.won, ret);
    }
    if (s.win_overlay && !s.win_overlay.skipped && !winVoid && !s.win_overlay.void && s.win_overlay.stake > 0) {
      const ov = overrides[overrideKey(s.settlement_id, 'win_all')];
      const ret = effectiveReturn(s.win_overlay.won, s.win_overlay.stake, s.win_overlay.return, ov);
      pushBucket(acc.winOverlay, s.win_overlay.stake, s.win_overlay.won, ret);
    }

    (s.srm || []).forEach((srm) => {
      if (srm.void || srm.skipped || srm.stake <= 0) return;
      const key = `srm_${srm.leg_count}leg`;
      const ov = overrides[overrideKey(s.settlement_id, key)];
      const ret = effectiveReturn(srm.won, srm.stake, srm.return, ov);
      if (srm.leg_count === 2) pushBucket(acc.srm2, srm.stake, srm.won, ret);
      else if (srm.leg_count === 3) pushBucket(acc.srm3, srm.stake, srm.won, ret);
      else if (srm.leg_count === 4) pushBucket(acc.srm4, srm.stake, srm.won, ret);
    });

    (['exacta', 'trifecta', 'first4'] as const).forEach((exKey) => {
      const bet = s[exKey];
      if (!bet || isExoticVoid(bet)) return;
      const effStake = getEffectiveStake(bet);
      if (effStake <= 0) return;
      const ov = overrides[overrideKey(s.settlement_id, exKey)];
      const ret = effectiveReturn(bet.won, effStake, bet.return, ov, bet.flexi_pct);
      pushBucket(acc[exKey], effStake, bet.won, ret);
    });
  });

  const finishBucket = (b: RawBucket): StateBetMetric => {
    const netProfit = Math.round((b.ret - b.staked) * 100) / 100;
    const potPct = b.staked > 0 ? Math.round((netProfit / b.staked) * 1000) / 10 : 0;
    return { bets: b.bets, wins: b.wins, netProfit, potPct };
  };

  return Array.from(byState.entries())
    .map(([state, acc]) => ({
      state,
      raceCount: acc.raceCount,
      avgLiveFactors:
        acc.liveFactorSamples > 0
          ? Math.round((acc.liveFactorSum / acc.liveFactorSamples) * 10) / 10
          : 0,
      totalFactors: FACTOR_DEFINITIONS.length,
      hasTrialsAndStewards: acc.hasTrialsAndStewards,
      winAll: finishBucket(acc.winAll),
      winOverlay: finishBucket(acc.winOverlay),
      exacta: finishBucket(acc.exacta),
      srm2: finishBucket(acc.srm2),
      srm3: finishBucket(acc.srm3),
      srm4: finishBucket(acc.srm4),
      trifecta: finishBucket(acc.trifecta),
      first4: finishBucket(acc.first4),
      quaddie: finishBucket(acc.quaddie),
    }))
    .sort((a, b) => b.raceCount - a.raceCount || a.state.localeCompare(b.state));
}

export interface TopFlucOverlayBenchmark {
  bets: number;
  wins: number;
  staked: number;
  fixedSpReturn: number;
  fixedSpNet: number;
  fixedSpPotPct: number;
  avgWinFixedSp: number;
  topFlucReturn: number;
  topFlucNet: number;
  topFlucPotPct: number;
  avgWinTopFluc: number;
  netDelta: number;
  potDeltaPct: number;
  upgradedWinCount: number;
}

export function computeTopFlucOverlayBenchmark(
  settlements: SettlementDoc[],
  auditRaces: RaceDoc[] = [],
  overrides: OddsOverrideMap = {}
): TopFlucOverlayBenchmark {
  const raceById = new Map<string, RaceDoc>();
  auditRaces.forEach((r) => {
    if (r.race_id) raceById.set(r.race_id, r);
  });

  let bets = 0;
  let wins = 0;
  let staked = 0;
  let fixedSpReturn = 0;
  let topFlucReturn = 0;
  let winFixedSum = 0;
  let winTopFlucSum = 0;
  let upgradedWinCount = 0;

  for (const s of settlements) {
    if (s.kind !== 'race' || !s.win_overlay || s.win_overlay.skipped) continue;
    const wo = s.win_overlay;
    const isVoid = Boolean(
      wo.void ||
        wo.scratched ||
        wo.stake <= 0
    );
    if (isVoid) continue;

    // Resolve strictly pre-jump Top Fluc (prefer stored settlement.top_fluc, fallback to stored pre-jump race runner flucs)
    let topFluc: number | null = wo.top_fluc && wo.top_fluc > 1 ? wo.top_fluc : null;
    if (!topFluc && s.race_id) {
      const rDoc = raceById.get(s.race_id);
      const runner = rDoc?.scored_runners?.find((r) => r.runner_number === wo.runner_number);
      if (runner) {
        const cands: number[] = [];
        if (runner.top_fluc && runner.top_fluc > 1) cands.push(runner.top_fluc);
        if (runner.opening_win && runner.opening_win > 1) cands.push(runner.opening_win);
        if (runner.live_win && runner.live_win > 1) cands.push(runner.live_win);
        (runner.flucs || []).forEach((f) => {
          if (typeof f === 'number' && f > 1) cands.push(f);
        });
        if (cands.length > 0) {
          topFluc = Math.round(Math.max(...cands) * 100) / 100;
        }
      }
    }
    if (!topFluc && wo.live_price && wo.live_price > 1) {
      topFluc = Math.round(wo.live_price * 100) / 100;
    }
    if (!topFluc || topFluc <= 1) continue;

    const ov = overrides[overrideKey(s.settlement_id, 'win_all')];
    const spRet = effectiveReturn(wo.won, wo.stake, wo.return, ov);
    const tfRet = wo.won ? Math.round(wo.stake * topFluc * 100) / 100 : 0;
    const effSpOdds = ov && ov > 0 ? ov : wo.settled_odds;

    bets += 1;
    staked += wo.stake;
    fixedSpReturn += spRet;
    topFlucReturn += tfRet;
    if (wo.won) {
      wins += 1;
      winFixedSum += effSpOdds > 0 ? effSpOdds : 0;
      winTopFlucSum += topFluc;
      if (topFluc > effSpOdds + 0.005) upgradedWinCount += 1;
    }
  }

  const fixedSpNet = Math.round((fixedSpReturn - staked) * 100) / 100;
  const topFlucNet = Math.round((topFlucReturn - staked) * 100) / 100;
  const fixedSpPotPct = staked > 0 ? Math.round((fixedSpNet / staked) * 1000) / 10 : 0;
  const topFlucPotPct = staked > 0 ? Math.round((topFlucNet / staked) * 1000) / 10 : 0;
  const netDelta = Math.round((topFlucNet - fixedSpNet) * 100) / 100;
  const potDeltaPct = Math.round((topFlucPotPct - fixedSpPotPct) * 10) / 10;

  return {
    bets,
    wins,
    staked: Math.round(staked * 100) / 100,
    fixedSpReturn: Math.round(fixedSpReturn * 100) / 100,
    fixedSpNet,
    fixedSpPotPct,
    avgWinFixedSp: wins > 0 ? Math.round((winFixedSum / wins) * 100) / 100 : 0,
    topFlucReturn: Math.round(topFlucReturn * 100) / 100,
    topFlucNet,
    topFlucPotPct,
    avgWinTopFluc: wins > 0 ? Math.round((winTopFlucSum / wins) * 100) / 100 : 0,
    netDelta,
    potDeltaPct,
    upgradedWinCount,
  };
}

export interface HeadToHeadComparison {
  activeVersion: 'v1.1' | 'v1.2';
  racesCount: number;
  rankChangedCount: number;
  v11WinPotPct: number;
  v10WinPotPct: number;
  v11WinNet: number;
  v10WinNet: number;
  v11ExactaPotPct: number;
  v10ExactaPotPct: number;
}

export function computeHeadToHeadComparison(
  settlements: SettlementDoc[],
  overrides: OddsOverrideMap = {},
  targetVersion?: 'v1.1' | 'v1.2'
): HeadToHeadComparison {
  const hasV12 = settlements.some(
    (s) => s.kind === 'race' && getSettlementModelVersion(s) === 'v1.2' && Boolean(s.shadow_v1_0)
  );
  const resolvedTarget: 'v1.1' | 'v1.2' = targetVersion || (hasV12 ? 'v1.2' : 'v1.1');
  const paired = settlements.filter(
    (s) => s.kind === 'race' && getSettlementModelVersion(s) === resolvedTarget && Boolean(s.shadow_v1_0)
  );
  if (paired.length === 0) {
    return {
      activeVersion: resolvedTarget,
      racesCount: 0,
      rankChangedCount: 0,
      v11WinPotPct: 0,
      v10WinPotPct: 0,
      v11WinNet: 0,
      v10WinNet: 0,
      v11ExactaPotPct: 0,
      v10ExactaPotPct: 0,
    };
  }
  const activeStats = computeProfitability(paired, overrides, ['win_all']);
  const v10Projected = applyModelVersionView(paired, 'v1.0');
  const v10Stats = computeProfitability(v10Projected, overrides, ['win_all']);

  const activeWin = activeStats.categories.find((c) => c.key === 'win_all');
  const v10Win = v10Stats.categories.find((c) => c.key === 'win_all');
  const activeEx = activeStats.categories.find((c) => c.key === 'exacta');
  const v10Ex = v10Stats.categories.find((c) => c.key === 'exacta');

  return {
    activeVersion: resolvedTarget,
    racesCount: paired.length,
    rankChangedCount: paired.filter((s) => Boolean(s.shadow_v1_0?.rank_changed)).length,
    v11WinPotPct: activeWin?.potPct ?? 0,
    v10WinPotPct: v10Win?.potPct ?? 0,
    v11WinNet: activeWin?.netProfit ?? 0,
    v10WinNet: v10Win?.netProfit ?? 0,
    v11ExactaPotPct: activeEx?.potPct ?? 0,
    v10ExactaPotPct: v10Ex?.potPct ?? 0,
  };
}
