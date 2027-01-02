import type { AuditFactor, ScoredRunner, WinSelection } from './types';
import type { ModelVersionView } from './profitability';
import type { RunnerNoVigEdge } from './modelMetrics';
import { AU_RISA_TRACK_CODES } from './auVenues';

/** Plain-English display names for bet categories across Formline */
export const PLAIN_CATEGORY_LABELS: Record<string, string> = {
  win_all: 'Top Picks',
  win_overlay: 'Legacy Overlays',
  place_all: 'Place',
  each_way: 'Each-Way',
  quinella: 'Quinella',
  exacta: 'Exacta',
  trifecta: 'Trifecta',
  first4: 'First 4',
  quaddie: 'Quaddie',
  early_quaddie: 'Early Quaddie',
  running_double: 'Running Double',
};

export const PLAIN_SHORT_TAGS: Record<string, string> = {
  win_all: 'Top Pick',
  win_overlay: 'Legacy Ov.',
  place_all: 'Place',
  each_way: 'EW',
  quinella: 'Quin',
  exacta: 'Exacta',
  trifecta: 'Trifecta',
  first4: 'First 4',
  quaddie: 'Quaddie',
  early_quaddie: 'Early Q',
  running_double: 'R. Double',
};

export const VERSION_HISTORY_OPTIONS: {
  key: ModelVersionView;
  label: string;
  description: string;
}[] = [
  { key: 'v2.0', label: 'v2.0 Live', description: 'Live v2.0 model (from 1 Jan)' },
  { key: 'v1.2', label: 'v1.2 Archive', description: 'Archived v1.2 (23 Dec – 31 Dec)' },
  { key: 'v1.0', label: 'Legacy', description: 'Original v1.0 baseline' },
  { key: 'v1.1', label: 'v1.1 Archive', description: '6 Dec – 21 Dec ratings' },
  { key: 'all', label: 'All', description: 'Combined full history' },
];

export function formatVersionBadge(version: 'v1.0' | 'v1.1' | 'v1.2' | 'v2.0'): string {
  if (version === 'v2.0') return 'v2.0 Live';
  if (version === 'v1.2') return 'v1.2 Archive';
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
    .replace(/\s*\.?\s*\(([^()]+)\)/g, ', $1')
    .replace(/\s+,/g, ',')
    .replace(/\s*,\s*,+/g, ',')
    .replace(/^,\s*/, '')
    .replace(/\.+$/, '')
    .trim();
}

const INTL_AND_SHORT_GOING_MAP: Record<string, string> = {
  // Synthetic / All-Weather
  SYN: 'Synthetic',
  SYNTH: 'Synthetic',
  AW: 'All-Weather',
  PSF: 'All-Weather (PSF)',
  STAND: 'Standard',
  // International turf & dirt/AW
  GF: 'Good to Firm',
  GS: 'Good to Soft',
  GY: 'Good to Yielding',
  YS: 'Yielding to Soft',
  G: 'Good',
  GD: 'Good',
  F: 'Firm',
  FM: 'Firm',
  HD: 'Hard',
  Y: 'Yielding',
  YL: 'Yielding',
  YLD: 'Yielding',
  S: 'Soft',
  SF: 'Soft',
  SFT: 'Soft',
  H: 'Heavy',
  HY: 'Heavy',
  HVY: 'Heavy',
  FT: 'Fast',
  WF: 'Wet Fast',
  WS: 'Wet Slow',
  SL: 'Slow',
  SY: 'Sloppy',
  MY: 'Muddy',
  FZ: 'Frozen',
};

const FRENCH_GOING_MAP: Record<string, string> = {
  bon: 'Bon',
  'bon souple': 'Bon Souple',
  souple: 'Souple',
  'très souple': 'Très Souple',
  'tres souple': 'Très Souple',
  collant: 'Collant',
  lourd: 'Lourd',
  'très lourd': 'Très Lourd',
  'tres lourd': 'Très Lourd',
};

const AU_LETTER_PREFIX_MAP: Record<string, { label: string; min: number; max: number }> = {
  F: { label: 'Firm', min: 1, max: 2 },
  G: { label: 'Good', min: 3, max: 4 },
  S: { label: 'Soft', min: 5, max: 7 },
  H: { label: 'Heavy', min: 8, max: 10 },
};

/**
 * Expands AU, NZ, and International track-condition abbreviations cleanly without ever guessing
 * AU numeric grades for overseas surfaces. Unrecognised codes pass through verbatim.
 */
