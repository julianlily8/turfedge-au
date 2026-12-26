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

export function cleanFactorReason(reason?: string, hasData?: boolean): string {
  const s = (reason || '').trim();
  if (!s || /^neutral\s*\(no data\)$/i.test(s)) {
    return hasData ? 'In line with race average.' : 'No extra note recorded.';
  }
  return s;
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
