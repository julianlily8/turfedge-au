export interface AuditFactor {
  key: string;
  label: string;
  category: string;
  weight: number;
  score: number;
  weighted_points: number;
  has_data: boolean;
  populated?: boolean;
  wind_kph?: number | null;
  reason: string;
}

export interface MarketFluc {
  opening_win: number;
  opening_win_raw?: number;
  opening_win_adj?: number;
  live_win: number;
  opening_implied_prob: number;
  live_implied_prob: number;
  implied_prob_delta_pct: number;
  fluc_pct: number;
  real_move_pct?: number;
  total_win_deduction?: number;
  effective_deduction_cents?: number;
  is_price_capped?: boolean;
  deduction_ratio?: number;
  direction: 'Firmer' | 'Drifter' | 'Steady';
}

export interface RunnerProbabilities {
  win: number;
  top2: number;
  top3: number;
  top4: number;
  top10: number;
}

export interface RecentStart {
  type: 'race' | 'trial' | 'jumpout';
  date: string; // YYYY-MM-DD
  track: string;
  distance_m?: number;
  track_condition?: string;
  class_label?: string;
  class_code?: string;
  class_raw?: string;
  age_restriction?: string;
  sex_restriction?: string;
  qualifiers?: string[];
  finish_pos?: number;
  field_size?: number;
  margin_l?: number;
  barrier?: number;
  weight_kg?: number;
  jockey?: string;
  claim_kg?: number;
  winner_name?: string;
  winner_weight_kg?: number;
  second_place_name?: string;
  second_weight_kg?: number;
  race_time?: string;
  last_600m?: string;
  prize_money?: number;
  pos_800m?: number;
  pos_400m?: number;
  starting_price?: number;
  is_spell_before?: boolean;
  is_dead_heat?: boolean;
  protest_outcome?: 'upheld' | 'dismissed' | 'promoted' | 'relegated' | string | null;
}

export interface RunnerFormStats {
  career?: string;
  track?: string;
  distance?: string;
  track_distance?: string;
  firm?: string;
  good?: string;
  soft?: string;
  heavy?: string;
  synthetic?: string;
  first_up?: string;
  second_up?: string;
  third_up?: string;
  fourth_up?: string;
  jumps_record?: string;
}

export interface StatBucket {
  number_of_starts?: number;
  number_of_wins?: number;
  number_of_seconds?: number;
  number_of_thirds?: number;
  number_of_placings?: number;
}

export interface LegacyTrialRun {
  date?: string;
  venue?: string;
  distance?: number;
  position?: number;
  starters?: number;
  margin?: number;
  kind?: string;
  source?: string;
  track_condition?: string;
}

export interface PriceHistoryPoint {
  ts: string;
  price: number;
}

export interface ScoredRunner {
  entrant_id?: string;
  rank: number;
  runner_number: number;
  name: string;
  barrier: number;
  is_scratched?: boolean;
  jockey: string;
  trainer: string;
  trainer_location?: string;
  apprentice_claim_kg: number;
  weight_allocated: number;
  weight_carried: number;
  gear: string;
  sire: string;
  dam: string;
  breeding?: string;
  age?: number;
  sex?: string;
  colour?: string;
  prize_money?: number;
  last_twenty_starts: string;
  silk_url?: string;
  opening_win: number;
  live_win: number;
  live_place?: number;
  top_fluc?: number | null;
  flucs?: number[];
  price_flucs?: number[];
  price_history?: PriceHistoryPoint[];
  rated_price: number;
  is_value_overlay: boolean;
  edge_pct: number;
  no_vig_edge_pct?: number;
  speedmap_label: string;
  settling_lengths?: number | null;
  composite_score: number;
  market_fluc: MarketFluc;
  probabilities: RunnerProbabilities;
  audit_23pt: AuditFactor[];
  locked_audit_23pt?: AuditFactor[];
  locked_composite_score?: number | null;
  ai_note?: string;
  form_comment?: string | null;
  race_preview_note?: string | null;
  last_run_date?: string | null;
  days_since_last_run?: number | null;
  career_starts?: number | null;
  is_debutant?: boolean | null;
  form_stats?: RunnerFormStats;
  ra_horsecode?: string;
  past_performance_stats?: {
    jockey?: StatBucket;
    [key: string]: StatBucket | undefined;
  };
  jockey_stats?: {
    last_50_starts?: StatBucket;
    trainer?: StatBucket;
    [key: string]: StatBucket | undefined;
  };
  recent_history?: RecentStart[];
  trial_runs?: LegacyTrialRun[];
  win_deduction_cents?: number | null;
  place_deduction_cents?: number | null;
  scratch_time_utc?: string | null;
  deduction_source?: 'official' | 'estimated' | null;
  deduction_status?: DeductionStatus;
}

