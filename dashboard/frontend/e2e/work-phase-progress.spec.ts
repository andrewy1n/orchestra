import { expect, type Page, test } from "@playwright/test";
import type {
	HubItem,
	HubResponse,
	IdeasResponse,
	NeedsResponse,
	PhaseResponse,
	Progress,
} from "../src/api-types.js";

const progress: Progress = {
	weight: "light",
	current: "execute",
	reason: "Waiting for review evidence",
	available: true,
	stages: [
		{ id: "tasks", state: "done" },
		{ id: "execute", state: "current" },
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
	labels: [],
	idea_kind: "",
	step: "execute",
	progress,
};
const waiting: HubItem = {
	...first,
	subject: "waiting",
	title: "Waiting phase",
	effort: "other-effort",
	href: "#/phase/other-effort/waiting",
	area: "",
	area_title: "",
	running: false,
	reason: "Updated a minute ago",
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
	open_ideas: [],
	generated_at: "2026-01-01T00:00:00+00:00",
};

async function openWork(page: Page, data: HubResponse = hub) {
	await page.route("**/api/hub", (route) => route.fulfill({ json: data }));
	await page.goto("/#/");
}

test("@r1 human sign-off precedes phases and clears when signed", async ({
	page,
}) => {
	const need: HubItem = {
		...first,
		kind: "needs",
		subject: "rec-signoff",
		title: "Sign the dashboard review",
		href: "#/needs/e2e-alpha/rec-signoff",
		progress: null,
	};
	const detail: NeedsResponse = {
		item: {
			kind: "unsigned-check",
			id: need.subject,
			subject: "dashboard-review",
			text: need.title,
			record_type: "tuner:check-run",
			body: "",
			task_id: "",
			phase: first.subject,
			requirement: "",
			status: "open",
			next: "",
			result: "pass",
			revision: "example",
			approval: {
				confirm_choices: [
					{ action: "sign", label: "Sign", note_required: false },
				],
			},
		},
	};
	let signed = false;
	await page.route("**/api/hub", (route) =>
		route.fulfill({ json: { ...hub, needs_you: signed ? [] : [need] } }),
	);
	await page.route("**/api/needs?**", (route) =>
		route.fulfill({ json: detail }),
	);
	await page.route("**/api/needs", (route) => {
		expect(route.request().postData()).toContain('"action":"sign"');
		signed = true;
		return route.fulfill({ json: { ok: true } });
	});
	await page.goto("/#/");
	const sections = page.locator(
		"[data-hub] :is([data-active-phases], [data-panel='needs-you'])",
	);
	await expect(sections).toHaveCount(2);
	await expect(sections.first()).toHaveAttribute("data-panel", "needs-you");
	await sections.first().getByRole("link").first().click();
	await expect(page).toHaveURL(/#\/needs\/e2e-alpha\/rec-signoff$/);
	await page.getByRole("button", { name: "Sign", exact: true }).click();
	await page.locator("[data-confirm-submit]").click();
	await expect(page.locator("[data-panel='needs-you']")).toHaveCount(0);
	expect(signed).toBe(true);
});

test("@r2 groups phases under area and effort headings", async ({ page }) => {
	await openWork(page);
	await expect(page.getByRole("heading", { name: "Test area" })).toBeVisible();
	await expect(
		page.getByRole("heading", { name: "Unassigned", exact: true }),
	).toBeVisible();
	for (const effort of [first.effort, waiting.effort]) {
		await expect(
			page.getByRole("heading", { name: effort, exact: true }),
		).toBeVisible();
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

test("@r6 gives requirements their own bar and zero state", async ({
	page,
}) => {
	await openWork(page);
	const rows = page.locator("[data-phase-card] [data-requirements]");
	await expect(rows.first().getByRole("progressbar")).toHaveAttribute(
		"aria-valuenow",
		"1",
	);
	await expect(rows.first().getByRole("progressbar")).toHaveAttribute(
		"aria-valuemax",
		"2",
	);
	await expect(rows.first()).toContainText("1 of 2 proven");
	await expect(rows.last()).toContainText("No requirements yet");
});

test("@r7 expands additional blockers inline and shows repair use", async ({
	page,
}) => {
	await openWork(page);
	const card = page.locator("[data-phase-card]").first();
	await expect(
		card.getByText("Review evidence is missing", { exact: true }),
	).toBeVisible();
	await expect(card.getByText("1 of 3 fix tasks used")).toBeVisible();
	await card.getByText("2 more blockers").click();
	await expect(card.getByText("Human confirmation is pending")).toBeVisible();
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
			const ideas: IdeasResponse = {
				areas: [{ subject: "e2e-area", title: "E2E area" }],
				ideas: [
					{
						id: "rec-idea",
						subject: "pilot",
						text: "Package the dashboard",
						kind: "deliver",
						labels: [],
						area: "e2e-area",
						effort: "",
					},
				],
			};
			await page.route("**/api/ideas", (route) =>
				route.fulfill({ json: ideas }),
			);
			await page.route("**/api/hub", (route) =>
				route.fulfill({
					json: {
						...hub,
						active_phases: [first, { ...waiting, title: first.title }],
					},
				}),
			);
			await page.route("**/api/phase?**", async (route) => {
				const request = new URL(route.request().url());
				if (request.searchParams.get("effort") !== waiting.effort) {
					const upstream = await route.fetch();
					const result: PhaseResponse = await upstream.json();
					await route.fulfill({
						response: upstream,
						json: { ...result, progress },
					});
					return;
				}
				request.searchParams.set("effort", first.effort);
				request.searchParams.set("phase", first.subject);
				const upstream = await route.fetch({ url: request.toString() });
				const result: PhaseResponse = await upstream.json();
				await route.fulfill({
					response: upstream,
					json: {
						...result,
						detail: {
							...result.detail,
							title: "Other effort phase",
							effort: waiting.effort,
							subject: waiting.subject,
						},
						progress: waiting.progress,
					},
				});
			});
			await page.goto("/#/ideas");
			await expect(page.getByText("Package the dashboard")).toBeVisible();
			await page.screenshot({ path: info.outputPath("ideas.png") });
			await page.getByRole("link", { name: "E2E area", exact: true }).click();
			await page.getByRole("button", { name: /e2e-alpha/ }).click();
			await page
				.getByRole("button", { name: "E2E phase", exact: true })
				.click();
			await page.getByRole("link", { name: "Open phase" }).click();
			await expect(page).toHaveURL(/#\/phase\/e2e-alpha\/e2e-phase$/);
			const detailProgress = page.locator(
				"[data-phase-page] [data-phase-progress]",
			);
			await expect(detailProgress).toBeVisible();
			const previous = await detailProgress.textContent();
			await expect(page.locator("[data-phase-next]")).toBeVisible();
			await page.screenshot({ path: info.outputPath("phase.png") });
			await page.getByRole("link", { name: "Work", exact: true }).click();
			const workProgress = page.locator(
				'[data-work-effort="e2e-alpha"] [data-phase-progress]',
			);
			await expect(workProgress).toHaveText(previous ?? "", {
				useInnerText: false,
			});
			expect(
				await page.evaluate(() => document.documentElement.scrollWidth),
			).toBeLessThanOrEqual(width);
			await page.screenshot({ path: info.outputPath("work.png") });
			await page
				.locator('[data-work-effort="other-effort"]')
				.getByRole("link", { name: first.title })
				.click();
			await expect(page).toHaveURL(/#\/phase\/other-effort\/waiting$/);
			await expect(
				page.getByRole("heading", { name: "Other effort phase", exact: true }),
			).toBeVisible();
		});
	}
}

test("@r10 phase navigation retains tasks, requirements, and evidence", async ({
	page,
}) => {
	await page.goto("/#/phase/e2e-alpha/e2e-phase");
	await page.getByRole("tab", { name: "Evidence", exact: false }).click();
	await expect(page.locator("[data-evidence-board]")).toBeVisible();
	await page.locator("[data-evidence-req]").first().click();
	await expect(page).toHaveURL(/#\/requirement\/e2e-alpha\/e2e-phase\//);
	await page.getByRole("button", { name: "Back", exact: true }).click();
	await page.getByRole("tab", { name: "tasks", exact: true }).click();
	await expect(page.locator("[data-task-board]")).toBeVisible();
});

test("@review-r9 Phase Detail shows a single task count and keeps its next action", async ({
	page,
}) => {
	await page.goto("/#/phase/e2e-alpha/e2e-phase");
	const detail = page.locator("[data-phase-page]");
	await expect(
		detail.locator("[data-phase-progress] [data-tasks]"),
	).toContainText("0 done");
	await expect(detail.getByText("0/3 tasks", { exact: true })).toHaveCount(0);
	await expect(detail.locator("[data-phase-next]")).toBeVisible();
	await expect(detail.locator("[data-phase-req='R1']")).toBeVisible();
});
