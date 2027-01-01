import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  BET_VISIBILITY_CONFIG,
  getBetVisibility,
  getVisibleExotics,
  getVisibleMeetingMultis,
  isProminent,
  isRemoved,
  isSilent,
} from './betVisibility';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, '../../..');
const PY_VISIBILITY_PATH = path.join(REPO_ROOT, 'pipeline/config/bet_visibility.json');

describe('betVisibility 3-tier config parity', () => {
  it('mirrors pipeline/config/bet_visibility.json verbatim', () => {
    const pyCfg = JSON.parse(fs.readFileSync(PY_VISIBILITY_PATH, 'utf-8')) as {
      schema_version: number;
      model_version: string;
      prominent: string[];
      silent: string[];
      removed: string[];
    };

    expect(BET_VISIBILITY_CONFIG.schema_version).toBe(pyCfg.schema_version);
    expect(BET_VISIBILITY_CONFIG.model_version).toBe(pyCfg.model_version);
    expect([...BET_VISIBILITY_CONFIG.prominent]).toEqual(pyCfg.prominent);
    expect([...BET_VISIBILITY_CONFIG.silent]).toEqual(pyCfg.silent);
    expect([...BET_VISIBILITY_CONFIG.removed]).toEqual(pyCfg.removed);
  });

  it('classifies prominent, silent, and removed bet types accurately', () => {
    expect(getBetVisibility('win')).toBe('prominent');
    expect(getBetVisibility('trifecta')).toBe('prominent');
    expect(getBetVisibility('first4')).toBe('prominent');
    expect(isProminent('trifecta')).toBe(true);
    expect(isProminent('first4')).toBe(true);

    for (const key of ['place', 'each_way', 'quinella', 'exacta', 'quaddie', 'early_quaddie', 'running_double'] as const) {
      expect(getBetVisibility(key)).toBe('silent');
      expect(isSilent(key)).toBe(true);
      expect(isProminent(key)).toBe(false);
    }

    expect(getBetVisibility('srm')).toBe('removed');
    expect(getBetVisibility('duet')).toBe('removed');
    expect(isRemoved('srm')).toBe(true);
    expect(isRemoved('duet')).toBe(true);

    expect(getVisibleExotics()).toEqual(['trifecta', 'first4']);
    expect(getVisibleMeetingMultis()).toEqual([]);
  });
});
