import { expect, test } from "@playwright/test";

import { openRepo, signIn } from "./helpers";

test("a server error shows a retry that recovers", async ({ page }) => {
  await signIn(page, "reviewer");
  const repoId = await openRepo(page);
  let failing = true;
  await page.route("**/api/repositories/*/findings?*", (route) =>
    failing
      ? route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({ error: { code: "unavailable", message: "Database is restarting.", request_id: "e2e-req-1" } }),
        })
      : route.continue(),
  );
  await page.goto(`/r/${repoId}/findings`);
  await expect(page.getByRole("alert").getByText("Something went wrong")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("e2e-req-1")).toBeVisible();
  failing = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("table", { name: "Findings" }).locator("tbody tr").first()).toBeVisible();
});

test("losing the network shows the offline state, then recovers", async ({ page }) => {
  await signIn(page, "reviewer");
  const repoId = await openRepo(page);
  await page.route("**/api/repositories/*/graph*", (route) => route.abort("internetdisconnected"));
  await page.goto(`/r/${repoId}/architecture`);
  await expect(page.getByText("Can't reach CodePilot")).toBeVisible({ timeout: 20_000 });
  await page.unroute("**/api/repositories/*/graph*");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("img", { name: /modules and \d+ import edges/ })).toBeVisible();
});

test("mobile shows the file list and a unified diff @mobile", async ({ page }) => {
  await signIn(page, "reviewer");
  const repoId = await openRepo(page);
  await page.goto(`/r/${repoId}/pulls/42`);
  await expect(page.getByRole("navigation", { name: "Changed files" })).toBeVisible();
  const split = page.getByRole("group", { name: "Diff layout" }).getByRole("button", { name: /Split|Side/ });
  await expect(split).toBeDisabled();
});
