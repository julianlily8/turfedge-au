import type { AuditFactor, ScoredRunner, WinSelection } from './types';
import type { ModelVersionView } from './profitability';
import type { RunnerNoVigEdge } from './modelMetrics';

/** Plain-English display names for bet categories across Formline */
export const PLAIN_CATEGORY_LABELS: Record<string, string> = {
  win_all: 'Top Picks',
  win_overlay: 'Legacy Overlays',
  srm_2leg: '2-Leg Multi',
  srm_3leg: '3-Leg Multi',
  srm_4leg: '4-Leg Multi',
  exacta: 'Exacta',
  trifecta: 'Trifecta',
  first4: 'First 4',
  quaddie: 'Quaddie',
};

export const PLAIN_SHORT_TAGS: Record<string, string> = {
  win_all: 'Top Pick',
  win_overlay: 'Legacy Ov.',
  srm_2leg: '2L Multi',
  srm_3leg: '3L Multi',
  srm_4leg: '4L Multi',
  exacta: 'Exacta',
  trifecta: 'Trifecta',
  first4: 'First 4',
  quaddie: 'Quaddie',
};

export const VERSION_HISTORY_OPTIONS: {
  key: ModelVersionView;
  label: string;
  description: string;
}[] = [
  { key: 'v1.2', label: 'Live Picks', description: 'Current ratings (from 22 Dec)' },
  { key: 'v1.0', label: 'Legacy', description: 'Original ratings baseline' },
  { key: 'v1.1', label: 'Archive', description: '6 Dec – 21 Dec ratings' },
  { key: 'all', label: 'All', description: 'Combined full history' },
];

export function formatVersionBadge(version: 'v1.0' | 'v1.1' | 'v1.2'): string {
  if (version === 'v1.2') return 'Live';
  if (version === 'v1.1') return 'Archive';
  return 'Legacy';
}

/**
 * Flattens nested parenthetical tags such as "+4.5m Entire. (Pent: 6.24)" into
 * "+4.5m Entire, Pent: 6.24" so wrapping inside outer parentheses never produces `((...))`.
 */
export function flattenParentheses(raw?: string): string {
  const s = (raw || '').replace(/\s+/g, ' ').trim();
  if (!s) return '';
  return s
    .replace(/\.?\s*\(([^()]+)\)/g, ', $1')
    .replace(/\s*,\s*,+/g, ',')
    .replace(/^,\s*/, '')
    .replace(/\.+$/, '')
    .trim();
}

export function formatTrackCondition(raw?: string): string {
  const s = flattenParentheses(raw);
  if (!s) return 'Track TBC';
  return s.replace(/^([A-Za-z]+)(\d+)$/, '$1 $2');
}

export function formatRailPosition(raw?: string): string {
  const s = flattenParentheses(raw);
  if (!s) return 'Rail True';
  if (/^rail\b/i.test(s)) return s;
  return `Rail ${s}`;
}

export function formatJumpTimeSydney(iso?: string): string {
  if (!iso) return '';
  let cleaned = iso.trim();
  if (cleaned.endsWith(' UTC')) {
    cleaned = cleaned.slice(0, -4).trim().replace(' ', 'T').replace(' +0000', 'Z');
  }
  const ms = Date.parse(cleaned);
  if (Number.isNaN(ms)) return '';
  try {
    return new Intl.DateTimeFormat('en-AU', {
      timeZone: 'Australia/Sydney',
      hour: 'numeric',
      minute: '2-digit',
      hour12: true,
    })
      .format(new Date(ms))
      .replace(/\s*am$/i, ' AM')
      .replace(/\s*pm$/i, ' PM');
  } catch {
    return '';
  }
}

export function formatSkipLabel(skipReason?: string | null, skipBadge?: string | null): string {
  const combined = `${skipBadge || ''} ${skipReason || ''}`.toLowerCase();
  if (combined.includes('15') || combined.includes('max odds') || combined.includes('longshot')) {
    return 'Over $15 · Watch';
  }
  if (combined.includes('1.50') || combined.includes('odds-on') || combined.includes('min')) {
    return 'Under $1.50 · Watch';
  }
  return 'Watch Only';
}

export function formatFormString(raw?: string | string[]): string {
  if (!raw) return '';
  const str = Array.isArray(raw) ? raw.join('') : String(raw);
  const cleaned = str.replace(/\s+/g, '');
  if (!cleaned) return '';
  return cleaned.slice(-5);
}

