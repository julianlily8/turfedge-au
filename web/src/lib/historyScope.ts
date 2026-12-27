import type { SettlementDoc } from './types';
import { applyModelVersionView, getSettlementModelVersion } from './profitability';

export type HistoryScope = 'v1.2_live' | 'v1.0_legacy' | 'v1.2_reassessed_all';

/** First race date with true forward v1.2 live picks (2026-12-22 had 0 qualifying cards). */
export const V1_2_LIVE_START_DATE = '2026-12-23';

export const HISTORY_SCOPE_OPTIONS: {
  key: HistoryScope;
  label: string;
  shortLabel: string;
  description: string;
}[] = [
  {
    key: 'v1.2_live',
    label: 'v1.2 Live',
    shortLabel: 'v1.2 Live',
    description: 'True forward v1.2 picks only (23 Dec+)',
  },
  {
    key: 'v1.0_legacy',
    label: 'Legacy (v1.0)',
    shortLabel: 'Legacy (v1.0)',
    description: 'Frozen v1.0 baseline (25 Nov+)',
  },
  {
    key: 'v1.2_reassessed_all',
    label: 'Reassessed v1.2 (All, 25 Nov+)',
    shortLabel: 'Reassessed (All)',
    description: 'Uniform Pass B v1.2 reassessment across all history (25 Nov+)',
  },
];

export interface VersionedDocLike {
  date?: string;
  model_version?: string;
  original_model_version?: string;
  reassessed_from_version?: string;
}

export function sanitizeHistoryScope(raw?: string | null): HistoryScope {
  if (raw === 'v1.0_legacy' || raw === 'v1.2_reassessed_all' || raw === 'v1.2_live') {
    return raw;
  }
  return 'v1.2_live';
}

/**
 * Returns true ONLY for genuine forward v1.2 live docs (`2026-12-23+`):
 * - If `original_model_version` or `reassessed_from_version` is present (Pass B stamped docs),
 *   strictly requires that original live version to be `'v1.2'` (keeps `23 Dec` & `26 Dec`,
 *   excludes `25 Nov..20 Dec` which originated as `v1.0` or `v1.1`).
 * - Otherwise (fresh forward live docs `2026-12-27+`), requires `date >= '2026-12-23'` and
 *   `model_version === 'v1.2'` (or unset on `>= 2026-12-23`).
 */
export function isTrueLiveV12Doc(doc?: VersionedDocLike | null): boolean {
  if (!doc) return false;
  const orig = (doc.original_model_version || doc.reassessed_from_version || '').trim();
  if (orig) {
    return orig === 'v1.2';
  }
  const d = (doc.date || '').slice(0, 10);
  if (!d || d < V1_2_LIVE_START_DATE) return false;
  if (doc.model_version && doc.model_version !== 'v1.2') return false;
  return true;
}

/**
 * Returns true when a doc is a pre-`2026-12-23` backdated Pass B reassessment
 * (originally `v1.0` or `v1.1`, later re-scored under `v1.2`).
 */
export function isReassessedBackdatedDoc(doc?: VersionedDocLike | null): boolean {
  if (!doc) return false;
  const orig = (doc.original_model_version || doc.reassessed_from_version || '').trim();
  if (orig && orig !== 'v1.2') return true;
  const d = (doc.date || '').slice(0, 10);
  return Boolean(d && d < V1_2_LIVE_START_DATE && doc.model_version === 'v1.2');
}

/**
 * Applies the unified `HistoryScope` filter to `SettlementDoc[]`:
 * - `v1.2_live`: strict true forward v1.2 docs (`2026-12-23+`)
 * - `v1.2_reassessed_all`: full uniform Pass B v1.2 across `2026-11-25+`
 * - `v1.0_legacy`: frozen v1.0 baseline via `shadow_v1_0` / native `v1.0` across `2026-11-25+`
 */
export function applyHistoryScopeToSettlements(
  settlements: SettlementDoc[],
  scope: HistoryScope
): SettlementDoc[] {
  if (scope === 'v1.0_legacy') {
    return applyModelVersionView(settlements, 'v1.0');
  }
  if (scope === 'v1.2_reassessed_all') {
    return applyModelVersionView(settlements, 'v1.2');
  }
  return settlements.filter(
    (s) => getSettlementModelVersion(s) === 'v1.2' && isTrueLiveV12Doc(s)
  );
}

/**
 * Filters available Racecards/Today dates according to `historyScope`:
 * - `v1.2_live`: dates `>= 2026-12-23` (falling back to all dates only if none exist `>= 2026-12-23`)
 * - `v1.0_legacy` | `v1.2_reassessed_all`: all dates (`25 Nov+`)
 */
export function filterDatesForHistoryScope(dates: string[], scope: HistoryScope): string[] {
  if (scope !== 'v1.2_live') return dates;
  const liveDates = dates.filter((d) => d >= V1_2_LIVE_START_DATE);
  return liveDates.length > 0 ? liveDates : dates;
}

export function getHistoryScopeLabel(scope: HistoryScope): string {
  return HISTORY_SCOPE_OPTIONS.find((o) => o.key === scope)?.label ?? 'v1.2 Live';
}
