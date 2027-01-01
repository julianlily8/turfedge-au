import type { RaceDoc, SettlementDoc, SettledWinBet } from './types';
import {
  formatOrdinal,
  getEffectiveStake,
  getSettlementModelVersion,
  isExoticVoid,
  overrideKey,
  resolveSettlementState,
  type OddsOverrideMap,
} from './profitability';
import { PLAIN_CATEGORY_LABELS, formatSkipLabel, formatTrackCondition } from './plainLabels';
import { BET_TYPE_SHORT_TAGS, getVisibleExotics, type RaceExoticKey } from './betVisibility';

export type ResultsTimeframe = 'today' | '7d' | '30d' | 'all';
export type BreakdownDimension = 'state' | 'odds' | 'condition' | 'distance';
export type ResultOutcomeFilter = 'all' | 'won' | 'lost' | 'skipped';

export type SliceFilterValue = string | string[] | null;

export interface DashboardSliceFilter {
  state: SliceFilterValue;
  oddsBand: SliceFilterValue;
  conditionBand: SliceFilterValue;
  distanceBand: SliceFilterValue;
  date: string | null;
}

export function normalizeSliceValues(val: SliceFilterValue): string[] {
  if (!val) return [];
  if (Array.isArray(val)) return val.filter((v) => typeof v === 'string' && v.trim().length > 0);
  return val.trim() ? [val] : [];
}

export interface ReconciledReturnsSummary {
  resultedRaces: number;
  stakedBets: number;
  wins: number;
  losses: number;
  skippedCount: number;
  voidCount: number;
  totalStaked: number;
  totalReturn: number;
  netProfit: number;
  potPct: number;
  strikeRatePct: number;
  /** Mean settled odds across winning staked bets (null when 0 wins) */
  avgWinOdds: number | null;
  /** Largest single-race winning profit across staked bets */
  biggestWin: { netProfit: number; odds: number; label: string } | null;
  /** Longest consecutive losing streak among chronological staked bets */
  longestLosingRun: number;
  /** Strictly computed from real betfair_bsp > 1.0 records only; 0 when unavailable */
  bspSampleCount: number;
  bspNetProfit: number | null;
  bspPotPct: number | null;
}

export type ExoticSeriesKey =
  | 'trifecta'
  | 'first4'
  | 'exacta'
  | 'quinella'
  | 'quaddie'
  | 'early_quaddie'
  | 'running_double';

export const EXOTIC_SERIES_ORDER: ExoticSeriesKey[] = [
  'trifecta',
  'first4',
  'exacta',
  'quinella',
  'quaddie',
  'early_quaddie',
  'running_double',
];

export const EXOTIC_SERIES_LABELS: Record<ExoticSeriesKey, string> = {
  trifecta: 'Trifecta',
  first4: 'First 4',
  exacta: 'Exacta',
  quinella: 'Quinella',
  quaddie: 'Quaddie',
  early_quaddie: 'Early Quaddie',
  running_double: 'Running Double',
};

export interface ExoticTypeStats {
  key: ExoticSeriesKey;
  label: string;
  bets: number;
  wins: number;
  staked: number;
  returned: number;
  netProfit: number;
  potPct: number;
  hasLegacy: boolean;
  legacyPairedCount: number;
  legacyNetProfit: number;
  legacyPotPct: number;
}

export interface ExoticMultiPoint {
  index: number;
  date: string;
  shortLabel: string;
  raceLabel: string;
  bundledCum: number;
  bundledLegacyCum: number | null;
  trifectaCum: number | null;
  trifectaLegacyCum: number | null;
  first4Cum: number | null;
  first4LegacyCum: number | null;
  exactaCum: number | null;
  exactaLegacyCum: number | null;
  quinellaCum: number | null;
  quinellaLegacyCum: number | null;
  quaddieCum: number | null;
  quaddieLegacyCum: number | null;
  early_quaddieCum: number | null;
  early_quaddieLegacyCum: number | null;
  running_doubleCum: number | null;
  running_doubleLegacyCum: number | null;
  eventSummary: string;
}

export interface ExoticsEquitySeriesResult {
  points: EquityPoint[];
  multiPoints: ExoticMultiPoint[];
  byType: Record<ExoticSeriesKey, ExoticTypeStats>;
  availableTypes: ExoticSeriesKey[];
  totalBets: number;
  totalWins: number;
  totalStaked: number;
  totalReturn: number;
  netProfit: number;
  potPct: number;
  hasLegacySeries: boolean;
  legacyPairedCount: number;
  legacyNetProfit: number;
  legacyPotPct: number;
}

export interface SelectedExoticsSummary {
  title: string;
  stakeVerb: 'Combined Stake' | 'Total Stake';
  bets: number;
  wins: number;
  staked: number;
  returned: number;
  netProfit: number;
  potPct: number;
  hasLegacy: boolean;
}

/**
 * Resolves a settlement's AU state preferring a direct `settlement.state` field (e.g. OPP-14
 * `quaddie_doc.state` and race docs), cleanly falling back to `stateLookup` / venue map for
 * historical docs settled prior to OPP-14.
 */
export function resolveSettlementStatePreferDirect(
  s: SettlementDoc,
  stateLookup: Map<string, string>
): string {
  const direct = (s.state || '').trim().toUpperCase();
  if (direct && direct !== 'AUS') return direct;
  return resolveSettlementState(s, stateLookup);
}

export interface EquityPoint {
  index: number;
  settlementId: string;
  date: string;
  shortLabel: string;
  raceLabel: string;
  pickLabel: string;
  odds: number;
  outcome: 'W' | 'L' | 'S' | 'V';
  raceProfit: number;
  cumProfit: number;
  legacyRaceProfit: number | null;
  legacyCumProfit: number | null;
}

export interface RecentFormPill {
  id: string;
  outcome: 'W' | 'L' | 'S';
  label: string;
  net: number;
}

export interface EquitySeriesResult {
  points: EquityPoint[];
  hasLegacySeries: boolean;
  legacyPairedCount: number;
  legacyNetProfit: number;
  legacyPotPct: number;
  recentForm: RecentFormPill[];
}

export interface DimensionRow {
  key: string;
  label: string;
  bets: number;
  wins: number;
  strikeRatePct: number;
  staked: number;
  returned: number;
  netProfit: number;
  potPct: number;
  isSmallSample: boolean;
  /** 0..100 proportional bar fill magnitude relative to strongest slice in this dimension */
  barPct: number;
}

export interface AllDimensionBreakdowns {
  state: DimensionRow[];
  odds: DimensionRow[];
  condition: DimensionRow[];
  distance: DimensionRow[];
}

export interface DailyPnlEntry {
  date: string;
  shortDate: string;
  weekday: string;
  bets: number;
  wins: number;
  skipped: number;
  netProfit: number;
  potPct: number;
}

