import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { V2_0_LIVE_START_DATE } from './historyScope';
import type { MeetingDoc, SettlementDoc } from './types';

const mockWhere = vi.fn((...args: unknown[]) => ({ type: 'where', args }));
const mockOrderBy = vi.fn((...args: unknown[]) => ({ type: 'orderBy', args }));
const mockLimit = vi.fn((...args: unknown[]) => ({ type: 'limit', args }));
const mockCollection = vi.fn((_db: unknown, name: string) => ({ type: 'collection', name }));
const mockQuery = vi.fn((...args: unknown[]) => ({ type: 'query', args }));
const mockGetDocs = vi.fn();

vi.mock('firebase/app', () => ({
  getApps: vi.fn(() => [{ name: '[DEFAULT]' }]),
  initializeApp: vi.fn(() => ({ name: '[DEFAULT]' })),
}));

vi.mock('firebase/firestore', () => ({
  getFirestore: vi.fn(() => ({ __mockDb: true })),
  initializeFirestore: vi.fn(() => ({ __mockDb: true })),
  persistentLocalCache: vi.fn(() => ({})),
  persistentMultipleTabManager: vi.fn(() => ({})),
  collection: (...args: unknown[]) => mockCollection(...(args as [unknown, string])),
  query: (...args: unknown[]) => mockQuery(...args),
  where: (...args: unknown[]) => mockWhere(...args),
  orderBy: (...args: unknown[]) => mockOrderBy(...args),
  limit: (...args: unknown[]) => mockLimit(...args),
  getDocs: (...args: unknown[]) => mockGetDocs(...args),
}));

async function loadFirebaseModule() {
  vi.resetModules();
  vi.stubEnv('VITE_FIREBASE_API_KEY', 'test-api-key');
  vi.stubEnv('VITE_FIREBASE_PROJECT_ID', 'test-project-id');
  return import('./firebase');
}

