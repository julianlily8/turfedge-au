import type { RunnerFormStats, ScoredRunner, StatBucket } from './types';

export interface CleanSpeedmap {
  label: string;
  pct: number | null;
  hasData: boolean;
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
    return { label: 'No settling data', pct: null, hasData: false };
  }

  let score: number | null =
    typeof settlingLengths === 'number' && Number.isFinite(settlingLengths) && settlingLengths > 0
      ? settlingLengths
      : null;

  // Fall back to canonical label position only when label itself is valid (never for missing/invalid labels)
  if (score === null) {
    if (low.includes('lead') || low.includes('front')) score = 9;
    else if (low === 'pace' || low.includes('on-pace') || low.includes('on pace')) score = 7;
    else if (low.includes('off pace')) score = 6;
    else if (low.includes('off mid')) score = 3;
    else if (low.includes('mid')) score = 4.5;
    else if (low.includes('back')) score = 2;
  }

  if (score === null) {
    return { label: 'No settling data', pct: null, hasData: false };
  }

  // Full-corpus settling_lengths spans 1..9 (0 values at 10). Map [1, 9] onto inset [6%, 94%]
  // so Leader (8-9) reaches LEAD cleanly and Backmarker (1) never clips the left border.
  const clamped = Math.max(1, Math.min(9, score));
  const pct = 6 + ((clamped - 1) / 8) * 88;
  return { label: raw, pct, hasData: true };
}

export function computeRacePace(activeRunners: ScoredRunner[]): RacePaceLabel {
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
  if (frontCount >= 4 || (leaders >= 2 && frontCount >= 3)) return 'Fast';
  if (frontCount >= 2 || (leaders >= 1 && offPace >= 1) || (frontCount >= 1 && offPace >= 2)) return 'Moderate';
  return 'Slow';
}

export function buildRaLongFormUrl(horsecode?: string | null): string | null {
  const hc = (horsecode || '').trim();
  if (!hc) return null;
  return `https://racingaustralia.horse/InteractiveForm/HorseFullForm.aspx?horsecode=${encodeURIComponent(hc)}`;
}
