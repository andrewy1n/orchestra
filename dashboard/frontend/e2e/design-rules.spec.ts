/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";
import {
	LIVE_SCREENS,
	openPhase,
	openTab,
	REVIEW_PHASE,
	REVIEW_STATES,
	setLive,
	setReviewState,
} from "./blueprint-support.ts";

const PAGES = [
	["Work", "/#/", "main [data-hub]"],
	["Runs", "/#/runs", "[data-run-card]"],
	["Shipped", "/#/shipped", "[data-shipped-phase]"],
	["Areas", "/#/areas", "main [data-product-index]"],
	["area", "/#/area/e2e-area", "[data-area-screen]"],
	["effort", "/#/effort/e2e-bp", "[data-effort-title]"],
	["milestone", "/#/milestone/e2e-bp/bp-m1", "[data-milestone-title]"],
	["Ideas", "/#/ideas", '[data-item-row="work-walkthrough"]'],
	[
		"idea",
		"/#/ideas/record-which-host-and-session-wrote-each-record",
		"[data-idea-page] .surface",
	],
	["Repairs", "/#/repairs", "[data-repairs-index] .surface"],
	[
		"repair detail",
		"/#/repairs/walkthrough-limit",
		"[data-repair-page] .surface",
	],
	["Artifacts", "/#/artifacts", "main .artifact-card"],
	[
		"phase environment",
		"/#/phase/e2e-bp/bp-build/tab/build",
		"[data-phase-environment]",
	],
] as const;

async function expectSeparateSurfaces(
	page: Page,
	{ allowMilestonePhaseCard = false } = {},
): Promise<void> {
	await expect(page.locator(".surface").first()).toBeVisible();
	const nested = await page
		.locator(".surface .surface")
		.evaluateAll(
			(elements, allow) =>
				elements
					.filter(
						(element) =>
							!(
								allow &&
								element.matches("[data-phase-card]") &&
								element.closest(".surface[data-milestone-delivery]")
							),
					)
					.map((element) => element.outerHTML.slice(0, 160)),
			allowMilestonePhaseCard,
		);
	expect(nested).toEqual([]);
}

for (const [name, route, ready] of PAGES) {
	test(`the ${name} page puts no surface inside a surface`, async ({
		page,
	}) => {
		await page.goto(route);
		await expect(page.locator("[data-loading]")).toHaveCount(0);
		await expect(page.locator(ready).first()).toBeVisible();
		await expectSeparateSurfaces(page, {
			allowMilestonePhaseCard: name === "Work",
		});
	});
}

test("the New idea form puts no surface inside a surface", async ({ page }) => {
	await page.goto("/#/ideas");
	await page.getByRole("button", { name: "New idea" }).click();
	await expect(page.locator("[data-new-idea-form]")).toBeVisible();
	await expectSeparateSurfaces(page);
});

test("idea edit mode puts no surface inside a surface", async ({ page }) => {
	await page.goto("/#/ideas/record-which-host-and-session-wrote-each-record");
	await page.locator("[data-edit-idea]").click();
	await expect(page.locator("[data-save-idea]")).toBeVisible();
	await expectSeparateSurfaces(page);
});

for (const [name, route] of [
	["Ideas", "/#/ideas"],
	["Repairs", "/#/repairs"],
] as const) {
	test(`the closed ${name} tab puts no surface inside a surface`, async ({
		page,
	}) => {
		await page.goto(route);
		await page.getByRole("tab", { name: /Closed/ }).click();
		await expect(page.locator("[data-group]").first()).toBeVisible();
		await expectSeparateSurfaces(page);
	});
}

test("the phase page puts no surface inside a surface", async ({
	page,
	request,
}) => {
	for (const phase of ["bp-draft", "bp-done"]) {
		await openPhase(page, request, phase);
		for (const tab of ["build", "review", "contract", "plan"]) {
			await openTab(page, tab);
			await expectSeparateSurfaces(page);
		}
	}
});

for (const state of REVIEW_STATES) {
	test(`the phase page in the ${state} review state puts no surface inside a surface`, async ({
		page,
		request,
	}) => {
		try {
			await setReviewState(request, state);
			await page.goto(`/#/phase/e2e-bp/${REVIEW_PHASE}/tab/review`);
			await expect(page.locator("[data-phase-pr]")).toHaveAttribute(
				"data-pr-kind",
				"full",
			);
			await expect(page.locator("[data-review-ci]")).toBeVisible();
			await expectSeparateSurfaces(page);
			await openTab(page, "build");
			await expectSeparateSurfaces(page);
		} finally {
			await setReviewState(request, "default");
		}
	});
}

for (const [name, mode, route, ready] of LIVE_SCREENS) {
	test(`the ${name} screen puts no surface inside a surface`, async ({
		page,
		request,
	}) => {
		try {
			await setLive(request, mode);
			await page.goto(route);
			await expect(page.locator(ready).first()).toBeVisible();
			await expectSeparateSurfaces(page, {
				allowMilestonePhaseCard: name === "home-live",
			});
		} finally {
			await setLive(request);
		}
	});
}
