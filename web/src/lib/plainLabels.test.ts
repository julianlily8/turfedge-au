import { describe, it, expect } from 'vitest';
import { getDeterministicSilkSpec } from '../components/JockeySilk';
import {
  AU_TRACK_CODE_NAMES,
  MARKET_MOVE_THRESHOLD_PCT,
  MARKET_MOVE_THRESHOLD_PP,
  classifyFlucStepDirection,
  classifyRunnerMarketMove,
  cleanFactorReason,
  expandTrackCode,
  expandTrackCodesInProse,
  fixSingularPlural,
  formatFlucStepTooltip,
  formatPlainBiasSummary,
  formatRailPosition,
  formatRunnerFlucStrip,
  formatSkipLabel,
  formatTrackCondition,
  getFormGroupForFactor,
  getPlainFactorLabel,
  getRunnerDisplayFlucSteps,
  getRunnerFlucSteps,
  getRunnerIntermediateFlucSteps,
  getRunnerSingleTag,
  normalizeAllCapsSireNames,
  normalizeApostropheCasing,
  normalizePersonName,
} from './plainLabels';
import type { ScoredRunner } from './types';

describe('Formline plain-English helpers & deterministic silks', () => {
  it('formats track conditions, rail positions, and over-$15 watch labels cleanly', () => {
    expect(formatTrackCondition('Good4')).toBe('Good 4');
    expect(formatTrackCondition('Soft5')).toBe('Soft 5');
    expect(formatRailPosition('True')).toBe('Rail True');
    expect(formatRailPosition('+4m Entire')).toBe('Rail +4m Entire');
    expect(formatSkipLabel('Skipped: Live odds $18.00 > $15.00 max cap', 'SKIP · MAX ODDS > $15')).toBe(
      'Over $15 · Watch'
    );
    expect(formatSkipLabel('Skipped: Live odds $1.25 < $1.50 min')).toBe('Under $1.50 · Watch');
  });

  it('maps snake_case factor keys into plain-English labels and the 8 Form Breakdown groups', () => {
    expect(getFormGroupForFactor('adjusted_sectionals')).toBe('Speed');
    expect(getFormGroupForFactor('recent_trials')).toBe('Trials');
    expect(getFormGroupForFactor('barrier_geometry')).toBe('Track & Draw');
    expect(getFormGroupForFactor('jockey_form')).toBe('Jockey');
    expect(getFormGroupForFactor('trainer_form')).toBe('Trainer');
    expect(getFormGroupForFactor('market_fluc')).toBe('Market Moves');
    expect(getFormGroupForFactor('stewards_comments')).toBe('Stewards');
    expect(getFormGroupForFactor('youtube_transcripts')).toBe('Media');
    expect(getPlainFactorLabel('market_fluc')).not.toContain('_');
  });

  it('translates raw bias strings, Bayes SR formulas, market fluc jargon, and singular/plural cleanly', () => {
    expect(
      formatPlainBiasSummary(
        'Track shift (Wet -> Dry) reset at R3 · From 4 race(s): Pace=Neutral (2 on-pace / 1 closers) | Rail/Draw=Inside (3 inside / 0 wide)'
      )
    ).toBe(
      'Dried out at R3 (4 races on new rating): Even pace so far (2 on-pace, 1 closer) · Inside barriers favoured (3 inside, 0 wide)'
    );

    expect(
      formatPlainBiasSummary(
        'Track shift (Wet -> Dry) reset at R3; From 6 race(s): Pace=Neutral (0 on-pace / 0 closers) | Rail/Draw=Inside (5 inside / 0 wide)'
      )
    ).toBe(
      'Dried out at R3 (6 races on new rating): Even pace so far (midfield/mixed winners) · Inside barriers favoured (5 inside, 0 wide)'
    );

    expect(
      cleanFactorReason(
        'Billy Egan: 8W/20P from 50 rides (16.0% raw -> 15.2% Bayes SR, k=25)',
        true,
        'jockey_form'
      )
    ).toBe('Billy Egan: 8 wins, 20 placings from last 50 rides (16%).');

    expect(
      cleanFactorReason(
        'Billy Egan on Buccleuch: 6W/3P from 12 rides (50% raw -> 26.8% Bayes SR, k=6)',
        true,
        'jockey_horse_affinity'
      )
    ).toBe('Billy Egan on Buccleuch: 6 wins, 3 placings from 12 rides.');

    expect(
      cleanFactorReason('Steady (+2.4% rel, +1.2pp implied): $2.10 → $2.05', true, 'market_fluc')
    ).toBe('Steady: $2.10 → $2.05');

    // Exact live Eagle Farm R7 #10 Infallible regression strings (zero $NaN, zero 9.0L, zero /10, balanced parens)
    expect(
      cleanFactorReason(
        'Firmer (+18.5% rel, +11.6pp implied): $1.60 → $1.35.',
        true,
        'market_fluc'
      )
    ).toBe('Firming (+19%): $1.60 → $1.35');

    expect(
      cleanFactorReason('Ideal handy map (Leader, 9.0L).', true, 'speedmap_pace')
    ).toBe('Ideal handy map (Leader).');

    const secClean = cleanFactorReason("Recent starts '1' rated 9.5/10.", true, 'adjusted_sectionals', 9.5);
    expect(secClean).not.toContain('/10');
    expect(secClean).not.toContain("'1'");
    expect(secClean).toBe('Standout finishing/margin form from latest run.');

    expect(
      cleanFactorReason('1W-0P from last 1 tracked starts (Win 100%).', true, 'class_track_distance')
    ).toBe('1 win, 0 placings from 1 recent start (100% win rate).');
    expect(
      cleanFactorReason('1W-0P from last 7 career starts (Win 14%).', true, 'class_track_distance')
    ).toBe('1 win, 0 placings from 7 career starts (14% win rate).');

    expect(
      cleanFactorReason('Rail +4.5m Entire. (Pent: 6.24) provides fair surface.', true, 'rail_placement')
    ).toBe('Rail +4.5m Entire, Pent: 6.24 — fair surface.');

    expect(
      cleanFactorReason('Rail True Entire Circuit. provides fair surface.', true, 'rail_placement')
    ).toBe('Rail True Entire Circuit — fair surface.');

    expect(
      cleanFactorReason('0 prior rides together (neutral 5.0).', false, 'jockey_horse_affinity')
    ).toBe('0 prior rides together.');

    expect(
      normalizeAllCapsSireNames('Sire PROISIR (AUS) handles wet ground; dam by I AM INVINCIBLE (AUS).')
    ).toBe('Sire Proisir (AUS) handles wet ground; dam by I Am Invincible (AUS).');
    expect(
      cleanFactorReason('Forecast Good 4; sire PROISIR (AUS) suited.', true, 'weather_ground')
    ).toBe('Forecast Good 4; sire Proisir (AUS) suited.');

    expect(
      cleanFactorReason(
        'Tim Clark (<5 course starts at Eagle Farm → Metro-tier L50 fallback: 11W-10P from 50 rides, 22% raw → 18.3% Bayes SR, k=25).',
        true,
        'jockey_course_record'
      )
    ).toBe('Tim Clark: Fewer than 5 starts at Eagle Farm — using last 50 metro rides: 11 wins, 10 placings (22%).');

    expect(
      cleanFactorReason(
        'Stable Gai Waterhouse & Adrian Bott: 372W/1895 (20% raw → 19.5% Bayes SR with jockey).',
        true,
        'trainer_form'
      )
    ).toBe('Gai Waterhouse & Adrian Bott: 372 wins from 1,895 runners (20%).');

    expect(
      cleanFactorReason(
        'YouTube XML preview checked for meeting; runner not singled out (neutral).',
        false,
        'youtube_transcripts'
      )
    ).toBe('No specific preview mention for this runner.');

    expect(fixSingularPlural('1 closers across 3 race(s) and 1 ride(s)')).toBe(
      '1 closer across 3 races and 1 ride'
    );
  });

  it('builds optional multi-point fluc strip aligned with opening_win only when >= 2 distinct prices exist', () => {
    const withFlucsNoOpen = { price_flucs: [12, 9.5, 9.5, 7.5, 6] } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(withFlucsNoOpen)).toBe('Moves: $12.00 → $9.50 → $7.50 → $6.00');

    // Aligns opening_win $1.60 ahead of Ladbrokes flucs starting at $1.50 (capped at 6 points keeping Open + recent tail)
    const aligned = {
      opening_win: 1.6,
      live_win: 1.35,
      price_flucs: [1.5, 1.55, 1.5, 1.45, 1.4, 1.35],
    } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(aligned)).toBe('Open $1.60 → $1.55 → $1.50 → $1.45 → $1.40 → $1.35');

    const withHistory = {
      opening_win: 5.5,
      price_history: [
        { ts: '2026-12-26T00:00:00Z', price: 5.5 },
        { ts: '2026-12-26T01:00:00Z', price: 4.2 },
      ],
    } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(withHistory)).toBe('Open $5.50 → $4.20');

    const legacy = { opening_win: 4.0, live_win: 3.5 } as unknown as ScoredRunner;
    expect(formatRunnerFlucStrip(legacy)).toBeNull();
  });

  it('classifies fluc step direction (green firmer / red drifter / muted flat) and extracts intermediate ticks', () => {
    expect(classifyFlucStepDirection(3.2, 3.4)).toBe('firmer');
    expect(classifyFlucStepDirection(3.8, 3.4)).toBe('drifter');
    expect(classifyFlucStepDirection(3.4, 3.4)).toBe('flat');
    expect(classifyFlucStepDirection(3.4, null)).toBe('flat');

    const mixedRunner = {
      opening_win: 4.4,
      live_win: 3.3,
      price_flucs: [4.4, 4.0, 4.2, 3.6, 3.3],
    } as unknown as ScoredRunner;

    const fullSeries = getRunnerFlucSteps(mixedRunner, { maxPoints: 5 });
    expect(fullSeries?.steps.map((s) => `${s.price.toFixed(2)}:${s.direction}`)).toEqual([
      '4.40:flat',
      '4.00:firmer',
      '4.20:drifter',
      '3.60:firmer',
      '3.30:firmer',
    ]);

    const inter = getRunnerIntermediateFlucSteps(mixedRunner, 3);
    expect(inter.map((s) => `${s.price.toFixed(2)}:${s.direction}`)).toEqual([
      '4.00:firmer',
      '4.20:drifter',
      '3.60:firmer',
    ]);
    expect(formatFlucStepTooltip(inter[0])).toBe('From $4.40 → $4.00 (firmed)');
    expect(formatFlucStepTooltip(inter[1])).toBe('From $4.00 → $4.20 (drifted)');
  });

  it('classifies Firming, Drifting, and Steady consistently across row pills and drawer even on model leans', () => {
    const narrowOpenings = {
      runner_number: 2,
      rank: 1,
      opening_win: 4.8,
      live_win: 3.2,
    } as unknown as ScoredRunner;
    const rugby = {
      runner_number: 3,
      rank: 2,
      opening_win: 6.0,
      live_win: 4.0,
    } as unknown as ScoredRunner;
    const ambassadors = {
      runner_number: 6,
      rank: 4,
      opening_win: 7.0,
      live_win: 8.0,
    } as unknown as ScoredRunner;
    const californiaGrass = {
      runner_number: 1,
      rank: 3,
      opening_win: 3.8,
      live_win: 3.8,
    } as unknown as ScoredRunner;

    expect(classifyRunnerMarketMove(narrowOpenings)).toMatchObject({
      direction: 'firming',
      pillLabel: 'Firming',
      drawerLabel: 'Firming',
      movePct: 50,
    });
    expect(classifyRunnerMarketMove(rugby)).toMatchObject({
      direction: 'firming',
      pillLabel: 'Firming',
      drawerLabel: 'Firming',
      movePct: 50,
    });
    expect(classifyRunnerMarketMove(ambassadors)).toMatchObject({
      direction: 'drifting',
      pillLabel: 'Drifting',
      drawerLabel: 'Drifting',
      movePct: -12.5,
    });
    expect(classifyRunnerMarketMove(californiaGrass)).toMatchObject({
      direction: 'steady',
      pillLabel: null,
      drawerLabel: 'Steady',
      movePct: 0,
    });

    // Even when a runner has a positive no-vig model lean, Firming/Drifting pills must NOT be swallowed!
    const strongLean = {
      runnerNumber: 2,
      pNoVig: 0.27,
      pModel: 0.31,
      probDiffPp: 4.0,
      overroundPct: 120.5,
      isModelLean: true,
      edgePct: 14.2,
      trueEvPct: 5.0,
      isPositiveEv: true,
      fairOdds: 3.6,
    };
    expect(getRunnerSingleTag(narrowOpenings, null, strongLean)).toMatchObject({
      label: 'Firming',
      tone: 'firming',
    });
    expect(getRunnerSingleTag(ambassadors, null, strongLean)).toMatchObject({
      label: 'Drifting',
      tone: 'drifting',
    });
    expect(getRunnerSingleTag(californiaGrass, null, strongLean)).toBeNull();
  });

  it('generates stable, deterministic racing silks for every runner including debutants', () => {
    const a1 = getDeterministicSilkSpec('Harbour Sovereign', 1);
    const a2 = getDeterministicSilkSpec('Harbour Sovereign', 1);
    const b1 = getDeterministicSilkSpec('Southern Tempest', 2);
    expect(a1).toEqual(a2);
    expect(a1.body).toMatch(/^#[0-9A-F]{6}$/i);
    expect(a1.cap).toMatch(/^#[0-9A-F]{6}$/i);
    expect(a1).not.toEqual(b1);
  });

  it('normalizes OPEN -> MARKET moves against scratching deductions so an entire field never turns Firming', () => {
    // Toowoomba R1 2026-12-26 active book after #3 and #6 scratched (sum_open=1.013 -> sum_live=1.261, ratio=1.245)
    const field = [
      { opening_win: 1.95, live_win: 1.75, is_scratched: false },
      { opening_win: 9.5, live_win: 5.5, is_scratched: false },
      { opening_win: 8.5, live_win: 6.5, is_scratched: false },
      { opening_win: 9.5, live_win: 8.5, is_scratched: false },
      { opening_win: 12.0, live_win: 12.0, is_scratched: false }, // #5 Revantas
      { opening_win: 41.0, live_win: 17.0, is_scratched: false },
      { opening_win: 35.0, live_win: 27.0, is_scratched: false }, // #11 Elonia
      { opening_win: 51.0, live_win: 31.0, is_scratched: false },
      { opening_win: 61.0, live_win: 41.0, is_scratched: false },
    ] as unknown as ScoredRunner[];

    const revantas = classifyRunnerMarketMove(field[4], field);
    const elonia = classifyRunnerMarketMove(field[6], field);
    const aeropower = classifyRunnerMarketMove(field[1], field);
    expect(revantas.direction).toBe('drifting');
    expect(revantas.pillLabel).toBe('Drifting');
    expect(elonia.direction).toBe('steady');
    expect(elonia.pillLabel).toBeNull();
    expect(aeropower.direction).toBe('firming');
    expect(aeropower.pillLabel).toBe('Firming');
  });

  it('expands raw AU RA track codes (DEAG -> Deagon, PAKS -> Pakenham Synthetic, MORN -> Mornington) in prose', () => {
    expect(
      cleanFactorReason('2nd in DEAG barrier trial (2026-12-15, 11d ago, 0.4L margin).', true, 'recent_trials')
    ).toBe('2nd in Deagon barrier trial (2026-12-15, 11d ago, 0.4L margin).');
    expect(
      cleanFactorReason('Won PAKS jumpout (2026-12-10, 16d ago).', true, 'recent_trials')
    ).toBe('Won Pakenham Synthetic jumpout (2026-12-10, 16d ago).');
  });

  it('matches Python ±6% / ±1.8pp market-move thresholds, expands verified track codes + "at <CODE>", normalizes person names, and fixes "a 800m" / Unknown rider', () => {
    expect(MARKET_MOVE_THRESHOLD_PCT).toBe(6.0);
    expect(MARKET_MOVE_THRESHOLD_PP).toBe(1.8);

    // 2026-12-26 Morphettville R1 #7 Andshelovesyou: $2.30 -> $2.50 (-8.0% rel, -3.5pp) -> Drifting!
    const andshe = { opening_win: 2.3, live_win: 2.5 } as unknown as ScoredRunner;
    expect(classifyRunnerMarketMove(andshe)).toMatchObject({
      direction: 'drifting',
      pillLabel: 'Drifting',
      drawerLabel: 'Drifting',
    });

    // Verified track codes added; ambiguous codes omitted
    expect(expandTrackCode('ILGR')).toBe('Kembla Grange');
    expect(expandTrackCode('BLLA')).toBe('Benalla');
    expect(expandTrackCode('M V')).toBe('Moonee Valley');
    expect(expandTrackCode('MNEW')).toBe('Mingenew');
    expect(expandTrackCode('BRME')).toBe('Broome');
    expect(expandTrackCode('TE R')).toBe('Te Rapa');
    expect(expandTrackCode('LDOR')).toBe('Landor');
    expect(expandTrackCode('LTDB')).toBe('La Teste-de-Buch');
    expect(expandTrackCode('BALL')).toBe('Ballinrobe');
    expect(expandTrackCode('FAIR', 'IRE')).toBe('Fairyhouse');
    expect(AU_TRACK_CODE_NAMES).not.toHaveProperty('FAIR');
    expect(AU_TRACK_CODE_NAMES).not.toHaveProperty('CARR');

    // "at <CODE>" prose expansion + "a 800m" -> "an 800m" + Unknown rider
    expect(expandTrackCodesInProse('Recent trial at GTON 13/12/2026.')).toBe('Recent trial at Geraldton 13/12/2026.');
    expect(expandTrackCodesInProse('Turf Press RSS: Solid trial runner-up at LFRD.')).toBe(
      'Turf Press RSS: Solid trial runner-up at Longford.'
    );
    expect(
      cleanFactorReason('Turf Press RSS: Won a 800m trial at LFRD.', true, 'recent_trials')
    ).toBe('Turf Press RSS: Won an 800m trial at Longford.');
    expect(
      cleanFactorReason('Jockey: Unknown (standard riding profile).', false, 'jockey_form')
    ).toBe('Rider not yet declared.');

    // Person-name casing normalization
    expect(normalizePersonName("Shaun O'donnell")).toBe("Shaun O'Donnell");
    expect(normalizePersonName("Wayne O'connell")).toBe("Wayne O'Connell");
    expect(normalizePersonName('Jye Mcneil')).toBe('Jye McNeil');
    expect(normalizePersonName('Kerrin Mcevoy')).toBe('Kerrin McEvoy');
    expect(normalizePersonName('Blaike Mcdougall')).toBe('Blaike McDougall');
    expect(normalizePersonName('Cian Macredmond')).toBe('Cian MacRedmond');
    expect(normalizePersonName('MacArthur')).toBe('MacArthur');
    expect(normalizePersonName("M'Lady Rose")).toBe("M'Lady Rose");

    // Batch 2 singular grammar fixes for legacy "1 recent starts" / "1 structured starts"
    expect(
      cleanFactorReason('Structured form (1 recent starts): solid effort.', true, 'class_track_distance')
    ).toBe('Form (1 recent start): solid effort.');
    expect(
      cleanFactorReason('1 structured starts, 1 runs, 1 rides, 1 wins, 1 days ago.', true, 'recent_margin_benchmark')
    ).toBe('1 recent start, 1 run, 1 ride, 1 win, 1 day ago.');

    // Part 1: Score-polarity parity for No data available (4.4/10 red & 6.8/10 green MUST NOT say "In line with race average")
    expect(cleanFactorReason('No data available', true, 'injury_history', 4.4)).toBe('Below race average on this factor.');
    expect(cleanFactorReason('No data available', true, 'injury_history', 5.1)).toBe('In line with race average.');
    expect(cleanFactorReason('No data available', true, 'injury_history', 6.8)).toBe('Strong positive rating on this factor.');
    expect(cleanFactorReason('No data available', false, 'injury_history', 5.0)).toBe('No extra note recorded.');

    // Part 1: Single-source-of-truth Tattersalls profit-only deduction parity across ALL 5 benchmark runners
    const bendigoR4Scr = [
      { win_deduction_cents: 5, scratch_time_utc: '2026-12-29T20:14:41+00:00' },
      { win_deduction_cents: 32, scratch_time_utc: '2026-12-29T20:29:43+00:00' },
      { win_deduction_cents: 3, scratch_time_utc: '2026-12-29T20:29:50+00:00' },
      { win_deduction_cents: 7, scratch_time_utc: '2026-12-28T20:30:54+00:00' },
    ];
    const bendigoR4Field = [
      { opening_win: 3.9, live_win: 1.9, is_scratched: false },
      { opening_win: 12.0, live_win: 5.0, is_scratched: false },
      { opening_win: 34.0, live_win: 7.5, is_scratched: false },
      { opening_win: 31.0, live_win: 8.0, is_scratched: false },
      { opening_win: 46.0, live_win: 13.0, is_scratched: false },
    ] as unknown as ScoredRunner[];
    const pdMove = classifyRunnerMarketMove(bendigoR4Field[2], bendigoR4Field, bendigoR4Scr);
    expect(pdMove.openingWinRaw).toBe(34);
    expect(pdMove.openingWinAdj).toBe(18.49);
    expect(pdMove.effectiveDeductionCents).toBe(47);
    expect(pdMove.movePct).toBeCloseTo(146.5, 1);
    expect(pdMove.direction).toBe('firming');

    // Bendigo R1 #1 Bon's Bounty ($151 -> $151 price-capped roughie stays Steady 0%)
    const bonsBounty = { opening_win: 151.0, live_win: 151.0 } as unknown as ScoredRunner;
    const bbMove = classifyRunnerMarketMove(bonsBounty, bendigoR4Field, [{ win_deduction_cents: 13 }]);
    expect(bbMove.isPriceCapped).toBe(true);
    expect(bbMove.direction).toBe('steady');
    expect(bbMove.movePct).toBe(0);
    expect(bbMove.pillLabel).toBeNull();

    // Legacy empirical fallback parity (real 2026-12-11 Cranbourne R1: bookRatio=3.2482 -> 69c profit-only additive)
    const cranR1Field = [
      { opening_win: 11.0, live_win: 2.35, is_scratched: false }, // #8 Vespers
      { opening_win: 13.0, live_win: 2.8, is_scratched: false },  // #4 Kadesh
      { opening_win: 8.5, live_win: 3.5, is_scratched: false },   // #10 Frewdamoss
      { opening_win: 14.0, live_win: 8.5, is_scratched: false },  // #7 Torzannie
      { opening_win: 67.0, live_win: 46.0, is_scratched: false }, // #1 Station Road
    ] as unknown as ScoredRunner[];
    const cr7Move = classifyRunnerMarketMove(cranR1Field[3], cranR1Field);
    const cr10Move = classifyRunnerMarketMove(cranR1Field[2], cranR1Field);
    expect(cr7Move.effectiveDeductionCents).toBe(69);
    expect(cr7Move.openingWinAdj).toBe(5.03);
    expect(cr7Move.movePct).toBeCloseTo(-40.8, 1);
    expect(cr7Move.direction).toBe('drifting');
    expect(cr10Move.effectiveDeductionCents).toBe(69);
    expect(cr10Move.openingWinAdj).toBe(3.33);
    expect(cr10Move.movePct).toBeCloseTo(-4.9, 1);
    expect(cr10Move.direction).toBe('steady');

    // Legacy empirical fallback parity (real 2026-12-01 Bendigo R3: bookRatio=2.4067 -> 58c profit-only additive)
    const bendigoR3Field = [
      { opening_win: 5.5, live_win: 1.75, is_scratched: false },   // #5 Skadoodle
      { opening_win: 5.5, live_win: 3.4, is_scratched: false },    // #1 Big Boy Bowie
      { opening_win: 13.0, live_win: 6.0, is_scratched: false },   // #11 Brookelinda
      { opening_win: 19.0, live_win: 7.5, is_scratched: false },   // #10 Thundering Shadow
      { opening_win: 23.0, live_win: 9.0, is_scratched: false },   // #13 Red Mink
      { opening_win: 151.0, live_win: 67.0, is_scratched: false }, // #8 Lean And Keen
    ] as unknown as ScoredRunner[];
    const bd3Move = classifyRunnerMarketMove(bendigoR3Field[1], bendigoR3Field);
    expect(bd3Move.effectiveDeductionCents).toBe(58);
    expect(bd3Move.openingWinAdj).toBe(2.89);
    expect(bd3Move.movePct).toBeCloseTo(-15.0, 1);
    expect(bd3Move.direction).toBe('drifting');

    // Apostrophe casing normalization preserves O'/D'/L'/M' while fixing They'Reallsisters / Don'T / King'S
    expect(normalizeApostropheCasing("They'Reallsisters")).toBe("They'reallsisters");
    expect(normalizeApostropheCasing("Don'T Stop")).toBe("Don't Stop");
    expect(normalizeApostropheCasing("King'S Gambit")).toBe("King's Gambit");
    expect(normalizeApostropheCasing("I'M Ready")).toBe("I'm Ready");
    expect(normalizeApostropheCasing("O'Donnell")).toBe("O'Donnell");
    expect(normalizeApostropheCasing("M'Lady")).toBe("M'Lady");

    // #5 Don Diego De Vega fluc display: OPEN $10.00 -> $11.00 -> $10.00 -> MARKET $11.00 never clips live drift back to $11.00
    const donDiego = {
      opening_win: 10.0,
      live_win: 11.0,
      price_flucs: [10.0, 11.0, 10.0, 11.0],
    } as unknown as ScoredRunner;
    const display3 = getRunnerDisplayFlucSteps(donDiego, 3);
    expect(display3.map((s) => `${s.price.toFixed(2)}:${s.direction}`)).toEqual([
      '11.00:drifter',
      '10.00:firmer',
      '11.00:drifter',
    ]);
    const display2 = display3.slice(-2);
    expect(display2.map((s) => `${s.price.toFixed(2)}:${s.direction}`)).toEqual([
      '10.00:firmer',
      '11.00:drifter',
    ]);
  });
});
