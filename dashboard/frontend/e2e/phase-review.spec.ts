/// <reference lib="dom" />
import { expect, type Locator, type Page, test } from "@playwright/test";
import {
	EFFORT,
	expectNoHorizontalScroll,
	openTab,
	phaseUrl,
	REVIEW_PHASE,
	type ReviewState,
	setReviewState,
	type Theme,
	useTheme,
} from "./blueprint-support.ts";
import { waitForPage } from "./loaded.ts";

interface ReviewCase {
	state: ReviewState;
	tone: string;
	control: string | null;
	facts: string[];
	result: string;
	ui: boolean;
	walkthrough?: boolean;
	tour?: boolean;
}

const CASES: ReviewCase[] = [
	{
		state: "ready",
		tone: "ok",
		control: "Merge",
		facts: ["21 checks passed", "Review passed"],
		result: "Passed with a note",
		ui: true,
	},
	{
		state: "running",
		tone: "run",
		control: "Enable auto-merge",
		facts: ["15 of 21 checks passed", "Review passed"],
		result: "Passed with a note",
		ui: true,
	},
	{
		state: "auto",
		tone: "run",
		control: "Auto-merge on",
		facts: ["15 of 21 checks passed"],
		result: "Passed with a note",
		ui: true,
	},
	{
		state: "blocked",
		tone: "bad",
		control: null,
		facts: ["Checks have not started", "1 problem to fix"],
		result: "1 problem to fix",
		ui: true,
	},
	{
		state: "merged",
		tone: "done",
		control: null,
		facts: ["Merged into main", "21 checks passed"],
		result: "Passed with a note",
		ui: true,
	},
	{
		state: "noui",
		tone: "ok",
		control: "Merge",
		facts: ["21 checks passed", "Review passed"],
		result: "Review passed",
		ui: false,
	},
	{
		state: "single-demo",
		tone: "ok",
		control: "Merge",
		facts: ["21 checks passed", "Review passed"],
		result: "Review passed",
		ui: false,
	},
	{
		state: "tour",
		tone: "ok",
		control: "Merge",
		facts: ["21 checks passed", "Review passed"],
		result: "Passed with a note",
		ui: true,
		walkthrough: false,
		tour: true,
	},
];

async function openReview(page: Page, tab = "review"): Promise<void> {
	await page.goto(`${phaseUrl(REVIEW_PHASE)}/tab/${tab}`);
	await waitForPage(page, "phase");
	await expect(page.locator("[data-phase-pr]")).toHaveAttribute(
		"data-pr-kind",
		"full",
	);
	await expect(page.locator(`[data-phase-panel="${tab}"]`)).toBeVisible();
}

const card = (page: Page) => page.locator("[data-phase-pr]");
const control = (page: Page) => page.locator("[data-merge-control]");

async function expectAbove(upper: Locator, lower: Locator): Promise<void> {
	const first = await upper.boundingBox();
	const second = await lower.boundingBox();
	if (!first || !second) throw new Error("bounding boxes are missing");
	expect(first.y + first.height).toBeLessThanOrEqual(second.y + 1);
}

test.afterEach(async ({ request }) => {
	await setReviewState(request, "default");
});