export function formatTrackCondition(raw?: string): string {
  const s = flattenParentheses(raw);
  if (!s) return 'Track TBC';

  const compact = s.replace(/\s+/g, ' ').trim();
  const upper = compact.toUpperCase();

  // 1. AU/NZ single-letter + numeric rating: F1-F2, G3-G4, S5-S7, H8-H10 (optional space)
  const shortNum = upper.match(/^([FGSH])\s*(\d{1,2})$/);
  if (shortNum) {
    const info = AU_LETTER_PREFIX_MAP[shortNum[1]];
    const num = Number(shortNum[2]);
    if (info && num >= info.min && num <= info.max) {
      return `${info.label} ${num}`;
    }
  }

  // 2. Exact international / synthetic shorthand lookup (case-insensitive)
  if (INTL_AND_SHORT_GOING_MAP[upper]) {
    return INTL_AND_SHORT_GOING_MAP[upper];
  }

  // 3. Synthetic with optional trailing zero/number (e.g. "SYN 0", "SYNTH 0")
  if (/^SYNTH?(?:\s+0)?$/i.test(compact)) {
    return 'Synthetic';
  }

  // 4. Glued word + number (e.g. "Good4" -> "Good 4", "Soft5" -> "Soft 5", "Dead4" -> "Dead 4", "Slow6" -> "Slow 6")
  const wordNum = compact.match(/^(Firm|Good|Soft|Heavy|Dead|Slow)\s*(\d{1,2})$/i);
  if (wordNum) {
    const label = wordNum[1][0].toUpperCase() + wordNum[1].slice(1).toLowerCase();
    return `${label} ${wordNum[2]}`;
  }

  // 5. AU legacy single-word terms (Fast, Dead, Slow, Firm, Good, Soft, Heavy, Synthetic)
  const legacyWord = compact.match(/^(Fast|Dead|Slow|Firm|Good|Soft|Heavy|Synthetic|Yielding|Sloppy|Muddy|Frozen|Standard|Hard)$/i);
  if (legacyWord) {
    return legacyWord[1][0].toUpperCase() + legacyWord[1].slice(1).toLowerCase();
  }

  // 6. French going terms (preserve diacritics & clean title casing)
  const frenchMatch = FRENCH_GOING_MAP[compact.toLowerCase()];
  if (frenchMatch) {
    return frenchMatch;
  }

  // 7. Generic fallback for any other glued Alpha+Num or pass-through verbatim
  return compact.replace(/^([A-Za-z]{3,})(\d+)$/, '$1 $2');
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
  if (combined.includes('no_qualifying_overlay') || combined.includes('no edge') || combined.includes('no overlay')) {
    return 'No lean · Watch';
  }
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
  // #7 currently scores finishing-position & beaten-margin form (not raw FS% sectionals)
  adjusted_sectionals: 'Recent Form & Margin Speed',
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
  trainer_form: 'Jockey–Trainer Combo',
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
 * "Track shift (Wet -> Dry) reset at R3; From 6 race(s): Pace=Neutral (2 on-pace / 1 closers), Rail/Draw=Inside (3 inside / 0 wide)."
 * into clean, human-readable Australian racing English.
 */
export function formatPlainBiasSummary(
  raw?: string | null,
  options: { isComplete?: boolean } = {}
): string {
  let s = (raw || '').replace(/\s+/g, ' ').trim();
  if (!s) return '';

  // Combined clean phrasing: "Track shift (Wet -> Dry) reset at R3; From 6 race(s):" -> "Dried out at R3 (6 races on new rating):"
  s = s
    .replace(
      /Track\s+shift\s*\(\s*Wet\s*(?:->|→)\s*Dry\s*\)\s*reset\s+at\s+(R\d+)\s*[;·.,]?\s*From\s+(\d+)\s+race\(s\)\s*:/gi,
      (_, rTag, n) => `Dried out at ${rTag} (${n} ${Number(n) === 1 ? 'race' : 'races'} on new rating):`
    )
    .replace(
      /Track\s+shift\s*\(\s*Dry\s*(?:->|→)\s*Wet\s*\)\s*reset\s+at\s+(R\d+)\s*[;·.,]?\s*From\s+(\d+)\s+race\(s\)\s*:/gi,
      (_, rTag, n) => `Softened at ${rTag} (${n} ${Number(n) === 1 ? 'race' : 'races'} on new rating):`
    )
    .replace(
      /Track\s+shift\s*\(\s*Wet\s*(?:->|→)\s*Dry\s*\)\s*reset\s+at\s+(R\d+)\s*[;·.,]?/gi,
      'Dried out at $1:'
    )
    .replace(
      /Track\s+shift\s*\(\s*Dry\s*(?:->|→)\s*Wet\s*\)\s*reset\s+at\s+(R\d+)\s*[;·.,]?/gi,
      'Softened at $1:'
    )
    .replace(/\bWet\s*(?:->|→)\s*Dry\b/gi, 'Wet to dry')
    .replace(/\bDry\s*(?:->|→)\s*Wet\b/gi, 'Dry to wet')
    .replace(/\s*->\s*/g, ' to ');

  // Normalize standalone "From N race(s):"
  s = s.replace(/\bFrom\s+(\d+)\s+race\(s\)\s*:/gi, (_, n) =>
    Number(n) === 1 ? 'After 1 race:' : `After ${n} races:`
  );

  // Translate Pace= and Rail/Draw= key-value syntax
  const evenPacePhrase = options.isComplete ? 'Even pace' : 'Even pace so far';
  s = s
    .replace(
      /\bPace\s*=\s*Neutral\s*\(\s*0\s+on-?pace\s*[,/]\s*0\s+closers?\s*\)/gi,
      `${evenPacePhrase} (midfield/mixed winners)`
    )
    .replace(/\bPace\s*=\s*Neutral\b/gi, evenPacePhrase)
    .replace(/\bPace\s*=\s*(?:On-?Pace|Leaders?|Front)\b/gi, 'On-pace runners favoured')
    .replace(/\bPace\s*=\s*(?:Closers?|Backmarkers?|Swoopers?)\b/gi, 'Backmarkers favoured')
    .replace(
      /\bRail\/Draw\s*=\s*Neutral\s*\(\s*0\s+inside\s*[,/]\s*0\s+wide\s*\)/gi,
      'Even barrier draw'
    )
    .replace(/\bRail\/Draw\s*=\s*Inside\b/gi, 'Inside barriers favoured')
    .replace(/\bRail\/Draw\s*=\s*(?:Outside|Wide)\b/gi, 'Wide barriers favoured')
    .replace(/\bRail\/Draw\s*=\s*Neutral\b/gi, 'Even barrier draw')
    .replace(/\bDraw\s*=\s*Inside\b/gi, 'Inside barriers favoured')
    .replace(/\bDraw\s*=\s*(?:Outside|Wide)\b/gi, 'Wide barriers favoured')
    .replace(/\bDraw\s*=\s*Neutral\b/gi, 'Even barrier draw')
    .replace(/\s*\|\s*/g, ' · ')
    .replace(/,\s*(Inside barriers favoured|Wide barriers favoured|Even barrier draw)/g, ' · $1')
    .replace(/\s*\/\s*(\d+\s+(?:closers?|backmarkers?|wide|outside|inside|on-pace))/gi, ', $1');

  s = fixSingularPlural(s);
  return s
    .replace(/:\s*;/g, ':')
    .replace(/;\s*/g, ' · ')
    .replace(/\s+\)/g, ')')
    .replace(/\s+/g, ' ')
    .trim();
}

function formatWinsPlacesText(w: number, p: number): string {
  const wStr = `${w} ${w === 1 ? 'win' : 'wins'}`;
  const pStr = `${p} ${p === 1 ? 'placing' : 'placings'}`;
  return `${wStr}, ${pStr}`;
}

function formatThousands(n: number): string {
  return n.toLocaleString('en-AU');
}

export const AU_TRACK_CODE_NAMES: Record<string, string> = {
  // QLD
  DEAG: 'Deagon', DOOM: 'Doomben', 'E FM': 'Eagle Farm', EFM: 'Eagle Farm',
  GCST: 'Gold Coast', GCPT: 'Gold Coast Poly', SCSI: 'Sunshine Coast', SCST: 'Sunshine Coast',
  SCPT: 'Sunshine Coast Poly', IPSW: 'Ipswich', TWBA: 'Toowoomba', TWBI: 'Toowoomba',
  WARW: 'Warwick', BDST: 'Beaudesert', DALB: 'Dalby', GATT: 'Gatton', KCOY: 'Kilcoy',
  ROCK: 'Rockhampton', MKAY: 'Mackay', TOWN: 'Townsville', CRNS: 'Cairns', ROMA: 'Roma',
  GOON: 'Goondiwindi', GYMP: 'Gympie', BBRG: 'Bundaberg', EMER: 'Emerald', BARC: 'Barcaldine',
  CHAR: 'Charleville', CHIN: 'Chinchilla', CLER: 'Clermont', CUNN: 'Cunnamulla', ESK: 'Esk',
  JAND: 'Jandowae', KUMB: 'Kumbia', LRCH: 'Longreach', MORV: 'Morven', NNGO: 'Nanango',
  STAN: 'Stanthorpe', TARA: 'Tara', TEXS: 'Texas', THAN: 'Thangool', WOND: 'Wondai',
  YEPP: 'Yeppoon', AUGA: 'Augathella', DING: 'Dingo', JUND: 'Jundah',
  // NSW / ACT
  RHIL: 'Rosehill', RAND: 'Randwick', KENS: 'Kensington', CANT: 'Canterbury',
  'W FM': 'Warwick Farm', WFM: 'Warwick Farm', HAWK: 'Hawkesbury', GOSF: 'Gosford',
  WYNG: 'Wyong', WYONG: 'Wyong', 'K GR': 'Kembla Grange', KGR: 'Kembla Grange', ILGR: 'Kembla Grange', NCLE: 'Newcastle',
  BEAU: 'Beaumont Newcastle', CANB: 'Canberra', QBYN: 'Queanbeyan', GOUL: 'Goulburn',
  WAGG: 'Wagga', WAGR: 'Wagga Riverside', ALB: 'Albury', BATH: 'Bathurst', ORAN: 'Orange',
  DUBB: 'Dubbo', TAMW: 'Tamworth', SCNE: 'Scone', MWBK: 'Muswellbrook', COFF: 'Coffs Harbour',
  GRAF: 'Grafton', 'P MQ': 'Port Macquarie', PMQ: 'Port Macquarie', TAR: 'Taree',
  NOWR: 'Nowra', SAPH: 'Sapphire Coast', MRYA: 'Moruya', LISM: 'Lismore', BLNA: 'Ballina',
  MWBH: 'Murwillumbah', ARMD: 'Armidale', INVL: 'Inverell', MREE: 'Moree', GUNN: 'Gunnedah',
  GUND: 'Gundagai', COR: 'Corowa', DEN: 'Deniliquin', LEET: 'Leeton', MDGE: 'Mudgee',
  NMNE: 'Narromine', CBLE: 'Coonamble', CBBN: 'Coonabarabran', BGRA: 'Bingara', TUNC: 'Tuncurry',
  KEMP: 'Kempsey', BERR: 'Berrigan', NARR: 'Narrandera', QUIR: 'Quirindi', TOC: 'Tocumwal', WCPE: 'Wauchope',
  // VIC
  FLEM: 'Flemington', CAUL: 'Caulfield', CAUH: 'Caulfield Heath', SANH: 'Sandown',
  SANL: 'Sandown', 'M V': 'Moonee Valley', MORN: 'Mornington', PAKM: 'Pakenham', PAKS: 'Pakenham Synthetic',
  CRAN: 'Cranbourne', CTRN: 'Cranbourne', BRAT: 'Ballarat', BRTS: 'Ballarat Synthetic',
  MOE: 'Moe', WNBL: 'Warrnambool', BDGO: 'Bendigo', GEEL: 'Geelong', SALE: 'Sale',
  SEYM: 'Seymour', KILM: 'Kilmore', WANG: 'Wangaratta', WOD: 'Wodonga', KYNE: 'Kyneton',
  ECHA: 'Echuca', ARAT: 'Ararat', STAW: 'Stawell', HSHM: 'Horsham', HTON: 'Hamilton',
  MILD: 'Mildura', 'SW H': 'Swan Hill', SWH: 'Swan Hill', WERR: 'Werribee',
  'Y VL': 'Yarra Valley', YVL: 'Yarra Valley', TRAR: 'Traralgon', BDLE: 'Bairnsdale',
  'S CK': 'Stony Creek', SCK: 'Stony Creek', MORT: 'Mortlake', MURT: 'Murtoa', BALN: 'Balnarring',
  AVOC: 'Avoca', CAMP: 'Camperdown', CAST: 'Casterton', CLAC: 'Colac', DON: 'Donald',
  DUNK: 'Dunkeld', EHPE: 'Edenhope', TAT: 'Tatura', TER: 'Terang', WKBL: 'Warracknabeal',
  WYCH: 'Wycheproof', MTNG: 'Manangatang', BBT: 'Burrumbeet', RIPN: 'Ripon',
  BLLA: 'Benalla', KRNG: 'Kerang',
  // SA
  MORP: 'Morphettville', MRPK: 'Morphettville', GAWL: 'Gawler', MUBR: 'Murray Bridge',
  BKVA: 'Balaklava', OAKB: 'Oakbank', SBYN: 'Strathalbyn', 'PT L': 'Port Lincoln',
  'PT A': 'Port Augusta', 'MT G': 'Mount Gambier', BORD: 'Bordertown', CLRE: 'Clare',
  NARA: 'Naracoorte', PNLA: 'Penola', HDON: 'Halidon', ROXB: 'Roxby Downs',
  // WA
  ASCT: 'Ascot', BLMT: 'Belmont', PINJ: 'Pinjarra', PINS: 'Pinjarra', BUNB: 'Bunbury',
  NTHM: 'Northam', ABNY: 'Albany', GTON: 'Geraldton', KALG: 'Kalgoorlie', LARK: 'Lark Hill',
  CARN: 'Carnarvon', COLI: 'Collie', JUNC: 'Junction', LEIN: 'Leinster', LEON: 'Leonora',
  'MT B': 'Mount Barker', NGIN: 'Narrogin', RBRN: 'Roebourne', YORK: 'York', MOOR: 'Moora',
  BRME: 'Broome', MNEW: 'Mingenew', NMAN: 'Newman', DONG: 'Dongara', DRBY: 'Derby',
  // TAS & NT
  HOB: 'Hobart', HOBT: 'Hobart', LAUN: 'Launceston', DEVS: 'Devonport', LFRD: 'Longford',
  DRWN: 'Darwin', ALSP: 'Alice Springs',
  // NZ & INTL
  ELLS: 'Ellerslie', MATA: 'Matamata', TAUR: 'Tauranga', RHAM: 'Riccarton',
  'TE R': 'Te Rapa', WDVL: 'Woodville', GDWD: 'Goodwood',
  ...AU_RISA_TRACK_CODES,
};

