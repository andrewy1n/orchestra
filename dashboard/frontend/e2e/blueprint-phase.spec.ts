import { expect, test } from "@playwright/test";
import {
	expectNoHorizontalScroll,
	openPhase,
	openTab,
	type Theme,
	useTheme,
} from "./blueprint-support.js";

const selectedTab = (page: import("@playwright/test").Page) =>
	page.locator('[data-phase-tab][aria-selected="true"]');

const isTopmost = (target: import("@playwright/test").Locator) =>
	target.evaluate((node) => {
		const box = node.getBoundingClientRect();
		const hit = document.elementFromPoint(
			box.left + box.width / 2,
			box.top + box.height / 2,
		);
		return !!hit && (hit === node || node.contains(hit));
	});

async function expectHeaderPinned(
	page: import("@playwright/test").Page,
	drawer: import("@playwright/test").Locator,
) {
	const size = page.viewportSize();
	if (size) await page.setViewportSize({ width: size.width, height: 340 });
	const fill = await drawer.evaluate((node) => ({
		content: (node.querySelector(".node-inspector") as HTMLElement)
			.scrollHeight,
		drawer: node.clientHeight,
	}));
	expect(fill.content).toBeGreaterThanOrEqual(fill.drawer);
	await page.locator("main").evaluate((main) => {
		const split = main.querySelector("[data-build-graph-split]") as HTMLElement;
		const scroller =
			main.scrollHeight > main.clientHeight
				? main
				: (document.scrollingElement as HTMLElement);
		const top = Math.max(main.getBoundingClientRect().top, 0);
		scroller.scrollTop += split.getBoundingClientRect().top - top + 120;
	});
	const panel = drawer.locator(".build-graph-drawer-panel");
	await panel.evaluate((node) => {
		node.scrollTop = node.scrollHeight;
	});
	expect(
		await drawer.evaluate((node) => node.getBoundingClientRect().top >= 0),
	).toBe(true);
	expect(await isTopmost(drawer.locator("h2"))).toBe(true);
	expect(await isTopmost(drawer.locator("[data-inspector-close]"))).toBe(true);
	await page.locator("main").evaluate((main) => {
		main.scrollTop = 0;
		(document.scrollingElement as HTMLElement).scrollTop = 0;
	});
	if (size) await page.setViewportSize(size);
}

test("@r1 a building phase shows the stepper, Next line, and no pull request", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-build");
	await expect(page.locator("[data-phase-title]")).toHaveText(
		"Building blueprint phase",
	);
	const stages = page.locator("[data-phase-stepper] [data-stage]");
	await expect(stages).toHaveCount(6);
	const states = await stages.evaluateAll((nodes) =>
		nodes.map((node) => [
			node.getAttribute("data-stage"),
			node.getAttribute("data-state"),
		]),
	);
	expect(states).toEqual([
		["plan", "done"],
		["build", "current"],
		["verify", "pending"],
		["land", "pending"],
		["merge", "pending"],
		["close", "pending"],
	]);
	await expect(page.locator("[data-phase-next]")).toContainText(
		"Wait for the build to finish.",
	);
	await expect(page.locator("[data-phase-pr-badge]")).toHaveText(
		"No pull request yet",
	);
	await expect(page.locator("[data-phase-blockers]")).toHaveCount(0);
	await expect(page.locator("[data-phase-outcome]")).toHaveCount(0);
});

test("@r1 a draft phase marks the blocked stage and lists the blockers", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-draft");
	await expect(page.locator('[data-stage="build"]')).toHaveAttribute(
		"data-state",
		"blocked",
	);
	await expect(page.locator("[data-phase-pr-badge]")).toContainText("#12");
	await expect(page.locator("[data-pr-facts]")).toContainText(
		"Draft pull request",
	);
	await expect(page.locator("[data-phase-pr]")).toHaveAttribute(
		"data-pr-tone",
		"run",
	);
	await expect(page.locator("[data-merge-control]")).toHaveCount(0);
	await expect(page.locator("[data-phase-next]")).toContainText(
		"Fix the blockers.",
	);
	const blockers = page.locator("[data-phase-blockers]");
	await expect(blockers).toContainText("Draft PR blockers");
	await expect(blockers).toContainText("Unfinished work items");
	await blockers.locator("[data-blocker-overflow]").hover();
	await expect(page.locator("[data-peek]")).toContainText(
		"prerequisite phase not done: bp-planned",
	);
	const dot = (stage: string) =>
		page
			.locator(`[data-stage="${stage}"] .pc-node`)
			.evaluate((node) => getComputedStyle(node).backgroundColor);
	expect(await dot("build")).not.toBe(await dot("plan"));
});

