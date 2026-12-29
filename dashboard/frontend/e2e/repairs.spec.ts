import { expect, test } from "@playwright/test";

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
			await expect(page.locator("[data-repairs-index] section")).toHaveCount(4);
			await expect(
				page.getByRole("heading", { name: /Needs a repro/ }),
			).toBeVisible();
			const area = page.getByRole("combobox", { name: "Filter by area" });
			await area.selectOption({ label: "Unassigned" });
			await expect(page.locator("[data-repairs-index] section")).toHaveCount(1);
			await area.selectOption({ label: "All areas" });
			await page.getByRole("button", { name: /Closed/ }).click();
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
	}
}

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