export function expandTrackCode(code?: string | null): string {
  const raw = (code || '').trim();
  if (!raw) return '';
  return AU_TRACK_CODE_NAMES[raw.toUpperCase()] || raw;
}

const TRACK_CODE_PROSE_KEYS = Object.keys(AU_TRACK_CODE_NAMES)
  .filter((k) => k.length >= 3)
  .sort((a, b) => b.length - a.length)
  .map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));

const TRACK_CODE_IN_PROSE_RE = new RegExp(
  `\\b(${TRACK_CODE_PROSE_KEYS.join('|')})(?=\\s+(?:trial|barrier\\s+trial|jumpout|jump-out|run|start|win|winner|victory|placing|success|debut|outing|hit-out|heat|first-up|fresh|display|score|triumph|second|third|fourth|fifth|effort|form|maiden|handicap|sprint|cup|races?\\b))`,
  'g'
);

const TRACK_CODE_AFTER_AT_RE = new RegExp(
  `\\b(at|in|from|off|over|since)\\s+(${TRACK_CODE_PROSE_KEYS.join('|')})(?=$|[\\s.,;:!?)\\d])`,
  'g'
);

// 4-letter uppercase RISA codes (e.g. NHIL, MUBR, MRPK, MORP) are unambiguous track codes anywhere standalone in prose
const RISA_4CHAR_KEYS = Object.keys(AU_RISA_TRACK_CODES)
  .filter((k) => k.length >= 4 && /^[A-Z\s]+$/.test(k))
  .sort((a, b) => b.length - a.length)
  .map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));

const RISA_4CHAR_STANDALONE_RE = new RegExp(
  `(?<![A-Za-z0-9])(${RISA_4CHAR_KEYS.join('|')})(?![A-Za-z0-9])`,
  'g'
);

/**
 * Replaces raw uppercase RA track codes leaking inside prose sentences (e.g. "DEAG trial" -> "Deagon trial",
 * "NHIL victory" -> "Nhill victory", "at GTON 13/12/2026" -> "at Geraldton 13/12/2026") while leaving dense
 * RecentStartsList badges untouched.
 */
export function expandTrackCodesInProse(text?: string | null): string {
  if (!text) return '';
  return text
    .replace(TRACK_CODE_IN_PROSE_RE, (match) => AU_TRACK_CODE_NAMES[match] || match)
    .replace(
      TRACK_CODE_AFTER_AT_RE,
      (_, prep: string, code: string) => `${prep} ${AU_TRACK_CODE_NAMES[code] || code}`
    )
    .replace(RISA_4CHAR_STANDALONE_RE, (match) => AU_RISA_TRACK_CODES[match] || match);
}

/**
 * Fixes broken `.title()` apostrophe casing on horse/person names (e.g. "They'Reallsisters" -> "They'reallsisters",
 * "Don'T" -> "Don't", "King'S" -> "King's", "I'M" -> "I'm") while preserving single-letter Irish/French
 * prefixes ("O'Donnell", "D'Argento", "L'Amour", "M'Lady").
 */