test("@r1 a merged phase shows the merged badge and opens on Overview", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-merged");
	await expect(page.locator("[data-phase-pr-badge]")).toContainText("#14");
	await expect(page.locator("[data-pr-facts]")).toContainText(
		"Merged into main",
	);
	await expect(page.locator("[data-phase-pr]")).toHaveAttribute(
		"data-pr-tone",
		"done",
	);
	await expect(page.locator("[data-merge-control]")).toHaveCount(0);
	await expect(page.locator('[data-stage="close"]')).toHaveAttribute(
		"data-state",
		"current",
	);
	await expect(selectedTab(page)).toHaveAttribute("data-phase-tab", "build");
	await expect(page.locator("[data-phase-next]")).toContainText("Run close.");
});

test("@r1 a done phase shows its notes on Overview and what landed on Review", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-done");
	await expect(page.locator("[data-phase-state]")).toHaveText("done");
	await expect(page.locator("[data-phase-next]")).toHaveCount(0);
	await expect(page.locator("[data-phase-blockers]")).toHaveCount(0);
	const outcome = page.locator("[data-phase-outcome]");
	const deviations = outcome.locator('[data-outcome-list="deviations"]');
	await expect(deviations.locator("h2")).toHaveText("Worth knowing");
	await expect(deviations.locator("li")).toHaveCount(2);
	await expect(deviations).toContainText("Deviation two.");
	const deferred = outcome.locator('[data-outcome-list="deferred"]');
	await expect(deferred.locator("h2")).toHaveText("Left for later");
	await expect(deferred).toContainText("Deferred one.");
	await expect(page.locator("[data-phase-stepper] [data-stage]")).toHaveCount(
		6,
	);
	for (const stage of ["plan", "build", "verify", "land", "merge", "close"]) {
		await expect(page.locator(`[data-stage="${stage}"]`)).toHaveAttribute(
			"data-state",
			"done",
		);
	}
	await openTab(page, "review");
	await expect(page.locator("[data-outcome-landed]")).toContainText(
		"Blueprint pages landed.",
	);
});

test("@r2 the default tab follows the stage", async ({ page, request }) => {
	const expected: [string, string][] = [
		["bp-planned", "contract"],
		["bp-build", "build"],
		["bp-done", "build"],
		["bp-merged", "build"],
	];
	for (const [phase, tab] of expected) {
		await openPhase(page, request, phase);
		await expect(page.locator("[data-phase-tab]")).toHaveCount(4);
		await expect(selectedTab(page), phase).toHaveAttribute(
			"data-phase-tab",
			tab,
		);
	}
});

test("@r2 the Contract tab lists requirements with status, proof, and tasks", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-build");
	await openTab(page, "contract");
	const first = page.locator('[data-requirement="R1"]');
	await expect(first).toContainText("The stepper shows every stage.");
	await expect(first.locator("[data-requirement-status]")).toHaveText("built");
	await expect(first.locator("[data-requirement-proof]")).toHaveText(
		"Proof: Playwright checks the stepper., Tasks: bp-build-1",
	);
	const second = page.locator('[data-requirement="R2"]');
	await expect(second.locator("[data-requirement-status]")).toHaveText(
		"building",
	);
	await expect(second.locator("[data-requirement-proof]")).toContainText(
		"Tasks: bp-build-2",
	);
	await expect(page.locator("[data-contract-nongoals]")).toContainText(
		"No edits from the page.",
	);
	await expect(
		page.locator("[data-contract-diagrams] svg:not(.lucide)"),
	).toHaveCount(1);
	await expect(
		page.locator(
			'[data-contract-diagrams] [data-artifact-view="design/flow.mmd"] img',
		),
	).toBeVisible();
	await expect(
		page.locator('[data-artifact-button="design/page.html"]'),
	).toHaveText("page.html");
});

