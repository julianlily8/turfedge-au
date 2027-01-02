/**
 * Centralized Australian + International racing venue short-code & canonical track-code resolver.
 * Powered directly by `trackCodes.json` (synced 1:1 with `pipeline/config/track_codes.json`).
 */

import trackCodesData from './trackCodes.json';

export const AU_SHORT_TRACK_CODES: Record<string, string> = {
  canterbury: 'CAN',
  'canterbury park': 'CAN',
  mornington: 'MNG',
  'murray bridge': 'MB',
  'murray bridge gh': 'MB',
  flemington: 'FLEM',
  randwick: 'RAND',
  'royal randwick': 'RAND',
  caulfield: 'CAUL',
  'caulfield heath': 'CAUL',
  'moonee valley': 'MV',
  'the valley': 'MV',
  'eagle farm': 'EF',
  doomben: 'DOOM',
  morphettville: 'MORP',
  'morphettville parks': 'MORP',
  ascot: 'ASC',
  belmont: 'BELM',
  'belmont park': 'BELM',
  sandown: 'SAND',
  'sandown hillside': 'SAND',
  'sandown lakeside': 'SAND',
  rosehill: 'RHIL',
  'rosehill gardens': 'RHIL',
  'warwick farm': 'WF',
  'kembla grange': 'KG',
  newcastle: 'NEW',
  'gold coast': 'GC',
  'sunshine coast': 'SC',
  pinjarra: 'PINJ',
  'pinjarra park': 'PINJ',
  geelong: 'GEEL',
  bendigo: 'BEND',
  ballarat: 'BALL',
  pakenham: 'PAK',
  cranbourne: 'CRAN',
  sale: 'SALE',
  ipswich: 'IPS',
  toowoomba: 'TWBA',
  gosford: 'GOSF',
  wyong: 'WYNG',
  hawkesbury: 'HAWK',
  kensington: 'KENS',
  bunbury: 'BUNB',
  geraldton: 'GER',
};

export const AU_SHORT_VENUE_LABELS: Record<string, string> = {
  mornington: 'Morn',
  hawkesbury: 'Hawk',
  geelong: 'Geel',
  ipswich: 'Ipsw',
  launceston: 'Laun',
  wyong: 'Wyong',
  flemington: 'Flem',
  randwick: 'Rand',
  rosehill: 'Rose',
  caulfield: 'Caul',
  sandown: 'Sand',
  doomben: 'Doom',
  'eagle farm': 'EF',
  'moonee valley': 'MV',
  'the valley': 'MV',
  'warwick farm': 'WF',
  canterbury: 'Cant',
  kensington: 'Kens',
  'kembla grange': 'Kembla',
  newcastle: 'Newc',
  gosford: 'Gosf',
  pakenham: 'Pak',
  cranbourne: 'Cran',
  bendigo: 'Bend',
  ballarat: 'Ball',
  morphettville: 'Morph',
  ascot: 'Ascot',
  belmont: 'Belm',
  'sunshine coast': 'SCst',
  'gold coast': 'GCst',
  hobart: 'Hob',
  canberra: 'Canb',
  warrnambool: 'Warrn',
  wodonga: 'Wod',
  traralgon: 'Trar',
  queanbeyan: 'Qbyn',
  albury: 'Alb',
  wagga: 'Wagga',
  scone: 'Scone',
  grafton: 'Graf',
};

const SPONSOR_PREFIX_RE = /^(ladbrokes|sportsbet|tab|royal|bet365|thomas farms|southside)\s+/i;

/** Compact uppercase track code for single-day chart X-axis labels (e.g. "Canterbury" -> "CAN"). */
export function formatShortTrackCode(meetingName?: string | null): string {
  const clean = (meetingName || '').replace(/\s+/g, ' ').trim();
  if (!clean) return '';
  const low = clean.toLowerCase();
  if (AU_SHORT_TRACK_CODES[low]) return AU_SHORT_TRACK_CODES[low];
  for (const [k, code] of Object.entries(AU_SHORT_TRACK_CODES)) {
    if (low.startsWith(k)) return code;
  }
  const words = clean.split(/[^A-Za-z0-9]+/).filter(Boolean);
  if (words.length >= 2) {
    return words
      .slice(0, 3)
      .map((w) => w[0].toUpperCase())
      .join('');
  }
  return clean.slice(0, 3).toUpperCase();
}

/** Compact Title-Case venue display name for tables and pills (e.g. "Canterbury" -> "Cant"). */
export function formatShortVenue(meetingName: string): string {
  const cleaned = (meetingName || '').replace(SPONSOR_PREFIX_RE, '').trim();
  const key = cleaned.toLowerCase();
  if (AU_SHORT_VENUE_LABELS[key]) return AU_SHORT_VENUE_LABELS[key];
  const firstWord = cleaned.split(/\s+/)[0] || cleaned;
  return firstWord.length <= 5 ? firstWord : firstWord.slice(0, 4);
}

