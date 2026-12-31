import { expect, test } from "@playwright/test";

const GROUPS = 4;

for (const theme of ["light", "dark"] as const) {
	for (const width of [390, 1280]) {
		test(`repairs render in ${theme} at ${width}px`, async ({ page }) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => localStorage.setItem("theme", value),
				theme,
			);
			await page.goto("/#/repairs");
			await expect(
				page.getByRole("heading", { name: "Repairs", exact: true }),
			).toBeVisible();
			await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
			await expect(
				page.locator("[data-repairs-index] [data-group]"),
			).toHaveCount(GROUPS);
			await expect(
				page.getByRole("heading", { name: /Needs a repro/ }),
			).toBeVisible();
			await expect(page.locator("[data-item-row] button")).toHaveCount(0);
			const area = page.getByRole("button", { name: /^Area:/ });
			await area.click();
			await page.getByRole("menuitemradio", { name: "Unassigned" }).click();
			await expect(
				page.locator("[data-repairs-index] [data-group]"),
			).toHaveCount(1);
			await area.click();
			await page.getByRole("menuitemradio", { name: "All areas" }).click();
			await page.getByRole("tab", { name: /Closed/ }).click();
			await expect(
				page.getByRole("heading", { name: /Needs a repro/ }),
			).toHaveCount(0);
			await page.getByRole("link", { name: /A refused start/ }).click();
			await expect(
				page.getByRole("heading", { name: "What happens" }),
			).toBeVisible();
			await page.reload();
			await expect(
				page.getByText("Before the fix", { exact: true }),
			).toBeVisible();
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBe(width);
		});

		test(`the columns of every repair row line up across groups at ${width}px in ${theme}`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.goto("/#/repairs");
			const rows = page.locator("[data-item-row]");
			await expect(rows.first()).toBeVisible();
			const edges = await rows.evaluateAll((all) =>
				all.map((element) => {
					const edge = (selector: string, side: "left" | "right") =>
						Math.round(
							element.querySelector(selector)?.getBoundingClientRect()[side] ??
								0,
						);
					return [
						edge(".what", "left"),
						edge(".area", "left"),
						edge(".age", "right"),
					];
				}),
			);
			expect(new Set(edges.map(([main]) => main)).size).toBe(1);
			expect(new Set(edges.map(([, , age]) => age)).size).toBe(1);
			if (width > 640)
				expect(new Set(edges.map(([, area]) => area)).size).toBe(1);
		});

		test(`a repair page has its text on the left and one side column at ${width}px in ${theme}`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.goto("/#/repairs/walkthrough-limit");
			const side = page.locator("[data-item-side]");
			await expect(side.locator('[data-fact="stage"]')).toContainText(
				"Needs you",
			);
			await expect(side.locator('[data-fact="area"]')).toContainText(
				"E2E area",
			);
			await expect(side.locator('[data-fact="age"]')).toContainText(
				/ago|just now/,
			);
			await expect(side.locator('[data-fact="source"]')).toContainText(
				"Delivery",
			);
			await expect(
				side.getByRole("button", { name: "Sign off" }),
			).toBeVisible();
			const title = await page.getByRole("heading", { level: 1 }).boundingBox();
			const box = await side.boundingBox();
			const body = await page.locator(".item-page .body").boundingBox();
			if (width === 390) {
				expect(box!.y).toBeGreaterThanOrEqual(title!.y + title!.height);
				expect(body!.y).toBeGreaterThanOrEqual(box!.y + box!.height);
			} else {
				expect(box!.x).toBeGreaterThanOrEqual(body!.x + body!.width);
			}
		});
	}
}

test("a repair without an area shows Unassigned and a repro request shows Copy prompt", async ({
	page,
}) => {
	await page.goto("/#/repairs/store-lock-label");
	await expect(
		page.locator('[data-item-side] [data-fact="area"]'),
	).toContainText("E2E area");
	await page.goto("/#/repairs");
	await page.getByRole("tab", { name: /Open/ }).click();
	const unassigned = page.locator("[data-item-row]").filter({
		has: page.locator(".area", { hasText: "Unassigned" }),
	});
	await expect(unassigned.first()).toBeVisible();
	await unassigned.first().locator("a.title").click();
	await expect(
		page.locator('[data-item-side] [data-fact="area"]'),
	).toContainText("Unassigned");
	await expect(
		page
			.locator("[data-item-action]")
			.getByRole("button", { name: "Copy prompt" }),
	).toBeVisible();
});

test("a closed repair shows no main action", async ({ page }) => {
	await page.goto("/#/repairs/refused-start");
	await expect(
		page.getByRole("heading", { name: "What happens" }),
	).toBeVisible();
	await expect(page.locator("[data-item-action]")).toHaveCount(0);
});

test("the phase card and phase page show their repair and idea origins", async ({
	page,
}) => {
	await page.goto("/#/");
	const card = page
		.locator("[data-phase-card]")
		.filter({ hasText: "Stop the whole job on a timeout" });
	const origins = card.locator("[data-phase-origins]");
	await expect(
		origins.getByRole("link", {
			name: "A timed-out job leaves a test run alive",
		}),
	).toBeVisible();
	await origins.getByText("+1 more", { exact: true }).click();
	await expect(origins).toContainText("From idea");
	await card
		.getByRole("link", { name: "Stop the whole job on a timeout" })
		.click();
	const phasePage = page.locator("[data-phase-page]");
	await expect(
		phasePage.getByRole("heading", { name: "Stop the whole job on a timeout" }),
	).toBeVisible();
	const phaseOrigins = phasePage.locator("[data-phase-origins]");
	await expect(phaseOrigins).toContainText("Fixes");
	await phaseOrigins.getByText("+1 more", { exact: true }).click();
	await expect(phaseOrigins).toContainText(
		"Stop every process when a job times out.",
	);
});

test("sign-off clears the Needs you item", async ({ page }) => {
	await page.goto("/#/repairs/walkthrough-limit");
	await expect(page.getByRole("heading", { name: "Cause" })).toBeVisible();
	await page.getByRole("button", { name: "Sign off", exact: true }).click();
	await expect(page.getByRole("status")).toHaveText("Signed off");
	await page.goto("/#/");
	await expect(page.locator("[data-hub]")).toBeVisible();
	await expect(page.locator('[data-need-kind="repair-sign-off"]')).toHaveCount(
		0,
	);
});

test("a repair request failure is visible", async ({ page }) => {
	await page.route("**/api/repairs", (route) => route.fulfill({ status: 500 }));
	await page.goto("/#/repairs");
	await expect(page.getByRole("alert")).toContainText("Repairs unavailable");
});