const SHORT_TRACK_CODES: Record<string, string> = {
  canterbury: 'CAN',
  'canterbury park': 'CAN',
  mornington: 'MNG',
  'murray bridge': 'MB',
  'murray bridge gh': 'MB',
  flemington: 'FLEM',
  randwick: 'RAND',
  'royal randwick': 'RAND',
  caulfield: 'CAUL',
  'caulfield heath': 'CAUL',
  'moonee valley': 'MV',
  'the valley': 'MV',
  'eagle farm': 'EF',
  doomben: 'DOOM',
  morphettville: 'MORP',
  'morphettville parks': 'MORP',
  ascot: 'ASC',
  belmont: 'BELM',
  'belmont park': 'BELM',
  sandown: 'SAND',
  'sandown hillside': 'SAND',
  'sandown lakeside': 'SAND',
  rosehill: 'RHIL',
  'rosehill gardens': 'RHIL',
  'warwick farm': 'WF',
  'kembla grange': 'KG',
  newcastle: 'NEW',
  'gold coast': 'GC',
  'sunshine coast': 'SC',
  pinjarra: 'PINJ',
  'pinjarra park': 'PINJ',
  geelong: 'GEEL',
  bendigo: 'BEND',
  ballarat: 'BALL',
  pakenham: 'PAK',
  cranbourne: 'CRAN',
  sale: 'SALE',
  ipswich: 'IPS',
  toowoomba: 'TWBA',
  gosford: 'GOSF',
  wyong: 'WYNG',
  hawkesbury: 'HAWK',
  kensington: 'KENS',
  bunbury: 'BUNB',
  geraldton: 'GER',
};

/** Compact uppercase track code for single-day chart X-axis labels (e.g. "Canterbury" -> "CAN"). */
export function formatShortTrackCode(meetingName?: string | null): string {
  const clean = (meetingName || '').replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  const low = clean.toLowerCase();
  if (SHORT_TRACK_CODES[low]) return SHORT_TRACK_CODES[low];
  for (const [k, code] of Object.entries(SHORT_TRACK_CODES)) {
    if (low.startsWith(k)) return code;
  }
  const words = clean.split(/[^A-Za-z0-9]+/).filter(Boolean);
  if (words.length >= 2) {
    return words
      .slice(0, 3)
      .map((w) => w[0].toUpperCase())
      .join('');
  }
  return clean.slice(0, 3).toUpperCase();
}

export interface ProminentExoticChip {
  key: RaceExoticKey;
  shortTag: string;
  label: string;
  won: boolean;
  isVoid: boolean;
  skipped?: boolean;
  skipReason?: string | null;
  display?: string;
  combinations?: number | null;
  flexiPct?: number | null;
  dividend?: number | null;
  matchedCombos?: { combo: string; dividend: number }[];
  profit: number;
  returnAmt: number;
  stake: number;
  matchedCombosCount: number;
}

export interface SettledTicketRow {
  settlement: SettlementDoc;
  settlementId: string;
  date: string;
  meetingName: string;
  raceNumber: number;
  state: string;
  trackCondition: string;
  conditionBand: string;
  distanceBand: string;
  oddsBand: string | null;
  runnerNumber: number | null;
  runnerName: string;
  silkUrl?: string;
  outcome: 'W' | 'L' | 'SKIPPED' | 'VOID';
  finishLabel: string;
  isDeadHeat: boolean;
  deadHeatCount: number | null;
  skipLabel: string | null;
  livePrice: number | null;
  spPrice: number | null;
  toteSpSource: string | null;
  onePoolWinDiv: number | null;
  hasDeduction: boolean;
  ratedPrice: number | null;
  settledOdds: number | null;
  clvSpPct: number | null;
  clvBspPct: number | null;
  stake: number;
  effectiveReturn: number;
  netProfit: number;
  prominentExoticChips: ProminentExoticChip[];
  overrideKey: string;
  hasOverride: boolean;
  overrideValue?: number;
}

function round2(n: number): number {
  const s = n < 0 ? -1 : 1;
  return (s * Math.round(Math.abs(n) * 100)) / 100 || 0;
}

function round1(n: number): number {
  const s = n < 0 ? -1 : 1;
  return (s * Math.round(Math.abs(n) * 10)) / 10 || 0;
}

function addDaysIso(iso: string, deltaDays: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  return dt.toISOString().slice(0, 10);
}

export function getTimeframeCutoffDate(timeframe: ResultsTimeframe, todayIso: string): string | null {
  if (timeframe === 'all') return null;
  if (timeframe === 'today') return todayIso;
  if (timeframe === '7d') return addDaysIso(todayIso, -6);
  return addDaysIso(todayIso, -29);
}

export function filterSettlementsByTimeframe(
  settlements: SettlementDoc[],
  timeframe: ResultsTimeframe,
  todayIso: string
): SettlementDoc[] {
  const cutoff = getTimeframeCutoffDate(timeframe, todayIso);
  if (!cutoff) return settlements;
  if (timeframe === 'today') {
    return settlements.filter((s) => s.date === todayIso);
  }
  return settlements.filter((s) => Boolean(s.date && s.date >= cutoff));
}

export function getTimeframeCounts(
  settlements: SettlementDoc[],
  todayIso: string
): Record<ResultsTimeframe, number> {
  const races = settlements.filter((s) => s.kind === 'race');
  const cut7 = addDaysIso(todayIso, -6);
  const cut30 = addDaysIso(todayIso, -29);
  return {
    today: races.filter((s) => s.date === todayIso).length,
    '7d': races.filter((s) => s.date >= cut7).length,
    '30d': races.filter((s) => s.date >= cut30).length,
    all: races.length,
  };
}

function isWinBetVoid(w?: SettledWinBet | null): boolean {
  return Boolean(w && (w.void || w.scratched));
}

function isWinBetStaked(w?: SettledWinBet | null): w is SettledWinBet {
  return Boolean(w && !w.void && !w.scratched && !w.skipped && w.stake > 0);
}

function getEffectiveWinOutcome(
  s: SettlementDoc,
  w: SettledWinBet,
  overrides: OddsOverrideMap
): { stake: number; ret: number; profit: number; odds: number; hasOverride: boolean; oKey: string } {
  const oKey = overrideKey(s.settlement_id, 'win_all');
  const ov = overrides[oKey];
  const stake = w.stake;
  const odds = ov && ov > 0 ? ov : w.settled_odds || w.tote_sp || w.live_price || 0;
  const ret = w.won ? (ov && ov > 0 ? round2(stake * ov) : w.return) : 0;
  const profit = round2(ret - stake);
  return { stake, ret, profit, odds, hasOverride: ov !== undefined, oKey };
}

export function classifyOddsBand(odds?: number | null): string | null {
  if (typeof odds !== 'number' || !Number.isFinite(odds) || odds <= 1.0) return null;
  if (odds < 2.5) return '$1.50–$2.50';
  if (odds < 5.0) return '$2.50–$5.00';
  if (odds < 10.0) return '$5.00–$10.00';
  return '$10.00+';
}

const ODDS_BAND_ORDER = ['$1.50–$2.50', '$2.50–$5.00', '$5.00–$10.00', '$10.00+'];
const CONDITION_ORDER = ['Good', 'Soft', 'Heavy', 'Synthetic', 'Firm'];
const DISTANCE_ORDER = ['Sprint', 'Middle', 'Staying'];

/**
 * Reconciles resulted races vs. staked bets vs. skipped/void races cleanly so
 * e.g. `33 resulted races · 32 staked bets (1 skipped)` is 100% transparent.
 */
