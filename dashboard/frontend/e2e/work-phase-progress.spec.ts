import { expect, type Page, test } from "@playwright/test";
import type {
	HubItem,
	HubResponse,
	NeedsYouItem,
	PhaseResponse,
	Progress,
} from "../src/api-types.js";
import { expectNoHorizontalScroll } from "./blueprint-support.ts";
import { waitForPage } from "./loaded.ts";

const progress: Progress = {
	weight: "light",
	current: "build",
	reason: "Waiting for review evidence",
	available: true,
	stages: [
		{ id: "plan", state: "done" },
		{ id: "build", state: "current" },
		{ id: "verify", state: "blocked" },
		{ id: "land", state: "pending" },
	],
	tasks: {
		total: 3,
		done: 1,
		running: 1,
		remaining: 1,
		wave: 2,
		label: "1 of 3 done",
	},
	requirements: { total: 2, proven: 1, label: "1 of 2 proven" },
	repairs: { used: 1, limit: 3, label: "1 of 3 fix tasks used" },
	blockers: {
		shown: ["Review evidence is missing", "One task is unfinished"],
		more: 1,
		text: "Review evidence is missing +1 more",
		items: [
			"Review evidence is missing",
			"One task is unfinished",
			"Human confirmation is pending",
		],
	},
};

const first: HubItem = {
	kind: "phase",
	effort: "e2e-alpha",
	subject: "e2e-phase",
	title: "E2E phase",
	reason: "Running now",
	running: true,
	href: "#/phase/e2e-alpha/e2e-phase",
	updated_at: null,
	area: "test",
	area_title: "Test area",
	effort_kind: "deliver",
	step: "build",
	progress,
	preview: {
		goal: "Keep the walkthrough honest.",
		phases_done: 1,
		phases_total: 3,
		problem: "Cards hide their detail. It is one page away.",
		requirements: [
			{ id: "R1", text: "Cards show stages.", met: true },
			{ id: "R2", text: "Cards show tasks.", met: false },
		],
		tasks: ["done", "running", "waiting"].map((status) => ({
			subject: `${status}-task`,
			title: `The ${status} task`,
			status,
			wave: 1,
			model: "",
			attempts: 0,
			running_since: null,
		})),
	},
};
const waiting: HubItem = {
	...first,
	subject: "waiting",
	title: "Waiting phase",
	effort: "other-effort",
	href: "#/phase/other-effort/waiting",
	area: "",
	area_title: "Unassigned",
	running: false,
	reason: "Updated a minute ago",
	preview: { ...first.preview, requirements: [], tasks: [] },
	progress: {
		...progress,
		current: "verify",
		tasks: {
			total: 0,
			done: 0,
			running: 0,
			remaining: 0,
			wave: null,
			label: "no tasks yet",
		},
		requirements: { total: 0, proven: 0, label: "no requirements" },
	},
};
const hub: HubResponse = {
	work_next: [],
	needs_you: [],
	active_phases: [first, waiting],
	milestone_deliveries: [],
	planned_milestones: [],
	generated_at: "2026-01-01T00:00:00+00:00",
	sync_error: "",
};

async function openWork(page: Page, data: HubResponse = hub) {
	await page.route("**/api/hub", (route) => route.fulfill({ json: data }));
	await page.goto("/#/");
}

function workPhaseCard(page: Page, effort: string, subject: string) {
	return page.locator("[data-phase-card]").filter({
		has: page.locator(`a[data-title][href="#/phase/${effort}/${subject}"]`),
	});
}

test("@r1 needs you follows phases, copies a prompt, and links to its target", async ({
	context,
	page,
}) => {
	await context.grantPermissions(["clipboard-read", "clipboard-write"]);
	const need: NeedsYouItem = {
		kind: "pr-awaiting-merge",
		id: "pr-awaiting-merge:e2e-phase",
		effort: first.effort,
		phase: first.subject,
		title: "Merge PR #7: E2E phase",
		text: "PR #7 is open and waits for a merge.",
		prompt: "Merge PR #7. Then run `close e2e-phase`.",
		href: first.href,
		updated_at: null,
	};
	await openWork(page, { ...hub, needs_you: [need] });
	const sections = page.locator(
		"[data-hub] :is([data-active-phases], [data-panel='needs-you'])",
	);
	await expect(sections).toHaveCount(2);
	await expect(sections.last()).toHaveAttribute("data-panel", "needs-you");
	const copy = sections.last().locator("[data-copy-prompt]");
	await expect(copy).toHaveText("Copy prompt");
	await copy.click();
	await expect(copy).toHaveText("Copied");
	expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
		need.prompt,
	);
	await sections.last().getByRole("link").click();
	await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
});

