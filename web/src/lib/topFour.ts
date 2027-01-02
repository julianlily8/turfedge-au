import type { AuditFactor, MeetingDoc, RaceDoc, ScoredRunner } from './types';
import type { RunnerNoVigEdge } from './modelMetrics';
import {
  expandTrackCode,
  expandTrackCodesInProse,
  flattenParentheses,
  formatRailPosition,
  formatSkipLabel,
  formatTrackCondition,
  normalizeApostropheCasing,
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
 * Collects every scratched runner number on a race across `scored_runners[].is_scratched`,
 * `scratched_runners[]`, and `scratched_numbers[]` so late scratchings are always excluded.
 */
export function getRaceScratchedNumberSet(
  race?: Pick<RaceDoc, 'scored_runners' | 'scratched_runners' | 'scratched_numbers'> | null
): Set<number> {
  const out = new Set<number>();
  if (!race) return out;
  for (const r of race.scored_runners || []) {
    if (r.is_scratched && typeof r.runner_number === 'number') out.add(r.runner_number);
  }
  for (const s of race.scratched_runners || []) {
    if (typeof s.runner_number === 'number') out.add(s.runner_number);
  }
  for (const n of race.scratched_numbers || []) {
    const num = Number(n);
    if (Number.isFinite(num) && num > 0) out.add(num);
  }
  return out;
}

/**
 * Returns the active Top Pick runner number for a race:
 * - On `v2.0` (`selection_rule === 'no_vig_edge'`), returns `win_selection.runner_number` ONLY when
 *   not skipped (`skip_reason !== 'no_qualifying_overlay'`), otherwise `null`.
 * - On legacy races, prefers `win_selection.runner_number` (when active) or Top 4 #1.
 */
export function getActiveWinSelectionRunnerNumber(
  race?: Pick<RaceDoc, 'win_selection' | 'scored_runners' | 'scratched_runners' | 'scratched_numbers'> | null
): number | null {
  if (!race) return null;
  const scratched = getRaceScratchedNumberSet(race);
  const ws = race.win_selection;
  if (ws) {
    if (ws.skipped && ws.skip_reason === 'no_qualifying_overlay') {
      return null;
    }
    if (typeof ws.runner_number === 'number' && ws.runner_number > 0 && !scratched.has(ws.runner_number)) {
      return ws.runner_number;
    }
  }
  const top1 = getTopFourRunners(race.scored_runners || [], Array.from(scratched))[0];
  return top1 ? top1.runner_number : null;
}

export function isV20AlignedRace(
  race?: Pick<RaceDoc, 'pricing_mode' | 'model_version' | 'date'> | null
): boolean {
  if (!race) return false;
  if (race.pricing_mode === 'convex_log_pool') return true;
  if (race.model_version === 'v2.0') return true;
  if (typeof race.date === 'string' && race.date.slice(0, 10) >= '2027-01-01') return true;
  return false;
}

type TopFourRaceInput = Pick<
  RaceDoc,
  'scored_runners' | 'scratched_runners' | 'scratched_numbers' | 'win_selection' | 'pricing_mode' | 'model_version' | 'date'
>;

function sortActiveByWinProb(
  runners: ScoredRunner[] = [],
  scratchedNumbers?: Iterable<number> | null
): ScoredRunner[] {
  const scratchSet = scratchedNumbers ? new Set<number>(scratchedNumbers) : null;
  const active = runners.filter(
    (r) => !r.is_scratched && (!scratchSet || !scratchSet.has(r.runner_number))
  );
  return [...active].sort((a, b) => {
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
  });
}

/**
 * Returns up to 4 active (non-scratched) runners for `FORMLINE TOP 4` & `Selections`:
 * - When called with a `v2.0` race (`pricing_mode === 'convex_log_pool'` or `model_version === 'v2.0'`
 *   or `date >= '2027-01-01'`) that has an active, non-skipped staked `win_selection`, places
 *   `win_selection` in slot #1 and fills slots #2-#4 with the top 3 remaining active runners by
 *   `probabilities.win` desc (matching `pricing.py` exotic anchors & Gemini previews).
 * - On archived `v1.2`/`v1.0` races (or when passed a plain `ScoredRunner[]` array), orders strictly
 *   by unclipped `probabilities.win` descending (falling back to `rated_price` asc -> `rank` asc -> `runner_number` asc).
 */
export function getTopFourRunners(race: TopFourRaceInput | null | undefined): ScoredRunner[];
export function getTopFourRunners(
  runners: ScoredRunner[],
  scratchedNumbers?: Iterable<number> | null
): ScoredRunner[];
export function getTopFourRunners(
  input: TopFourRaceInput | ScoredRunner[] | null | undefined = [],
  scratchedNumbers?: Iterable<number> | null
): ScoredRunner[] {
  if (!input) return [];
  if (Array.isArray(input)) {
    return sortActiveByWinProb(input, scratchedNumbers).slice(0, 4);
  }
  const scratchSet = getRaceScratchedNumberSet(input);
  if (scratchedNumbers) {
    for (const n of scratchedNumbers) scratchSet.add(n);
  }
  const sorted = sortActiveByWinProb(input.scored_runners || [], scratchSet);
  const ws = input.win_selection;
  const hasStakedWinSelection = Boolean(
    ws &&
      !ws.skipped &&
      (typeof ws.unit_stake !== 'number' || ws.unit_stake > 0) &&
      typeof ws.runner_number === 'number' &&
      ws.runner_number > 0
  );
  if (isV20AlignedRace(input) && hasStakedWinSelection && ws) {
    const wsRunner = sorted.find((r) => r.runner_number === ws.runner_number);
    if (wsRunner) {
      const remaining = sorted.filter((r) => r.runner_number !== ws.runner_number);
      return [wsRunner, ...remaining.slice(0, 3)];
    }
  }
  return sorted.slice(0, 4);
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

function trimDanglingTrailingPrepositions(text: string): string {
  let s = text.trim();
  const trailingPunct = s.match(/[.!?]$/)?.[0] || '';
  if (trailingPunct) s = s.slice(0, -1).trim();
  for (let i = 0; i < 4; i++) {
    const next = s
      // Strip chopped trailing participial/transitive clauses left when an upstream rival mention was cut off
      // e.g. "brings the strongest recent local result, having beaten" -> "brings the strongest recent local result"
      .replace(
        /[,;:\-\s]+\b(?:having\s+(?:beaten|defeated|edged|finished|placed|run|gone)|after\s+(?:beating|defeating|edging)|(?:beating|defeating|edging|behind|to\s+beat)|as\s+has|to\s+finish\s+(?:first|second|third|fourth|fifth)\s+to|has\s+a\s+use|a\s+use)\s*$/i,
        ''
      )
      .replace(
        /\s+\b(?:at|in|for|of|to|by|with|on|from|into|over|under|as|and|or|the|a|an|having|beaten|defeated|beating)\s*$/i,
        ''
      )
      .replace(/[,;:\-\s]+$/, '')
      .trim();
    if (next === s) break;
    s = next;
  }
  return trailingPunct ? `${s}${trailingPunct}` : s;
}

export interface PreviewTextSegment {
  text: string;
  bold: boolean;
}

/**
 * Splits a race preview paragraph into plain & bold segments so EVERY valid mention of the
 * Top 4 `#tab Horse Name` selections is bolded via safe JSX <strong> (never bolding non-Top-4 horses).
 */
export function splitPreviewBoldSegments(
  text: string,
  topFourRunners: Pick<ScoredRunner, 'runner_number' | 'name'>[] = []
): PreviewTextSegment[] {
  if (!text) return [];
  const tokens = topFourRunners
    .filter((r) => r.name && typeof r.runner_number === 'number')
    .map((r) => `#${r.runner_number} ${normalizeApostropheCasing(r.name)}`)
    .sort((a, b) => b.length - a.length);

  if (tokens.length === 0) {
    return [{ text, bold: false }];
  }

  const pattern = new RegExp(`(${tokens.map(escapeRegExp).join('|')})`, 'gi');
  const parts = text.split(pattern).filter((p) => p.length > 0);
  const tokenSet = new Set(tokens.map((t) => t.toLowerCase()));

  return parts.map((p) => {
    const key = p.toLowerCase();
    if (tokenSet.has(key)) {
      return { text: p, bold: true };
    }
    return { text: p, bold: false };
  });
}

const TOP_PICK_CUE_RE =
  /\b(?:one\s+to\s+beat|horse\s+to\s+beat|top\s+pick|sets\s+the\s+standard|clear\s+standout|hardest\s+to\s+beat)\b/i;

/**
 * Strict validator for stored `race.race_preview` against the live/locked Top 4:
 * Rejects if ANY Top 4 horse is missing, out of 1->2->3->4 order, a non-Top-4/scratched
 * horse `#N` is mentioned, or "one to beat"/"top pick" attaches to a non-#1 horse.
 */
export function isStoredPreviewValidForTopFour(
  preview: string,
  topFour: Pick<ScoredRunner, 'runner_number' | 'name'>[]
): boolean {
  const txt = (preview || '').replace(/\s+/g, ' ').trim();
  if (txt.length < 40 || /#tab\b/i.test(txt) || txt.includes('**')) return false;
  const expectedNums = topFour
    .slice(0, 4)
    .map((r) => Number(r.runner_number))
    .filter((n) => Number.isFinite(n) && n > 0);
  if (expectedNums.length < 2) return false;

  const expectedSet = new Set(expectedNums);
  const mentionedNums: number[] = [];
  const re = /#(\d{1,2})\b/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(txt)) !== null) {
    mentionedNums.push(Number(m[1]));
  }
  if (mentionedNums.length === 0) return false;

  // 1. Reject any non-Top-4 or scratched horse `#N`
  if (mentionedNums.some((n) => !expectedSet.has(n))) return false;

  // 2. First appearance of every Top 4 horse must be complete AND strictly in 1->2->3->4 order
  const firstSeen: number[] = [];
  for (const n of mentionedNums) {
    if (!firstSeen.includes(n)) firstSeen.push(n);
  }
  if (firstSeen.length !== expectedNums.length) return false;
  for (let i = 0; i < expectedNums.length; i++) {
    if (firstSeen[i] !== expectedNums[i]) return false;
  }

  // 3. Reject "one to beat / top pick / sets the standard" attached to a non-#1 horse
  const top1Num = expectedNums[0];
  const sentences = txt.split(/(?<=[.!?])\s+/);
  for (const sent of sentences) {
    if (TOP_PICK_CUE_RE.test(sent)) {
      const sNums: number[] = [];
      const smRe = /#(\d{1,2})\b/g;
      let sm: RegExpExecArray | null;
      while ((sm = smRe.exec(sent)) !== null) {
        sNums.push(Number(sm[1]));
      }
      if (sNums.length > 0 && !sNums.includes(top1Num)) {
        return false;
      }
    }
  }

  return true;
}

function hashString(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i++) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function ensureSentenceEnding(text: string): string {
  const t = trimDanglingTrailingPrepositions(text);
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

const RACING_ACRONYMS_RE =
  /^(?:G[123]|LR|BM\d+|CL\d+|R\d+|NSW|VIC|QLD|WA|SA|TAS|ACT|NT|NZ|AUS|GB|IRE|USA|JPN|FR|GER|QTIS|VOBIS|BOBS|[2345]YO|F&M|C&G|E&G|M&S|SP|TAB|WFA|SWP|HCP|MDN|TBC|TBA|OK)$/;

const MINOR_CONNECTOR_WORDS = new Set(['OF', 'THE', 'IN', 'ON', 'AT', 'TO', 'FOR', 'AND', 'BY']);

/**
 * Normalizes upstream ALL-CAPS horse names inside form blurbs (e.g. "SIR MYKA" -> "Sir Myka",
 * "SUNSHINEINMYPOCKET" -> "Sunshineinmypocket") while strictly preserving racing/state acronyms
 * (G1, G2, G3, LR, BM70, NSW, VIC, QLD, WA, SA, NZ, AUS, QTIS, 3YO, 2YO, F&M, C&G, etc.).
 */
export function normalizeUpstreamAllCaps(text: string): string {
  if (!text) return '';
  return text.replace(
    /\b([A-Z][A-Z0-9'’&\-]*(?:\s+[A-Z][A-Z0-9'’&\-]*)*)\b/g,
    (run: string) => {
      const words = run.split(/\s+/);
      const hasAllCapsNameWord = words.some(
        (w) => !RACING_ACRONYMS_RE.test(w) && /^[A-Z'’\-]{4,}$/.test(w)
      );
      if (!hasAllCapsNameWord) return run;

      return words
        .map((w, idx) => {
          if (RACING_ACRONYMS_RE.test(w)) return w;
          if (idx > 0 && MINOR_CONNECTOR_WORDS.has(w)) return w.toLowerCase();
          if (/^[A-Z'’\-]{2,}$/.test(w)) {
            const segs = w.split(/([-’'])/);
            return segs
              .map((part, sIdx) => {
                if (!/^[A-Z]+$/.test(part)) return part;
                if (sIdx >= 2 && (segs[sIdx - 1] === "'" || segs[sIdx - 1] === '’')) {
                  const prevWord = segs[sIdx - 2] || '';
                  // Only capitalize after single-letter Irish/French prefixes (O', D', L', M')
                  if (/^[ODLM]$/.test(prevWord)) {
                    return part.charAt(0) + part.slice(1).toLowerCase();
                  }
                  return part.toLowerCase();
                }
                return part.charAt(0) + part.slice(1).toLowerCase();
              })
              .join('');
          }
          return w;
        })
        .join(' ');
    }
  );
}

const ORPHAN_MID_CLAUSE_START_RE =
  /^(?:here\b|there\b|when\b|where\b|while\b|although\b|though\b|because\b|or\s+the\b|and\s+|but\s+|by\s+just\b|to\s+beat\b|who\s+)/i;

/**
 * Cleans editorial `form_comment` or `ai_note` text:
 * - Strips leading horse-name + optional `(N)` tab-number prefix (e.g. "JACKKNIFE (2) ", "BOURNE LEGACY (5)")
 * - Rejects orphaned mid-clause fragments left by upstream comment splits (e.g. "here by just over a length...")
 * - Strips chopped trailing participial clauses (e.g. ", having beaten")
 * - Normalizes upstream ALL-CAPS horse names while preserving racing acronyms
 * - Softens awkward "comes through a sound form reference when beaten" phrasing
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
    const nameRe = new RegExp(`^${escapeRegExp(cleanName)}(?:\\s*\\(\\d+\\))?\\s*[-–—:,;]*\\s*`, 'i');
    s = s.replace(nameRe, '').trim();
  }

  // Fallback: strip any ALL-CAPS horse prefix + "(N)" like "BOURNE LEGACY (5) " or "VEGA VIXEN (4) "
  s = s.replace(/^[A-Z0-9''\-]+(?:\s+[A-Z0-9''\-]+){0,5}\s*\(\d+\)\s*[-–—:,;]*\s*/, '').trim();

  // Strip any stray leading comma/semicolon/dash left after prefix removal
  s = s.replace(/^[\s,;:\-–—]+/, '').trim();

  // Reject orphaned mid-clause fragments (e.g., upstream split on a rival horse mention: "here by just over a length...")
  if (ORPHAN_MID_CLAUSE_START_RE.test(s)) {
    return null;
  }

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

  // Soften clunky upstream phrasing & fix legacy "Easy in early betting" / "mixed recent form but capable of improvement" grammar
  s = s
    .replace(/\bcomes through a sound form reference when beaten\s+([0-9.]+L?)/gi, 'comes off a solid last-start effort, beaten $1')
    .replace(/\bcomes through a sound form reference\b/gi, 'comes off a solid last-start form reference')
    .replace(
      /\b(mixed|patchy)\s+recent\s+(form|profile)\s*,?\s*but\s+capable\s+of\s+improvement\b/gi,
      '$1 recent $2, though is capable of improvement'
    )
    .replace(/^easy in early betting\b/i, 'Eased in early betting');

  // Expand AU track codes (DEAG -> Deagon) BEFORE ALL-CAPS horse-name normalization so 4-letter codes aren't title-cased first
  s = normalizeApostropheCasing(normalizeUpstreamAllCaps(expandTrackCodesInProse(s)));

  // Strip any bare trailing colon, dangling prepositions, and chopped participial tails (", having beaten")
  s = trimDanglingTrailingPrepositions(s.replace(/\s*:\s*$/, '').trim());

  if (s.length < 25) return null;
  return ensureSentenceEnding(capitalizeFirst(s));
}

function plural(n: number, singular: string, pluralWord?: string): string {
  return `${n} ${n === 1 ? singular : pluralWord || `${singular}s`}`;
}

function formatTrackCodeToReadable(code?: string): string {
  return expandTrackCode(code);
}

function buildFormClassSentence(audit: AuditFactor[], seed: number = 0): string | null {
  const ctd = audit.find((f) => f.key === 'class_track_distance');
  if (!ctd || !(ctd.populated ?? ctd.has_data)) return null;
  const m = (ctd.reason || '').match(
    /(\d+)W[-/](\d+)P\s+from\s+(?:last\s+)?(\d+)\s+(?:tracked|recent|career|structured)\s+starts?/i
  );
  if (!m) return null;
  const wins = Number(m[1]);
  const places = Number(m[2]);
  const starts = Number(m[3]);
  if (starts <= 0) return null;
  const scopeBase = /\bcareer\s+starts?/i.test(ctd.reason || '') ? 'career' : 'recent';
  const scopeWord = `${scopeBase} ${starts === 1 ? 'start' : 'starts'}`;
  const winRate = wins / starts;
  const placeRate = (wins + places) / starts;
  const record =
    wins > 0 && places > 0
      ? `${plural(wins, 'win')} and ${plural(places, 'placing')} from ${starts} ${scopeWord}`
      : wins > 0
      ? `${plural(wins, 'win')} from ${starts} ${scopeWord}`
      : `${plural(places, 'placing')} from ${starts} ${scopeWord}`;
  const sIdx = Math.abs(seed);

  // Never claim "at the class, track and distance" when counting general last_twenty_starts,
  // and only use "Strong" or "Consistent" when win/place strike rates genuinely justify it.
  if (starts >= 3 && (winRate >= 0.3 || (winRate >= 0.22 && placeRate >= 0.55))) {
    const pool = [
      `Strong recent strike rate (${record}).`,
      `Boasts a sharp strike rate with ${record}.`,
      `Brings winning form to the table (${record}).`,
      `Carries an impressive record of ${record}.`,
    ];
    return pool[sIdx % pool.length];
  }
  if ((starts >= 4 && placeRate >= 0.5) || (starts === 3 && placeRate >= 0.65)) {
    const pool = [
      `Consistent recent form (${record}).`,
      `Holds a reliable profile with ${record}.`,
      `Rarely far away, posting ${record}.`,
      `Turns in honest runs with ${record}.`,
    ];
    return pool[sIdx % pool.length];
  }
  if (wins >= 2) {
    return `${capitalizeFirst(record)}.`;
  }
  if (wins === 1 && places >= 1) {
    const pool = [
      `Has recorded ${record}.`,
      `Shows ${record} over the recent run of form.`,
      `Brings ${record} into today's assignment.`,
      `Comes in with ${record} and upside on peak figures.`,
      `Has posted ${record} across recent outings.`,
      `Enters with ${record} on the board.`,
      `Carries ${record} and looks ready to improve.`,
      `Lines up with ${record} from recent runs.`,
      `Steps out holding ${record}.`,
      `Arrives with ${record} and scope to lift.`,
    ];
    return pool[sIdx % pool.length];
  }
  if (wins === 1 && places === 0) {
    const pool = [
      `Has one win from ${starts} ${scopeWord}.`,
      `Owns a victory from ${starts} ${scopeWord}.`,
      `Scored once across ${starts} ${scopeWord}.`,
    ];
    return pool[sIdx % pool.length];
  }
  if (wins === 0 && places >= 2) {
    const pool = [
      `Has placed ${places} times across ${starts} ${scopeWord}.`,
      `Brings solid placing form (${record}).`,
    ];
    return pool[sIdx % pool.length];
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
    if (isInside && bar) {
      return ensureSentenceEnding(`Draws inside (barrier ${bar})${condBit}`);
    }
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
    if (trFactor && (trFactor.populated ?? trFactor.has_data) && trFactor.score >= 6.0) {
      const trReason = trFactor.reason || '';
      const wonMatch = trReason.match(/won\s+([a-z\s]+?)\s+(barrier\s+trial|jumpout|trial)/i);
      const placedMatch = trReason.match(/(2nd|3rd)\s+in\s+([a-z\s]+?)\s+(barrier\s+trial|jumpout|trial)/i);
      if (wonMatch) {
        const vName = formatTrackCodeToReadable(wonMatch[1].trim());
        const kind = /jump/i.test(wonMatch[2]) ? 'jumpout' : 'trial';
        trialPhrase = `off a ${vName} ${kind} win`;
      } else if (placedMatch) {
        const vName = formatTrackCodeToReadable(placedMatch[2].trim());
        const kind = /jump/i.test(placedMatch[3]) ? 'jumpout' : 'trial';
        trialPhrase = `with a ${vName} ${kind} placing under the belt`;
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

function buildMarketAndMediaSentences(
  runner: ScoredRunner,
  audit: AuditFactor[],
  seed: number = 0
): string[] {
  const out: string[] = [];

  const fluc = runner.market_fluc;
  const openRaw =
    typeof fluc?.opening_win_raw === 'number' && fluc.opening_win_raw > 1
      ? fluc.opening_win_raw
      : fluc?.opening_win ?? 0;
  const openAdj =
    typeof fluc?.opening_win_adj === 'number' && fluc.opening_win_adj > 1
      ? fluc.opening_win_adj
      : openRaw;
  const liveWin = fluc?.live_win ?? 0;
  const isCapped = Boolean(fluc?.is_price_capped || (openRaw >= 151 && liveWin >= 151));
  const effDed = fluc?.effective_deduction_cents ?? 0;
  const sIdx = Math.abs(seed + (runner.runner_number || 0));

  if (
    fluc &&
    !isCapped &&
    openAdj > 1 &&
    liveWin > 1 &&
    Math.abs(openAdj - liveWin) >= 0.1
  ) {
    const hasDedAdj = effDed > 0 && Math.abs(openRaw - openAdj) >= 0.05;
    const priceDropPct = ((openAdj - liveWin) / openAdj) * 100;
    const realMovePct = typeof fluc.real_move_pct === 'number' ? fluc.real_move_pct : 0;
    const isStrongFirm = priceDropPct >= 15 || realMovePct >= 15;
    const priceRisePct = ((liveWin - openAdj) / openAdj) * 100;
    const isStrongDrift = priceRisePct >= 15 || realMovePct <= -15;

    if (fluc.direction === 'Firmer') {
      if (isStrongFirm) {
        const strongPool = hasDedAdj
          ? [
              `Backed firmly after scratchings (adj. $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}).`,
              `Solid support after deductions, shortening from adj. $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}.`,
              `Well backed post-scratchings (adj. $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}).`,
            ]
          : [
              `Backed firmly in early betting from $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}.`,
              `Solid market support early, shortening from $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}.`,
              `Well supported in early markets from $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}.`,
              `Met with strong early backing ($${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}).`,
            ];
        out.push(strongPool[sIdx % strongPool.length]);
      } else {
        const modestPool = hasDedAdj
          ? [
              `Firmed modestly after scratchings (adj. $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}).`,
              `Trimmed slightly post-deductions (adj. $${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}).`,
            ]
          : [
              `Firmed modestly in early betting from $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}.`,
              `Trimmed slightly in early markets ($${openAdj.toFixed(2)} into $${liveWin.toFixed(2)}).`,
              `Nudged shorter in early betting from $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}.`,
              `Saw gentle early support from $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}.`,
            ];
        out.push(modestPool[sIdx % modestPool.length]);
      }
    } else if (fluc.direction === 'Drifter') {
      if (isStrongDrift) {
        const driftPool = hasDedAdj
          ? [
              `Drifted after scratchings (adj. $${openAdj.toFixed(2)} out to $${liveWin.toFixed(2)}).`,
              `Eased noticeably post-deductions (adj. $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}).`,
            ]
          : [
              `Drifted noticeably in early betting from $${openAdj.toFixed(2)} out to $${liveWin.toFixed(2)}.`,
              `Eased clearly in early markets from $${openAdj.toFixed(2)} out to $${liveWin.toFixed(2)}.`,
              `Softened in early betting ($${openAdj.toFixed(2)} out to $${liveWin.toFixed(2)}).`,
            ];
        out.push(driftPool[sIdx % driftPool.length]);
      } else {
        const mildDriftPool = hasDedAdj
          ? [
              `Eased slightly after scratchings (adj. $${openAdj.toFixed(2)} out to $${liveWin.toFixed(2)}).`,
              `Ticked out marginally post-deductions (adj. $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}).`,
            ]
          : [
              `Eased slightly in early betting from $${openAdj.toFixed(2)} out to $${liveWin.toFixed(2)}.`,
              `Ticked out marginally from $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}.`,
              `Drifted mildly in early markets from $${openAdj.toFixed(2)} to $${liveWin.toFixed(2)}.`,
            ];
        out.push(mildDriftPool[sIdx % mildDriftPool.length]);
      }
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

function isPatchyFormRunner(runner: ScoredRunner, audit: AuditFactor[]): boolean {
  const ctd = audit.find((f) => f.key === 'class_track_distance');
  const m = (ctd?.reason || '').match(
    /(\d+)W[-/](\d+)P\s+from\s+(?:last\s+)?(\d+)\s+(?:tracked|recent|career|structured)\s+starts?/i
  );
  if (m) {
    const starts = Number(m[3]);
    const placeRate = starts > 0 ? (Number(m[1]) + Number(m[2])) / starts : 0;
    if (starts >= 4 && placeRate < 0.5) return true;
  }
  const digits = String(runner.last_twenty_starts || '').replace(/[^0-9]/g, '');
  if (digits.length >= 4) {
    const lastFive = digits.slice(-5).split('');
    const placings = lastFive.filter((d) => d === '1' || d === '2' || d === '3').length;
    if (placings / lastFive.length < 0.4) return true;
  }
  return false;
}

/**
 * Deterministic sex -> pronoun/noun validator mirroring Python `gemini_batch.py:normalize_runner_gender_pronouns`.
 * Fixes gender mismatches (e.g. Gelding called 'Debutante'/'she' or Filly/Mare called 'gelding'/'he'/'his')
 * and awkward editorial phrases ('is near enough' -> 'reads well enough', 'a Mdn' -> 'a maiden').
 */
export function normalizeRunnerGenderPronouns(text: string, sex?: string | null): string {
  let s = (text || '').trim();
  if (!s) return s;

  s = s
    .replace(/\bis\s+near\s+enough\b/gi, 'reads well enough')
    .replace(/\ba\s+Mdn\b/g, 'a maiden')
    .replace(/\bin\s+Mdn\b/g, 'in maiden')
    .replace(/\bwill\s+be\s+hoping\s+the\s+run\s+along\b/gi, 'will be hoping they roll along');

  const sx = String(sex || '').trim().toUpperCase().slice(0, 1);
  if (!sx || !['G', 'C', 'H', 'R', 'F', 'M'].includes(sx)) return s;

  const matchCase = (orig: string, repl: string): string => {
    if (orig === orig.toUpperCase()) return repl.toUpperCase();
    if (orig[0] === orig[0].toUpperCase()) return repl[0].toUpperCase() + repl.slice(1);
    return repl;
  };

  if (['G', 'C', 'H', 'R'].includes(sx)) {
    const maleNoun = sx === 'C' ? 'colt' : sx === 'H' ? 'entire' : 'gelding';
    s = s
      .replace(/\bdebutante\b/gi, (m) => matchCase(m, 'debutant'))
      .replace(/\bherself\b/gi, (m) => matchCase(m, 'himself'))
      .replace(/\bshe\b/gi, (m) => matchCase(m, 'he'))
      .replace(/\bhers\b/gi, (m) => matchCase(m, 'his'))
      .replace(
        /\bher\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions)\b)/gi,
        (m) => matchCase(m, 'his')
      )
      .replace(
        /\b(?:filly|mare)\b(?!\s*(?:&|and)\s*(?:mares?|fillies)\b)/gi,
        (m) => matchCase(m, maleNoun)
      );
  } else {
    const femNoun = sx === 'F' ? 'filly' : 'mare';
    s = s
      .replace(/\bdebutant\b/gi, (m) => matchCase(m, 'debutante'))
      .replace(/\bhimself\b/gi, (m) => matchCase(m, 'herself'))
      .replace(/\bhe\b/gi, (m) => matchCase(m, 'she'))
      .replace(/\bhim\b/gi, (m) => matchCase(m, 'her'))
      .replace(
        /\bhis\b(?!\s+(?:mnt|mount|ride|riding|claim|apprentice|saddle|whip|instructions)\b)/gi,
        (m) => matchCase(m, 'her')
      )
      .replace(/\b(?:gelding|colt|stallion)\b/gi, (m) => matchCase(m, femNoun));
  }
  return s;
}

function sanitizeRunnerBlurbConsistency(
  text: string,
  runner: ScoredRunner,
  audit: AuditFactor[]
): string {
  let out = normalizeRunnerGenderPronouns(text, runner.sex);
  // 1. Guard patchy-form runners against misleading "consistent" wording (preserve case & grammar)
  if (isPatchyFormRunner(runner, audit)) {
    out = out
      .replace(/\bperforming consistently\b/gi, 'building fitness')
      .replace(/\bconsistent recent (?:form|profile)\b/gi, (m) =>
        m[0] === m[0].toUpperCase() ? 'Mixed recent form' : 'mixed recent form'
      )
      .replace(/\bconsistent (?:type|performer|gal|gelding|mare|filly|colt|runner)\b/gi, 'capable performer')
      .replace(/\bvery consistent\b/gi, 'capable on best form');
  }
  // Fix awkward noun-fragment "mixed recent form but capable of improvement" -> grammatical clause
  out = out
    .replace(
      /\b(mixed|patchy)\s+recent\s+(form|profile)\s*,?\s*but\s+capable\s+of\s+improvement\b/gi,
      '$1 recent $2, though is capable of improvement'
    )
    .replace(
      /^(?:mixed|patchy)\s+recent\s+(?:form|profile)\s*,?\s*but\s+/i,
      'Brings mixed recent form, though '
    );
  // 2. Guard genuine debutants against "last-start / seasoned / last time out" phrasing
  const isDeb =
    Boolean(runner.is_debutant) ||
    runner.career_starts === 0 ||
    String(runner.last_twenty_starts || '').replace(/[^0-9]/g, '').length === 0;
  if (isDeb && !runner.career_starts) {
    out = out
      .replace(/\bseasoned campaigner\b/gi, 'first-starter')
      .replace(/\blast[- ]start\b/gi, 'recent trial')
      .replace(/\blast time out\b/gi, 'in recent trials');
  }
  // 3. Guard fluc-vs-blurb contradictions (remove full contradictory sentence cleanly, never leaving "Name is Backed...")
  const flucDir = (runner.market_fluc?.direction || '').toLowerCase();
  if (flucDir === 'drifter') {
    out = out.replace(
      /(?:^|(?<=[.!?]\s+))[^.!?]*\b(?:Backed firmly|Solid market support|Well supported|Well backed|Met with strong early backing|Firmed modestly|Trimmed slightly|Nudged shorter|Saw gentle early support)\b[^.!?]*[.!?]\s*/gi,
      ''
    );
  } else if (flucDir === 'firmer') {
    out = out.replace(
      /(?:^|(?<=[.!?]\s+))[^.!?]*\b(?:Eased (?:slightly |clearly |noticeably )?(?:in early|after|post)|Drifted (?:noticeably |mildly )?(?:in early|after)|Ticked out marginally|Softened in early betting)\b[^.!?]*[.!?]\s*/gi,
      ''
    );
  }
  // 4. Fix 1 starts / 1 runs / 1 rides / 1 wins / 1 days grammar + Unknown/TBA leaks
  out = out
    .replace(/\b1\s+recent\s+starts\b/gi, '1 recent start')
    .replace(/\b1\s+structured\s+starts?\b/gi, '1 recent start')
    .replace(/\bstructured\s+starts\b/gi, 'recent starts')
    .replace(/\b1\s+runs\b/gi, '1 run')
    .replace(/\b1\s+rides\b/gi, '1 ride')
    .replace(/\b1\s+wins\b/gi, '1 win')
    .replace(/\b1\s+days\b/gi, '1 day')
    .replace(/\bfor Unknown\.?/gi, '.')
    .replace(/\bRidden by (?:Unknown|TBA|TBC)\b[^.]*\.?\s*/gi, '')
    .replace(/\s+/g, ' ')
    .replace(/\s+\./g, '.')
    .trim();
  return capitalizeFirst(ensureSubjectOpener(out, runner.name));
}

const BARE_SUBJECT_VERB_RE =
  /^(?:Is|Was|Are|Were|Has|Have|Had|Will|Would|Can|Could|May|Might|Should|Must|Comes|Come|Came|Brings|Bring|Brought|Looks|Look|Looked|Drops|Drop|Dropped|Rises|Rise|Gets|Get|Got|Makes|Make|Made|Steps|Step|Stepped|Returns|Return|Returned|Resumes|Resume|Resumed|Finds|Find|Meets|Meet|Faces|Face|Goes|Go|Stays|Stay|Races|Race|Chases|Chase|Tackles|Tackle|Profiles|Appears|Continues|Needs|Need|Showed|Shows|Finished|Finishes|Won|Wins|Placed|Places|Ran|Runs|Hit|Hits|Settled|Settles|Trialled|Trials|Backs|Backed|Maps|Looms|Holds|Shaped|Shapes|Improved|Improves|Boasts|Takes|Enjoys|Draws|Sits|Loves|Relishes|Presents|Rates|Sets|Strips|Appeals|Ridden|Prepared|Eased|Firmed|Trimmed|Nudged|Drifted|Ticked|Softened|Saw|Scored|Owns|Turns|Met)\b/;

function ensureSubjectOpener(text: string, runnerName?: string): string {
  const t = text.trim();
  const nm = normalizeApostropheCasing(runnerName);
  if (!t || !nm) return capitalizeFirst(t);
  if (/^(?:Mixed|Patchy)\s+recent\s+(?:form|profile)\b/i.test(t)) {
    return `${nm} brings ${t.charAt(0).toLowerCase()}${t.slice(1)}`;
  }
  if (/^Well\s+(?:supported|backed)\b/.test(t)) {
    return `${nm} is ${t.charAt(0).toLowerCase()}${t.slice(1)}`;
  }
  if (!BARE_SUBJECT_VERB_RE.test(t)) return capitalizeFirst(t);
  if (/^(?:Ridden|Prepared|Backed|Eased|Met)\b/.test(t)) {
    return `${nm} is ${t.charAt(0).toLowerCase()}${t.slice(1)}`;
  }
  return `${nm} ${t.charAt(0).toLowerCase()}${t.slice(1)}`;
}

/**
 * Builds a smooth, Sportsbet-style 2–4 sentence racing blurb (~220–420 chars) strictly from
 * existing stored runner & race fields — zero debug scores `(X.X/10)`, zero Bayes SR formulas,
 * zero raw Ladbrokes boilerplate, and zero `0.0L` bogus margins.
 */
export function buildRunnerSelectionBlurb(
  runner: ScoredRunner,
  opts: { trackCondition?: string; excludeAiNote?: boolean } = {}
): string {
  const audit: AuditFactor[] =
    runner.locked_audit_23pt && runner.locked_audit_23pt.length > 0
      ? runner.locked_audit_23pt
      : runner.audit_23pt || [];

  const cleanForm = cleanEditorialBlurb(runner.form_comment, runner.name);
  const cleanAi = opts.excludeAiNote ? null : cleanEditorialBlurb(runner.ai_note, runner.name);

  // Pick the richer cleaned editorial base if available
  const baseEditorial =
    cleanForm && (!cleanAi || cleanForm.length >= cleanAi.length)
      ? cleanForm
      : cleanAi || cleanForm;

  const blurbSeed = hashString(`${runner.runner_number}|${runner.name}`);
  const formSentence = buildFormClassSentence(audit, blurbSeed);
  const paceSentence = buildPaceDrawSentence(runner, audit, opts.trackCondition);
  const fitnessSentence = buildFitnessTrialSentence(runner, audit);
  const connectionsSentence = buildConnectionsSentence(runner, audit);
  const marketMediaSentences = buildMarketAndMediaSentences(runner, audit, blurbSeed);

  // If we have a clean editorial base: restore runner subject when stripping the header left a bare predicate/verb
  // and enrich short blurbs (< 180 chars)
  if (baseEditorial) {
    const restoredEditorial = ensureSubjectOpener(baseEditorial, runner.name);

    if (restoredEditorial.length >= 180) {
      return sanitizeRunnerBlurbConsistency(restoredEditorial, runner, audit);
    }

    const baseLower = restoredEditorial.toLowerCase();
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

      const combinedLen = restoredEditorial.length + 1 + [...extras, c].join(' ').length;
      if (combinedLen <= 420) {
        extras.push(c);
      }
    }

    const joined = extras.length > 0 ? `${restoredEditorial} ${extras.join(' ')}` : restoredEditorial;
    return sanitizeRunnerBlurbConsistency(joined, runner, audit);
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
    sentences[0] = ensureSubjectOpener(sentences[0], runner.name);
    return sanitizeRunnerBlurbConsistency(sentences.join(' '), runner, audit);
  }

  const speedLabel = runner.speedmap_label ? `${runner.speedmap_label.toLowerCase()} profile` : 'balanced profile';
  const fallback = ensureSubjectOpener(
    `Rates ${getDisplayCompositeScore(runner)}/100 on a ${speedLabel} from barrier ${runner.barrier}.`,
    runner.name
  );
  return sanitizeRunnerBlurbConsistency(fallback, runner, audit);
}

/**
 * Single source of truth for per-runner commentary across BOTH `FullFormCard` (`RUNNER COMMENTS`)
 * and `RunnerAuditDrawer` so both views always display the exact same verified prose.
 */
export function resolveRunnerComment(
  runner: ScoredRunner,
  opts: { trackCondition?: string } = {}
): string {
  return buildRunnerSelectionBlurb(runner, { trackCondition: opts.trackCondition });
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

/**
 * Splits prose into complete sentences (never splitting on decimals like "$4.80", "58.5kg", "1.2L"
 * and never slicing mid-clause like "...and the class.").
 */
function splitCompleteSentences(text: string): string[] {
  const cleaned = text.replace(/\s+/g, ' ').trim();
  if (!cleaned) return [];
  const raw = cleaned.split(/(?<=[.!?])(?:\s+|$)(?!\d)/).filter(Boolean);
  return raw
    .map((s) => s.trim())
    .filter((s) => s.length >= 16);
}

/**
 * Extracts a clean, complete sentence without ever truncating mid-clause.
 * If a sentence exceeds `maxChars`, tries an independent clause boundary (`;` or ` — `) only if complete;
 * otherwise returns empty string so the caller picks the next complete candidate angle.
 */
function extractCleanCompleteClause(text: string, maxChars: number = 195): string {
  const cleaned = text.replace(/\s+/g, ' ').trim();
  if (!cleaned) return '';
  const sentences = splitCompleteSentences(cleaned);
  const first = sentences[0] || cleaned;
  const normalized = first
    .replace(/\s+on\s+a\s+[A-Za-z]+\s*\d*\s+track\b/gi, '')
    .replace(/\s*\((\d+\s+win[^()]*)\)/gi, ' with $1')
    .replace(/\s*\((barrier\s+\d+)\)/gi, ', $1')
    .replace(/\(([^()]+)\)/g, ', $1')
    .replace(/\s+,/g, ',')
    .replace(/\s+/g, ' ')
    .trim();
  if (normalized.length <= maxChars) {
    return trimDanglingTrailingPrepositions(normalized).replace(/[.!?]+$/, '');
  }
  // Never slice mid-clause: only split on an explicit semicolon or em-dash boundary if clean & complete
  const clauseBreak = normalized.split(/\s*[;—]\s*/)[0]?.trim() || '';
  if (clauseBreak.length >= 28 && clauseBreak.length <= maxChars) {
    return trimDanglingTrailingPrepositions(clauseBreak).replace(/[.!?]+$/, '');
  }
  return '';
}

const DEDUP_STOPWORDS = new Set([
  'the', 'a', 'an', 'and', 'or', 'of', 'to', 'in', 'at', 'on', 'for', 'with', 'from', 'by', 'as',
  'is', 'are', 'was', 'has', 'had', 'who', 'that', 'this', 'his', 'her', 'its', 'off', 'up', 'out',
]);

function normalizeAngleTokens(text: string): { stem: string; tokens: Set<string>; bigrams: Set<string> } {
  const words = text
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter(Boolean);
  const stem = words.slice(0, 4).join(' ');
  const content = words.filter((w) => w.length >= 3 && !DEDUP_STOPWORDS.has(w) && !/^\d+$/.test(w));
  const tokens = new Set(content);
  const bigrams = new Set<string>();
  for (let i = 0; i < content.length - 1; i++) {
    bigrams.add(`${content[i]}_${content[i + 1]}`);
  }
  return { stem, tokens, bigrams };
}

function jaccardOverlap(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 || b.size === 0) return 0;
  let inter = 0;
  for (const x of a) {
    if (b.has(x)) inter += 1;
  }
  const union = a.size + b.size - inter;
  return union > 0 ? inter / union : 0;
}

function isEchoOfUsedAngles(
  candidateText: string,
  usedStems: Set<string>,
  usedTokenSets: Array<{ tokens: Set<string>; bigrams: Set<string> }>
): boolean {
  const norm = normalizeAngleTokens(candidateText);
  if (norm.stem && usedStems.has(norm.stem)) return true;
  // Also catch matching 3-word openings (e.g. "strong record at ...")
  const first3 = norm.stem.split(' ').slice(0, 3).join(' ');
  if (first3 && usedStems.has(first3)) return true;
  for (const prev of usedTokenSets) {
    if (jaccardOverlap(norm.tokens, prev.tokens) >= 0.55) return true;
    if (norm.bigrams.size >= 2 && jaccardOverlap(norm.bigrams, prev.bigrams) >= 0.5) return true;
  }
  return false;
}

interface AngleCandidate {
  key: string;
  text: string;
}

function buildStewardsAngle(audit: AuditFactor[], seed: number = 0): string | null {
  const st = audit.find((f) => f.key === 'stewards_comments');
  if (!st || !(st.populated ?? st.has_data) || st.score < 6.0) return null;
  const r = (st.reason || '').replace(/^Stewards\s+(?:forgive\/excuse|note):\s*/i, '').trim();
  if (r.length < 18 || /no data|clean stewards/i.test(r)) return null;
  const body = r.replace(/\.+$/, '');
  const stems = [
    `Met trouble last outing (${body})`,
    `Worth forgiving last start (${body})`,
    `Had excuses last time out (${body})`,
  ];
  return stems[Math.abs(seed) % stems.length];
}

function buildFactAnglesFromRunner(runner: ScoredRunner, trackCondition?: string): AngleCandidate[] {
  const facts: AngleCandidate[] = [];
  const hist = Array.isArray(runner.recent_history)
    ? runner.recent_history.filter((h) => h && h.type === 'race')
    : [];
  const last = hist[0];
  const lastWasHeavyDefeat = Boolean(
    last &&
      ((typeof last.finish_pos === 'number' &&
        last.finish_pos > 1 &&
        typeof last.margin_l === 'number' &&
        last.margin_l >= 6.0) ||
        (typeof last.finish_pos === 'number' &&
          typeof last.field_size === 'number' &&
          last.field_size >= 4 &&
          last.finish_pos > 3 &&
          last.finish_pos > last.field_size / 2))
  );

  // 1. Concrete last-start win or close finish (never praise a horse beaten out of sight!)
  if (last && typeof last.finish_pos === 'number' && !lastWasHeavyDefeat) {
    const venue = expandTrackCode(last.track) || last.track;
    const distBit = last.distance_m ? ` over ${last.distance_m}m` : '';
    const clsBit = last.class_code || last.class_label ? ` in ${last.class_code || last.class_label} grade` : '';
    if (last.finish_pos === 1) {
      const mBit =
        typeof last.margin_l === 'number' && last.margin_l > 0
          ? ` by ${last.margin_l.toFixed(1)}L`
          : '';
      facts.push({
        key: 'fact_last_start_win',
        text: `Arrives off a ${venue} victory${distBit}${mBit}${clsBit}`,
      });
    } else if (
      last.finish_pos <= 4 &&
      (typeof last.margin_l !== 'number' || last.margin_l <= 2.8)
    ) {
      const ord =
        last.finish_pos === 2 ? '2nd' : last.finish_pos === 3 ? '3rd' : '4th';
      const mBit =
        typeof last.margin_l === 'number' && last.margin_l > 0
          ? ` within ${last.margin_l.toFixed(1)}L`
          : '';
      facts.push({
        key: 'fact_last_start_close',
        text: `Finished a close ${ord} at ${venue}${distBit}${mBit} last time out`,
      });
    }
  }

  // 2. Proven wet / track / distance record from form_stats
  const fs = runner.form_stats;
  const parseSplit = (raw?: string) => {
    const m = (raw || '').trim().match(/^(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)$/);
    if (!m) return null;
    const s = Number(m[1]);
    const w = Number(m[2]);
    const sec = Number(m[3]);
    const thd = Number(m[4]);
    const p = w + sec + thd;
    return { s, w, sec, thd, p };
  };
  const formatSplitDetail = (w: number, sec: number, thd: number): string => {
    if (sec > 0 && thd > 0) return `${plural(w, 'win')} and ${plural(sec + thd, 'placing')}`;
    if (sec > 0) return `${plural(w, 'win')} and ${plural(sec, 'second')}`;
    if (thd > 0) return `${plural(w, 'win')} and ${plural(thd, 'third')}`;
    return plural(w, 'win');
  };
  const condLow = (trackCondition || '').toLowerCase();
  if (fs) {
    const td = parseSplit(fs.track_distance);
    if (td && td.s >= 2 && (td.w >= 1 || td.p / td.s >= 0.6)) {
      facts.push({
        key: 'fact_trk_dist',
        text: `Boasts ${formatSplitDetail(td.w, td.sec, td.thd)} from ${td.s} starts at the track and trip`,
      });
    }
    const wetSplit = condLow.includes('heavy')
      ? parseSplit(fs.heavy)
      : condLow.includes('soft')
      ? parseSplit(fs.soft)
      : null;
    if (wetSplit && wetSplit.s >= 2 && (wetSplit.w >= 1 || wetSplit.p / wetSplit.s >= 0.5)) {
      const groundWord = condLow.includes('heavy') ? 'Heavy' : 'Soft';
      facts.push({
        key: 'fact_wet_split',
        text: `Handles ${groundWord} ground with ${formatSplitDetail(wetSplit.w, wetSplit.sec, wetSplit.thd)} from ${wetSplit.s} starts`,
      });
    }
    const distSplit = parseSplit(fs.distance);
    if (distSplit && distSplit.s >= 2 && distSplit.w >= 1) {
      const distDetail = formatSplitDetail(distSplit.w, distSplit.sec, distSplit.thd);
      const isStrongTrip = distSplit.w >= 2 || distSplit.w / distSplit.s >= 0.35;
      facts.push({
        key: 'fact_dist_split',
        text: isStrongTrip
          ? `Proven at the trip with ${distDetail} from ${distSplit.s} attempts`
          : `Has ${distDetail} from ${distSplit.s} at the trip`,
      });
    }
  }

  // 3. Meaningful apprentice claim relief (>= 1.5kg)
  if (typeof runner.apprentice_claim_kg === 'number' && runner.apprentice_claim_kg >= 1.5 && runner.weight_carried > 0) {
    facts.push({
      key: 'fact_claim_relief',
      text: `Drops to ${runner.weight_carried.toFixed(1)}kg courtesy of a ${runner.apprentice_claim_kg}kg claim`,
    });
  }

  return facts;
}

function buildRunnerCandidateAngles(
  runner: ScoredRunner,
  trackCondition?: string,
  opts: { avoidDangerTautology?: boolean; slotIndex?: number; raceSeed?: number } = {}
): AngleCandidate[] {
  const audit: AuditFactor[] =
    runner.locked_audit_23pt && runner.locked_audit_23pt.length > 0
      ? runner.locked_audit_23pt
      : runner.audit_23pt || [];

  const candidates: AngleCandidate[] = [];
  const push = (key: string, raw: string | null | undefined) => {
    if (!raw) return;
    const clean = extractCleanCompleteClause(raw, 195);
    if (!clean || clean.length < 18) return;
    if (opts.avoidDangerTautology && isGenericDangerFiller(clean)) return;
    candidates.push({ key, text: clean });
  };

  // 0. Concrete stored-field fact clauses (last-start win/close margin, splits, claim relief)
  buildFactAnglesFromRunner(runner, trackCondition).forEach((fc) => push(fc.key, fc.text));

  // 1. Cleaned editorial sentences (each complete sentence as its own candidate)
  const cleanForm = cleanEditorialBlurb(runner.form_comment, runner.name);
  const cleanAi = cleanEditorialBlurb(runner.ai_note, runner.name);
  const baseEd = cleanForm && (!cleanAi || cleanForm.length >= cleanAi.length) ? cleanForm : cleanAi || cleanForm;
  if (baseEd) {
    const sents = splitCompleteSentences(baseEd);
    sents.slice(0, 2).forEach((s, idx) => push(`editorial_${idx}`, s));
  }

  // 2. Distinct factor-based angles (ordered by runner's strongest populated angles)
  const angleSeed = (opts.raceSeed || 0) + (opts.slotIndex || 0) * 7;
  const marketMedia = buildMarketAndMediaSentences(runner, audit, angleSeed);
  marketMedia.forEach((m, idx) => push(idx === 0 ? 'market_fluc' : `media_${idx}`, m));

  const formClass = buildFormClassSentence(audit, angleSeed);
  if (formClass) push('class_track_distance', formClass);

  const pace = buildPaceDrawSentence(runner, audit, trackCondition);
  if (pace) push('speedmap_pace', pace);

  const fitness = buildFitnessTrialSentence(runner, audit);
  if (fitness) push('fitness_trial', fitness);

  const connections = buildConnectionsSentence(runner, audit);
  if (connections) push('connections', connections);

  const stewards = buildStewardsAngle(audit, (opts.raceSeed || 0) + (opts.slotIndex || 0));
  if (stewards) push('stewards_comments', stewards);

  // 3. Structurally distinct deterministic fallback pool (guarantees 4 unique angles even in synthetic worst-case races)
  const barTxt = runner.barrier > 0 ? `barrier ${runner.barrier}` : 'a fair draw';
  const wtTxt = runner.weight_carried > 0 ? `${runner.weight_carried.toFixed(1)}kg` : 'a manageable weight';
  const jockTxt = runner.jockey || 'a capable rider';
  const trTxt = runner.trainer || 'an in-form yard';
  const smTxt = runner.speedmap_label ? runner.speedmap_label.toLowerCase() : 'tactical';
  const formDigits = (runner.last_twenty_starts || '').replace(/[^0-9]/g, '');
  const winsCount = (runner.last_twenty_starts || '').split('').filter((c) => c === '1').length;

  const fallbackPool: AngleCandidate[] = [
    { key: 'fallback_map_draw', text: `Maps to settle ${smTxt} from ${barTxt} with ${jockTxt} steering` },
    { key: 'fallback_weight_claim', text: `Gets in cleanly at ${wtTxt} and represents ${trTxt} from ${barTxt}` },
    { key: 'fallback_connections_jock', text: `Teams up with ${jockTxt} for the ${trTxt} stable off ${barTxt}` },
    {
      key: 'fallback_form_profile',
      text:
        formDigits.length > 0 && winsCount > 0
          ? `Brings ${plural(winsCount, 'win')} across ${formDigits.length} recent runs and carries ${wtTxt}`
          : formDigits.length > 0
          ? `Lines up with ${formDigits.length} recent runs under the belt carrying ${wtTxt}`
          : `Steps out fresh for ${trTxt} carrying ${wtTxt} from ${barTxt}`,
    },
    { key: 'fallback_market_shape', text: `Holds a live chance at ${runner.live_win > 1 ? `$${runner.live_win.toFixed(2)}` : 'value odds'} with ${jockTxt} aboard` },
  ];

  // Rotate fallback order by slot index + raceSeed so adjacent races & #1..#4 never echo
  const shift = ((opts.slotIndex || 0) + (opts.raceSeed || 0)) % fallbackPool.length;
  for (let i = 0; i < fallbackPool.length; i++) {
    candidates.push(fallbackPool[(i + shift) % fallbackPool.length]);
  }

  return candidates;
}

/**
 * Race-wide deduplication pass across all 4 selections (#1-#4) in every race:
 * tracks used factor keys, normalized opening stems (first 3-4 words), and word/bigram overlap (>= 0.55),
 * switching any colliding horse to its next-best distinct scoring angle or rotated template.
 */
function selectDistinctTopFourAngles(
  topFour: ScoredRunner[],
  trackCondition?: string,
  raceSeed: number = 0
): string[] {
  const usedKeys = new Set<string>();
  const usedStems = new Set<string>();
  const usedTokenSets: Array<{ tokens: Set<string>; bigrams: Set<string> }> = [];
  const chosen: string[] = [];

  topFour.forEach((runner, idx) => {
    const candidates = buildRunnerCandidateAngles(runner, trackCondition, {
      avoidDangerTautology: idx > 0,
      slotIndex: idx,
      raceSeed,
    });

    // Pass 1: strictly unused factor/fallback key (editorial is horse-specific, guarded by stem/token echo) AND zero echo
    const isKeyAvailable = (k: string) => k.startsWith('editorial_') || !usedKeys.has(k);
    let picked = candidates.find(
      (c) => isKeyAvailable(c.key) && !isEchoOfUsedAngles(c.text, usedStems, usedTokenSets)
    );
    // Pass 2: allow reused factor key only if text has zero stem/token echo
    if (!picked) {
      picked = candidates.find((c) => !isEchoOfUsedAngles(c.text, usedStems, usedTokenSets));
    }
    // Ultimate safety fallback (guaranteed unique per runner number/barrier/jockey)
    const finalText =
      picked?.text ||
      `Carries ${runner.weight_carried.toFixed(1)}kg from barrier ${runner.barrier} with ${runner.jockey || 'rider TBC'} aboard`;

    if (picked && !picked.key.startsWith('editorial_')) usedKeys.add(picked.key);
    const norm = normalizeAngleTokens(finalText);
    if (norm.stem) usedStems.add(norm.stem);
    const first3 = norm.stem.split(' ').slice(0, 3).join(' ');
    if (first3) usedStems.add(first3);
    usedTokenSets.push({ tokens: norm.tokens, bigrams: norm.bigrams });
    chosen.push(finalText);
  });

  return chosen;
}

function summarizeExpectedPace(runners: ScoredRunner[], race?: Pick<RaceDoc, 'race_id' | 'meeting_slug' | 'race_number' | 'distance'>): string {
  const active = runners.filter((r) => !r.is_scratched);
  const pureLeaders = active.filter((r) => (r.speedmap_label || '').toLowerCase() === 'leader');
  const onPace = active.filter((r) => {
    const sm = (r.speedmap_label || '').toLowerCase();
    return sm === 'leader' || sm === 'on-pace' || sm === 'pace';
  });
  const dist = race?.distance || 0;
  const distLbl = dist > 0 ? `${dist}m` : 'trip';
  const meetingHash = hashString(race?.meeting_slug || race?.race_id || 'meeting');
  const raceIdx = Number(race?.race_number) || 1;

  if (onPace.length >= 4 || pureLeaders.length >= 3) {
    const pool = [
      `Expect genuine early pressure over the ${distLbl} with ${onPace.length} forward runners jostling for spots.`,
      `A brisk early tempo looks likely with plenty of on-pace speed engaged across this ${active.length}-horse field.`,
      `With ${onPace.length} runners pushing forward early, race shape should give stalkers and swoopers a fair shot.`,
      `Strong early speed is mapped up front, which should ensure every runner gets its chance.`,
      `A lively tempo over the ${distLbl} should reward horses able to settle off the speed and finish strongly.`,
    ];
    return pool[(meetingHash + raceIdx * 2) % pool.length];
  }
  if (onPace.length >= 2) {
    const pool = [
      `Genuine speed looks likely with ${onPace.length} forward types keeping the ${distLbl} honest.`,
      `Early tempo should be fair with ${pureLeaders.length >= 2 ? 'a pair of leaders' : 'a handful of handy runners'} setting the pace.`,
      `Pace looks evenly spread up front, favouring runners able to hold a prominent spot without working overtime.`,
      `A true tempo is on the cards over the ${distLbl} with ${onPace.length} natural on-pace runners engaged.`,
      `Expect a clean, genuine gallop early with enough speed to string the field out.`,
      `With ${onPace.length} horses wanting to roll forward, finding cover early could prove decisive.`,
      `Honest speed up front should turn this ${distLbl} into a fair test of stamina and turn of foot.`,
    ];
    return pool[(meetingHash + raceIdx * 3) % pool.length];
  }
  if (onPace.length === 1) {
    const pool = [
      `A controlled tempo looks on the cards with only one clear on-speed runner mapped up front.`,
      `Early pace looks moderate over the ${distLbl}, giving the lone pace runner every chance to dictate.`,
      `With just one natural leader engaged, tactical positioning through the middle stages will be vital.`,
      `Expect a tactical gallop early with minimal pressure on the sole mapped leader.`,
      `Moderate early speed places a premium on holding a forward spot from the jump.`,
    ];
    return pool[(meetingHash + raceIdx * 2) % pool.length];
  }
  const pool = [
    `The speed map looks wide open with no standout leader, putting early tactical decisions in focus.`,
    `An even speed profile over the ${distLbl} leaves the front-running role up for grabs.`,
    `Without a clear-cut leader mapped, riders who take the initiative early could hold a key edge.`,
    `Early tempo is a query with no confirmed front-runner, so barrier manners could prove decisive.`,
    `Tactics out of the gates will shape this ${distLbl} with no obvious pacemaker engaged.`,
  ];
  return pool[(meetingHash + raceIdx * 2) % pool.length];
}

const DANGER_TAUTOLOGY_RE =
  /^(?:looks|rates|shapes\s+as|is|looms\s+as|stands\s+out\s+as)?\s*(?:the\s+)?(?:immediate|main|primary|biggest|clear|chief|next)\s+(?:danger|threat|challenger)\b[^.]*\.?$/i;

function isGenericDangerFiller(text: string): boolean {
  const s = text.replace(/\s+/g, ' ').trim();
  if (!s) return true;
  if (DANGER_TAUTOLOGY_RE.test(s)) return true;
  if (/^(?:looks|is|rates)\s+the\s+(?:immediate|main|biggest)\s+danger/i.test(s) && s.length < 75) {
    return true;
  }
  return false;
}

const VERB_LEAD_RE =
  /^(?:(?:is|has|was|does|did|wo|ca|could|should|would)n['’]t|(?:was|has|had|is|are|can|will|should|could|may|might|looks|comes|goes|gets|earns|gives|takes|makes|holds|keeps|shows|brings|continues|remains|loves|likes|handles|enjoys|appreciates|suits|boasts|carries|returns|steps|strips|faces|meets|drops|rises|peaks|improves|rates|rolls|maps|kicks|resumes|arrives|draws|sits|settles|races|runs|ran|won|placed|finished|flashed|surged|fought|worked|trialled|eased|firmed|trimmed|nudged|drifted|ticked|softened|saw|scored|owns|turns|rarely))\b/i;

const SELF_CONTAINED_TOP_PICK_PREDICATE_RE =
  /^(?:gets\s+(?:the\s+nod|top\s+billing)|earns\s+(?:the\s+nod|top\s+billing)|takes\s+top\s+billing|looks\s+(?:the\s+)?one\s+to\s+beat|is\s+(?:the\s+)?one\s+to\s+beat|rates\s+(?:the\s+)?one\s+to\s+beat|stands\s+out|sets\s+the\s+standard|hard\s+to\s+beat)\b/i;

function stripLeadingConnectorPunct(text: string): string {
  return text.replace(/^[\s,;:\-–—]+/, '').trim();
}

function subjectPronounForRunner(runner: ScoredRunner): string {
  const sx = String(runner.sex || '').trim().toUpperCase().slice(0, 1);
  if (sx === 'F' || sx === 'M') return 'She';
  if (sx === 'G' || sx === 'C' || sx === 'H' || sx === 'R') return 'He';
  return normalizeApostropheCasing(runner.name);
}

function formatStandaloneFollowup(runner: ScoredRunner, cleanAngle: string): string {
  const trimmed = stripLeadingConnectorPunct(cleanAngle);
  if (!trimmed) return '';
  const subj = subjectPronounForRunner(runner);
  const lowerFirst = `${trimmed.charAt(0).toLowerCase()}${trimmed.slice(1)}`;

  // Noun/adjective fragments -> natural complete sentence with proper subject
  if (/^(?:a|an|the)\s+/i.test(trimmed)) {
    return ensureSentenceEnding(`${subj} is ${lowerFirst}`);
  }
  if (/^(?:well\s+(?:supported|backed)|backed\s+firmly)\b/i.test(trimmed)) {
    return ensureSentenceEnding(`${subj} has been ${lowerFirst}`);
  }
  if (/^solid\s+market\s+support\b/i.test(trimmed)) {
    return ensureSentenceEnding(`${subj} has drawn ${lowerFirst}`);
  }
  if (/^met\s+with\b/i.test(trimmed)) {
    return ensureSentenceEnding(`${subj} has ${lowerFirst}`);
  }
  if (/^(?:mixed|patchy|capable|solid|strong|proven|limited|useful|consistent|promising|honest|tidy|sharp|bright|fresh|peak|lightweight|well-weighted|lightly|raced|placed)\b/i.test(trimmed)) {
    if (/^(?:mixed|patchy|limited|solid|strong|useful|consistent|honest)\s+(?:recent\s+)?(?:form|record|profile)/i.test(trimmed)) {
      return ensureSentenceEnding(`${subj} brings ${lowerFirst}`);
    }
    if (/^(?:peak|fresh)\s+/i.test(trimmed)) {
      return ensureSentenceEnding(`${subj} arrives with ${lowerFirst}`);
    }
    return ensureSentenceEnding(`${subj} looks ${lowerFirst}`);
  }
  if (/^(?:ridden|prepared|trained|backed)\b/i.test(trimmed)) {
    return ensureSentenceEnding(`${subj} is ${lowerFirst}`);
  }
  if (/^(?:1|2|3|4|5|6|7|8|9|\d+|one|two|three)\s+(?:win|wins|placing|placings|start|starts)/i.test(trimmed)) {
    return ensureSentenceEnding(`${subj} brings ${lowerFirst}`);
  }
  if (VERB_LEAD_RE.test(trimmed) || BARE_SUBJECT_VERB_RE.test(trimmed)) {
    return ensureSentenceEnding(`${subj} ${lowerFirst}`);
  }
  return ensureSentenceEnding(capitalizeFirst(trimmed));
}

function formatRunnerClause(
  leadPhrase: string,
  runner: ScoredRunner,
  angle: string
): string {
  const displayName = normalizeApostropheCasing(runner.name);
  // Never attach "one to beat / top pick / sets the standard" to #2/#3/#4!
  const cleanAngle = normalizeRunnerGenderPronouns(
    stripLeadingConnectorPunct(angle)
      .replace(/^easy in early betting\b/i, 'Eased in early betting')
      .replace(/\b(?:looks|is|rates|appears)\s+(?:clearly\s+)?(?:the\s+)?(?:one|horse)\s+to\s+beat\b/gi, 'brings strong credentials')
      .replace(/\b(?:the\s+)?(?:one|horse)\s+to\s+beat\b/gi, 'a leading contender')
      .replace(/\b(?:is\s+)?(?:the\s+)?(?:clear\s+)?top\s+pick\b/gi, 'a key chance')
      .replace(/\bsets\s+the\s+standard\b/gi, 'holds solid form')
      .replace(/\bclear\s+standout\b/gi, 'capable contender'),
    runner.sex
  );
  const lower = cleanAngle ? `${cleanAngle.charAt(0).toLowerCase()}${cleanAngle.slice(1)}` : '';
  if (!lower) return `${leadPhrase} #${runner.runner_number} ${displayName}.`;
  // Strip redundant "is the obvious/main danger after..." filler cleanly regardless of leadPhrase wording
  const redundantDanger = cleanAngle.match(
    /^(?:is|looks|rates)\s+(?:the\s+)?(?:obvious|main|primary|clear|immediate|biggest|chief)\s+(?:danger|threat|challenger)\s*(?:,?\s*(?:after|with|following|off|given|on)\b.+)$/i
  );
  if (redundantDanger) {
    const tail = cleanAngle.replace(
      /^(?:is|looks|rates)\s+(?:the\s+)?(?:obvious|main|primary|clear|immediate|biggest|chief)\s+(?:danger|threat|challenger)\s*,?\s*/i,
      ''
    );
    return `${leadPhrase} #${runner.runner_number} ${displayName} ${tail}.`;
  }
  if (/^(?:well\s+(?:supported|backed)|backed\s+firmly)\b/i.test(cleanAngle)) {
    return `${leadPhrase} #${runner.runner_number} ${displayName}, who has been ${lower}.`;
  }
  if (/^solid\s+market\s+support\b/i.test(cleanAngle)) {
    return `${leadPhrase} #${runner.runner_number} ${displayName}, who has drawn ${lower}.`;
  }
  if (/^met\s+with\b/i.test(cleanAngle)) {
    return `${leadPhrase} #${runner.runner_number} ${displayName}, who has ${lower}.`;
  }
  if (VERB_LEAD_RE.test(cleanAngle)) {
    return `${leadPhrase} #${runner.runner_number} ${displayName}, who ${lower}.`;
  }
  // Clean standalone follow-up sentence (ZERO repetitive em-dash fragment stitching!)
  const followup = formatStandaloneFollowup(runner, cleanAngle);
  return `${leadPhrase} #${runner.runner_number} ${displayName}. ${followup}`;
}

const TOP_PICK_VERBS = [
  'heads the selections',
  'leads the way',
  'rates on top',
  'shapes up best',
  'holds the edge',
  'anchors the top four',
  'stands out on recent figures',
  'looks best placed',
] as const;

const SLOT_2_LEADS = [
  'Chasing closely is',
  'Pushing hard for the win is',
  'Right behind in the form is',
  'Expect a bold showing from',
  'Not far away is',
  'Well in contention is',
  'A serious threat is',
  'Pressing closely is',
] as const;

const SLOT_3_LEADS = [
  'Give genuine claims to',
  'Worth watching closely is',
  'Respect the chances of',
  'Another with real upside is',
  'Do not overlook',
  'Right in calculations is',
  'Also well in contention is',
  'Strong place claims rest with',
  'Keep a close eye on',
  'Holding live claims is',
  'Next into calculations comes',
  'Ready to run a bold race is',
] as const;

const SLOT_4_LEADS = [
  'Completing the quartet is',
  'For wider exotics, consider',
  'Filling the final spot is',
  'An intriguing outsider is',
  'Adding depth to the quartet is',
  'At longer odds, watch',
  'A live outsider at odds is',
  'Worth a look for multiples is',
  'Tucking into the quartet is',
  'Capable of hitting the frame is',
  'A sneaky roughie hope is',
  'Also worth keeping in exotics is',
] as const;

function formatTopPickSentence(
  runner: ScoredRunner,
  angle: string,
  raceSeed: number = 0,
  options?: { isV20ValueLead?: boolean }
): string {
  const displayName = normalizeApostropheCasing(runner.name);
  let cleanAngle = normalizeRunnerGenderPronouns(
    stripLeadingConnectorPunct(angle).replace(/^easy in early betting\b/i, 'Eased in early betting'),
    runner.sex
  );
  if (options?.isV20ValueLead && /\b(?:roughie|outsider|sneaky|longer odds)\b/i.test(cleanAngle)) {
    cleanAngle = '';
  }
  const leadVerb = TOP_PICK_VERBS[Math.abs(raceSeed) % TOP_PICK_VERBS.length];
  if (!cleanAngle) {
    return options?.isV20ValueLead
      ? `#${runner.runner_number} ${displayName} ${leadVerb} as the value Top Pick.`
      : `#${runner.runner_number} ${displayName} ${leadVerb}.`;
  }

  const lower = `${cleanAngle.charAt(0).toLowerCase()}${cleanAngle.slice(1)}`;

  // Avoid double predicates when angle already opens with a strong top-pick predicate
  if (SELF_CONTAINED_TOP_PICK_PREDICATE_RE.test(cleanAngle)) {
    if (/^hard\s+to\s+beat\b/i.test(cleanAngle)) {
      return `#${runner.runner_number} ${displayName} looks ${lower}.`;
    }
    return `#${runner.runner_number} ${displayName} ${lower}.`;
  }

  const isArticleMatch = cleanAngle.match(/^is\s+(a|an|the)\s+(.+)$/i);
  if (isArticleMatch) {
    return `#${runner.runner_number} ${displayName} ${leadVerb} as ${isArticleMatch[1].toLowerCase()} ${isArticleMatch[2]}.`;
  }

  // Lead directly with strong fact-verb clauses ("Arrives off a...", "Boasts...", "Handles...", "Maps to...")
  if (VERB_LEAD_RE.test(cleanAngle)) {
    if (options?.isV20ValueLead) {
      return `#${runner.runner_number} ${displayName} ${leadVerb} and ${lower}.`;
    }
    if (raceSeed % 2 === 0) {
      return `#${runner.runner_number} ${displayName} ${lower}.`;
    }
    return `#${runner.runner_number} ${displayName} ${leadVerb} and ${lower}.`;
  }

  return `#${runner.runner_number} ${displayName} ${leadVerb}. ${formatStandaloneFollowup(runner, cleanAngle)}`;
}

function extractRaceClassTag(raceName?: string): string {
  const n = (raceName || '').trim();
  if (!n) return '';
  const bm = n.match(/\b(BM\s*\d+)\b/i);
  if (bm) return bm[1].toUpperCase().replace(/\s+/, '');
  if (/\bmaiden\b|\bmdn\b/i.test(n)) return 'Maiden';
  const cls = n.match(/\bClass\s*\d+\b/i);
  if (cls) return cls[0];
  if (/\bgroup\s*[123]\b|\blisted\b/i.test(n)) {
    const m = n.match(/\b(?:Group\s*[123]|Listed)\b/i);
    return m ? m[0] : '';
  }
  return '';
}

function buildVariedRaceOpener(race: RaceDoc, meeting: MeetingDoc, activeCount: number): string {
  const cond = formatTrackCondition(race.track_condition || meeting.track_condition);
  const isHeavy = /^heavy/i.test(cond);
  const weather = race.weather || meeting.weather;
  const windKmh = weather?.wind_kph ?? weather?.wind_speed_kmh;
  const isStrongWind =
    typeof windKmh === 'number' && !Number.isNaN(windKmh) && windKmh >= 25;

  const classTag = extractRaceClassTag(race.name);
  const distWord =
    race.distance <= 1250
      ? `${race.distance}m sprint`
      : race.distance >= 1800
      ? `${race.distance}m staying test`
      : `${race.distance}m contest`;
  const classPrefix = classTag ? `${classTag} ` : '';
  const meetingHash = hashString(meeting.meeting_slug || race.meeting_slug || race.race_id || 'meeting');
  const raceIdx = Number(race.race_number) || 1;

  const extremeBits: string[] = [];
  if (isHeavy) extremeBits.push(`a testing ${cond} surface`);
  if (isStrongWind) {
    const dir = weather?.wind_compass ? ` ${weather.wind_compass}` : '';
    extremeBits.push(`a stiff ${Math.round(windKmh!)} km/h${dir} breeze`);
  }

  if (extremeBits.length > 0) {
    const heavyTemplates = isHeavy
      ? [
          `Conditions will play a big role over ${race.distance}m with ${extremeBits.join(' and ')}.`,
          `Testing ${cond} ground puts wet-track credentials front and centre in this ${classPrefix}${distWord}.`,
          `Handling the ${cond} surface is half the battle across this ${activeCount}-horse ${classPrefix}${distWord}.`,
          `Expect a real test of grit over ${race.distance}m with ${extremeBits.join(' and ')}.`,
          `Wet-track form counts for plenty in this ${activeCount}-runner ${classPrefix}${distWord} on ${cond} ground.`,
          `Soft-to-heavy specialists hold an obvious edge across this ${classPrefix}${distWord}.`,
          `Testing underfoot conditions should separate the proven swimmers in this ${activeCount}-horse ${classPrefix}${distWord}.`,
        ]
      : [
          `Conditions will play a big role over ${race.distance}m with ${extremeBits.join(' and ')}.`,
          `A stiff breeze adds a tactical wrinkle to this ${classPrefix}${distWord}.`,
          `Managing the wind could prove decisive across this ${activeCount}-horse ${classPrefix}${distWord}.`,
          `Gusty conditions make cover and patience extra valuable in this ${classPrefix}${distWord}.`,
          `Riders who find shelter from the breeze should hold an edge in this ${activeCount}-runner ${classPrefix}${distWord}.`,
        ];
    return heavyTemplates[(meetingHash + raceIdx * 3) % heavyTemplates.length];
  }

  const templates = [
    `An intriguing ${classPrefix}${distWord} of ${activeCount} runners with several genuine winning chances.`,
    `Tactics should decide this ${activeCount}-horse ${classPrefix}${distWord}.`,
    `Formlines tie together neatly in this ${classPrefix}${distWord}, setting up an open race.`,
    `Plenty of depth across the ${activeCount}-runner field for this ${classPrefix}${distWord}.`,
    `A well-matched ${activeCount}-horse ${classPrefix}${distWord} where settling position looks key.`,
    `Key chances line up cleanly in this ${classPrefix}${distWord} of ${activeCount} starters.`,
    `A competitive ${classPrefix}${distWord} where race shape and timing should decide the finish.`,
    `Not much separates the leading hopes in this ${activeCount}-horse ${classPrefix}${distWord}.`,
    `Expect a keen tactical battle across this ${activeCount}-starter ${classPrefix}${distWord}.`,
    `Several proven performers clash in this ${activeCount}-horse ${classPrefix}${distWord}.`,
    `A tricky ${activeCount}-horse ${classPrefix}${distWord} with contrasting form references lining up.`,
    `Race rhythm and barrier draws look pivotal in this ${activeCount}-runner ${classPrefix}${distWord}.`,
  ];

  // Coprime stride (gcd(5, 12) = 1) guarantees 12 consecutive races in a meeting never repeat an opener
  return templates[(meetingHash + raceIdx * 5) % templates.length];
}

/**
 * Builds ONE cohesive 4–6 sentence natural Australian racing preview paragraph for the unified
 * Formline Top 4 sidebar & mobile Race Overview accordion.
 * Auto-prefers a stored race-level `race.race_preview` when present.
 * Zero modelling jargon, zero repetitive header boilerplate, zero "multiples" filler,
 * genuine short form angles for #1, #2, #3, and #4, and zero tautologies.
 */
export function buildUnifiedRacePreview(
  race: RaceDoc,
  meeting: MeetingDoc,
  topFour: ScoredRunner[],
  _noVigEdges?: Map<number, RunnerNoVigEdge>
): string {
  const scratchSet = getRaceScratchedNumberSet(race);
  const filteredTopFour = topFour.filter((r) => !r.is_scratched && !scratchSet.has(r.runner_number));
  const stored = (race.race_preview || '').replace(/\s+/g, ' ').trim();
  if (stored.length >= 40) {
    const cleaned = cleanEditorialBlurb(stored);
    if (cleaned && isStoredPreviewValidForTopFour(cleaned, filteredTopFour)) {
      return cleaned;
    }
  }

  const cond = formatTrackCondition(race.track_condition || meeting.track_condition);
  const activeCount = (race.scored_runners || []).filter(
    (r) => !r.is_scratched && !scratchSet.has(r.runner_number)
  ).length;
  const sentences: string[] = [];

  // 1. Race-specific natural opener (only calls out extreme Heavy surface or strong >=25 km/h wind)
  sentences.push(buildVariedRaceOpener(race, meeting, activeCount));

  // 2. Pace / tempo expectation (varied & data-driven; no bolded runner names here so Top 4 stand out cleanly once each)
  sentences.push(summarizeExpectedPace(race.scored_runners || [], race));

  // 3-6. Race-wide de-duplicated complete form angles across #1-#4 with coprime race-index stride (no back-to-back repeats)
  const meetingHash = hashString(meeting.meeting_slug || race.meeting_slug || race.race_id || 'meeting');
  const raceIdx = Number(race.race_number) || 1;
  const raceSeed = meetingHash + raceIdx * 3;
  const distinctAngles = selectDistinctTopFourAngles(filteredTopFour.slice(0, 4), cond, raceSeed);
  const p1 = filteredTopFour[0];
  if (p1) {
    const isV20ValueLead = Boolean(
      isV20AlignedRace(race) &&
        race.win_selection &&
        !race.win_selection.skipped &&
        race.win_selection.runner_number === p1.runner_number
    );
    sentences.push(formatTopPickSentence(p1, distinctAngles[0] || '', raceSeed, { isV20ValueLead }));
  }
  const p2 = filteredTopFour[1];
  if (p2) {
    const lead2 = SLOT_2_LEADS[(meetingHash + raceIdx * 3 + 1) % SLOT_2_LEADS.length];
    sentences.push(formatRunnerClause(lead2, p2, distinctAngles[1] || ''));
  }
  const p3 = filteredTopFour[2];
  if (p3) {
    const lead3 = SLOT_3_LEADS[(meetingHash + raceIdx * 5 + 2) % SLOT_3_LEADS.length];
    sentences.push(formatRunnerClause(lead3, p3, distinctAngles[2] || ''));
  }
  const p4 = filteredTopFour[3];
  if (p4) {
    let lead4: string = SLOT_4_LEADS[(meetingHash + raceIdx * 7 + 3) % SLOT_4_LEADS.length];
    // Gate roughie/outsider phrasing strictly on odds >= $15.00
    if ((p4.live_win ?? 0) < 15.0 && /\b(roughie|outsider|longer odds)\b/i.test(lead4)) {
      const neutralSlot4Leads = SLOT_4_LEADS.filter((l) => !/\b(roughie|outsider|longer odds)\b/i.test(l));
      lead4 = neutralSlot4Leads[(meetingHash + raceIdx * 7 + 3) % neutralSlot4Leads.length] || SLOT_4_LEADS[0];
    }
    sentences.push(formatRunnerClause(lead4, p4, distinctAngles[3] || ''));
  }

  return sentences.join(' ');
}