/** Canonical Racing Australia / RISA uppercase track code -> full readable venue name map. */
export const AU_RISA_TRACK_CODES: Record<string, string> = trackCodesData.au;

/** Canonical international track codes grouped by country (NZ, HK, GB, IRE, FR, JPN, SGP, UAE, USA, GER, ITY, SAF). */
export const INTL_TRACK_CODES: Record<string, Record<string, string>> = trackCodesData.intl;

export const INTL_COUNTRY_ALIASES: Record<string, string> = trackCodesData.intl_country_aliases;

const intlCandidateMap = new Map<string, Set<string>>();
for (const countryMap of Object.values(INTL_TRACK_CODES)) {
  for (const [code, name] of Object.entries(countryMap)) {
    const key = code.toUpperCase().trim();
    if (key.length < 3 || AU_RISA_TRACK_CODES[key]) continue;
    let set = intlCandidateMap.get(key);
    if (!set) {
      set = new Set<string>();
      intlCandidateMap.set(key, set);
    }
    set.add(name);
  }
}

/** Unambiguous international track codes (len >= 3, never colliding with AU or multiple overseas tracks). */
export const UNAMBIGUOUS_INTL_CODES: Record<string, string> = {};
for (const [code, names] of intlCandidateMap.entries()) {
  if (names.size === 1) {
    UNAMBIGUOUS_INTL_CODES[code] = Array.from(names)[0];
  }
}

const KNOWN_VENUE_NAMES_LOWER = new Set<string>([
  ...Object.values(AU_RISA_TRACK_CODES).map((v) => v.toLowerCase()),
  ...Object.values(INTL_TRACK_CODES).flatMap((m) => Object.values(m).map((v) => v.toLowerCase())),
]);

const COUNTRY_SUFFIX_RE = /^(.*?)\s*\(\s*([A-Za-z]{2,3})\s*\)\s*$/;

function normalizeCountryCode(country?: string | null): string | null {
  const cc = (country || '').trim().toUpperCase();
  if (!cc) return null;
  if (cc === 'AU' || cc === 'AUS') return 'AU';
  return INTL_COUNTRY_ALIASES[cc] || cc;
}

function splitCodeAndCountry(
  rawCode: string,
  country?: string | null
): { base: string; normCountry: string | null } {
  const cleaned = rawCode.replace(/\s+/g, ' ').trim();
  const explicitCc = normalizeCountryCode(country);
  const m = cleaned.match(COUNTRY_SUFFIX_RE);
  if (m) {
    return {
      base: m[1].trim(),
      normCountry: explicitCc || normalizeCountryCode(m[2]),
    };
  }
  return { base: cleaned, normCountry: explicitCc };
}

/**
 * Collision-safe canonical track resolver matching `pipeline/src/utils/venues.py::resolve_track_name`.
 * - Explicit non-AU `country` (argument or suffix like `"KEMP (GB)"` / `"ST (HK)"`) looks up `INTL_TRACK_CODES[country]` first.
 * - Otherwise AU codes take strict precedence so overseas codes never overwrite AU tracks.
 * - Unrecognised codes pass through verbatim.
 */
export function resolveTrackName(code?: string | null, country?: string | null): string {
  const raw = (code || '').trim();
  if (!raw) return '';
  const { base, normCountry } = splitCodeAndCountry(raw, country);
  const key = base.toUpperCase();

  if (normCountry && normCountry !== 'AU') {
    const intlMap = INTL_TRACK_CODES[normCountry];
    if (intlMap && intlMap[key]) return intlMap[key];
    return base || raw;
  }

  if (AU_RISA_TRACK_CODES[key]) return AU_RISA_TRACK_CODES[key];
  if (UNAMBIGUOUS_INTL_CODES[key]) return UNAMBIGUOUS_INTL_CODES[key];
  return raw;
}

export function isKnownTrackCode(code?: string | null, country?: string | null): boolean {
  const raw = (code || '').trim();
  if (!raw) return true;
  const { base, normCountry } = splitCodeAndCountry(raw, country);
  const key = base.toUpperCase();
  if (KNOWN_VENUE_NAMES_LOWER.has(base.toLowerCase()) || KNOWN_VENUE_NAMES_LOWER.has(raw.toLowerCase())) {
    return true;
  }
  if (normCountry && normCountry !== 'AU') {
    return Boolean(INTL_TRACK_CODES[normCountry]?.[key]);
  }
  if (AU_RISA_TRACK_CODES[key] || UNAMBIGUOUS_INTL_CODES[key]) return true;
  if (base.includes(' ') && /[a-z]/.test(base)) return true;
  return false;
}