export function computeReconciledSummary(
  settlements: SettlementDoc[],
  overrides: OddsOverrideMap
): ReconciledReturnsSummary {
  let resultedRaces = 0;
  let stakedBets = 0;
  let wins = 0;
  let losses = 0;
  let skippedCount = 0;
  let voidCount = 0;
  let totalStaked = 0;
  let totalReturn = 0;
  let winOddsSum = 0;
  let winOddsCount = 0;
  let biggestWin: { netProfit: number; odds: number; label: string } | null = null;
  let longestLosingRun = 0;
  let currentLosingRun = 0;

  let bspSampleCount = 0;
  let bspStaked = 0;
  let bspRet = 0;

  const orderedRaces = settlements
    .filter((s) => s.kind === 'race')
    .sort(
      (a, b) =>
        (a.date || '').localeCompare(b.date || '') ||
        (a.meeting_slug || '').localeCompare(b.meeting_slug || '') ||
        (a.race_number || 0) - (b.race_number || 0)
    );

  for (const s of orderedRaces) {
    resultedRaces += 1;

    const w = s.win_all;
    if (!w || w.skipped) {
      skippedCount += 1;
      continue;
    }
    if (isWinBetVoid(w) || w.stake <= 0) {
      voidCount += 1;
      continue;
    }

    const eff = getEffectiveWinOutcome(s, w, overrides);
    stakedBets += 1;
    if (w.won) {
      wins += 1;
      currentLosingRun = 0;
      if (eff.odds > 1.0) {
        winOddsSum += eff.odds;
        winOddsCount += 1;
      }
      if (!biggestWin || eff.profit > biggestWin.netProfit) {
        biggestWin = {
          netProfit: eff.profit,
          odds: eff.odds,
          label: `${s.meeting_name} R${s.race_number ?? ''} · #${w.runner_number} ${w.runner_name}`.trim(),
        };
      }
    } else {
      losses += 1;
      currentLosingRun += 1;
      if (currentLosingRun > longestLosingRun) {
        longestLosingRun = currentLosingRun;
      }
    }
    totalStaked += eff.stake;
    totalReturn += eff.ret;

    if (typeof w.betfair_bsp === 'number' && w.betfair_bsp > 1.0) {
      bspSampleCount += 1;
      bspStaked += eff.stake;
      bspRet += w.won ? round2(eff.stake * w.betfair_bsp) : 0;
    }
  }

  const netProfit = round2(totalReturn - totalStaked);
  const potPct = totalStaked > 0 ? round1((netProfit / totalStaked) * 100) : 0;
  const strikeRatePct = stakedBets > 0 ? round1((wins / stakedBets) * 100) : 0;
  const avgWinOdds = winOddsCount > 0 ? round2(winOddsSum / winOddsCount) : null;

  const bspNetProfit = bspSampleCount > 0 ? round2(bspRet - bspStaked) : null;
  const bspPotPct =
    bspSampleCount > 0 && bspStaked > 0 && bspNetProfit !== null
      ? round1((bspNetProfit / bspStaked) * 100)
      : null;

  return {
    resultedRaces,
    stakedBets,
    wins,
    losses,
    skippedCount,
    voidCount,
    totalStaked: round2(totalStaked),
    totalReturn: round2(totalReturn),
    netProfit,
    potPct,
    strikeRatePct,
    avgWinOdds,
    biggestWin,
    longestLosingRun,
    bspSampleCount,
    bspNetProfit,
    bspPotPct,
  };
}

/**
 * Builds a dedicated cumulative P/L series strictly for Tracked Exotics / Multis
 * (never blended into Top Picks Win), computing BOTH the combined curve and per-exotic-type
 * cumulative P/L curves (`trifecta`, `first4`, `exacta`, `quinella`, `quaddie`, `early_quaddie`,
 * `running_double`) with parallel `shadow_v1_0` overlays from already-loaded records (`0` extra reads).
 * Supports both legacy `kind: 'quaddie'` and v2.0 `kind: 'meeting_multis'` docs; SRM is completely removed.
 */