/** Plain-English 8-group mapping for the Form Breakdown slide-over drawer */
export type FormGroupName =
  | 'Speed'
  | 'Trials'
  | 'Track & Draw'
  | 'Jockey'
  | 'Trainer'
  | 'Market Moves'
  | 'Stewards'
  | 'Media';

export const FORM_GROUP_ORDER: FormGroupName[] = [
  'Speed',
  'Trials',
  'Track & Draw',
  'Jockey',
  'Trainer',
  'Market Moves',
  'Stewards',
  'Media',
];

const FACTOR_KEY_TO_GROUP: Record<string, FormGroupName> = {
  adjusted_sectionals: 'Speed',
  speedmap_pace: 'Speed',
  class_track_distance: 'Speed',
  recent_trials: 'Trials',
  days_since_run: 'Trials',
  target_race_prep: 'Trials',
  pedigree_suitability: 'Trials',
  gear_changes: 'Trials',
  weight_claims: 'Trials',
  weather_ground: 'Track & Draw',
  rail_placement: 'Track & Draw',
  wind_impact: 'Track & Draw',
  current_meeting_bias: 'Track & Draw',
  historical_track_bias: 'Track & Draw',
  barrier_geometry: 'Track & Draw',
  jockey_form: 'Jockey',
  jockey_horse_affinity: 'Jockey',
  jockey_course_record: 'Jockey',
  trainer_form: 'Trainer',
  market_fluc: 'Market Moves',
  stewards_comments: 'Stewards',
  injury_history: 'Stewards',
  youtube_transcripts: 'Media',
  turf_press_intel: 'Media',
  trainer_jockey_commentary: 'Media',
};

const FACTOR_PLAIN_LABELS: Record<string, string> = {
  adjusted_sectionals: 'Sectional Speed',
  speedmap_pace: 'Run Style & Pace Map',
  class_track_distance: 'Class, Track & Distance',
  recent_trials: 'Recent Trials & Jumpouts',
  days_since_run: 'Fitness & Days Since Run',
  target_race_prep: 'Preparation & Stage of Prep',
  pedigree_suitability: 'Breeding & Distance Profile',
  gear_changes: 'Gear Changes',
  weight_claims: 'Weight & Claim',
  weather_ground: 'Track Surface & Forecast',
  rail_placement: 'Rail Position',
  wind_impact: 'Wind Impact',
  current_meeting_bias: 'Today’s Track Pattern',
  historical_track_bias: 'Venue Track Pattern',
  barrier_geometry: 'Barrier Draw',
  jockey_form: 'Jockey Form',
  jockey_horse_affinity: 'Jockey–Horse Record',
  jockey_course_record: 'Jockey Track Record',
  trainer_form: 'Trainer Form',
  market_fluc: 'Betting Market Move',
  stewards_comments: 'Stewards Notes',
  injury_history: 'Fitness & Vet History',
  youtube_transcripts: 'Preview Shows',
  turf_press_intel: 'Racing Press & Trackwork',
  trainer_jockey_commentary: 'Stable Comments',
};

export function getFormGroupForFactor(key: string): FormGroupName {
  return FACTOR_KEY_TO_GROUP[key] || 'Track & Draw';
}

export function getPlainFactorLabel(key: string, fallback?: string): string {
  if (FACTOR_PLAIN_LABELS[key]) return FACTOR_PLAIN_LABELS[key];
  if (fallback && !fallback.includes('_')) return fallback;
  return key
    .split('_')
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
    .join(' ');
}

