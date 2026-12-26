import type { AuditFactor, MeetingDoc, RaceDoc, ScoredRunner } from './types';
import {
  cleanFactorReason,
  formatRailPosition,
  formatSkipLabel,
  formatTrackCondition,
  getPlainFactorLabel,
} from './plainLabels';

function getRunnerWinProb(r: ScoredRunner): number {
  const p = r.probabilities?.win;
  if (typeof p === 'number' && Number.isFinite(p) && p > 0) return p;
  if (typeof r.rated_price === 'number' && Number.isFinite(r.rated_price) && r.rated_price > 0) {
    return 1 / r.rated_price;
  }
  return 0;
}

/**
 * Returns up to 4 active (non-scratched) runners ordered strictly by unclipped
 * `probabilities.win` descending (falling back to `rated_price` asc -> `rank` asc -> `runner_number` asc).
 */
export function getTopFourRunners(runners: ScoredRunner[] = []): ScoredRunner[] {
  const active = runners.filter((r) => !r.is_scratched);
  return [...active]
    .sort((a, b) => {
      const pA = getRunnerWinProb(a);
      const pB = getRunnerWinProb(b);
      if (Math.abs(pB - pA) > 1e-9) return pB - pA;

      const rpA = a.rated_price > 0 ? a.rated_price : Number.POSITIVE_INFINITY;
      const rpB = b.rated_price > 0 ? b.rated_price : Number.POSITIVE_INFINITY;
      if (Math.abs(rpA - rpB) > 1e-6) return rpA - rpB;

      const rA = a.rank > 0 ? a.rank : Number.POSITIVE_INFINITY;
      const rB = b.rank > 0 ? b.rank : Number.POSITIVE_INFINITY;
      if (rA !== rB) return rA - rB;

      return a.runner_number - b.runner_number;
    })
    .slice(0, 4);
}

/**
 * Formats the deterministic Selections header string (e.g., "11-12-2-4").
 */
export function formatTopFourSelections(topFour: ScoredRunner[]): string {
  return topFour.map((r) => r.runner_number).join('-');
}

function trimToConciseBlurb(raw: string, maxChars: number = 175): string {
  const cleaned = raw.replace(/\s+/g, ' ').trim();
  if (cleaned.length <= maxChars) return cleaned;

  // Prefer breaking cleanly on the end of the first complete sentence if reasonably informative
  const firstSentenceEnd = cleaned.search(/[.!?](?:\s|$)/);
  if (firstSentenceEnd >= 45 && firstSentenceEnd + 1 <= maxChars) {
    return cleaned.slice(0, firstSentenceEnd + 1);
  }

  const sliced = cleaned.slice(0, maxChars - 1);
  const lastSpace = sliced.lastIndexOf(' ');
  const base = lastSpace > maxChars * 0.6 ? sliced.slice(0, lastSpace) : sliced;
  return `${base.replace(/[,;:\-\s]+$/, '')}…`;
}

function getRunnerComposite(runner: ScoredRunner): number {
  if (
    typeof runner.locked_composite_score === 'number' &&
    Number.isFinite(runner.locked_composite_score)
  ) {
    return runner.locked_composite_score;
  }
  return runner.composite_score;
}

export function getDisplayCompositeScore(runner: ScoredRunner): number {
  return Math.round(getRunnerComposite(runner));
}

function isUsableReason(reason?: string): boolean {
  const s = (reason || '').trim();
  if (!s) return false;
  return !/^(no data available|neutral\s*\(no data\)|no extra note recorded\.?)$/i.test(s);
}

/**
 * Builds a deterministic 1–2 line selection blurb strictly from stored runner fields:
 * 1. `ai_note` (if present)
 * 2. Concise trimmed `form_comment` OR top 2 positive factors from `locked_audit_23pt` / `audit_23pt`
 *    + `#25` firming/drifting move (`opening_win -> live_win`) + `#23` podcast/YouTube snippet if present.
 */
