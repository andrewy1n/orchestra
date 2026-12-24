/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";

test.afterEach(async ({ page }) => {
	await page.unrouteAll({ behavior: "ignoreErrors" });
});

const HOME = "/#/";
const AREA = "/#/area/e2e-area";
const EFFORT = "/#/effort/e2e-alpha";
const PHASES = ["e2e-phase", "e2e-chain", "e2e-wide", "e2e-done"].map(
	(phase) => `/#/phase/e2e-alpha/${phase}`,
);
const JOURNAL = "/#/journal/e2e-alpha";

test.use({ viewport: { width: 420, height: 800 } });

async function open(page: Page, url: string) {
	await page.goto(url);
	await page.waitForSelector(".main > *");
	await page.waitForLoadState("networkidle");
}

const overflow = (page: Page) =>
	page.evaluate(() => {
		const root = document.documentElement;
		return { scrollWidth: root.scrollWidth, clientWidth: root.clientWidth };
	});

async function expectNoScroll(page: Page, url: string) {
	await open(page, url);
	const { scrollWidth, clientWidth } = await overflow(page);
	expect(scrollWidth, url).toBeLessThanOrEqual(clientWidth);
}

test("R21 the product home screen does not scroll horizontally at 420px", async ({
	page,
}) => {
	await expectNoScroll(page, HOME);
});

test("R22 the area page does not scroll horizontally at 420px", async ({
	page,
}) => {
	await expectNoScroll(page, AREA);
});

test("R23 the effort page does not scroll horizontally at 420px", async ({
	page,
}) => {
	await expectNoScroll(page, EFFORT);
});

test("R24 the phase page does not scroll horizontally at 420px", async ({
	page,
}) => {
	for (const url of PHASES) await expectNoScroll(page, url);
});

test("R25 the journal page does not scroll horizontally at 420px", async ({
	page,
}) => {
	await expectNoScroll(page, JOURNAL);
});

test("R26 the theme switch lies fully inside the viewport at 420px", async ({
	page,
}) => {
	for (const url of [HOME, EFFORT, PHASES[0], PHASES[2]]) {
		await open(page, url);
		const box = await page.locator(".theme-switch").boundingBox();
		expect(box, url).not.toBeNull();
		expect(box?.x, url).toBeGreaterThanOrEqual(0);
		expect((box?.x ?? 0) + (box?.width ?? 0), url).toBeLessThanOrEqual(420);
	}
});

test("R27 the breadcrumb shows the current page label at 420px", async ({
	page,
}) => {
	for (const url of [AREA, EFFORT, PHASES[0], PHASES[2], JOURNAL]) {
		await open(page, url);
		const current = page.locator("[data-breadcrumb] [aria-current='page']");
		await expect(current, url).toBeVisible();
		const fit = await page.evaluate(() => {
			const label = document.querySelector(
				"[data-breadcrumb] [aria-current='page']",
			) as HTMLElement;
			const crumbs = document.querySelector(".crumbs") as HTMLElement;
			const box = label.getBoundingClientRect();
			const bounds = crumbs.getBoundingClientRect();
			return {
				clipped: label.scrollWidth > label.clientWidth,
				left: box.left >= bounds.left - 0.5,
				right: box.right <= bounds.right + 0.5,
			};
		});
		expect(fit, url).toEqual({ clipped: false, left: true, right: true });
	}
});

async function expectContextNavigation(page: Page, url: string, label: string) {
	await open(page, url);
	const toggle = page.getByRole("button", { name: label, exact: true });
	await expect(toggle).toBeInViewport();
	const bounds = (await toggle.boundingBox())!;
	const main = (await page.locator("main").boundingBox())!;
	expect(bounds.y + bounds.height).toBeLessThanOrEqual(main.y);
}

test("R28 the Phases disclosure is above the phase content at 420px", async ({
	page,
}) => {
	await expectContextNavigation(page, PHASES[0], "Phases");
});

test("R29 the Efforts disclosure is above the effort content at 420px", async ({
	page,
}) => {
	await expectContextNavigation(page, EFFORT, "Efforts");
});

test("R30 the keyboard opens contextual navigation and follows a phase link", async ({
	page,
}) => {
	await open(page, PHASES[0]);
	const toggle = page.getByRole("button", { name: "Phases", exact: true });
	const rail = page.locator("#context-navigation");
	await expect(toggle).toHaveAttribute("aria-expanded", "false");
	await expect(rail).toBeHidden();
	await toggle.focus();
	await page.keyboard.press("Enter");
	await expect(toggle).toHaveAttribute("aria-expanded", "true");
	await expect(rail).toBeVisible();
	await page.keyboard.press("Tab");
	await expect(rail.locator("a").first()).toBeFocused();
	await rail.locator("a:not([aria-current])").first().press("Enter");
	await expect(page).not.toHaveURL(/\/e2e-phase$/);
	await expect(toggle).toHaveAttribute("aria-expanded", "false");
	await expect(page.locator("main")).toBeFocused();
});

test("R31 the phase tab list encloses every phase tab at 420px", async ({
	page,
}) => {
	await open(page, PHASES[0]);
	const tabs = await page.evaluate(() => {
		const list = document.querySelector("[data-phase-tabs]") as HTMLElement;
		const listBox = list.getBoundingClientRect();
		const boxes = [...document.querySelectorAll("[data-phase-tab]")].map(
			(tab) => tab.getBoundingClientRect(),
		);
		return {
			count: boxes.length,
			rows: new Set(boxes.map((box) => Math.round(box.top))).size,
			listBottom: listBox.bottom,
			lowestTabBottom: Math.max(...boxes.map((box) => box.bottom)),
		};
	});
	expect(tabs.count).toBeGreaterThan(1);
	expect(tabs.listBottom).toBeGreaterThanOrEqual(tabs.lowestTabBottom);
});

