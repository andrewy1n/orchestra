/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";
import { waitForPage } from "./loaded.ts";

async function openRuns(page: Page): Promise<void> {
	await page.goto("/#/runs");
	await waitForPage(page, "runs");
	await expect(page.locator("[data-run-card]")).toBeVisible();
}

test("the Runs page shows the seeded runs and the phase that stopped", async ({
	page,
}) => {
	await openRuns(page);
	await expect(page.locator("[data-bar]")).toHaveCount(15);
	const card = page.locator('[data-run-card="e2e-wide"]');
	await expect(card).toContainText("Review found a problem");
	await expect(card).toContainText("3 stops in a row");
	await expect(card.getByRole("button", { name: "Copy prompt" })).toBeVisible();
	await expect(page.locator("[data-runs-older]")).toHaveText(
		"1 older run not shown.",
	);
	await card.getByRole("link", { name: "E2E wide phase" }).click();
	await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-wide$/);
});

test("a bar opens its run in the log from the keyboard", async ({ page }) => {
	await openRuns(page);
	await page.locator('[data-bar][tabindex="0"]').focus();
	await page.keyboard.press("Home");
	await expect(page.locator("[data-bar]").first()).toBeFocused();
	await page.keyboard.press("Enter");
	const row = page.locator('[data-run="bp-merged/run-01"]');
	await expect(row).toHaveAttribute("open", "");
	await expect(row.locator("summary")).toBeFocused();
	await expect(row).toContainText("Database is locked", { ignoreCase: true });
});

test("the log filters the runs and a row opens its jobs", async ({ page }) => {
	await openRuns(page);
	await page.locator('[data-filter="finished"]').click();
	await expect(page.locator("[data-run]")).toHaveCount(3);
	const row = page.locator('[data-run="bp-merged/run-09"]');
	await row.locator("summary").click();
	await expect(row.locator("tbody tr")).toHaveCount(3);
	await expect(row.getByRole("link", { name: "Open the phase" })).toBeVisible();
});

for (const width of [320, 390, 700, 1280]) {
	test(`the Runs page does not scroll sideways at ${width}px`, async ({
		page,
	}) => {
		await page.setViewportSize({ width, height: 900 });
		await openRuns(page);
		await page.locator("[data-run] summary").first().click();
		expect(
			await page.evaluate(() => {
				const main = document.querySelector("main");
				return [
					document.documentElement.scrollWidth - innerWidth,
					(main?.scrollWidth ?? 0) - (main?.clientWidth ?? 0),
				];
			}),
		).toEqual([0, 0]);
	});
}