export type DeductionStatus = 'applied' | 'none' | 'pre_market' | 'unknown';

export interface ScratchedRunnerInfo {
  runner_number: number;
  name: string;
  barrier?: number;
  jockey?: string;
  trainer?: string;
  silk_url?: string;
  silk_colours?: string;
  is_scratched: true;
  deduction_status?: DeductionStatus;
  win_deduction_cents?: number | null;
  place_deduction_cents?: number | null;
  scratch_time_utc?: string | null;
  pre_scratch_win_odds?: number | null;
  pre_scratch_place_odds?: number | null;
  deduction_source?: 'official' | 'estimated' | null;
}

export interface WinSelection {
  runner_number: number;
  name: string;
  barrier: number;
  jockey: string;
  trainer: string;
  silk_url?: string;
  composite_score: number;
  win_prob_pct: number;
  rated_price: number;
  opening_price: number;
  live_price: number;
  live_place?: number | null;
  top_fluc?: number | null;
  is_value_overlay: boolean;
  edge_pct: number;
  no_vig_edge_pct?: number;
  selection_rule?: string | null;
  market_fluc: MarketFluc;
  ai_note?: string;
  unit_stake?: number;
  skipped?: boolean;
  skip_badge?: string | null;
  skip_reason?: string | null;
  passive_shadow?: boolean;
}

export interface Top10Entry {
  rank: number;
  runner_number: number;
  name: string;
  barrier: number;
  jockey: string;
  composite_score: number;
  rated_price: number;
  live_price: number;
  is_value_overlay: boolean;
  no_vig_edge_pct?: number;
  fluc_direction: 'Firmer' | 'Drifter' | 'Steady';
  fluc_pct: number;
  probabilities: RunnerProbabilities;
}

export interface ExoticTicket {
  type: string;
  legs: number[][];
  combinations: number;
  flexi_pct: number;
  unit_stake: number;
  display: string;
  structure?: string;
  est_anchor_div?: number | null;
  est_anchor_return?: number | null;
  min_official_div?: number | null;
  skipped?: boolean;
  skip_badge?: string | null;
  skip_reason?: string | null;
  passive_shadow?: boolean;
}

export interface WeatherInfo {
  source: string;
  temperature_c: number | null;
  rain_chance_pct: number;
  rain_expected_mm: number;
  wind_speed_kmh: number | null;
  wind_kph?: number | null;
  wind_from_deg: number | null;
  wind_compass: string;
  home_straight_bearing: number;
  headwind_kmh: number;
  crosswind_kmh: number;
  effect: string;
  pace_bias: string;
  summary: string;
}

export interface MeetingBias {
  sample_size: number;
  pace_bias: string;
  barrier_bias: string;
  summary: string;
}

export interface QuaddieTicket {
  type?: string;
  pair_key?: string;
  meeting_slug: string;
  meeting_name: string;
  date: string;
  quaddie_races?: number[] | null;
  leg_races?: number[];
  legs: {
    race_id: string;
    race_number: number;
    race_name: string;
    runner_numbers: number[];
    runner_names: string[];
  }[];
  combinations: number;
  flexi_pct: number;
  unit_stake: number;
  display: string;
}

export interface MeetingDoc {
  meeting_id?: string;
  meeting_slug: string;
  date: string;
  model_version?: string;
  name: string;
  display_name: string;
  state: string;
  tier: 'Metro' | 'Provincial' | 'Country Feature' | 'Country';
  track_condition: string;
  track_condition_band: string;
  rail_position: string;
  quaddie_races: number[];
  early_quaddie_races?: number[];
  quaddie_ticket?: QuaddieTicket | null;
  early_quaddie_ticket?: QuaddieTicket | null;
  running_double_tickets?: QuaddieTicket[];
  multis_settlement?: SettlementDoc | null;
  weather: WeatherInfo;
  meeting_bias: MeetingBias;
  race_count: number;
}