for (const width of [1280, 390]) {
	for (const theme of ["light", "dark"] as Theme[]) {
		for (const item of CASES) {
			test(`@r9 the ${item.state} state fits at ${width}px in ${theme}`, async ({
				page,
				request,
			}) => {
				await setReviewState(request, item.state);
				await page.setViewportSize({ width, height: 900 });
				await useTheme(page, theme);
				await openReview(page);
				await expect(card(page)).toHaveAttribute("data-pr-tone", item.tone);
				await expect(page.locator("[data-phase-pr-badge]")).toContainText(
					"#242",
				);
				for (const fact of item.facts) {
					await expect(page.locator("[data-pr-facts]")).toContainText(fact);
				}
				if (item.control === null) {
					await expect(control(page)).toHaveCount(0);
				} else {
					await expect(control(page)).toHaveText(item.control);
				}
				await expect(page.locator("[data-review-result]")).toHaveText(
					item.result,
				);
				await expect(page.locator("[data-review-ci]")).toBeVisible();
				await expect(page.locator("[data-review-change]")).toBeVisible();
				await expect(page.locator("[data-review-walkthrough]")).toHaveCount(
					(item.walkthrough ?? item.ui) ? 1 : 0,
				);
				await expect(page.locator("[data-review-screens]")).toHaveCount(
					item.ui ? 1 : 0,
				);
				await expect(
					page.locator("[data-review-tour], [data-tour-rail]"),
				).toHaveCount(item.tour ? 2 : 0);
				await expect(page.locator("[data-pr-merged]")).toHaveCount(
					item.state === "merged" ? 1 : 0,
				);
				if (item.state === "merged") {
					await expect(page.locator("[data-merged-graph] svg")).toBeVisible();
					await expect(page.locator("[data-merge-commit]")).toHaveText(
						"d0a90cd",
					);
					await expect(page.locator("[data-merged-stats]")).toContainText(
						"28 min",
					);
				}
				await expectAbove(card(page), page.locator('[data-phase-tab="build"]'));
				await expectNoHorizontalScroll(page);
			});
		}
	}
}

test("@r9 the card stays above every tab", async ({ page, request }) => {
	await setReviewState(request, "ready");
	await openReview(page, "build");
	for (const tab of ["build", "review", "contract", "plan"]) {
		await openTab(page, tab);
		await expect(card(page)).toBeVisible();
		await expect(control(page)).toHaveText("Merge");
	}
});

test("@r9 the tabs read Overview, Review, Contract and Plan", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	await expect(page.locator("[data-phase-tab]")).toHaveText([
		"Overview",
		"Review",
		"Contract",
		"Plan",
	]);
});

test("@r9 a proof link opens the Review tab", async ({ page, request }) => {
	await setReviewState(request, "ready");
	await page.goto(`${phaseUrl(REVIEW_PHASE)}/tab/proof`);
	await waitForPage(page, "phase");
	await expect(page.locator('[data-phase-tab="review"]')).toHaveAttribute(
		"aria-selected",
		"true",
	);
	await expect(page.locator("[data-tab-review]")).toBeVisible();
});

test("@r9 Merge turns the card into the merged view", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	await control(page).click();
	await expect(card(page)).toHaveAttribute("data-pr-tone", "done");
	await expect(page.locator("[data-pr-merged]")).toBeVisible();
	await expect(control(page)).toHaveCount(0);
});

test("@r9 Enable auto-merge turns on, and a click turns it off", async ({
	page,
	request,
}) => {
	await setReviewState(request, "running");
	await openReview(page);
	await expect(control(page)).toHaveText("Enable auto-merge");
	await control(page).click();
	await expect(control(page)).toHaveText("Auto-merge on");
	await expect(control(page)).toHaveAttribute("title", "Click to turn off");
	await page.reload();
	await expect(control(page)).toHaveText("Auto-merge on");
	await control(page).click();
	await expect(control(page)).toHaveText("Enable auto-merge");
});

test("@r9 the control works with the keyboard", async ({ page, request }) => {
	await setReviewState(request, "running");
	await openReview(page);
	await control(page).focus();
	await page.keyboard.press("Enter");
	await expect(control(page)).toHaveText("Auto-merge on");
});

test("@r9 a refused merge request shows its message on the card", async ({
	page,
	request,
}) => {
	await setReviewState(request, "refused");
	await openReview(page);
	await expect(page.locator("[data-review-verdict]")).toHaveText(
		"Checks have not started",
	);
	await expect(page.locator("[data-review-mergeable]")).toContainText(
		"No conflicts with main",
	);
	await control(page).click();
	await expect(card(page).locator("[data-merge-error]")).toContainText(
		"stale head",
	);
	await expect(page.locator("[data-review-verdict]")).toHaveText(
		"Merge refused",
	);
	await expect(control(page)).toHaveText("Merge");
});

