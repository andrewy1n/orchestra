/// <reference lib="dom" />
import { expect, test } from "@playwright/test";

const PAGES = [
	["Work", "/#/"],
	["Runs", "/#/runs"],
	["Shipped", "/#/shipped"],
	["Areas", "/#/areas"],
	["area", "/#/area/e2e-area"],
	["effort", "/#/effort/e2e-bp"],
	["milestone", "/#/milestone/e2e-bp/bp-m1"],
	["Ideas", "/#/ideas"],
	["idea", "/#/ideas/record-which-host-and-session-wrote-each-record"],
	["Repairs", "/#/repairs"],
	["repair detail", "/#/repairs/walkthrough-limit"],
	["Artifacts", "/#/artifacts"],
	["phase", "/#/phase/e2e-bp/bp-build"],
] as const;

for (const [name, route] of PAGES) {
	test(`the ${name} page shows bones until the server answers`, async ({
		page,
	}) => {
		let release = () => {};
		const answered = new Promise<void>((resolve) => {
			release = resolve;
		});
		await page.route(/\/api\/(?!events)/, async (request) => {
			await answered;
			await request.continue();
		});

		await page.goto(route);
		await expect(page.locator("[data-loading] .bone").first()).toBeVisible();
		await expect(page.getByRole("status").first()).toContainText("Loading");

		release();
		await expect(page.locator("[data-loading]")).toHaveCount(0, {
			timeout: 15_000,
		});
	});
}