export function fixSingularPlural(text: string): string {
  return text
    .replace(/\b(\d+)\s+race\(s\)/gi, (_, n) => `${n} ${Number(n) === 1 ? 'race' : 'races'}`)
    .replace(/\b(\d+)\s+ride\(s\)/gi, (_, n) => `${n} ${Number(n) === 1 ? 'ride' : 'rides'}`)
    .replace(/\b(\d+)\s+start\(s\)/gi, (_, n) => `${n} ${Number(n) === 1 ? 'start' : 'starts'}`)
    .replace(/\b(\d+)\s+run\(s\)/gi, (_, n) => `${n} ${Number(n) === 1 ? 'run' : 'runs'}`)
    .replace(/\b(\d+)\s+win\(s\)/gi, (_, n) => `${n} ${Number(n) === 1 ? 'win' : 'wins'}`)
    .replace(/\b(\d+)\s+placing\(s\)/gi, (_, n) => `${n} ${Number(n) === 1 ? 'placing' : 'placings'}`)
    .replace(/\b1\s+closers\b/gi, '1 closer')
    .replace(/\b1\s+backmarkers\b/gi, '1 backmarker')
    .replace(/\b1\s+leaders\b/gi, '1 leader')
    .replace(/\b1\s+races\b/gi, '1 race')
    .replace(/\b1\s+rides\b/gi, '1 ride')
    .replace(/\b1\s+starts\b/gi, '1 start')
    .replace(/\b1\s+runs\b/gi, '1 run')
    .replace(/\b1\s+wins\b/gi, '1 win')
    .replace(/\b1\s+placings\b/gi, '1 placing')
    .replace(/\b1\s+days\b/gi, '1 day');
}

/**
 * Translates raw pipeline meeting-bias strings such as:
 * "Track shift (Wet -> Dry) reset at R3 · From 4 race(s): Pace=Neutral (2 on-pace / 1 closers) | Rail/Draw=Inside (3 inside / 0 wide)"
 * into clean, human-readable Australian racing English.
 */
export function formatPlainBiasSummary(raw?: string | null): string {
  let s = (raw || '').replace(/\s+/g, ' ').trim();
  if (!s) return '';

  // Normalize track shift phrases
  s = s
    .replace(/Track\s+shift\s*\(\s*Wet\s*(?:->|→)\s*Dry\s*\)\s*reset\s+at\s+(R\d+)/gi, 'Track dried out (Wet to dry) — reset at $1')
    .replace(/Track\s+shift\s*\(\s*Dry\s*(?:->|→)\s*Wet\s*\)\s*reset\s+at\s+(R\d+)/gi, 'Track softened (Dry to wet) — reset at $1')
    .replace(/\bWet\s*(?:->|→)\s*Dry\b/gi, 'Wet to dry')
    .replace(/\bDry\s*(?:->|→)\s*Wet\b/gi, 'Dry to wet')
    .replace(/\s*->\s*/g, ' to ');

  // Normalize "From N race(s):"
  s = s.replace(/\bFrom\s+(\d+)\s+race\(s\)\s*:/gi, (_, n) =>
    Number(n) === 1 ? 'After 1 race:' : `After ${n} races:`
  );

  // Translate Pace= and Rail/Draw= key-value syntax
  s = s
    .replace(/\bPace\s*=\s*Neutral\b/gi, 'Even pace so far')
    .replace(/\bPace\s*=\s*(?:On-?Pace|Leaders?|Front)\b/gi, 'On-pace runners favoured')
    .replace(/\bPace\s*=\s*(?:Closers?|Backmarkers?|Swoopers?)\b/gi, 'Backmarkers favoured')
    .replace(/\bRail\/Draw\s*=\s*Inside\b/gi, 'Inside barriers favoured')
    .replace(/\bRail\/Draw\s*=\s*(?:Outside|Wide)\b/gi, 'Wide barriers favoured')
    .replace(/\bRail\/Draw\s*=\s*Neutral\b/gi, 'Even barrier draw')
    .replace(/\bDraw\s*=\s*Inside\b/gi, 'Inside barriers favoured')
    .replace(/\bDraw\s*=\s*(?:Outside|Wide)\b/gi, 'Wide barriers favoured')
    .replace(/\bDraw\s*=\s*Neutral\b/gi, 'Even barrier draw')
    .replace(/\s*\|\s*/g, ' · ')
    .replace(/\s*\/\s*(\d+\s+(?:closers?|backmarkers?|wide|outside|inside|on-pace))/gi, ', $1');

  s = fixSingularPlural(s);
  return s.replace(/\s+/g, ' ').trim();
}

function formatWinsPlacesText(w: number, p: number): string {
  const wStr = `${w} ${w === 1 ? 'win' : 'wins'}`;
  const pStr = `${p} ${p === 1 ? 'placing' : 'placings'}`;
  return `${wStr}, ${pStr}`;
}

