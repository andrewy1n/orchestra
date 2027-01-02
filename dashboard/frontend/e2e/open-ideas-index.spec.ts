import {
	type APIRequestContext,
	expect,
	type Locator,
	type Page,
	test,
} from "@playwright/test";
import type { IdeasResponse } from "../src/api-types.js";
import { waitForPage } from "./loaded.ts";

const READY = "record-which-host-and-session-wrote-each-record";
const UNASSIGNED = "show-task-details-when-you-hover-the-task-graph";
const RESEARCH = "did-the-fail-loud-milestone-reduce-review-findings";
const ROUGH = "idea-priority-and-trigger";
const PROMOTED = "show-where-task-time-goes-outside-the-agent-job";
const MILESTONE_IDEA = "plan-the-whole-milestone-in-one-place";
const PHASE_IDEA = "write-the-outcomes-before-the-phase-ends";
const ANSWERED = "do-check-runs-need-a-write-budget";
const DISMISSED = "drop-the-old-walkthrough-recorder";

const row = (page: Page, subject: string): Locator =>
	page.locator(`[data-item-row="${subject}"]`);

async function grantClipboard(page: Page): Promise<void> {
	await page
		.context()
		.grantPermissions(["clipboard-read", "clipboard-write"], {
			origin: new URL(page.url() || "http://127.0.0.1").origin,
		})
		.catch(() => {});
}

async function readClipboard(page: Page): Promise<string> {
	return await page.evaluate(() => navigator.clipboard.readText());
}

async function refuseClipboard(page: Page): Promise<void> {
	await page.addInitScript(() => {
		Object.defineProperty(navigator, "clipboard", {
			value: { writeText: () => Promise.reject(new Error("refused")) },
		});
	});
}

async function ideasIndex(request: APIRequestContext): Promise<IdeasResponse> {
	const response = await request.get("/api/ideas");
	await expect(response).toBeOK();
	return (await response.json()) as IdeasResponse;
}

for (const theme of ["light", "dark"] as const) {
	for (const width of [390, 1280]) {
		test(`the Ideas screen groups ideas by stage in ${theme} at ${width}px`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => localStorage.setItem("theme", value),
				theme,
			);
			await page.goto("/#/ideas");
			await expect(
				page.getByRole("heading", { name: "Ideas", exact: true }),
			).toBeVisible();
			await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
			const groups = page.locator("[data-ideas-index] [data-group]");
			await expect(groups).toHaveCount(3);
			await expect(
				page.getByRole("heading", { name: /Ready to promote/ }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: /Needs research/ }),
			).toBeVisible();
			await expect(page.getByRole("heading", { name: /^Rough/ })).toBeVisible();
			await expect(
				page.getByRole("navigation", { name: "Ideas by product area" }),
			).toHaveCount(0);
			await expect(page.getByRole("combobox", { name: /kind/i })).toHaveCount(
				0,
			);
			await expect(page.locator("[data-item-row] button")).toHaveCount(0);

			await page.getByRole("tab", { name: /Closed/ }).click();
			await expect(
				page.getByRole("heading", { name: /^Promoted/ }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: /^Answered/ }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: /^Dismissed/ }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: /Ready to promote/ }),
			).toHaveCount(0);
			await expect(row(page, ANSWERED)).toContainText("Few check-runs repeat");
			await expect(row(page, DISMISSED)).toContainText("Obsolete");
			await expect(row(page, PROMOTED)).toContainText("Became");
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
		});

		test(`the columns of every row line up across groups at ${width}px in ${theme}`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => localStorage.setItem("theme", value),
				theme,
			);
			await page.goto("/#/ideas");
			await expect(row(page, READY)).toBeVisible();
			const columns = async (subject: string) =>
				await row(page, subject).evaluate((element) => {
					const box = (selector: string) => {
						const found = element
							.querySelector(selector)
							?.getBoundingClientRect();
						return found
							? [Math.round(found.left), Math.round(found.right)]
							: [];
					};
					return {
						area: box(".area"),
						age: box(".age"),
						row: box(".what").slice(0, 1),
					};
				});
			const ready = await columns(READY);
			const rough = await columns(ROUGH);
			const research = await columns(RESEARCH);
			expect(ready.row).toEqual(rough.row);
			expect(ready.row).toEqual(research.row);
			expect(ready.age[1]).toBe(rough.age[1]);
			expect(ready.age[1]).toBe(research.age[1]);
			if (width > 640) {
				expect(ready.area[0]).toBe(rough.area[0]);
				expect(ready.area[0]).toBe(research.area[0]);
				expect(ready.age[0]).toBe(rough.age[0]);
			}
		});
	}
}

