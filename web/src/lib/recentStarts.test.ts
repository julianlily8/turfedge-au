import { describe, it, expect } from 'vitest';
import {
  buildRecentStartsCaption,
  daysBetweenIso,
  formatSpellLabel,
  formatStartMargin,
  formatStartMarginDisplay,
  groupStartsByPrep,
  mapLegacyTrialsToRecentStarts,
  MAX_RECENT_STARTS,
  SPELL_GAP_DAYS,
} from './recentStarts';
import type { RecentStart } from './types';

describe('groupStartsByPrep', () => {
  it('detects debutant with 0 trials/jumpouts cleanly without empty table', () => {
    const res = groupStartsByPrep([], '2026-12-26', {
      isDebutant: true,
      careerStarts: 0,
      lastTwentyStarts: '',
    });
    expect(res.status).toBe('debutant_no_trials');
    expect(res.bannerText).toBe('First run ever — Debutant (no trials or jumpouts on record)');
    expect(res.preps).toEqual([]);
  });

  it('detects debutant WITH trials/jumpouts and lists them under Debutant heading', () => {
    const starts: RecentStart[] = [
      { type: 'trial', date: '2026-12-15', track: 'RHIL', distance_m: 900, finish_pos: 1, field_size: 8, margin_l: 0 },
      { type: 'jumpout', date: '2026-12-02', track: 'WFM', distance_m: 800, finish_pos: 3, field_size: 7, margin_l: 1.4 },
    ];
    const res = groupStartsByPrep(starts, '2026-12-26', { isDebutant: true, careerStarts: 0 });
    expect(res.status).toBe('debutant_with_trials');
    expect(res.bannerText).toBe('Debutant — 2 prior trials/jumpouts');
    expect(res.preps).toHaveLength(1);
    expect(res.preps[0].starts.map((s) => s.date)).toEqual(['2026-12-15', '2026-12-02']);
    expect(res.lastRaceDate).toBeNull();
    expect(res.daysSinceLastRace).toBeNull();
  });

  it('places 1st-up horse buildup trials BELOW the spell divider banner', () => {
    // Last race 2026-09-05 -> 112 days before 2026-12-26 (16 wks)
    const starts: RecentStart[] = [
      { type: 'trial', date: '2026-12-16', track: 'RAND', distance_m: 1050, finish_pos: 2, field_size: 9, margin_l: 0.4 },
      { type: 'jumpout', date: '2026-12-03', track: 'RAND', distance_m: 800, finish_pos: 1, field_size: 6, margin_l: 0 },
      { type: 'race', date: '2026-09-05', track: 'RAND', distance_m: 1400, finish_pos: 4, field_size: 12, margin_l: 1.8 },
      { type: 'race', date: '2026-08-22', track: 'RHIL', distance_m: 1200, finish_pos: 1, field_size: 10, margin_l: 0 },
    ];
    const res = groupStartsByPrep(starts, '2026-12-26');
    expect(res.status).toBe('raced');
    expect(res.isFirstUp).toBe(true);
    expect(res.daysSinceLastRace).toBe(112);
    expect(res.preps).toHaveLength(2);
    expect(res.preps[0].label).toBe('Current Prep');
    expect(res.preps[0].topSpellBanner).toBe('1st-up — Spelled 112 days · ~16 wks since last race');
    expect(res.preps[0].starts.map((s) => s.date)).toEqual(['2026-12-16', '2026-12-03']);
    expect(res.preps[1].label).toBe('Last Prep');
    expect(res.preps[1].starts.map((s) => s.date)).toEqual(['2026-09-05', '2026-08-22']);
  });

  it('handles 3rd-up horse with 49d-old JumpOut (Jundah case) without treating trial as last race or splitting prep', () => {
    const starts: RecentStart[] = [
      { type: 'race', date: '2026-12-09', track: 'SANH', distance_m: 1300, finish_pos: 7, field_size: 12, margin_l: 3.1 },
      { type: 'race', date: '2026-11-22', track: 'CRAN', distance_m: 1200, finish_pos: 2, field_size: 10, margin_l: 0.5, is_spell_before: true },
      { type: 'jumpout', date: '2026-11-04', track: 'PAKM', distance_m: 800, finish_pos: 1, field_size: 8, margin_l: 0 },
      { type: 'race', date: '2026-06-14', track: 'SALE', distance_m: 1400, finish_pos: 1, field_size: 11, margin_l: 0 },
    ];
    const res = groupStartsByPrep(starts, '2026-12-23');
    expect(res.isFirstUp).toBe(false);
    expect(res.lastRaceDate).toBe('2026-12-09');
    expect(res.daysSinceLastRace).toBe(14); // NOT 49!
    expect(res.preps).toHaveLength(2);
    expect(res.preps[0].label).toBe('Current Prep');
    expect(res.preps[0].starts.map((s) => `${s.type}:${s.date}`)).toEqual([
      'race:2026-12-09',
      'race:2026-11-22',
      'jumpout:2026-11-04',
    ]);
    expect(res.preps[0].spellBeforeBanner).toBe('Spelled 161 days · ~23 wks');
    expect(res.preps[1].label).toBe('Last Prep');
    expect(res.preps[1].starts.map((s) => s.date)).toEqual(['2026-06-14']);
  });

  it('splits multi-prep history across >= SPELL_GAP_DAYS boundaries cleanly', () => {
    expect(SPELL_GAP_DAYS).toBe(42);
    const starts: RecentStart[] = [
      { type: 'race', date: '2026-12-12', track: 'CAUL', distance_m: 1400, finish_pos: 2, field_size: 10 },
      { type: 'race', date: '2026-11-28', track: 'CAUL', distance_m: 1200, finish_pos: 3, field_size: 12 },
      // 70-day spell
      { type: 'race', date: '2026-09-19', track: 'FLEM', distance_m: 1600, finish_pos: 5, field_size: 14 },
      // 84-day spell
      { type: 'race', date: '2026-06-27', track: 'FLEM', distance_m: 1400, finish_pos: 1, field_size: 11 },
    ];
    const res = groupStartsByPrep(starts, '2026-12-26');
    expect(res.preps.map((p) => p.label)).toEqual(['Current Prep', 'Last Prep', '2 Preps Ago']);
    expect(res.preps[0].spellBeforeBanner).toBe('Spelled 70 days · ~10 wks');
    expect(res.preps[1].spellBeforeBanner).toBe('Spelled 84 days · ~12 wks');
  });

  it('caps combined entries at 10 and strictly excludes raceDate or post-race lookahead rows', () => {
    const starts: RecentStart[] = [
      // Lookahead entries on/after raceDate MUST be dropped before capping
      { type: 'race', date: '2026-12-26', track: 'RAND', distance_m: 1200, finish_pos: 1 },
      { type: 'race', date: '2026-12-28', track: 'RAND', distance_m: 1200, finish_pos: 2 },
      // 12 genuine pre-race entries (should cap to 10 newest)
      ...Array.from({ length: 12 }, (_, i) => ({
        type: 'race' as const,
        date: `2026-${String(12 - Math.floor(i / 2)).padStart(2, '0')}-${i % 2 === 0 ? '20' : '05'}`,
        track: 'RAND',
        distance_m: 1200,
        finish_pos: (i % 5) + 1,
      })),
    ];

    const res = groupStartsByPrep(starts, '2026-12-26');
    expect(res.totalShown).toBe(MAX_RECENT_STARTS);
    expect(res.wasCapped).toBe(true);
    const allDates = res.preps.flatMap((p) => p.starts.map((s) => s.date));
    expect(allDates).toHaveLength(10);
    expect(allDates.every((d) => d < '2026-12-26')).toBe(true);
  });

  it('hides bogus 0.0L margins on finish_pos > 1 and clarifies legacy fallback caption when last_twenty_starts has race form', () => {
    expect(formatStartMargin(0.0, 5)).toBeNull();
    expect(formatStartMargin(0.0, 1)).toBe('0.0L');
    expect(formatStartMargin(1.4, 3)).toBe('1.4L');

    // Jackknife legacy doc: 1 Racing Australia JumpOut (5/6, margin 0.0) + non-empty race form
    const mapped = mapLegacyTrialsToRecentStarts([
      {
        date: '2026-10-13',
        venue: 'BRAT',
        distance: 1100,
        position: 5,
        starters: 6,
        margin: 0.0,
        kind: 'JumpOut',
        source: 'Racing Australia JumpOut',
      },
    ]);
    expect(mapped[0].type).toBe('jumpout');
    expect(mapped[0].margin_l).toBeUndefined();

    const grouped = groupStartsByPrep(mapped, '2026-12-26', {
      isDebutant: false,
      lastTwentyStarts: '8x0800x643',
    });
    expect(grouped.preps[0].label).toBe('Recent Jumpouts');

    const caption = buildRecentStartsCaption(grouped, {
      hasStructuredHistory: false,
      lastTwentyStarts: '8x0800x643',
    });
    expect(caption).toBe(
      'Showing 1 jumpout on record · Full per-start race rows (date, track, class, SP, margin) will appear once start-history ingestion is live.'
    );
    expect(caption).not.toContain('Showing 1 tracked start');

    // Structured history caption uses plain "Last N runs (incl. X jumpouts)" with ZERO "tracked" jargon
    const structuredGrouped = groupStartsByPrep(
      [
        { type: 'race', date: '2026-09-24', track: 'MOE', distance_m: 1000, finish_pos: 9, field_size: 9 },
        { type: 'jumpout', date: '2026-09-16', track: 'MORN', distance_m: 800, finish_pos: 4, field_size: 6 },
        { type: 'race', date: '2026-08-24', track: 'PAKS', distance_m: 1000, finish_pos: 9, field_size: 9 },
        { type: 'jumpout', date: '2026-08-11', track: 'PAKS', distance_m: 750, finish_pos: 3, field_size: 8 },
        { type: 'race', date: '2026-01-11', track: 'WNBL', distance_m: 1200, finish_pos: 12, field_size: 12 },
      ],
      '2026-12-26',
      { isDebutant: false, lastTwentyStarts: '8x1080x99x' }
    );
    const structuredCaption = buildRecentStartsCaption(structuredGrouped, {
      hasStructuredHistory: true,
      lastTwentyStarts: '8x1080x99x',
    });
    expect(structuredCaption).toBe('Last 3 races + 2 jumpouts');
    expect(structuredCaption).not.toContain('tracked');
  });

  it('deduplicates RECENT TRIALS rows sharing exact (date, margin) keeping the richer row with distance and field size', () => {
    const mapped = mapLegacyTrialsToRecentStarts([
      {
        date: '2026-12-15',
        kind: 'Trial',
        venue: 'Rosehill Gardens',
        position: 4,
        margin: 3.7,
      },
      {
        date: '2026-12-15',
        kind: 'Trial',
        venue: 'RHIL',
        distance: 1030,
        position: 4,
        starters: 7,
        margin: 3.7,
      },
      {
        date: '2026-12-01',
        kind: 'Trial',
        venue: 'WFM',
        distance: 800,
        position: 1,
        starters: 8,
        margin: 0.5,
      },
    ]);

    const grouped = groupStartsByPrep(mapped, '2026-12-26', {
      isDebutant: false,
      lastTwentyStarts: '1234',
    });
    expect(grouped.totalShown).toBe(2);
    const starts = grouped.preps[0].starts;
    expect(starts).toHaveLength(2);
    expect(starts[0].date).toBe('2026-12-15');
    expect(starts[0].track).toBe('RHIL');
    expect(starts[0].distance_m).toBe(1030);
    expect(starts[0].field_size).toBe(7);
  });

  it('inserts a spell divider between consecutive starts/trials >= 60 days apart (Geraldton R1 #9 Jolly Joy case)', () => {
    const jollyJoyStarts: RecentStart[] = [
      { type: 'race', date: '2026-12-10', track: 'GERA', distance_m: 1200, finish_pos: 2, field_size: 11, margin_l: 0.4 },
      { type: 'trial', date: '2026-11-16', track: 'LARK', distance_m: 950, finish_pos: 2, field_size: 8, margin_l: 0.2 },
      // 154-day gap between consecutive trials -> MUST split with spell divider!
      { type: 'trial', date: '2026-06-15', track: 'LARK', distance_m: 950, finish_pos: 4, field_size: 9, margin_l: 2.1 },
      { type: 'trial', date: '2026-06-02', track: 'LARK', distance_m: 950, finish_pos: 5, field_size: 7, margin_l: 3.0 },
      // 113-day gap between consecutive trials -> MUST split with spell divider!
      { type: 'trial', date: '2026-02-09', track: 'LARK', distance_m: 950, finish_pos: 6, field_size: 8, margin_l: 4.5 },
    ];

    const grouped = groupStartsByPrep(jollyJoyStarts, '2026-12-27', {
      isDebutant: false,
      lastTwentyStarts: '2',
    });

    expect(grouped.status).toBe('raced');
    expect(grouped.preps).toHaveLength(3);
    expect(grouped.preps[0].label).toBe('Current Prep');
    expect(grouped.preps[0].starts.map((s) => s.date)).toEqual(['2026-12-10', '2026-11-16']);
    expect(grouped.preps[0].spellBeforeBanner).toBe('Spelled 154 days · ~22 wks');
    expect(grouped.preps[1].label).toBe('Earlier Trials');
    expect(grouped.preps[1].starts.map((s) => s.date)).toEqual(['2026-06-15', '2026-06-02']);
    expect(grouped.preps[1].spellBeforeBanner).toBe('Spelled 113 days · ~16 wks');
    expect(grouped.preps[2].label).toBe('Earlier Trials');
    expect(grouped.preps[2].starts.map((s) => s.date)).toEqual(['2026-02-09']);
  });

  it('also splits debutant trial-to-trial >= 60-day gaps with a spell divider', () => {
    const starts: RecentStart[] = [
      { type: 'trial', date: '2026-12-14', track: 'LARK', distance_m: 950, finish_pos: 1, field_size: 8, margin_l: 0 },
      { type: 'trial', date: '2026-08-03', track: 'LARK', distance_m: 950, finish_pos: 5, field_size: 9, margin_l: 3.2 },
    ];
    const grouped = groupStartsByPrep(starts, '2026-12-27', {
      isDebutant: true,
      careerStarts: 0,
    });
    expect(grouped.status).toBe('debutant_with_trials');
    expect(grouped.preps).toHaveLength(2);
    expect(grouped.preps[0].spellBeforeBanner).toBe('Spelled 133 days · ~19 wks');

    // Batch E.1 & E.3: exact spell days (tilde only on rounded weeks), DST safety, and win vs beaten margin clarity
    expect(formatSpellLabel(53)).toBe('Spelled 53 days · ~8 wks');
    expect(formatSpellLabel(86)).toBe('Spelled 86 days · ~12 wks');
    expect(daysBetweenIso('2026-10-01', '2026-10-10')).toBe(9); // crosses AU DST spring-forward cleanly
    expect(formatStartMarginDisplay(0.6, 1)).toBe('Won 0.6L');
    expect(formatStartMarginDisplay(0.6, 1, { verbose: true })).toBe('Won by 0.6L');
    expect(formatStartMarginDisplay(3.8, 2)).toBe('3.8L');
    expect(formatStartMarginDisplay(3.8, 2, { verbose: true })).toBe('Beaten 3.8L');

    // Cycle 21: sub-0.05L margins render as nose (never "Won 0.0L" or "0.0L")
    expect(formatStartMarginDisplay(0.02, 1)).toBe('Won (Nse)');
    expect(formatStartMarginDisplay(0.02, 1, { verbose: true })).toBe('Won by a nose');
    expect(formatStartMarginDisplay(0.02, 2)).toBe('Nse');
    expect(formatStartMarginDisplay(0.02, 2, { verbose: true })).toBe('Beaten a nose');
    expect(formatStartMarginDisplay(0, 1, { isDeadHeat: true })).toBe('Won (DH)');
  });
});
