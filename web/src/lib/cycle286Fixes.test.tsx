import fs from 'node:fs';
import path from 'node:path';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import trackCodesWeb from './trackCodes.json';
import { resolveTrackName, isKnownTrackCode } from './auVenues';
import { expandVenueCode } from './formCardHelpers';
import { expandTrackCodesInProse, isRatedPriceCapped } from './plainLabels';
import { DesktopRaceView } from '../components/DesktopRaceView';
import { MobileRaceView } from '../components/MobileRaceView';
import { RunnerAuditDrawer } from '../components/RunnerAuditDrawer';
import { RecentStartsList } from '../components/RecentStartsList';
import type { MeetingDoc, RaceDoc, ScoredRunner } from './types';

function makeRunner(overrides: Partial<ScoredRunner> = {}): ScoredRunner {
  return {
    runner_number: 2,
    name: 'Danseur Noble',
    barrier: 4,
    jockey: 'B. King',
    trainer: 'T. Trainer',
    weight_carried: 54.5,
    apprentice_claim_kg: 2,
    age: 4,
    sex: 'G',
    colour: 'Bay',
    opening_win: 151.0,
    live_win: 61.0,
    rated_price: 45.06,
    price_flucs: [151.0, 101.0, 61.0],
    composite_score: 52.3,
    probabilities: { win: 0.0222, top2: 0.05, top3: 0.09, top4: 0.14, top10: 0.5 },
    last_twenty_starts: '7856',
    career_starts: 4,
    is_debutant: false,
    is_scratched: false,
    audit_23pt: [],
    locked_audit_23pt: [],
    ...overrides,
  } as ScoredRunner;
}

const sampleMeeting = {
  meeting_id: '2027-01-02_murray_bridge',
  date: '2027-01-02',
  meeting_slug: 'murray_bridge',
  meeting_name: 'Murray Bridge',
  display_name: 'Murray Bridge',
  state: 'SA',
  tier: 'Metro',
  track_condition: 'Good 4',
  rail_position: 'True',
  quaddie_races: [5, 6, 7, 8],
  weather: { temp_c: 23, wind_kph: 14 },
  meeting_bias: { sample_size: 0, summary: '', pace_bias: 'Neutral', barrier_bias: 'Neutral' },
  race_count: 8,
} as unknown as MeetingDoc;

function makeRace(runners: ScoredRunner[]): RaceDoc {
  return {
    race_id: '2027-01-02_murray_bridge_r1',
    date: '2027-01-02',
    meeting_slug: 'murray_bridge',
    meeting_name: 'Murray Bridge',
    state: 'SA',
    tier: 'Metro',
    race_number: 1,
    name: '3YO+ Maiden',
    status: 'open',
    advertised_start: '2027-01-02T02:00:00Z',
    distance: 1200,
    distance_band: 'Sprint',
    track_condition: 'Good 4',
    track_condition_band: 'Good',
    rail_position: 'True',
    weather: { temp_c: 23, wind_kph: 14 },
    meeting_bias: { sample_size: 0, summary: '', pace_bias: 'Neutral', barrier_bias: 'Neutral' },
    scored_runners: runners,
    win_selection: null,
    top_10: [],
    exotics: { exacta: null, trifecta: null, first4: null },
  } as unknown as RaceDoc;
}