test("a rough idea names the section that is missing, and an empty group is not shown", async ({
	page,
}) => {
	await page.goto("/#/ideas");
	await expect(row(page, ROUGH)).toContainText("Needs a success statement");
	await page.route("**/api/ideas", async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as IdeasResponse;
		await route.fulfill({
			json: { ...body, groups: body.groups.filter((g) => g.stage === "rough") },
		});
	});
	await page.reload();
	await expect(page.locator("[data-ideas-index] [data-group]")).toHaveCount(1);
	await expect(
		page.getByRole("heading", { name: /Ready to promote/ }),
	).toHaveCount(0);
	await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("search, the area menu and the tabs work together", async ({ page }) => {
	await page.goto("/#/ideas");
	await expect(row(page, UNASSIGNED)).toBeVisible();
	const area = page.getByRole("button", { name: /^Area:/ });
	await area.click();
	await page.getByRole("menuitemradio", { name: "Unassigned" }).click();
	await expect(row(page, UNASSIGNED)).toBeVisible();
	await expect(row(page, READY)).toHaveCount(0);
	await expect(area).toContainText("Unassigned");
	await area.click();
	await page.getByRole("menuitemradio", { name: "All areas" }).click();
	await expect(row(page, READY)).toBeVisible();
	await page.getByRole("searchbox", { name: "Search ideas" }).fill("fail-loud");
	await expect(page.locator("[data-item-row]")).toHaveCount(1);
	await expect(row(page, RESEARCH)).toBeVisible();
	await page.getByRole("searchbox", { name: "Search ideas" }).fill("hover");
	await area.click();
	await page.getByRole("menuitemradio", { name: "E2E area" }).click();
	await expect(page.locator("[data-item-row]")).toHaveCount(0);
	await expect(page.getByText("No ideas match these filters.")).toBeVisible();
	await page.getByRole("searchbox", { name: "Search ideas" }).fill("");
	await expect(row(page, READY)).toBeVisible();
	await page.getByRole("tab", { name: /Closed/ }).click();
	await expect(row(page, DISMISSED)).toBeVisible();
	await expect(row(page, READY)).toHaveCount(0);
});

test("the area menu opens, moves, chooses and closes from the keyboard", async ({
	page,
}) => {
	await page.goto("/#/ideas");
	await waitForPage(page, "ideas");
	const area = page.getByRole("button", { name: /^Area:/ });
	await area.focus();
	await page.keyboard.press("Enter");
	const menu = page.getByRole("menu");
	await expect(menu).toBeVisible();
	await page.keyboard.press("Escape");
	await expect(menu).toHaveCount(0);
	await expect(area).toBeFocused();
	await page.keyboard.press("Enter");
	await expect(menu).toBeVisible();
	await page.keyboard.press("ArrowDown");
	await page.keyboard.press("ArrowDown");
	await page.keyboard.press("Enter");
	await expect(menu).toHaveCount(0);
	await expect(area).not.toContainText("All areas");
	await expect(area).toBeFocused();
});

test("a row opens its page when you click anywhere on it", async ({ page }) => {
	await page.goto("/#/ideas");
	await row(page, READY).locator(".age").click({ force: true });
	await expect(page).toHaveURL(new RegExp(`#/ideas/${READY}$`));
	await expect(
		page.getByRole("heading", {
			name: "Record which host and session wrote each record",
			level: 1,
		}),
	).toBeVisible();
});

test("a failed request shows an error message", async ({ page }) => {
	await page.route("**/api/ideas", (route) =>
		route.fulfill({ status: 503, json: { error: "Unavailable" } }),
	);
	await page.goto("/#/ideas");
	await expect(page.getByRole("alert")).toContainText("Ideas unavailable.");
	await page.unroute("**/api/ideas");
	await page.route("**/api/ideas/*", (route) =>
		route.fulfill({ status: 500, json: { error: "Broken" } }),
	);
	await page.goto(`/#/ideas/${READY}`);
	await expect(page.getByRole("alert")).toContainText("Idea unavailable.");
});

test("an unknown idea is not found", async ({ page }) => {
	await page.goto("/#/ideas/no-such-idea");
	await expect(page.getByRole("alert")).toContainText("Idea unavailable.");
});

test("an old backlog link opens the idea page", async ({ page, request }) => {
	const index = await ideasIndex(request);
	const first = index.groups
		.flatMap((g) => g.ideas)
		.find((i) => i.subject === READY);
	expect(first).toBeDefined();
	await page.goto(`/#/backlog/e2e-alpha/${first?.id}`);
	await expect(page).toHaveURL(new RegExp(`#/ideas/${first?.id}$`));
	await expect(page.locator("[data-idea-page] h1")).toHaveText(
		"Record which host and session wrote each record",
	);
});

for (const theme of ["light", "dark"] as const) {
	for (const width of [390, 1280]) {
		test(`an idea page shows its sections, research and side column in ${theme} at ${width}px`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => localStorage.setItem("theme", value),
				theme,
			);
			await page.goto(`/#/ideas/${READY}`);
			const title = page.getByRole("heading", { level: 1 });
			await expect(title).toBeVisible();
			await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
			await expect(
				page.getByRole("heading", { name: "Problem", exact: true }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: "Success", exact: true }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: "Question", exact: true }),
			).toBeVisible();
			await expect(
				page.getByRole("heading", { name: "Answer", exact: true }),
			).toHaveCount(0);
			const research = page.locator('[data-idea-section="research"]');
			await expect(research).toContainText("Session attribution across hosts");
			await expect(research).toContainText("Revision 1 is pinned");
			await expect(research).toContainText("Revision 2 is newer");
			await expect(
				research.getByRole("link", { name: "Compare" }),
			).toHaveAttribute("href", /#\/artifacts\/session-attribution\/compare\//);
			const side = page.locator("[data-item-side]");
			await expect(side.locator('[data-fact="stage"]')).toContainText(
				"Ready to promote",
			);
			await expect(side.locator('[data-fact="area"]')).toContainText(
				"E2E area",
			);
			await expect(side.locator('[data-fact="age"]')).toContainText(
				/ago|just now/,
			);
			const headBox = await title.boundingBox();
			const sideBox = await side.boundingBox();
			const bodyBox = await page.locator(".item-page .body").boundingBox();
			expect(headBox && sideBox && bodyBox).toBeTruthy();
			if (width === 390) {
				expect(sideBox!.y).toBeGreaterThanOrEqual(headBox!.y + headBox!.height);
				expect(bodyBox!.y).toBeGreaterThanOrEqual(sideBox!.y + sideBox!.height);
			} else {
				expect(sideBox!.x).toBeGreaterThanOrEqual(bodyBox!.x + bodyBox!.width);
				expect(Math.abs(sideBox!.y - headBox!.y)).toBeLessThan(40);
			}
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
		});
	}
}

