/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";

const MILESTONE = "/#/milestone/e2e-bp/bp-m1";

async function stretch(page: Page, states: string[]): Promise<void> {
	await page.route("**/api/snapshot", async (route) => {
		const response = await route.fetch();
		const body = await response.json();
		for (const effort of body.efforts) {
			if (effort.effort !== "e2e-bp") continue;
			const row = effort.phases.find(
				(phase: { milestone: string }) => phase.milestone === "bp-m1",
			);
			effort.phases = states.map((state, index) => ({
				...row,
				subject: `long-${index}`,
				title: `Phase ${index} with a long title that needs several lines to fit`,
				ordinal: index,
				state,
				pull_request: null,
			}));
		}
		await route.fulfill({ json: body });
	});
}

test.afterEach(async ({ page }) => {
	await page.unrouteAll({ behavior: "ignoreErrors" });
});

const STATES = [
	...Array(9).fill("done"),
	"in_progress",
	...Array(4).fill("planned"),
];

for (const width of [360, 700, 1000, 1440]) {
	test(`the branch folds to fit and keeps the current phase at ${width}px`, async ({
		page,
	}) => {
		await stretch(page, STATES);
		await page.setViewportSize({ width, height: 900 });
		await page.goto(MILESTONE);
		const branch = page.locator("[data-milestone-branch]");
		await expect(branch.locator('[data-state="now"]')).toHaveCount(1);
		await expect(branch.locator('[data-stop="earlier"]')).toBeVisible();
		const spill = await branch.evaluate((element) => {
			const bounds = element.getBoundingClientRect();
			return [...element.querySelectorAll("li")].filter((stop) => {
				const box = stop.getBoundingClientRect();
				return box.left < bounds.left - 1 || box.right > bounds.right + 1;
			}).length;
		});
		expect(spill).toBe(0);
		expect(
			await page.evaluate(
				() =>
					document.documentElement.scrollWidth <=
					document.documentElement.clientWidth,
			),
		).toBe(true);
	});
}

test("the branch leaves no empty space above short names", async ({ page }) => {
	await page.setViewportSize({ width: 1360, height: 900 });
	await page.goto(MILESTONE);
	const branch = page.locator("[data-milestone-branch]");
	await expect(branch.locator("li").first()).toBeVisible();
	const gap = await branch.evaluate((element) => {
		const tops = [...element.querySelectorAll(".stop-name")].map(
			(name) => name.getBoundingClientRect().top,
		);
		return Math.min(...tops) - element.getBoundingClientRect().top;
	});
	expect(gap).toBeLessThan(12);
});

test("the menu moves between the phases of a milestone with the keyboard", async ({
	page,
}) => {
	await page.goto("/#/phase/e2e-bp/bp-done");
	const trigger = page.locator("[data-siblings]");
	await expect(trigger).toContainText(/Phase \d of \d/);
	await expect(page.locator("nav.rail")).toHaveCount(0);
	await trigger.focus();
	await page.keyboard.press("Enter");
	const other = page.getByRole("menuitem", { name: "Phase before Outcomes" });
	await expect(other).toBeVisible();
	await expect(
		page.getByRole("menuitem", { name: "Finished blueprint phase" }),
	).toBeFocused();
	await page.keyboard.press("End");
	await page.keyboard.press("ArrowUp");
	await expect(other).toBeFocused();
	await page.keyboard.press("Enter");
	await expect(page).toHaveURL(/#\/phase\/e2e-bp\/bp-old$/);
	await expect(page.getByRole("menuitem")).toHaveCount(0);
});
