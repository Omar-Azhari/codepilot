import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against a running stack (web + API + worker), for example
 * `node scripts/devstack.mjs dev` or `docker compose up`. The global setup resets the
 * database the API uses and re-seeds the synthetic demo data.
 */
export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [["list"]],
  use: {
    baseURL: process.env.CODEPILOT_E2E_URL ?? "http://127.0.0.1:3040",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } }, grepInvert: /@mobile/ },
    { name: "mobile", use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } }, grep: /@mobile/ },
  ],
});
