import { expect, test } from "@playwright/test";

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
