import type { SettlementDoc } from './types';
import { applyModelVersionView, getSettlementModelVersion } from './profitability';

export type HistoryScope = 'v2.0_live' | 'v1.2_archived' | 'v1.0_legacy' | 'all';

/** First race date for fresh v2.0 live picks (convex log-pool + No-Vig Edge selector). */
export const V2_0_LIVE_START_DATE = '2027-01-01';

/** Archived read-only v1.2 Live window (`2026-12-23..2026-12-31`). */
export const V1_2_LIVE_START_DATE = '2026-12-23';
export const V1_2_ARCHIVE_END_DATE = '2026-12-31';

export const HISTORY_SCOPE_OPTIONS: {
  key: HistoryScope;
  label: string;
  shortLabel: string;
  description: string;
}[] = [
  {
    key: 'v2.0_live',
    label: 'v2.0 Live',
    shortLabel: 'v2.0 Live',
    description: 'Fresh v2.0 live picks (1 Jan 2027+)',
  },
  {
    key: 'v1.2_archived',
    label: 'v1.2 (Archived)',
    shortLabel: 'v1.2 (Archived)',
    description: 'Read-only archived v1.2 Live window (23–31 Dec 2026)',
  },
  {
    key: 'v1.0_legacy',
    label: 'Legacy (v1.0)',
    shortLabel: 'Legacy (v1.0)',
    description: 'Frozen v1.0 baseline via shadow_v1_0 (25 Nov+)',
  },
  {
    key: 'all',
    label: 'All History',
    shortLabel: 'All History',
    description: 'Combined settled history across all model eras (25 Nov+)',
  },
];

export interface VersionedDocLike {
  date?: string;
  model_version?: string;
  original_model_version?: string;
  reassessed_from_version?: string;
}

export function sanitizeHistoryScope(raw?: string | null): HistoryScope {
  if (raw === 'v2.0_live' || raw === 'v1.2_archived' || raw === 'v1.0_legacy' || raw === 'all') {
    return raw;
  }
  if (raw === 'v1.2_reassessed_all') return 'all';
  if (raw === 'v1.2_live') return 'v2.0_live';
  return 'v2.0_live';
}

/** Returns true ONLY for fresh v2.0 live docs (`2027-01-01+` with `model_version === 'v2.0'`). */
export function isTrueLiveV20Doc(doc?: VersionedDocLike | null): boolean {
  if (!doc) return false;
  const d = (doc.date || '').slice(0, 10);
  if (!d || d < V2_0_LIVE_START_DATE) return false;
  if (doc.model_version && doc.model_version !== 'v2.0') return false;
  return true;
}

/**
 * Returns true ONLY for genuine archived v1.2 live docs (`2026-12-23..2026-12-31`):
 * strictly excludes `>= 2027-01-01` (`v2.0`) and `< 2026-12-23` backdated Pass B docs.
 */
export function isTrueLiveV12Doc(doc?: VersionedDocLike | null): boolean {
  if (!doc) return false;
  const d = (doc.date || '').slice(0, 10);
  if (!d || d < V1_2_LIVE_START_DATE || d > V1_2_ARCHIVE_END_DATE) return false;
  const orig = (doc.original_model_version || doc.reassessed_from_version || '').trim();
  if (orig) {
    return orig === 'v1.2';
  }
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
  if (orig && orig !== 'v1.2' && orig !== 'v2.0') return true;
  const d = (doc.date || '').slice(0, 10);
  return Boolean(d && d < V1_2_LIVE_START_DATE && doc.model_version === 'v1.2');
}

/**
 * Applies the unified `HistoryScope` filter to `SettlementDoc[]`:
 * - `v2.0_live`: fresh v2.0 live docs (`2027-01-01+`)
 * - `v1.2_archived`: read-only archived v1.2 Live window (`2026-12-23..2026-12-31`)
 * - `v1.0_legacy`: frozen v1.0 baseline via `shadow_v1_0` / native `v1.0` across `2026-11-25+`
 * - `all`: all settled docs across eras (`2026-11-25+`)
 */
export function applyHistoryScopeToSettlements(
  settlements: SettlementDoc[],
  scope: HistoryScope
): SettlementDoc[] {
  if (scope === 'v1.0_legacy') {
    return applyModelVersionView(settlements, 'v1.0');
  }
  if (scope === 'v1.2_archived') {
    return settlements.filter(
      (s) => getSettlementModelVersion(s) === 'v1.2' && isTrueLiveV12Doc(s)
    );
  }
  if (scope === 'all') {
    return settlements;
  }
  return settlements.filter(
    (s) => getSettlementModelVersion(s) === 'v2.0' && isTrueLiveV20Doc(s)
  );
}

/**
 * Filters available Racecards/Today dates according to `historyScope`:
 * - `v2.0_live`: dates `>= 2027-01-01` (falling back to all dates if none exist yet)
 * - `v1.2_archived`: dates `2026-12-23..2026-12-31`
 * - `v1.0_legacy` | `all`: all dates (`25 Nov+`)
 */
export function filterDatesForHistoryScope(dates: string[], scope: HistoryScope): string[] {
  if (scope === 'v2.0_live') {
    const liveDates = dates.filter((d) => d >= V2_0_LIVE_START_DATE);
    return liveDates.length > 0 ? liveDates : dates;
  }
  if (scope === 'v1.2_archived') {
    const archDates = dates.filter((d) => d >= V1_2_LIVE_START_DATE && d <= V1_2_ARCHIVE_END_DATE);
    return archDates.length > 0 ? archDates : dates;
  }
  return dates;
}

export function getHistoryScopeLabel(scope: HistoryScope): string {
  return HISTORY_SCOPE_OPTIONS.find((o) => o.key === scope)?.label ?? 'v2.0 Live';
}
