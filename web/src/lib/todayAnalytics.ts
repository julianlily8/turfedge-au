import type { MeetingDoc, RaceDoc, ScoredRunner } from './types';
import { computeRaceNoVigEdges } from './modelMetrics';
import {
  getActiveWinSelectionRunnerNumber,
  getRaceScratchedNumberSet,
  getTopFourRunners,
} from './topFour';
import { CORE_PROFITABLE_STATES } from './profitability';
import {
  classifyRunnerMarketMove,
  flattenParentheses,
  formatJumpTimeSydney,
  formatPlainBiasSummary,
  formatRailPosition,
  formatTrackCondition,
  normalizeApostropheCasing,
} from './plainLabels';

const CORE_STATE_SET = new Set<string>(CORE_PROFITABLE_STATES);

export function isRaceAbandoned(race: RaceDoc): boolean {
  return /abandoned|cancelled|postponed/i.test(race.status || '');
}

export function isRaceResulted(race: RaceDoc): boolean {
  if (isRaceAbandoned(race)) return false;
  if (race.settled) return true;
  if (/^(final|interim|official|paying|resulted)$/i.test((race.status || '').trim())) return true;
  return Boolean(race.results && race.results.length >= 3);
}

export function isRaceUpcoming(race: RaceDoc): boolean {
  return !isRaceResulted(race) && !isRaceAbandoned(race);
}

export function parseJumpMs(iso?: string): number | null {
  if (!iso) return null;
  let cleaned = iso.trim();
  if (cleaned.endsWith(' UTC')) {
    cleaned = cleaned.slice(0, -4).trim().replace(' ', 'T').replace(' +0000', 'Z');
  }
  const ms = Date.parse(cleaned);
  return Number.isNaN(ms) ? null : ms;
}

/** True when a race is unsettled, not abandoned, AND its advertised jump time has already passed. */
export function isRaceAwaitingResult(race: RaceDoc, nowMs: number): boolean {
  if (!isRaceUpcoming(race)) return false;
  const jumpMs = parseJumpMs(race.advertised_start);
  return jumpMs !== null && jumpMs <= nowMs;
}

/** True when a race is unsettled, not abandoned, AND has NOT jumped yet (jump_time > now or TBC). */
export function isRaceOpenUpcoming(race: RaceDoc, nowMs: number): boolean {
  if (!isRaceUpcoming(race)) return false;
  const jumpMs = parseJumpMs(race.advertised_start);
  return jumpMs === null || jumpMs > nowMs;
}

export function areAllMeetingsMainTracks(meetings: MeetingDoc[], races: RaceDoc[]): boolean {
  const states = new Set<string>();
  for (const m of meetings) {
    if (m.state) states.add(m.state.toUpperCase());
  }
  if (states.size === 0) {
    for (const r of races) {
      if (r.state) states.add(r.state.toUpperCase());
    }
  }
  if (states.size === 0) return false;
  for (const st of states) {
    if (!CORE_STATE_SET.has(st)) return false;
  }
  return true;
}

export interface CountdownDisplay {
  label: string;
  urgency: 'imminent' | 'soon' | 'normal' | 'closed';
  diffMs: number;
}

export function formatCountdown(jumpMs: number | null, nowMs: number): CountdownDisplay {
  if (jumpMs === null) {
    return { label: 'TBC', urgency: 'normal', diffMs: Number.POSITIVE_INFINITY };
  }
  const diffMs = jumpMs - nowMs;
  if (diffMs <= 0) {
    const minsAgo = Math.floor(Math.abs(diffMs) / 60000);
    return {
      label: minsAgo <= 2 ? 'Jumping' : `${minsAgo}m ago`,
      urgency: 'closed',
      diffMs,
    };
  }
  const totalMins = Math.ceil(diffMs / 60000);
  if (totalMins <= 5) {
    return { label: `${totalMins}m`, urgency: 'imminent', diffMs };
  }
  if (totalMins <= 20) {
    return { label: `${totalMins}m`, urgency: 'soon', diffMs };
  }
  if (totalMins < 60) {
    return { label: `${totalMins}m`, urgency: 'normal', diffMs };
  }
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  return {
    label: mins > 0 ? `${hrs}h ${mins}m` : `${hrs}h`,
    urgency: 'normal',
    diffMs,
  };
}