export function buildExoticsEquitySeries(
  settlements: SettlementDoc[],
  allowLegacyComparison: boolean,
  allowedSeriesKeys?: ExoticSeriesKey[]
): ExoticsEquitySeriesResult {
  const allowedSet =
    allowedSeriesKeys && allowedSeriesKeys.length > 0 ? new Set<ExoticSeriesKey>(allowedSeriesKeys) : null;
  const ordered = [...settlements].sort(
    (a, b) =>
      (a.date || '').localeCompare(b.date || '') ||
      (a.meeting_slug || '').localeCompare(b.meeting_slug || '') ||
      (a.race_number || 99) - (b.race_number || 99)
  );

  const uniqueDates = new Set(ordered.map((s) => s.date).filter(Boolean));
  const multiDay = uniqueDates.size > 1;
  const points: EquityPoint[] = [];
  const multiPoints: ExoticMultiPoint[] = [];

  type TypeAcc = {
    bets: number;
    wins: number;
    staked: number;
    returned: number;
    cum: number;
    seen: boolean;
    legPaired: number;
    legStaked: number;
    legCum: number;
  };
  const mkAcc = (): TypeAcc => ({
    bets: 0,
    wins: 0,
    staked: 0,
    returned: 0,
    cum: 0,
    seen: false,
    legPaired: 0,
    legStaked: 0,
    legCum: 0,
  });

  const accByType: Record<ExoticSeriesKey, TypeAcc> = {
    trifecta: mkAcc(),
    first4: mkAcc(),
    exacta: mkAcc(),
    quinella: mkAcc(),
    quaddie: mkAcc(),
    early_quaddie: mkAcc(),
    running_double: mkAcc(),
  };

  let totalBets = 0;
  let totalWins = 0;
  let totalStaked = 0;
  let totalReturn = 0;
  let cumProfit = 0;
  let legacyCumProfit = 0;
  let legacyStaked = 0;
  let legacyPairedCount = 0;

  const readExoticStake = (bet: { stake: number; effective_stake?: number }): number => {
    const eff =
      typeof bet.effective_stake === 'number' && bet.effective_stake >= 0
        ? bet.effective_stake
        : bet.stake;
    return Number.isFinite(eff) ? eff : 0;
  };

  for (const s of ordered) {
    const isMeetingMulti = s.kind === 'quaddie' || s.kind === 'meeting_multis';
    const trackCode = formatShortTrackCode(s.meeting_name);
    const shortLabel = multiDay
      ? formatShortCalendarDate(s.date).shortDate
      : isMeetingMulti
      ? `${trackCode ? `${trackCode} ` : ''}Multis`
      : `${trackCode ? `${trackCode} ` : ''}R${s.race_number ?? ''}`;

    const ticketDefs: {
      seriesKey: ExoticSeriesKey;
      labelKey: string;
      bet?: { stake: number; effective_stake?: number; won: boolean; void?: boolean; skipped?: boolean; return: number } | null;
      shadowBet?: { stake: number; effective_stake?: number; won: boolean; void?: boolean; skipped?: boolean; return: number } | null;
    }[] = [];

    if (isMeetingMulti) {
      if (s.quaddie && (!allowedSet || allowedSet.has('quaddie'))) {
        ticketDefs.push({
          seriesKey: 'quaddie',
          labelKey: 'quaddie',
          bet: s.quaddie,
          shadowBet: allowLegacyComparison ? s.shadow_v1_0?.quaddie : null,
        });
      }
      if (s.early_quaddie && (!allowedSet || allowedSet.has('early_quaddie'))) {
        ticketDefs.push({
          seriesKey: 'early_quaddie',
          labelKey: 'early_quaddie',
          bet: s.early_quaddie,
          shadowBet: allowLegacyComparison ? s.shadow_v1_0?.early_quaddie : null,
        });
      }
      if (Array.isArray(s.running_doubles) && (!allowedSet || allowedSet.has('running_double'))) {
        s.running_doubles.forEach((rd, idx) => {
          const shRd = allowLegacyComparison
            ? (s.shadow_v1_0?.running_doubles || []).find(
                (x) => (rd.pair_key && x.pair_key === rd.pair_key) || x.display === rd.display
              ) || (s.shadow_v1_0?.running_doubles || [])[idx] || null
            : null;
          ticketDefs.push({
            seriesKey: 'running_double',
            labelKey: rd.pair_key ? `running_double_${rd.pair_key}` : `running_double_${idx}`,
            bet: rd,
            shadowBet: shRd,
          });
        });
      }
    } else if (s.kind === 'race') {
      const raceExotics: ('trifecta' | 'first4' | 'exacta' | 'quinella')[] = [
        'trifecta',
        'first4',
        'exacta',
        'quinella',
      ];
      for (const ek of raceExotics) {
        if (allowedSet && !allowedSet.has(ek)) continue;
        ticketDefs.push({
          seriesKey: ek,
          labelKey: ek,
          bet: s[ek],
          shadowBet: allowLegacyComparison ? s.shadow_v1_0?.[ek] : null,
        });
      }
    }

    const raceLabel = isMeetingMulti
      ? `${s.meeting_name} Multis`
      : `${s.meeting_name} R${s.race_number ?? ''}`.trim();

    let eventTouched = false;
    const eventParts: string[] = [];

    for (const def of ticketDefs) {
      const bet = def.bet;
      if (!bet || bet.void || bet.skipped) continue;
      const stake = readExoticStake(bet);
      if (stake <= 0) continue;

      eventTouched = true;
      const ret = bet.won ? bet.return : 0;
      const profit = round2(ret - stake);
      const tAcc = accByType[def.seriesKey];
      tAcc.bets += 1;
      if (bet.won) tAcc.wins += 1;
      tAcc.staked = round2(tAcc.staked + stake);
      tAcc.returned = round2(tAcc.returned + ret);
      tAcc.cum = round2(tAcc.cum + profit);
      tAcc.seen = true;

      totalBets += 1;
      if (bet.won) totalWins += 1;
      totalStaked = round2(totalStaked + stake);
      totalReturn = round2(totalReturn + ret);
      cumProfit = round2(cumProfit + profit);

      eventParts.push(
        `${EXOTIC_SERIES_LABELS[def.seriesKey]} ${profit >= 0 ? `+$${profit.toFixed(0)}` : `-$${Math.abs(profit).toFixed(0)}`}`
      );

      let legacyProfit: number | null = null;
      const sh = def.shadowBet;
      if (allowLegacyComparison && getSettlementModelVersion(s) !== 'v1.0' && sh && !sh.void && !sh.skipped) {
        const shStake = readExoticStake(sh);
        if (shStake > 0) {
          legacyProfit = round2((sh.won ? sh.return : 0) - shStake);
          legacyCumProfit = round2(legacyCumProfit + legacyProfit);
          legacyStaked = round2(legacyStaked + shStake);
          legacyPairedCount += 1;
          tAcc.legPaired += 1;
          tAcc.legStaked = round2(tAcc.legStaked + shStake);
          tAcc.legCum = round2(tAcc.legCum + legacyProfit);
        }
      }

      points.push({
        index: points.length + 1,
        settlementId: `${s.settlement_id}:${def.labelKey}`,
        date: s.date,
        shortLabel,
        raceLabel,
        pickLabel: `${PLAIN_CATEGORY_LABELS[def.seriesKey] || EXOTIC_SERIES_LABELS[def.seriesKey]} · $${stake.toFixed(0)} stake`,
        odds: 0,
        outcome: bet.won ? 'W' : 'L',
        raceProfit: profit,
        cumProfit,
        legacyRaceProfit: legacyProfit,
        legacyCumProfit: legacyPairedCount > 0 ? legacyCumProfit : null,
      });
    }

    if (eventTouched) {
      multiPoints.push({
        index: multiPoints.length + 1,
        date: s.date,
        shortLabel,
        raceLabel,
        bundledCum: cumProfit,
        bundledLegacyCum: legacyPairedCount > 0 ? legacyCumProfit : null,
        trifectaCum: accByType.trifecta.seen ? accByType.trifecta.cum : null,
        trifectaLegacyCum: accByType.trifecta.legPaired > 0 ? accByType.trifecta.legCum : null,
        first4Cum: accByType.first4.seen ? accByType.first4.cum : null,
        first4LegacyCum: accByType.first4.legPaired > 0 ? accByType.first4.legCum : null,
        exactaCum: accByType.exacta.seen ? accByType.exacta.cum : null,
        exactaLegacyCum: accByType.exacta.legPaired > 0 ? accByType.exacta.legCum : null,
        quinellaCum: accByType.quinella.seen ? accByType.quinella.cum : null,
        quinellaLegacyCum: accByType.quinella.legPaired > 0 ? accByType.quinella.legCum : null,
        quaddieCum: accByType.quaddie.seen ? accByType.quaddie.cum : null,
        quaddieLegacyCum: accByType.quaddie.legPaired > 0 ? accByType.quaddie.legCum : null,
        early_quaddieCum: accByType.early_quaddie.seen ? accByType.early_quaddie.cum : null,
        early_quaddieLegacyCum: accByType.early_quaddie.legPaired > 0 ? accByType.early_quaddie.legCum : null,
        running_doubleCum: accByType.running_double.seen ? accByType.running_double.cum : null,
        running_doubleLegacyCum: accByType.running_double.legPaired > 0 ? accByType.running_double.legCum : null,
        eventSummary: eventParts.join(' · '),
      });
    }
  }

  const finalizeType = (key: ExoticSeriesKey): ExoticTypeStats => {
    const a = accByType[key];
    const net = round2(a.returned - a.staked);
    const pot = a.staked > 0 ? round1((net / a.staked) * 100) : 0;
    const legPot = a.legStaked > 0 ? round1((a.legCum / a.legStaked) * 100) : 0;
    return {
      key,
      label: EXOTIC_SERIES_LABELS[key],
      bets: a.bets,
      wins: a.wins,
      staked: a.staked,
      returned: a.returned,
      netProfit: net,
      potPct: pot,
      hasLegacy: allowLegacyComparison && a.legPaired > 0,
      legacyPairedCount: a.legPaired,
      legacyNetProfit: round2(a.legCum),
      legacyPotPct: legPot,
    };
  };

  const byType: Record<ExoticSeriesKey, ExoticTypeStats> = {
    trifecta: finalizeType('trifecta'),
    first4: finalizeType('first4'),
    exacta: finalizeType('exacta'),
    quinella: finalizeType('quinella'),
    quaddie: finalizeType('quaddie'),
    early_quaddie: finalizeType('early_quaddie'),
    running_double: finalizeType('running_double'),
  };
  const availableTypes = EXOTIC_SERIES_ORDER.filter((k) => byType[k].bets > 0);

  const netProfit = round2(totalReturn - totalStaked);
  const potPct = totalStaked > 0 ? round1((netProfit / totalStaked) * 100) : 0;
  const legacyPotPct = legacyStaked > 0 ? round1((legacyCumProfit / legacyStaked) * 100) : 0;

  return {
    points,
    multiPoints,
    byType,
    availableTypes,
    totalBets,
    totalWins,
    totalStaked,
    totalReturn,
    netProfit,
    potPct,
    hasLegacySeries: allowLegacyComparison && legacyPairedCount > 0,
    legacyPairedCount,
    legacyNetProfit: round2(legacyCumProfit),
    legacyPotPct,
  };
}

