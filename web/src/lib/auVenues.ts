/**
 * Centralized Australian racing venue short-code & compact display-name maps.
 * Keeps X-axis chart track codes (`CAN`, `MNG`, `MB`) and compact venue labels (`Cant`, `Morn`)
 * defined in a single source of truth across `resultsAnalytics.ts` and `profitability.ts`.
 */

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

/** Shared RISA / Racing Australia uppercase track code -> full readable venue name map. */
export const AU_RISA_TRACK_CODES: Record<string, string> = {
  // VIC
  FLEM: 'Flemington',
  CAUL: 'Caulfield',
  CAUH: 'Caulfield Heath',
  MORN: 'Mornington',
  SANH: 'Sandown Hillside',
  SANL: 'Sandown Lakeside',
  SAND: 'Sandown',
  MV: 'Moonee Valley',
  'M V': 'Moonee Valley',
  PAKM: 'Pakenham',
  PAKS: 'Pakenham Synthetic',
  CRAN: 'Cranbourne',
  GEEL: 'Geelong',
  BEND: 'Bendigo',
  BRAT: 'Ballarat',
  BRTS: 'Ballarat Synthetic',
  SALE: 'Sale',
  WERR: 'Werribee',
  WNBL: 'Warrnambool',
  SEYM: 'Seymour',
  KILM: 'Kilmore',
  KYNE: 'Kyneton',
  WANG: 'Wangaratta',
  WOD: 'Wodonga',
  ECHA: 'Echuca',
  SWAN: 'Swan Hill',
  HSHM: 'Horsham',
  NHIL: 'Nhill',
  STAW: 'Stawell',
  ARAT: 'Ararat',
  TRAR: 'Traralgon',
  MOE: 'Moe',
  BAIR: 'Bairnsdale',
  BLLA: 'Benalla',
  COR: 'Corowa',
  YVL: 'Yarra Valley',
  COLC: 'Colac',
  TER: 'Terang',
  CAMP: 'Camperdown',
  DON: 'Donald',
  MORT: 'Mortlake',
  MILD: 'Mildura',
  // NSW & ACT
  RAND: 'Randwick',
  RHIL: 'Rosehill',
  CANT: 'Canterbury',
  KENS: 'Kensington',
  'W FM': 'Warwick Farm',
  WFM: 'Warwick Farm',
  NCLE: 'Newcastle',
  'K GR': 'Kembla Grange',
  KGR: 'Kembla Grange',
  HAWK: 'Hawkesbury',
  GOSF: 'Gosford',
  WYNG: 'Wyong',
  CANB: 'Canberra',
  SCON: 'Scone',
  TAMW: 'Tamworth',
  WAGG: 'Wagga',
  ALBY: 'Albury',
  GOU: 'Goulburn',
  GOUL: 'Goulburn',
  NOWR: 'Nowra',
  BATH: 'Bathurst',
  ORAN: 'Orange',
  DUBB: 'Dubbo',
  MDGE: 'Mudgee',
  GRAF: 'Grafton',
  COFF: 'Coffs Harbour',
  PMQ: 'Port Macquarie',
  TARE: 'Taree',
  MWBK: 'Muswellbrook',
  QBYN: 'Queanbeyan',
  // SA
  MORP: 'Morphettville',
  MRPK: 'Morphettville Parks',
  MUBR: 'Murray Bridge',
  GAWL: 'Gawler',
  BKVA: 'Balaklava',
  OAKB: 'Oakbank',
  SBYN: 'Strathalbyn',
  MTG: 'Mount Gambier',
  PTL: 'Port Lincoln',
  NARA: 'Naracoorte',
  PNLA: 'Penola',
  HDON: 'Halidon',
  // QLD
  EFM: 'Eagle Farm',
  'E FM': 'Eagle Farm',
  DOOM: 'Doomben',
  SCST: 'Sunshine Coast',
  GCST: 'Gold Coast',
  IPSW: 'Ipswich',
  TWBA: 'Toowoomba',
  DEAG: 'Deagon',
  BDST: 'Beaudesert',
  GATT: 'Gatton',
  ROCK: 'Rockhampton',
  TOWN: 'Townsville',
  MKAY: 'Mackay',
  CRNS: 'Cairns',
  // WA
  ASCT: 'Ascot',
  BLMT: 'Belmont',
  PINJ: 'Pinjarra',
  PINS: 'Pinjarra',
  BUNB: 'Bunbury',
  NTHM: 'Northam',
  ABNY: 'Albany',
  GTON: 'Geraldton',
  KALG: 'Kalgoorlie',
  LARK: 'Lark Hill',
  // TAS & NT
  HOB: 'Hobart',
  HOBT: 'Hobart',
  LAUN: 'Launceston',
  DEVS: 'Devonport',
  LFRD: 'Longford',
  DRWN: 'Darwin',
  ALSP: 'Alice Springs',
};
