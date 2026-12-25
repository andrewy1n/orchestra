/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";

async function openShipped(page: Page): Promise<void> {
	await page.goto("/#/shipped");
	await expect(page.locator('[data-shipped-phase="bp-merged"]')).toBeVisible();
}

test("a merged phase opens its phase page", async ({ page }) => {
	await openShipped(page);
	await page.locator('[data-shipped-phase="bp-merged"] a').click();
	await expect(page).toHaveURL(/#\/phase\/e2e-bp\/bp-merged$/);
	await expect(page.locator("[data-phase-title]")).toHaveText(
		"Merged blueprint phase",
	);
});

test("a filter keeps only its changes and internal changes open on demand", async ({
	page,
}) => {
	await openShipped(page);
	const internal = page.locator("main details").first();
	await expect(internal.locator("[data-change]").first()).toBeHidden();
	await internal.locator("summary").click();
	await expect(internal.locator("[data-change]").first()).toBeVisible();
	await page.locator('[data-filter="phases"]').click();
	await expect(page.locator("[data-shipped-phase]")).toHaveCount(2);
	await expect(page.locator("[data-change]")).toHaveCount(0);
});

for (const width of [320, 390, 700, 1280]) {
	test(`the Shipped page does not scroll sideways at ${width}px`, async ({
		page,
	}) => {
		await page.setViewportSize({ width, height: 900 });
		await openShipped(page);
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
