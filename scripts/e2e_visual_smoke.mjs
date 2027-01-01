#!/usr/bin/env node
/**
 * Standalone Playwright visual E2E smoke script for Formline (outside `web/package.json`).
 *
 * Verifies:
 *   - 3 viewports (`390x844` mobile, `768x1024` tablet, `1440x900` desktop)
 *   - 2 themes (`light`, `dark`)
 *   - All 4 tabs (`Today`, `Racecards`, `Results`, `Model`)
 *   - 0 console errors & 0 uncaught page errors
 *   - 0 horizontal overflow (`scrollWidth <= innerWidth + 1`)
 *   - 0 `$NaN` or standalone `Unknown` text leaks
 *   - `vendor-charts` and `sampleData` chunks remain strictly lazy on initial `Today` load
 *   - Saves screenshots to `/tmp/formline_e2e_smoke/`
 *
 * Usage:
 *   node scripts/e2e_visual_smoke.mjs [--url https://horse-racing-app-jl.web.app] [--out /tmp/formline_e2e_smoke]
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';
import { pathToFileURL } from 'node:url';

const VIEWPORTS = [
  { name: 'mobile', width: 390, height: 844 },
  { name: 'tablet', width: 768, height: 1024 },
  { name: 'desktop', width: 1440, height: 900 },
];

const THEMES = ['light', 'dark'];

const TABS = [
  { key: 'today', label: 'Today' },
  { key: 'racecards', label: 'Racecards' },
  { key: 'results', label: 'Results' },
  { key: 'model', label: 'Model' },
];

function parseArgs(argv) {
  const args = {
    url: process.env.FORMLINE_E2E_URL || 'https://horse-racing-app-jl.web.app',
    outDir: process.env.FORMLINE_E2E_OUT || '/tmp/formline_e2e_smoke',
  };
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i] === '--url' && argv[i + 1]) {
      args.url = argv[i + 1];
      i += 1;
    } else if (argv[i] === '--out' && argv[i + 1]) {
      args.outDir = argv[i + 1];
      i += 1;
    }
  }
  return args;
}

async function loadPlaywright() {
  const candidates = [];
  if (process.env.PLAYWRIGHT_PATH) {
    candidates.push(pathToFileURL(process.env.PLAYWRIGHT_PATH).href);
  }
  candidates.push('playwright', 'playwright-core');
  for (const modName of candidates) {
    try {
      const mod = await import(modName);
      if (mod?.chromium) return mod;
    } catch {
      // Try next candidate
    }
  }
  throw new Error(
    'Playwright is not installed in the active Node resolution path. ' +
      'Run with NODE_PATH pointing to a Playwright installation or set PLAYWRIGHT_PATH.'
  );
}

async function clickTab(page, label) {
  const roleTab = page.getByRole('tab', { name: new RegExp(`^${label}$`, 'i') }).first();
  if ((await roleTab.count()) > 0 && (await roleTab.isVisible())) {
    await roleTab.click();
    return;
  }
  const roleBtn = page.getByRole('button', { name: new RegExp(`^${label}$`, 'i') }).first();
  if ((await roleBtn.count()) > 0 && (await roleBtn.isVisible())) {
    await roleBtn.click();
    return;
  }
  throw new Error(`Could not locate visible navigation button/tab for "${label}"`);
}

async function run() {
  const { url, outDir } = parseArgs(process.argv);
  await fs.mkdir(outDir, { recursive: true });

  const { chromium } = await loadPlaywright();
  const browser = await chromium.launch({ headless: true });
  const failures = [];
  const report = [];

  try {
    for (const vp of VIEWPORTS) {
      for (const theme of THEMES) {
        const context = await browser.newContext({
          viewport: { width: vp.width, height: vp.height },
          colorScheme: theme,
        });

        await context.addInitScript((chosenTheme) => {
          try {
            window.localStorage.setItem('turfedge_theme', chosenTheme);
          } catch {
            // ignore storage errors
          }
        }, theme);

        const page = await context.newPage();
        const consoleErrors = [];
        const pageErrors = [];
        const initialTodayScripts = new Set();
        let trackingInitialToday = true;

        page.on('console', (msg) => {
          if (msg.type() === 'error') {
            consoleErrors.push(msg.text());
          }
        });
        page.on('pageerror', (err) => {
          pageErrors.push(String(err));
        });
        page.on('request', (req) => {
          if (!trackingInitialToday) return;
          if (req.resourceType() === 'script' || /\.js(?:\?|$)/i.test(req.url())) {
            initialTodayScripts.add(req.url());
          }
        });

        await page.goto(url, { waitUntil: 'networkidle', timeout: 45000 });
        await page.waitForTimeout(800);

        // Verify lazy chunks (`vendor-charts` & `sampleData`) are NOT loaded on initial `Today`
        const eagerLazyLeaks = [...initialTodayScripts].filter((u) =>
          /vendor-charts|sampleData/i.test(u)
        );
        if (eagerLazyLeaks.length > 0) {
          failures.push(
            `[${vp.name}/${theme}/today] Eager lazy-chunk leak on initial load: ${eagerLazyLeaks.join(', ')}`
          );
        }
        trackingInitialToday = false;

        for (const tab of TABS) {
          if (tab.key !== 'today') {
            await clickTab(page, tab.label);
            await page.waitForTimeout(700);
          }

          const metrics = await page.evaluate(() => {
            const docEl = document.documentElement;
            const bodyText = document.body?.innerText || '';
            const hasNaN = /\$NaN\b/i.test(bodyText);
            const hasUnknown = /\bUnknown\b/.test(bodyText);
            const overflowPx = Math.max(0, docEl.scrollWidth - window.innerWidth);
            const isDarkApplied = docEl.classList.contains('dark');
            return {
              overflowPx,
              hasNaN,
              hasUnknown,
              isDarkApplied,
            };
          });

          const shotPath = path.join(outDir, `${vp.name}_${theme}_${tab.key}.png`);
          await page.screenshot({ path: shotPath, fullPage: false });

          const tag = `[${vp.name}/${theme}/${tab.key}]`;
          if (metrics.overflowPx > 1) {
            failures.push(`${tag} Horizontal overflow: ${metrics.overflowPx}px`);
          }
          if (metrics.hasNaN) {
            failures.push(`${tag} Found "$NaN" text leak`);
          }
          if (metrics.hasUnknown) {
            failures.push(`${tag} Found standalone "Unknown" text leak`);
          }
          if (theme === 'dark' && !metrics.isDarkApplied) {
            failures.push(`${tag} Dark theme class not applied on <html>`);
          }

          report.push({
            viewport: vp.name,
            theme,
            tab: tab.key,
            overflowPx: metrics.overflowPx,
            hasNaN: metrics.hasNaN,
            hasUnknown: metrics.hasUnknown,
            screenshot: shotPath,
          });
        }

        if (consoleErrors.length > 0) {
          failures.push(`[${vp.name}/${theme}] Console errors (${consoleErrors.length}): ${consoleErrors.join(' | ')}`);
        }
        if (pageErrors.length > 0) {
          failures.push(`[${vp.name}/${theme}] Page errors (${pageErrors.length}): ${pageErrors.join(' | ')}`);
        }

        await context.close();
      }
    }
  } finally {
    await browser.close();
  }

  const summary = {
    url,
    outDir,
    checks: report.length,
    failuresCount: failures.length,
    failures,
  };
  console.log(JSON.stringify(summary, null, 2));

  if (failures.length > 0) {
    process.exitCode = 1;
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