test("@r9 a missing base commit leaves mergeability unchecked", async ({
	page,
	request,
}) => {
	await setReviewState(request, "unchecked");
	await openReview(page);
	await expect(page.locator("[data-review-verdict]")).toHaveText(
		"Merge is blocked",
	);
	await expect(page.locator("[data-review-mergeable]")).toContainText(
		"Mergeability not checked",
	);
	await expect(page.locator("[data-review-landing]")).toContainText(
		"is not in the local repository",
	);
	await expect(control(page)).toHaveCount(0);
});

test("@r9 a phase without a pull request shows no control", async ({
	page,
}) => {
	await page.goto(`/#/phase/${EFFORT}/bp-planned`);
	await waitForPage(page, "phase");
	await expect(card(page)).toContainText("No pull request yet");
	await expect(control(page)).toHaveCount(0);
	await openTab(page, "review");
	await expect(page.locator("[data-review-no-pr]")).toBeVisible();
	await expect(page.locator("[data-review-walkthrough]")).toHaveCount(0);
});

test("@r9 the Checks row opens to the check names and times", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	const row = page.locator("[data-review-ci]");
	await expect(row).toContainText("21 of 21 passed");
	await row.locator("> summary").click();
	await expect(row.locator("[data-check-line]")).toHaveCount(21);
	await expect(row.locator('[data-check-line="test-contracts"]')).toContainText(
		"5m 33s",
	);
});

test("@r9 a running check shows how many checks still run", async ({
	page,
	request,
}) => {
	await setReviewState(request, "running");
	await openReview(page);
	const row = page.locator("[data-review-ci]");
	await expect(row.locator('[data-bar-state="run"]')).toHaveCount(4);
	await expect(row.locator('[data-bar-state="wait"]')).toHaveCount(2);
	await expect(row).toContainText("15 of 21 passed");
	await expect(row).toContainText("4 running");
});

test("@r9 the Change row lists the four largest groups", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	const row = page.locator("[data-review-change]");
	await expect(row.locator("[data-change-files]")).toHaveText("39 files");
	await row.locator("> summary").click();
	await expect(row.locator("[data-change-row]")).toHaveText([
		/Styles/,
		/Components/,
		/Tests/,
		/Other/,
	]);
});

test("@r9 the findings show the tag, the text and the place", async ({
	page,
	request,
}) => {
	await setReviewState(request, "blocked");
	await openReview(page);
	await expect(page.locator("[data-review-mergeable]")).toContainText(
		"No conflicts with main",
	);
	const blocking = page.locator('[data-finding][data-blocking="true"]');
	await expect(blocking).toContainText("Blocks merge");
	await expect(blocking).toContainText("shows no focus ring");
	await expect(blocking.getByText(/ConfirmModal.svelte:31/)).toBeVisible();
	const minor = page.locator('[data-finding][data-blocking="false"]');
	await expect(minor).toContainText("Minor");
	await minor.locator("summary").click();
	await expect(minor.getByText(/shared.css:14/)).toBeVisible();
});

test("@r9 the tour leads the Review tab with its scenarios, clip and images", async ({
	page,
	request,
}) => {
	await setReviewState(request, "tour");
	await openReview(page);
	const tour = page.locator("[data-review-tour]");
	const other = page.locator("[data-review-other-screens]");
	await expect(tour.locator("[data-tour-rail] button")).toHaveText([
		"The Review tab leads with the scenario tour.",
		"The Review tab refuses a stale merge.",
	]);
	await expect(tour.locator("[data-tour-clip]")).toHaveAttribute(
		"src",
		/show-review\.webm/,
	);
	await expect(tour.locator("[data-tour-image]")).toHaveCount(1);
	await expect(tour.locator("video")).toHaveAttribute(
		"src",
		/show-review\.webm/,
	);
	await other
		.getByRole("heading", {
			name: "Other screens that changed",
		})
		.waitFor();
	await expect(page.locator("[data-review-walkthrough]")).toHaveCount(0);
	await expectAbove(tour, other);
	await tour
		.locator("[data-tour-rail]")
		.getByRole("button", { name: /refuses a stale merge/ })
		.click();
	await expect(tour.locator("[data-tour-scenario] > header h3")).toHaveText(
		"The Review tab refuses a stale merge.",
	);
	await expect(tour.locator("[data-tour-clip]")).toHaveAttribute(
		"src",
		/refuse-stale-merge\.webm/,
	);
	await expect(tour.locator('[data-tour-image="refusal"]')).toBeVisible();
	await expect(other.locator("[data-screen]")).toHaveCount(4);
	await expectNoHorizontalScroll(page);
});