/** Minimum market odds for actionable edge badges on Today (matches live $1.50 MIN_WIN_ODDS). */
export const MIN_ACTIONABLE_WIN_ODDS = 1.5;

export interface NextToJumpItem {
  raceId: string;
  meetingSlug: string;
  meetingName: string;
  state: string;
  tier: string;
  raceNumber: number;
  raceName: string;
  distance: number;
  trackCondition: string;
  jumpTimeLabel: string;
  jumpMs: number | null;
  countdown: CountdownDisplay;
  topPick: {
    runnerNumber: number;
    name: string;
    silkUrl?: string;
    liveWin: number;
    ratedPrice: number;
    edgePct: number | null;
    isModelLean: boolean;
    isOddsOnSkipped: boolean;
    isNoOverlaySkipped?: boolean;
  } | null;
}

function toNextToJumpItem(r: RaceDoc, nowMs: number): NextToJumpItem {
  const jumpMs = parseJumpMs(r.advertised_start);
  const scratchSet = getRaceScratchedNumberSet(r);
  const activeRunners = (r.scored_runners || []).filter(
    (sr) => !sr.is_scratched && !scratchSet.has(sr.runner_number)
  );
  const edges = computeRaceNoVigEdges(activeRunners);
  const isNoOverlaySkipped = Boolean(
    r.win_selection?.skipped && r.win_selection?.skip_reason === 'no_qualifying_overlay'
  );
  const activeWinNum = getActiveWinSelectionRunnerNumber(r);
  const top1 =
    (activeWinNum !== null ? activeRunners.find((sr) => sr.runner_number === activeWinNum) : null) ||
    getTopFourRunners(activeRunners)[0] ||
    null;
  const e1 = top1 ? edges.get(top1.runner_number) : undefined;
  const isOddsOnSkipped = Boolean(
    !isNoOverlaySkipped &&
      top1 &&
      typeof top1.live_win === 'number' &&
      top1.live_win > 0 &&
      top1.live_win < MIN_ACTIONABLE_WIN_ODDS
  );
  return {
    raceId: r.race_id,
    meetingSlug: r.meeting_slug,
    meetingName: r.meeting_name,
    state: r.state || '',
    tier: r.tier,
    raceNumber: r.race_number,
    raceName: r.name,
    distance: r.distance,
    trackCondition: formatTrackCondition(r.track_condition),
    jumpTimeLabel: formatJumpTimeSydney(r.advertised_start) || 'TBC',
    jumpMs,
    countdown: formatCountdown(jumpMs, nowMs),
    topPick: top1
      ? {
          runnerNumber: top1.runner_number,
          name: top1.name,
          silkUrl: top1.silk_url,
          liveWin: top1.live_win,
          ratedPrice: top1.rated_price,
          edgePct: isOddsOnSkipped || isNoOverlaySkipped ? null : e1 ? e1.edgePct : null,
          isModelLean: isOddsOnSkipped || isNoOverlaySkipped ? false : Boolean(e1?.isModelLean),
          isOddsOnSkipped,
          isNoOverlaySkipped,
        }
      : null,
  };
}

export function buildNextToJumpList(
  races: RaceDoc[],
  nowMs: number,
  limit: number = 8
): NextToJumpItem[] {
  const upcoming = races.filter((r) => isRaceOpenUpcoming(r, nowMs));
  const items: NextToJumpItem[] = upcoming.map((r) => toNextToJumpItem(r, nowMs));

  items.sort((a, b) => {
    const am = a.jumpMs ?? Number.POSITIVE_INFINITY;
    const bm = b.jumpMs ?? Number.POSITIVE_INFINITY;
    if (am !== bm) return am - bm;
    return a.meetingName.localeCompare(b.meetingName) || a.raceNumber - b.raceNumber;
  });

  return items.slice(0, limit);
}

/**
 * Returns unsettled races whose advertised jump time has already passed (jump_time <= now),
 * ordered most-recently-jumped first so nothing vanishes while awaiting official results.
 */
export function buildAwaitingResultList(races: RaceDoc[], nowMs: number): NextToJumpItem[] {
  const awaiting = races.filter((r) => isRaceAwaitingResult(r, nowMs));
  const items: NextToJumpItem[] = awaiting.map((r) => toNextToJumpItem(r, nowMs));

  items.sort((a, b) => {
    const am = a.jumpMs ?? 0;
    const bm = b.jumpMs ?? 0;
    if (bm !== am) return bm - am;
    return a.meetingName.localeCompare(b.meetingName) || a.raceNumber - b.raceNumber;
  });

  return items;
}

