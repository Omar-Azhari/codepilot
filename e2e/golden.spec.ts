import { expect, test } from "@playwright/test";

import { openRepo, signIn, waitForRun } from "./helpers";

/**
 * Demo walkthrough: graph, PR evidence jump, dismissal with a reason, re-run on the fixed
 * commit, persisted triage, export, and the unsupported/truncated file states.
 */
test.describe.serial("demo walkthrough", () => {
  test("inspect, triage, re-run and export", async ({ page }) => {
    test.setTimeout(240_000);
    await signIn(page, "owner");
    const repoId = await openRepo(page);

    // 2. import graph from parsed imports, with a text alternative
    await page.getByRole("link", { name: "Architecture" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Architecture" })).toBeVisible();
    await expect(page.getByRole("img", { name: /\d+ modules and \d+ import edges/ })).toBeVisible();
    await page.getByRole("button", { name: /Module .*schedule\.ts, in a cycle/ }).first().click();
    const side = page.getByRole("complementary", { name: "Module detail" });
    await expect(side.getByText("src/domain/slots.ts").first()).toBeVisible();
    await page.getByRole("group", { name: "Representation" }).getByRole("button", { name: "List" }).click();
    await expect(page.getByRole("table", { name: "Modules" })).toBeVisible();

    // 3. analyse PR #41, then jump from a finding to its evidence line
    await page.goto(`/r/${repoId}/pulls/41`);
    await page.getByRole("button", { name: "Analyse PR" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Queue run" }).click();
    await expect(page).toHaveURL(/\/runs\//);
    await waitForRun(page);
    await expect(page.getByText("Completed").first()).toBeVisible();
    await page.goto(`/r/${repoId}/pulls/41`);
    const inspector = page.getByRole("complementary", { name: "Inspector" });
    // the summary cites the finding; its citation chip jumps to the evidence line
    await inspector.getByRole("button", { name: /Evidence R\d+: CP-SEC-002 .*reschedule\.ts:26/ }).click();
    const focused = page.locator("tr.focused").first();
    await expect(focused).toBeVisible();
    await expect(focused).toContainText("new Function");
    await expect(inspector.getByText("Code safety").first()).toBeVisible();

    // 4. dismiss the test-fixture token as a false positive, with a reason
    await page.goto(`/r/${repoId}/findings?q=tokens.ts`);
    await page.getByRole("table", { name: "Findings" }).getByText("tokens.ts").first().click();
    const detail = page.getByRole("complementary", { name: "Finding detail" });
    await detail.getByRole("button", { name: /Dismiss/ }).click();
    const dialog = page.getByRole("dialog", { name: "Dismiss finding" });
    await dialog.getByText("False positive").click();
    await dialog.getByLabel("Explanation for other reviewers").fill("Deterministic test signing value, not a credential.");
    await dialog.getByRole("button", { name: "Dismiss finding" }).click();
    await expect(detail.getByText("Dismissed").first()).toBeVisible();

    // 5. analyse the head of main, where eval was replaced by a parser
    await page.goto(`/r/${repoId}`);
    await page.getByRole("button", { name: "Analyse head" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Queue run" }).click();
    await expect(page).toHaveURL(/\/runs\//);
    await waitForRun(page);
    const stat = (label: string) => page.locator("dt", { hasText: new RegExp(`^${label}$`) }).locator("xpath=following-sibling::dd[1]");
    await expect(stat("Resolved")).toHaveText("1");
    await expect(stat("New")).toHaveText("1");

    // 6. the eval finding is resolved; the dismissal persisted
    await page.goto(`/r/${repoId}/findings?status=resolved`);
    await expect(page.getByRole("table", { name: "Findings" }).getByText("CP-SEC-002")).toBeVisible();
    await page.goto(`/r/${repoId}/findings?status=dismissed`);
    await expect(page.getByRole("table", { name: "Findings" }).getByText("tokens.ts").first()).toBeVisible();

    // 7. export the evidence-linked review report
    await page.goto(`/r/${repoId}/pulls/41`);
    await page.locator("summary", { hasText: "Export" }).click();
    const download = page.waitForEvent("download");
    await page.getByRole("menuitem", { name: /Review report \(Markdown\)/ }).click();
    expect((await download).suggestedFilename()).toMatch(/^codepilot-quayside-dock-pr41-[0-9a-f]{8}\.md$/);

    // 8. unsupported (binary) file and a truncated diff
    await page.goto(`/r/${repoId}/pulls/42`);
    const tree = page.getByRole("navigation", { name: "Changed files" });
    await tree.getByText("berth-catalog.ts").click();
    await expect(page.getByText(/Showing the first 1,200 of 1,610 diff rows/)).toBeVisible();
    await tree.getByText("dock-map.png").click();
    await expect(page.getByRole("region", { name: "Diff" }).getByText(/binary/i).first()).toBeVisible();
  });
});
