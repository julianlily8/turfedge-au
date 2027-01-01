import type { RecentStart, RunnerFormStats, ScoredRunner, StatBucket } from './types';

export interface CleanSpeedmap {
  label: string;
  pct: number | null;
  /** Normalized 0..1 track position (0 = Backmarker 1, 1 = Leader 9) for pixel-exact calc() edge alignment */
  normT: number | null;
  hasData: boolean;
}

export interface RaceRestrictionPills {
  /** Age restriction micro-pill (e.g. '2YO', '3YO', '3YO+') or null for open-age starts */
  agePill: string | null;
  /** Sex restriction micro-pill (e.g. 'F&M', 'C&G', 'Fillies', 'Mares') or null for open-sex starts */
  sexPill: string | null;
  /** Primary class pill (including regional qualifier such as 'PROV CL1' or raw named feature) */
  classPill: string | null;
  /** Full descriptive label for expanded detail cell */
  detailText: string;
  /** Helpful tooltip explaining BM vs 0-XX rating band, qualifiers, or full custom race name */
  tooltip?: string;
  /** True when rendered from unclassified `class_raw` fallback */
  isRawFallback: boolean;
}

export interface RecentStartClassDisplay {
  /** Compact combined text (e.g. '3YO HCP', 'F&M BM64', '0-55', or truncated class_raw fallback) */
  pillText: string;
  /** Full descriptive label for expanded detail cell */
  detailText: string;
  /** Helpful tooltip explaining BM vs 0-XX rating band, qualifiers, or full custom race name */
  tooltip?: string;
  /** True when rendered from unclassified `class_raw` fallback */
  isRawFallback: boolean;
}

const NAMED_RACE_ACRONYM_RE =
  /^(?:G[123]|LR|RL|BM\d+|CL\d+|R\d+|NSW|VIC|QLD|WA|SA|TAS|ACT|NT|NZ|AUS|QTIS|VOBIS|BOBS|[2345]YO\+?|F&M|C&G|E&G|TAB|WFA|SWP|HCP|MDN|STPL|HDLE|0MWLY|NMW|PROV|MID|CTRY|HWY|RS\d+|PIC)$/;
const NAMED_RACE_MINOR_WORDS = new Set(['OF', 'THE', 'IN', 'ON', 'AT', 'TO', 'FOR', 'AND', 'BY']);

/**
 * Formats unclassified ALL-CAPS named feature races (e.g. `MUDGEE SPRINT`) into clean
 * Title Case (`Mudgee Sprint`) while strictly preserving racing/state acronyms.
 */
