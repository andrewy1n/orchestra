import { expect, test } from "@playwright/test";
import { EFFORT, waitForPullRequests } from "./blueprint-support.js";

const LABELS: Record<string, string> = {
	"draft-pr-blockers": "Fix blockers",
	"blueprint-review": "Review plan",
	"milestone-unmet": "Unmet criteria",
	"merged-awaiting-close": "Run close",
};

test("@r7 Needs you shows one row per item with kind, phase, text, link, and Copy prompt", async ({
	page,
	request,
}) => {
	await waitForPullRequests(request);
	await page.goto(`/#/effort/${EFFORT}`);
	const needs = page.locator("[data-side-needs]");
	await expect(needs.locator("[data-needs]")).toHaveCount(4);
	for (const [kind, label] of Object.entries(LABELS)) {
		const row = needs.locator(`[data-needs^="${kind}:"]`);
		await expect(row.locator("[data-need-kind]")).toHaveText(label);
		await expect(row.locator("[data-need-kind]")).toHaveAttribute(
			"data-need-kind",
			kind,
		);
		await expect(row.locator("[data-copy-prompt]")).toHaveText("Copy prompt");
		await expect(row.getByRole("link")).toHaveAttribute("href", /^#\//);
	}
	const draft = needs.locator('[data-needs="draft-pr-blockers:bp-draft"]');
	await expect(draft.locator("[data-need-phase]")).toHaveText("bp-draft");
	await expect(draft).toContainText("Unblock draft PR #12");
	await draft.getByRole("link").click();
	await expect(page).toHaveURL(new RegExp(`#/phase/${EFFORT}/bp-draft$`));
});

test("@r7 Copy prompt copies the prompt and reports Copied", async ({
	context,
	page,
	request,
}) => {
	await context.grantPermissions(["clipboard-read", "clipboard-write"]);
	await waitForPullRequests(request);
	await page.goto("/#/");
	const row = page.locator('[data-needs="merged-awaiting-close:bp-merged"]');
	await expect(row).toBeVisible();
	await expect(row.locator("[data-need-kind]")).toHaveText("Run close");
	const copy = row.locator("[data-copy-prompt]");
	await copy.click();
	await expect(copy).toHaveText("Copied");
	const text = await page.evaluate(() => navigator.clipboard.readText());
	expect(text).toBe("Run `close bp-merged`. PR #14 is merged.");
});
