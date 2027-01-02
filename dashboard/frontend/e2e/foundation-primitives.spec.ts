/// <reference lib="dom" />
import { expect, test } from "@playwright/test";
import { waitForPage } from "./loaded.ts";

test.afterEach(async ({ page }) => {
	await page.unrouteAll({ behavior: "ignoreErrors" });
});

const PHASE_URL = "/#/phase/e2e-alpha/e2e-phase";

test("R1 a shadcn tab trigger renders at a font size of 14px", async ({
	page,
}) => {
	await page.goto(PHASE_URL);
	await waitForPage(page, "phase");
	await expect(page.locator("[data-phase-tab]").first()).toHaveCSS(
		"font-size",
		"14px",
	);
});

test("R22 a shadcn tab trigger renders at a font weight of 500", async ({
	page,
}) => {
	await page.goto(PHASE_URL);
	await waitForPage(page, "phase");
	await expect(page.locator("[data-phase-tab]").first()).toHaveCSS(
		"font-weight",
		"500",
	);
});

test("R23 a shadcn tab trigger has a horizontal padding of 8px", async ({
	page,
}) => {
	await page.goto(PHASE_URL);
	await waitForPage(page, "phase");
	const trigger = page.locator("[data-phase-tab]").first();
	await expect(trigger).toHaveCSS("padding-left", "8px");
	await expect(trigger).toHaveCSS("padding-right", "8px");
});