test("an idea with no area shows Unassigned", async ({ page }) => {
	await page.goto(`/#/ideas/${UNASSIGNED}`);
	await expect(
		page.locator('[data-item-side] [data-fact="area"]'),
	).toContainText("Unassigned");
	await page.goto("/#/ideas");
	await expect(row(page, UNASSIGNED).locator(".area")).toHaveText("Unassigned");
});

test("a ready idea promotes through a copied prompt for each choice", async ({
	page,
	request,
}) => {
	await page.goto(`/#/ideas/${READY}`);
	await grantClipboard(page);
	const before = await ideasIndex(request);
	await expect(
		page.locator("[data-item-action]").getByRole("button"),
	).toHaveText(/Promote/);
	await page.getByRole("button", { name: "Promote" }).click();
	await page.getByRole("menuitem", { name: /One phase/ }).click();
	await expect(page.locator("[data-promote-status]")).toContainText(
		"The prompt is copied",
	);
	expect(await readClipboard(page)).toBe(
		`Run align on idea ${READY} and promote it to one phase`,
	);
	await page.getByRole("button", { name: "Promote" }).click();
	await page.getByRole("menuitem", { name: /A milestone/ }).click();
	expect(await readClipboard(page)).toBe(
		`Run align on idea ${READY} and promote it to a milestone`,
	);
	expect(await ideasIndex(request)).toEqual(before);
});

