import { expect, type Locator, type Page, test } from "@playwright/test";
import type { SnapshotResponse } from "../src/api-types.js";

test("@r6 uses the Ivory and Brass surface and accent in both appearances", async ({
	page,
}) => {
	await page.goto("/#/areas");
	const root = page.locator("html");
	await expect(root).toHaveCSS("--background", "#f5f1e8");
	await expect(root).toHaveCSS("--brand", "#815415");
	await page.getByRole("switch").click();
	await expect(root).toHaveCSS("--background", "#1b1916");
	await expect(root).toHaveCSS("--brand", "#efd18a");
});

test("@r7 replaces legacy architecture bookmarks and omits the tab", async ({
	page,
}) => {
	await page.goto("/#/");
	for (const path of [
		"",
		"/area/e2e-area",
		"/component/core",
		"/interface/api",
	]) {
		await page.evaluate((hash) => {
			window.location.hash = hash;
		}, `/architecture${path}`);
		await expect(page).toHaveURL(/#\/areas$/);
		await expect(
			page.getByRole("heading", { name: "Areas", exact: true }),
		).toBeVisible();
		await expect(
			page.getByRole("link", { name: "Architecture", exact: true }),
		).toHaveCount(0);
	}
	await page.goBack();
	await expect(page).toHaveURL(/#\/areas$/);
});

test("@r9 keeps the staff mark and Orchestra wordmark visible in both appearances", async ({
	page,
}) => {
	await page.goto("/#/areas");
	await expect(page.locator(".brand")).toContainText("Orchestra");
	await expect(page.locator(".brand svg")).toBeVisible();
	await page.getByRole("switch").click();
	await expect(page.locator(".brand svg")).toBeVisible();
});

test("@r10 uses labeled icons for all three idea kinds", async ({ page }) => {
	await page.route("**/api/areas", (route) =>
		route.fulfill({
			json: [
				{
					subject: "e2e-area",
					title: "E2E area",
					scope: "",
					ideas: ["deliver", "evaluate", "repair"].map((kind) => ({
						subject: `idea-${kind}`,
						text: `Idea ${kind}`,
						kind,
						status: "open",
						labels: [],
					})),
				},
			],
		}),
	);
	await page.goto("/#/area/e2e-area");
	for (const [label, icon] of [
		["Deliver", "package"],
		["Evaluate", "flask-conical"],
		["Repair", "wrench"],
	]) {
		const badge = page.locator("[data-idea-kind]").filter({ hasText: label });
		await expect(badge).toBeVisible();
		await expect(badge.locator(`svg.lucide-${icon}`)).toBeVisible();
	}
});

test.describe("connected Areas explorer", () => {
	test.beforeEach(async ({ page }) => {
		const idea = {
			area: "e2e-area",
			phase: "",
			kind: "deliver",
			labels: [],
			state: "",
			dismissed_reason: "",
			replaced_by: "",
			effort: "e2e-alpha",
		};
		await page.route("**/api/areas", (route) =>
			route.fulfill({
				json: [
					{
						subject: "e2e-area",
						title: "E2E area",
						scope: "Areas load independently.",
						open_count: 1,
						ideas: [
							{
								...idea,
								subject: "first-idea",
								text: "Original delivery idea",
								status: "promoted",
							},
							{
								...idea,
								subject: "unstarted-idea",
								text: "Unstarted idea",
								status: "open",
							},
						],
					},
					{
						subject: "second-area",
						title: "Second area",
						scope: "",
						open_count: 0,
						ideas: [],
					},
					{
						subject: "empty",
						title: "Empty area",
						scope: "",
						open_count: 0,
						ideas: [],
					},
				],
			}),
		);
		await page.route("**/api/snapshot", async (route) => {
			const upstream = await route.fetch();
			const snapshot: SnapshotResponse = await upstream.json();
			const alpha = snapshot.efforts.find(
				(effort) => effort.effort === "e2e-alpha",
			);
			if (!alpha) throw new Error("E2E snapshot is missing e2e-alpha");
			const origins = [
				{
					subject: "first-idea",
					text: "Original delivery idea",
					state: "promoted",
				},
			];
			const looseOrigins = [
				{
					subject: "unassigned-origin",
					text: "Started without an area",
					state: "promoted",
				},
			];
			snapshot.efforts.splice(
				0,
				snapshot.efforts.length,
				{ ...alpha, origin_ideas: origins },
				{ ...alpha, effort: "other-effort", phases: [] },
				{ ...alpha, effort: "second-effort", area: "second-area" },
				{
					...alpha,
					effort: "unassigned-effort",
					area: "",
					origin_ideas: looseOrigins,
					phases: [],
				},
			);
			await route.fulfill({ response: upstream, json: snapshot });
		});
		await page.goto("/#/areas");
	});

	test("@r1 choosing populated and empty areas reveals matching effort states", async ({
		page,
	}) => {
		await page.getByRole("link", { name: "Empty area", exact: true }).click();
		await expect(page.getByText("No efforts in this area.")).toBeVisible();
		await page.getByRole("link", { name: "E2E area", exact: true }).click();
		await expect(
			page.getByRole("button", { name: "e2e-alpha", exact: false }),
		).toBeVisible();
	});

	test("@r2 switching efforts clears the previous effort's phases", async ({
		page,
	}) => {
		await page.getByRole("button", { name: "e2e-alpha", exact: false }).click();
		await expect(
			page.getByRole("button", { name: "E2E chain phase", exact: false }),
		).toBeVisible();
		await page
			.getByRole("button", { name: "other-effort", exact: false })
			.click();
		await expect(page.getByText("No phases in this effort.")).toBeVisible();
		await expect(
			page.getByRole("button", { name: "E2E chain phase", exact: false }),
		).toHaveCount(0);
	});

	test("@r3 switching phases updates the preview", async ({ page }) => {
		await page.getByRole("button", { name: "e2e-alpha", exact: false }).click();
		const preview = page.getByRole("region", { name: "Phase summary" });
		for (const title of ["E2E chain phase", "E2E wide phase"]) {
			await page.getByRole("button", { name: title, exact: false }).click();
			await expect(preview.getByRole("heading", { name: title })).toBeVisible();
		}
	});

	test("@r4 shows only the promoted idea on its owning effort row", async ({
		page,
	}) => {
		const row = page.locator('[data-explorer-effort="e2e-alpha"]');
		await expect(row).toContainText("Original delivery idea");
		await expect(row).not.toContainText("Unstarted idea");
	});

	test("@r5 exposes efforts that have no area", async ({ page }) => {
		await page.getByRole("button", { name: "Unassigned", exact: true }).click();
		await expect(
			page.getByRole("button", { name: "unassigned-effort", exact: false }),
		).toBeVisible();
	});

	test("@review-r2 browser history resets effort and phase previews after switching areas", async ({
		page,
	}) => {
		await page.getByRole("link", { name: "Second area", exact: true }).click();
		await page.getByRole("button", { name: /second-effort/ }).click();
		await page.getByRole("button", { name: "E2E phase", exact: true }).click();
		const preview = page.getByRole("region", { name: "Phase summary" });
		await expect(preview).toBeVisible();
		await page.goBack();
		await expect(page).toHaveURL(/#\/areas$/);
		await expect(page.locator('[data-area-preview="e2e-area"]')).toBeVisible();
		await expect(preview).toHaveCount(0);
		await page.goForward();
		await expect(page).toHaveURL(/#\/area\/second-area$/);
		await expect(
			page.getByRole("button", { name: /second-effort/ }),
		).toHaveAttribute("aria-pressed", "false");
		await expect(preview).toHaveCount(0);
	});

	test("@review-r4 shows the owning promoted origin even with no area", async ({
		page,
	}) => {
		await page.getByRole("button", { name: "Unassigned", exact: true }).click();
		await expect(
			page.locator('[data-explorer-effort="unassigned-effort"]'),
		).toContainText("Started without an area");
		await expect(
			page.locator('[data-explorer-effort="unassigned-effort"]'),
		).not.toContainText("Original delivery idea");
	});

	test("@r12 opens the exact phase shown in the summary", async ({ page }) => {
		await page.getByRole("button", { name: "e2e-alpha", exact: false }).click();
		await page.getByRole("button", { name: "E2E phase", exact: false }).click();
		await page.getByRole("link", { name: "Open phase", exact: false }).click();
		await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
		await expect(
			page.getByRole("heading", { name: "E2E phase", exact: true }),
		).toBeVisible();
	});
});

test("@r8 direct area, effort, and phase bookmarks open their original destinations", async ({
	page,
}) => {
	const destinations = [
		["/#/area/e2e-area", "E2E area"],
		["/#/effort/e2e-alpha", "e2e-alpha"],
		["/#/phase/e2e-alpha/e2e-phase", "E2E phase"],
	];
	for (const [route, title] of destinations) {
		await page.goto(route);
		await expect(page.locator("main h1")).toHaveText(title);
	}
});

async function tabTo(page: Page, locator: Locator): Promise<void> {
	await expect(locator).toBeVisible();
	for (let i = 0; i < 30; i++) {
		if (await locator.evaluate((element) => element === document.activeElement))
			return;
		await page.keyboard.press("Tab");
	}
	await expect(locator).toBeFocused();
}

for (const width of [390, 1280]) {
	for (const theme of ["light", "dark"]) {
		test(`@r11 keyboard traversal at ${width}px in ${theme}`, async ({
			page,
		}, info) => {
			await page.setViewportSize({ width, height: 850 });
			await page.addInitScript(
				(appearance) => window.localStorage.setItem("theme", appearance),
				theme,
			);
			await page.goto("/#/areas");
			const area = page.getByRole("link", { name: "E2E area", exact: true });
			await tabTo(page, area);
			await expect(area).toBeFocused();
			await page.keyboard.press("Enter");
			await expect(page).toHaveURL(/#\/area\/e2e-area$/);
			const effort = page.getByRole("button", { name: /e2e-alpha/ });
			await tabTo(page, effort);
			await page.keyboard.press("Space");
			const phase = page.getByRole("button", {
				name: "E2E phase",
				exact: true,
			});
			await tabTo(page, phase);
			await page.keyboard.press("Enter");
			await expect(
				page.getByRole("region", { name: "Phase summary" }),
			).toBeVisible();
			await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
			await page.screenshot({ path: info.outputPath("areas.png") });
			const detail = page.getByRole("link", { name: "Open phase" });
			await tabTo(page, detail);
			await page.keyboard.press("Enter");
			await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
		});
	}
}