test("@r2 a done phase shows proven requirements", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-done");
	await openTab(page, "contract");
	for (const id of ["R1", "R2"]) {
		await expect(
			page.locator(`[data-requirement="${id}"] [data-requirement-status]`),
		).toHaveText("proven");
	}
});

test("@r2 the Plan tab shows the Implementation Plan", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-build");
	await openTab(page, "plan");
	const plan = page.locator("[data-tab-plan]");
	await expect(plan.locator("h2")).toHaveText("Implementation Plan");
	await expect(plan).toContainText("Touchpoints");
	await expect(plan).toContainText("seeds the store");
});

test("@r2 the task graph keeps its height and Stabilize opens the inspector", async ({
	page,
	request,
}) => {
	await page.setViewportSize({ width: 1280, height: 900 });
	await openPhase(page, request, "bp-build");
	const build = page.locator("[data-tab-build]");
	await expect(build.locator("[data-wave]")).toHaveCount(2);
	await expect(build.locator(".svelte-flow")).toBeVisible();
	const first = build.locator('[data-work-card="bp-build-1"]');
	const second = build.locator('[data-work-card="bp-build-2"]');
	await expect(first).toHaveAttribute("data-build-tone", "ok");
	await expect(second).toHaveAttribute("data-build-tone", "run");
	const summary = build.locator("[data-graph-node=stabilize]");
	await expect(summary).toBeVisible();
	const stage = build.locator("[data-build-canvas] .task-graph-stage");
	const canvasHeight = () =>
		stage.evaluate((node) => node.getBoundingClientRect().height);
	const fitted = await canvasHeight();
	expect(fitted).toBeLessThanOrEqual(720);
	await first.focus();
	await page.keyboard.press("Enter");
	const drawer = build.getByRole("complementary", { name: "Node inspector" });
	await expect(drawer).toContainText("bp-build-1");
	await expect(first).toHaveAttribute("aria-pressed", "true");
	const title = drawer.locator("h2");
	const closeButton = drawer.getByRole("button", { name: "Close" });
	await expect(title).toHaveText("Work bp-build-1");
	expect(await isTopmost(title)).toBe(true);
	expect(await isTopmost(closeButton)).toBe(true);
	await page.locator("main").evaluate((main) => {
		main.scrollTop = main.scrollHeight;
	});
	expect(await isTopmost(title)).toBe(true);
	expect(await isTopmost(closeButton)).toBe(true);
	await page.locator("main").evaluate((main) => {
		main.scrollTop = 0;
	});
	await drawer.locator("[data-inspector-tab=summary]").click();
	await expectHeaderPinned(page, drawer);
	await drawer.locator("[data-inspector-tab=attempts]").click();
	await expect(build.locator(".graph-signal")).toHaveCount(0);
	await expect(build).not.toContainText("·");
	await expect(
		build.locator("[data-build-canvas] .svelte-flow__controls"),
	).toBeVisible();
	const covered = await canvasHeight();
	expect(Math.abs(covered - fitted)).toBeLessThan(1);
	await expectNoHorizontalScroll(page);
	await drawer.getByRole("button", { name: "Close" }).click();
	await expect(drawer).toHaveCount(0);

	await summary.click();
	const view = build.locator("[data-stabilize-view]");
	await expect(view).toBeVisible();
	await expect(view.locator("[data-round-detail]")).toHaveAttribute(
		"data-round-detail",
		"2",
	);
	await expect(view.locator("[data-round-outcome-text]")).toHaveText("Stalled");
	await expect(view.locator('[data-fact="duration"]')).toHaveText("40s");
	await expect(view.locator(".stabilize-view")).toHaveAttribute(
		"data-layout",
		"stacked",
	);
	await expectNoHorizontalScroll(page);

	const dialog = page.locator('[data-detail="stabilize"]');
	await build.locator("[data-stabilize-expand]").click();
	await expect(dialog).toBeVisible();
	await expect(dialog.locator(".stabilize-view")).toHaveAttribute(
		"data-layout",
		"split",
	);
	const failingCell = dialog
		.locator('.stabilize-cell[data-state="failing"]')
		.first();
	expect(
		await failingCell.evaluate(
			(node) => getComputedStyle(node).backgroundColor,
		),
	).not.toBe("rgba(0, 0, 0, 0)");
	await expectNoHorizontalScroll(page);
	await dialog.locator("[data-stabilize-back]").click();
	await expect(dialog).toHaveCount(0);
	await expect(view).toBeVisible();

	await view.locator('[data-round-column="1"] button').click();
	await expect(view.locator("[data-round-detail]")).toHaveAttribute(
		"data-round-detail",
		"1",
	);
	await expect(view.locator("[data-round-outcome-text]")).toHaveText("Partial");
	await expect(view.locator('[data-fact="duration"]')).toHaveText("1m 30s");
	await expect(view.locator('[data-round-column="1"] button')).toHaveAttribute(
		"aria-pressed",
		"true",
	);

	await view.locator('[data-inspector-target="stabilize:lane:1:core"]').click();
	await expect(build.locator("[data-inspector-kind]")).toHaveAttribute(
		"data-inspector-kind",
		"lane",
	);
	await expect(drawer.locator("h2")).toHaveText("core");
	await expect(drawer.locator('[data-inspector-field="Model"]')).toContainText(
		"Not recorded",
	);
	await expect(drawer.locator('[data-inspector-field="Status"]')).toContainText(
		"Recorded",
	);
	await drawer.getByRole("button", { name: "Back" }).click();

	await view.locator('[data-cell="1:tests"]').click();
	await expect(build.locator("[data-inspector-kind]")).toHaveAttribute(
		"data-inspector-kind",
		"check",
	);
	await expect(drawer.locator('[data-inspector-field="Check"]')).toContainText(
		"tests",
	);
	await expect(drawer.locator('[data-inspector-field="Round"]')).toContainText(
		"1",
	);
	await expect(drawer.locator('[data-inspector-field="State"]')).toContainText(
		"Failing",
	);
	await expect(drawer.locator('[data-inspector-field="Result"]')).toContainText(
		"fail",
	);
	await expect(drawer.locator('[data-history="Before round 1"]')).toContainText(
		"fail",
	);
	await expect(drawer.locator('[data-history="After round 1"]')).toContainText(
		"fail",
	);
	await expect(drawer.locator('[data-history="After round 2"]')).toContainText(
		"pass",
	);
	await expectHeaderPinned(page, drawer);
	await expectNoHorizontalScroll(page);

	await drawer.getByRole("button", { name: "Back" }).click();
	await expect(view).toBeVisible();
	await page.setViewportSize({ width: 390, height: 900 });
	await expect(view.locator(".stabilize-view")).toHaveAttribute(
		"data-layout",
		"stacked",
	);
	await expectNoHorizontalScroll(page);
	await build.locator("[data-stabilize-expand]").click();
	await expect(dialog).toBeVisible();
	await expect(dialog.locator(".stabilize-view")).toHaveAttribute(
		"data-layout",
		"stacked",
	);
	await expectNoHorizontalScroll(page);
	await dialog.locator("[data-stabilize-back]").click();
	await expect(dialog).toHaveCount(0);
	await expect(view).toBeVisible();
	const lanes = view.locator("[data-round-lanes-scroll]");
	await lanes.scrollIntoViewIfNeeded();
	await lanes.evaluate((node) => {
		node.scrollLeft = node.scrollWidth;
	});
	const costHeader = lanes.locator("th", { hasText: "Cost" });
	const reach = await lanes.evaluate((node) => {
		const cost = [...node.querySelectorAll("th")].at(-1) as HTMLElement;
		return {
			panel: node.getBoundingClientRect().right,
			cost: cost.getBoundingClientRect().right,
		};
	});
	expect(reach.cost).toBeLessThanOrEqual(reach.panel + 0.5);
	await expect(costHeader).toHaveText("Cost");
	expect(await isTopmost(costHeader)).toBe(true);
	await drawer.getByRole("button", { name: "Close" }).click();
	await expect(drawer).toHaveCount(0);
	await expect(summary).toBeVisible();
	await first.focus();
	await page.keyboard.press("Enter");
	await expect(drawer).toContainText("bp-build-1");
	await drawer.locator("[data-inspector-tab=summary]").click();
	await expectHeaderPinned(page, drawer);
	await expectNoHorizontalScroll(page);
});