export interface BestLeanItem {
  raceId: string;
  meetingSlug: string;
  meetingName: string;
  state: string;
  raceNumber: number;
  jumpTimeLabel: string;
  runnerNumber: number;
  runnerName: string;
  barrier: number;
  silkUrl?: string;
  jockey: string;
  liveWin: number;
  ratedPrice: number;
  fairOdds: number;
  edgePct: number;
  isTopPick: boolean;
  isLongshot: boolean;
}

export interface BestLeansResult {
  items: BestLeanItem[];
  totalVisibleCount: number;
  totalBeforeLongshotFilter: number;
  hiddenLongshotCount: number;
}

/**
 * Ranks all upcoming runners (excluding past-jumped races when `nowMs` is passed) by real
 * unclipped `vs. fair` no-vig edge (`computeRaceNoVigEdges`).
 * Immune to pre-3B `$151` rated_price cap overlays; enforces $1.50 market floor and defaults to < $21.
 */
export function buildBestLeansList(
  races: RaceDoc[],
  options: {
    includeLongshots: boolean;
    mainTracksOnly: boolean;
    limit?: number;
    nowMs?: number;
  }
): BestLeansResult {
  const { includeLongshots, mainTracksOnly, limit, nowMs } = options;
  const upcoming = races.filter(
    (r) =>
      (nowMs !== undefined ? isRaceOpenUpcoming(r, nowMs) : isRaceUpcoming(r)) &&
      (!mainTracksOnly || CORE_STATE_SET.has(r.state))
  );

  const allLeans: BestLeanItem[] = [];
  for (const race of upcoming) {
    const scratchSet = getRaceScratchedNumberSet(race);
    const activeRunners = (race.scored_runners || []).filter(
      (sr) => !sr.is_scratched && !scratchSet.has(sr.runner_number)
    );
    const edges = computeRaceNoVigEdges(activeRunners);
    const activeWinNum = getActiveWinSelectionRunnerNumber(race);
    const jumpLabel = formatJumpTimeSydney(race.advertised_start) || 'TBC';

    for (const runner of activeRunners) {
      if (typeof runner.live_win !== 'number' || runner.live_win < 1.5) continue;

      const edge = edges.get(runner.runner_number);
      if (!edge || !edge.isModelLean) continue;

      allLeans.push({
        raceId: race.race_id,
        meetingSlug: race.meeting_slug,
        meetingName: race.meeting_name,
        state: race.state || '',
        raceNumber: race.race_number,
        jumpTimeLabel: jumpLabel,
        runnerNumber: runner.runner_number,
        runnerName: runner.name,
        barrier: runner.barrier,
        silkUrl: runner.silk_url,
        jockey: runner.jockey,
        liveWin: runner.live_win,
        ratedPrice: runner.rated_price,
        fairOdds: edge.fairOdds,
        edgePct: edge.edgePct,
        isTopPick: Boolean(activeWinNum !== null && activeWinNum === runner.runner_number),
        isLongshot: runner.live_win >= 21.0,
      });
    }
  }

  allLeans.sort((a, b) => b.edgePct - a.edgePct || a.liveWin - b.liveWin);
  const hiddenLongshotCount = allLeans.filter((x) => x.isLongshot).length;
  const visible = includeLongshots ? allLeans : allLeans.filter((x) => !x.isLongshot);

  return {
    items: typeof limit === 'number' ? visible.slice(0, limit) : visible,
    totalVisibleCount: visible.length,
    totalBeforeLongshotFilter: allLeans.length,
    hiddenLongshotCount,
  };
}

export interface MarketMoverItem {
  raceId: string;
  meetingSlug: string;
  meetingName: string;
  state: string;
  raceNumber: number;
  jumpTimeLabel: string;
  runnerNumber: number;
  runnerName: string;
  silkUrl?: string;
  openingWin: number;
  openingWinAdj?: number | null;
  effectiveDeductionCents?: number;
  liveWin: number;
  ratedPrice: number;
  /** Signed % implied-probability change: positive = firmer, negative = drifter */
  movePct: number;
  direction: 'firmer' | 'drifter';
  /** Context vs Formline rated price */
  ratedContext: 'toward_rated' | 'past_rated' | 'above_rated' | 'below_rated';
  /** True when this runner is Formline's #1 Top Pick in the race (same check as Standout Prices) */
  isTopPick: boolean;
}