test("@r2 each card names its area and effort", async ({ page }) => {
	await openWork(page);
	for (const phase of [first, waiting]) {
		const card = page
			.locator("[data-phase-card]")
			.filter({ hasText: phase.title });
		await expect(card.locator("[data-area]")).toHaveText(phase.area_title);
		await expect(card.locator("[data-effort]")).toHaveText(phase.effort);
	}
});

test("@r3 running means task activity while waiting phases stay visible", async ({
	page,
}) => {
	await openWork(page);
	const running = page
		.locator("[data-phase-card]")
		.filter({ hasText: first.title });
	const idle = page
		.locator("[data-phase-card]")
		.filter({ hasText: waiting.title });
	await expect(
		running.getByText("Running", { exact: true }).first(),
	).toBeVisible();
	await expect(idle).toBeVisible();
	await expect(idle.getByText("Running", { exact: true })).toHaveCount(0);
});

test("@r4 renders the applicable Score rail stages and their states", async ({
	page,
}) => {
	await openWork(page);
	const score = page
		.locator("[data-phase-card]")
		.filter({ hasText: first.title })
		.getByRole("list", { name: "Phase stages" });
	for (const stage of progress.stages) {
		await expect(score.locator(`[data-stage="${stage.id}"]`)).toHaveAttribute(
			"data-state",
			stage.state,
		);
	}
	await expect(score.locator("[data-stage]")).toHaveCount(
		progress.stages.length,
	);
});

test("@r5 displays completed, running and remaining tasks with a zero state", async ({
	page,
}) => {
	await openWork(page);
	const rows = page.locator("[data-phase-card] [data-tasks]");
	await expect(rows.first()).toContainText("1 done");
	await expect(rows.first()).toContainText("1 running");
	await expect(rows.first()).toContainText("1 remaining");
	await expect(rows.first().locator("[data-segment]")).toHaveCount(3);
	await expect(rows.last()).toContainText("No tasks yet");
});

test("@r6 counts requirements in a ring with a list and a zero state", async ({
	page,
}) => {
	await openWork(page);
	const rows = page.locator("[data-phase-card] [data-requirements]");
	await rows
		.first()
		.getByRole("button", { name: "1 of 2 requirements met" })
		.click();
	await expect(page.locator("[data-peek] li")).toHaveText([
		/Cards show stages\./,
		/Cards show tasks\./,
	]);
	await expect(rows.last()).toContainText("No requirements yet");
});

test("@r7 lists every blocker on demand and shows repair use", async ({
	page,
}) => {
	await openWork(page);
	const card = page.locator("[data-phase-card]").first();
	await expect(card.locator("[data-gate]")).toHaveText(
		"Review evidence is missing",
	);
	await expect(card.getByText("1 of 3 fix tasks used")).toBeVisible();
	await card.getByRole("button", { name: "Blocked", exact: true }).click();
	await expect(page.locator("[data-peek] li")).toHaveText(
		progress.blockers.items,
	);
});

test("panels open on hover and by keyboard, and Escape closes them", async ({
	page,
}) => {
	await openWork(page);
	const card = page.locator("[data-phase-card]").first();
	const panel = page.locator("[data-peek]");

	await card.locator("a[data-title]").hover();
	await expect(panel).toContainText("Cards hide their detail.");
	await page.mouse.move(0, 0);
	await expect(panel).toHaveCount(0);

	await card.locator('[data-stage="build"] button').hover();
	await expect(panel).toContainText(progress.reason);
	await page.mouse.move(0, 0);
	await expect(panel).toHaveCount(0);

	const segment = card.getByRole("button", {
		name: "The running task: Running",
	});
	await segment.focus();
	await page.keyboard.press("Enter");
	await expect(panel).toContainText("Wave 1");
	await page.keyboard.press("Escape");
	await expect(panel).toHaveCount(0);
	await expect(segment).toBeFocused();

	await page.keyboard.press("Enter");
	await expect(panel).toHaveCount(1);
	await expect(segment).toBeFocused();
	await page.keyboard.press("Tab");
	await expect(panel).toHaveCount(0);
	await expect(
		card.getByRole("button", { name: "The waiting task: Not started" }),
	).toBeFocused();
});