test("@r9 a corrupt tour leaves the rest of the Review tab in place", async ({
	page,
	request,
}) => {
	await setReviewState(request, "tour-unavailable");
	await openReview(page);
	await expect(page.locator("[data-review-tour-unavailable]")).toContainText(
		"The tour is unavailable for this revision.",
	);
	await expect(page.locator("[data-review-tour]")).toHaveCount(0);
	await expect(page.locator("[data-review-ci]")).toBeVisible();
	await expect(page.locator("[data-review-screens]")).toBeVisible();
	await expect(page.locator("[data-review-walkthrough]")).toHaveCount(1);
});

test("@r9 the video chapters list the changed and new screens and seek", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	const chapters = page.locator("[data-review-walkthrough] [data-chapter]");
	await expect(chapters).toHaveText(["Areas", "Area", "Effort", "Phase plan"]);
	const video = page.locator("[data-review-walkthrough] video");
	await expect
		.poll(() => video.evaluate((el: HTMLVideoElement) => el.readyState))
		.toBeGreaterThanOrEqual(1);
	await page.locator('[data-chapter="effort"]').click();
	await expect
		.poll(() => video.evaluate((el: HTMLVideoElement) => el.currentTime))
		.toBeGreaterThanOrEqual(0.5);
});

test("@r9 the video does not start on its own when the user prefers reduced motion", async ({
	page,
	request,
}) => {
	await page.emulateMedia({ reducedMotion: "reduce" });
	await setReviewState(request, "ready");
	await openReview(page);
	const video = page.locator("[data-review-walkthrough] video");
	await expect(video).toHaveAttribute("preload", "metadata");
	await page.waitForTimeout(500);
	expect(await video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(true);
});

test("@r9 screens show before and after side by side and hide the unchanged ones", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	await expect(page.locator("[data-screen]")).toHaveCount(4);
	const areas = page.locator('[data-screen="areas"] .shot');
	await expect(areas).toHaveCount(2);
	const before = await areas.nth(0).boundingBox();
	const after = await areas.nth(1).boundingBox();
	if (!before || !after) throw new Error("screen boxes are missing");
	expect(after.x).toBeGreaterThan(before.x + before.width - 1);
	expect(Math.abs(after.y - before.y)).toBeLessThan(2);
	await expect(
		page.locator('[data-screen="effort"] [data-screen-new]'),
	).toHaveText("This screen is new");
	await expect(page.locator('[data-screen="home"]')).toHaveCount(0);
	await page.locator("[data-show-unchanged]").click();
	await expect(page.locator("[data-screen]")).toHaveCount(6);
	await expect(page.locator("[data-show-unchanged]")).toContainText(
		"Hide 2 unchanged",
	);
});

test("@r9 screen images load lazily and the width control switches the set", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	const images = page.locator("[data-screen] img");
	for (const loading of await images.evaluateAll((all) =>
		all.map((image) => image.getAttribute("loading")),
	)) {
		expect(loading).toBe("lazy");
	}
	const first = images.first();
	await first.scrollIntoViewIfNeeded();
	await expect
		.poll(() => first.evaluate((image: HTMLImageElement) => image.naturalWidth))
		.toBeGreaterThan(0);
	await page.locator('[data-width="390"]').click();
	await expect(page.locator('[data-width="390"]')).toHaveAttribute(
		"aria-pressed",
		"true",
	);
	await expect(
		page.locator('[data-screen="areas"] img').first(),
	).toHaveAttribute("src", /areas-390-before\.webp/);
});