export interface MarketMoversResult {
  firmers: MarketMoverItem[];
  drifters: MarketMoverItem[];
  totalSignificantMovers: number;
}

export function buildMarketMovers(
  races: RaceDoc[],
  options: {
    minMovePct?: number;
    mainTracksOnly?: boolean;
    limit?: number;
    nowMs?: number;
  } = {}
): MarketMoversResult {
  const { minMovePct = 10, mainTracksOnly = false, limit = 10, nowMs } = options;
  const upcoming = races.filter(
    (r) =>
      (nowMs !== undefined ? isRaceOpenUpcoming(r, nowMs) : isRaceUpcoming(r)) &&
      (!mainTracksOnly || CORE_STATE_SET.has(r.state))
  );

  const firmers: MarketMoverItem[] = [];
  const drifters: MarketMoverItem[] = [];

  for (const race of upcoming) {
    const scratchSet = getRaceScratchedNumberSet(race);
    const activeWinNum = getActiveWinSelectionRunnerNumber(race);
    const jumpLabel = formatJumpTimeSydney(race.advertised_start) || 'TBC';
    for (const r of race.scored_runners || []) {
      if (r.is_scratched || scratchSet.has(r.runner_number)) continue;
      if (
        typeof r.opening_win !== 'number' ||
        typeof r.live_win !== 'number' ||
        r.opening_win <= 1.0 ||
        r.live_win <= 1.0
      ) {
        continue;
      }
      // Deduction-adjusted implied-prob shift so post-opening scratchings (e.g. Bendigo R4)
      // never fabricate phantom +350% firmers, and suppress $151 price-capped roughies!
      const moveInfo = classifyRunnerMarketMove(r, race.scored_runners, race.scratched_runners);
      if (moveInfo.isPriceCapped) continue;
      const movePct = Math.round(moveInfo.movePct * 10) / 10;
      if (Math.abs(movePct) < minMovePct) continue;

      const isFirmer = movePct > 0;
      let ratedContext: MarketMoverItem['ratedContext'];
      if (isFirmer) {
        ratedContext = r.live_win >= r.rated_price ? 'toward_rated' : 'past_rated';
      } else {
        ratedContext = r.live_win >= r.rated_price ? 'above_rated' : 'below_rated';
      }

      const item: MarketMoverItem = {
        raceId: race.race_id,
        meetingSlug: race.meeting_slug,
        meetingName: race.meeting_name,
        state: race.state || '',
        raceNumber: race.race_number,
        jumpTimeLabel: jumpLabel,
        runnerNumber: r.runner_number,
        runnerName: r.name,
        silkUrl: r.silk_url,
        openingWin: r.opening_win,
        openingWinAdj: moveInfo.openingWinAdj,
        effectiveDeductionCents: moveInfo.effectiveDeductionCents,
        liveWin: r.live_win,
        ratedPrice: r.rated_price,
        movePct,
        direction: isFirmer ? 'firmer' : 'drifter',
        ratedContext,
        isTopPick: Boolean(activeWinNum !== null && activeWinNum === r.runner_number),
      };
      if (isFirmer) firmers.push(item);
      else drifters.push(item);
    }
  }

  firmers.sort((a, b) => b.movePct - a.movePct);
  drifters.sort((a, b) => a.movePct - b.movePct);

  return {
    firmers: firmers.slice(0, limit),
    drifters: drifters.slice(0, limit),
    totalSignificantMovers: firmers.length + drifters.length,
  };
}

export interface MeetingIntelMention {
  raceId: string;
  raceNumber: number;
  runnerNumber: number;
  runnerName: string;
  sentiment: 'positive' | 'negative' | 'neutral';
  snippet: string;
}

export interface MeetingSnapshot {
  meetingSlug: string;
  displayName: string;
  state: string;
  tier: string;
  trackCondition: string;
  railPosition: string;
  weatherLine: string;
  windEffect: string | null;
  biasSummary: string | null;
  resultedCount: number;
  upcomingCount: number;
  abandonedCount: number;
  totalCount: number;
  firstUpcomingRaceId: string | null;
  firstRaceId: string | null;
  podcastMentions: MeetingIntelMention[];
}

