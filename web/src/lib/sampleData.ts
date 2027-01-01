import { scoreManualRace } from './localScorer23pt';
import type { MeetingDoc, RaceDoc, SettlementDoc } from './types';

function getSydneyTodayIso(): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Australia/Sydney',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

function offsetIsoDate(baseIso: string, deltaDays: number): string {
  const [y, m, d] = baseIso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  return dt.toISOString().slice(0, 10);
}

const todayIso = getSydneyTodayIso();
const prevDateIso = offsetIsoDate(todayIso, -1);

export const SAMPLE_CSV_TEMPLATE = `runner_number,name,barrier,weight,claim_kg,jockey,trainer,opening_win,live_win,speedmap,last_five,gear,sire,days_since_run,stewards_comment,trial_note,vet_note,trainer_comment
1,Harbour Sovereign,3,58.5,0,James McDonald,Chris Waller,4.6,3.5,On-Pace,x2112,Blinkers First Time,I Am Invincible,14,"Held up at 300m last start before hitting the line strongly","Won Rosehill 900m trial by 1.5L",,"Stable reports sharp work Tuesday"
2,Southern Tempest,6,57.0,2,Tyler Schiller,Ciaron Maher,5.5,6.4,Leader,11345,,Zoustar,21,,,,
3,Emerald Crown,1,56.5,0,Nash Rawiller,Gai Waterhouse & Adrian Bott,3.8,4.2,Leader,12x13,,Snitzel,18,,,
4,Coastal Drift,8,56.0,0,Jason Collett,Bjorn Baker,8.0,7.2,Midfield,43214,,Written Tycoon,14,,,,
5,Velvet Mirage,10,55.5,0,Tommy Berry,Michael Freedman,11.0,14.0,Backmarker,65423,,Savabeel,28,,,,
6,Ironbark Express,4,55.0,1.5,Kerrin McEvoy,Joe Pride,13.0,9.5,On-Pace,34x21,,Hellbent,12,,,,`;

export const SAMPLE_JSON_TEMPLATE = JSON.stringify(
  {
    meeting_name: 'Royal Randwick',
    tier: 'Metro',
    state: 'NSW',
    race_number: 7,
    race_name: 'BM88 Sprint 1200m',
    distance: 1200,
    track_condition: 'Soft5',
    rail_position: '+4m Entire',
    wind_speed_kmh: 16,
    wind_effect: 'Moderate Headwind',
    runners: [
      {
        runner_number: 1,
        name: 'Harbour Sovereign',
        barrier: 3,
        weight: 58.5,
        claim_kg: 0,
        jockey: 'James McDonald',
        trainer: 'Chris Waller',
        opening_win: 4.6,
        live_win: 3.5,
        speedmap: 'On-Pace',
        last_five: 'x2112',
        gear: 'Blinkers First Time',
        sire: 'I Am Invincible',
        days_since_run: 14,
        stewards_comment: 'Held up at 300m last start before surging late.',
      },
      {
        runner_number: 2,
        name: 'Southern Tempest',
        barrier: 6,
        weight: 57.0,
        claim_kg: 2.0,
        jockey: 'Tyler Schiller',
        trainer: 'Ciaron Maher',
        opening_win: 5.5,
        live_win: 6.4,
        speedmap: 'Leader',
        last_five: '11345',
        sire: 'Zoustar',
        days_since_run: 21,
      },
      {
        runner_number: 3,
        name: 'Emerald Crown',
        barrier: 1,
        weight: 56.5,
        claim_kg: 0,
        jockey: 'Nash Rawiller',
        trainer: 'Gai Waterhouse & Adrian Bott',
        opening_win: 3.8,
        live_win: 4.2,
        speedmap: 'Leader',
        last_five: '12x13',
        sire: 'Snitzel',
        days_since_run: 18,
      },
      {
        runner_number: 4,
        name: 'Coastal Drift',
        barrier: 8,
        weight: 56.0,
        claim_kg: 0,
        jockey: 'Jason Collett',
        trainer: 'Bjorn Baker',
        opening_win: 8.0,
        live_win: 7.2,
        speedmap: 'Midfield',
        last_five: '43214',
        sire: 'Written Tycoon',
        days_since_run: 14,
      },
      {
        runner_number: 5,
        name: 'Ironbark Express',
        barrier: 4,
        weight: 55.0,
        claim_kg: 1.5,
        jockey: 'Kerrin McEvoy',
        trainer: 'Joe Pride',
        opening_win: 13.0,
        live_win: 9.5,
        speedmap: 'On-Pace',
        last_five: '34x21',
        sire: 'Hellbent',
        days_since_run: 12,
      },
    ],
  },
  null,
  2
);

