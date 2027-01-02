import { expect, test } from "@playwright/test";
import {
	EFFORT,
	expectNoHorizontalScroll,
	type Theme,
	useTheme,
	waitForPullRequests,
} from "./blueprint-support.js";
import { waitForPage } from "./loaded.ts";

const PAGES: [string, string, string][] = [
	[
		"phase page of a building phase",
		`/#/phase/${EFFORT}/bp-build`,
		"[data-tab-build]",
	],
	[
		"phase page of a drafted phase",
		`/#/phase/${EFFORT}/bp-draft`,
		"[data-phase-blockers]",
	],
	[
		"phase page of a done phase",
		`/#/phase/${EFFORT}/bp-done`,
		"[data-phase-outcome]",
	],
	[
		"phase page without a blueprint",
		`/#/phase/${EFFORT}/bp-legacy`,
		"[data-phase-legacy]",
	],
	["effort page", `/#/effort/${EFFORT}`, "[data-effort-phases]"],
	["Needs you", "/#/", '[data-panel="needs-you"] [data-needs]'],
];

for (const width of [1280, 390]) {
	for (const theme of ["light", "dark"] as Theme[]) {
		for (const [name, url, ready] of PAGES) {
			test(`@r10 the ${name} has no horizontal scroll at ${width}px in ${theme}`, async ({
				page,
				request,
			}) => {
				await waitForPullRequests(request);
				await page.setViewportSize({ width, height: 900 });
				await useTheme(page, theme);
				await page.goto(url);
				await expect(page.locator(ready).first()).toBeVisible();
				await expectNoHorizontalScroll(page);
			});
		}
	}
}

for (const width of [1280, 390]) {
	for (const theme of ["light", "dark"] as Theme[]) {
		test(`@r10 each tab and the open milestone fit at ${width}px in ${theme}`, async ({
			page,
			request,
		}) => {
			await waitForPullRequests(request);
			await page.setViewportSize({ width, height: 900 });
			await useTheme(page, theme);
			await page.goto(`/#/phase/${EFFORT}/bp-build`);
			await waitForPage(page, "phase");
			for (const tab of ["contract", "plan", "build", "review"]) {
				await page.locator(`[data-phase-tab="${tab}"]`).click();
				await expect(page.locator(`[data-phase-panel="${tab}"]`)).toBeVisible();
				if (tab === "plan") {
					await expect(page.locator("[data-tab-plan] svg")).toBeVisible();
				}
				await expectNoHorizontalScroll(page);
			}
			await page.goto(`/#/effort/${EFFORT}`);
			await page.locator('[data-act="list-phases"]').click();
			await expect(page.locator('[data-phase-row="bp-done"]')).toBeVisible();
			await expectNoHorizontalScroll(page);
			await page.locator('[data-act="list-phases"]').click();
			await page.locator('[data-milestone-link="bp-m1"]').click();
			for (const phase of ["bp-done", "bp-old"])
				await page.locator(`[data-outcome-toggle="${phase}"]`).click();
			await expect(page.locator("[data-criterion]").first()).toBeVisible();
			await expectNoHorizontalScroll(page);
		});
	}
}