test("a browser that refuses the clipboard shows the prompt as text", async ({
	page,
}) => {
	await refuseClipboard(page);
	await page.goto(`/#/ideas/${READY}`);
	await page.getByRole("button", { name: "Promote" }).click();
	await page.getByRole("menuitem", { name: /One phase/ }).click();
	await expect(page.locator("[data-prompt-text]")).toHaveText(
		`Run align on idea ${READY} and promote it to one phase`,
	);
	await page.goto(`/#/ideas/${RESEARCH}`);
	await page.getByRole("button", { name: "Copy prompt" }).click();
	await expect(page.locator(".needs-prompt")).toContainText(
		`Research the question of idea ${RESEARCH}`,
	);
});

test("an idea in research copies a prompt to research its question", async ({
	page,
}) => {
	await page.goto(`/#/ideas/${RESEARCH}`);
	await grantClipboard(page);
	await expect(page.locator('[data-fact="stage"]')).toContainText(
		"Needs research",
	);
	await expect(page.locator('[data-idea-section="research"]')).toContainText(
		"Not started",
	);
	await page.getByRole("button", { name: "Copy prompt" }).click();
	await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
	expect(await readClipboard(page)).toContain(
		`Research the question of idea ${RESEARCH}`,
	);
});

test("a rough idea shows Finish idea and names its missing section", async ({
	page,
}) => {
	await page.goto(`/#/ideas/${ROUGH}`);
	const finish = page.getByRole("button", { name: "Finish idea" });
	await expect(page.locator("[data-item-action]")).toContainText(
		"Needs a success statement",
	);
	await expect(page.locator('[data-idea-section="success"]')).toContainText(
		"Not written yet",
	);
	await expect(page.locator('[data-idea-section="problem"]')).not.toContainText(
		"Not written yet",
	);
	await finish.click();
	await expect(page).toHaveURL(new RegExp(`#/ideas/${ROUGH}$`));
	await expect(page.getByRole("button", { name: "Save" })).toBeVisible();
	await page.getByRole("button", { name: "Cancel" }).click();
});

test("a closed idea shows no main action and keeps its record", async ({
	page,
}) => {
	for (const subject of [PROMOTED, ANSWERED, DISMISSED]) {
		await page.goto(`/#/ideas/${subject}`);
		await expect(page.locator("[data-idea-page] h1")).toBeVisible();
		await expect(page.locator("[data-item-action]")).toHaveCount(0);
		await expect(page.getByRole("button", { name: "Dismiss" })).toHaveCount(0);
	}
	await page.goto(`/#/ideas/${ANSWERED}`);
	await expect(page.locator('[data-idea-section="answer"]')).toContainText(
		"Few check-runs repeat",
	);
	await page.goto(`/#/ideas/${PROMOTED}`);
	const work = page.locator('[data-idea-section="work"]');
	await expect(work).toContainText("E2E done phase");
	await expect(work.getByRole("link")).toHaveAttribute(
		"href",
		"#/phase/e2e-alpha/e2e-done",
	);
});