export function buildDemoPreviewData(targetDate?: string): {
  availableDates: string[];
  meetings: MeetingDoc[];
  races: RaceDoc[];
  auditRaces: RaceDoc[];
  settlements: SettlementDoc[];
} {
  const activeDate = targetDate || todayIso;

  // 1. UPCOMING 12-RUNNER RACE (10 active + 2 scratched, debutant, multi-prep history, legacy fallback)
  const randwickR6 = scoreManualRace({
    meeting_name: 'Royal Randwick',
    tier: 'Metro',
    state: 'NSW',
    date: activeDate,
    race_number: 6,
    race_name: 'Tab Highway & Metro Sprint (BM88)',
    distance: 1200,
    track_condition: 'Soft5',
    rail_position: '+4.5m Entire. (Pent: 6.24)',
    wind_speed_kmh: 17,
    wind_effect: 'Moderate Headwind',
    runners: [
      { runner_number: 1, name: 'Harbour Sovereign', barrier: 3, weight: 58.5, claim_kg: 0, jockey: 'James McDonald', trainer: 'Chris Waller', opening_win: 4.8, live_win: 3.4, speedmap: 'On-Pace', last_five: 'x2112', gear: 'Blinkers First Time', sire: 'I Am Invincible', days_since_run: 14, stewards_comment: 'Held up for clear running between 350m and 200m last start.', trial_note: 'Won Rosehill 900m trial cleanly.' },
      { runner_number: 2, name: 'Emerald Crown', barrier: 1, weight: 57.5, claim_kg: 0, jockey: 'Nash Rawiller', trainer: 'Gai Waterhouse & Adrian Bott', opening_win: 3.8, live_win: 4.5, speedmap: 'Leader', last_five: '12x13', sire: 'Snitzel', days_since_run: 18 },
      { runner_number: 3, name: 'Coastal Drift', barrier: 5, weight: 56.0, claim_kg: 2.0, jockey: 'Tyler Schiller', trainer: 'Ciaron Maher', opening_win: 7.5, live_win: 5.8, speedmap: 'Midfield', last_five: '43214', sire: 'Written Tycoon', days_since_run: 14 },
      { runner_number: 4, name: 'Ironbark Express', barrier: 4, weight: 55.5, claim_kg: 1.5, jockey: 'Jason Collett', trainer: 'Joe Pride', opening_win: 11.0, live_win: 8.5, speedmap: 'On-Pace', last_five: '34x21', sire: 'Hellbent', days_since_run: 12 },
      { runner_number: 5, name: 'Velvet Mirage', barrier: 9, weight: 55.0, claim_kg: 0, jockey: 'Tommy Berry', trainer: 'Michael Freedman', opening_win: 9.0, live_win: 12.0, speedmap: 'Backmarker', last_five: '65423', sire: 'Savabeel', days_since_run: 28 },
      { runner_number: 6, name: 'Kensington Star', barrier: 7, weight: 54.0, claim_kg: 0, jockey: 'Kerrin McEvoy', trainer: 'Bjorn Baker', opening_win: 16.0, live_win: 19.0, speedmap: 'Midfield', last_five: '57634', sire: 'Capitalist', days_since_run: 21 },
      { runner_number: 7, name: 'Southern Arrow', barrier: 2, weight: 54.5, claim_kg: 0, jockey: 'Tim Clark', trainer: 'Annabel Neasham', opening_win: 15.0, live_win: 13.0, speedmap: 'Leader', last_five: '2x431', sire: 'Zoustar', days_since_run: 16 },
      { runner_number: 8, name: 'Balmoral Belle', barrier: 10, weight: 54.0, claim_kg: 1.5, jockey: 'Rachel King', trainer: 'John O’Shea', opening_win: 21.0, live_win: 26.0, speedmap: 'Off Pace', last_five: '84255', sire: 'Toronado', days_since_run: 24 },
      { runner_number: 9, name: 'Silver Harbour', barrier: 6, weight: 54.0, claim_kg: 0, jockey: 'Chad Schofield', trainer: 'Richard & Will Freedman', opening_win: 31.0, live_win: 21.0, speedmap: 'Backmarker', last_five: '09x64', sire: 'Dundeel', days_since_run: 19 },
      { runner_number: 10, name: 'Debutant Star', barrier: 8, weight: 54.0, claim_kg: 0, jockey: 'Zac Lloyd', trainer: 'James Cummings', opening_win: 18.0, live_win: 15.0, speedmap: 'Midfield', last_five: '', sire: 'Street Boss' },
      { runner_number: 11, name: 'Late Scratching One', barrier: 11, weight: 54.0, claim_kg: 0, jockey: 'TBA', trainer: 'Chris Waller', opening_win: 12.0, live_win: 12.0, speedmap: 'Midfield', last_five: '123' },
      { runner_number: 12, name: 'Late Scratching Two', barrier: 12, weight: 54.0, claim_kg: 0, jockey: 'TBA', trainer: 'Ciaron Maher', opening_win: 26.0, live_win: 26.0, speedmap: 'Backmarker', last_five: '678' },
    ],
  });
  randwickR6.race_id = `demo-randwick-r6-${activeDate}`;
  randwickR6.is_manual_upload = false;
  randwickR6.advertised_start = new Date(Date.now() + 4 * 60000).toISOString(); // imminent 4m countdown

  // Mark 2 scratched runners + attach rich histories, podcast intel & edge cases
  for (const r of randwickR6.scored_runners) {
    if (r.runner_number === 11 || r.runner_number === 12) {
      r.is_scratched = true;
    }
    if (r.runner_number === 1) {
      r.days_since_last_run = 14;
      r.price_flucs = [4.8, 4.4, 3.9, 3.4];
      r.form_comment =
        'HARBOUR SOVEREIGN (1) was held up at a vital stage at Randwick last start before surging late for second. Gets blinkers first time from a sweet gate and looks primed to peak third-up.';
      r.recent_history = [
        { type: 'race', date: '2026-12-12', track: 'RAND', distance_m: 1200, track_condition: 'Soft 5', class_label: 'BM88', finish_pos: 2, field_size: 11, margin_l: 0.3, barrier: 6, weight_kg: 58.0, jockey: 'J. McDonald', starting_price: 3.4 },
        { type: 'race', date: '2026-11-28', track: 'RHIL', distance_m: 1100, track_condition: 'Good 4', class_label: 'BM78', finish_pos: 1, field_size: 10, margin_l: 0.0, barrier: 3, weight_kg: 57.5, jockey: 'J. McDonald', starting_price: 2.9, is_spell_before: true },
        { type: 'trial', date: '2026-11-12', track: 'RHIL', distance_m: 900, track_condition: 'Good 4', finish_pos: 1, field_size: 8, margin_l: 0.0 },
        { type: 'race', date: '2026-07-18', track: 'RAND', distance_m: 1200, track_condition: 'Heavy 8', class_label: 'BM78', finish_pos: 1, field_size: 12, margin_l: 0.0, barrier: 4, weight_kg: 56.0, starting_price: 4.2 },
      ];
      r.audit_23pt = [
        ...(r.audit_23pt || []).filter((f) => f.key !== 'youtube_transcripts'),
        {
          key: 'youtube_transcripts',
          label: 'Podcast & Video Intel',
          category: 'Media',
          weight: 2.5,
          score: 7.6,
          weighted_points: 1.9,
          has_data: true,
          populated: true,
          reason: 'RSN Saturday preview: tipped Harbour Sovereign on top with blinkers going on.',
        },
      ];
    }
    if (r.runner_number === 2) {
      r.days_since_last_run = 18;
      r.form_comment = 'EMERALD CROWN (2) rolls forward from gate one and will take catching if left alone in front. Something for the Multiples:';
      r.trial_runs = [
        { date: '2026-11-18', venue: 'RAND', distance: 1050, position: 5, starters: 8, margin: 0.0, kind: 'JumpOut', source: 'Racing Australia JumpOut' },
      ];
    }
    if (r.runner_number === 10) {
      r.is_debutant = true;
      r.career_starts = 0;
      r.recent_history = [];
    }
  }

  // 2. RESULTED RACE WITH PODIUM + 5+ FULL FIELD + ABSENT PLACE/MARGIN EDGE CASE
  const randwickR1 = scoreManualRace({
    meeting_name: 'Royal Randwick',
    tier: 'Metro',
    state: 'NSW',
    date: activeDate,
    race_number: 1,
    race_name: 'Boxing Day Sprint (BM78)',
    distance: 1100,
    track_condition: 'Good4',
    rail_position: '+4.5m Entire. (Pent: 6.24)',
    wind_speed_kmh: 12,
    wind_effect: 'Calm',
    runners: [
      { runner_number: 1, name: 'River Of Rome', barrier: 4, weight: 58.0, claim_kg: 0, jockey: 'James McDonald', trainer: 'Chris Waller', opening_win: 2.6, live_win: 2.3, speedmap: 'On-Pace', last_five: '2112', days_since_run: 14 },
      { runner_number: 2, name: 'Bayside Spirit', barrier: 2, weight: 57.5, claim_kg: 0, jockey: 'Nash Rawiller', trainer: 'Gai Waterhouse & Adrian Bott', opening_win: 4.2, live_win: 3.9, speedmap: 'Leader', last_five: '1321', days_since_run: 21 },
      { runner_number: 3, name: 'Pacific Gold', barrier: 7, weight: 56.5, claim_kg: 2.0, jockey: 'Tyler Schiller', trainer: 'Bjorn Baker', opening_win: 7.0, live_win: 5.5, speedmap: 'Midfield', last_five: '4213', days_since_run: 16 },
      { runner_number: 4, name: 'Maroubra Mist', barrier: 1, weight: 56.0, claim_kg: 0, jockey: 'Jason Collett', trainer: 'Joe Pride', opening_win: 8.5, live_win: 9.0, speedmap: 'Off Pace', last_five: '3524', days_since_run: 19 },
      { runner_number: 5, name: 'Coogee Rocket', barrier: 6, weight: 55.5, claim_kg: 0, jockey: 'Tommy Berry', trainer: 'Michael Freedman', opening_win: 14.0, live_win: 12.0, speedmap: 'Midfield', last_five: '5642', days_since_run: 22 },
      { runner_number: 6, name: 'Centennial Gem', barrier: 3, weight: 55.0, claim_kg: 1.5, jockey: 'Kerrin McEvoy', trainer: 'John O’Shea', opening_win: 18.0, live_win: 21.0, speedmap: 'Backmarker', last_five: '7853', days_since_run: 25 },
      { runner_number: 7, name: 'Botany Breeze', barrier: 5, weight: 54.0, claim_kg: 0, jockey: 'Rachel King', trainer: 'Annabel Neasham', opening_win: 26.0, live_win: 31.0, speedmap: 'Backmarker', last_five: '0965', days_since_run: 30 },
    ],
  });
  randwickR1.race_id = `demo-randwick-r1-${activeDate}`;
  randwickR1.is_manual_upload = false;
  randwickR1.status = 'Final';
  randwickR1.settled = true;
  randwickR1.advertised_start = new Date(Date.now() - 45 * 60000).toISOString();
  randwickR1.final_sp_by_runner = { '1': 2.15, '2': 4.0, '3': 5.8, '4': 9.5, '5': 13.0, '6': 21.0, '7': 34.0 };
  randwickR1.results = [
    { position: 1, runner_number: 2, name: 'Bayside Spirit', barrier: 2, margin_length: 0.0 },
    { position: 2, runner_number: 1, name: 'River Of Rome', barrier: 4, margin_length: 0.8 },
    { position: 3, runner_number: 3, name: 'Pacific Gold', barrier: 7, margin_length: 1.4 },
    { position: 4, runner_number: 4, name: 'Maroubra Mist', barrier: 1, margin_length: 0.0 }, // tests bogus 0.0L suppression on 4th
    { position: 5, runner_number: 5, name: 'Coogee Rocket', barrier: 6, margin_length: 2.9 },
    { position: 6, runner_number: 6, name: 'Centennial Gem', barrier: 3, margin_length: 4.1 },
    { position: 7, runner_number: 7, name: 'Botany Breeze', barrier: 5, margin_length: 6.2 },
  ];

  // 3. SECOND MEETING: SANDOWN (VIC) — resulted R1 where Top Pick WON + upcoming R4
  const sandownR1 = scoreManualRace({
    meeting_name: 'Sandown',
    tier: 'Metro',
    state: 'VIC',
    date: activeDate,
    race_number: 1,
    race_name: 'Sportsbet Jockey Watch Hcp (BM70)',
    distance: 1000,
    track_condition: 'Good4',
    rail_position: 'True Entire Circuit.',
    wind_speed_kmh: 20,
    wind_effect: 'Strong Tailwind',
    runners: [
      { runner_number: 2, name: 'Stars Of Dom', barrier: 4, weight: 58.0, claim_kg: 2.0, jockey: 'Jackson Radley', trainer: 'Ben, Will & JD Hayes', opening_win: 2.8, live_win: 2.3, speedmap: 'Off Midfield', last_five: '2210x', days_since_run: 14 },
      { runner_number: 6, name: 'Haruhi', barrier: 2, weight: 56.5, claim_kg: 0, jockey: 'Lachlan Neindorf', trainer: 'Amy & Ash Yargi', opening_win: 3.9, live_win: 3.9, speedmap: 'Off Midfield', last_five: '747x1', days_since_run: 22 },
      { runner_number: 5, name: 'Bourne Legacy', barrier: 1, weight: 57.0, claim_kg: 2.0, jockey: 'Emily Pozman', trainer: 'Anthony & Sam Freedman', opening_win: 5.0, live_win: 5.5, speedmap: 'Midfield', last_five: '2412', days_since_run: 13 },
      { runner_number: 4, name: 'Vega Vixen', barrier: 5, weight: 56.0, claim_kg: 0, jockey: 'Jye McNeil', trainer: 'Tony & Calvin McEvoy', opening_win: 6.5, live_win: 6.5, speedmap: 'Leader', last_five: '136x', days_since_run: 192 },
      { runner_number: 1, name: 'Almontego', barrier: 6, weight: 59.0, claim_kg: 0, jockey: 'Jett Stanley', trainer: 'Gavin Bedggood', opening_win: 13.0, live_win: 11.0, speedmap: 'Midfield', last_five: '419x', days_since_run: 133 },
    ],
  });
  sandownR1.race_id = `demo-sandown-r1-${activeDate}`;
  sandownR1.is_manual_upload = false;
  sandownR1.status = 'Final';
  sandownR1.settled = true;
  sandownR1.advertised_start = new Date(Date.now() - 35 * 60000).toISOString();
  sandownR1.final_sp_by_runner = { '2': 2.35, '6': 3.7, '5': 5.5, '4': 7.0, '1': 11.0 };
  sandownR1.results = [
    { position: 1, runner_number: 2, name: 'Stars Of Dom', barrier: 4, margin_length: 0.0, place_dividend: 1.3 },
    { position: 2, runner_number: 5, name: 'Bourne Legacy', barrier: 1, margin_length: 0.5, place_dividend: 1.9 },
    { position: 3, runner_number: 6, name: 'Haruhi', barrier: 2, margin_length: 1.1, place_dividend: 1.5 },
    { position: 4, runner_number: 4, name: 'Vega Vixen', barrier: 5, margin_length: 2.3 },
    { position: 5, runner_number: 1, name: 'Almontego', barrier: 6, margin_length: 4.0 },
  ];

  const randwickMeeting: MeetingDoc = {
    meeting_slug: 'royal-randwick',
    date: activeDate,
    name: 'Royal Randwick',
    display_name: 'Royal Randwick',
    state: 'NSW',
    tier: 'Metro',
    track_condition: 'Soft5',
    track_condition_band: 'Soft',
    rail_position: '+4.5m Entire. (Pent: 6.24)',
    quaddie_races: [6, 7, 8, 9],
    quaddie_ticket: {
      meeting_slug: 'royal-randwick',
      meeting_name: 'Royal Randwick',
      date: activeDate,
      quaddie_races: [6, 7, 8, 9],
      legs: [
        { race_id: randwickR6.race_id, race_number: 6, race_name: randwickR6.name, runner_numbers: [1, 3], runner_names: ['Harbour Sovereign', 'Coastal Drift'] },
        { race_id: 'demo-r7', race_number: 7, race_name: 'Group 3 Fillies Classic', runner_numbers: [2, 4, 7], runner_names: ['Leg 2 A', 'Leg 2 B', 'Leg 2 C'] },
        { race_id: 'demo-r8', race_number: 8, race_name: 'Open Mile 1600m', runner_numbers: [1, 5], runner_names: ['Leg 3 A', 'Leg 3 B'] },
        { race_id: 'demo-r9', race_number: 9, race_name: 'BM78 1400m', runner_numbers: [3, 6, 8], runner_names: ['Leg 4 A', 'Leg 4 B', 'Leg 4 C'] },
      ],
      combinations: 36,
      flexi_pct: 27.78,
      unit_stake: 10,
      display: '1,3 / 2,4,7 / 1,5 / 3,6,8',
    },
    weather: {
      source: 'Open-Meteo (Demo)',
      temperature_c: 22,
      rain_chance_pct: 25,
      rain_expected_mm: 1.2,
      wind_speed_kmh: 17,
      wind_from_deg: 10,
      wind_compass: 'N',
      home_straight_bearing: 355,
      headwind_kmh: 16.4,
      crosswind_kmh: 4.4,
      effect: 'Moderate Headwind',
      pace_bias: 'Favours off-pace sitters & cover',
      summary: '22°C, 25% rain, 17 km/h N',
    },
    meeting_bias: {
      sample_size: 4,
      pace_bias: 'Neutral',
      barrier_bias: 'Inside',
      summary: 'From 4 race(s): Pace=Neutral (2 on-pace / 2 closers), Rail/Draw=Inside (3 inside / 1 wide).',
    },
    race_count: 2,
  };

  const sandownMeeting: MeetingDoc = {
    meeting_slug: 'sandown',
    date: activeDate,
    name: 'Sandown',
    display_name: 'Sandown',
    state: 'VIC',
    tier: 'Metro',
    track_condition: 'Good4',
    track_condition_band: 'Good',
    rail_position: 'True Entire Circuit.',
    quaddie_races: [7, 8, 9, 10],
    weather: {
      source: 'Open-Meteo (Demo)',
      temperature_c: 20,
      rain_chance_pct: 15,
      rain_expected_mm: 0,
      wind_speed_kmh: 20,
      wind_from_deg: 135,
      wind_compass: 'SE',
      home_straight_bearing: 315,
      headwind_kmh: -18,
      crosswind_kmh: 4,
      effect: 'Strong Tailwind',
      pace_bias: 'Favours on-pace runners',
      summary: '20°C, 15% rain, 20 km/h SE',
    },
    meeting_bias: {
      sample_size: 1,
      pace_bias: 'Neutral',
      barrier_bias: 'Neutral',
      summary: 'From 1 race(s): Pace=Neutral.',
    },
    race_count: 1,
  };

  // 34 deterministic settled races across VIC/NSW/QLD/WA/SA (+ 1 non-Core TAS for All Tracks toggle):
  // In Main Tracks (Core 5): 33 resulted races · 32 staked bets (1 skipped odds-on Ipswich R4),
  // spanning Today, 7D, 30D, and >30D, Good/Soft/Heavy, Sprint/Middle/Staying, $1.65–$14.00,
  // partial SP coverage (~72%), real-only Betfair BSP on selected races, and paired shadow_v1_0.
  type DemoSeed = {
    dayOffset: number;
    slug: string;
    venue: string;
    state: string;
    tier: 'Metro' | 'Provincial';
    raceNum: number;
    raceName: string;
    cond: string;
    condBand: 'Good' | 'Soft' | 'Heavy';
    dist: number;
    distBand: 'Sprint' | 'Middle' | 'Staying';
    num: number;
    horse: string;
    live: number;
    sp?: number;
    rated: number;
    won: boolean;
    finish: number;
    skipped?: boolean;
    skipReason?: string;
    bsp?: number;
    shadowWon?: boolean;
    shadowOdds?: number;
    shadowRated?: number;
    exactaWon?: boolean;
    exactaDiv?: number;
  };

  const seeds: DemoSeed[] = [
    // Today (4 Core races: 2W, 2L)
    { dayOffset: 0, slug: 'sandown', venue: 'Sandown', state: 'VIC', tier: 'Metro', raceNum: 1, raceName: 'Jockey Watch Hcp (BM70)', cond: 'Good4', condBand: 'Good', dist: 1000, distBand: 'Sprint', num: 2, horse: 'Stars Of Dom', live: 2.4, sp: 2.35, rated: 2.25, won: true, finish: 1, bsp: 2.52, shadowWon: false, shadowOdds: 3.7, shadowRated: 3.4, exactaWon: true, exactaDiv: 11.4 },
    { dayOffset: 0, slug: 'royal-randwick', venue: 'Royal Randwick', state: 'NSW', tier: 'Metro', raceNum: 1, raceName: 'Boxing Day Sprint (BM78)', cond: 'Good4', condBand: 'Good', dist: 1100, distBand: 'Sprint', num: 1, horse: 'River Of Rome', live: 2.3, sp: 2.15, rated: 2.45, won: false, finish: 2, shadowWon: false, shadowOdds: 2.15, shadowRated: 2.1 },
    { dayOffset: 0, slug: 'eagle-farm', venue: 'Eagle Farm', state: 'QLD', tier: 'Metro', raceNum: 2, raceName: 'Summer Mile (BM75)', cond: 'Soft5', condBand: 'Soft', dist: 1400, distBand: 'Middle', num: 4, horse: 'Moreton Bay', live: 4.4, sp: 4.1, rated: 3.9, won: true, finish: 1, bsp: 4.5, shadowWon: false, shadowOdds: 5.5, shadowRated: 4.8 },
    { dayOffset: 0, slug: 'morphettville', venue: 'Morphettville', state: 'SA', tier: 'Metro', raceNum: 3, raceName: 'Adelaide Cup Prep (BM72)', cond: 'Good4', condBand: 'Good', dist: 1800, distBand: 'Staying', num: 7, horse: 'Barossa Gold', live: 6.5, sp: 6.0, rated: 5.8, won: false, finish: 3, shadowWon: false, shadowOdds: 6.0, shadowRated: 5.9 },

    // -1 day (5 Core races incl. 1 skipped Ipswich R4 < $1.50)
    { dayOffset: -1, slug: 'caulfield', venue: 'Caulfield', state: 'VIC', tier: 'Metro', raceNum: 4, raceName: 'Heath Sprint (BM84)', cond: 'Good3', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 3, horse: 'Yarra Express', live: 3.6, sp: 3.3, rated: 3.2, won: true, finish: 1, bsp: 3.65, shadowWon: true, shadowOdds: 3.3, shadowRated: 3.5, exactaWon: false },
    { dayOffset: -1, slug: 'rosehill', venue: 'Rosehill Gardens', state: 'NSW', tier: 'Metro', raceNum: 5, raceName: 'Parramatta Stakes (BM88)', cond: 'Soft6', condBand: 'Soft', dist: 1500, distBand: 'Middle', num: 5, horse: 'Harbour Tide', live: 5.2, sp: 4.8, rated: 4.6, won: false, finish: 2, shadowWon: false, shadowOdds: 4.8, shadowRated: 5.0 },
    { dayOffset: -1, slug: 'ipswich', venue: 'Ipswich', state: 'QLD', tier: 'Provincial', raceNum: 4, raceName: 'Provincial Class 2', cond: 'Good4', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 7, horse: 'Mystical', live: 1.4, sp: 1.38, rated: 1.42, won: true, finish: 1, skipped: true, skipReason: 'Odds-on below $1.50 minimum floor' },
    { dayOffset: -1, slug: 'ascot', venue: 'Ascot', state: 'WA', tier: 'Metro', raceNum: 6, raceName: 'Swan River Classic', cond: 'Good4', condBand: 'Good', dist: 1600, distBand: 'Middle', num: 6, horse: 'Fremantle Star', live: 7.5, sp: 6.8, rated: 6.4, won: true, finish: 1, bsp: 7.8, shadowWon: false, shadowOdds: 4.2, shadowRated: 4.0 },
    { dayOffset: -1, slug: 'ascot', venue: 'Ascot', state: 'WA', tier: 'Metro', raceNum: 7, raceName: 'Perth Stayers Hcp', cond: 'Good4', condBand: 'Good', dist: 2100, distBand: 'Staying', num: 9, horse: 'Rottnest Reef', live: 11.0, rated: 9.8, won: false, finish: 5, shadowWon: false, shadowOdds: 11.0, shadowRated: 10.5 },

    // -3 days (5 Core races: losing skid day)
    { dayOffset: -3, slug: 'flemington', venue: 'Flemington', state: 'VIC', tier: 'Metro', raceNum: 2, raceName: 'Straight Six Heat', cond: 'Good4', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 4, horse: 'Maribyrnong', live: 3.1, sp: 2.95, rated: 2.85, won: false, finish: 2, shadowWon: false, shadowOdds: 2.95, shadowRated: 3.1 },
    { dayOffset: -3, slug: 'warwick-farm', venue: 'Warwick Farm', state: 'NSW', tier: 'Metro', raceNum: 3, raceName: 'Midweek Mile (BM72)', cond: 'Heavy8', condBand: 'Heavy', dist: 1600, distBand: 'Middle', num: 2, horse: 'Georges River', live: 4.8, sp: 4.5, rated: 4.4, won: false, finish: 4, shadowWon: false, shadowOdds: 4.5, shadowRated: 4.7 },
    { dayOffset: -3, slug: 'doomben', venue: 'Doomben', state: 'QLD', tier: 'Metro', raceNum: 4, raceName: 'Brisbane Dash', cond: 'Soft5', condBand: 'Soft', dist: 1050, distBand: 'Sprint', num: 1, horse: 'Story Bridge', live: 2.2, sp: 2.1, rated: 2.15, won: true, finish: 1, bsp: 2.28, shadowWon: true, shadowOdds: 2.1, shadowRated: 2.2 },
    { dayOffset: -3, slug: 'morphettville', venue: 'Morphettville', state: 'SA', tier: 'Metro', raceNum: 5, raceName: 'Torrens Fillies Hcp', cond: 'Good4', condBand: 'Good', dist: 1400, distBand: 'Middle', num: 8, horse: 'Glenelg Breeze', live: 8.5, rated: 7.9, won: false, finish: 6, shadowWon: false, shadowOdds: 8.5, shadowRated: 8.2 },
    { dayOffset: -3, slug: 'belmont', venue: 'Belmont', state: 'WA', tier: 'Metro', raceNum: 6, raceName: 'Westspeed Sprint', cond: 'Good4', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 3, horse: 'Cottesloe Sun', live: 3.9, sp: 3.8, rated: 3.6, won: false, finish: 3, shadowWon: false, shadowOdds: 3.8, shadowRated: 4.1 },

    // -5 days (5 Core races: strong Saturday)
    { dayOffset: -5, slug: 'moonee-valley', venue: 'Moonee Valley', state: 'VIC', tier: 'Metro', raceNum: 5, raceName: 'Valley 1200m Dash', cond: 'Good4', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 5, horse: 'Essendon Flyer', live: 3.8, sp: 3.5, rated: 3.3, won: true, finish: 1, bsp: 3.85, shadowWon: true, shadowOdds: 3.5, shadowRated: 3.6, exactaWon: true, exactaDiv: 14.2 },
    { dayOffset: -5, slug: 'royal-randwick', venue: 'Royal Randwick', state: 'NSW', tier: 'Metro', raceNum: 6, raceName: 'Villiers Lead-Up (BM88)', cond: 'Soft5', condBand: 'Soft', dist: 1400, distBand: 'Middle', num: 6, horse: 'Coogee Crown', live: 6.0, sp: 5.4, rated: 5.1, won: true, finish: 1, bsp: 6.2, shadowWon: false, shadowOdds: 3.9, shadowRated: 3.8 },
    { dayOffset: -5, slug: 'eagle-farm', venue: 'Eagle Farm', state: 'QLD', tier: 'Metro', raceNum: 7, raceName: 'Hamilton Mile', cond: 'Good4', condBand: 'Good', dist: 1600, distBand: 'Middle', num: 3, horse: 'Stradbroke Jet', live: 2.9, sp: 2.75, rated: 2.7, won: false, finish: 2, shadowWon: false, shadowOdds: 2.75, shadowRated: 2.9 },
    { dayOffset: -5, slug: 'ascot', venue: 'Ascot', state: 'WA', tier: 'Metro', raceNum: 8, raceName: 'Railway Consolation', cond: 'Good4', condBand: 'Good', dist: 1800, distBand: 'Staying', num: 10, horse: 'Kimberley Crest', live: 12.0, sp: 11.0, rated: 10.2, won: true, finish: 1, shadowWon: false, shadowOdds: 5.5, shadowRated: 5.2 },
    { dayOffset: -5, slug: 'morphettville', venue: 'Morphettville', state: 'SA', tier: 'Metro', raceNum: 4, raceName: 'Fleurieu Sprint', cond: 'Soft5', condBand: 'Soft', dist: 1100, distBand: 'Sprint', num: 2, horse: 'McLaren Vale', live: 4.2, rated: 4.0, won: false, finish: 5, shadowWon: false, shadowOdds: 4.2, shadowRated: 4.5 },

    // -9 days (5 Core races — inside 30D, outside 7D)
    { dayOffset: -9, slug: 'sandown', venue: 'Sandown', state: 'VIC', tier: 'Metro', raceNum: 6, raceName: 'Lakeside Stayers (BM78)', cond: 'Good4', condBand: 'Good', dist: 2100, distBand: 'Staying', num: 4, horse: 'Dandenong Peak', live: 4.5, sp: 4.2, rated: 4.0, won: true, finish: 1, shadowWon: true, shadowOdds: 4.2, shadowRated: 4.4 },
    { dayOffset: -9, slug: 'canterbury', venue: 'Canterbury Park', state: 'NSW', tier: 'Metro', raceNum: 5, raceName: 'Evening Sprint (BM72)', cond: 'Heavy8', condBand: 'Heavy', dist: 1100, distBand: 'Sprint', num: 1, horse: 'Cooks River', live: 2.7, sp: 2.6, rated: 2.55, won: false, finish: 3, shadowWon: false, shadowOdds: 2.6, shadowRated: 2.7 },
    { dayOffset: -9, slug: 'sunshine-coast', venue: 'Sunshine Coast', state: 'QLD', tier: 'Provincial', raceNum: 6, raceName: 'Caloundra Cup Heat', cond: 'Soft6', condBand: 'Soft', dist: 1800, distBand: 'Staying', num: 7, horse: 'Noosa Heads', live: 5.8, rated: 5.3, won: false, finish: 4, shadowWon: false, shadowOdds: 5.8, shadowRated: 5.9 },
    { dayOffset: -9, slug: 'morphettville', venue: 'Morphettville', state: 'SA', tier: 'Metro', raceNum: 7, raceName: 'Port Adelaide Classic', cond: 'Good4', condBand: 'Good', dist: 1400, distBand: 'Middle', num: 3, horse: 'Semaphore Bay', live: 3.4, sp: 3.1, rated: 3.0, won: true, finish: 1, shadowWon: false, shadowOdds: 4.6, shadowRated: 4.3 },
    { dayOffset: -9, slug: 'ascot', venue: 'Ascot', state: 'WA', tier: 'Metro', raceNum: 5, raceName: 'Guildford Mile', cond: 'Good4', condBand: 'Good', dist: 1600, distBand: 'Middle', num: 8, horse: 'Subiaco Spirit', live: 9.0, rated: 8.2, won: false, finish: 7, shadowWon: false, shadowOdds: 9.0, shadowRated: 8.8 },

    // -16 days (5 Core races — inside 30D)
    { dayOffset: -16, slug: 'caulfield', venue: 'Caulfield', state: 'VIC', tier: 'Metro', raceNum: 7, raceName: 'Bletchingly Warmup', cond: 'Soft5', condBand: 'Soft', dist: 1200, distBand: 'Sprint', num: 2, horse: 'Brighton Pier', live: 2.1, sp: 1.95, rated: 1.9, won: true, finish: 1, shadowWon: true, shadowOdds: 1.95, shadowRated: 2.0 },
    { dayOffset: -16, slug: 'rosehill', venue: 'Rosehill Gardens', state: 'NSW', tier: 'Metro', raceNum: 8, raceName: 'Civic Stakes (BM94)', cond: 'Good4', condBand: 'Good', dist: 1400, distBand: 'Middle', num: 6, horse: 'Balmain Tiger', live: 5.5, sp: 5.0, rated: 4.8, won: false, finish: 2, shadowWon: false, shadowOdds: 5.0, shadowRated: 5.3 },
    { dayOffset: -16, slug: 'doomben', venue: 'Doomben', state: 'QLD', tier: 'Metro', raceNum: 6, raceName: 'Tattersalls Mile', cond: 'Heavy9', condBand: 'Heavy', dist: 1600, distBand: 'Middle', num: 5, horse: 'Teneriffe Mist', live: 7.0, sp: 6.5, rated: 6.1, won: false, finish: 5, shadowWon: false, shadowOdds: 6.5, shadowRated: 6.8 },
    { dayOffset: -16, slug: 'morphettville', venue: 'Morphettville', state: 'SA', tier: 'Metro', raceNum: 6, raceName: 'Clare Valley Stayers', cond: 'Good4', condBand: 'Good', dist: 2000, distBand: 'Staying', num: 4, horse: 'Victor Harbor', live: 3.8, rated: 3.6, won: false, finish: 3, shadowWon: false, shadowOdds: 3.8, shadowRated: 3.9 },
    { dayOffset: -16, slug: 'ascot', venue: 'Ascot', state: 'WA', tier: 'Metro', raceNum: 7, raceName: 'Scarborough Sprint', cond: 'Good4', condBand: 'Good', dist: 1000, distBand: 'Sprint', num: 1, horse: 'Mandurah Flash', live: 2.6, sp: 2.45, rated: 2.4, won: true, finish: 1, shadowWon: true, shadowOdds: 2.45, shadowRated: 2.55 },

    // -35 days (4 Core races — outside 30D, visible in All)
    { dayOffset: -35, slug: 'flemington', venue: 'Flemington', state: 'VIC', tier: 'Metro', raceNum: 7, raceName: 'Spring Finale (BM90)', cond: 'Good4', condBand: 'Good', dist: 1600, distBand: 'Middle', num: 3, horse: 'St Kilda Road', live: 4.0, sp: 3.7, rated: 3.6, won: true, finish: 1, shadowWon: false, shadowOdds: 4.8, shadowRated: 4.5 },
    { dayOffset: -35, slug: 'royal-randwick', venue: 'Royal Randwick', state: 'NSW', tier: 'Metro', raceNum: 8, raceName: 'Kensington Mile', cond: 'Soft6', condBand: 'Soft', dist: 1600, distBand: 'Middle', num: 7, horse: 'Bronte Swell', live: 8.0, rated: 7.4, won: false, finish: 4, shadowWon: false, shadowOdds: 8.0, shadowRated: 8.1 },
    { dayOffset: -35, slug: 'eagle-farm', venue: 'Eagle Farm', state: 'QLD', tier: 'Metro', raceNum: 5, raceName: 'Newstead Sprint', cond: 'Good4', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 2, horse: 'Kangaroo Point', live: 3.2, sp: 3.0, rated: 2.95, won: false, finish: 2, shadowWon: false, shadowOdds: 3.0, shadowRated: 3.2 },
    { dayOffset: -35, slug: 'ascot', venue: 'Ascot', state: 'WA', tier: 'Metro', raceNum: 6, raceName: 'Karrakatta Warmup', cond: 'Good4', condBand: 'Good', dist: 1200, distBand: 'Sprint', num: 5, horse: 'Broome Pearl', live: 13.5, sp: 12.0, rated: 11.4, won: false, finish: 6, shadowWon: false, shadowOdds: 12.0, shadowRated: 11.9 },

    // Non-Core TAS race (only visible when user toggles "All Tracks")
    { dayOffset: -2, slug: 'hobart', venue: 'Hobart', state: 'TAS', tier: 'Provincial', raceNum: 5, raceName: 'Derwent Valley Hcp', cond: 'Soft5', condBand: 'Soft', dist: 1400, distBand: 'Middle', num: 4, horse: 'Tamar Spirit', live: 4.6, sp: 4.4, rated: 4.2, won: true, finish: 1, shadowWon: true, shadowOdds: 4.4, shadowRated: 4.5 },
  ];

  const demoSettlements: SettlementDoc[] = seeds.map((s, idx) => {
    const raceDate = offsetIsoDate(todayIso, s.dayOffset);
    const settledOdds = s.sp ?? s.live;
    const ret = s.skipped ? 0 : s.won ? Math.round(10 * settledOdds * 100) / 100 : 0;
    const profit = s.skipped ? 0 : Math.round((ret - 10) * 100) / 100;
    const shOdds = s.shadowOdds ?? settledOdds;
    const shRet = s.shadowWon ? Math.round(10 * shOdds * 100) / 100 : 0;
    const shProfit = Math.round((shRet - 10) * 100) / 100;

    return {
      settlement_id: `demo-settle-${idx + 1}`,
      kind: 'race',
      model_version: raceDate >= '2027-01-01' ? 'v2.0' : 'v1.2',
      race_id:
        idx === 0
          ? sandownR1.race_id
          : idx === 1
          ? randwickR1.race_id
          : `demo-${s.slug}-r${s.raceNum}-${raceDate}`,
      date: raceDate,
      meeting_slug: s.slug,
      meeting_name: s.venue,
      state: s.state,
      tier: s.tier,
      race_number: s.raceNum,
      race_name: s.raceName,
      track_condition: s.cond,
      track_condition_band: s.condBand,
      distance: s.dist,
      distance_band: s.distBand,
      fluc_direction: s.sp && s.sp < s.live ? 'Firmer' : 'Steady',
      top4_order: [s.won ? s.num : 1, s.won ? 5 : s.num, 6, 4],
      win_skipped_reason: s.skipped ? s.skipReason : undefined,
      win_all: s.skipped
        ? {
            category: 'win_all',
            runner_number: s.num,
            runner_name: s.horse,
            stake: 0,
            won: false,
            skipped: true,
            skip_reason: s.skipReason,
            finish_position: s.finish,
            settled_odds: settledOdds,
            tote_sp: s.sp,
            return: 0,
            profit: 0,
            is_value_overlay: false,
            rated_price: s.rated,
            live_price: s.live,
            fluc_direction: 'Firmer',
            fluc_pct: 5.0,
          }
        : {
            category: 'win_all',
            runner_number: s.num,
            runner_name: s.horse,
            stake: 10,
            won: s.won,
            finish_position: s.finish,
            settled_odds: settledOdds,
            tote_sp: s.sp,
            return: ret,
            profit,
            is_value_overlay: false,
            rated_price: s.rated,
            live_price: s.live,
            fluc_direction: s.sp && s.sp < s.live ? 'Firmer' : 'Steady',
            fluc_pct: s.sp && s.sp < s.live ? 10.5 : 0,
          },
      top_runner_factor_scores: {
        weather_ground: 5.4 + (idx % 4) * 0.6,
        adjusted_sectionals: s.won ? 7.6 : 5.4,
        speedmap_pace: s.won ? 7.2 : 5.2,
        market_fluc: s.sp && s.sp < s.live ? 6.8 : 5.0,
        gear_changes: 5.0, // Deliberately constant for Evidently-style Constant factor badge check
        youtube_transcripts: idx % 3 === 0 ? 7.2 : 5.0,
        injury_history: idx % 2 === 0 ? 5.8 : 4.6,
        turf_press_intel: idx % 4 === 0 ? 6.5 : 5.0,
      },
      top_runner_factor_populated: {
        weather_ground: true,
        adjusted_sectionals: true,
        speedmap_pace: true,
        market_fluc: true,
        gear_changes: true,
        youtube_transcripts: idx % 3 === 0,
        injury_history: true,
        turf_press_intel: idx % 4 === 0,
      },
      win_overlay: null,
      exacta:
        s.exactaWon !== undefined
          ? {
              category: 'exacta',
              display: `${s.num} / 5,6`,
              combinations: 2,
              flexi_pct: 500,
              stake: 10,
              won: s.exactaWon,
              dividend: s.exactaDiv ?? 0,
              return: s.exactaWon && s.exactaDiv ? Math.round(s.exactaDiv * 5 * 100) / 100 : 0,
              profit:
                s.exactaWon && s.exactaDiv
                  ? Math.round((s.exactaDiv * 5 - 10) * 100) / 100
                  : -10,
            }
          : undefined,
      trifecta:
        s.exactaWon !== undefined
          ? {
              category: 'trifecta',
              display: `${s.num},5 / ${s.num},5,6,4 / ${s.num},5,6,4,1`,
              combinations: 18,
              flexi_pct: 55.56,
              stake: 10,
              won: Boolean(s.exactaWon && idx === 0),
              dividend: s.exactaWon && idx === 0 ? 48.6 : 0,
              return: s.exactaWon && idx === 0 ? Math.round(48.6 * 0.5556 * 100) / 100 : 0,
              profit:
                s.exactaWon && idx === 0
                  ? Math.round((48.6 * 0.5556 - 10) * 100) / 100
                  : -10,
            }
          : undefined,
      shadow_v1_0: s.skipped
        ? undefined
        : {
            model_version: 'v1.0',
            top_runner_number: s.won === Boolean(s.shadowWon) ? s.num : (s.num % 10) + 1,
            top_runner_name: s.won === Boolean(s.shadowWon) ? s.horse : `${s.horse} Alt`,
            rank_changed: Boolean(s.won !== Boolean(s.shadowWon)),
            win_all: {
              category: 'win_all',
              runner_number: s.won === Boolean(s.shadowWon) ? s.num : (s.num % 10) + 1,
              runner_name: s.won === Boolean(s.shadowWon) ? s.horse : `${s.horse} Alt`,
              stake: 10,
              won: Boolean(s.shadowWon),
              finish_position: s.shadowWon ? 1 : 3,
              settled_odds: shOdds,
              tote_sp: s.sp,
              return: shRet,
              profit: shProfit,
              is_value_overlay: false,
              rated_price: s.shadowRated ?? s.rated + 0.25,
              live_price: s.live,
              fluc_direction: 'Steady',
              fluc_pct: 0,
            },
          },
      bsp_reconciled: false,
    };
  });

  // Additional upcoming multi-state cards for Today Hub (Next to Jump, Best Leans + $251 cap guard + $26 longshot, Movers)
  const sandownR4 = scoreManualRace({
    meeting_name: 'Sandown',
    tier: 'Metro',
    state: 'VIC',
    date: activeDate,
    race_number: 4,
    race_name: 'Lakeside Classic Mile (BM78)',
    distance: 1600,
    track_condition: 'Good4',
    rail_position: 'True Entire Circuit.',
    wind_speed_kmh: 18,
    wind_effect: 'Moderate Tailwind',
    runners: [
      { runner_number: 3, name: 'Yarra Sovereign', barrier: 2, weight: 58.0, claim_kg: 0, jockey: 'Blake Shinn', trainer: 'Ben, Will & JD Hayes', opening_win: 5.5, live_win: 3.6, speedmap: 'On-Pace', last_five: '1121', days_since_run: 14 },
      { runner_number: 1, name: 'Brighton Dash', barrier: 5, weight: 59.0, claim_kg: 0, jockey: 'Jamie Kah', trainer: 'Ciaron Maher', opening_win: 2.8, live_win: 3.9, speedmap: 'Leader', last_five: '2132', days_since_run: 21 },
      { runner_number: 6, name: 'St Kilda Breeze', barrier: 4, weight: 56.0, claim_kg: 1.5, jockey: 'Ethan Brown', trainer: 'Mick Price', opening_win: 7.0, live_win: 6.5, speedmap: 'Midfield', last_five: '3241', days_since_run: 18 },
      { runner_number: 8, name: 'Port Phillip', barrier: 8, weight: 54.5, claim_kg: 0, jockey: 'Craig Williams', trainer: 'Chris Waller', opening_win: 14.0, live_win: 11.0, speedmap: 'Backmarker', last_five: '5423', days_since_run: 24 },
    ],
  });
  sandownR4.race_id = `demo-sandown-r4-${activeDate}`;
  sandownR4.is_manual_upload = false;
  sandownR4.advertised_start = new Date(Date.now() + 14 * 60000).toISOString();

  const eagleFarmR5 = scoreManualRace({
    meeting_name: 'Eagle Farm',
    tier: 'Metro',
    state: 'QLD',
    date: activeDate,
    race_number: 5,
    race_name: 'Brisbane Summer Plate (BM85)',
    distance: 1400,
    track_condition: 'Soft5',
    rail_position: '+3m Entire',
    wind_speed_kmh: 14,
    wind_effect: 'Light Crosswind',
    runners: [
      { runner_number: 2, name: 'Moreton Crown', barrier: 3, weight: 58.5, claim_kg: 0, jockey: 'Ryan Maloney', trainer: 'Tony Gollan', opening_win: 4.4, live_win: 3.3, speedmap: 'On-Pace', last_five: '1211', days_since_run: 14 },
      { runner_number: 5, name: 'Stradbroke Wave', barrier: 1, weight: 56.5, claim_kg: 0, jockey: 'James Orman', trainer: 'Robert Heathcote', opening_win: 3.6, live_win: 4.8, speedmap: 'Leader', last_five: '2143', days_since_run: 20 },
      { runner_number: 3, name: 'Hamilton Jet', barrier: 4, weight: 57.0, claim_kg: 0, jockey: 'Ben Thompson', trainer: 'Chris Munce', opening_win: 5.5, live_win: 5.2, speedmap: 'On-Pace', last_five: '3122', days_since_run: 16 },
      { runner_number: 7, name: 'Newstead Pride', barrier: 2, weight: 55.5, claim_kg: 0, jockey: 'Kyle Wilson-Taylor', trainer: 'Stuart Kendrick', opening_win: 7.5, live_win: 6.5, speedmap: 'Midfield', last_five: '4213', days_since_run: 18 },
      { runner_number: 8, name: 'Ascot Vale', barrier: 7, weight: 55.0, claim_kg: 0, jockey: 'Cejay Graham', trainer: 'Liam Birchley', opening_win: 9.0, live_win: 8.5, speedmap: 'Off Pace', last_five: '5324', days_since_run: 22 },
      { runner_number: 11, name: 'Bribie Runner', barrier: 9, weight: 54.5, claim_kg: 0, jockey: 'Emily Lang', trainer: 'David Vandyke', opening_win: 11.0, live_win: 12.0, speedmap: 'Backmarker', last_five: '6432', days_since_run: 25 },
      { runner_number: 9, name: 'Longshot Value', barrier: 6, weight: 54.0, claim_kg: 0, jockey: 'Angela Jones', trainer: 'Kelly Schweida', opening_win: 31.0, live_win: 26.0, speedmap: 'Midfield', last_five: '2134', days_since_run: 14 },
      { runner_number: 14, name: 'Pre3B Cap Roughie', barrier: 12, weight: 54.0, claim_kg: 0, jockey: 'TBA', trainer: 'Local Trainer', opening_win: 251.0, live_win: 251.0, speedmap: 'Backmarker', last_five: '9080', days_since_run: 45 },
    ],
  });
  eagleFarmR5.race_id = `demo-eagle-farm-r5-${activeDate}`;
  eagleFarmR5.is_manual_upload = false;
  eagleFarmR5.advertised_start = new Date(Date.now() + 36 * 60000).toISOString();
  // Explicitly inject both a genuine $26 longshot lean AND a pre-3B $251 bogus overlay to test Today UI guard
  for (const sr of eagleFarmR5.scored_runners) {
    if (sr.runner_number === 2) {
      sr.price_flucs = [4.4, 4.0, 3.6, 3.3];
    }
    if (sr.runner_number === 7) {
      sr.price_flucs = [7.5, 8.0, 7.0, 6.5];
    }
    if (sr.runner_number === 9) {
      sr.live_win = 26.0;
      sr.rated_price = 18.0;
      sr.probabilities = { ...sr.probabilities, win: 0.056 }; // clearly > pNoVig (~0.032) -> genuine $21+ longshot lean!
    }
    if (sr.runner_number === 14) {
      sr.live_win = 251.0;
      sr.rated_price = 151.0;
      sr.is_value_overlay = true; // stale pre-3B cap bug flag — MUST be rejected!
      sr.probabilities = { ...sr.probabilities, win: 0.0015 };
    }
  }

  const eagleFarmMeeting: MeetingDoc = {
    meeting_slug: 'eagle-farm',
    date: activeDate,
    name: 'Eagle Farm',
    display_name: 'Eagle Farm',
    state: 'QLD',
    tier: 'Metro',
    track_condition: 'Soft5',
    track_condition_band: 'Soft',
    rail_position: '+3m Entire',
    quaddie_races: [5, 6, 7, 8],
    weather: {
      source: 'Open-Meteo (Demo)',
      temperature_c: 27,
      rain_chance_pct: 35,
      rain_expected_mm: 1.8,
      wind_speed_kmh: 14,
      wind_from_deg: 65,
      wind_compass: 'ENE',
      home_straight_bearing: 15,
      headwind_kmh: 8,
      crosswind_kmh: 11,
      effect: 'Light Crosswind',
      pace_bias: 'Neutral',
      summary: '27°C, 35% rain, 14 km/h ENE',
    },
    meeting_bias: {
      sample_size: 3,
      pace_bias: 'On-Pace',
      barrier_bias: 'Neutral',
      summary: 'From 3 races: On-pace runners holding firm into the straight.',
    },
    race_count: 1,
  };

  // Attach locked_audit_23pt (including constant gear_changes=5.0) to settled audit races for Model full-field audit check
  const attachAudit = (race: RaceDoc) => {
    for (const sr of race.scored_runners) {
      sr.locked_audit_23pt = [
        ...(sr.audit_23pt || []),
        {
          key: 'gear_changes',
          label: 'Gear Changes',
          category: 'Form',
          weight: 0,
          score: 5.0,
          weighted_points: 0,
          has_data: true,
          populated: true,
          reason: 'No gear change.',
        },
      ];
    }
    return race;
  };

  const settledAuditRaces = [attachAudit(randwickR1), attachAudit(sandownR1)];

  // Past-jumped unsettled race (jumped 5m ago, awaiting official results) -> tests Awaiting Result strip
  const sandownR3 = scoreManualRace({
    meeting_name: 'Sandown',
    tier: 'Metro',
    state: 'VIC',
    date: activeDate,
    race_number: 3,
    race_name: 'Boxing Day Maiden 1300m',
    distance: 1300,
    track_condition: 'Good4',
    rail_position: 'True Entire Circuit.',
    wind_speed_kmh: 16,
    wind_effect: 'Light Tailwind',
    runners: [
      { runner_number: 1, name: 'Just Jumped Fav', barrier: 2, weight: 58.0, claim_kg: 0, jockey: 'Blake Shinn', trainer: 'Ciaron Maher', opening_win: 3.2, live_win: 2.5, speedmap: 'Leader', last_five: '223', days_since_run: 14 },
      { runner_number: 2, name: 'Awaiting Second', barrier: 5, weight: 57.0, claim_kg: 0, jockey: 'Jamie Kah', trainer: 'Ben, Will & JD Hayes', opening_win: 4.5, live_win: 4.2, speedmap: 'On-Pace', last_five: '342', days_since_run: 21 },
    ],
  });
  sandownR3.race_id = `demo-sandown-r3-${activeDate}`;
  sandownR3.is_manual_upload = false;
  sandownR3.advertised_start = new Date(Date.now() - 5 * 60000).toISOString();

  // All-completed evening date (`prevDateIso`): 0 upcoming races -> triggers Today Day Recap mode!
  const isPrevDateCompleted = activeDate === prevDateIso;
  const activeMeetings = isPrevDateCompleted
    ? [randwickMeeting, sandownMeeting]
    : [randwickMeeting, sandownMeeting, eagleFarmMeeting];
  const activeRaces = isPrevDateCompleted
    ? [randwickR1, sandownR1]
    : [randwickR6, randwickR1, sandownR1, sandownR3, sandownR4, eagleFarmR5];

  return {
    availableDates: [todayIso, prevDateIso],
    meetings: activeMeetings,
    races: activeRaces,
    auditRaces: settledAuditRaces,
    settlements: demoSettlements,
  };
}