test("@r9 a screen opens at full size and Escape closes it", async ({
	page,
	request,
}) => {
	await setReviewState(request, "ready");
	await openReview(page);
	const shot = page.locator('[data-screen="areas"] .shot').nth(1);
	await shot.click();
	await expect(shot).toHaveAttribute("aria-expanded", "true");
	await page.keyboard.press("Escape");
	await expect(shot).toHaveAttribute("aria-expanded", "false");
});

test("@r9 the Review tab keeps the landed summary and a collapsed gate receipt", async ({
	page,
}) => {
	await page.goto(`/#/phase/${EFFORT}/bp-merged/tab/review`);
	await waitForPage(page, "phase");
	await expect(page.locator("[data-gate-receipt] > summary")).toContainText(
		"Gate receipt",
	);
	await expect(page.locator("[data-gate-receipt][open]")).toHaveCount(0);
	await expect(page.locator("[data-phase-pr]")).toHaveAttribute(
		"data-pr-tone",
		"done",
	);
});

test("the scenario rail switches the demo by click and arrow keys", async ({
	page,
	request,
}) => {
	await setReviewState(request, "noui");
	await openReview(page);
	const demo = page.locator("[data-review-demos]");
	const rail = demo.locator("[data-demo-rail]");
	const first = rail.getByRole("button", { name: /Deleted source/ });
	const second = rail.getByRole("button", { name: /Updater report/ });
	await expect(demo.getByText("HTTP/1.1 404", { exact: false })).toBeVisible();
	await first.focus();
	await first.press("ArrowRight");
	await expect(second).toBeFocused();
	await expect(second).toHaveAttribute("aria-pressed", "true");
	const frames = demo.locator("iframe");
	await expect(frames).toHaveCount(2);
	await expect(frames.first()).toHaveAttribute("sandbox", "");
	await expect(frames.last()).toHaveAttribute("sandbox", "");
	await expect(
		frames.last().contentFrame().getByText("Refresh complete"),
	).toBeVisible();
	await second.press("ArrowLeft");
	await expect(first).toBeFocused();
	await second.click();
	await expect(second).toHaveAttribute("aria-pressed", "true");
	await expect(
		demo.getByRole("button", {
			name: /Side by side|Stacked|Expand|Restore rail/,
		}),
	).toHaveCount(0);
	await expect(second).toHaveAttribute("aria-pressed", "true");
	const notice = page
		.locator("[data-finding]")
		.filter({ hasText: "Updater token required" });
	await notice.locator("summary").click();
	await expect(notice.getByText(/reads the token/)).toBeVisible();
	await expect(page.locator("[data-review-change-map]")).toContainText(
		"Source lookup",
	);
	const receipt = page.locator("[data-gate-receipt]");
	await expect(receipt).not.toHaveAttribute("open", "");
	await receipt.locator(":scope > summary").click();
	await receipt.getByText("Deleted source lookup").click();
	await expect(receipt.getByText("check-sources")).toBeVisible();
});

test("a single demo fills the stage and stacks on a phone", async ({
	page,
	request,
}) => {
	await setReviewState(request, "single-demo");
	await page.setViewportSize({ width: 390, height: 800 });
	await openReview(page);
	const demo = page.locator("[data-review-demos]");
	await expect(
		demo.getByRole("heading", { name: "Deleted source lookup" }),
	).toBeVisible();
	await expect(demo.locator("[data-demo-rail]")).toHaveCount(0);
	await expectAbove(
		demo.getByRole("heading", { name: "Before" }),
		demo.getByRole("heading", { name: "After" }),
	);
	await expectNoHorizontalScroll(page);
});