describe('Cycle 28.6 fixes', () => {
  it('1. Keeps web/src/lib/trackCodes.json in exact parity with pipeline/config/track_codes.json and resolves AU + Int’l collision-safely', () => {
    const pyPath = path.resolve(__dirname, '../../../pipeline/config/track_codes.json');
    const pyData = JSON.parse(fs.readFileSync(pyPath, 'utf-8'));
    expect(trackCodesWeb).toEqual(pyData);

    // AU metro/country/picnic
    expect(resolveTrackName('HEAL')).toBe('Healesville');
    expect(resolveTrackName('CLAC')).toBe('Colac');
    expect(resolveTrackName('BALN')).toBe('Balnarring');
    expect(resolveTrackName('OAKB')).toBe('Oakbank');
    expect(resolveTrackName('CAUH')).toBe('Caulfield Heath');
    expect(resolveTrackName('SANH')).toBe('Sandown Hillside');
    expect(resolveTrackName('SANL')).toBe('Sandown Lakeside');
    expect(resolveTrackName('TWBI')).toBe('Toowoomba Inner');
    expect(expandVenueCode('HEAL')).toBe('Healesville');
    expect(expandVenueCode('CLAC')).toBe('Colac');

    // Collision-safe international resolution
    expect(resolveTrackName('ASCT')).toBe('Ascot');
    expect(resolveTrackName('KEMP')).toBe('Kempsey');
    expect(resolveTrackName('KEMP', 'GB')).toBe('Kempton Park');
    expect(resolveTrackName('KEMP (GB)')).toBe('Kempton Park');
    expect(resolveTrackName('BORD')).toBe('Bordertown');
    expect(resolveTrackName('BORD (FR)')).toBe('Bordeaux-Le Bouscat');
    expect(resolveTrackName('ST (HK)')).toBe('Sha Tin');
    expect(resolveTrackName('HV', 'HK')).toBe('Happy Valley');
    expect(resolveTrackName('ELLS')).toBe('Ellerslie');
    expect(resolveTrackName('TOKY')).toBe('Tokyo');
    expect(resolveTrackName('CHUR')).toBe('Churchill Downs');
    expect(resolveTrackName('SA (USA)')).toBe('Santa Anita');
    expect(resolveTrackName('ST')).toBe('ST');
    expect(isKnownTrackCode('HEAL')).toBe(true);
    expect(isKnownTrackCode('ZZZZ')).toBe(false);

    // Cycle 29.5 verified AU + HK/NZ track codes
    expect(resolveTrackName('ACT')).toBe('Canberra Acton');
    expect(resolveTrackName('CSNO')).toBe('Casino');
    expect(resolveTrackName('GEES')).toBe('Geelong Synthetic');
    expect(resolveTrackName('CDNA')).toBe('Ceduna');
    expect(resolveTrackName('BVLE')).toBe('Bowraville');
    expect(resolveTrackName('WRRN')).toBe('Warren');
    expect(resolveTrackName('HAY')).toBe('Hay');
    expect(resolveTrackName('MOUL')).toBe('Moulamein');
    expect(resolveTrackName('EIDS')).toBe('Eidsvold');
    expect(resolveTrackName('BOMB')).toBe('Bombala');
    expect(resolveTrackName('SHTN')).toBe('Sha Tin');
    expect(resolveTrackName('SHTN (HK)')).toBe('Sha Tin');
    expect(resolveTrackName('HVLY')).toBe('Happy Valley');
    expect(resolveTrackName('HVLY (HK)')).toBe('Happy Valley');
    expect(resolveTrackName('TAUH')).toBe('Tauherenikau');
    expect(resolveTrackName('WGUI')).toBe('Whanganui');

    // Prose guard never corrupts ordinary English words (including ACT/HAY/BOMB/BALL after prepositions or before racing words)
    const english = 'GOOD LONG FAIR RUN DOWN HOME TOWN WELL IN ST AND SA SALE.';
    expect(expandTrackCodesInProse(english)).toBe(english);
    const englishC295 = 'Based in ACT, win from HAY, BOMB run, BALL win, plus act hay bomb ball.';
    expect(expandTrackCodesInProse(englishC295)).toBe(englishC295);
    expect(expandTrackCodesInProse('Fought on at HEAL after placing at CLAC.')).toBe(
      'Fought on at Healesville after placing at Colac.'
    );
  });

  it('2. Fixes #2 Danseur Noble false Capped $151 bug: Open $151, MKT $61, RATED $45.06 shows +68.8% vs fair and NOT Capped $151', () => {
    const danseur = makeRunner({
      runner_number: 2,
      name: 'Danseur Noble',
      opening_win: 151.0,
      live_win: 61.0,
      rated_price: 45.06,
      price_flucs: [151.0, 101.0, 61.0],
    });
    const fav = makeRunner({
      runner_number: 1,
      name: 'Short Fav',
      opening_win: 2.2,
      live_win: 2.1,
      rated_price: 2.3,
      probabilities: { win: 0.43, top2: 0.65, top3: 0.78, top4: 0.85, top10: 0.99 },
    });
    const race = makeRace([fav, danseur]);

    expect(isRatedPriceCapped(danseur)).toBe(false);
    expect(isRatedPriceCapped({ rated_price: 151.0 })).toBe(true);
    expect(isRatedPriceCapped({ rated_price: 45.06, rated_capped: true })).toBe(true);

    const noVigEdges = new Map([
      [
        2,
        {
          runnerNumber: 2,
          pNoVig: 0.0131,
          pModel: 0.0222,
          fairOdds: 76.06,
          edgePct: 68.8,
          probDiffPp: 0.91,
          overroundPct: 124.7,
          isModelLean: true,
          trueEvPct: 35.4,
          isPositiveEv: true,
        },
      ],
    ]);

    const mobileHtml = renderToStaticMarkup(
      createElement(MobileRaceView, {
        dates: ['2027-01-02'],
        selectedDate: '2027-01-02',
        onDateChange: () => {},
        meetings: [sampleMeeting],
        activeMeeting: sampleMeeting,
        onSelectMeeting: () => {},
        meetingRaces: [race],
        activeRace: race,
        onSelectRace: () => {},
        topFourRunners: [fav, danseur],
        noVigEdges,
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      } as never)
    );
    expect(mobileHtml).toContain('+68.8% vs fair');
    expect(mobileHtml).not.toContain('Capped $151');
    // Mobile vs fair renders crisp single-line whitespace-nowrap (no cramped 2-line border pill)
    expect(mobileHtml).toMatch(/data-testid="mobile-vs-fair-label"[^>]*whitespace-nowrap/);

    const desktopHtml = renderToStaticMarkup(
      createElement(DesktopRaceView, {
        race,
        meeting: sampleMeeting,
        topFourRunners: [fav, danseur],
        noVigEdges,
        onSelectRunner: () => {},
        expandedRunnerNums: new Set<number>(),
        onToggleRunnerForm: () => {},
        onToggleExpandAll: () => {},
      })
    );
    expect(desktopHtml).toContain('+68.8% vs fair');
    expect(desktopHtml).not.toContain('Capped $151');

    const drawerHtml = renderToStaticMarkup(
      createElement(RunnerAuditDrawer, { runner: danseur, race, onClose: () => {} })
    );
    expect(drawerHtml).toContain('data-testid="drawer-ev-strip"');
    expect(drawerHtml).not.toContain('Capped $151');
  });

  it('3. Keeps Mobile Recent Starts strictly 2 lines for Morphettville & Strathalbyn by placing Going on Line 2 and keeping Line 1 flex-nowrap', () => {
    const runner = makeRunner({
      recent_history: [
        {
          type: 'race',
          date: '2026-12-11',
          track: 'MORP',
          distance_m: 1200,
          track_condition: 'S5',
          age_restriction: '3YO+',
          class_code: 'MDN-SW',
          finish_pos: 4,
          field_size: 11,
          margin_l: 2.1,
          barrier: 6,
          weight_kg: 54.5,
          jockey: 'Brooke King',
          starting_price: 61.0,
        },
        {
          type: 'race',
          date: '2026-11-27',
          track: 'SBYN',
          distance_m: 1350,
          track_condition: 'G4',
          class_code: 'MDN-SW',
          finish_pos: 5,
          field_size: 12,
          margin_l: 3.4,
          barrier: 3,
          weight_kg: 55.0,
          jockey: 'Brooke King',
          starting_price: 41.0,
        },
      ],
    });

    const html = renderToStaticMarkup(
      createElement(RecentStartsList, {
        runner,
        raceDateIso: '2027-01-02',
        singleLineDesktop: true,
        expandableDetails: true,
      })
    );

    // Desktop 1-line preserved
    expect(html).toContain('data-testid="recent-start-desktop-line"');
    // Mobile Line 1 is flex-nowrap with Morphettville & Strathalbyn and NO Soft 5 / Good 4 wrapping between lines
    expect(html).toContain('data-testid="recent-start-mobile-line1"');
    expect(html).toContain('flex-nowrap');
    expect(html).toContain('Morphettville');
    expect(html).toContain('Strathalbyn');
    // Mobile Line 2 starts cleanly with full Going + class + metadata
    expect(html).toContain('data-testid="recent-start-mobile-going"');
    expect(html).toContain('title="Soft 5 · 3YO+ MDN-SW · Br 6 · 54.5kg · Brooke King · SP $61.00"');
    expect(html).toContain('title="Good 4 · MDN-SW · Br 3 · 55.0kg · Brooke King · SP $41.00"');
  });
});