export function normalizeApostropheCasing(raw?: string | null): string {
  const s = (raw || '').trim();
  if (!s || (!s.includes("'") && !s.includes('’'))) return s;
  return s
    .replace(
      /([A-Za-z]{2,})(['’])([A-Z][a-z]*)/g,
      (_, prefix: string, apos: string, rest: string) => `${prefix}${apos}${rest.toLowerCase()}`
    )
    .replace(
      /\b(I['’])(M|Ll|Ve|D)\b/g,
      (_, prefix: string, rest: string) => `${prefix}${rest.toLowerCase()}`
    );
}

/**
 * Normalizes Australian jockey/trainer person names that arrive with broken `.title()` casing
 * from Ladbrokes (e.g. "Shaun O'donnell" -> "Shaun O'Donnell", "Jye Mcneil" -> "Jye McNeil",
 * "Kerrin Mcevoy" -> "Kerrin McEvoy", "Cian Macredmond" -> "Cian MacRedmond") while preserving
 * already-correct names like "MacArthur" or non-person strings.
 */
export function normalizePersonName(raw?: string | null): string {
  const s = normalizeApostropheCasing(raw);
  if (!s) return '';
  if (/^(unknown|tba|tbc|n\/a|none|not\s+notified|nil|-|—)$/i.test(s.trim())) {
    return '';
  }
  return s
    .replace(/\b(O['’])([a-z])/g, (_, prefix: string, ch: string) => `${prefix}${ch.toUpperCase()}`)
    .replace(/\b(Mc)([a-z])([a-z]{2,})/g, (_, prefix: string, ch: string, rest: string) => `${prefix}${ch.toUpperCase()}${rest}`)
    .replace(/\bMacredmond\b/g, 'MacRedmond');
}

export function cleanFactorReason(
  reason?: string,
  hasData?: boolean,
  factorKey?: string,
  score?: number
): string {
  const raw = (reason || '').trim();
  if (!raw || /^neutral\s*\(no data\)$/i.test(raw) || /^no data available$/i.test(raw)) {
    if (!hasData) return 'No extra note recorded.';
    if (typeof score === 'number' && Number.isFinite(score)) {
      if (score < 4.5) return 'Below race average on this factor.';
      if (score < 4.7) return 'Slightly below race average on this factor.';
      if (score >= 6.8) return 'Strong positive rating on this factor.';
      if (score > 5.3) return 'Above race average on this factor.';
    }
    return 'In line with race average.';
  }

  let s = raw;

  // 0. Unmentioned preview / RSS boilerplate & unknown jockey fallback
  if (/checked for meeting;\s*runner not singled out/i.test(s)) {
    return 'No specific preview mention for this runner.';
  }
  if (/^Jockey:\s*(?:Unknown|TBA|Not Notified)\b/i.test(s)) {
    return 'Rider not yet declared.';
  }

  // 1. Current meeting bias: translate key=value jargon into plain English
  if (factorKey === 'current_meeting_bias' || /Pace=|Rail\/Draw=/i.test(s)) {
    s = formatPlainBiasSummary(s);
  }

  // 2. Speedmap pace: strip bogus settling score formatted as "9.0L" (e.g. "Ideal handy map (Leader, 9.0L).")
  if (factorKey === 'speedmap_pace' || /\((?:Leader|Pace|On-?Pace|Off\s*Pace|Midfield|Off\s*Midfield|Backmarker)[^)]*\d+(?:\.\d+)?L\)/i.test(s)) {
    s = s.replace(
      /\(\s*([A-Za-z][A-Za-z\s-]{1,20}),\s*\d+(?:\.\d+)?L\s*\)/gi,
      '($1)'
    );
  }

  // 3. Adjusted sectionals: strip raw form-string / "Structured form" + "/10" leak
  if (
    factorKey === 'adjusted_sectionals' ||
    /^Recent starts\s+'[^']*'\s+rated\s+[\d.]+\/10/i.test(s) ||
    /^(?:Structured\s+)?[Ff]orm\s*\(\d+\s+recent\s+starts?\)\s+rated\s+[\d.]+\/10/i.test(s)
  ) {
    const secMatch = s.match(/^Recent starts\s+'([^']*)'\s+rated\s+([\d.]+)\/10/i);
    if (secMatch) {
      const formDigits = secMatch[1].replace(/[^0-9]/g, '');
      const scVal = typeof score === 'number' && Number.isFinite(score) ? score : Number(secMatch[2]);
      const runWord = formDigits.length === 1 ? 'latest run' : 'recent runs';
      if (scVal >= 8.0) return `Standout finishing/margin form from ${runWord}.`;
      if (scVal >= 6.5) return `Strong finishing/margin form from ${runWord}.`;
      if (scVal >= 5.3) return `Solid finishing/margin profile from ${runWord}.`;
      if (scVal >= 4.5) return `In line with field finishing/margin average.`;
      return `Below-average finishing/margin profile from ${runWord}.`;
    }
    const structMatch = s.match(/^(?:Structured\s+)?[Ff]orm\s*\((\d+)\s+recent\s+starts?\)\s+rated\s+([\d.]+)\/10(.*)$/i);
    if (structMatch) {
      const nSt = Number(structMatch[1]);
      const scVal = typeof score === 'number' && Number.isFinite(score) ? score : Number(structMatch[2]);
      const startWord = nSt === 1 ? '1 recent start' : `${nSt} recent starts`;
      if (scVal >= 8.0) return `Standout finishing/margin form from ${startWord}.`;
      if (scVal >= 6.5) return `Strong finishing/margin form from ${startWord}.`;
      if (scVal >= 5.3) return `Solid finishing/margin form from ${startWord}.`;
      if (scVal >= 4.5) return `In line with field average across ${startWord}.`;
      return `Below-average finishing/margin form from ${startWord}.`;
    }
  }

  // 4. Class, Track & Distance: "1W-0P from last 1 tracked/recent/career/structured starts (Win 100%)."
  if (
    factorKey === 'class_track_distance' ||
    /\d+W[-/]\d+P\s+from\s+(?:last\s+)?\d+\s+(?:tracked|recent|career|structured)\s+starts?/i.test(s)
  ) {
    const ctdMatch = s.match(
      /(\d+)W[-/](\d+)P\s+from\s+(?:last\s+)?(\d+)\s+(tracked|recent|career|structured)\s+starts?(?:\s*\(Win\s+([\d.]+)%\))?/i
    );
    if (ctdMatch) {
      const w = Number(ctdMatch[1]);
      const p = Number(ctdMatch[2]);
      const st = Number(ctdMatch[3]);
      const rawScope = (ctdMatch[4] || '').toLowerCase();
      const scopeWord = rawScope === 'career' ? 'career' : 'recent';
      const pct = ctdMatch[5] ? ` (${Math.round(Number(ctdMatch[5]))}% win rate)` : '';
      return `${formatWinsPlacesText(w, p)} from ${st} ${scopeWord} ${st === 1 ? 'start' : 'starts'}${pct}.`;
    }
  }

  // 5. Rail placement: "Rail +4.5m Entire. (Pent: 6.24) provides fair surface." & "Rail True Entire Circuit. provides fair surface."
  if (factorKey === 'rail_placement' || /\.\s*\(Pent:/i.test(s) || /^Rail\b.*\.\s+[a-z]/i.test(s)) {
    const railPentMatch = s.match(/^(Rail\s+.+?)\.?\s*\((Pent:\s*[\d.]+)\)\s+(?:provides|offers)\s+(.+?)\.?$/i);
    if (railPentMatch) {
      return `${railPentMatch[1].replace(/\.+$/, '').trim()}, ${railPentMatch[2].trim()} — ${railPentMatch[3].trim()}.`;
    }
    const railPlainMatch = s.match(/^(Rail\s+.+?)\.?\s+(?:provides|offers)\s+(.+?)\.?$/i);
    if (railPlainMatch) {
      return `${railPlainMatch[1].replace(/\.+$/, '').trim()} — ${railPlainMatch[2].trim()}.`;
    }
    s = s
      .replace(/\.\s*\(([^()]+)\)/g, ', $1')
      .replace(/\.\s+(?=[a-z])/g, ' — ');
  }

  // 6. Market fluc: strict numeric match (NEVER capture trailing period into Number() -> $NaN!)
  if (
    factorKey === 'market_fluc' ||
    /\b(?:rel,\s*[+-]?\d|pp\s+implied|scr\.\s*ded\.\s*removed)\b/i.test(s)
  ) {
    const dedFlucMatch = s.match(
      /^(Steady|Firmer|Firming|Drifter|Drifting)\s*\(\s*([+-]?\d+(?:\.\d+)?)%\s*real,\s*(\d+)¢\s*scr\.\s*ded\.\s*removed\)\s*:\s*\$?(\d+(?:\.\d+)?)\s*\(adj\.\s*\$?(\d+(?:\.\d+)?)\)\s*(?:->|→)\s*\$?(\d+(?:\.\d+)?)\.?$/i
    );
    if (dedFlucMatch) {
      const dirRaw = dedFlucMatch[1].toLowerCase();
      const pctNum = Math.round(Number(dedFlucMatch[2]));
      const dedC = Number(dedFlucMatch[3]);
      const openVal = Number(dedFlucMatch[4]);
      const adjVal = Number(dedFlucMatch[5]);
      const liveVal = Number(dedFlucMatch[6]);
      const dirLabel = dirRaw === 'steady' ? 'Steady' : dirRaw.startsWith('firm') ? 'Firming' : 'Drifting';
      const pctBit = dirRaw === 'steady' ? '' : ` (${pctNum > 0 ? `+${pctNum}` : pctNum}% real)`;
      return `${dirLabel}${pctBit}: Open $${openVal.toFixed(2)} (adj. $${adjVal.toFixed(2)}) → $${liveVal.toFixed(2)} (${dedC}¢ scr. ded. removed).`;
    }
    const flucMatch = s.match(
      /^(Steady|Firmer|Firming|Drifter|Drifting)\s*\(\s*([+-]?\d+(?:\.\d+)?)%\s*rel[^)]*\)\s*:\s*\$?(\d+(?:\.\d+)?)\s*(?:->|→)\s*\$?(\d+(?:\.\d+)?)\.?$/i
    );
    if (flucMatch) {
      const dirRaw = flucMatch[1].toLowerCase();
      const pctNum = Math.round(Number(flucMatch[2]));
      const openVal = Number(flucMatch[3]);
      const liveVal = Number(flucMatch[4]);
      const priceBit =
        Number.isFinite(openVal) && Number.isFinite(liveVal)
          ? `: $${openVal.toFixed(2)} → $${liveVal.toFixed(2)}`
          : Number.isFinite(openVal)
          ? `: opened $${openVal.toFixed(2)}`
          : '';
      if (dirRaw === 'steady') {
        s = `Steady${priceBit}`;
      } else if (dirRaw.startsWith('firm')) {
        s = `Firming (${pctNum > 0 ? `+${pctNum}` : pctNum}%)${priceBit}`;
      } else {
        s = `Drifting (${pctNum > 0 ? `+${pctNum}` : pctNum}%)${priceBit}`;
      }
    } else {
      s = s
        .replace(/\(\s*[+-]?\d+(?:\.\d+)?%\s*rel,\s*[+-]?\d+(?:\.\d+)?pp\s+implied\s*\)/gi, '')
        .replace(/\s*->\s*/g, ' → ');
    }
  }

  // 7. Jockey Course Record fallback: "Tim Clark (<5 course starts at Eagle Farm → Metro-tier L50 fallback: 11W-10P from 50 rides, 22% raw → 18.3% Bayes SR, k=25)."
  if (factorKey === 'jockey_course_record' || /<5\s+course\s+starts\s+at\s+/i.test(s)) {
    const courseFb = s.match(
      /^(.+?)\s*\(\s*<5\s+course\s+starts\s+at\s+([^→\-]+?)\s*(?:->|→)\s*([A-Za-z]+)-tier\s+L(\d+)\s+fallback:\s*(\d+)W[-/](\d+)P\s+from\s+(\d+)\s+rides?(?:,\s*([\d.]+)%\s*raw)?[^)]*\)?\.?$/i
    );
    if (courseFb) {
      const jName = courseFb[1].trim();
      const venue = courseFb[2].trim();
      const tier = courseFb[3].trim().toLowerCase();
      const lastN = Number(courseFb[7] || courseFb[4]);
      const w = Number(courseFb[5]);
      const p = Number(courseFb[6]);
      const pct = courseFb[8] ? Math.round(Number(courseFb[8])) : lastN > 0 ? Math.round((w / lastN) * 100) : null;
      return `${jName}: Fewer than 5 starts at ${venue} — using last ${lastN} ${tier} rides: ${formatWinsPlacesText(w, p)}${pct !== null ? ` (${pct}%)` : ''}.`;
    }
  }

  // 8. Trainer Form: "Stable Gai Waterhouse & Adrian Bott: 372W/1895 (20% raw → 19.5% Bayes SR with jockey)."
  if (factorKey === 'trainer_form' || /\b\d+W\/\d+\b/i.test(s)) {
    const trMatch = s.match(
      /^(?:Stable\s+)?(.+?):\s*(\d+)W\s*\/\s*(\d+)(?:\s*\(([\d.]+)%\s*raw[^)]*\))?\.?$/i
    );
    if (trMatch) {
      const name = trMatch[1].trim();
      const w = Number(trMatch[2]);
      const runners = Number(trMatch[3]);
      const pct = trMatch[4] ? Math.round(Number(trMatch[4])) : runners > 0 ? Math.round((w / runners) * 100) : null;
      return `${name}: ${formatThousands(w)} ${w === 1 ? 'win' : 'wins'} from ${formatThousands(runners)} ${runners === 1 ? 'runner' : 'runners'}${pct !== null ? ` (${pct}%)` : ''}.`;
    }
  }

  // 9. Jockey Form / Affinity / General Empirical Bayes formulas
  if (
    factorKey === 'jockey_form' ||
    factorKey === 'jockey_horse_affinity' ||
    factorKey === 'jockey_course_record' ||
    factorKey === 'trainer_form' ||
    /Bayes\s*SR|\bk\s*=\s*\d+/i.test(s)
  ) {
    // Pattern A: "Jockey: Tim Clark (11W/21P from 50 rides, 22% raw → 18.7% Bayes SR)."
    const jParenMatch = s.match(
      /^(?:Jockey:\s*)?(.+?)\s*\(\s*(\d+)W\s*[/\-]\s*(\d+)P\s+from\s+(?:last\s+)?(\d+)\s+(rides?|starts?|runs?)(?:,\s*([\d.]+)%\s*raw)?[^)]*\)\.?$/i
    );
    if (jParenMatch) {
      const name = jParenMatch[1].trim();
      const w = Number(jParenMatch[2]);
      const p = Number(jParenMatch[3]);
      const n = Number(jParenMatch[4]);
      const noun = jParenMatch[5].toLowerCase().replace(/s$/, '');
      const rawPct = jParenMatch[6] ? Math.round(Number(jParenMatch[6])) : n > 0 ? Math.round((w / n) * 100) : null;
      const lastBit = factorKey === 'jockey_form' ? 'last ' : '';
      return `${name}: ${formatWinsPlacesText(w, p)} from ${lastBit}${n} ${n === 1 ? noun : `${noun}s`}${rawPct !== null ? ` (${rawPct}%)` : ''}.`;
    }

    // Pattern B: "Tim Clark on Infallible: 1W-0P from 1 ride(s) (100% raw → 24.6% Bayes SR, k=6)."
    const wpFromMatch = s.match(
      /^(.+?):\s*(\d+)W\s*[/\-]\s*(\d+)P\s+from\s+(?:last\s+)?(\d+)\s+(rides?|starts?|runs?)(?:\(s\))?(?:[^()]*)?(?:\(([\d.]+)%\s*raw[^)]*\))?\.?$/i
    );
    if (wpFromMatch) {
      const prefix = wpFromMatch[1].trim();
      const w = Number(wpFromMatch[2]);
      const p = Number(wpFromMatch[3]);
      const n = Number(wpFromMatch[4]);
      const noun = wpFromMatch[5].toLowerCase().replace(/\(s\)$/, '').replace(/s$/, '');
      const nounText = `${n} ${n === 1 ? noun : `${noun}s`}`;
      const rawPct = wpFromMatch[6] ? Math.round(Number(wpFromMatch[6])) : n > 0 ? Math.round((w / n) * 100) : null;
      const pctSuffix = rawPct !== null && factorKey !== 'jockey_horse_affinity' ? ` (${rawPct}%)` : '';
      const lastBit = factorKey === 'jockey_form' || factorKey === 'trainer_form' ? 'last ' : '';
      return `${prefix}: ${formatWinsPlacesText(w, p)} from ${lastBit}${nounText}${pctSuffix}.`;
    }

    // General strip of Bayes SR / k=N / raw -> parentheticals
    s = s
      .replace(/(\d+)W\s*[/\-]\s*(\d+)P/g, (_, w, p) => formatWinsPlacesText(Number(w), Number(p)))
      .replace(
        /\(\s*([\d.]+)%\s*raw\s*(?:->|→)\s*[\d.]+%\s*Bayes\s*SR(?:[^)]*)\)/gi,
        (_, p) => `(${Math.round(Number(p))}%)`
      )
      .replace(/,?\s*([\d.]+)%\s*raw\s*(?:->|→)\s*[\d.]+%\s*Bayes\s*SR(?:,\s*k\s*=\s*\d+)?/gi, (_, p) => `, ${Math.round(Number(p))}%`)
      .replace(/,?\s*[\d.]+%\s*Bayes\s*SR(?:,\s*k\s*=\s*\d+)?/gi, '')
      .replace(/,?\s*\bk\s*=\s*\d+\b/gi, '')
      .replace(/\braw\s*(?:->|→)\s*/gi, '')
      .replace(/\(\s*\)/g, '');
  }

  // 10. Strip "(neutral 5.0)" / "(neutral)" boilerplate, expand RA track codes in prose, fix articles/casing
  s = s
    .replace(/\s*\(\s*neutral(?:\s+5(?:\.0)?)?\s*\)/gi, '')
    .replace(/\bStructured form\s*\(/gi, 'Form (')
    .replace(/\bstructured\s+starts\b/gi, 'recent starts')
    .replace(/\b1\s+structured\s+starts?\b/gi, '1 recent start')
    .replace(/\b1\s+recent\s+starts\b/gi, '1 recent start')
    .replace(/\b1\s+runs\b/gi, '1 run')
    .replace(/\b1\s+rides\b/gi, '1 ride')
    .replace(/\b1\s+wins\b/gi, '1 win')
    .replace(/\b1\s+days\b/gi, '1 day')
    .replace(/\b(?:Unknown|TBA)\b/g, 'TBC');
  s = expandTrackCodesInProse(s);
  s = normalizeAllCapsSireNames(s);
  s = normalizePersonName(s);
  s = s.replace(/\ba\s+(8\d{2,3}m)\b/gi, 'an $1');

  s = fixSingularPlural(s);
  return s
    .replace(/\s+\)/g, ')')
    .replace(/\(\s+/g, '(')
    .replace(/\s+/g, ' ')
    .replace(/\s+([.,;:])/g, '$1')
    .trim();
}