export function buildMeetingSnapshots(
  meetings: MeetingDoc[],
  races: RaceDoc[]
): MeetingSnapshot[] {
  const map = new Map<string, MeetingDoc>();
  for (const m of meetings) {
    if (m.meeting_slug) map.set(m.meeting_slug, m);
  }
  for (const r of races) {
    if (r.meeting_slug && !map.has(r.meeting_slug)) {
      map.set(r.meeting_slug, {
        meeting_slug: r.meeting_slug,
        date: r.date,
        name: r.meeting_name,
        display_name: r.meeting_name,
        state: r.state,
        tier: r.tier,
        track_condition: r.track_condition,
        track_condition_band: r.track_condition_band,
        rail_position: r.rail_position,
        quaddie_races: [],
        weather: r.weather,
        meeting_bias: r.meeting_bias,
        race_count: 0,
      });
    }
  }

  const out: MeetingSnapshot[] = [];
  for (const m of map.values()) {
    const mRaces = races
      .filter((r) => r.meeting_slug === m.meeting_slug)
      .sort((a, b) => a.race_number - b.race_number);

    const resulted = mRaces.filter(isRaceResulted);
    const upcoming = mRaces.filter(isRaceUpcoming);
    const abandoned = mRaces.filter(isRaceAbandoned);

    const w = m.weather || mRaces[0]?.weather;
    const windKmh = w?.wind_kph ?? w?.wind_speed_kmh;
    const weatherBits: string[] = [];
    if (typeof w?.temperature_c === 'number') weatherBits.push(`${Math.round(w.temperature_c)}°C`);
    if (typeof windKmh === 'number') {
      weatherBits.push(`${Math.round(windKmh)} km/h ${w?.wind_compass || ''}`.trim());
    }
    if (typeof w?.rain_chance_pct === 'number' && w.rain_chance_pct > 0) {
      weatherBits.push(`Rain ${Math.round(w.rain_chance_pct)}%`);
    }

    const windEffect =
      w?.effect && !/no data|unavailable/i.test(w.effect)
        ? flattenParentheses(w.effect)
        : null;

    const bias = m.meeting_bias || mRaces[mRaces.length - 1]?.meeting_bias;
    const isMeetingComplete = upcoming.length === 0 && resulted.length > 0;
    const biasSummary =
      bias && bias.sample_size > 0 && bias.summary && !/no earlier/i.test(bias.summary)
        ? formatPlainBiasSummary(bias.summary, { isComplete: isMeetingComplete })
        : null;

    // Surface real #23 Podcast / YouTube preview mentions from stored runner audits (unclipped full text)
    const podcastMentions: MeetingIntelMention[] = [];
    for (const r of mRaces) {
      for (const sr of r.scored_runners || []) {
        if (sr.is_scratched) continue;
        const audit = sr.locked_audit_23pt?.length ? sr.locked_audit_23pt : sr.audit_23pt || [];
        const yt = audit.find((f) => f.key === 'youtube_transcripts');
        if (yt && (yt.populated ?? yt.has_data) && yt.reason && Math.abs(yt.score - 5.0) >= 0.3) {
          const clean = yt.reason
            .replace(/^\[[^\]]+\]\s*/g, '')
            .replace(/\s+/g, ' ')
            .trim();
          if (clean.length >= 12) {
            podcastMentions.push({
              raceId: r.race_id,
              raceNumber: r.race_number,
              runnerNumber: sr.runner_number,
              runnerName: sr.name,
              sentiment: yt.score >= 5.6 ? 'positive' : yt.score <= 4.4 ? 'negative' : 'neutral',
              snippet: clean,
            });
          }
        }
      }
    }

    const latestRaceRail = [...mRaces]
      .reverse()
      .find((r) => typeof r.rail_position === 'string' && r.rail_position.trim().length > 0)
      ?.rail_position;

    out.push({
      meetingSlug: m.meeting_slug,
      displayName: m.display_name || m.name,
      state: m.state || '',
      tier: m.tier,
      trackCondition: formatTrackCondition(m.track_condition || mRaces[0]?.track_condition),
      railPosition: formatRailPosition(latestRaceRail || m.rail_position || mRaces[0]?.rail_position),
      weatherLine: weatherBits.join(' · ') || 'Weather TBC',
      windEffect,
      biasSummary,
      resultedCount: resulted.length,
      upcomingCount: upcoming.length,
      abandonedCount: abandoned.length,
      totalCount: mRaces.length || m.race_count || 0,
      firstUpcomingRaceId: upcoming[0]?.race_id ?? null,
      firstRaceId: mRaces[0]?.race_id ?? null,
      podcastMentions: podcastMentions.slice(0, 8),
    });
  }

  return out.sort((a, b) => a.displayName.localeCompare(b.displayName));
}

