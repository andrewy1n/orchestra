/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";
import { LIVE_PHASE as PHASE, phaseUrl, setLive } from "./blueprint-support.ts";

async function openBuild(page: Page): Promise<void> {
	await page.goto(`${phaseUrl(PHASE)}/tab/build`);
	await expect(page.locator("[data-run-story]")).toBeVisible();
}

test.afterEach(async ({ request }) => {
	await setLive(request);
});

test("the phase page shows the conversation of the running agent", async ({
	page,
	request,
}) => {
	await setLive(request, "agent");
	await openBuild(page);
	const card = page.locator("[data-live-step]");
	await expect(card).toContainText("GPT-5.5");
	await expect(card).toContainText("pytest tests/shop tests/pages --maxfail=1");
	await expect(card).toContainText("running");
	await expect(page.locator("[data-phase-next]")).toHaveCount(0);

	await page.locator('[data-step="build"]').click();
	const dialog = page.locator("[data-step-dialog]");
	await expect(dialog).toContainText("The total now includes the tax.");
	await page.keyboard.press("Escape");
	await expect(dialog).toHaveCount(0);
});

test("a check opens its live output, and a review opens its findings", async ({
	page,
	request,
}) => {
	await setLive(request, "checks");
	await openBuild(page);
	const card = page.locator('[data-live-step="checks"]');
	await expect(card).toContainText("5 of 8 finished");
	await expect(card.locator('[data-check-output="test-shop"]')).toContainText(
		"tests/shop/test_tax.py",
	);
	await expect(card.locator("[data-checks-skipped]")).toContainText("docs");
	await card.locator('[data-check="types"]').click();
	const dialog = page.locator("[data-step-dialog]");
	await expect(dialog.locator('[data-check-output="types"]')).toContainText(
		"All checks passed.",
	);
	await page.keyboard.press("Escape");

	await page.locator('[data-step="review"]').click();
	await expect(dialog.locator("[data-verdict-finding]")).toHaveCount(2);
	await expect(dialog).toContainText("Blocks the merge");
});

test("Work and Runs say what the live phase does", async ({
	page,
	request,
}) => {
	await setLive(request, "agent");
	await page.goto("/#/");
	const line = page.locator(`[data-live-line="${PHASE}"]`);
	await expect(line).toContainText("Build cart-page");
	await expect(line).toContainText("pytest tests/shop tests/pages");
	await page.goto("/#/runs");
	await expect(line).toContainText("Build cart-page");
});

for (const width of [320, 390, 1280]) {
	test(`the run story does not scroll sideways at ${width}px`, async ({
		page,
		request,
	}) => {
		await setLive(request, "checks");
		await page.setViewportSize({ width, height: 900 });
		await openBuild(page);
		await expect(page.locator("[data-check-output] pre")).toBeVisible();
		const overflow = (): Promise<number> =>
			page.evaluate(() => {
				const main = document.querySelector("main");
				return (main?.scrollWidth ?? 0) - (main?.clientWidth ?? 0);
			});
		expect(await overflow()).toBe(0);
		await page.locator('[data-check="types"]').click();
		const dialog = page.locator("[data-step-dialog]");
		await expect(dialog).toBeVisible();
		expect(
			await dialog.evaluate((item) => item.scrollWidth - item.clientWidth),
		).toBe(0);
	});
}
