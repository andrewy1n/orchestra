import { expect, type Locator, type Page, test } from "@playwright/test";
import type { SnapshotResponse } from "../src/api-types.js";

test.afterEach(async ({ page }) => {
	await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("@r6 uses the dashboard surface and accent tokens in both appearances", async ({
	page,
}) => {
	await page.goto("/#/areas");
	const root = page.locator("html");
	await expect(root).toHaveCSS("--background", "#f4f4f5");
	await expect(root).toHaveCSS("--brand", "#383a41");
	await page.getByRole("switch").click();
	await expect(root).toHaveCSS("--background", "#151619");
	await expect(root).toHaveCSS("--brand", "#edeef0");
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
			const seeded = snapshot.efforts.find(
				(effort) => effort.effort === "e2e-alpha",
			);
			if (!seeded) throw new Error("E2E snapshot is missing e2e-alpha");
			const alpha = { ...seeded, needs_you: [] };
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
		await page.locator('[data-area-choice="empty"]').click();
		await expect(page.getByText("No efforts in this area.")).toBeVisible();
		await page.locator("[data-siblings]").click();
		await page.getByRole("menuitem", { name: "E2E area" }).click();
		await expect(page.locator('[data-effort-row="e2e-alpha"]')).toBeVisible();
	});

	test("@r2 an area lists its open phases and counts the done ones", async ({
		page,
	}) => {
		await page.locator('[data-area-choice="e2e-area"]').click();
		const alpha = page.locator('[data-explorer-effort="e2e-alpha"]');
		await expect(
			alpha.getByRole("link", { name: /E2E chain phase/ }),
		).toBeVisible();
		await expect(
			alpha.getByRole("link", { name: /E2E done phase/ }),
		).toHaveCount(0);
		await expect(alpha).toContainText(/\d of \d phases left/);
		await expect(alpha).toContainText("1 phase done");
		await expect(
			page.locator('[data-explorer-effort="other-effort"]'),
		).toContainText("No phases");
	});

	test("@r4 shows only the promoted idea on its owning effort card", async ({
		page,
	}) => {
		await page.locator('[data-area-choice="e2e-area"]').click();
		const row = page.locator('[data-explorer-effort="e2e-alpha"]');
		await expect(row).toContainText("Original delivery idea");
		await expect(row).not.toContainText("Unstarted idea");
	});

	test("@r5 exposes efforts that have no area", async ({ page }) => {
		await page.locator('main a[href="#/areas/unassigned"]').click();
		await expect(
			page.getByRole("link", { name: "unassigned-effort", exact: true }),
		).toBeVisible();
	});

	test("@review-r2 browser history navigates cleanly between overview and areas", async ({
		page,
	}) => {
		await page.locator('[data-area-choice="second-area"]').click();
		await expect(page).toHaveURL(/#\/area\/second-area$/);
		await expect(
			page.locator('[data-area-screen="second-area"]'),
		).toBeVisible();
		await page.goBack();
		await expect(page).toHaveURL(/#\/areas$/);
		await expect(page.locator('[data-area-preview="e2e-area"]')).toBeVisible();
		await page.goForward();
		await expect(page).toHaveURL(/#\/area\/second-area$/);
	});

	test("@review-r4 shows the owning promoted origin even with no area", async ({
		page,
	}) => {
		await page.locator('main a[href="#/areas/unassigned"]').click();
		await expect(
			page.locator('[data-explorer-effort="unassigned-effort"]'),
		).toContainText("Started without an area");
		await expect(
			page.locator('[data-explorer-effort="unassigned-effort"]'),
		).not.toContainText("Original delivery idea");
	});

	test("@r10 uses labeled icons for all three effort kinds and none for ideas", async ({
		page,
	}) => {
		await page.route("**/api/snapshot", async (route) => {
			const upstream = await route.fetch();
			const snapshot: SnapshotResponse = await upstream.json();
			const seeded = snapshot.efforts.find(
				(effort) => effort.effort === "e2e-alpha",
			);
			if (!seeded) throw new Error("E2E snapshot is missing e2e-alpha");
			snapshot.efforts.splice(
				0,
				snapshot.efforts.length,
				...["deliver", "evaluate", "repair"].map((kind) => ({
					...seeded,
					effort: `kind-${kind}`,
					kind,
					area: "e2e-area",
					phases: [],
					origin_ideas: [],
					needs_you: [],
				})),
			);
			await route.fulfill({ response: upstream, json: snapshot });
		});
		await page.reload();
		await page.locator('[data-area-choice="e2e-area"]').click();
		for (const [kind, label, icon] of [
			["deliver", "Deliver", "package"],
			["evaluate", "Evaluate", "flask-conical"],
			["repair", "Repair", "wrench"],
		]) {
			const badge = page.locator(
				`[data-explorer-effort="kind-${kind}"] [data-kind="${kind}"]`,
			);
			await expect(badge).toContainText(label);
			await expect(badge.locator(`svg.lucide-${icon}`)).toBeVisible();
		}
		await expect(page.locator("[data-idea-kind]")).toHaveCount(0);
	});

	test("@r12 clicking a phase row opens the phase page", async ({ page }) => {
		await page.locator('[data-area-choice="e2e-area"]').click();
		await page
			.locator('[data-explorer-effort="e2e-alpha"] [data-stop="e2e-phase"] a')
			.click();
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
			const area = page.locator('[data-area-choice="e2e-area"]');
			await tabTo(page, area);
			await expect(area).toBeFocused();
			await page.keyboard.press("Enter");
			await expect(page).toHaveURL(/#\/area\/e2e-area$/);
			const phase = page.locator(
				'[data-explorer-effort="e2e-alpha"] [data-stop="e2e-phase"] a',
			);
			await tabTo(page, phase);
			await expect(phase).toBeFocused();
			await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
			await page.screenshot({ path: info.outputPath("areas.png") });
			await page.keyboard.press("Enter");
			await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
		});
	}
}