test.describe("touch", () => {
	test.use({
		hasTouch: true,
		isMobile: true,
		viewport: { width: 390, height: 844 },
	});

	test("a tap opens a panel inside the screen and a second tap closes it", async ({
		page,
	}) => {
		await openWork(page);
		const effort = page.locator("[data-phase-card] [data-effort]").first();
		const panel = page.locator("[data-peek]");
		await effort.tap();
		await expect(panel).toContainText("1 of 3 phases done");
		const box = await panel.boundingBox();
		expect(box?.x ?? -1).toBeGreaterThanOrEqual(0);
		expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
		await effort.tap();
		await expect(panel).toHaveCount(0);
	});

	test("the Needs you panel opens inside a narrow screen", async ({ page }) => {
		await openWork(page, {
			...hub,
			needs_you: [
				{
					kind: "blueprint-review",
					id: "blueprint-review:walkthrough",
					effort: first.effort,
					phase: "",
					title: "Review the blueprint: Walkthrough",
					text: "A walkthrough lands without a manual step.",
					prompt: "Run `plan walkthrough`.",
					href: first.href,
					updated_at: null,
				},
			],
		});
		await page.getByRole("button", { name: "Details" }).tap();
		const box = await page.locator("[data-peek]").boundingBox();
		expect(box?.x ?? -1).toBeGreaterThanOrEqual(0);
		expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
	});
});

test("Work summarizes draft checks and reveals their full details on demand", async ({
	page,
}) => {
	const checks = [
		"Check current revision for tests",
		"Get approval on the current revision",
	];
	const independent = "human gate: confirm rollout";
	await openWork(page, {
		...hub,
		active_phases: [
			{
				...first,
				progress: {
					...progress,
					reason: independent,
					blockers: {
						shown: checks,
						more: 1,
						text: checks.join("; "),
						items: [...checks, independent],
					},
				},
			},
		],
		needs_you: [
			{
				kind: "draft-pr-blockers",
				id: "draft-pr-blockers:e2e-phase",
				effort: first.effort,
				phase: first.subject,
				title: "Unblock draft PR #12",
				text: checks.join("; "),
				details: checks,
				prompt: "Rerun deliver for e2e-phase.",
				href: first.href,
				updated_at: null,
			},
		],
	});
	const attention = page.locator('[data-panel="needs-you"]');
	await expect(
		attention.getByText("2 gate checks need attention."),
	).toBeVisible();
	await expect(page.getByText(checks[0], { exact: true })).toBeHidden();
	const gate = page.locator("[data-phase-card]").first().locator("[data-gate]");
	await expect(gate.getByText(independent)).toBeVisible();
	await attention.getByRole("button", { name: "What blocks it" }).click();
	for (const check of checks)
		await expect(
			page.locator("[data-peek]").getByText(check, { exact: true }),
		).toBeVisible();
	await expect(
		attention.getByRole("button", { name: "Copy prompt" }),
	).toBeVisible();
	for (const check of checks)
		await expect(gate.getByText(check, { exact: true })).toHaveCount(0);
});

test("@r11 distinguishes empty Work, a failed read, and unavailable phase progress", async ({
	page,
}) => {
	await openWork(page, { ...hub, active_phases: [] });
	await expect(page.getByText("No active phases.")).toBeVisible();
	await page.unroute("**/api/hub");
	await page.route("**/api/hub", (route) =>
		route.fulfill({ status: 503, json: { error: "Work read unavailable" } }),
	);
	await page.reload();
	await expect(page.getByRole("alert")).toContainText("Work unavailable.");
	await page.unroute("**/api/hub");
	await openWork(page, {
		...hub,
		active_phases: [{ ...first, progress: null }],
	});
	await page.reload();
	await expect(page.getByText("Phase progress is unavailable.")).toBeVisible();
	await expect(page.getByRole("link", { name: first.title })).toBeVisible();
});

