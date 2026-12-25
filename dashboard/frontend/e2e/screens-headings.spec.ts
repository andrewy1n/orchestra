/// <reference lib="dom" />
import { expect, test } from "@playwright/test";

const AREA_URL = "/#/area/e2e-area";

test("R7 the area page has one h1 holding the area title", async ({ page }) => {
	await page.goto(AREA_URL);
	await expect(page.locator("[data-area-screen]")).toBeVisible();
	const headings = page.locator("main h1");
	await expect(headings).toHaveCount(1);
	await expect(headings).toContainText("E2E area");
});

test("R8 the area page h1 uses the desktop heading size", async ({ page }) => {
	await page.goto(AREA_URL);
	await expect(page.locator("[data-area-screen]")).toBeVisible();
	await expect(page.locator("main h1")).toHaveCSS("font-size", "30px");
});

test("R9 the Areas overview has one h1 reading Areas", async ({ page }) => {
	await page.goto("/#/areas");
	await expect(page.locator("[data-product-index]")).toBeVisible();
	const headings = page.locator("main h1");
	await expect(headings).toHaveCount(1);
	await expect(headings).toHaveText("Areas");
});

test("an area in progress shows its phases as a branch", async ({ page }) => {
	await page.goto("/#/areas");
	const preview = page.locator('[data-area-preview="e2e-area"]');
	await expect(preview).toBeVisible();
	await expect(preview.getByRole("heading")).toHaveText("E2E area");
	await expect(preview.locator('[data-state="now"]').first()).toBeVisible();
	await expect(preview.getByText(/\d of \d phases done/)).toBeVisible();
	await expect(page.locator("nav.rail")).toHaveCount(0);
});