export interface DayRecapSummary {
  resultedCount: number;
  abandonedCount: number;
  topPickWins: number;
  topPickPlaces: number;
  topPickTotal: number;
  biggestFirmingWinner: {
    raceId: string;
    meetingSlug: string;
    meetingName: string;
    raceNumber: number;
    runnerNumber: number;
    runnerName: string;
    openingWin: number;
    liveWin: number;
    movePct: number;
    sp?: number;
  } | null;
  topFairHits: {
    raceId: string;
    meetingSlug: string;
    meetingName: string;
    raceNumber: number;
    runnerNumber: number;
    runnerName: string;
    edgePct: number;
    liveWin: number;
    sp?: number;
  }[];
}

export function buildDayRecap(races: RaceDoc[]): DayRecapSummary {
  const resulted = races.filter(isRaceResulted);
  const abandoned = races.filter(isRaceAbandoned);

  let topPickWins = 0;
  let topPickPlaces = 0;
  let topPickTotal = 0;
  let biggestFirmingWinner: DayRecapSummary['biggestFirmingWinner'] = null;
  const fairHits: DayRecapSummary['topFairHits'] = [];

  for (const r of resulted) {
    const winners = (r.results || []).filter((res) => res.position === 1);
    const winnerNums = new Set(winners.map((w) => w.runner_number));
    const top3Nums = new Set((r.results || []).filter((res) => res.position <= 3).map((x) => x.runner_number));

    const topPickNum = r.win_selection
      ? getActiveWinSelectionRunnerNumber(r)
      : (getTopFourRunners(r.scored_runners || [])[0]?.runner_number ?? null);
    if (topPickNum !== null) {
      topPickTotal += 1;
      if (winnerNums.has(topPickNum)) topPickWins += 1;
      if (top3Nums.has(topPickNum)) topPickPlaces += 1;
    }

    const edges = computeRaceNoVigEdges(r.scored_runners || []);

    for (const sr of r.scored_runners || []) {
      if (!winnerNums.has(sr.runner_number)) continue;
      const sp = r.final_sp_by_runner?.[String(sr.runner_number)];

      const move = classifyRunnerMarketMove(sr, r.scored_runners, r.scratched_runners);
      if (
        move.direction === 'firming' &&
        move.movePct >= 10 &&
        move.openingWinRaw !== null &&
        move.liveWin !== null &&
        (!biggestFirmingWinner || move.movePct > biggestFirmingWinner.movePct)
      ) {
        biggestFirmingWinner = {
          raceId: r.race_id,
          meetingSlug: r.meeting_slug,
          meetingName: r.meeting_name,
          raceNumber: r.race_number,
          runnerNumber: sr.runner_number,
          runnerName: sr.name,
          openingWin: move.openingWinAdj ?? move.openingWinRaw,
          liveWin: move.liveWin,
          movePct: move.movePct,
          sp,
        };
      }

      const edge = edges.get(sr.runner_number);
      if (edge?.isModelLean && sr.live_win >= 1.5 && sr.live_win < 21.0) {
        fairHits.push({
          raceId: r.race_id,
          meetingSlug: r.meeting_slug,
          meetingName: r.meeting_name,
          raceNumber: r.race_number,
          runnerNumber: sr.runner_number,
          runnerName: sr.name,
          edgePct: edge.edgePct,
          liveWin: sr.live_win,
          sp,
        });
      }
    }
  }

  fairHits.sort((a, b) => b.edgePct - a.edgePct);

  return {
    resultedCount: resulted.length,
    abandonedCount: abandoned.length,
    topPickWins,
    topPickPlaces,
    topPickTotal,
    biggestFirmingWinner,
    topFairHits: fairHits.slice(0, 4),
  };
}

