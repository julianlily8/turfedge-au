import type { AuditFactor, MeetingDoc, RaceDoc, ScoredRunner } from './types';
import type { RunnerNoVigEdge } from './modelMetrics';
import {
  flattenParentheses,
  formatRailPosition,
  formatSkipLabel,
  formatTrackCondition,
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

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function ensureSentenceEnding(text: string): string {
  const t = text.trim();
  if (!t) return '';
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

function capitalizeFirst(text: string): string {
  const t = text.trim();
  if (!t) return '';
  return t.charAt(0).toUpperCase() + t.slice(1);
}

const BOILERPLATE_TRAILING_RE =
  /(?:^|\s+)(?:something for the multiples|best bet|danger|next best|roughie|value bet|tip|suggested bet|verdict|quaddie|exacta|trifecta|first\s*4|selections?)\s*:\s*$/i;

const BOILERPLATE_LEADING_RE =
  /^(?:something for the multiples|best bet|danger|next best|roughie|value bet|tip|suggested bet|verdict)\s*:\s*/i;

/**
 * Cleans editorial `form_comment` or `ai_note` text:
 * - Strips leading horse-name + optional `(N)` tab-number prefix (e.g. "JACKKNIFE (2) ", "BOURNE LEGACY (5)")
 * - Strips Ladbrokes boilerplate headers/trailers ("Something for the Multiples:", "Best Bet:", dangling labels ending in `:`)
 * - Returns `null` if the remaining meaningful text is `< 25` characters.
 */
export function cleanEditorialBlurb(raw?: string | null, horseName?: string): string | null {
  let s = (raw || '').replace(/\s+/g, ' ').trim();
  if (!s) return null;

  // Strip leading boilerplate label if present
  s = s.replace(BOILERPLATE_LEADING_RE, '').trim();

  // Strip leading horse name (case-insensitive) + optional "(tab_no)" and punctuation
  const cleanName = (horseName || '').trim();
  if (cleanName) {
    const nameRe = new RegExp(`^${escapeRegExp(cleanName)}(?:\\s*\\(\\d+\\))?\\s*[-–—:]?\\s*`, 'i');
    s = s.replace(nameRe, '').trim();
  }

  // Fallback: strip any ALL-CAPS horse prefix + "(N)" like "BOURNE LEGACY (5) " or "VEGA VIXEN (4) "
  s = s.replace(/^[A-Z0-9''\-]+(?:\s+[A-Z0-9''\-]+){0,5}\s*\(\d+\)\s*[-–—:]?\s*/, '').trim();

  // Strip trailing Ladbrokes boilerplate phrases (loop in case stacked)
  for (let i = 0; i < 3; i++) {
    const next = s
      .replace(BOILERPLATE_TRAILING_RE, '')
      .replace(/(?:^|[.!?]\s+)[A-Za-z][A-Za-z0-9\s/&-]{1,36}:\s*$/, (m) => {
        const lead = m.match(/^[.!?]/)?.[0] || '';
        return lead;
      })
      .trim();
    if (next === s) break;
    s = next;
  }

  // Strip any bare trailing colon
  s = s.replace(/\s*:\s*$/, '').trim();

  if (s.length < 25) return null;
  return ensureSentenceEnding(capitalizeFirst(s));
}

function plural(n: number, singular: string, pluralWord?: string): string {
  return `${n} ${n === 1 ? singular : pluralWord || `${singular}s`}`;
}

function formatTrackCodeToReadable(code?: string): string {
  const c = (code || '').trim().toUpperCase();
  const map: Record<string, string> = {
    PAKM: 'Pakenham',
    FLEM: 'Flemington',
    CRAN: 'Cranbourne',
    BRAT: 'Ballarat',
    SANH: 'Sandown',
    SANL: 'Sandown',
    CAUL: 'Caulfield',
    MORN: 'Mornington',
    BALN: 'Balnarring',
    KYNE: 'Kyneton',
    MORT: 'Mortlake',
    RAND: 'Randwick',
    RHIL: 'Rosehill',
    WFM: 'Warwick Farm',
    CANT: 'Canterbury',
    KENS: 'Kensington',
    EFM: 'Eagle Farm',
    DOOM: 'Doomben',
    SCST: 'Sunshine Coast',
    GCST: 'Gold Coast',
    MRPK: 'Morphettville',
    MORP: 'Morphettville',
    BKVA: 'Balaklava',
    ASCT: 'Ascot',
    BLMT: 'Belmont',
  };
  return map[c] || (code || '').trim();
}

function buildFormClassSentence(audit: AuditFactor[]): string | null {
  const ctd = audit.find((f) => f.key === 'class_track_distance');
  if (!ctd || !(ctd.populated ?? ctd.has_data)) return null;
  const m = (ctd.reason || '').match(/(\d+)W[-/](\d+)P\s+from\s+last\s+(\d+)\s+tracked\s+starts/i);
  if (!m) return null;
  const wins = Number(m[1]);
  const places = Number(m[2]);
  const starts = Number(m[3]);
  if (starts <= 0) return null;

  if (wins >= 2 || (wins >= 1 && ctd.score >= 7.0)) {
    const record =
      places > 0
        ? `${plural(wins, 'win')} and ${plural(places, 'placing')} from ${starts} tracked starts`
        : `${plural(wins, 'win')} from ${starts} tracked starts`;
    return `Strong record at the class, track and distance (${record}).`;
  }
  if (wins === 1 || places >= 2) {
    const record =
      wins > 0
        ? `${plural(wins, 'win')} and ${plural(places, 'placing')} from ${starts} tracked starts`
        : `${plural(places, 'placing')} from ${starts} tracked starts`;
    return `Consistent recent profile (${record}).`;
  }
  return null;
}

function buildPaceDrawSentence(
  runner: ScoredRunner,
  audit: AuditFactor[],
  trackCondition?: string
): string | null {
  const smRaw = (runner.speedmap_label || '').trim();
  const smLower = smRaw.toLowerCase();
  const condStr = trackCondition ? formatTrackCondition(trackCondition) : '';
  const condBit = condStr && condStr !== 'Track TBC' ? ` on a ${condStr} track` : '';
  const bar = runner.barrier > 0 ? runner.barrier : null;
  const barFactor = audit.find((f) => f.key === 'barrier_geometry');
  const speedFactor = audit.find((f) => f.key === 'speedmap_pace');

  const isInside = Boolean(bar && (bar <= 3 || (barFactor && barFactor.score >= 6.8)));
  const isWide = Boolean(bar && barFactor && barFactor.score <= 4.7);

  const drawPhrase = bar
    ? isInside
      ? `from an inside draw (barrier ${bar})`
      : isWide
      ? `from wide barrier ${bar}`
      : `from barrier ${bar}`
    : '';

  if (smLower === 'leader') {
    const paceDesc =
      speedFactor && speedFactor.score >= 7.5
        ? 'Maps to lead and control the tempo'
        : 'Maps right on speed';
    return ensureSentenceEnding(`${paceDesc}${drawPhrase ? ` ${drawPhrase}` : ''}${condBit}`);
  }
  if (smLower) {
    const paceWords = smLower === 'on-pace' || smLower === 'pace' ? 'on-pace' : smLower;
    return ensureSentenceEnding(`Maps ${paceWords}${drawPhrase ? ` ${drawPhrase}` : ''}${condBit}`);
  }
  if (drawPhrase) {
    return ensureSentenceEnding(`Draws ${drawPhrase.replace(/^from\s+/, '')}${condBit}`);
  }
  return null;
}

function buildFitnessTrialSentence(runner: ScoredRunner, audit: AuditFactor[]): string | null {
  const days =
    typeof runner.days_since_last_run === 'number' && runner.days_since_last_run >= 0
      ? runner.days_since_last_run
      : null;

  const latestTrial =
    Array.isArray(runner.trial_runs) && runner.trial_runs.length > 0 ? runner.trial_runs[0] : null;
  const trialKind = latestTrial
    ? `${latestTrial.kind || ''} ${latestTrial.source || ''}`.toLowerCase().includes('jump')
      ? 'jumpout'
      : 'trial'
    : null;
  const trialVenue = latestTrial?.venue ? formatTrackCodeToReadable(latestTrial.venue) : '';
  const trialPos = typeof latestTrial?.position === 'number' && latestTrial.position > 0 ? latestTrial.position : null;

  let trialPhrase = '';
  if (latestTrial && trialKind) {
    const venueBit = trialVenue ? `${trialVenue} ` : '';
    if (trialPos === 1) {
      trialPhrase = `off a ${venueBit}${trialKind} win`;
    } else if (trialPos === 2) {
      trialPhrase = `off a runner-up ${venueBit}${trialKind}`;
    } else {
      trialPhrase = `with a ${venueBit}${trialKind} under the belt`;
    }
  } else {
    const trFactor = audit.find((f) => f.key === 'recent_trials');
    if (trFactor && (trFactor.populated ?? trFactor.has_data) && trFactor.score >= 6.8) {
      const wonMatch = (trFactor.reason || '').match(/won\s+([a-z\s]+?)\s+(jumpout|trial)/i);
      if (wonMatch) {
        trialPhrase = `off a ${wonMatch[1].trim()} ${wonMatch[2].toLowerCase()} win`;
      }
    }
  }

  if (runner.is_debutant || runner.career_starts === 0) {
    return trialPhrase
      ? ensureSentenceEnding(`Debutant stepping out ${trialPhrase}`)
      : 'Makes racecourse debut here.';
  }

  if (days !== null) {
    if (days >= 42) {
      const wks = Math.round(days / 7);
      return trialPhrase
        ? ensureSentenceEnding(`Resumes off a ${wks}-week spell ${trialPhrase}`)
        : ensureSentenceEnding(`Resumes fresh off a ${wks}-week spell`);
    }
    if (days >= 10 && days <= 24) {
      return trialPhrase
        ? ensureSentenceEnding(`Peak ${days}-day spacing ${trialPhrase}`)
        : `Peak ${days}-day spacing between runs.`;
    }
    if (days <= 9) {
      return `On a quick ${days}-day back-up.`;
    }
    return trialPhrase
      ? ensureSentenceEnding(`${days} days between runs ${trialPhrase}`)
      : `${days} days since last race start.`;
  }

  return trialPhrase ? ensureSentenceEnding(`Arrives ${trialPhrase}`) : null;
}

function buildConnectionsSentence(runner: ScoredRunner, audit: AuditFactor[]): string | null {
  const jockey = (runner.jockey || '').trim();
  const trainer = (runner.trainer || '').trim();
  const jf = audit.find((f) => f.key === 'jockey_form');

  let jockeyStat = '';
  if (jf && (jf.populated ?? jf.has_data) && jf.score >= 6.8) {
    const m = (jf.reason || '').match(/(\d+)W\/(\d+)P\s+from\s+(\d+)\s+rides/i);
    if (m) {
      const w = Number(m[1]);
      const p = Number(m[2]);
      const n = Number(m[3]);
      if (w >= 4 || p >= 14) {
        jockeyStat = ` (${plural(w, 'win')}, ${plural(p, 'placing')} from last ${n})`;
      }
    }
  }

  const claimBit =
    runner.apprentice_claim_kg && runner.apprentice_claim_kg > 0
      ? ` with a ${runner.apprentice_claim_kg}kg claim`
      : '';

  if (jockey && jockey !== 'TBA' && jockey !== 'TBC' && trainer && trainer !== 'Unknown') {
    return `Ridden by ${jockey}${jockeyStat}${claimBit} for ${trainer}.`;
  }
  if (jockey && jockey !== 'TBA' && jockey !== 'TBC') {
    return `Ridden by ${jockey}${jockeyStat}${claimBit}.`;
  }
  if (trainer && trainer !== 'Unknown') {
    return `Prepared by the ${trainer} stable.`;
  }
  return null;
}

function buildMarketAndMediaSentences(runner: ScoredRunner, audit: AuditFactor[]): string[] {
  const out: string[] = [];

  const fluc = runner.market_fluc;
  if (
    fluc &&
    fluc.opening_win > 1 &&
    fluc.live_win > 1 &&
    Math.abs(fluc.opening_win - fluc.live_win) >= 0.1
  ) {
    if (fluc.direction === 'Firmer') {
      out.push(
        `Backed firmly in early betting from $${fluc.opening_win.toFixed(2)} into $${fluc.live_win.toFixed(2)}.`
      );
    } else if (fluc.direction === 'Drifter') {
      out.push(
        `Easy in early betting from $${fluc.opening_win.toFixed(2)} out to $${fluc.live_win.toFixed(2)}.`
      );
    }
  }

  const yt = audit.find((f) => f.key === 'youtube_transcripts');
  if (
    yt &&
    (yt.populated ?? yt.has_data) &&
    Math.abs((yt.score ?? 5) - 5) >= 0.4 &&
    yt.reason &&
    !/not singled out|no data|neutral/i.test(yt.reason)
  ) {
    const cleanedYt = yt.reason
      .replace(/^(?:YouTube|Podcast)\s*\(([^)]+)\)\s*:\s*/i, '$1 preview: ')
      .replace(/\s+/g, ' ')
      .trim();
    if (cleanedYt.length >= 15) {
      out.push(ensureSentenceEnding(capitalizeFirst(cleanedYt)));
    }
  }

  return out;
}

/**
 * Builds a smooth, Sportsbet-style 2–4 sentence racing blurb (~220–420 chars) strictly from
 * existing stored runner & race fields — zero debug scores `(X.X/10)`, zero Bayes SR formulas,
 * zero raw Ladbrokes boilerplate, and zero `0.0L` bogus margins.
 */
export function buildRunnerSelectionBlurb(
  runner: ScoredRunner,
  opts: { trackCondition?: string } = {}
): string {
  const audit: AuditFactor[] =
    runner.locked_audit_23pt && runner.locked_audit_23pt.length > 0
      ? runner.locked_audit_23pt
      : runner.audit_23pt || [];

  const cleanForm = cleanEditorialBlurb(runner.form_comment, runner.name);
  const cleanAi = cleanEditorialBlurb(runner.ai_note, runner.name);

  // Pick the richer cleaned editorial base if available
  const baseEditorial =
    cleanForm && (!cleanAi || cleanForm.length >= cleanAi.length)
      ? cleanForm
      : cleanAi || cleanForm;

  const formSentence = buildFormClassSentence(audit);
  const paceSentence = buildPaceDrawSentence(runner, audit, opts.trackCondition);
  const fitnessSentence = buildFitnessTrialSentence(runner, audit);
  const connectionsSentence = buildConnectionsSentence(runner, audit);
  const marketMediaSentences = buildMarketAndMediaSentences(runner, audit);

  // If we have a clean editorial base: keep it in full, and enrich with 1–2 non-redundant
  // plain-English supporting sentences when short (< 180 chars) so every Top 4 runner is substantive
  if (baseEditorial) {
    if (baseEditorial.length >= 180) {
      return baseEditorial;
    }

    const baseLower = baseEditorial.toLowerCase();
    const extras: string[] = [];

    // Prioritize non-redundant market move, pace/draw, connections, fitness/form
    const candidates = [
      ...marketMediaSentences,
      paceSentence,
      connectionsSentence,
      fitnessSentence,
      formSentence,
    ].filter((s): s is string => Boolean(s));

    for (const c of candidates) {
      if (extras.length >= 2) break;
      const cLower = c.toLowerCase();
      // Skip if base editorial already covers trial/spell/claim/jockey
      if (cLower.includes('trial') && baseLower.includes('trial')) continue;
      if (cLower.includes('jumpout') && (baseLower.includes('jumpout') || baseLower.includes('trial'))) continue;
      if (cLower.includes('resumes') && (baseLower.includes('resumes') || baseLower.includes('kicks off'))) continue;
      if (runner.jockey && cLower.includes(runner.jockey.toLowerCase()) && baseLower.includes(runner.jockey.toLowerCase())) continue;

      const combinedLen = baseEditorial.length + 1 + [...extras, c].join(' ').length;
      if (combinedLen <= 420) {
        extras.push(c);
      }
    }

    return extras.length > 0 ? `${baseEditorial} ${extras.join(' ')}` : baseEditorial;
  }

  // No editorial blurb (or stub like "BOURNE LEGACY (5)") -> build full 2–4 sentence racing prose
  const sentences: string[] = [];
  const ordered = [
    formSentence,
    paceSentence,
    fitnessSentence,
    connectionsSentence,
    ...marketMediaSentences,
  ].filter((s): s is string => Boolean(s));

  for (const s of ordered) {
    if (sentences.length >= 4) break;
    const candidateTotal = [...sentences, s].join(' ').length;
    if (sentences.length >= 2 && candidateTotal > 420) break;
    sentences.push(s);
  }

  if (sentences.length > 0) {
    return sentences.join(' ');
  }

  const speedLabel = runner.speedmap_label ? `${runner.speedmap_label.toLowerCase()} profile` : 'balanced profile';
  return `Rates ${getDisplayCompositeScore(runner)}/100 on a ${speedLabel} from barrier ${runner.barrier}.`;
}

/**
 * Compact 1–2 sentence race context note built strictly from existing stored race metadata
 * (zero LLM calls, zero invented editorial text, trailing periods stripped cleanly).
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
    s1Parts.push(`${Math.round(windKmh)} km/h${dir} (${flattenParentheses(weather.effect)})`);
  }

  const biasSummary = flattenParentheses(race.meeting_bias?.summary);
  if (
    biasSummary &&
    !/no earlier settled races|manual race upload/i.test(biasSummary)
  ) {
    s1Parts.push(biasSummary);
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

function firstSentenceOf(text: string, maxChars: number = 145): string {
  const cleaned = text.replace(/\s+/g, ' ').trim();
  if (!cleaned) return '';
  const match = cleaned.match(/^[^.!?]+[.!?]/);
  if (match && match[0].length <= maxChars) return match[0].trim();
  if (cleaned.length <= maxChars) return ensureSentenceEnding(cleaned);
  const cut = cleaned.slice(0, maxChars - 1);
  const sp = cut.lastIndexOf(' ');
  const base = sp > maxChars * 0.6 ? cut.slice(0, sp) : cut;
  return `${base.replace(/[,;:\-\s]+$/, '')}.`;
}

function summarizeExpectedPace(runners: ScoredRunner[]): string {
  const active = runners.filter((r) => !r.is_scratched);
  const leaders = active.filter((r) => {
    const sm = (r.speedmap_label || '').toLowerCase();
    return sm === 'leader' || sm === 'on-pace' || sm === 'pace';
  });
  if (leaders.length >= 4) {
    return 'Expect a genuine early tempo with several on-pace runners pushing forward.';
  }
  if (leaders.length >= 2) {
    const names = leaders
      .slice(0, 2)
      .map((r) => `#${r.runner_number} ${r.name}`)
      .join(' and ');
    return `Honest speed looks likely with ${names} rolling forward.`;
  }
  if (leaders.length === 1) {
    return `#${leaders[0].runner_number} ${leaders[0].name} maps to control a steady tempo up front.`;
  }
  return 'The speed map looks even with tactical positions up for grabs early.';
}

function buildCompactAngle(runner: ScoredRunner, trackCondition?: string): string {
  const full = buildRunnerSelectionBlurb(runner, { trackCondition });
  let lead = firstSentenceOf(full, 130).replace(/\.$/, '');
  // Remove redundant "on a Good 4 track" since sentence 1 already states surface, and flatten inner parens cleanly
  lead = lead
    .replace(/\s+on\s+a\s+[A-Za-z]+\s*\d*\s+track\b/gi, '')
    .replace(/\s*\((\d+\s+win[^()]*)\)/gi, ' with $1')
    .replace(/\s*\((barrier\s+\d+)\)/gi, ', $1')
    .replace(/\(([^()]+)\)/g, ', $1')
    .replace(/\s+,/g, ',')
    .replace(/\s+/g, ' ')
    .trim();
  return lead;
}

/**
 * Builds ONE cohesive 4–6 sentence plain-English race preview paragraph for the unified
 * Formline Top 4 sidebar & mobile Race Overview accordion.
 * Auto-prefers a stored race-level `race.race_preview` if present later.
 * Zero raw `(X.X/10)` scores, zero `Bayes SR`, zero Ladbrokes boilerplate or ALL-CAPS tab prefixes.
 */
export function buildUnifiedRacePreview(
  race: RaceDoc,
  meeting: MeetingDoc,
  topFour: ScoredRunner[],
  noVigEdges?: Map<number, RunnerNoVigEdge>
): string {
  const stored = (race.race_preview || '').replace(/\s+/g, ' ').trim();
  if (stored.length >= 40) {
    const cleaned = cleanEditorialBlurb(stored);
    if (cleaned) return cleaned;
  }

  const cond = formatTrackCondition(race.track_condition || meeting.track_condition);
  const rail = formatRailPosition(race.rail_position || meeting.rail_position);
  const weather = race.weather || meeting.weather;
  const windKmh = weather?.wind_kph ?? weather?.wind_speed_kmh;
  const windNote =
    weather &&
    typeof windKmh === 'number' &&
    !Number.isNaN(windKmh) &&
    weather.effect &&
    !/no data|unavailable/i.test(weather.effect)
      ? ` with ${Math.round(windKmh)} km/h ${weather.wind_compass || ''} winds (${flattenParentheses(weather.effect).toLowerCase()})`.replace(/\s+/g, ' ')
      : '';

  const sentences: string[] = [];

  // 1. Track / rail / wind context
  sentences.push(
    `Over ${race.distance}m on a ${cond} surface (${rail})${windNote}, this shapes as a competitive test.`
  );

  // 2. Pace / tempo expectation
  sentences.push(summarizeExpectedPace(race.scored_runners || []));

  // 3. #1 Top Pick case
  const p1 = topFour[0];
  if (p1) {
    const p1Edge = noVigEdges?.get(p1.runner_number);
    const p1Angle = buildCompactAngle(p1, cond);
    const leanBit =
      p1Edge?.isModelLean
        ? ` with a +${p1Edge.edgePct.toFixed(1)}% model lean against the fair market`
        : '';
    const p1Price = p1.live_win > 0 ? `$${p1.live_win.toFixed(2)}` : 'market TBC';
    sentences.push(
      `Top Pick #${p1.runner_number} ${p1.name} (Rating ${getDisplayCompositeScore(p1)}/100, rated $${p1.rated_price.toFixed(2)} vs. ${p1Price}) leads the way${leanBit}. ${ensureSentenceEnding(capitalizeFirst(p1Angle))}`
    );
  }

  // 4. #2 Danger case
  const p2 = topFour[1];
  if (p2) {
    const p2Angle = buildCompactAngle(p2, cond);
    const lowerP2 = `${p2Angle.charAt(0).toLowerCase()}${p2Angle.slice(1)}`;
    const startsWithVerb =
      /^(?:(?:is|has|was|does|did|wo|ca|could|should|would)n['’]t|(?:was|has|had|is|are|can|will|should|could|may|might|looks|comes|goes|gets|gives|takes|makes|holds|keeps|shows|brings|loves|likes|handles|enjoys|appreciates|suits|boasts|carries|returns|steps|strips|faces|meets|drops|rises|peaks|improves|rates|rolls|maps|kicks|resumes|arrives|draws|sits|settles|races|runs|ran|won|placed|finished|flashed|surged|fought|worked|trialled|backed|easy))\b/i.test(
        p2Angle
      );
    sentences.push(
      startsWithVerb
        ? `Main danger is #${p2.runner_number} ${p2.name} (barrier ${p2.barrier}, rated $${p2.rated_price.toFixed(2)}), who ${lowerP2}.`
        : `Main danger is #${p2.runner_number} ${p2.name} (barrier ${p2.barrier}, rated $${p2.rated_price.toFixed(2)}) — ${lowerP2}.`
    );
  }

  // 5. #3 & #4 angles
  const p3 = topFour[2];
  const p4 = topFour[3];
  if (p3 && p4) {
    const p3Note = buildCompactAngle(p3, cond);
    const p4Note = buildCompactAngle(p4, cond);
    sentences.push(
      `Next in line are #${p3.runner_number} ${p3.name} (${p3Note.charAt(0).toLowerCase()}${p3Note.slice(1)}) and #${p4.runner_number} ${p4.name} (${p4Note.charAt(0).toLowerCase()}${p4Note.slice(1)}).`
    );
  } else if (p3) {
    const p3Note = buildCompactAngle(p3, cond);
    sentences.push(
      `Rounding out the leading chances is #${p3.runner_number} ${p3.name} (${p3Note.charAt(0).toLowerCase()}${p3Note.slice(1)}).`
    );
  }

  return sentences.join(' ');
}
