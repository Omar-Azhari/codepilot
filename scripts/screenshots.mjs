#!/usr/bin/env node
/**
 * Capture the README screenshots from a running stack.
 *
 *   node scripts/screenshots.mjs [baseUrl]
 *
 * Expects demo data with the walkthrough already applied (the E2E suite leaves it that way).
 */
import { chromium } from '@playwright/test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const out = (name) => path.join(root, 'docs', 'screenshots', `${name}.png`);
const base = process.argv[2] ?? process.env.CODEPILOT_E2E_URL ?? 'http://127.0.0.1:3040';

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, baseURL: base });
const page = await context.newPage();

await page.goto('/login');
await page.getByLabel('Work email').fill('maya.chen@quayside.test');
await page.getByLabel('Password').fill(process.env.CODEPILOT_DEMO_PASSWORD ?? 'codepilot-demo');
await page.getByRole('button', { name: 'Sign in' }).click();
await page.waitForURL(/\/w\//);
await page.getByRole('link', { name: 'quayside-dock' }).first().click();
await page.waitForURL(/\/r\/[^/]+/);
const repoUrl = page.url().replace(/\/r\/([^/]+).*/, '/r/$1');

async function shot(name, url, ready) {
  await page.goto(url);
  await ready();
  await page.waitForTimeout(400);
  await page.screenshot({ path: out(name) });
  console.log(`saved docs/screenshots/${name}.png`);
}

await shot('overview', repoUrl, () => page.getByRole('heading', { level: 1 }).waitFor());

await shot('pull-request', `${repoUrl}/pulls/41`, async () => {
  await page.getByRole('button', { name: /Evidence R\d+: CP-SEC-002 .*reschedule\.ts:26/ }).click();
  await page.locator('tr.focused').first().waitFor();
});

await shot('truncated-diff', `${repoUrl}/pulls/42`, async () => {
  await page.getByRole('button', { name: /berth-catalog\.ts/ }).first().click();
  await page.getByText(/Showing the first 1,200/).waitFor();
});

await shot('findings', `${repoUrl}/findings?status=open&status=dismissed&status=resolved`, async () => {
  await page.locator('tbody tr').first().click();
  await page.getByRole('complementary', { name: 'Finding detail' }).getByText('Why this rule exists').waitFor();
});

await shot('architecture', `${repoUrl}/architecture`, () =>
  page.getByRole('img', { name: /modules and .* import edges/ }).waitFor(),
);

await shot('runs', `${repoUrl}/runs`, () => page.getByRole('heading', { level: 1 }).waitFor());

const mobile = await browser.newContext({
  viewport: { width: 390, height: 844 },
  deviceScaleFactor: 2,
  isMobile: true,
  hasTouch: true,
  baseURL: base,
  storageState: await context.storageState(),
});
const phone = await mobile.newPage();
await phone.goto(`${repoUrl}/pulls/41`);
await phone.getByText('reschedule.ts').first().waitFor();
await phone.waitForTimeout(400);
await phone.screenshot({ path: out('mobile') });
console.log('saved docs/screenshots/mobile.png');

await browser.close();
