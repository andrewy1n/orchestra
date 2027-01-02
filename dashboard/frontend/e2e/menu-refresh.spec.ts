/// <reference lib="dom" />
import { expect, test } from "@playwright/test";
import { waitForPage } from "./loaded.ts";

test("a data refresh keeps the focus in the open phase menu", async ({
	page,
}) => {
	let served = 0;
	await page.addInitScript(() => {
		const Real = window.EventSource;
		window.EventSource = class extends Real {
			constructor(url: string | URL, options?: EventSourceInit) {
				super(url, options);
				window.addEventListener("e2e-refresh", () =>
					this.dispatchEvent(
						new MessageEvent("message", { data: '{"token":"refresh"}' }),
					),
				);
			}
		};
	});
	await page.route("**/api/snapshot*", async (route) => {
		const response = await route.fetch();
		const body = await response.json();
		served += 1;
		await route.fulfill({ json: { ...body, token: `refresh-${served}` } });
	});
	await page.goto("/#/phase/e2e-bp/bp-done");
	await waitForPage(page, "menu");
	await page.locator("[data-siblings]").focus();
	await page.keyboard.press("Enter");
	await expect(
		page.getByRole("menuitem", { name: "Finished blueprint phase" }),
	).toBeFocused();
	await page.keyboard.press("End");
	await page.keyboard.press("ArrowUp");
	const item = page.getByRole("menuitem", { name: "Phase before Outcomes" });
	await expect(item).toBeFocused();
	const before = served;
	await page.evaluate(() => window.dispatchEvent(new Event("e2e-refresh")));
	await expect.poll(() => served).toBeGreaterThan(before);
	await page.waitForTimeout(500);
	await expect(item).toBeFocused();
});
