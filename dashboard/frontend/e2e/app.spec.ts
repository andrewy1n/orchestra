import { expect, test } from "@playwright/test";

test("the packaged dashboard shows the seeded effort", async ({ page }) => {
	await page.goto("/#/effort/e2e-alpha");
	await expect(page.getByText("e2e-alpha").first()).toBeVisible();
});

test("the Areas directory shows the seeded area", async ({ page }) => {
	await page.goto("/#/areas");
	await expect(page.locator('[data-area-choice="e2e-area"]')).toBeVisible();
});

test("the directory selection opens the area detail view", async ({ page }) => {
	await page.goto("/#/areas");
	await page.locator('[data-area-choice="e2e-area"]').click();
	await expect(page).toHaveURL(/#\/area\/e2e-area$/);
	await expect(
		page.getByRole("region", { name: "Open efforts", exact: true }),
	).toBeVisible();
});

test("R30 a click on a phase row opens the phase page", async ({ page }) => {
	await page.goto("/#/effort/e2e-alpha");
	await page.getByText("E2E phase").first().click();
	await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
	await expect(page.locator("main [data-phase-page]")).toBeVisible();
	await expect(page.locator("main [data-phase-title]")).toHaveText("E2E phase");
	await expect(page.getByRole("dialog")).toHaveCount(0);
});