export interface DailyBriefingMeetingStatus {
  meetingSlug: string;
  displayName: string;
  state: string;
  statusLabel: string;
  hasBias: boolean;
  firstRaceId: string | null;
}

export interface DailyBriefingSummary {
  meetingsText: string;
  progressText: string;
  standoutText: string | null;
  topFirmer: {
    raceId: string;
    meetingSlug: string;
    runnerNumber: number;
    label: string;
    movePct: number;
  } | null;
  activeBias: {
    meetingName: string;
    summary: string;
  } | null;
  meetingStatuses: DailyBriefingMeetingStatus[];
}

function summarizeMeetingBiasChip(m: MeetingSnapshot): { label: string; hasBias: boolean } {
  if (m.biasSummary && m.biasSummary.trim()) {
    const low = m.biasSummary.toLowerCase();
    const bits: string[] = [];
    if (low.includes('even pace') || low.includes('pace=neutral') || low.includes('neutral pace')) {
      bits.push('Even pace');
    } else if (low.includes('on-pace')) {
      bits.push('On-pace favoured');
    } else if (low.includes('backmarkers') || low.includes('swoopers')) {
      bits.push('Backmarkers favoured');
    }
    if (low.includes('inside barriers')) bits.push('Inside draw');
    else if (low.includes('wide barriers')) bits.push('Wide draw');
    if (bits.length > 0) return { label: bits.join(' · '), hasBias: true };
    const compact = m.biasSummary.replace(/^After\s+\d+\s+races?:\s*/i, '').trim();
    return { label: compact.length > 34 ? `${compact.slice(0, 33).trimEnd()}…` : compact, hasBias: true };
  }
  if (m.resultedCount === 0 && m.upcomingCount > 0) {
    return { label: 'Awaiting R1', hasBias: false };
  }
  if (m.upcomingCount === 0 && m.resultedCount > 0) {
    return { label: 'Complete', hasBias: false };
  }
  return { label: `${m.resultedCount}/${m.totalCount} done`, hasBias: false };
}

/**
 * Builds a single calm, non-promotional Daily Briefing summary from existing Today telemetry.
 */
export function buildDailyBriefing(params: {
  totalMeetings: number;
  resultedCount: number;
  totalRaces: number;
  abandonedCount: number;
  upcomingCount: number;
  totalStandout: number;
  firmers: MarketMoverItem[];
  meetingSnapshots: MeetingSnapshot[];
}): DailyBriefingSummary {
  const {
    totalMeetings,
    resultedCount,
    totalRaces,
    abandonedCount,
    upcomingCount,
    totalStandout,
    firmers,
    meetingSnapshots,
  } = params;

  const meetingsText = `${totalMeetings} ${totalMeetings === 1 ? 'meeting' : 'meetings'}`;
  const progressText =
    `${resultedCount}/${totalRaces} resulted` +
    (abandonedCount > 0 ? ` (${abandonedCount} abnd)` : '');

  const standoutText = upcomingCount > 0 ? `${totalStandout} standout` : null;

  const lead = upcomingCount > 0 ? firmers[0] : undefined;
  const topFirmer = lead
    ? {
        raceId: lead.raceId,
        meetingSlug: lead.meetingSlug,
        runnerNumber: lead.runnerNumber,
        label: `#${lead.runnerNumber} ${normalizeApostropheCasing(lead.runnerName)} (${lead.meetingName} R${lead.raceNumber})`,
        movePct: lead.movePct,
      }
    : null;

  const biasSnap = meetingSnapshots.find((m) => Boolean(m.biasSummary && m.biasSummary.trim()));
  const activeBias = biasSnap
    ? {
        meetingName: biasSnap.displayName,
        summary: biasSnap.biasSummary!,
      }
    : null;

  const meetingStatuses: DailyBriefingMeetingStatus[] = meetingSnapshots.map((m) => {
    const chip = summarizeMeetingBiasChip(m);
    return {
      meetingSlug: m.meetingSlug,
      displayName: m.displayName,
      state: m.state,
      statusLabel: chip.label,
      hasBias: chip.hasBias,
      firstRaceId: m.firstUpcomingRaceId || m.firstRaceId,
    };
  });

  return {
    meetingsText,
    progressText,
    standoutText,
    topFirmer,
    activeBias,
    meetingStatuses,
  };
}