export function buildRunnerSelectionBlurb(runner: ScoredRunner): string {
  const aiNote = (runner.ai_note || '').trim();
  if (aiNote) {
    return trimToConciseBlurb(aiNote, 185);
  }

  const formComment = (runner.form_comment || '').trim();
  if (formComment) {
    return trimToConciseBlurb(formComment, 175);
  }

  const audit: AuditFactor[] =
    runner.locked_audit_23pt && runner.locked_audit_23pt.length > 0
      ? runner.locked_audit_23pt
      : runner.audit_23pt || [];

  const parts: string[] = [];

  // Top 2 positive populated factors (excluding market_fluc and youtube_transcripts which are added cleanly below)
  const positiveFactors = audit
    .filter(
      (f) =>
        f.key !== 'market_fluc' &&
        f.key !== 'youtube_transcripts' &&
        (f.weight ?? 0) > 0 &&
        (f.populated ?? f.has_data) &&
        f.score >= 5.5
    )
    .sort((a, b) => b.score - a.score || b.weight - a.weight)
    .slice(0, 2);

  for (const f of positiveFactors) {
    const label = getPlainFactorLabel(f.key, f.label);
    const reason = cleanFactorReason(f.reason, true);
    if (isUsableReason(f.reason)) {
      parts.push(`${label} (${f.score.toFixed(1)}/10): ${trimToConciseBlurb(reason, 75)}`);
    } else {
      parts.push(`${label} (${f.score.toFixed(1)}/10)`);
    }
  }

  // #25 firming / drifting market move
  const fluc = runner.market_fluc;
  if (
    fluc &&
    (fluc.direction === 'Firmer' || fluc.direction === 'Drifter') &&
    fluc.opening_win > 1 &&
    fluc.live_win > 1 &&
    Math.abs(fluc.opening_win - fluc.live_win) >= 0.05
  ) {
    const verb = fluc.direction === 'Firmer' ? 'Firming' : 'Drifting';
    parts.push(`${verb} $${fluc.opening_win.toFixed(2)} → $${fluc.live_win.toFixed(2)}`);
  }

  // #23 podcast / YouTube preview snippet
  const ytFactor = audit.find((f) => f.key === 'youtube_transcripts');
  if (
    ytFactor &&
    (ytFactor.populated ?? ytFactor.has_data) &&
    isUsableReason(ytFactor.reason) &&
    Math.abs((ytFactor.score ?? 5) - 5) >= 0.2
  ) {
    parts.push(`Preview intel: ${trimToConciseBlurb(ytFactor.reason, 75)}`);
  }

  if (parts.length > 0) {
    return trimToConciseBlurb(parts.join(' · '), 195);
  }

  const speedLabel = runner.speedmap_label ? `${runner.speedmap_label} profile` : 'balanced profile';
  return `Rated ${getDisplayCompositeScore(runner)}/100 on ${speedLabel}.`;
}

/**
 * Compact 1–2 sentence race context note built strictly from existing stored race metadata
 * (zero LLM calls, zero invented editorial text).
 */
export function buildRaceContextNote(
  race: RaceDoc,
  meeting: MeetingDoc,
  top1?: ScoredRunner | null
): string {
  const cond = formatTrackCondition(race.track_condition || meeting.track_condition);
  const rail = formatRailPosition(race.rail_position || meeting.rail_position);
  const weather = race.weather || meeting.weather;

  const s1Parts: string[] = [`${race.distance}m on ${cond} (${rail})`];

  const windKmh = weather?.wind_kph ?? weather?.wind_speed_kmh;
  if (
    weather &&
    typeof windKmh === 'number' &&
    !Number.isNaN(windKmh) &&
    weather.effect &&
    !/no data|unavailable/i.test(weather.effect)
  ) {
    const dir = weather.wind_compass ? ` ${weather.wind_compass}` : '';
    s1Parts.push(`${Math.round(windKmh)} km/h${dir} (${weather.effect})`);
  }

  const biasSummary = (race.meeting_bias?.summary || '').trim();
  if (
    biasSummary &&
    !/no earlier settled races|manual race upload/i.test(biasSummary)
  ) {
    s1Parts.push(biasSummary.replace(/\.$/, ''));
  }

  const sentence1 = `${s1Parts.join(' · ')}.`;

  if (!top1) return sentence1;

  const winSel = race.win_selection;
  const rating = getDisplayCompositeScore(top1);
  const pace = top1.speedmap_label ? `, ${top1.speedmap_label}` : '';
  const mktTxt = top1.live_win > 0 ? `$${top1.live_win.toFixed(2)} market` : 'market TBC';
  const watchSuffix =
    winSel && winSel.runner_number === top1.runner_number && winSel.skipped
      ? ` (${formatSkipLabel(winSel.skip_reason, winSel.skip_badge)})`
      : '';

  const sentence2 = `Top Pick #${top1.runner_number} ${top1.name} (${rating}/100${pace}) rates $${top1.rated_price.toFixed(2)} vs. ${mktTxt}${watchSuffix}.`;
  return `${sentence1} ${sentence2}`;
}