for (const width of [390, 1280]) {
	for (const theme of ["light", "dark"]) {
		test(`@r8 milestone drill-in paths at ${width}px in ${theme}`, async ({
			page,
		}, info) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => window.localStorage.setItem("theme", value),
				theme,
			);
			await page.goto("/#/ideas");
			await expect(page.getByText("Package the dashboard")).toBeVisible();
			await page.screenshot({ path: info.outputPath("ideas.png") });
			await page.goto("/#/area/e2e-area");
			await page
				.locator('[data-explorer-effort="e2e-alpha"] [data-stop="e2e-phase"] a')
				.click();
			await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
			await expect(
				page.locator("[data-phase-page] [data-phase-stepper]"),
			).toBeVisible();
			await expect(page.locator("[data-phase-next]")).toBeVisible();
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
			await page.screenshot({ path: info.outputPath("phase.png") });
			await page.locator('.side-tab[data-tab="work"]').click();
			await expect(
				workPhaseCard(page, "e2e-alpha", "e2e-phase").locator(
					"[data-phase-progress]",
				),
			).toBeVisible();
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
			await page.screenshot({ path: info.outputPath("work.png") });
			for (const [effort, subject] of [
				["e2e-alpha", "e2e-phase"],
				["e2e-beta", "e2e-beta-phase"],
			]) {
				await page.locator('.side-tab[data-tab="work"]').click();
				const response = page.waitForResponse((candidate) => {
					const url = new URL(candidate.url());
					return (
						url.pathname === "/api/phase" &&
						url.searchParams.get("effort") === effort &&
						url.searchParams.get("phase") === subject
					);
				});
				await workPhaseCard(page, effort, subject)
					.getByRole("link", { name: first.title, exact: true })
					.click();
				await expect(page).toHaveURL(`/#/phase/${effort}/${subject}`);
				const result = await response;
				expect(result.ok()).toBe(true);
				const payload: PhaseResponse = await result.json();
				expect(payload.detail).toMatchObject({ effort, subject });
				await expect(page.locator("[data-phase-title]")).toHaveText(
					first.title,
				);
			}
		});
	}
}

test("@r10 phase page shows the stepper, PR badge, Next line, and tabs", async ({
	page,
}) => {
	await page.goto("/#/phase/e2e-alpha/e2e-phase");
	await waitForPage(page, "phase");
	const stages = page.locator("[data-phase-page] [data-stage]");
	await expect(stages).toHaveCount(6);
	await expect(stages.nth(1)).toHaveAttribute("data-state", "current");
	await expect(page.locator("[data-phase-pr]")).toContainText(
		"No pull request yet",
	);
	await expect(page.locator("[data-phase-next]")).toBeVisible();
	await expect(page.locator("[data-phase-tab]")).toHaveCount(4);
	await expect(
		page.locator('[data-phase-tab][aria-selected="true"]'),
	).toHaveAttribute("data-phase-tab", "build");
});

test("@r8 a phase without a blueprint shows three sections and no tabs", async ({
	page,
}) => {
	await page.goto("/#/phase/e2e-alpha/e2e-chain");
	await waitForPage(page, "phase");
	const sections = page.locator("[data-phase-page] [data-phase-section]");
	await expect(sections).toHaveCount(3);
	await expect(page.locator("[data-phase-tabs]")).toHaveCount(0);
	await expect(page.locator("[data-phase-stepper]")).toHaveCount(0);
});

test("@r9 a retired requirement link opens the phase page", async ({
	page,
}) => {
	await page.goto("/#/requirement/e2e-alpha/e2e-phase/R1");
	await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
	await expect(page.locator("[data-phase-page] [data-phase-tab]")).toHaveCount(
		4,
	);
});

for (const width of [390, 1280]) {
	for (const theme of ["light", "dark"]) {
		test(`@r10 the phase page has no horizontal scroll at ${width}px in ${theme}`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => window.localStorage.setItem("theme", value),
				theme,
			);
			for (const phase of ["e2e-phase", "e2e-chain"]) {
				await page.goto(`/#/phase/e2e-alpha/${phase}`);
				await waitForPage(page, "phase");
				await expect(page.locator("[data-phase-title]")).toBeVisible();
				const sizes = await page.evaluate(() => ({
					scroll: document.documentElement.scrollWidth,
					client: document.documentElement.clientWidth,
				}));
				expect(sizes.scroll, phase).toBeLessThanOrEqual(sizes.client);
			}
		});
	}
}

test("the seeded Work screen shows a milestone delivery and a planned milestone", async ({
	page,
}) => {
	for (const width of [390, 1280]) {
		await page.setViewportSize({ width, height: 900 });
		await page.goto("/#/");
		const delivery = page.locator('[data-milestone="checkout-rebuild"]');
		await expect(delivery).toHaveAttribute("data-state", "running");
		await expect(delivery).toContainText("1 of 3 phases done");
		await expect(delivery.locator("[data-phase-card]")).toHaveCount(1);
		const planned = page.locator('[data-planned-milestone="saved-carts"]');
		await expect(planned).toContainText("1 of 2 plans ready");
		await expectNoHorizontalScroll(page);
	}
});