test("@r2 the Review tab opens the stored proof receipt without horizontal scroll", async ({
	page,
	request,
}) => {
	await page.setViewportSize({ width: 390, height: 800 });
	await openPhase(page, request, "bp-merged");
	await openTab(page, "review");
	const receipt = page.locator("[data-gate-receipt]");
	await expect(receipt).not.toHaveAttribute("open", "");
	await receipt.locator(":scope > summary").click();
	await expect(page.locator("[data-packet-meta]")).toContainText("claims");
	await expect(page.locator("[data-packet-meta]")).toContainText("base main");
	const titles = await page
		.locator("[data-receipt-section] > summary")
		.allTextContents();
	expect(titles).toEqual([
		"Summary",
		"Verified (Block)",
		"Surface (Human Eyes)",
		"Advisory",
		"Diff",
	]);
	await expect(page.locator("[data-packet-empty]")).toHaveCount(0);
	await receipt.locator('[data-receipt-section="Diff"] > summary').click();
	const overflow = await page.evaluate(
		() =>
			document.documentElement.scrollWidth -
			document.documentElement.clientWidth,
	);
	expect(overflow).toBeLessThanOrEqual(0);
});

test("@r2 the Review tab says when no proof packet exists", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-draft");
	await openTab(page, "review");
	await page.locator("[data-gate-receipt] > summary").click();
	await expect(page.locator("[data-packet-empty]")).toHaveText(
		"No proof packet yet.",
	);
});

