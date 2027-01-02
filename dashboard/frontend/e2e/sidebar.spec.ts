/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";

const labels = (page: Page) => page.locator(".side-tab .side-label");

async function openWork(page: Page) {
	await page.goto("/#/");
	await expect(page.locator("main [data-hub] h1")).toBeVisible();
	await page.mouse.move(800, 400);
}

const panelWidth = (page: Page) =>
	page
		.locator(".side-panel")
		.evaluate((panel) => panel.getBoundingClientRect().width);

const mainBox = (page: Page) => page.locator("main").boundingBox();

test("the sidebar shows icons and a count until the pointer is there", async ({
	page,
}) => {
	await openWork(page);
	const closed = await panelWidth(page);
	expect(closed).toBeLessThan(80);
	await expect(labels(page).first()).toHaveCSS("opacity", "0");
	await expect(page.locator("[data-needs-count]")).toBeInViewport({ ratio: 1 });

	const before = await mainBox(page);
	await page.locator('[data-tab="ideas"]').hover();
	await expect.poll(() => panelWidth(page)).toBeGreaterThan(200);
	await expect(labels(page).first()).toHaveCSS("opacity", "1");
	expect(await mainBox(page)).toEqual(before);

	await page.mouse.move(800, 400);
	await expect.poll(() => panelWidth(page)).toBe(closed);
});

test("a pointer event with no movement does not open the sidebar", async ({
	page,
}) => {
	await openWork(page);
	const closed = await panelWidth(page);
	const move = (movementX: number) =>
		page
			.locator(".side-panel")
			.dispatchEvent("pointermove", { bubbles: true, movementX });
	await move(0);
	await expect(page.locator(".side-panel")).not.toHaveClass(/pointed/);
	expect(await panelWidth(page)).toBe(closed);
	await move(1);
	await expect.poll(() => panelWidth(page)).toBeGreaterThan(200);
});

test("keyboard focus opens the sidebar and leaving closes it", async ({
	page,
}) => {
	await openWork(page);
	const closed = await panelWidth(page);
	await page.keyboard.press("Tab");
	await page.keyboard.press("Tab");
	await expect(page.locator(".brand")).toBeFocused();
	await expect.poll(() => panelWidth(page)).toBeGreaterThan(200);
	await page.locator("main").focus();
	await expect.poll(() => panelWidth(page)).toBe(closed);
});

test("a click does not hold the sidebar open", async ({ page }) => {
	await openWork(page);
	const closed = await panelWidth(page);
	await page.locator('[data-tab="ideas"]').click();
	await expect(page).toHaveURL(/#\/ideas$/);
	await page.mouse.move(800, 400);
	await expect.poll(() => panelWidth(page)).toBe(closed);
});

test("reduced motion opens the sidebar without a transition", async ({
	page,
}) => {
	await page.emulateMedia({ reducedMotion: "reduce" });
	await openWork(page);
	await expect(page.locator(".side-panel")).toHaveCSS(
		"transition-property",
		"none",
	);
});

test("a phone has a labelled bar at the bottom of the screen", async ({
	page,
}) => {
	for (const width of [320, 390]) {
		await page.setViewportSize({ width, height: 760 });
		await page.goto("/#/areas");
		await expect(page.locator("main h1")).toBeVisible();
		await expect(page.locator('main [role="status"]')).toHaveCount(0);
		const bar = (await page
			.getByRole("navigation", { name: "Sections" })
			.boundingBox())!;
		expect(Math.round(bar.y + bar.height)).toBe(760);
		for (const label of await labels(page).all()) {
			await expect(label).toHaveCSS("opacity", "1");
			expect(
				await label.evaluate((item) => {
					const tab = item.closest("a")!.getBoundingClientRect();
					const text = item.getBoundingClientRect();
					return text.left >= tab.left && text.right <= tab.right;
				}),
			).toBe(true);
		}
		await page.evaluate(() => scrollTo(0, document.body.scrollHeight));
		const main = (await page.locator("main").boundingBox())!;
		expect(main.y + main.height).toBeLessThanOrEqual(bar.y + 1);
	}
});

test.describe("touch", () => {
	test.use({ hasTouch: true, viewport: { width: 1024, height: 800 } });

	test("a tablet shows the labels at all times", async ({ page }) => {
		await page.goto("/#/");
		for (const label of await labels(page).all())
			await expect(label).toHaveCSS("opacity", "1");
	});
});