test("R32 the top bar contains a wrapped breadcrumb label at 700px", async ({
	page,
}) => {
	const title =
		"A very long phase title that must wrap onto several lines ".repeat(4);
	await page.setViewportSize({ width: 700, height: 800 });
	await page.route("**/api/snapshot", async (route) => {
		const response = await route.fetch();
		const body = await response.json();
		for (const effort of body.efforts)
			for (const phase of effort.phases)
				if (phase.subject === "e2e-phase") phase.title = title;
		await route.fulfill({ response, json: body });
	});
	await open(page, PHASES[0]);
	const current = page.locator("[data-breadcrumb] [aria-current='page']");
	await expect(current).toContainText("A very long phase title");
	const fit = await page.evaluate(() => {
		const bar = document.querySelector(".topbar") as HTMLElement;
		const label = document.querySelector(
			"[data-breadcrumb] [aria-current='page']",
		) as HTMLElement;
		return {
			scrollHeight: bar.scrollHeight,
			clientHeight: bar.clientHeight,
			barBottom: bar.getBoundingClientRect().bottom,
			labelBottom: label.getBoundingClientRect().bottom,
			labelHeight: label.getBoundingClientRect().height,
			lineHeight: Number.parseFloat(getComputedStyle(label).lineHeight),
		};
	});
	expect(fit.labelHeight).toBeGreaterThan(fit.lineHeight);
	expect(fit.scrollHeight).toBeLessThanOrEqual(fit.clientHeight);
	expect(fit.barBottom).toBeGreaterThanOrEqual(fit.labelBottom);
});

test.describe("coarse pointer", () => {
	test.use({
		viewport: { width: 700, height: 800 },
		hasTouch: true,
		isMobile: false,
	});

	test("R33 primary navigation and controls have 44px touch targets at 700px", async ({
		page,
	}) => {
		await open(page, EFFORT);
		const coarse = await page.evaluate(
			() => matchMedia("(pointer: coarse)").matches,
		);
		expect(coarse).toBe(true);
		for (const control of await page
			.locator(".top-tab, .search-trigger, .theme-switch, .rail-disclosure")
			.all()) {
			const size = (await control.boundingBox())!;
			expect(size.height).toBeGreaterThanOrEqual(44);
			expect(size.width).toBeGreaterThanOrEqual(44);
		}
	});
});

test("a long project name never covers the top bar controls", async ({
	page,
}) => {
	const name = "a-project-with-a-very-long-name-that-has-to-shorten";
	await page.route(/\/api\/projects$/, (route) =>
		route.fulfill({
			json: [
				{ id: null, name, root: "/srv/long", launch: true, error: "" },
				{ id: "two", name: "Two", root: "/srv/two", launch: false, error: "" },
			],
		}),
	);
	for (const width of [390, 700, 800, 900, 901, 1000, 1056, 1057, 1280]) {
		await page.setViewportSize({ width, height: 800 });
		await open(page, HOME);
		await expect(page.locator(".project-trigger")).toBeVisible();
		const covered = await page
			.locator(".brand, .project-trigger, .top-tab, .top-actions button")
			.evaluateAll(
				(controls) =>
					controls.filter((control) => {
						const box = control.getBoundingClientRect();
						return [box.left + 2, box.right - 2].some(
							(x) =>
								!control.contains(
									document.elementFromPoint(x, box.top + box.height / 2),
								),
						);
					}).length,
			);
		expect(covered, `covered controls at ${width}px`).toBe(0);
	}
});

test("Work, Ideas and phase details reflow to 320px", async ({ page }) => {
	await page.setViewportSize({ width: 320, height: 760 });
	for (const url of [HOME, "/#/ideas", PHASES[0]]) {
		await expectNoScroll(page, url);
		await expect(page.locator("main h1")).toHaveCSS("font-size", "24px");
		expect(
			await page.locator("main").evaluate((main) => main.scrollWidth),
		).toBeLessThanOrEqual(320);
	}
});

test("the six-stage phase stepper fits one row at 390px and at 320px", async ({
	page,
}) => {
	await open(page, PHASES[0]);
	const steps = page.locator("[data-phase-stepper] li");
	for (const width of [390, 320]) {
		await page.setViewportSize({ width, height: 760 });
		const counts = await steps.evaluateAll((items) => {
			const rows = new Map<number, number>();
			for (const item of items) {
				const y = item.getBoundingClientRect().top;
				rows.set(y, (rows.get(y) ?? 0) + 1);
			}
			return [...rows.values()];
		});
		expect(counts, `${width}px`).toEqual([6]);
	}
});

test("Work leaves active phases in a named region without a duplicate heading", async ({
	page,
}) => {
	await open(page, HOME);
	await expect(
		page.getByRole("region", { name: "Active phases" }),
	).toBeVisible();
	await expect(
		page.getByRole("heading", { name: "Active phases" }),
	).toHaveCount(0);
});

test("the Work attention panel reveals additional items on demand", async ({
	page,
}) => {
	await open(page, HOME);
	const attention = page.locator('[data-panel="needs-you"]');
	const toggle = attention.getByRole("button", { name: /Show \d+ more/ });
	const second = attention.locator("[data-needs]").nth(1);
	await expect(second).toBeHidden();
	await toggle.press("Enter");
	await expect(second).toBeVisible();
	const collapse = attention.getByRole("button", { name: "Show fewer" });
	await expect(collapse).toHaveAttribute("aria-expanded", "true");
	await collapse.press("Enter");
	await expect(second).toBeHidden();
	await expect(toggle).toBeFocused();
});