export interface RaceResultEntry {
  position: number;
  runner_number: number;
  name: string;
  barrier: number;
  margin_length?: number | null;
  win_dividend?: number | null;
  place_dividend?: number | null;
}

export interface RaceDoc {
  race_id: string;
  date: string;
  model_version?: string;
  pricing_mode?: string;
  original_model_version?: string;
  reassessed_from_version?: string;
  reassessed_pass?: string;
  meeting_slug: string;
  meeting_name: string;
  state: string;
  tier: 'Metro' | 'Provincial' | 'Country Feature' | 'Country';
  race_number: number;
  name: string;
  status: string;
  advertised_start: string;
  distance: number;
  distance_band: 'Sprint' | 'Middle' | 'Staying';
  track_condition: string;
  track_condition_band: 'Firm' | 'Good' | 'Soft' | 'Heavy' | 'Synthetic';
  rail_position: string;
  track_direction?: string;
  track_home_straight?: number;
  weather: WeatherInfo;
  meeting_bias: MeetingBias;
  scored_runners: ScoredRunner[];
  scratched_runners?: ScratchedRunnerInfo[];
  scratched_numbers?: number[];
  win_selection: WinSelection | null;
  top_10: Top10Entry[];
  exotics: {
    quinella?: ExoticTicket | null;
    exacta: ExoticTicket | null;
    trifecta: ExoticTicket | null;
    first4: ExoticTicket | null;
  };
  results?: RaceResultEntry[];
  dividends?: Record<string, unknown>;
  final_sp_by_runner?: Record<string, number>;
  final_place_by_runner?: Record<string, number>;
  final_place_sp_by_runner?: Record<string, number>;
  minutes_to_jump?: number | null;
  protest_lodged?: boolean;
  protest_upheld?: boolean;
  protest_summary?: string | null;
  relegated_numbers?: number[];
  promoted_numbers?: number[];
  full_field_refresh_attempts?: number;
  positions_paid?: number;
  settlement?: SettlementDoc | null;
  race_preview?: string | null;
  ai_summary?: string;
  ai_model?: string | null;
  baseline_analyzed?: boolean;
  pre_jump_analyzed?: boolean;
  pre_jump_stage?: string | null;
  settled?: boolean;
  is_manual_upload?: boolean;
}

export interface SettledWinBet {
  category: string;
  runner_number: number;
  runner_name: string;
  silk_url?: string | null;
  stake: number;
  won: boolean;
  void?: boolean;
  scratched?: boolean;
  skipped?: boolean;
  skip_reason?: string | null;
  finish_position?: number | null;
  is_dead_heat?: boolean;
  dead_heat_count?: number;
  settled_odds: number;
  tote_sp?: number | null;
  tote_sp_source?: string | null;
  one_pool_win_div?: number | null;
  best_tote_win?: number | null;
  betfair_bsp?: number | null;
  top_fluc?: number | null;
  top_fluc_return?: number | null;
  top_fluc_profit?: number | null;
  clv_sp_pct?: number | null;
  clv_bsp_pct?: number | null;
  minutes_to_jump?: number | null;
  actual_odds_override?: number | null;
  return: number;
  profit: number;
  bsp_return?: number | null;
  bsp_profit?: number | null;
  bsp_profit_net?: number | null;
  bsp_commission_rate?: number | null;
  is_value_overlay: boolean;
  rated_price?: number;
  live_price?: number;
  no_vig_edge_pct?: number | null;
  selection_rule?: string | null;
  fluc_direction: 'Firmer' | 'Drifter' | 'Steady';
  fluc_pct: number;
}

export interface SettledPlaceBet {
  category: string;
  runner_number: number;
  runner_name: string;
  stake: number;
  won: boolean;
  void?: boolean;
  scratched?: boolean;
  finish_position?: number | null;
  places_paid?: number;
  is_dead_heat?: boolean;
  dead_heat_multiplier?: number;
  dead_heat_count?: number;
  live_place?: number | null;
  sp_place?: number | null;
  one_pool_place_div?: number | null;
  betfair_place_bsp?: number | null;
  settled_odds: number;
  place_clv_sp_pct?: number | null;
  place_clv_bsp_pct?: number | null;
  return: number;
  profit: number;
  bsp_return?: number | null;
  bsp_profit?: number | null;
  bsp_profit_net?: number | null;
}