export function cleanFactorReason(
  reason?: string,
  hasData?: boolean,
  factorKey?: string
): string {
  const raw = (reason || '').trim();
  if (!raw || /^neutral\s*\(no data\)$/i.test(raw)) {
    return hasData ? 'In line with race average.' : 'No extra note recorded.';
  }

  let s = raw;

  // 1. Current meeting bias: translate key=value jargon into plain English
  if (factorKey === 'current_meeting_bias' || /Pace=|Rail\/Draw=/i.test(s)) {
    s = formatPlainBiasSummary(s);
  }

  // 2. Market fluc: strip "(+2.4% rel, +1.2pp implied)" jargon
  if (
    factorKey === 'market_fluc' ||
    /\b(?:rel,\s*[+-]?\d|pp\s+implied)\b/i.test(s)
  ) {
    const flucMatch = s.match(
      /^(Steady|Firmer|Firming|Drifter|Drifting)\s*\(\s*([+-]?\d+(?:\.\d+)?)%\s*rel[^)]*\)\s*:\s*\$?([\d.]+)\s*(?:->|→)\s*\$?([\d.]+)/i
    );
    if (flucMatch) {
      const dirRaw = flucMatch[1].toLowerCase();
      const pctNum = Math.round(Number(flucMatch[2]));
      const openP = Number(flucMatch[3]).toFixed(2);
      const liveP = Number(flucMatch[4]).toFixed(2);
      if (dirRaw === 'steady') {
        s = `Steady: $${openP} → $${liveP}`;
      } else if (dirRaw.startsWith('firm')) {
        s = `Firming (${pctNum > 0 ? `+${pctNum}` : pctNum}%): $${openP} → $${liveP}`;
      } else {
        s = `Drifting (${pctNum > 0 ? `+${pctNum}` : pctNum}%): $${openP} → $${liveP}`;
      }
    } else {
      s = s
        .replace(/\(\s*[+-]?\d+(?:\.\d+)?%\s*rel,\s*[+-]?\d+(?:\.\d+)?pp\s+implied\s*\)/gi, '')
        .replace(/\s*->\s*/g, ' → ');
    }
  }

  // 3. Jockey / Trainer Empirical Bayes formulas: strip "raw -> X% Bayes SR, k=N"
  if (
    factorKey === 'jockey_form' ||
    factorKey === 'jockey_horse_affinity' ||
    factorKey === 'jockey_course_record' ||
    factorKey === 'trainer_form' ||
    /Bayes\s*SR|\bk\s*=\s*\d+/i.test(s)
  ) {
    // Pattern A: "Name: 8W/20P from 50 rides (16% raw -> 15.2% Bayes SR, k=25)"
    const wpFromMatch = s.match(
      /^(.+?):\s*(\d+)W\s*[/\-]\s*(\d+)P\s+from\s+(?:last\s+)?(\d+)\s+(rides?|starts?|runs?)(?:[^()]*)?(?:\(([\d.]+)%\s*raw[^)]*\))?(.*)$/i
    );
    if (wpFromMatch) {
      const prefix = wpFromMatch[1].trim();
      const w = Number(wpFromMatch[2]);
      const p = Number(wpFromMatch[3]);
      const n = Number(wpFromMatch[4]);
      const noun = wpFromMatch[5].toLowerCase().replace(/s$/, '');
      const nounText = `${n} ${n === 1 ? noun : `${noun}s`}`;
      const rawPct = wpFromMatch[6] ? Math.round(Number(wpFromMatch[6])) : n > 0 ? Math.round((w / n) * 100) : null;
      const pctSuffix = rawPct !== null && factorKey !== 'jockey_horse_affinity' ? ` (${rawPct}%)` : '';
      const lastBit = factorKey === 'jockey_form' || factorKey === 'trainer_form' ? 'last ' : '';
      s = `${prefix}: ${formatWinsPlacesText(w, p)} from ${lastBit}${nounText}${pctSuffix}`;
    } else {
      // General strip of Bayes SR / k=N / raw -> parentheticals
      s = s
        .replace(/(\d+)W\s*[/\-]\s*(\d+)P/g, (_, w, p) => formatWinsPlacesText(Number(w), Number(p)))
        .replace(/\(\s*([\d.]+)%\s*raw\s*(?:->|→)\s*[\d.]+%\s*Bayes\s*SR(?:,\s*k\s*=\s*\d+)?\s*\)/gi, (_, p) => `(${Math.round(Number(p))}%)`)
        .replace(/,?\s*[\d.]+%\s*Bayes\s*SR(?:,\s*k\s*=\s*\d+)?/gi, '')
        .replace(/,?\s*\bk\s*=\s*\d+\b/gi, '')
        .replace(/\braw\s*(?:->|→)\s*/gi, '')
        .replace(/\(\s*\)/g, '');
    }
  }

  s = fixSingularPlural(s);
  return s.replace(/\s+/g, ' ').replace(/\s+([.,;:])/g, '$1').trim();
}

