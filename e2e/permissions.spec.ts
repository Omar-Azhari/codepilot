import { expect, test } from "@playwright/test";

import { openRepo, signIn } from "./helpers";

test("viewer sees disabled triage with the reason, and the API refuses the write", async ({ page }) => {
  await signIn(page, "viewer");
  const repoId = await openRepo(page);
  await page.goto(`/r/${repoId}/findings`);
  await page.getByRole("table", { name: "Findings" }).locator("tbody tr").first().click();
  const detail = page.getByRole("complementary", { name: "Finding detail" });
  const ack = detail.getByRole("button", { name: /Acknowledge|Dismiss/ }).first();
  await expect(ack).toBeDisabled();
  await expect(detail.getByText(/Needs the reviewer role or higher/).first()).toBeVisible();

  const status = await page.evaluate(async (rid) => {
    const me = await fetch("/api/auth/me").then((r) => r.json());
    const list = await fetch(`/api/repositories/${rid}/findings?page_size=1`).then((r) => r.json());
    const r = await fetch(`/api/findings/${list.items[0].id}/dispositions`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-csrf-token": me.csrf_token },
      body: JSON.stringify({ action: "acknowledge" }),
    });
    return { status: r.status, body: await r.json() };
  }, repoId);
  expect(status.status).toBe(403);
  expect(status.body.error.message).toContain("reviewer role");
});

test("a member of another workspace gets not found, not the data", async ({ page }) => {
  await signIn(page, "viewer");
  const repoId = await openRepo(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, "outsider");
  await page.goto(`/r/${repoId}/findings`);
  await expect(page.getByRole("heading", { name: "Not found" })).toBeVisible();
  await expect(page.getByText("tokens.ts")).toHaveCount(0);
});