export function formatNamedRaceTitleCase(raw: string): string {
  const trimmed = (raw || '').replace(/\s+/g, ' ').trim();
  if (!trimmed) return '';
  return trimmed
    .split(/\s+/)
    .map((word, idx) => {
      const upper = word.toUpperCase();
      if (NAMED_RACE_ACRONYM_RE.test(upper)) return upper;
      if (idx > 0 && NAMED_RACE_MINOR_WORDS.has(upper)) return upper.toLowerCase();
      if (/^[A-Z0-9'’\-]+$/.test(word) && /[A-Z]/.test(word)) {
        return word
          .split(/([-’'])/)
          .map((seg, sIdx, arr) => {
            if (!/^[A-Z]+$/.test(seg)) return seg;
            if (sIdx >= 2 && (arr[sIdx - 1] === "'" || arr[sIdx - 1] === '’')) {
              const prev = arr[sIdx - 2] || '';
              if (/^[ODLM]$/.test(prev)) {
                return seg.charAt(0) + seg.slice(1).toLowerCase();
              }
              return seg.toLowerCase();
            }
            return seg.charAt(0) + seg.slice(1).toLowerCase();
          })
          .join('');
      }
      return word;
    })
    .join(' ');
}

export type JumpsBadgeType = 'HURDLE' | 'STEEPLE' | 'JUMPS';

/**
 * Detects genuine jumps starts (`HDLE`/`HURDLE` -> `HURDLE`, `STPL`/`STEEPLE` -> `STEEPLE`)
 * using strict word boundaries so flat races are never misclassified.
 */
export function detectJumpsBadge(st: Pick<RecentStart, 'class_code' | 'class_label' | 'class_raw'>): JumpsBadgeType | null {
  const hay = [st.class_code, st.class_label, st.class_raw].filter(Boolean).join(' ');
  if (!hay) return null;
  if (/\b(?:STPL|STEEPLE|STEEPLECHASE)\b/i.test(hay)) return 'STEEPLE';
  if (/\b(?:HDLE|HURDLE)\b/i.test(hay)) return 'HURDLE';
  if (/\bJUMPS?\b/i.test(hay)) return 'JUMPS';
  return null;
}

const AGE_TOKEN_RE = /(?<![A-Za-z0-9])(2YO\s*&\s*3YO|2\s*&\s*3YO|[2345]YO\+?|2Y|3Y|4Y|5Y)(?![A-Za-z0-9])/i;
const SEX_TOKEN_RE = /\b(F\s*&\s*M|C\s*&\s*G|E\s*&\s*G|FILLIES|MARES|COLTS|GELDINGS)\b/i;

function normalizeAgeToken(raw?: string | null): string | null {
  const s = (raw || '').trim();
  if (!s) return null;
  const compact = s.replace(/\s+/g, '').toUpperCase();
  if (compact === '2YO&3YO' || compact === '2&3YO') return '2&3YO';
  if (/^[2345]Y$/.test(compact)) return `${compact}O`;
  if (/^[2345]YO\+?$/.test(compact)) return compact;
  return s;
}

function normalizeSexToken(raw?: string | null): string | null {
  const s = (raw || '').trim();
  if (!s) return null;
  const compact = s.replace(/\s+/g, '').toUpperCase();
  if (compact === 'F&M') return 'F&M';
  if (compact === 'C&G') return 'C&G';
  if (compact === 'E&G') return 'E&G';
  if (compact === 'FILLIES') return 'Fillies';
  if (compact === 'MARES') return 'Mares';
  if (compact === 'COLTS') return 'Colts';
  if (compact === 'GELDINGS') return 'Geldings';
  return s;
}

function stripTokenOnce(text: string, re: RegExp): { stripped: string; matched: string | null } {
  const m = text.match(re);
  if (!m) return { stripped: text, matched: null };
  const stripped = text
    .replace(re, ' ')
    .replace(/\s+/g, ' ')
    .replace(/^[-·/\s]+|[-·/\s]+$/g, '')
    .trim();
  return { stripped, matched: m[1] };
}

function buildClassTooltip(
  combinedLabel: string,
  rawName: string,
  isRawFallback: boolean
): string | undefined {
  const tooltipBits: string[] = [];
  if (isRawFallback && rawName) {
    tooltipBits.push(`Named race: ${rawName}`);
  } else if (rawName && rawName.toLowerCase() !== combinedLabel.toLowerCase()) {
    tooltipBits.push(`Official condition: ${rawName}`);
  }
  const bandMatch = combinedLabel.match(/\b0-(\d{2})\b/);
  const bmMatch = combinedLabel.match(/\bBM(\d{2,3})\b/i);
  if (bandMatch) {
    tooltipBits.push(
      `0-${bandMatch[1]}: Max-rating band (horses rated ${bandMatch[1]} or below) — distinct from BM${bandMatch[1]} which has no upper cap.`
    );
  } else if (bmMatch) {
    tooltipBits.push(
      `BM${bmMatch[1]}: Benchmark ${bmMatch[1]} handicap (higher-rated horses may still enter with extra weight — unlike 0-${bmMatch[1]} max-rating bands).`
    );
  } else if (/\bRL\b/.test(combinedLabel)) {
    tooltipBits.push(
      'RL: Restricted Listed race (distinct from open Listed / LR black-type races).'
    );
  } else if (/\b(?:LR|Listed)\b/i.test(combinedLabel)) {
    tooltipBits.push(
      'Listed (LR): Open Listed black-type race (one tier below Group 3 — distinct from Restricted Listed / RL).'
    );
  } else if (/\bWESTSPEED\s+PLAT\b/i.test(combinedLabel)) {
    tooltipBits.push(
      'Westspeed Platinum: WA restricted-scheme race for Westspeed Platinum-nominated horses.'
    );
  } else if (/\b0MWLY\b/i.test(combinedLabel)) {
    tooltipBits.push(
      '0MWLY: No Metropolitan Wins in the Last Year (WA restricted-class race).'
    );
  }
  return tooltipBits.length > 0 ? tooltipBits.join(' · ') : undefined;
}

/**
 * Splits a recent start's race restriction & class tokens into separate, deduplicated pills
 * in Australian reading order: `[age]` -> `[sex]` -> `[class]` (e.g. `[3YO]` `[F&M]` `[BM62]`).
 * - Open-age / open-sex starts return `agePill: null` / `sexPill: null` (zero blank pills).
 * - Deduplicates legacy `class_label` rows (e.g. `F&M BM62` -> `sexPill: 'F&M'`, `classPill: 'BM62'`).
 * - Regional qualifiers (`MID`, `PROV`, `CTRY`, `HWY`) remain attached to `classPill` (e.g. `PROV CL1`).
 * - Ungraded named cups/features (`class_raw` only) are preserved honestly without fabricating grades.
 */
export function buildRaceRestrictionPills(st: RecentStart): RaceRestrictionPills | null {
  const cleanSpaceBand = (s: string) => s.replace(/\b0\s*-\s*(\d{2})\b/g, '0-$1').replace(/\s+/g, ' ').trim();
  const code = cleanSpaceBand(st.class_code || '');
  let agePill = normalizeAgeToken(st.age_restriction);
  let sexPill = normalizeSexToken(st.sex_restriction);
  const quals = Array.isArray(st.qualifiers) ? st.qualifiers.filter(Boolean) : [];
  const rawName = (st.class_raw || '').trim();
  const legacy = cleanSpaceBand(st.class_label || '');

  let classPill: string | null = null;
  let detailText = '';
  let isRawFallback = false;

  const extractAndStripFromCore = (input: string): string => {
    let working = input;
    const ageRes = stripTokenOnce(working, AGE_TOKEN_RE);
    if (ageRes.matched) {
      if (!agePill) {
        if (ageRes.stripped.length > 0) {
          agePill = normalizeAgeToken(ageRes.matched);
          working = ageRes.stripped;
        }
      } else {
        working = ageRes.stripped;
      }
    }
    const sexRes = stripTokenOnce(working, SEX_TOKEN_RE);
    if (sexRes.matched) {
      if (!sexPill) {
        if (sexRes.stripped.length > 0) {
          sexPill = normalizeSexToken(sexRes.matched);
          working = sexRes.stripped;
        }
      } else {
        working = sexRes.stripped;
      }
    }
    return working.trim();
  };

  if (code) {
    const regionQ = quals.find((q) => q === 'MID' || q === 'PROV' || q === 'CTRY' || q === 'HWY');
    const coreClass = extractAndStripFromCore(code);
    const classParts = [regionQ, coreClass].filter(Boolean);
    classPill = classParts.length > 0 ? classParts.join(' ') : null;
    const combined = [agePill, sexPill, classPill].filter(Boolean).join(' ');
    const extraQuals = quals.filter((q) => q !== regionQ);
    detailText = extraQuals.length > 0 ? `${combined} (${extraQuals.join(', ')})` : combined;
  } else if (legacy) {
    const coreClass = extractAndStripFromCore(legacy);
    classPill = coreClass || null;
    detailText = [agePill, sexPill, classPill].filter(Boolean).join(' ');
  } else if (rawName) {
    isRawFallback = true;
    // Strip only already-structured age/sex tokens to avoid double-printing; never fabricate grades
    let displayRaw = rawName;
    if (agePill) {
      const strippedAge = stripTokenOnce(displayRaw, AGE_TOKEN_RE).stripped;
      if (strippedAge) displayRaw = strippedAge;
    }
    if (sexPill) {
      const strippedSex = stripTokenOnce(displayRaw, SEX_TOKEN_RE).stripped;
      if (strippedSex) displayRaw = strippedSex;
    }
    const titled = formatNamedRaceTitleCase(displayRaw);
    classPill = titled.length > 20 ? `${titled.slice(0, 19).trimEnd()}…` : titled;
    detailText = rawName;
  } else if (agePill || sexPill) {
    detailText = [agePill, sexPill].filter(Boolean).join(' ');
  } else {
    return null;
  }

  const combinedForTooltip = [agePill, sexPill, classPill].filter(Boolean).join(' ');
  const tooltip = buildClassTooltip(combinedForTooltip, rawName, isRawFallback);

  return {
    agePill,
    sexPill,
    classPill,
    detailText,
    tooltip,
    isRawFallback,
  };
}

/**
 * Formats structured class/age/sex/qualifier fields (and normalizes legacy `class_label` rows)
 * consistently across Desktop & Mobile Recent Starts.
 * Never collapses `0-55` into `BM55` — explains the distinction cleanly via tooltip.
 */
export function formatRecentStartClassDisplay(st: RecentStart): RecentStartClassDisplay | null {
  const pills = buildRaceRestrictionPills(st);
  if (!pills) return null;
  const pillText = [pills.agePill, pills.sexPill, pills.classPill].filter(Boolean).join(' ');
  return {
    pillText,
    detailText: pills.detailText,
    tooltip: pills.tooltip,
    isRawFallback: pills.isRawFallback,
  };
}

export type RacePaceLabel = 'Fast' | 'Moderate' | 'Slow' | '—';

const AU_VENUE_NAME_MAP: Record<string, string> = {
  SANH: 'Sandown Hillside',
  SANL: 'Sandown Lakeside',
  FLEM: 'Flemington',
  CAUL: 'Caulfield',
  MV: 'Moonee Valley',
  CRAN: 'Cranbourne',
  PAKM: 'Pakenham',
  PAKS: 'Pakenham Synthetic',
  YVL: 'Yarra Valley',
  BDGO: 'Bendigo',
  BRAT: 'Ballarat',
  BRTS: 'Ballarat Synthetic',
  GEEL: 'Geelong',
  MORN: 'Mornington',
  SEYM: 'Seymour',
  SALE: 'Sale',
  WANG: 'Wangaratta',
  WNBL: 'Warrnambool',
  RAND: 'Royal Randwick',
  RHIL: 'Rosehill Gardens',
  CANT: 'Canterbury Park',
  KENS: 'Kensington',
  'W FM': 'Warwick Farm',
  WFM: 'Warwick Farm',
  GOSF: 'Gosford',
  GOUL: 'Goulburn',
  NCLE: 'Newcastle',
  'K GR': 'Kembla Grange',
  KGR: 'Kembla Grange',
  HAWK: 'Hawkesbury',
  WYNG: 'Wyong',
  SCNE: 'Scone',
  MWBK: 'Muswellbrook',
  NOWR: 'Nowra',
  'E FM': 'Eagle Farm',
  EFM: 'Eagle Farm',
  DOOM: 'Doomben',
  IPSW: 'Ipswich',
  SCST: 'Sunshine Coast',
  GCST: 'Gold Coast',
  TWBA: 'Toowoomba',
  MORP: 'Morphettville',
  MRPK: 'Morphettville Parks',
  MUBR: 'Murray Bridge',
  GAWL: 'Gawler',
  ASCT: 'Ascot',
  BLMT: 'Belmont Park',
  PINJ: 'Pinjarra Park',
  GERA: 'Geraldton',
  LAUN: 'Launceston',
  HOBT: 'Hobart',
  CANB: 'Canberra',
};

export function expandVenueCode(code?: string | null): string {
  const cleaned = (code || '').trim();
  if (!cleaned) return '';
  return AU_VENUE_NAME_MAP[cleaned.toUpperCase()] || cleaned;
}

export function formatOrdinalPosition(pos?: number | null): string {
  if (pos === undefined || pos === null || !Number.isFinite(pos) || pos <= 0) return '';
  const n = Math.trunc(pos);
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`;
  if (n % 10 === 1) return `${n}st`;
  if (n % 10 === 2) return `${n}nd`;
  if (n % 10 === 3) return `${n}rd`;
  return `${n}th`;
}

export function formatSexLabel(sex?: string | null, age?: number | null): string {
  const s = (sex || '').trim().toUpperCase();
  if (!s) return '';
  if (s === 'F' || s === 'FILLY') return age && age >= 4 ? 'Mare' : 'Filly';
  if (s === 'M' || s === 'MARE') return 'Mare';
  if (s === 'G' || s === 'GELDING') return 'Gelding';
  if (s === 'C' || s === 'COLT') return age && age >= 4 ? 'Horse' : 'Colt';
  if (s === 'H' || s === 'HORSE' || s === 'ENTIRE') return 'Horse';
  if (s === 'R' || s === 'RIG') return 'Rig';
  return s[0] + s.slice(1).toLowerCase();
}

export function buildBioSummary(runner: ScoredRunner): string {
  const parts: string[] = [];
  if (typeof runner.age === 'number' && runner.age > 0) {
    parts.push(`${runner.age}yo`);
  }
  if (runner.colour && runner.colour.trim()) {
    parts.push(runner.colour.trim());
  }
  const sexLbl = formatSexLabel(runner.sex, runner.age);
  if (sexLbl) {
    parts.push(sexLbl);
  }
  if (parts.length > 0) return parts.join(' ');
  return runner.breeding?.trim() || '—';
}

export function formatStatBucket(bucket?: StatBucket | null): string {
  if (!bucket || typeof bucket !== 'object') return '—';
  const s = Number(bucket.number_of_starts ?? 0);
  const w = Number(bucket.number_of_wins ?? 0);
  const sec = Number(bucket.number_of_seconds ?? 0);
  const thd = Number(bucket.number_of_thirds ?? 0);
  if (!Number.isFinite(s) || s < 0) return '—';
  return `${s}: ${w}-${sec}-${thd}`;
}

export function formatFormStatValue(raw?: string | null): string {
  if (!raw || typeof raw !== 'string') return '—';
  const m = raw.trim().match(/^(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)$/);
  if (!m) return raw.trim() || '—';
  return `${m[1]}: ${m[2]}-${m[3]}-${m[4]}`;
}

export interface CareerSummaryMetrics {
  careerText: string;
  starts: number | null;
  wins: number | null;
  places: number | null;
  winPctText: string;
  placePctText: string;
  prizeMoneyText: string;
  avgPrizeText: string;
}

export function computeCareerSummary(runner: ScoredRunner): CareerSummaryMetrics {
  let starts: number | null = null;
  let wins: number | null = null;
  let places: number | null = null;
  let careerText = '—';

  const rawCareer = runner.form_stats?.career;
  const cm = typeof rawCareer === 'string' ? rawCareer.trim().match(/^(\d+)\s*:\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)$/) : null;
  if (cm) {
    starts = Number(cm[1]);
    wins = Number(cm[2]);
    const secs = Number(cm[3]);
    const thds = Number(cm[4]);
    places = wins + secs + thds;
    careerText = `${starts}: ${wins}-${secs}-${thds}`;
  } else {
    // Graceful backward compatibility for older docs without form_stats
    const l20 = String(runner.last_twenty_starts || '');
    const digits = l20.replace(/[^0-9]/g, '');
    const cs = typeof runner.career_starts === 'number' && runner.career_starts >= 0 ? runner.career_starts : null;
    if (cs === 0 || (runner.is_debutant && digits.length === 0)) {
      starts = 0;
      wins = 0;
      places = 0;
      careerText = '0: 0-0-0';
    } else if (digits.length > 0 && (cs === null || cs === digits.length)) {
      starts = digits.length;
      wins = (digits.match(/1/g) || []).length;
      const secs = (digits.match(/2/g) || []).length;
      const thds = (digits.match(/3/g) || []).length;
      places = wins + secs + thds;
      careerText = `${starts}: ${wins}-${secs}-${thds}`;
    } else if (cs !== null) {
      starts = cs;
      careerText = `${cs} starts`;
    }
  }

  const winPctText =
    starts !== null && starts > 0 && wins !== null ? `${Math.round((wins / starts) * 100)}%` : '—';
  const placePctText =
    starts !== null && starts > 0 && places !== null ? `${Math.round((places / starts) * 100)}%` : '—';

  const pm = typeof runner.prize_money === 'number' && Number.isFinite(runner.prize_money) && runner.prize_money > 0
    ? runner.prize_money
    : null;
  const prizeMoneyText = pm !== null ? `$${Math.round(pm).toLocaleString('en-AU')}` : '—';
  const avgPrizeText =
    pm !== null && starts !== null && starts > 0
      ? `$${Math.round(pm / starts).toLocaleString('en-AU')}`
      : '—';

  return {
    careerText,
    starts,
    wins,
    places,
    winPctText,
    placePctText,
    prizeMoneyText,
    avgPrizeText,
  };
}

export function inferPrepRunNumber(runner: ScoredRunner, daysSinceLastRace: number | null): number | null {
  if (runner.is_debutant) return 1;
  if (daysSinceLastRace !== null && daysSinceLastRace >= 42) return 1;
  const raw = String(runner.last_twenty_starts || '').trim();
  if (!raw) return null;
  const lastX = raw.toLowerCase().lastIndexOf('x');
  if (lastX >= 0) {
    const afterX = raw.slice(lastX + 1).replace(/[^0-9]/g, '');
    return afterX.length + 1;
  }
  const digits = raw.replace(/[^0-9]/g, '');
  if (digits.length === 0) return null;
  return digits.length + 1;
}

export function getActiveConditionStatKey(trackCondition?: string | null): keyof RunnerFormStats | null {
  const c = (trackCondition || '').toLowerCase();
  if (!c) return null;
  if (c.includes('heavy')) return 'heavy';
  if (c.includes('soft')) return 'soft';
  if (c.includes('firm')) return 'firm';
  if (c.includes('synth') || c.includes('poly')) return 'synthetic';
  if (c.includes('good')) return 'good';
  return null;
}

export function cleanSpeedmapData(
  label?: string | null,
  settlingLengths?: number | null
): CleanSpeedmap {
  const raw = (label || '').trim();
  const low = raw.toLowerCase();
  if (!raw || low.includes('invalid') || low === 'unknown' || low === 'none' || low === 'tba') {
    return { label: 'No settling data', pct: null, normT: null, hasData: false };
  }

  let score: number | null =
    typeof settlingLengths === 'number' && Number.isFinite(settlingLengths) && settlingLengths > 0
      ? settlingLengths
      : null;

  // Fall back to canonical label position aligned to 5-col grid (Back=1, Off Mid=3, Midfield=5, Off Pace=7, Lead=9)
  if (score === null) {
    if (low.includes('lead') || low.includes('front')) score = 9;
    else if (low === 'pace' || low.includes('on-pace') || low.includes('on pace')) score = 7;
    else if (low.includes('off pace')) score = 7;
    else if (low.includes('off mid')) score = 3;
    else if (low.includes('mid')) score = 5;
    else if (low.includes('back')) score = 1;
  }

  if (score === null) {
    return { label: 'No settling data', pct: null, normT: null, hasData: false };
  }

  // Full-corpus settling_lengths spans 1..9 (0 values at 10).
  // `normT` in [0, 1] powers pixel-exact `calc(6px + (100% - 12px) * normT)` alignment across mobile & desktop.
  const clamped = Math.max(1, Math.min(9, score));
  const normT = (clamped - 1) / 8;
  const pct = 6 + normT * 88;
  return { label: raw, pct, normT, hasData: true };
}

/**
 * Computes runner speedmap positions for a race and softly separates identical quantized dots
 * (e.g. 4 runners tied at `settling_lengths=5.0`) ONLY when backed by real recent `pos_800m`/`pos_400m`
 * in-running telemetry. Never invents order for runners lacking real in-running data.
 */
export function computeRaceSpeedmapPositions(activeRunners: ScoredRunner[]): Map<number, CleanSpeedmap> {
  const result = new Map<number, CleanSpeedmap>();
  const buckets = new Map<string, ScoredRunner[]>();

  for (const r of activeRunners) {
    const base = cleanSpeedmapData(r.speedmap_label, r.settling_lengths);
    result.set(r.runner_number, base);
    if (base.hasData && base.normT !== null && typeof r.settling_lengths === 'number' && r.settling_lengths > 0) {
      const key = r.settling_lengths.toFixed(1);
      const arr = buckets.get(key) || [];
      arr.push(r);
      buckets.set(key, arr);
    }
  }

  const avgEarlyFrac = (runner: ScoredRunner): number | null => {
    const hist = Array.isArray(runner.recent_history) ? runner.recent_history : [];
    const fracs: number[] = [];
    for (const h of hist) {
      if (h.type !== 'race') continue;
      const p = h.pos_800m ?? h.pos_400m;
      const fs = h.field_size;
      if (typeof p === 'number' && p > 0) {
        const denom = typeof fs === 'number' && fs >= p ? fs : Math.max(p, 10);
        fracs.push((p - 1) / Math.max(1, denom - 1));
      }
      if (fracs.length >= 3) break;
    }
    if (fracs.length === 0) return null;
    return fracs.reduce((a, b) => a + b, 0) / fracs.length;
  };

  for (const tied of buckets.values()) {
    if (tied.length < 2) continue;
    const withData = tied
      .map((r) => ({ runner: r, frac: avgEarlyFrac(r) }))
      .filter((x): x is { runner: ScoredRunner; frac: number } => x.frac !== null);
    if (withData.length < 2) continue;

    // Lower avgEarlyFrac = closer to lead -> slightly further right (higher normT)
    const minF = Math.min(...withData.map((x) => x.frac));
    const maxF = Math.max(...withData.map((x) => x.frac));
    if (maxF - minF < 0.05) continue;

    for (const { runner, frac } of withData) {
      const cur = result.get(runner.runner_number);
      if (!cur || cur.normT === null) continue;
      // Bounded nudge within [-0.032, +0.032] (strictly < 1/4 of a single 1..9 Ladbrokes integer step)
      const centered = 0.5 - (frac - minF) / (maxF - minF); // +0.5 = earliest settler, -0.5 = latest
      const nudgedT = Math.max(0, Math.min(1, cur.normT + centered * 0.064));
      result.set(runner.runner_number, {
        ...cur,
        normT: nudgedT,
        pct: 6 + nudgedT * 88,
      });
    }
  }

  return result;
}

export function computeRacePace(activeRunners: ScoredRunner[], distanceM?: number): RacePaceLabel {
  const mapped = activeRunners
    .filter((r) => !r.is_scratched)
    .map((r) => ({
      runner: r,
      sm: cleanSpeedmapData(r.speedmap_label, r.settling_lengths),
    }))
    .filter((x) => x.sm.hasData);

  if (mapped.length < 3) return '—';

  let leaders = 0;
  let onPace = 0;
  let offPace = 0;
  for (const { runner, sm } of mapped) {
    const low = sm.label.toLowerCase();
    const sl = typeof runner.settling_lengths === 'number' ? runner.settling_lengths : null;
    if (low.includes('lead') || low.includes('front') || (sl !== null && sl >= 8)) {
      leaders += 1;
    } else if (low === 'pace' || low.includes('on-pace') || low.includes('on pace') || (sl !== null && sl >= 7)) {
      onPace += 1;
    } else if (low.includes('off pace') || (sl !== null && sl >= 6)) {
      offPace += 1;
    }
  }

  const frontCount = leaders + onPace;
  // Staying races (>= 2000m) naturally run slower early than sprints unless 3+ leaders or 5+ forward horses push
  if (typeof distanceM === 'number' && distanceM >= 2000) {
    if (frontCount >= 5 || (leaders >= 3 && frontCount >= 4)) return 'Fast';
    if (frontCount >= 2 || (leaders >= 1 && offPace >= 2)) return 'Moderate';
    return 'Slow';
  }
  if (frontCount >= 4 || (leaders >= 2 && frontCount >= 3)) return 'Fast';
  if (frontCount >= 2 || (leaders >= 1 && offPace >= 1) || (frontCount >= 1 && offPace >= 2)) return 'Moderate';
  return 'Slow';
}

export function buildRaLongFormUrl(horsecode?: string | null): string | null {
  const hc = (horsecode || '').trim();
  if (!hc) return null;
  return `https://racingaustralia.horse/InteractiveForm/HorseFullForm.aspx?horsecode=${encodeURIComponent(hc)}`;
}
