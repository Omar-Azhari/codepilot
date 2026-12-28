import { expect, type Page } from "@playwright/test";

export const PASSWORD = process.env.CODEPILOT_DEMO_PASSWORD ?? "codepilot-demo";

export const USERS = {
  owner: "maya.chen@quayside.test",
  maintainer: "devon.price@quayside.test",
  reviewer: "ines.duarte@quayside.test",
  viewer: "theo.walsh@quayside.test",
  outsider: "kofi.mensah@northwind.test",
} as const;

export async function signIn(page: Page, who: keyof typeof USERS) {
  await page.goto("/login");
  await page.getByLabel("Work email").fill(USERS[who]);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/w\//);
}

export async function openRepo(page: Page, name = "quayside-dock") {
  await page.getByRole("link", { name: new RegExp(name) }).first().click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  return page.url().match(/\/r\/([0-9a-f-]{36})/)![1];
}

/** Wait until the worker finishes the run shown on a run page. */
export async function waitForRun(page: Page) {
  await expect(page.getByText(/^(Completed|Failed|Cancelled)$/).first()).toBeVisible({ timeout: 60_000 });
}
