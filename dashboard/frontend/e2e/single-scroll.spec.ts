/// <reference lib="dom" />
import { expect, test } from "@playwright/test";

const PAGES = [
	"/#/milestone/e2e-bp/bp-m1",
	"/#/phase/e2e-bp/bp-done",
	"/#/phase/e2e-bp/bp-build",
	"/#/phase/e2e-alpha/e2e-phase",
	"/#/effort/e2e-bp",
	"/#/areas",
];

for (const url of PAGES) {
	test(`only the main area scrolls on ${url}`, async ({ page }) => {
		await page.setViewportSize({ width: 1360, height: 420 });
		await page.goto(url);
		await expect(page.locator("main h1").first()).toBeVisible();
		await expect
			.poll(() =>
				page
					.locator("main")
					.evaluate((main) => main.scrollHeight - main.clientHeight),
			)
			.toBeGreaterThan(0);
		const overflow = await page.evaluate(() => {
			const root = document.documentElement;
			return root.scrollHeight - root.clientHeight;
		});
		expect(overflow).toBe(0);
	});
}