test("the Dismiss control sends the reason and shows a refusal", async ({
	page,
}) => {
	await page.goto(`/#/ideas/${UNASSIGNED}`);
	const sent: unknown[] = [];
	await page.route(`**/api/ideas/${UNASSIGNED}/dismiss`, async (route) => {
		sent.push(route.request().postDataJSON());
		await route.fulfill(
			sent.length === 1
				? { status: 400, json: { error: "dismiss needs a reason" } }
				: { json: { ok: true } },
		);
	});
	await page.getByRole("button", { name: "Dismiss" }).click();
	const dialog = page.getByRole("dialog");
	await dialog.getByLabel("Reason").selectOption("duplicate");
	await dialog.getByRole("button", { name: "Dismiss" }).click();
	await expect(dialog.getByRole("alert")).toContainText("Name the idea");
	await dialog.getByLabel("Replaced by").fill(READY);
	await dialog.getByRole("button", { name: "Dismiss" }).click();
	await expect(dialog.getByRole("alert")).toContainText(
		"dismiss needs a reason",
	);
	await dialog.getByRole("button", { name: "Dismiss" }).click();
	await expect(dialog).toHaveCount(0);
	expect(sent).toEqual([
		{ reason: "duplicate", replaced_by: READY },
		{ reason: "duplicate", replaced_by: READY },
	]);
});

test("the milestone page and each of its phases show the origin idea", async ({
	page,
}) => {
	await page.goto("/#/milestone/e2e-bp/bp-m1");
	const origins = page.locator("[data-milestone-page] [data-phase-origins]");
	await expect(origins).toContainText("From idea");
	await expect(
		origins.getByRole("link", {
			name: "Plan the whole milestone in one place",
		}),
	).toHaveAttribute("href", `#/ideas/${MILESTONE_IDEA}`);
	await page.goto("/#/phase/e2e-bp/bp-done");
	await expect(
		page
			.locator("[data-phase-origins]")
			.getByRole("link", { name: "Plan the whole milestone in one place" }),
	).toHaveAttribute("href", `#/ideas/${MILESTONE_IDEA}`);
});

test("a phase with its own origin idea shows that idea and the milestone idea", async ({
	page,
}) => {
	await page.goto("/#/phase/e2e-bp/bp-old");
	const origins = page.locator("[data-phase-origins]");
	await expect(origins).toContainText("From idea");
	await origins.getByText(/\+1 more/).click();
	await expect(origins.getByRole("link")).toHaveText([
		"Plan the whole milestone in one place",
		"Write the outcomes before the phase ends",
	]);
	await origins
		.getByRole("link", { name: "Write the outcomes before the phase ends" })
		.click();
	await expect(page).toHaveURL(new RegExp(`#/ideas/${PHASE_IDEA}$`));
	await expect(page.locator('[data-idea-section="work"]')).toContainText(
		"Phase before Outcomes",
	);
});

test("a link from the area page and from an artifact opens the idea page", async ({
	page,
}) => {
	await page.goto("/#/area/e2e-area");
	await expect(
		page.getByRole("link", {
			name: "Record which host and session wrote each record",
		}),
	).toHaveAttribute("href", `#/ideas/${READY}`);
	await page.goto("/#/artifacts/plan.v1");
	await page.getByRole("button", { name: "Details" }).click();
	await expect(
		page.getByRole("link", { name: "artifact-review", exact: true }),
	).toHaveAttribute("href", "#/ideas/artifact-review");
});
