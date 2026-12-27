import { initializeApp, getApps } from 'firebase/app';
import {
  getFirestore,
  initializeFirestore,
  persistentLocalCache,
  persistentMultipleTabManager,
  collection,
  getDocs,
  query,
  where,
  orderBy,
  limit,
  Firestore,
} from 'firebase/firestore';
import type { MeetingDoc, RaceDoc, SettlementDoc } from './types';

const firebaseConfig = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY || '',
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN || '',
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID || '',
  storageBucket: import.meta.env.VITE_FIREBASE_STORAGE_BUCKET || '',
  messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID || '',
  appId: import.meta.env.VITE_FIREBASE_APP_ID || '',
};

export const isFirebaseConfigured = Boolean(
  firebaseConfig.apiKey && firebaseConfig.projectId
);

let dbInstance: Firestore | null = null;

export function getDb(): Firestore | null {
  if (!isFirebaseConfigured) return null;
  if (!dbInstance) {
    const app = getApps().length ? getApps()[0] : initializeApp(firebaseConfig);
    try {
      dbInstance = initializeFirestore(app, {
        localCache: persistentLocalCache({
          tabManager: persistentMultipleTabManager(),
        }),
      });
    } catch {
      // Fallback when IndexedDB is unavailable (e.g. private browsing) or Firestore is already initialized
      dbInstance = getFirestore(app);
    }
  }
  return dbInstance;
}

export async function fetchMeetingsByDate(dateStr: string): Promise<MeetingDoc[]> {
  const db = getDb();
  if (!db) return [];
  const q = query(collection(db, 'meetings'), where('date', '==', dateStr));
  const snap = await getDocs(q);
  return snap.docs
    .map((d) => d.data() as MeetingDoc)
    .sort((a, b) => (a.display_name || a.name || '').localeCompare(b.display_name || b.name || ''));
}

export async function fetchRacesByDate(dateStr: string): Promise<RaceDoc[]> {
  const db = getDb();
  if (!db) return [];
  const q = query(collection(db, 'races'), where('date', '==', dateStr));
  const snap = await getDocs(q);
  return snap.docs
    .map((d) => d.data() as RaceDoc)
    .sort(
      (a, b) =>
        (a.meeting_name || '').localeCompare(b.meeting_name || '') ||
        (a.race_number || 0) - (b.race_number || 0)
    );
}

export async function fetchAvailableDates(): Promise<string[]> {
  const db = getDb();
  if (!db) return [];
  const q = query(collection(db, 'meetings'), orderBy('date', 'desc'), limit(600));
  const snap = await getDocs(q);
  const dates = new Set<string>();
  snap.docs.forEach((d) => {
    const dt = (d.data() as MeetingDoc).date;
    if (dt) dates.add(dt);
  });
  return Array.from(dates).sort((a, b) => b.localeCompare(a));
}

export async function fetchSettlements(options?: { minDate?: string }): Promise<SettlementDoc[]> {
  const db = getDb();
  if (!db) return [];
  const minDate = options?.minDate?.trim();
  const q = minDate
    ? query(
        collection(db, 'settlements'),
        where('date', '>=', minDate),
        orderBy('date', 'desc'),
        limit(3000)
      )
    : query(collection(db, 'settlements'), orderBy('date', 'desc'), limit(5000));
  const snap = await getDocs(q);
  return snap.docs
    .map((d) => d.data() as SettlementDoc)
    .sort((a, b) => (b.date || '').localeCompare(a.date || '') || (a.race_number || 0) - (b.race_number || 0));
}

export async function fetchAllMeetingsForAudit(options?: { minDate?: string }): Promise<MeetingDoc[]> {
  const db = getDb();
  if (!db) return [];
  const minDate = options?.minDate?.trim();
  const q = minDate
    ? query(
        collection(db, 'meetings'),
        where('date', '>=', minDate),
        orderBy('date', 'desc'),
        limit(1000)
      )
    : query(collection(db, 'meetings'), orderBy('date', 'desc'), limit(1500));
  const snap = await getDocs(q);
  return snap.docs.map((d) => d.data() as MeetingDoc);
}

export async function fetchAllRacesForAudit(options?: { minDate?: string }): Promise<RaceDoc[]> {
  const db = getDb();
  if (!db) return [];
  const minDate = options?.minDate?.trim();
  const q = minDate
    ? query(
        collection(db, 'races'),
        where('date', '>=', minDate),
        orderBy('date', 'desc'),
        limit(2500)
      )
    : query(collection(db, 'races'), orderBy('date', 'desc'), limit(4000));
  const snap = await getDocs(q);
  return snap.docs.map((d) => d.data() as RaceDoc);
}
