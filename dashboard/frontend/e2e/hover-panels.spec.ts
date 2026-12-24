import { expect, type Locator, type Page, test } from "@playwright/test";
import { EFFORT, waitForPullRequests } from "./blueprint-support.js";

async function hover(page: Page, target: Locator): Promise<Locator> {
	await target.scrollIntoViewIfNeeded();
	await target.hover();
	const panel = page.locator("[data-peek]");
	await expect(panel).toBeVisible();
	return panel;
}

test("a phase row shows the problem and the stage", async ({
	page,
	request,
}) => {
	await waitForPullRequests(request);
	await page.goto(`/#/effort/${EFFORT}`);
	const row = page.locator('[data-phase-row="bp-build"]');
	const panel = await hover(page, row);
	await expect(panel).toContainText("E2E Problem.");
	await expect(panel).toContainText("Build stage.");
	await row.click();
	await expect(page).toHaveURL(new RegExp(`#/phase/${EFFORT}/bp-build$`));
});

test("keyboard focus opens the panel and Enter follows the link", async ({
	page,
}) => {
	await page.goto(`/#/effort/${EFFORT}`);
	const row = page.locator('[data-phase-row="bp-build"]');
	await expect(row).toBeVisible();
	await page.keyboard.press("Tab");
	await row.focus();
	await expect(page.locator("[data-peek]")).toBeVisible();
	await page.keyboard.press("Enter");
	await expect(page).toHaveURL(new RegExp(`#/phase/${EFFORT}/bp-build$`));
});

test("a sidebar count lists the items that need you", async ({ page }) => {
	await page.goto(`/#/effort/${EFFORT}`);
	const row = page
		.locator("[data-rail-item]")
		.filter({ has: page.locator("[data-rail-needs]") })
		.first();
	const count = Number.parseInt(
		(await row.locator("[data-rail-needs]").textContent()) ?? "",
		10,
	);
	const panel = await hover(page, row);
	await expect(panel.locator("li")).toHaveCount(count);
});

test("an idea title shows the detail of the idea", async ({ page }) => {
	await page.goto("/#/ideas");
	const panel = await hover(page, page.locator("a.idea-title").first());
	await expect(panel.locator("[data-idea-peek]")).not.toContainText("Loading");
	await expect(panel.getByRole("alert")).toHaveCount(0);
});

test("an artifact shows a larger preview", async ({ page }) => {
	await page.goto("/#/artifacts");
	const card = page.locator(".artifact-card").first();
	const panel = await hover(page, card.locator("a"));
	const small = await card.locator(".thumbnail").boundingBox();
	const large = await panel.locator(".thumbnail").boundingBox();
	expect(large?.height).toBeGreaterThan(2 * (small?.height ?? 0));
});
