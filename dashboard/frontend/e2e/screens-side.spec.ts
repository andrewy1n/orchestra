/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";

const EFFORT_URL = "/#/effort/e2e-alpha";

type SnapshotBody = {
	efforts: Array<{
		effort: string;
		needs_you: unknown[];
		backlog: Array<Record<string, string | string[]>>;
	}>;
};

async function patchSnapshot(
	page: Page,
	mutate: (effort: SnapshotBody["efforts"][number]) => void,
) {
	await page.route("**/api/snapshot", async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as SnapshotBody;
		mutate(
			body.efforts.find((row) => row.effort === "e2e-alpha") ?? body.efforts[0],
		);
		await route.fulfill({ response, json: body });
	});
}

const withEmptyNeeds = (effort: SnapshotBody["efforts"][number]) => {
	effort.needs_you = [];
};

const withBacklogItem = (effort: SnapshotBody["efforts"][number]) => {
	effort.backlog = [
		{
			id: "rec-side-idea",
			subject: "side-idea",
			effort: "e2e-alpha",
			text: "Park the side idea",
			status: "open",
			source: "",
			phase: "",
			body: "Park the side idea",
			record_type: "composer:idea",
			kind: "deliver",
			labels: [],
			area: "",
			state: "open",
		},
	];
};

const tokenColour = (page: Page, token: string) =>
	page.evaluate((name) => {
		const probe = document.createElement("span");
		probe.style.backgroundColor = `var(${name})`;
		document.body.append(probe);
		const colour = getComputedStyle(probe).backgroundColor;
		probe.remove();
		return colour;
	}, token);

test("R16 inline Backlog section title renders at 14px when backlog items exist", async ({
	page,
}) => {
	await patchSnapshot(page, (effort) => {
		withEmptyNeeds(effort);
		withBacklogItem(effort);
	});
	await page.goto(EFFORT_URL);
	const title = page.locator("[data-side-backlog] h2");
	await expect(title).toContainText("Backlog");
	await expect(title).toHaveCSS("font-size", "14px");
	await expect(page.locator("[data-side-needs]")).toHaveCount(0);
});

test("R17 inline Backlog record ids render at 12px", async ({ page }) => {
	await patchSnapshot(page, withBacklogItem);
	await page.goto(EFFORT_URL);
	const ids = page.locator("[data-side-backlog] [data-record-id]");
	await expect(ids).toHaveCount(1);
	await expect(ids.first()).toHaveText("side-idea");
	await expect(ids.first()).toHaveCSS("font-size", "12px");
});

test("R18 empty Needs you and Backlog panels are omitted instead of cluttering the page", async ({
	page,
}) => {
	await patchSnapshot(page, withEmptyNeeds);
	await page.goto(EFFORT_URL);
	await expect(page.locator("[data-effort-title]")).toBeVisible();
	await expect(page.locator("aside.side")).toHaveCount(0);
	await expect(page.locator("[data-side-needs]")).toHaveCount(0);
	await expect(page.locator("[data-side-backlog]")).toHaveCount(0);
});

test("R19 the footer is absent while polling succeeds", async ({ page }) => {
	await page.goto(EFFORT_URL);
	await expect(page.locator("main")).toBeVisible();
	await expect(page.locator("footer")).toHaveCount(0);
});

test("R20 the footer shows a red dot beside the error text when polling fails", async ({
	page,
}) => {
	await page.goto(EFFORT_URL);
	await expect(page.locator("main")).toBeVisible();
	await page.route("**/api/token", (route) =>
		route.fulfill({ json: { token: "changed-token" } }),
	);
	await page.route("**/api/snapshot", (route) =>
		route.fulfill({ status: 500, body: "boom" }),
	);
	const footer = page.locator("footer");
	await expect(footer).toContainText("failed: 500", { timeout: 10_000 });
	await expect(footer).not.toContainText("Live");
	const dot = footer.locator("[data-status-dot]");
	await expect(dot).toBeVisible();
	await expect(dot).toHaveCSS(
		"background-color",
		await tokenColour(page, "--fail"),
	);
	const dotBox = await dot.boundingBox();
	const textBox = await footer.locator("[data-status-text]").boundingBox();
	expect(dotBox).not.toBeNull();
	expect(textBox).not.toBeNull();
	if (!dotBox || !textBox) return;
	expect(dotBox.x + dotBox.width).toBeLessThanOrEqual(textBox.x + 1);
});