test("@r2 the Build tab of a planned phase says that no wave exists", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-planned");
	await openTab(page, "build");
	await expect(page.locator("[data-build-empty]")).toHaveText("No waves yet.");
});

for (const theme of ["light", "dark"] as Theme[]) {
	test(`@r5 a mermaid block in the plan renders an svg in the ${theme} theme`, async ({
		page,
		request,
	}) => {
		await useTheme(page, theme);
		await openPhase(page, request, "bp-build");
		await openTab(page, "plan");
		const diagram = page.locator(`[data-tab-plan] [data-diagram="${theme}"]`);
		await expect(diagram.locator("svg")).toBeVisible();
		await expect(
			page.locator("[data-tab-plan] pre[data-mermaid]"),
		).toBeHidden();
		await openTab(page, "contract");
		const contract = page.locator("[data-contract-diagrams]");
		await expect(contract.locator(`[data-diagram="${theme}"] svg`)).toHaveCount(
			1,
		);
		await expect(
			contract.locator(
				`[data-artifact-view="design/flow.mmd"] img[data-diagram="${theme}"]`,
			),
		).toBeVisible();
	});
}

test("@r5 switching the theme redraws a pinned diagram artifact", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-build");
	await openTab(page, "contract");
	const pinned = page.locator('[data-artifact-view="design/flow.mmd"] img');
	await expect(pinned).toHaveAttribute("data-diagram", "light");
	const before = await pinned.getAttribute("src");
	await page.locator(".theme-switch").click();
	await expect(pinned).toHaveAttribute("data-diagram", "dark");
	expect(await pinned.getAttribute("src")).not.toBe(before);
});

test("@r5 switching the theme redraws the diagram", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-build");
	await openTab(page, "plan");
	await expect(
		page.locator('[data-tab-plan] [data-diagram="light"] svg'),
	).toBeVisible();
	await page.locator(".theme-switch").click();
	await expect(
		page.locator('[data-tab-plan] [data-diagram="dark"] svg'),
	).toBeVisible();
});

test("@r8 a phase without a blueprint shows three read-only sections and no tabs", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-legacy");
	const sections = page.locator("[data-phase-section]");
	await expect(sections).toHaveCount(3);
	await expect(sections.locator("summary")).toHaveText([
		"Phase",
		"Specification",
		"Design",
	]);
	await expect(page.locator('[data-phase-section="phase"]')).toContainText(
		"E2E Problem.",
	);
	await expect(page.locator("[data-phase-tabs]")).toHaveCount(0);
	await expect(page.locator("[data-phase-tab]")).toHaveCount(0);
	await expect(page.locator("[data-requirement-status]")).toHaveCount(0);
	await expect(page.locator("[data-phase-stepper]")).toHaveCount(0);
});
