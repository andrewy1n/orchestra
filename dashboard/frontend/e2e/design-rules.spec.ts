/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";
import { openPhase, openTab } from "./blueprint-support.ts";

const PAGES = [
	["Work", "/#/", "main [data-hub]"],
	["Areas", "/#/areas", "main [data-product-index]"],
	["area", "/#/area/e2e-area", "[data-area-screen]"],
	["effort", "/#/effort/e2e-bp", "[data-effort-title]"],
	["milestone", "/#/milestone/e2e-bp/bp-m1", "[data-milestone-title]"],
	["Ideas", "/#/ideas", '[data-open-idea="work-walkthrough"]'],
	["Journal", "/#/journal/e2e-alpha", "[data-journal-screen]"],
	["Artifacts", "/#/artifacts", "main .artifact-card"],
] as const;

async function expectSeparateSurfaces(page: Page): Promise<void> {
	await expect(page.locator(".surface").first()).toBeVisible();
	const nested = await page
		.locator(".surface .surface")
		.evaluateAll((elements) =>
			elements.map((element) => element.outerHTML.slice(0, 160)),
		);
	expect(nested).toEqual([]);
}

for (const [name, route, ready] of PAGES) {
	test(`the ${name} page puts no surface inside a surface`, async ({
		page,
	}) => {
		await page.goto(route);
		await expect(page.locator(ready).first()).toBeVisible();
		await expectSeparateSurfaces(page);
	});
}

test("the phase page puts no surface inside a surface", async ({
	page,
	request,
}) => {
	for (const phase of ["bp-draft", "bp-done"]) {
		await openPhase(page, request, phase);
		for (const tab of ["build", "contract", "plan", "proof"]) {
			await openTab(page, tab);
			await expectSeparateSurfaces(page);
		}
	}
});