describe('firebase minDate scoping & idempotent full-history helpers', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetDocs.mockResolvedValue({ docs: [] });
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('applies single-field where(date >= V2_0_LIVE_START_DATE) + orderBy(date, desc) when minDate is provided', async () => {
    const mod = await loadFirebaseModule();

    await mod.fetchSettlements({ minDate: V2_0_LIVE_START_DATE });
    expect(mockCollection).toHaveBeenLastCalledWith(expect.anything(), 'settlements');
    expect(mockWhere).toHaveBeenLastCalledWith('date', '>=', '2027-01-01');
    expect(mockOrderBy).toHaveBeenLastCalledWith('date', 'desc');
    expect(mockLimit).toHaveBeenLastCalledWith(3000);
    expect(mockQuery).toHaveBeenLastCalledWith(
      { type: 'collection', name: 'settlements' },
      { type: 'where', args: ['date', '>=', '2027-01-01'] },
      { type: 'orderBy', args: ['date', 'desc'] },
      { type: 'limit', args: [3000] }
    );

    await mod.fetchAllMeetingsForAudit({ minDate: V2_0_LIVE_START_DATE });
    expect(mockCollection).toHaveBeenLastCalledWith(expect.anything(), 'meetings');
    expect(mockWhere).toHaveBeenLastCalledWith('date', '>=', '2027-01-01');
    expect(mockOrderBy).toHaveBeenLastCalledWith('date', 'desc');
    expect(mockLimit).toHaveBeenLastCalledWith(1000);

    await mod.fetchAllRacesForAudit({ minDate: V2_0_LIVE_START_DATE });
    expect(mockCollection).toHaveBeenLastCalledWith(expect.anything(), 'races');
    expect(mockWhere).toHaveBeenLastCalledWith('date', '>=', '2027-01-01');
    expect(mockOrderBy).toHaveBeenLastCalledWith('date', 'desc');
    expect(mockLimit).toHaveBeenLastCalledWith(2500);
  });

  it('preserves unbounded full-history queries when minDate is omitted', async () => {
    const mod = await loadFirebaseModule();

    await mod.fetchSettlements();
    expect(mockWhere).not.toHaveBeenCalled();
    expect(mockOrderBy).toHaveBeenLastCalledWith('date', 'desc');
    expect(mockLimit).toHaveBeenLastCalledWith(5000);

    await mod.fetchAllMeetingsForAudit();
    expect(mockWhere).not.toHaveBeenCalled();
    expect(mockLimit).toHaveBeenLastCalledWith(1500);

    await mod.fetchAllRacesForAudit();
    expect(mockWhere).not.toHaveBeenCalled();
    expect(mockLimit).toHaveBeenLastCalledWith(4000);
  });

  it('identifies which HistoryScope values require pre-v2.0 full history', async () => {
    const mod = await loadFirebaseModule();
    expect(mod.scopeRequiresFullHistory('v2.0_live')).toBe(false);
    expect(mod.scopeRequiresFullHistory('v1.2_archived')).toBe(true);
    expect(mod.scopeRequiresFullHistory('v1.0_legacy')).toBe(true);
    expect(mod.scopeRequiresFullHistory('all')).toBe(true);
  });

  it('executes full-history expansion at most once, coalesces concurrent calls, and recovers cleanly on error', async () => {
    const mod = await loadFirebaseModule();

    // 1. Concurrent calls coalesce and subsequent toggles perform 0 extra fetches
    let calls = 0;
    let resolveFetch!: (val: string[]) => void;
    const loader = mod.createFullHistoryLoader<string[]>(() => {
      calls += 1;
      return new Promise((res) => {
        resolveFetch = res;
      });
    });

    const p1 = loader.ensure();
    const p2 = loader.ensure();
    expect(calls).toBe(1);
    resolveFetch(['doc-1', 'doc-2']);
    expect(await p1).toEqual(['doc-1', 'doc-2']);
    expect(await p2).toEqual(['doc-1', 'doc-2']);
    expect(loader.isLoaded()).toBe(true);

    // Repeat toggles (All <-> Legacy <-> v1.2 Live) trigger 0 extra fetches
    expect(await loader.ensure()).toBeNull();
    expect(await loader.ensure()).toBeNull();
    expect(calls).toBe(1);

    // 2. Failed fetch does NOT lock loaded=true and allows clean retry
    let flakyCalls = 0;
    const flakyLoader = mod.createFullHistoryLoader<string[]>(async () => {
      flakyCalls += 1;
      if (flakyCalls === 1) throw new Error('Firestore temporary unavailable');
      return ['recovered'];
    });
    await expect(flakyLoader.ensure()).rejects.toThrow('Firestore temporary unavailable');
    expect(flakyLoader.isLoaded()).toBe(false);
    expect(await flakyLoader.ensure()).toEqual(['recovered']);
    expect(flakyLoader.isLoaded()).toBe(true);
    expect(flakyCalls).toBe(2);
  });

  it('deduplicates overlapping v1.2 Live and full-history settlements & meetings without duplicates', async () => {
    const mod = await loadFirebaseModule();

    const liveSettlements = [
      { settlement_id: 's-new-1', date: '2026-12-31', race_number: 1, kind: 'race', win_all: { profit: 10 } },
    ] as unknown as SettlementDoc[];
    const fullSettlements = [
      { settlement_id: 's-new-1', date: '2026-12-31', race_number: 1, kind: 'race', win_all: { profit: 12 } },
      { settlement_id: 's-old-1', date: '2026-11-28', race_number: 3, kind: 'race', win_all: { profit: -10 } },
    ] as unknown as SettlementDoc[];

    const mergedS = mod.mergeSettlementsById(liveSettlements, fullSettlements);
    expect(mergedS).toHaveLength(2);
    expect(mergedS.map((s) => s.settlement_id)).toEqual(['s-new-1', 's-old-1']);
    expect(mergedS[0].win_all?.profit).toBe(12);

    const liveMeetings = [
      { meeting_id: 'm-new', date: '2026-12-31', display_name: 'Flemington' },
    ] as unknown as MeetingDoc[];
    const fullMeetings = [
      { meeting_id: 'm-new', date: '2026-12-31', display_name: 'Flemington' },
      { meeting_id: 'm-old', date: '2026-11-28', display_name: 'Caulfield' },
    ] as unknown as MeetingDoc[];

    const mergedM = mod.mergeMeetingsById(liveMeetings, fullMeetings);
    expect(mergedM).toHaveLength(2);
    expect(mergedM.map((m) => m.meeting_id)).toEqual(['m-new', 'm-old']);
  });
});