/**
 * Computes headline KPIs (`bets`, `wins`, `staked`, `returned`, `netProfit`, `potPct`, `title`,
 * `stakeVerb`) dynamically for either the combined Bundled view or a selected subset of exotic types.
 */
export function computeSelectedExoticsSummary(
  series: ExoticsEquitySeriesResult,
  mode: 'bundled' | 'individual',
  activeTypes: ExoticSeriesKey[]
): SelectedExoticsSummary {
  if (mode === 'bundled') {
    return {
      title: 'Tracked Exotics',
      stakeVerb: 'Combined Stake',
      bets: series.totalBets,
      wins: series.totalWins,
      staked: series.totalStaked,
      returned: series.totalReturn,
      netProfit: series.netProfit,
      potPct: series.potPct,
      hasLegacy: series.hasLegacySeries,
    };
  }

  const effective = activeTypes.filter((k) => series.byType[k]?.bets > 0);
  const keysToSum = effective.length > 0 ? effective : series.availableTypes;

  let bets = 0;
  let wins = 0;
  let staked = 0;
  let returned = 0;
  let hasLegacy = false;
  for (const k of keysToSum) {
    const t = series.byType[k];
    if (!t) continue;
    bets += t.bets;
    wins += t.wins;
    staked = round2(staked + t.staked);
    returned = round2(returned + t.returned);
    if (t.hasLegacy) hasLegacy = true;
  }
  const netProfit = round2(returned - staked);
  const potPct = staked > 0 ? round1((netProfit / staked) * 100) : 0;

  const isSingle = keysToSum.length === 1;
  const title = isSingle
    ? series.byType[keysToSum[0]].label
    : keysToSum.length === series.availableTypes.length
    ? 'Tracked Exotics'
    : keysToSum.map((k) => series.byType[k].label).join(' + ');

  return {
    title,
    stakeVerb: isSingle ? 'Total Stake' : 'Combined Stake',
    bets,
    wins,
    staked,
    returned,
    netProfit,
    potPct,
    hasLegacy,
  };
}

/**
 * Builds chronological equity curve points for the Hero Chart with optional paired
 * `shadow_v1_0` Legacy overlay curve and last-12 recent form strip.
 */
export function buildEquityCurveSeries(
  settlements: SettlementDoc[],
  overrides: OddsOverrideMap,
  allowLegacyComparison: boolean
): EquitySeriesResult {
  const ordered = settlements
    .filter((s) => s.kind === 'race')
    .sort(
      (a, b) =>
        (a.date || '').localeCompare(b.date || '') ||
        (a.meeting_slug || '').localeCompare(b.meeting_slug || '') ||
        (a.race_number || 0) - (b.race_number || 0)
    );

  const points: EquityPoint[] = [];
  const formAll: RecentFormPill[] = [];

  let cumProfit = 0;
  let legacyCumProfit = 0;
  let legacyStaked = 0;
  let legacyPairedCount = 0;

  const uniqueDates = new Set(ordered.map((s) => s.date).filter(Boolean));
  const multiDay = uniqueDates.size > 1;

  for (const s of ordered) {
    const w = s.win_all;
    const raceLabel = `${s.meeting_name} R${s.race_number ?? ''}`.trim();
    const trackCode = formatShortTrackCode(s.meeting_name);
    const shortLabel = multiDay
      ? formatShortCalendarDate(s.date).shortDate
      : `${trackCode ? `${trackCode} ` : ''}R${s.race_number ?? ''}`;

    // Paired shadow_v1_0 profit if comparing v1.2 / v1.1 against frozen Legacy
    let legacyRaceProfit: number | null = null;
    if (allowLegacyComparison && getSettlementModelVersion(s) !== 'v1.0') {
      const shW = s.shadow_v1_0?.win_all;
      if (isWinBetStaked(shW)) {
        legacyRaceProfit = round2(shW.profit);
        legacyCumProfit = round2(legacyCumProfit + legacyRaceProfit);
        legacyStaked += shW.stake;
        legacyPairedCount += 1;
      }
    }

    if (!w || w.skipped) {
      formAll.push({
        id: s.settlement_id,
        outcome: 'S',
        label: `${raceLabel} · Skipped`,
        net: 0,
      });
      continue;
    }

    if (isWinBetVoid(w) || w.stake <= 0) {
      continue;
    }

    const eff = getEffectiveWinOutcome(s, w, overrides);
    cumProfit = round2(cumProfit + eff.profit);
    const outcome: 'W' | 'L' = w.won ? 'W' : 'L';

    points.push({
      index: points.length + 1,
      settlementId: s.settlement_id,
      date: s.date,
      shortLabel,
      raceLabel,
      pickLabel: `#${w.runner_number} ${w.runner_name}`,
      odds: eff.odds,
      outcome,
      raceProfit: eff.profit,
      cumProfit,
      legacyRaceProfit,
      legacyCumProfit: legacyPairedCount > 0 ? legacyCumProfit : null,
    });

    formAll.push({
      id: s.settlement_id,
      outcome,
      label: `${raceLabel} · #${w.runner_number} ${w.runner_name} (${outcome === 'W' ? `+$${eff.profit.toFixed(2)}` : `-$${Math.abs(eff.profit).toFixed(2)}`})`,
      net: eff.profit,
    });
  }

  const legacyPotPct = legacyStaked > 0 ? round1((legacyCumProfit / legacyStaked) * 100) : 0;

  return {
    points,
    hasLegacySeries: allowLegacyComparison && legacyPairedCount > 0,
    legacyPairedCount,
    legacyNetProfit: round2(legacyCumProfit),
    legacyPotPct,
    recentForm: formAll.slice(-12),
  };
}

export interface NiceDollarAxis {
  domain: [number, number];
  ticks: number[];
  step: number;
}

const NICE_DOLLAR_STEPS = [10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000];

/**
 * Produces clean round Y-axis ticks always anchored on $0 (e.g. $0, -$50, -$100, -$150, -$200).
 */
