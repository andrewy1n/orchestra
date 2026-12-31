import { expect, test } from "@playwright/test";

test("a contract pin opens its approved bytes and compares with the latest", async ({
	page,
}) => {
	await page.setViewportSize({ width: 390, height: 844 });
	await page.route("**/api/artifacts", (route) =>
		route.fulfill({
			status: 500,
			json: { error: "Unrelated artifact is corrupt" },
		}),
	);
	await page.goto("/#/phase/e2e-artifacts/artifact-contract/tab/contract");
	const row = page.locator("[data-artifact-pin]");
	await expect(row.locator("[data-pin-newer]")).toHaveText("r2 is newer");
	const pinned = await row.getAttribute("data-artifact-pin");
	expect(pinned).toBeTruthy();

	await row.getByRole("link", { name: "Compare with latest" }).click();
	await expect(
		page.getByRole("heading", { name: "Compare r1 with r2" }),
	).toBeVisible();
	await expect(
		page.getByText("+ Newer artifact bytes.", { exact: true }),
	).toBeVisible();
	await page.goBack();
	await row.getByRole("link", { name: "Plan draft" }).click();
	expect(new URL(page.url()).hash).toBe(`#/artifacts/plan.v1/${pinned}`);
	await expect(page.getByRole("heading", { name: "Plan draft" })).toBeVisible();
	await expect(
		page.getByText("Approved artifact bytes.", { exact: true }),
	).toBeVisible();
	await expect(
		page.getByLabel("Revision").locator("option:checked"),
	).toContainText("pinned");
});

for (const kind of ["idea", "effort"] as const) {
	test(`the ${kind} links to the latest artifact and agrees with the library context`, async ({
		page,
	}) => {
		if (kind === "idea") {
			await page.goto("/#/ideas");
			await page.locator('[data-item-row="artifact-review"] a.title').click();
			await expect(page).toHaveURL(/#\/ideas\/artifact-review$/);
		} else {
			await page.goto("/#/effort/e2e-artifacts");
		}
		const links = page
			.locator(`[data-linked-artifacts="${kind}"]`)
			.getByRole("list")
			.getByRole("link");
		await expect(links).toHaveText(["Plan update"]);
		const libraryHref = await page
			.locator(`[data-linked-artifacts="${kind}"]`)
			.getByRole("link", { name: "View in artifact library" })
			.getAttribute("href");
		expect(libraryHref).toContain(`context=${kind}&subject=`);
		await links.first().click();
		await expect(page).toHaveURL(/#\/artifacts\/plan\.v1$/);
		await expect(
			page.getByText("Newer artifact bytes.", { exact: true }),
		).toBeVisible();

		await page.goto(`/${libraryHref}`);
		await expect(page.getByRole("row").nth(1).getByRole("link")).toHaveText(
			"Plan update",
		);
		await expect(page.getByRole("row")).toHaveCount(2);
	});
}
