import { expect, type Page, test } from "@playwright/test";
import type { IdeasResponse } from "../src/api-types.js";

const index: IdeasResponse = {
	areas: [
		{ subject: "dashboard", title: "Dashboard" },
		{ subject: "billing", title: "Billing" },
	],
	ideas: [
		{
			subject: "deliver",
			id: "rec-deliver",
			text: "Ship dashboard controls",
			kind: "deliver",
			labels: [],
			area: "dashboard",
			effort: "e2e-alpha",
			backlog_available: true,
		},
		{
			subject: "measure",
			id: "rec-measure",
			text: "Measure cold start",
			kind: "evaluate",
			labels: ["performance"],
			area: "dashboard",
			effort: "",
			backlog_available: false,
		},
		{
			subject: "billing",
			id: "rec-billing",
			text: "Compare billing flows",
			kind: "evaluate",
			labels: [],
			area: "billing",
			effort: "",
			backlog_available: false,
		},
		{
			subject: "repair",
			id: "rec-repair",
			text: "Correct retry behavior",
			kind: "repair",
			labels: [],
			area: "billing",
			effort: "",
			backlog_available: false,
		},
		{
			subject: "unclassified",
			id: "rec-unclassified",
			text: "Review older proposal",
			kind: "",
			labels: [],
			area: "",
			effort: "",
			backlog_available: false,
		},
	],
};

async function stubIdeas(page: Page, data: IdeasResponse = index) {
	await page.route("**/api/ideas", (route) => route.fulfill({ json: data }));
}

test("@r2 groups ideas under labeled kind icons and Unclassified", async ({
	page,
}) => {
	await stubIdeas(page);
	await page.goto("/#/ideas");
	for (const [label, icon] of [
		["Deliver", "package"],
		["Evaluate", "flask-conical"],
		["Repair", "wrench"],
	]) {
		const heading = page.getByRole("heading", { name: label, exact: true });
		await expect(heading).toBeVisible();
		await expect(heading.locator(`svg.lucide-${icon}`)).toBeVisible();
	}
	await expect(
		page.getByRole("region", { name: "Unclassified" }),
	).toContainText("Review older proposal");
});

test("@r3 lists summaries and their areas together", async ({ page }) => {
	await stubIdeas(page);
	await page.goto("/#/ideas");
	const idea = page.locator('[data-open-idea="measure"]');
	await expect(idea).toContainText("Measure cold start");
	await expect(idea.getByRole("link", { name: "Dashboard" })).toHaveAttribute(
		"href",
		"#/area/dashboard",
	);
	await expect(page.getByText("Compare billing flows")).toBeVisible();
});

