import { expect, type Locator, type Page, test } from "@playwright/test";
import { EFFORT, waitForPullRequests } from "./blueprint-support.js";
import { waitForAll } from "./loaded.ts";

async function hover(page: Page, target: Locator): Promise<Locator> {
	await waitForAll(page);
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
	const row = page.locator('[data-stop="bp-build"] a');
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
	const row = page.locator('[data-stop="bp-build"] a');
	await expect(row).toBeVisible();
	await page.keyboard.press("Tab");
	await row.focus();
	await expect(page.locator("[data-peek]")).toBeVisible();
	await page.keyboard.press("Enter");
	await expect(page).toHaveURL(new RegExp(`#/phase/${EFFORT}/bp-build$`));
});

test("a backlog row of an effort shows the detail of the idea and links to its page", async ({
	page,
}) => {
	await page.goto("/#/effort/e2e-artifacts");
	await expect(page.locator("[data-linked-artifacts]")).toBeVisible();
	const link = page.locator("[data-side-backlog] a").first();
	await expect(link).toHaveAttribute("href", "#/ideas/artifact-review");
	const panel = await hover(page, link);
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