export function computeNiceDollarAxis(minVal: number, maxVal: number): NiceDollarAxis {
  const rawMin = Math.min(0, minVal);
  const rawMax = Math.max(0, maxVal);
  const span = Math.max(20, rawMax - rawMin);
  const targetSteps = 4;

  let step = NICE_DOLLAR_STEPS[NICE_DOLLAR_STEPS.length - 1];
  for (const candidate of NICE_DOLLAR_STEPS) {
    if (span / candidate <= targetSteps + 1) {
      step = candidate;
      break;
    }
  }

  // Add subtle headroom only when a value sits right on a tick boundary (except exact $0 flatline)
  const padMin = rawMin < 0 ? rawMin - step * 0.08 : 0;
  const padMax = rawMax > 0 ? rawMax + step * 0.08 : 0;

  let lo = Math.floor(padMin / step) * step;
  let hi = Math.ceil(padMax / step) * step;
  if (lo === 0 && hi === 0) {
    lo = -step;
    hi = step;
  }

  const ticks: number[] = [];
  for (let v = lo; v <= hi + 1e-6; v += step) {
    ticks.push(Math.round(v));
  }
  return { domain: [lo, hi], ticks, step };
}

/**
 * Selects unique-date transition indices for the equity curve X-axis so multi-race days
 * never spam repeated dates (`23 Dec  23 Dec  23 Dec`), while single-day views show race ticks.
 */
export function computeEquityXAxisTicks(points: EquityPoint[], maxTicks: number = 6): number[] {
  if (points.length === 0) return [];
  if (points.length === 1) return [points[0].index];

  const dateTransitions: number[] = [];
  let prevDate = '';
  for (const p of points) {
    if (p.date !== prevDate) {
      dateTransitions.push(p.index);
      prevDate = p.date;
    }
  }

  // Single-day series: show evenly spaced race ticks (including first & last)
  if (dateTransitions.length <= 1) {
    if (points.length <= maxTicks) {
      return points.map((p) => p.index);
    }
    const ticks: number[] = [];
    const count = Math.max(2, maxTicks);
    for (let i = 0; i < count; i++) {
      const idx = Math.round((i * (points.length - 1)) / (count - 1));
      const val = points[idx].index;
      if (ticks[ticks.length - 1] !== val) ticks.push(val);
    }
    return ticks;
  }

  // Multi-day series: show each unique date once at its first race; subsample cleanly if > maxTicks
  if (dateTransitions.length <= maxTicks) {
    return dateTransitions;
  }

  const sampled: number[] = [];
  const count = Math.max(2, maxTicks);
  for (let i = 0; i < count; i++) {
    const pos = Math.round((i * (dateTransitions.length - 1)) / (count - 1));
    const val = dateTransitions[pos];
    if (sampled[sampled.length - 1] !== val) sampled.push(val);
  }
  return sampled;
}

interface RawDimBucket {
  key: string;
  label: string;
  bets: number;
  wins: number;
  staked: number;
  returned: number;
}

function finalizeDimensionBuckets(
  buckets: Map<string, RawDimBucket>,
  fixedOrder?: string[]
): DimensionRow[] {
  const rows = Array.from(buckets.values())
    .filter((b) => b.bets > 0)
    .map((b) => {
      const netProfit = round2(b.returned - b.staked);
      const potPct = b.staked > 0 ? round1((netProfit / b.staked) * 100) : 0;
      const strikeRatePct = b.bets > 0 ? round1((b.wins / b.bets) * 100) : 0;
      return {
        key: b.key,
        label: b.label,
        bets: b.bets,
        wins: b.wins,
        strikeRatePct,
        staked: round2(b.staked),
        returned: round2(b.returned),
        netProfit,
        potPct,
        isSmallSample: b.bets < 10,
        barPct: 0,
      };
    });

  if (fixedOrder) {
    rows.sort((a, b) => {
      const ia = fixedOrder.indexOf(a.key);
      const ib = fixedOrder.indexOf(b.key);
      if (ia !== -1 && ib !== -1) return ia - ib;
      if (ia !== -1) return -1;
      if (ib !== -1) return 1;
      return b.bets - a.bets;
    });
  } else {
    rows.sort((a, b) => b.bets - a.bets || b.potPct - a.potPct);
  }

  const maxAbsPot = rows.reduce((m, r) => Math.max(m, Math.abs(r.potPct)), 0);
  const scaleMax = Math.max(maxAbsPot, 25);
  return rows.map((r) => ({
    ...r,
    barPct: Math.min(100, Math.max(6, Math.round((Math.abs(r.potPct) / scaleMax) * 100))),
  }));
}

/**
 * Multi-dimension breakdowns computed strictly from settled race records:
 * By State, By Odds Band, By Track Condition, By Distance.
 */
export function computeDimensionBreakdowns(
  settlements: SettlementDoc[],
  stateLookup: Map<string, string>,
  overrides: OddsOverrideMap
): AllDimensionBreakdowns {
  const stateMap = new Map<string, RawDimBucket>();
  const oddsMap = new Map<string, RawDimBucket>();
  const condMap = new Map<string, RawDimBucket>();
  const distMap = new Map<string, RawDimBucket>();

  const push = (map: Map<string, RawDimBucket>, key: string, label: string, stake: number, won: boolean, ret: number) => {
    let b = map.get(key);
    if (!b) {
      b = { key, label, bets: 0, wins: 0, staked: 0, returned: 0 };
      map.set(key, b);
    }
    b.bets += 1;
    if (won) b.wins += 1;
    b.staked += stake;
    b.returned += ret;
  };

  for (const s of settlements) {
    if (s.kind !== 'race') continue;
    const w = s.win_all;
    if (!isWinBetStaked(w)) continue;

    const eff = getEffectiveWinOutcome(s, w, overrides);
    const st = resolveSettlementStatePreferDirect(s, stateLookup);
    push(stateMap, st, st, eff.stake, w.won, eff.ret);

    const oddsBand = classifyOddsBand(w.live_price || w.settled_odds);
    if (oddsBand) {
      push(oddsMap, oddsBand, oddsBand, eff.stake, w.won, eff.ret);
    }

    const cond = (s.track_condition_band || 'Good').trim();
    push(condMap, cond, cond, eff.stake, w.won, eff.ret);

    const dist = (s.distance_band || 'Sprint').trim();
    const distLabel =
      dist === 'Sprint'
        ? 'Sprint (≤1200m)'
        : dist === 'Middle'
        ? 'Middle (1201–1600m)'
        : dist === 'Staying'
        ? 'Staying (>1600m)'
        : dist;
    push(distMap, dist, distLabel, eff.stake, w.won, eff.ret);
  }

  return {
    state: finalizeDimensionBuckets(stateMap),
    odds: finalizeDimensionBuckets(oddsMap, ODDS_BAND_ORDER),
    condition: finalizeDimensionBuckets(condMap, CONDITION_ORDER),
    distance: finalizeDimensionBuckets(distMap, DISTANCE_ORDER),
  };
}