test("@r4 combines the area and kind filters and restores them on reload", async ({
	page,
}) => {
	await stubIdeas(page);
	await page.goto("/#/ideas");
	const areas = page.getByRole("navigation", { name: "Ideas by product area" });
	const kind = page.getByRole("combobox", { name: "Filter by kind" });
	await areas.getByRole("link", { name: /^Dashboard / }).click();
	await kind.selectOption({ label: "Evaluate" });
	await expect(page).toHaveURL(/#\/ideas\?area=dashboard&kind=evaluate$/);
	await expect(page.locator("[data-open-idea]")).toHaveCount(1);
	await expect(page.getByText("Measure cold start")).toBeVisible();
	await page.reload();
	await expect(page.getByText("Measure cold start")).toBeVisible();
	await expect(page.locator("[data-open-idea]")).toHaveCount(1);
	await areas.getByRole("link", { name: /^All areas / }).click();
	await expect(page.locator("[data-open-idea]")).toHaveCount(2);
});

test("@r8 open ideas appear in Ideas and are absent from Work", async ({
	page,
}) => {
	await stubIdeas(page);
	const idea = index.ideas[0];
	await page.goto("/#/");
	await expect(page.locator("[data-hub]")).toBeVisible();
	await expect(page.getByText(idea.text)).toHaveCount(0);
	await page.getByRole("link", { name: "Ideas", exact: true }).click();
	await expect(page.getByRole("link", { name: idea.text })).toHaveAttribute(
		"href",
		"#/backlog/e2e-alpha/rec-deliver",
	);
});

test("@r9 distinguishes no matching ideas, no open ideas, and read failures", async ({
	page,
}) => {
	await stubIdeas(page);
	await page.goto("/#/ideas?area=billing&kind=deliver");
	await expect(page.getByText("No ideas match these filters.")).toBeVisible();
	await page.unroute("**/api/ideas");
	await stubIdeas(page, { ...index, ideas: [] });
	await page.reload();
	await expect(page.getByText("No open ideas.")).toBeVisible();
	await page.unroute("**/api/ideas");
	await page.route("**/api/ideas", (route) =>
		route.fulfill({ status: 503, json: { error: "Unavailable" } }),
	);
	await page.reload();
	await expect(page.getByRole("alert")).toContainText("Ideas unavailable.");
	await expect(page.getByText("No open ideas.")).toHaveCount(0);
});

for (const width of [390, 1280]) {
	for (const theme of ["light", "dark"]) {
		test(`@r6 area to Ideas at ${width}px in ${theme}`, async ({ page }) => {
			await page.setViewportSize({ width, height: 850 });
			await page.addInitScript(
				(value) => window.localStorage.setItem("theme", value),
				theme,
			);
			await stubIdeas(page, {
				...index,
				areas: [...index.areas, { subject: "e2e-area", title: "E2E area" }],
				ideas: [
					...index.ideas,
					{
						...index.ideas[0],
						subject: "scoped",
						text: "Scoped idea",
						area: "e2e-area",
					},
				],
			});
			await page.goto("/#/area/e2e-area");
			const browse = page.getByRole("link", { name: "Browse all" });
			await browse.focus();
			await page.keyboard.press("Enter");
			await expect(page).toHaveURL(/#\/ideas\?area=e2e-area$/);
			if (width === 390) {
				await expect(
					page.getByRole("combobox", { name: "Filter by area" }),
				).toHaveValue("area:e2e-area");
			} else {
				const areas = page.getByRole("navigation", {
					name: "Ideas by product area",
				});
				await expect(
					areas.getByRole("link", { name: /^E2E area / }),
				).toHaveAttribute("aria-current", "page");
			}
			await expect(page.locator("[data-open-idea]")).toHaveCount(1);
			await expect(page.getByText("Scoped idea")).toBeVisible();
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
		});
	}
}

test("keeps an open idea from a closed effort readable without a broken action", async ({
	page,
}) => {
	await stubIdeas(page, {
		...index,
		ideas: [
			{
				id: "rec-closed",
				subject: "closed",
				text: "Idea from a closed effort",
				kind: "deliver",
				labels: [],
				area: "billing",
				effort: "closed",
				backlog_available: false,
			},
		],
	});
	await page.goto("/#/ideas");
	await expect(
		page.getByText("Idea from a closed effort", { exact: true }),
	).toBeVisible();
	await expect(
		page.getByRole("link", { name: "Idea from a closed effort" }),
	).toHaveCount(0);
	await expect(
		page.getByRole("link", { name: "Billing", exact: true }),
	).toHaveAttribute("href", "#/area/billing");
});

test("@release-review @r5 the Unassigned selector keeps ideas without an area", async ({
	page,
}) => {
	await page.setViewportSize({ width: 390, height: 850 });
	await stubIdeas(page);
	await page.goto("/#/ideas");
	await expect(page.getByText("Review older proposal")).toBeVisible();
	await page
		.getByRole("combobox", { name: "Filter by area" })
		.selectOption({ label: "Unassigned" });
	await expect(page).toHaveURL(/#\/ideas\?area=$/);
	await expect(page.locator("[data-open-idea]")).toHaveCount(1);
	await expect(page.getByText("Review older proposal")).toBeVisible();
});

test("Ideas expands one type at a time and searches the entire group", async ({
	page,
}) => {
	await stubIdeas(page, {
		...index,
		ideas: [
			...index.ideas,
			...Array.from({ length: 3 }, (_, count) => ({
				...index.ideas[0],
				id: `rec-history-${count}`,
				subject: `history-${count}`,
				text: `Phase history ${count}`,
			})),
		],
	});
	await page.goto("/#/ideas");
	const deliver = page.getByRole("region", { name: "Deliver", exact: true });
	await expect(deliver.locator("[data-open-idea]")).toHaveCount(2);
	await deliver
		.getByRole("button", { name: "Show 2 more Deliver ideas" })
		.press("Enter");
	await expect(deliver.locator("[data-open-idea]")).toHaveCount(4);
	await deliver
		.getByRole("button", { name: "Show fewer Deliver ideas" })
		.press("Enter");
	await expect(deliver.locator("[data-open-idea]")).toHaveCount(2);
	await page
		.getByRole("searchbox", { name: "Search ideas" })
		.fill("Phase history 2");
	await expect(deliver.locator("[data-open-idea]")).toHaveCount(1);
	await expect(deliver.getByText("Phase history 2")).toBeVisible();
});

test("Ideas reserves its layout during an initial read", async ({ page }) => {
	let release = () => {};
	const pending = new Promise<void>((resolve) => {
		release = resolve;
	});
	await page.route("**/api/ideas", async (route) => {
		await pending;
		await route.fulfill({ json: index });
	});
	await page.goto("/#/ideas");
	await expect(page.locator('[data-loading-skeleton="ideas"]')).toBeVisible();
	release();
	await expect(page.locator('[data-loading-skeleton="ideas"]')).toHaveCount(0);
	await expect(page.getByRole("heading", { name: "Deliver" })).toBeVisible();
});

test("@release-review @r8 closing an idea returns to the exact filtered index", async ({
	page,
}) => {
	await stubIdeas(page);
	await page.goto("/#/ideas?area=dashboard&kind=deliver");
	const idea = page.getByRole("link", { name: "Ship dashboard controls" });
	await idea.click();
	await expect(page).toHaveURL(/#\/backlog\/e2e-alpha\/rec-deliver$/);
	await page.getByRole("button", { name: "Back" }).click();
	await expect(page).toHaveURL(/#\/ideas\?area=dashboard&kind=deliver$/);
	await expect(idea).toBeVisible();
	await idea.click();
	await page.getByRole("button", { name: "Back" }).press("Escape");
	await expect(page).toHaveURL(/#\/ideas\?area=dashboard&kind=deliver$/);
});

test("preserves an unexpected kind and an unavailable area in the filters", async ({
	page,
}) => {
	await stubIdeas(page, {
		...index,
		ideas: [
			...index.ideas,
			{
				...index.ideas[0],
				id: "rec-imported",
				subject: "imported",
				text: "Imported idea",
				kind: "legacy-kind",
				area: "retired-area",
			},
		],
	});
	await page.goto("/#/ideas?kind=legacy-kind&area=retired-area");
	await expect(
		page.getByRole("heading", { name: "legacy-kind" }),
	).toBeVisible();
	await expect(page.locator("[data-open-idea=imported]")).toContainText(
		"retired-area (inactive or unavailable)",
	);
	await expect(page.getByRole("heading", { name: "Unclassified" })).toHaveCount(
		0,
	);
});