/**
 * Builds an optional inline price-fluctuation chain (e.g., "Open $12.00 → $9.50 → $7.50 → $6.00")
 * ONLY when real multi-point flucs (`price_flucs`, `price_history`, or `flucs`) have >= 2 distinct prices.
 * Returns `null` gracefully for legacy runners with no stored fluc chain.
 */
export function formatRunnerFlucStrip(runner: ScoredRunner): string | null {
  const rawPrices: number[] = [];

  if (Array.isArray(runner.price_flucs) && runner.price_flucs.length >= 2) {
    for (const p of runner.price_flucs) {
      if (typeof p === 'number' && Number.isFinite(p) && p > 1.0) rawPrices.push(p);
    }
  } else if (Array.isArray(runner.price_history) && runner.price_history.length >= 2) {
    for (const pt of runner.price_history) {
      if (pt && typeof pt.price === 'number' && Number.isFinite(pt.price) && pt.price > 1.0) {
        rawPrices.push(pt.price);
      }
    }
  } else if (Array.isArray(runner.flucs) && runner.flucs.length >= 2) {
    for (const p of runner.flucs) {
      if (typeof p === 'number' && Number.isFinite(p) && p > 1.0) rawPrices.push(p);
    }
  }

  if (rawPrices.length < 2) return null;

  // Deduplicate consecutive identical prices (to 2dp) and keep up to last 6 points
  const deduped: number[] = [];
  for (const p of rawPrices) {
    const rounded = Math.round(p * 100) / 100;
    if (deduped.length === 0 || Math.abs(deduped[deduped.length - 1] - rounded) >= 0.01) {
      deduped.push(rounded);
    }
  }

  if (deduped.length < 2) return null;

  const trimmed = deduped.length > 6 ? [deduped[0], ...deduped.slice(-5)] : deduped;
  const formatted = trimmed.map((p) => `$${p.toFixed(2)}`);
  return `Open ${formatted.join(' → ')}`;
}

export interface RunnerSingleTag {
  label: string;
  tone: 'lean' | 'firming' | 'stewards' | 'watch';
  title?: string;
}

/**
 * Returns at most ONE quiet plain-English tag per runner row on Racecards:
 *   Over $15 · Watch  |  +X.X% vs. fair (model lean)  |  Firming  |  Stewards
 */
export function getRunnerSingleTag(
  runner: ScoredRunner,
  winSel?: WinSelection | null,
  noVigEdge?: RunnerNoVigEdge | null
): RunnerSingleTag | null {
  const isTopSelection = Boolean(winSel && winSel.runner_number === runner.runner_number);
  if (isTopSelection && winSel?.skipped) {
    return {
      label: formatSkipLabel(winSel.skip_reason, winSel.skip_badge),
      tone: 'watch',
    };
  }
  if (runner.live_win > 15 && runner.rank === 1) {
    return { label: 'Over $15 · Watch', tone: 'watch' };
  }
  if (noVigEdge?.isModelLean) {
    return {
      label: `+${noVigEdge.edgePct.toFixed(1)}% vs. fair`,
      tone: 'lean',
      title: `Model lean vs. 100% no-vig market (fair $${noVigEdge.fairOdds.toFixed(2)}) — not a retail +EV bet`,
    };
  }
  if (runner.market_fluc?.direction === 'Firmer' && (runner.market_fluc.fluc_pct ?? 0) >= 12) {
    return { label: 'Firming', tone: 'firming' };
  }
  const aud: AuditFactor[] = runner.locked_audit_23pt || runner.audit_23pt || [];
  const stewards = aud.find((a) => a.key === 'stewards_comments');
  if (stewards && (stewards.populated ?? stewards.has_data) && Math.abs((stewards.score ?? 5) - 5) >= 0.4) {
    return { label: 'Stewards', tone: 'stewards' };
  }
  return null;
}