export interface SettledEachWayBet {
  category: string;
  runner_number: number;
  runner_name: string;
  stake: number;
  win_stake: number;
  place_stake: number;
  won: boolean;
  win_won: boolean;
  place_won: boolean;
  void?: boolean;
  scratched?: boolean;
  finish_position?: number | null;
  places_paid?: number;
  return: number;
  profit: number;
}

export interface MatchedExoticCombo {
  combo: string;
  dividend: number;
}

export interface QuaddieSubstitution {
  leg: number;
  race_number?: number;
  scratched: number;
  sub: number | null;
  sub_name?: string;
  sub_source?: string;
  duplicate_share?: boolean;
  unresolved?: boolean;
}

export interface SettledExoticBet {
  category: string;
  pair_key?: string;
  display: string;
  legs?: {
    race_number: number;
    runner_numbers: number[];
    runner_names?: string[];
  }[];
  effective_legs?: number[][];
  combinations: number;
  combos_orig?: number;
  combos_live?: number;
  flexi_pct: number;
  legs_won?: number;
  stake: number;
  original_stake?: number;
  effective_stake?: number;
  refund?: number;
  status?: 'SETTLED' | 'PARTIAL' | 'VOID' | string;
  partial_refund?: boolean;
  scratched_runners?: number[];
  hit_count?: number;
  substitutions?: QuaddieSubstitution[];
  has_substitutions?: boolean;
  unresolved_substitutions?: boolean;
  abandoned_legs?: number[];
  won: boolean;
  void?: boolean;
  skipped?: boolean;
  dividend: number | null;
  matched_combos?: MatchedExoticCombo[];
  actual_odds_override?: number | null;
  return: number;
  profit: number;
}

export interface ShadowV1Settlement {
  model_version?: string;
  top_runner_number?: number | null;
  top_runner_name?: string | null;
  rank_changed?: boolean;
  fluc_direction?: string;
  win_all?: SettledWinBet | null;
  win_overlay?: SettledWinBet | null;
  place_all?: SettledPlaceBet | null;
  each_way?: SettledEachWayBet | null;
  win_skipped_reason?: string | null;
  top_runner_won?: boolean | null;
  quinella?: SettledExoticBet | null;
  exacta?: SettledExoticBet | null;
  trifecta?: SettledExoticBet | null;
  first4?: SettledExoticBet | null;
  quaddie?: SettledExoticBet | null;
  early_quaddie?: SettledExoticBet | null;
  running_doubles?: SettledExoticBet[];
  top_runner_factor_scores?: Record<string, number>;
  top_runner_factor_populated?: Record<string, boolean>;
}

export interface SettlementDoc {
  settlement_id: string;
  kind: 'race' | 'quaddie' | 'meeting_multis';
  model_version?: string;
  pricing_mode?: string;
  original_model_version?: string;
  reassessed_from_version?: string;
  reassessed_pass?: string;
  race_id?: string;
  date: string;
  meeting_slug: string;
  meeting_name: string;
  state?: string;
  tier: 'Metro' | 'Provincial' | 'Country Feature' | 'Country';
  race_number?: number;
  race_name?: string;
  track_condition: string;
  track_condition_band: string;
  distance?: number;
  distance_band: string;
  fluc_direction: string;
  wind_kph?: number | null;
  minutes_to_jump?: number | null;
  protest_lodged?: boolean;
  protest_upheld?: boolean;
  protest_summary?: string | null;
  top4_order?: number[];
  win_silk_url?: string | null;
  win_all?: SettledWinBet | null;
  win_overlay?: SettledWinBet | null;
  place_all?: SettledPlaceBet | null;
  each_way?: SettledEachWayBet | null;
  win_skipped_reason?: string | null;
  top_runner_won?: boolean | null;
  quinella?: SettledExoticBet | null;
  exacta?: SettledExoticBet | null;
  trifecta?: SettledExoticBet | null;
  first4?: SettledExoticBet | null;
  quaddie?: SettledExoticBet | null;
  early_quaddie?: SettledExoticBet | null;
  running_doubles?: SettledExoticBet[];
  shadow_v1_0?: ShadowV1Settlement | null;
  top_runner_factor_scores?: Record<string, number>;
  top_runner_factor_populated?: Record<string, boolean>;
  bsp_reconciled?: boolean;
}
