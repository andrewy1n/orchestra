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

for (const name of ["area", "effort", "phase"]) {
	const route = PAGES.find(([page]) => page === name)?.[1] ?? "";
	test(`the ${name} title does not move when data arrives`, async ({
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
		const title = page.locator("main h1");
		await expect(page.locator("[data-loading] .bone").first()).toBeVisible();
		const before = await title.boundingBox();

		release();
		await expect(page.locator("[data-loading]")).toHaveCount(0, {
			timeout: 15_000,
		});
		expect((await title.boundingBox())?.y).toBe(before?.y);
	});
}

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