/**
 * Filters settlements across active dashboard cross-filter dimensions (`state`, `oddsBand`,
 * `conditionBand`, `distanceBand`, `date`), optionally excluding one dimension so sibling rows
 * remain visible for one-click toggling (cross-filter semantics).
 */
export function filterSettlementsBySlice(
  settlements: SettlementDoc[],
  slice: DashboardSliceFilter,
  stateLookup: Map<string, string>,
  excludeDimension?: BreakdownDimension | 'date'
): SettlementDoc[] {
  const activeStates = excludeDimension === 'state' ? [] : normalizeSliceValues(slice.state);
  const activeOdds = excludeDimension === 'odds' ? [] : normalizeSliceValues(slice.oddsBand);
  const activeConds = excludeDimension === 'condition' ? [] : normalizeSliceValues(slice.conditionBand);
  const activeDists = excludeDimension === 'distance' ? [] : normalizeSliceValues(slice.distanceBand);
  const activeDate = excludeDimension === 'date' ? null : slice.date;

  if (
    activeStates.length === 0 &&
    activeOdds.length === 0 &&
    activeConds.length === 0 &&
    activeDists.length === 0 &&
    !activeDate
  ) {
    return settlements;
  }

  const stateSet = activeStates.length > 0 ? new Set(activeStates) : null;
  const oddsSet = activeOdds.length > 0 ? new Set(activeOdds) : null;
  const condSet = activeConds.length > 0 ? new Set(activeConds) : null;
  const distSet = activeDists.length > 0 ? new Set(activeDists) : null;

  return settlements.filter((s) => {
    if (activeDate && s.date !== activeDate) return false;
    if (stateSet && !stateSet.has(resolveSettlementStatePreferDirect(s, stateLookup))) return false;

    // Non-race docs (e.g. passive quaddies) only filter by date/state; drop when race-specific slices apply
    if (s.kind !== 'race') {
      return !oddsSet && !condSet && !distSet;
    }

    if (condSet && !condSet.has((s.track_condition_band || 'Good').trim())) return false;
    if (distSet && !distSet.has((s.distance_band || 'Sprint').trim())) return false;

    if (oddsSet) {
      const w = s.win_all;
      if (!isWinBetStaked(w)) return false;
      const band = classifyOddsBand(w.live_price || w.settled_odds);
      if (!band || !oddsSet.has(band)) return false;
    }

    return true;
  });
}

/**
 * Computes multi-dimension breakdowns with cross-filter semantics:
 * each dimension excludes its OWN active filter (keeping sibling rows visible for toggling)
 * while reflecting all OTHER active dimension/date filters.
 */
export function computeCrossFilteredBreakdowns(
  settlements: SettlementDoc[],
  slice: DashboardSliceFilter,
  stateLookup: Map<string, string>,
  overrides: OddsOverrideMap
): AllDimensionBreakdowns {
  const forState = filterSettlementsBySlice(settlements, slice, stateLookup, 'state');
  const forOdds = filterSettlementsBySlice(settlements, slice, stateLookup, 'odds');
  const forCond = filterSettlementsBySlice(settlements, slice, stateLookup, 'condition');
  const forDist = filterSettlementsBySlice(settlements, slice, stateLookup, 'distance');

  return {
    state: computeDimensionBreakdowns(forState, stateLookup, overrides).state,
    odds: computeDimensionBreakdowns(forOdds, stateLookup, overrides).odds,
    condition: computeDimensionBreakdowns(forCond, stateLookup, overrides).condition,
    distance: computeDimensionBreakdowns(forDist, stateLookup, overrides).distance,
  };
}

function formatShortCalendarDate(iso: string): { shortDate: string; weekday: string } {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (Number.isNaN(dt.getTime())) return { shortDate: iso, weekday: '' };
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  return {
    shortDate: `${d} ${months[dt.getUTCMonth()]}`,
    weekday: days[dt.getUTCDay()],
  };
}

/**
 * Compact Pikkit-inspired Daily P/L strip/calendar entries (newest-first, clickable to filter by date).
 */
export function computeDailyPnlEntries(
  settlements: SettlementDoc[],
  overrides: OddsOverrideMap
): DailyPnlEntry[] {
  const map = new Map<
    string,
    { bets: number; wins: number; skipped: number; staked: number; ret: number }
  >();

  for (const s of settlements) {
    if (s.kind !== 'race' || !s.date) continue;
    let entry = map.get(s.date);
    if (!entry) {
      entry = { bets: 0, wins: 0, skipped: 0, staked: 0, ret: 0 };
      map.set(s.date, entry);
    }
    const w = s.win_all;
    if (!w || w.skipped) {
      entry.skipped += 1;
      continue;
    }
    if (isWinBetVoid(w) || w.stake <= 0) continue;

    const eff = getEffectiveWinOutcome(s, w, overrides);
    entry.bets += 1;
    if (w.won) entry.wins += 1;
    entry.staked += eff.stake;
    entry.ret += eff.ret;
  }

  return Array.from(map.entries())
    .sort((a, b) => b[0].localeCompare(a[0]))
    .map(([date, v]) => {
      const { shortDate, weekday } = formatShortCalendarDate(date);
      const netProfit = round2(v.ret - v.staked);
      const potPct = v.staked > 0 ? round1((netProfit / v.staked) * 100) : 0;
      return {
        date,
        shortDate,
        weekday,
        bets: v.bets,
        wins: v.wins,
        skipped: v.skipped,
        netProfit,
        potPct,
      };
    });
}

/**
 * Builds unified settled ticket rows for Desktop sortable ledger & Mobile/Tablet Sportsbet-style cards.
 */
