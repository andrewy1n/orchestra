import { expect, test } from "@playwright/test";
import { EFFORT, waitForPullRequests } from "./blueprint-support.js";

const EFFORT_URL = `/#/effort/${EFFORT}`;
const MILESTONE = '[data-milestone="bp-m1"]';

async function openMilestone(page: import("@playwright/test").Page) {
	await page.goto(EFFORT_URL);
	await expect(page.locator(MILESTONE)).toBeVisible();
	if (
		(await page
			.locator('[data-milestone-toggle="bp-m1"]')
			.getAttribute("aria-expanded")) !== "true"
	) {
		await page.locator('[data-milestone-toggle="bp-m1"]').click();
	}
	await expect(page.locator(`${MILESTONE} [data-exit-criteria]`)).toBeVisible();
}

test("@r6 a milestone shows its Exit criteria marks and the met count", async ({
	page,
	request,
}) => {
	await waitForPullRequests(request);
	await openMilestone(page);
	const criteria = page.locator(`${MILESTONE} [data-exit-criteria]`);
	await expect(criteria.locator("[data-exit-criteria-summary]")).toHaveText(
		"Exit criteria · 1 of 3 recorded as met",
	);
	await criteria.locator("summary").click();
	await expect(criteria.locator("[data-criterion]")).toHaveCount(3);
	await expect(criteria.locator('[data-criterion="met"]')).toHaveCount(1);
	await expect(criteria.locator('[data-criterion="met"]')).toContainText(
		"Blueprint pages render for every phase state.",
	);
	await expect(criteria.locator('[data-criterion="not recorded"]')).toHaveCount(
		2,
	);
	await expect(
		criteria.locator('[data-criterion="not recorded"]').first(),
	).toContainText("Artifacts stay isolated from the dashboard.");
});

test("@r6 phases list newest first with Outcome text or the no-Outcome note", async ({
	page,
	request,
}) => {
	await waitForPullRequests(request);
	await openMilestone(page);
	const rows = page.locator(`${MILESTONE} [data-phase-row]`);
	await expect(rows).toHaveCount(2);
	await expect(rows.first()).toHaveAttribute("data-phase-row", "bp-done");
	await expect(rows.last()).toHaveAttribute("data-phase-row", "bp-old");
	await expect(page.locator('[data-phase-landed="bp-done"]')).toContainText(
		"Blueprint pages landed.",
	);
	await expect(page.locator('[data-phase-no-outcome="bp-old"]')).toHaveText(
		"No Outcome. This phase closed before Outcomes existed.",
	);
	await expect(page.locator('[data-phase-no-outcome="bp-done"]')).toHaveCount(
		0,
	);
});

test("@r6 a phase row links to its phase page", async ({ page, request }) => {
	await waitForPullRequests(request);
	await openMilestone(page);
	await page.locator('[data-phase-row="bp-done"]').click();
	await expect(page).toHaveURL(new RegExp(`#/phase/${EFFORT}/bp-done$`));
	await expect(page.locator("[data-phase-outcome]")).toBeVisible();
});
