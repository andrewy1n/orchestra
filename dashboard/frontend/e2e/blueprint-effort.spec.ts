import { expect, test } from "@playwright/test";
import { EFFORT, waitForPullRequests } from "./blueprint-support.js";

const EFFORT_URL = `/#/effort/${EFFORT}`;

async function openMilestone(page: import("@playwright/test").Page) {
	await page.goto(EFFORT_URL);
	await page.locator('[data-act="show-finished-milestones"]').click();
	await page.locator('[data-milestone-link="bp-m1"]').click();
	await expect(page).toHaveURL(new RegExp(`#/milestone/${EFFORT}/bp-m1$`));
	await expect(page.locator('[data-milestone-page="bp-m1"]')).toBeVisible();
}

test("@r6 a milestone shows its Exit criteria marks and the met count", async ({
	page,
	request,
}) => {
	await waitForPullRequests(request);
	await openMilestone(page);
	const criteria = page.locator("[data-exit-criteria]");
	await expect(criteria.locator("[data-exit-criteria-summary]")).toHaveText(
		"1 of 3 recorded as met",
	);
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
	const rows = page.locator("[data-milestone-page] [data-phase-row]");
	await expect(rows).toHaveCount(2);
	await expect(rows.first()).toHaveAttribute("data-phase-row", "bp-done");
	await expect(rows.last()).toHaveAttribute("data-phase-row", "bp-old");
	await expect(page.locator("[data-phase-landed]")).toHaveCount(0);
	await page.locator('[data-outcome-toggle="bp-done"]').click();
	await page.locator('[data-outcome-toggle="bp-old"]').click();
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

test("a settled decision stays closed until it is opened", async ({
	page,
	request,
}) => {
	await waitForPullRequests(request);
	await openMilestone(page);
	const text = page.getByText("Tabs split the detail.");
	await expect(text).toBeHidden();
	await page.getByText("One page per phase", { exact: true }).click();
	await expect(text).toBeVisible();
});