export function buildSettledTicketRows(
  settlements: SettlementDoc[],
  stateLookup: Map<string, string>,
  overrides: OddsOverrideMap,
  auditRaces: RaceDoc[] = []
): SettledTicketRow[] {
  const silkByRaceRunner = new Map<string, string>();
  for (const r of auditRaces) {
    if (!r.race_id) continue;
    for (const sr of r.scored_runners || []) {
      if (sr.silk_url) {
        silkByRaceRunner.set(`${r.race_id}::${sr.runner_number}`, sr.silk_url);
      }
    }
  }

  const prominentKeys = getVisibleExotics();

  const buildProminentChips = (s: SettlementDoc): ProminentExoticChip[] => {
    const chips: ProminentExoticChip[] = [];
    for (const ek of prominentKeys) {
      const bet = s[ek];
      if (!bet) continue;
      if (bet.skipped) {
        chips.push({
          key: ek,
          shortTag: BET_TYPE_SHORT_TAGS[ek] || ek.toUpperCase(),
          label: EXOTIC_SERIES_LABELS[ek],
          won: false,
          isVoid: false,
          skipped: true,
          skipReason: (bet as { skip_reason?: string | null }).skip_reason ?? null,
          display: bet.display,
          combinations: typeof bet.combinations === 'number' ? bet.combinations : null,
          flexiPct: typeof bet.flexi_pct === 'number' ? bet.flexi_pct : null,
          dividend: null,
          matchedCombos: [],
          profit: 0,
          returnAmt: 0,
          stake: 0,
          matchedCombosCount: 0,
        });
        continue;
      }
      const isVoid = isExoticVoid(bet);
      const stake = isVoid ? 0 : getEffectiveStake(bet);
      if (!isVoid && stake <= 0) continue;
      const ret = isVoid ? 0 : bet.won ? bet.return : 0;
      const profit = round2(ret - stake);
      chips.push({
        key: ek,
        shortTag: BET_TYPE_SHORT_TAGS[ek] || ek.toUpperCase(),
        label: EXOTIC_SERIES_LABELS[ek],
        won: Boolean(!isVoid && bet.won),
        isVoid,
        skipped: false,
        skipReason: null,
        display: bet.display,
        combinations: typeof bet.combinations === 'number' ? bet.combinations : null,
        flexiPct: typeof bet.flexi_pct === 'number' ? bet.flexi_pct : null,
        dividend: typeof bet.dividend === 'number' ? bet.dividend : null,
        matchedCombos: Array.isArray(bet.matched_combos) ? bet.matched_combos : [],
        profit,
        returnAmt: ret,
        stake,
        matchedCombosCount: Array.isArray(bet.matched_combos) ? bet.matched_combos.length : 0,
      });
    }
    return chips;
  };

  const rows: SettledTicketRow[] = [];
  for (const s of settlements) {
    if (s.kind !== 'race') continue;
    const state = resolveSettlementStatePreferDirect(s, stateLookup);
    const w = s.win_all;
    const oKey = overrideKey(s.settlement_id, 'win_all');
    const prominentExoticChips = buildProminentChips(s);

    if (!w || w.skipped) {
      rows.push({
        settlement: s,
        settlementId: s.settlement_id,
        date: s.date,
        meetingName: s.meeting_name,
        raceNumber: s.race_number || 0,
        state,
        trackCondition: formatTrackCondition(s.track_condition),
        conditionBand: s.track_condition_band || 'Good',
        distanceBand: s.distance_band || 'Sprint',
        oddsBand: null,
        runnerNumber: w?.runner_number ?? null,
        runnerName: w?.runner_name || 'Skipped Race',
        outcome: 'SKIPPED',
        finishLabel: 'Skipped',
        isDeadHeat: false,
        deadHeatCount: null,
        skipLabel: formatSkipLabel(s.win_skipped_reason || w?.skip_reason),
        livePrice: w?.live_price ?? null,
        spPrice: w?.tote_sp ?? null,
        toteSpSource: w?.tote_sp_source ?? null,
        onePoolWinDiv: typeof w?.one_pool_win_div === 'number' && w.one_pool_win_div > 1 ? w.one_pool_win_div : null,
        hasDeduction: false,
        ratedPrice: w?.rated_price ?? null,
        settledOdds: null,
        clvSpPct: null,
        clvBspPct: null,
        stake: 0,
        effectiveReturn: 0,
        netProfit: 0,
        prominentExoticChips,
        overrideKey: oKey,
        hasOverride: false,
      });
      continue;
    }

    const isVoid = isWinBetVoid(w) || w.stake <= 0;
    const eff = isVoid
      ? { stake: 0, ret: 0, profit: 0, odds: w.settled_odds || 0, hasOverride: false, oKey }
      : getEffectiveWinOutcome(s, w, overrides);

    const silkUrl =
      s.race_id ? silkByRaceRunner.get(`${s.race_id}::${w.runner_number}`) : undefined;
    const isDeadHeat = Boolean(w.is_dead_heat || (typeof w.dead_heat_count === 'number' && w.dead_heat_count >= 2));
    const deadHeatCount =
      typeof w.dead_heat_count === 'number' && w.dead_heat_count >= 2 ? w.dead_heat_count : isDeadHeat ? 2 : null;
    const toteSpSource = w.tote_sp_source ?? null;
    const onePoolWinDiv =
      typeof w.one_pool_win_div === 'number' && w.one_pool_win_div > 1
        ? w.one_pool_win_div
        : typeof w.best_tote_win === 'number' && w.best_tote_win > 1
        ? w.best_tote_win
        : null;
    const hasDeduction = Boolean(
      toteSpSource && /deduct/i.test(toteSpSource)
    );

    rows.push({
      settlement: s,
      settlementId: s.settlement_id,
      date: s.date,
      meetingName: s.meeting_name,
      raceNumber: s.race_number || 0,
      state,
      trackCondition: formatTrackCondition(s.track_condition),
      conditionBand: s.track_condition_band || 'Good',
      distanceBand: s.distance_band || 'Sprint',
      oddsBand: classifyOddsBand(w.live_price || w.settled_odds),
      runnerNumber: w.runner_number,
      runnerName: w.runner_name,
      silkUrl,
      outcome: isVoid ? 'VOID' : w.won ? 'W' : 'L',
      finishLabel: w.won
        ? isDeadHeat
          ? '1st ='
          : '1st'
        : formatOrdinal(w.finish_position, w.void, w.scratched),
      isDeadHeat,
      deadHeatCount,
      skipLabel: null,
      livePrice: typeof w.live_price === 'number' && w.live_price > 1 ? w.live_price : null,
      spPrice: typeof w.tote_sp === 'number' && w.tote_sp > 1 ? w.tote_sp : null,
      toteSpSource,
      onePoolWinDiv,
      hasDeduction,
      ratedPrice: typeof w.rated_price === 'number' && w.rated_price > 1 ? w.rated_price : null,
      settledOdds: eff.odds > 0 ? eff.odds : null,
      clvSpPct: typeof w.clv_sp_pct === 'number' && Number.isFinite(w.clv_sp_pct) ? w.clv_sp_pct : null,
      clvBspPct: typeof w.clv_bsp_pct === 'number' && Number.isFinite(w.clv_bsp_pct) ? w.clv_bsp_pct : null,
      stake: eff.stake,
      effectiveReturn: eff.ret,
      netProfit: eff.profit,
      prominentExoticChips,
      overrideKey: eff.oKey,
      hasOverride: eff.hasOverride,
      overrideValue: overrides[eff.oKey],
    });
  }

  return rows;
}

export interface TicketFilterState {
  outcome: ResultOutcomeFilter;
  state?: string | null;
  oddsBand?: string | null;
  conditionBand?: string | null;
  distanceBand?: string | null;
  date?: string | null;
  query?: string;
}

export function filterTicketRows(
  rows: SettledTicketRow[],
  filter: TicketFilterState
): SettledTicketRow[] {
  const q = (filter.query || '').trim().toLowerCase();
  return rows.filter((r) => {
    if (filter.outcome === 'won' && r.outcome !== 'W') return false;
    if (filter.outcome === 'lost' && r.outcome !== 'L') return false;
    if (filter.outcome === 'skipped' && r.outcome !== 'SKIPPED' && r.outcome !== 'VOID') {
      return false;
    }
    if (filter.state && r.state !== filter.state) return false;
    if (filter.oddsBand && r.oddsBand !== filter.oddsBand) return false;
    if (filter.conditionBand && r.conditionBand !== filter.conditionBand) return false;
    if (filter.distanceBand && r.distanceBand !== filter.distanceBand) return false;
    if (filter.date && r.date !== filter.date) return false;
    if (q) {
      const hay = `${r.meetingName} R${r.raceNumber} ${r.runnerName} ${r.date} ${r.state}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}