const SIRE_COUNTRY_CODES = new Set(['AUS', 'NZ', 'GB', 'IRE', 'USA', 'JPN', 'FR', 'GER', 'SAF', 'CAN', 'ITY']);

/**
 * Converts ALL-CAPS sire names followed by a country tag (e.g. "PROISIR (AUS)" -> "Proisir (AUS)",
 * "I AM INVINCIBLE (AUS)" -> "I Am Invincible (AUS)") while preserving uppercase country codes.
 */
export function normalizeAllCapsSireNames(text: string): string {
  if (!text) return '';
  return text.replace(
    /\b([A-Z][A-Z'’\-]+(?:\s+[A-Z][A-Z'’\-]+){0,4})\s*\(([A-Z]{2,3})\)/g,
    (full, rawName: string, country: string) => {
      if (!SIRE_COUNTRY_CODES.has(country)) return full;
      // Only transform when the name is genuinely ALL-CAPS (at least one word >= 3 uppercase letters)
      if (!/[A-Z]{3,}/.test(rawName)) return full;
      const titled = rawName
        .split(/\s+/)
        .map((w) =>
          w
            .split(/([-’'])/)
            .map((part) => (/^[A-Z]+$/.test(part) ? part.charAt(0) + part.slice(1).toLowerCase() : part))
            .join('')
        )
        .join(' ');
      return `${titled} (${country})`;
    }
  );
}

export interface FlucStep {
  price: number;
  prevPrice: number | null;
  direction: 'firmer' | 'drifter' | 'flat';
}

export function formatFlucStepTooltip(step: FlucStep): string {
  if (step.prevPrice !== null && Number.isFinite(step.prevPrice)) {
    if (step.direction === 'firmer') {
      return `From $${step.prevPrice.toFixed(2)} → $${step.price.toFixed(2)} (firmed)`;
    }
    if (step.direction === 'drifter') {
      return `From $${step.prevPrice.toFixed(2)} → $${step.price.toFixed(2)} (drifted)`;
    }
    return `Steady at $${step.price.toFixed(2)}`;
  }
  return `Opening price $${step.price.toFixed(2)}`;
}

export const MARKET_MOVE_THRESHOLD_PCT = 6.0;
export const MARKET_MOVE_THRESHOLD_PP = 1.8;
export const LADBROKES_PRICE_CAP = 151.0;

export interface RunnerMarketMove {
  direction: 'firming' | 'drifting' | 'steady';
  /** Pill text shown beside runner name on Racecards (null when Steady) */
  pillLabel: 'Firming' | 'Drifting' | null;
  /** Label shown in RunnerAuditDrawer & mobile footer ("Firming" | "Drifting" | "Steady") */
  drawerLabel: 'Firming' | 'Drifting' | 'Steady';
  /** Signed deduction-adjusted real implied-probability % shift: positive = firming, negative = drifting */
  movePct: number;
  /** Raw opening odds before scratching deduction adjustment */
  openingWinRaw: number | null;
  /** Deduction-adjusted opening odds (equals openingWinRaw when no deductions apply) */
  openingWinAdj: number | null;
  /** Current / locked live win odds */
  liveWin: number | null;
  /** Official race-level total win deduction cents (capped at 90c) */
  totalWinDeductionCents: number;
  /** Effective win deduction cents applied to this runner's opening price */
  effectiveDeductionCents: number;
  /** True when runner touches Ladbrokes $151 fixed-odds cap */
  isPriceCapped: boolean;
  /** Plain-English explanation tooltip */
  tooltip: string;
}

export interface ScratchedDeductionLike {
  win_deduction_cents?: number | null;
  scratch_time_utc?: string | null;
}

/**
 * Mirrors Python `scorer_23pt.py:compute_race_market_deduction_context` 1:1.
 * Computes official AU Tattersalls win deduction cents + active-field book overround ratio,
 * including the anti-double-deduction guard for races whose opening_win was already re-framed post-scratching.
 */
export function computeRaceDeductionContext(
  raceRunners?: Pick<ScoredRunner, 'opening_win' | 'live_win' | 'is_scratched' | 'market_fluc'>[],
  scratchedRunners?: ScratchedDeductionLike[]
): {
  totalWinDeductionCents: number;
  effectiveDeductionCents: number;
  deductionAlreadyInOpen: boolean;
  bookRatio: number;
} {
  const scrs = Array.isArray(scratchedRunners) ? scratchedRunners : [];
  let rawDed = 0;
  for (const s of scrs) {
    const c = typeof s?.win_deduction_cents === 'number' && Number.isFinite(s.win_deduction_cents) ? Math.round(s.win_deduction_cents) : 0;
    if (c > 0) rawDed += Math.min(90, c);
  }
  const totalWinDeductionCents = Math.min(90, rawDed);

  let openSum = 0;
  let liveSum = 0;
  let count = 0;
  const extractPair = (r: Pick<ScoredRunner, 'opening_win' | 'live_win' | 'is_scratched' | 'market_fluc'>) => {
    const ow =
      typeof r.opening_win === 'number' && Number.isFinite(r.opening_win) && r.opening_win > 1.0
        ? r.opening_win
        : typeof r.market_fluc?.opening_win === 'number' && r.market_fluc.opening_win > 1.0
        ? r.market_fluc.opening_win
        : 0;
    const lw =
      typeof r.live_win === 'number' && Number.isFinite(r.live_win) && r.live_win > 1.0
        ? r.live_win
        : typeof r.market_fluc?.live_win === 'number' && r.market_fluc.live_win > 1.0
        ? r.market_fluc.live_win
        : 0;
    return [ow, lw] as const;
  };

  if (Array.isArray(raceRunners)) {
    for (const r of raceRunners) {
      if (r.is_scratched) continue;
      const [ow, lw] = extractPair(r);
      if (ow > 1.0 && ow < LADBROKES_PRICE_CAP && lw > 1.0 && lw < LADBROKES_PRICE_CAP) {
        openSum += 1 / ow;
        liveSum += 1 / lw;
        count += 1;
      }
    }
    if (count < 4) {
      openSum = 0;
      liveSum = 0;
      count = 0;
      for (const r of raceRunners) {
        if (r.is_scratched) continue;
        const [ow, lw] = extractPair(r);
        if (ow > 1.0 && lw > 1.0) {
          openSum += 1 / ow;
          liveSum += 1 / lw;
          count += 1;
        }
      }
    }
  }

  const bookRatio = count >= 4 && openSum > 0.2 ? liveSum / openSum : 1.0;
  const deductionAlreadyInOpen = Boolean(
    totalWinDeductionCents > 0 && count >= 4 && openSum >= 1.12 && bookRatio < 1.1
  );
  const effectiveDeductionCents = deductionAlreadyInOpen ? 0 : totalWinDeductionCents;
  return { totalWinDeductionCents, effectiveDeductionCents, deductionAlreadyInOpen, bookRatio };
}

/**
 * Legacy helper kept exported for backwards compatibility with existing unit tests.
 */
export function computeFieldDeductionRatio(
  raceRunners?: Pick<ScoredRunner, 'opening_win' | 'live_win' | 'is_scratched' | 'market_fluc'>[]
): number {
  const { bookRatio } = computeRaceDeductionContext(raceRunners);
  return bookRatio >= 0.75 && bookRatio <= 3.5 && Math.abs(bookRatio - 1.0) >= 0.05 ? bookRatio : 1.0;
}

/**
 * Single source of truth for OPEN -> MARKET movement used by Racecard row pills
 * (Desktop, Tablet & Mobile), RunnerAuditDrawer, and Today -> Market Movers.
 * Aligned strictly 1:1 with Python `scorer_23pt.py:compute_market_fluc`:
 *  1) $151 -> $151 price-capped roughies stay neutral (0.0%, Steady).
 *  2) Official AU Tattersalls profit-only win deductions adjust open price:
 *     `openingWinAdj = max(1.01, 1 + (open - 1) * (1 - d_eff))`
 *     (guarded against double-deduction when open was already re-framed post-scratching).
 *  3) Legacy empirical fallback when no official win_deduction_cents exist (`0.75..3.50`).
 */
export function classifyRunnerMarketMove(
  runner: Pick<ScoredRunner, 'opening_win' | 'live_win' | 'market_fluc'>,
  raceRunners?: Pick<ScoredRunner, 'opening_win' | 'live_win' | 'is_scratched' | 'market_fluc'>[],
  scratchedRunners?: ScratchedDeductionLike[]
): RunnerMarketMove {
  const openVal =
    typeof runner.opening_win === 'number' && Number.isFinite(runner.opening_win) && runner.opening_win > 1.0
      ? Math.round(runner.opening_win * 100) / 100
      : typeof runner.market_fluc?.opening_win_raw === 'number' && runner.market_fluc.opening_win_raw > 1.0
      ? Math.round(runner.market_fluc.opening_win_raw * 100) / 100
      : typeof runner.market_fluc?.opening_win === 'number' && runner.market_fluc.opening_win > 1.0
      ? Math.round(runner.market_fluc.opening_win * 100) / 100
      : null;
  const liveVal =
    typeof runner.live_win === 'number' && Number.isFinite(runner.live_win) && runner.live_win > 1.0
      ? Math.round(runner.live_win * 100) / 100
      : typeof runner.market_fluc?.live_win === 'number' && runner.market_fluc.live_win > 1.0
      ? Math.round(runner.market_fluc.live_win * 100) / 100
      : null;

  const isPriceCapped = Boolean(
    (openVal !== null && openVal >= LADBROKES_PRICE_CAP) ||
      (liveVal !== null && liveVal >= LADBROKES_PRICE_CAP) ||
      runner.market_fluc?.is_price_capped
  );

  const ctx = computeRaceDeductionContext(raceRunners, scratchedRunners);
  let totalDed = ctx.totalWinDeductionCents;
  let effDed = ctx.effectiveDeductionCents;
  let openAdj: number | null = openVal;

  if (openVal !== null && liveVal !== null) {
    if (
      !scratchedRunners &&
      typeof runner.market_fluc?.effective_deduction_cents === 'number' &&
      typeof runner.market_fluc?.opening_win_adj === 'number' &&
      runner.market_fluc.opening_win_adj > 1.0
    ) {
      totalDed = runner.market_fluc.total_win_deduction ?? runner.market_fluc.effective_deduction_cents;
      effDed = runner.market_fluc.effective_deduction_cents;
      openAdj = Math.round(runner.market_fluc.opening_win_adj * 100) / 100;
    } else {
      if (
        effDed === 0 &&
        totalDed === 0 &&
        !ctx.deductionAlreadyInOpen &&
        ctx.bookRatio > 1.05 &&
        ctx.bookRatio <= 3.5
      ) {
        effDed = Math.min(90, Math.max(1, Math.round((1 - 1 / ctx.bookRatio) * 100)));
      }
      if (effDed > 0) {
        const dEff = effDed / 100;
        openAdj = Math.round(Math.max(1.01, 1 + (openVal - 1) * (1 - dEff)) * 100) / 100;
      }
    }
  }

  // Price-capped roughie stuck at $151 -> $151 stays strictly neutral
  if (openVal !== null && liveVal !== null && openVal >= LADBROKES_PRICE_CAP && liveVal >= LADBROKES_PRICE_CAP) {
    return {
      direction: 'steady',
      pillLabel: null,
      drawerLabel: 'Steady',
      movePct: 0,
      openingWinRaw: openVal,
      openingWinAdj: openAdj,
      liveWin: liveVal,
      totalWinDeductionCents: totalDed,
      effectiveDeductionCents: effDed,
      isPriceCapped: true,
      tooltip: `Price-capped roughie ($${openVal.toFixed(2)} to $${liveVal.toFixed(2)}); fixed-odds cap prevents drift measurement`,
    };
  }

  let movePct = 0;
  let deltaPp = 0;
  if (openAdj !== null && liveVal !== null) {
    const pOpenAdj = 1 / openAdj;
    const pLive = 1 / liveVal;
    deltaPp = Math.round((pLive - pOpenAdj) * 10000) / 100;
    movePct = Math.round(((pLive - pOpenAdj) / pOpenAdj) * 1000) / 10;
  } else if (
    typeof runner.market_fluc?.real_move_pct === 'number' &&
    Number.isFinite(runner.market_fluc.real_move_pct)
  ) {
    movePct = Math.round(runner.market_fluc.real_move_pct * 10) / 10;
  } else if (typeof runner.market_fluc?.fluc_pct === 'number' && Number.isFinite(runner.market_fluc.fluc_pct)) {
    movePct = Math.round(runner.market_fluc.fluc_pct * 10) / 10;
    if (
      typeof runner.market_fluc?.implied_prob_delta_pct === 'number' &&
      Number.isFinite(runner.market_fluc.implied_prob_delta_pct)
    ) {
      deltaPp = runner.market_fluc.implied_prob_delta_pct;
    }
  }

  const hasAdj = effDed > 0 && openVal !== null && openAdj !== null && Math.abs(openVal - openAdj) >= 0.02;
  const pricePair =
    openVal !== null && liveVal !== null
      ? hasAdj
        ? `$${openVal.toFixed(2)} (adj. $${openAdj!.toFixed(2)}) to $${liveVal.toFixed(2)}`
        : `$${openVal.toFixed(2)} to $${liveVal.toFixed(2)}`
      : '';
  const dedNote = hasAdj ? ` (${effDed}¢ scr. ded. removed)` : '';

  if (movePct >= MARKET_MOVE_THRESHOLD_PCT || deltaPp >= MARKET_MOVE_THRESHOLD_PP) {
    return {
      direction: 'firming',
      pillLabel: 'Firming',
      drawerLabel: 'Firming',
      movePct,
      openingWinRaw: openVal,
      openingWinAdj: openAdj,
      liveWin: liveVal,
      totalWinDeductionCents: totalDed,
      effectiveDeductionCents: effDed,
      isPriceCapped,
      tooltip: pricePair
        ? `Real move +${Math.abs(Math.round(movePct))}% as odds shortened from ${pricePair}${dedNote}`
        : `Firming (+${Math.round(movePct)}%)${dedNote}`,
    };
  }
  if (movePct <= -MARKET_MOVE_THRESHOLD_PCT || deltaPp <= -MARKET_MOVE_THRESHOLD_PP) {
    return {
      direction: 'drifting',
      pillLabel: 'Drifting',
      drawerLabel: 'Drifting',
      movePct,
      openingWinRaw: openVal,
      openingWinAdj: openAdj,
      liveWin: liveVal,
      totalWinDeductionCents: totalDed,
      effectiveDeductionCents: effDed,
      isPriceCapped,
      tooltip: pricePair
        ? `Real move -${Math.abs(Math.round(movePct))}% as odds drifted from ${pricePair}${dedNote}`
        : `Drifting (${Math.round(movePct)}%)${dedNote}`,
    };
  }
  return {
    direction: 'steady',
    pillLabel: null,
    drawerLabel: 'Steady',
    movePct,
    openingWinRaw: openVal,
    openingWinAdj: openAdj,
    liveWin: liveVal,
    totalWinDeductionCents: totalDed,
    effectiveDeductionCents: effDed,
    isPriceCapped,
    tooltip: pricePair ? `Steady in betting (${pricePair})${dedNote}` : `Steady in betting${dedNote}`,
  };
}

export interface RunnerFlucSeries {
  steps: FlucStep[];
  hasExplicitOpen: boolean;
  wasTruncated?: boolean;
}

function buildDedupedFlucChain(runner: ScoredRunner): { prices: number[]; hasExplicitOpen: boolean } | null {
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

  const openVal =
    typeof runner.opening_win === 'number' && Number.isFinite(runner.opening_win) && runner.opening_win > 1.0
      ? Math.round(runner.opening_win * 100) / 100
      : null;
  const liveVal =
    typeof runner.live_win === 'number' && Number.isFinite(runner.live_win) && runner.live_win > 1.0
      ? Math.round(runner.live_win * 100) / 100
      : null;

  const combined = [...rawPrices];
  if (openVal !== null && Math.abs(Math.round(combined[0] * 100) / 100 - openVal) >= 0.01) {
    combined.unshift(openVal);
  }
  if (liveVal !== null && Math.abs(Math.round(combined[combined.length - 1] * 100) / 100 - liveVal) >= 0.01) {
    combined.push(liveVal);
  }

  const deduped: number[] = [];
  for (const p of combined) {
    const rounded = Math.round(p * 100) / 100;
    if (deduped.length === 0 || Math.abs(deduped[deduped.length - 1] - rounded) >= 0.01) {
      deduped.push(rounded);
    }
  }

  if (deduped.length < 2) return null;
  const hasExplicitOpen = openVal !== null && Math.abs(deduped[0] - openVal) < 0.01;
  return { prices: deduped, hasExplicitOpen };
}

export function classifyFlucStepDirection(price: number, prevPrice: number | null): 'firmer' | 'drifter' | 'flat' {
  if (prevPrice === null || !Number.isFinite(prevPrice) || !Number.isFinite(price)) return 'flat';
  if (price < prevPrice - 0.005) return 'firmer';
  if (price > prevPrice + 0.005) return 'drifter';
  return 'flat';
}

/**
 * Returns a colour-codable fluc step trail (each step compared to the immediately preceding tick).
 */
export function getRunnerFlucSteps(
  runner: ScoredRunner,
  options: { maxPoints?: number } = {}
): RunnerFlucSeries | null {
  const chain = buildDedupedFlucChain(runner);
  if (!chain) return null;
  const maxPoints = Math.max(2, options.maxPoints ?? 6);
  const { prices, hasExplicitOpen } = chain;

  const fullSteps: FlucStep[] = prices.map((price, idx) => {
    const prevPrice = idx > 0 ? prices[idx - 1] : null;
    return {
      price,
      prevPrice,
      direction: classifyFlucStepDirection(price, prevPrice),
    };
  });

  const wasTruncated = fullSteps.length > maxPoints;
  const steps = wasTruncated
    ? [fullSteps[0], ...fullSteps.slice(-(maxPoints - 1))]
    : fullSteps;

  return { steps, hasExplicitOpen, wasTruncated };
}

/**
 * Returns the last `maxTicks` intermediate fluc ticks strictly between OPEN and current MARKET price,
 * each coloured relative to its immediately preceding price in the full fluc chain.
 */
export function getRunnerIntermediateFlucSteps(
  runner: ScoredRunner,
  maxTicks: number = 3
): FlucStep[] {
  const chain = buildDedupedFlucChain(runner);
  if (!chain || chain.prices.length < 3) return [];
  const { prices } = chain;
  const intermediate: FlucStep[] = [];
  for (let i = 1; i < prices.length - 1; i++) {
    const prevPrice = prices[i - 1];
    const price = prices[i];
    intermediate.push({
      price,
      prevPrice,
      direction: classifyFlucStepDirection(price, prevPrice),
    });
  }
  return intermediate.length > maxTicks ? intermediate.slice(-maxTicks) : intermediate;
}

/**
 * Returns the last `maxTicks` post-OPEN fluc ticks INCLUSIVE of the final live price
 * whenever the runner has genuine multi-step flucs (`prices.length >= 3`), so the final move
 * (e.g. a drift back from $10.00 -> $11.00 on `OPEN $10.00`, `MARKET $11.00`) is never visually clipped.
 */
export function getRunnerDisplayFlucSteps(
  runner: ScoredRunner,
  maxTicks: number = 3
): FlucStep[] {
  const chain = buildDedupedFlucChain(runner);
  if (!chain || chain.prices.length < 3) return [];
  const { prices } = chain;
  const postOpen: FlucStep[] = [];
  for (let i = 1; i < prices.length; i++) {
    const prevPrice = prices[i - 1];
    const price = prices[i];
    postOpen.push({
      price,
      prevPrice,
      direction: classifyFlucStepDirection(price, prevPrice),
    });
  }
  return postOpen.length > maxTicks ? postOpen.slice(-maxTicks) : postOpen;
}

/**
 * Builds an optional inline price-fluctuation chain (e.g., "Open $1.60 → $1.50 → $1.40 → $1.35")
 * ONLY when real multi-point flucs (`price_flucs`, `price_history`, or `flucs`) have >= 2 distinct prices.
 * Always aligns/prepends `runner.opening_win` when present so "Open $X" matches the OPEN header.
 */
export function formatRunnerFlucStrip(
  runner: ScoredRunner,
  options: { maxPoints?: number } = {}
): string | null {
  const series = getRunnerFlucSteps(runner, { maxPoints: Math.max(3, options.maxPoints ?? 6) });
  if (!series || series.steps.length < 2) return null;
  const formatted = series.steps.map((s) => `$${s.price.toFixed(2)}`);
  const prefix = series.hasExplicitOpen ? 'Open ' : 'Moves: ';
  return `${prefix}${formatted.join(' → ')}`;
}

export interface RunnerSingleTag {
  label: string;
  tone: 'lean' | 'firming' | 'drifting' | 'stewards' | 'watch';
  title?: string;
}

/**
 * Returns at most ONE quiet plain-English non-market tag per runner row on Racecards
 * (Watch / Stewards), while Firming/Drifting market-move pills are driven consistently
 * by `classifyRunnerMarketMove()` so model leans never swallow Firming/Drifting badges.
 */
export function getRunnerSingleTag(
  runner: ScoredRunner,
  winSel?: WinSelection | null,
  _noVigEdge?: RunnerNoVigEdge | null,
  raceRunners?: Pick<ScoredRunner, 'opening_win' | 'live_win' | 'is_scratched' | 'market_fluc'>[],
  scratchedRunners?: ScratchedDeductionLike[]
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
  const move = classifyRunnerMarketMove(runner, raceRunners, scratchedRunners);
  if (move.pillLabel === 'Firming') {
    return { label: 'Firming', tone: 'firming', title: move.tooltip };
  }
  if (move.pillLabel === 'Drifting') {
    return { label: 'Drifting', tone: 'drifting', title: move.tooltip };
  }
  const aud: AuditFactor[] = runner.locked_audit_23pt || runner.audit_23pt || [];
  const stewards = aud.find((a) => a.key === 'stewards_comments');
  if (stewards && (stewards.populated ?? stewards.has_data) && Math.abs((stewards.score ?? 5) - 5) >= 0.4) {
    return { label: 'Stewards', tone: 'stewards' };
  }
  return null;
}
