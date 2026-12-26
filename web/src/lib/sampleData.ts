import { scoreManualRace } from './localScorer23pt';
import type { MeetingDoc, RaceDoc, SettlementDoc } from './types';

const todayIso = new Date().toISOString().slice(0, 10);
const prevDateIso = (() => {
  const d = new Date();
  d.setDate(d.getDate() - 1);
  return d.toISOString().slice(0, 10);
})();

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
  randwickR6.advertised_start = new Date(Date.now() + 40 * 60000).toISOString();

  // Mark 2 scratched runners + attach rich histories & edge cases
  for (const r of randwickR6.scored_runners) {
    if (r.runner_number === 11 || r.runner_number === 12) {
      r.is_scratched = true;
    }
    if (r.runner_number === 1) {
      r.days_since_last_run = 14;
      r.form_comment =
        'HARBOUR SOVEREIGN (1) was held up at a vital stage at Randwick last start before surging late for second. Gets blinkers first time from a sweet gate and looks primed to peak third-up.';
      r.recent_history = [
        { type: 'race', date: '2026-12-12', track: 'RAND', distance_m: 1200, track_condition: 'Soft 5', class_label: 'BM88', finish_pos: 2, field_size: 11, margin_l: 0.3, barrier: 6, weight_kg: 58.0, jockey: 'J. McDonald', starting_price: 3.4 },
        { type: 'race', date: '2026-11-28', track: 'RHIL', distance_m: 1100, track_condition: 'Good 4', class_label: 'BM78', finish_pos: 1, field_size: 10, margin_l: 0.0, barrier: 3, weight_kg: 57.5, jockey: 'J. McDonald', starting_price: 2.9, is_spell_before: true },
        { type: 'trial', date: '2026-11-12', track: 'RHIL', distance_m: 900, track_condition: 'Good 4', finish_pos: 1, field_size: 8, margin_l: 0.0 },
        { type: 'race', date: '2026-07-18', track: 'RAND', distance_m: 1200, track_condition: 'Heavy 8', class_label: 'BM78', finish_pos: 1, field_size: 12, margin_l: 0.0, barrier: 4, weight_kg: 56.0, starting_price: 4.2 },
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

  const demoSettlements: SettlementDoc[] = [
    {
      settlement_id: 'demo-settle-1',
      kind: 'race',
      model_version: 'v1.2',
      race_id: sandownR1.race_id,
      date: todayIso,
      meeting_slug: 'sandown',
      meeting_name: 'Sandown',
      tier: 'Metro',
      race_number: 1,
      race_name: 'Sportsbet Jockey Watch Hcp (BM70)',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      distance: 1000,
      distance_band: 'Sprint',
      fluc_direction: 'Firmer',
      top4_order: [2, 5, 6, 4],
      win_all: {
        category: 'win_all',
        runner_number: 2,
        runner_name: 'Stars Of Dom',
        stake: 10,
        won: true,
        finish_position: 1,
        settled_odds: 2.35,
        tote_sp: 2.35,
        betfair_bsp: 2.52,
        return: 23.5,
        profit: 13.5,
        is_value_overlay: false,
        rated_price: 2.46,
        live_price: 2.4,
        fluc_direction: 'Firmer',
        fluc_pct: 18.2,
      },
      win_overlay: null,
      exacta: {
        category: 'exacta',
        display: '2 / 5,6',
        combinations: 2,
        flexi_pct: 500,
        stake: 10,
        won: true,
        dividend: 11.4,
        return: 57,
        profit: 47,
      },
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 6,
        top_runner_name: 'Haruhi',
        rank_changed: true,
        win_all: {
          category: 'win_all',
          runner_number: 6,
          runner_name: 'Haruhi',
          stake: 10,
          won: false,
          finish_position: 3,
          settled_odds: 3.7,
          tote_sp: 3.7,
          return: 0,
          profit: -10,
          is_value_overlay: false,
          rated_price: 3.4,
          live_price: 3.9,
          fluc_direction: 'Steady',
          fluc_pct: 0,
        },
      },
      bsp_reconciled: true,
    },
    {
      settlement_id: 'demo-settle-2',
      kind: 'race',
      model_version: 'v1.2',
      race_id: randwickR1.race_id,
      date: todayIso,
      meeting_slug: 'royal-randwick',
      meeting_name: 'Royal Randwick',
      tier: 'Metro',
      race_number: 1,
      race_name: 'Boxing Day Sprint (BM78)',
      track_condition: 'Good4',
      track_condition_band: 'Good',
      distance: 1100,
      distance_band: 'Sprint',
      fluc_direction: 'Firmer',
      top4_order: [2, 1, 3, 4],
      win_all: {
        category: 'win_all',
        runner_number: 1,
        runner_name: 'River Of Rome',
        stake: 10,
        won: false,
        finish_position: 2,
        settled_odds: 2.15,
        tote_sp: 2.15,
        return: 0,
        profit: -10,
        is_value_overlay: false,
        rated_price: 2.5,
        live_price: 2.3,
        fluc_direction: 'Firmer',
        fluc_pct: 12.1,
      },
      win_overlay: null,
      shadow_v1_0: {
        model_version: 'v1.0',
        top_runner_number: 1,
        top_runner_name: 'River Of Rome',
        rank_changed: false,
        win_all: {
          category: 'win_all',
          runner_number: 1,
          runner_name: 'River Of Rome',
          stake: 10,
          won: false,
          finish_position: 2,
          settled_odds: 2.15,
          tote_sp: 2.15,
          return: 0,
          profit: -10,
          is_value_overlay: false,
          rated_price: 2.1,
          live_price: 2.3,
          fluc_direction: 'Firmer',
          fluc_pct: 12.1,
        },
      },
      bsp_reconciled: false,
    },
  ];

  // Default Royal Randwick R6 (Upcoming 12-runner race) first, R1 (Resulted full-field race) alongside!
  return {
    availableDates: [todayIso, prevDateIso],
    meetings: [randwickMeeting, sandownMeeting],
    races: [randwickR6, randwickR1, sandownR1],
    settlements: demoSettlements,
  };
}
