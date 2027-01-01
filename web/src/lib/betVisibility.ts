/**
 * 3-tier bet visibility config mirroring `pipeline/config/bet_visibility.json` verbatim.
 * - `prominent`: Rendered directly on Racecards (inside FORMLINE TOP 4 / meeting header strip) and Results / SETTLED RESULTS.
 * - `silent`: Settled quietly to Firestore without UI clutter; can be promoted via 1-line config change once OOS justifies.
 * - `removed`: Neither tracked nor rendered (`srm`, `duet`).
 */

export type BetVisibility = 'prominent' | 'silent' | 'removed';

export type BetTypeKey =
  | 'win'
  | 'place'
  | 'each_way'
  | 'quinella'
  | 'exacta'
  | 'trifecta'
  | 'first4'
  | 'quaddie'
  | 'early_quaddie'
  | 'running_double'
  | 'srm'
  | 'duet';

export type RaceExoticKey = 'quinella' | 'exacta' | 'trifecta' | 'first4';
export type MeetingMultiKey = 'early_quaddie' | 'quaddie' | 'running_double';

export const BET_VISIBILITY_CONFIG: {
  schema_version: number;
  model_version: string;
  prominent: readonly BetTypeKey[];
  silent: readonly BetTypeKey[];
  removed: readonly BetTypeKey[];
} = {
  schema_version: 1,
  model_version: 'v2.0',
  prominent: ['win', 'trifecta', 'first4'],
  silent: ['place', 'each_way', 'quinella', 'exacta', 'quaddie', 'early_quaddie', 'running_double'],
  removed: ['srm', 'duet'],
} as const;

const PROMINENT_SET = new Set<BetTypeKey>(BET_VISIBILITY_CONFIG.prominent);
const SILENT_SET = new Set<BetTypeKey>(BET_VISIBILITY_CONFIG.silent);
const REMOVED_SET = new Set<BetTypeKey>(BET_VISIBILITY_CONFIG.removed);

export const RACE_EXOTIC_ORDER: readonly RaceExoticKey[] = ['quinella', 'exacta', 'trifecta', 'first4'];
export const MEETING_MULTI_ORDER: readonly MeetingMultiKey[] = ['early_quaddie', 'quaddie', 'running_double'];

export const BET_TYPE_LABELS: Record<BetTypeKey, string> = {
  win: 'Win',
  place: 'Place',
  each_way: 'Each-Way',
  quinella: 'Quinella',
  exacta: 'Exacta',
  trifecta: 'Trifecta',
  first4: 'First 4',
  quaddie: 'Quaddie',
  early_quaddie: 'Early Quaddie',
  running_double: 'Running Double',
  srm: 'SRM',
  duet: 'Duet',
};

export const BET_TYPE_SHORT_TAGS: Record<BetTypeKey, string> = {
  win: 'WIN',
  place: 'PLC',
  each_way: 'EW',
  quinella: 'QUI',
  exacta: 'EX',
  trifecta: 'TRI',
  first4: 'F4',
  quaddie: 'QUAD',
  early_quaddie: 'EQ',
  running_double: 'RD',
  srm: 'SRM',
  duet: 'DUET',
};

export function getBetVisibility(key: BetTypeKey): BetVisibility {
  if (PROMINENT_SET.has(key)) return 'prominent';
  if (REMOVED_SET.has(key)) return 'removed';
  if (SILENT_SET.has(key)) return 'silent';
  return 'removed';
}

export function isProminent(key: BetTypeKey): boolean {
  return PROMINENT_SET.has(key);
}

export function isSilent(key: BetTypeKey): boolean {
  return SILENT_SET.has(key);
}

export function isRemoved(key: BetTypeKey): boolean {
  return REMOVED_SET.has(key);
}

export function getVisibleExotics(): RaceExoticKey[] {
  return RACE_EXOTIC_ORDER.filter((k) => PROMINENT_SET.has(k));
}

export function getVisibleMeetingMultis(): MeetingMultiKey[] {
  return MEETING_MULTI_ORDER.filter((k) => PROMINENT_SET.has(k));
}
