// @vitest-environment jsdom
/**
 * Milestone-grouped Phases block acceptance cases.
 *
 * R1: milestones present → Phases block groups phases.
 * R2: milestone headers show title/subject, state, and done/total.
 * R4: no milestones → phases list flat as rows.
 * R9: a phase row links to the phase page.
 * R10: phase rows show title (else subject) and done/total.
 *
 * Source wiring always asserts. DOM mounts when the Svelte vitest plugin
 * is loaded (npm run from dashboard/frontend); otherwise helpers cover scoping.
 */

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MilestoneRow, TaskRow } from "./api-types";
import { appSource } from "./appSource";
import { effortHref, milestoneHref, phaseHref } from "./detail";
import { groupPhasesByMilestone } from "./milestones";
import { mountApp } from "./testing/mountApp";
import type { DeepPartial, EffortView, PhaseRow, Snapshot } from "./types";

const here = path.dirname(fileURLToPath(import.meta.url));

const cssSource = readFileSync(path.join(here, "app.css"), "utf8");

let mounted: ReturnType<typeof mount> | undefined;

function resetDocument() {
	if (mounted) {
		unmount(mounted);
		mounted = undefined;
	}
	document.body.innerHTML = "";
}

beforeEach(() => {
	resetDocument();
	window.location.hash = "";
	vi.useFakeTimers();
});

afterEach(() => {
	resetDocument();
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

function phase(
	partial: Partial<PhaseRow> & Pick<PhaseRow, "subject">,
): PhaseRow {
	return {
		title: partial.subject,
		ordinal: 0,
		state: "planned",
		done: 0,
		total: 0,
		...partial,
	} as PhaseRow;
}

function milestone(
	partial: Partial<MilestoneRow> & Pick<MilestoneRow, "subject">,
): MilestoneRow {
	return {
		title: partial.subject,
		ordinal: 0,
		state: "planned",
		done: 0,
		total: 0,
		...partial,
	} as MilestoneRow;
}

function task(
	partial: Partial<TaskRow> & Pick<TaskRow, "id" | "phase">,
): TaskRow {
	return {
		subject: partial.id,
		title: partial.id,
		status: "ready",
		...partial,
	} as TaskRow;
}

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
		goal: "",
		kind: "deliver",
		finished: false,
		phases: [],
		tasks: [],
		needs_you: [],
		...partial,
	} as EffortView;
}

function makeSnapshot(efforts: EffortView[], token = "tok-1"): Snapshot {
	return { token, efforts, generated_at: "2026-01-01T00:00:00Z" } as Snapshot;
}

let homeEffort = "";

function stubFetch(snap: Snapshot, details: Record<string, unknown> = {}) {
	homeEffort = snap.efforts[0]?.effort ?? "";
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/journal")) {
				return new Response(JSON.stringify({ open: [], rest: [] }), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}
			for (const [key, payload] of Object.entries(details)) {
				if (url.includes(key)) {
					return new Response(JSON.stringify(payload), {
						status: 200,
						headers: { "content-type": "application/json" },
					});
				}
			}
			if (url.includes("/api/snapshot")) {
				return new Response(JSON.stringify(snap), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}
			return new Response(JSON.stringify({ error: `unhandled ${url}` }), {
				status: 404,
				headers: { "content-type": "application/json" },
			});
		}),
	);
}

async function mountDashboard(): Promise<void> {
	if (!window.location.hash) window.location.hash = effortHref(homeEffort);
	const module = await import("./App.svelte");
	mounted = (await mountApp(module.default as Component)).instance;
}

function click(selector: string) {
	const el = document.querySelector<HTMLElement>(selector);
	expect(el).toBeTruthy();
	el!.click();
	flushSync();
}

const milestoneEffort = effort({
	effort: "dashboard",
	goal: "Ship milestones",
	milestones: [
		milestone({
			subject: "cutover",
			title: "Cutover",
			ordinal: 1,
			state: "done",
			done: 1,
			total: 1,
		}),
		milestone({
			subject: "harden",
			title: "Harden",
			ordinal: 2,
			state: "in_progress",
			done: 0,
			total: 2,
		}),
	],
	phases: [
		phase({
			subject: "p-cut",
			title: "Cut phase",
			ordinal: 1,
			state: "done",
			done: 1,
			total: 1,
			milestone: "cutover",
			milestone_title: "Cutover",
		}),
		phase({
			subject: "p-hard",
			title: "Harden phase",
			ordinal: 2,
			state: "in_progress",
			done: 0,
			total: 2,
			milestone: "harden",
			milestone_title: "Harden",
		}),
		phase({
			subject: "p-hard-2",
			title: "",
			ordinal: 3,
			state: "planned",
			done: 1,
			total: 3,
			milestone: "harden",
			milestone_title: "Harden",
		}),
	],
	tasks: [
		task({ id: "t-cut", phase: "p-cut", title: "Cut task", status: "done" }),
		task({
			id: "t-hard",
			phase: "p-hard",
			title: "Hard task",
			status: "ready",
		}),
		task({
			id: "t-hard-2",
			phase: "p-hard-2",
			title: "Hard 2 task",
			status: "ready",
		}),
	],
});

const flatEffort = effort({
	effort: "flat",
	goal: "No milestones",
	phases: [
		phase({
			subject: "a",
			title: "Phase A",
			ordinal: 1,
			state: "done",
			done: 1,
			total: 1,
		}),
		phase({
			subject: "b",
			title: "Phase B",
			ordinal: 2,
			state: "in_progress",
			done: 0,
			total: 1,
		}),
	],
	tasks: [
		task({ id: "ta", phase: "a", status: "done" }),
		task({ id: "tb", phase: "b", status: "ready" }),
	],
});

describe("milestone-nav Phases block", () => {
	it("R1: When an effort's snapshot includes one or more milestones, the main pane shows a Phases block that groups that effort's phases under those milestones instead of the flat phase stepper.", async () => {
		expect(appSource).toMatch(/groupPhasesByMilestone/);
		expect(appSource).toMatch(/milestones-heading/);
		expect(appSource).toMatch(/>Milestones</);
		expect(appSource).toMatch(/data-phases-block/);
		expect(appSource).toMatch(/hasMilestones/);
		expect(appSource).toMatch(/\{#if hasMilestones\}/);
		expect(cssSource).toMatch(/\.milestone-head/);
		expect(cssSource).toMatch(/\.phase-row/);

		const groups = groupPhasesByMilestone(milestoneEffort);
		expect(groups.map((g) => g.key)).toEqual(["cutover", "harden"]);
		expect(groups[0]!.phases.map((p) => p.subject)).toEqual(["p-cut"]);
		expect(groups[1]!.phases.map((p) => p.subject)).toEqual([
			"p-hard",
			"p-hard-2",
		]);

		stubFetch(makeSnapshot([milestoneEffort]));
		await mountDashboard();
		expect(document.querySelector("[data-phases-block]")).toBeTruthy();
		expect(document.querySelector('[data-milestone="cutover"]')).toBeNull();
		expect(document.querySelector('[data-milestone="harden"]')).toBeTruthy();
		expect(document.querySelector('[data-phase="p-hard"]')).toBeTruthy();
	});

	it("R2: Each milestone group header shows the milestone title (else subject), its state, and its done/total counts from the snapshot milestone row.", async () => {
		expect(appSource).toMatch(/group\.title/);

		const groups = groupPhasesByMilestone(milestoneEffort);
		expect(groups[0]!.title).toBe("Cutover");
		expect(groups[0]!.milestone?.state).toBe("done");
		expect(groups[0]!.milestone?.done).toBe(1);
		expect(groups[0]!.milestone?.total).toBe(1);
		expect(groups[1]!.title).toBe("Harden");
		expect(groups[1]!.milestone?.state).toBe("in_progress");
		expect(groups[1]!.milestone?.done).toBe(0);
		expect(groups[1]!.milestone?.total).toBe(2);

		const untitled = effort({
			effort: "x",
			milestones: [milestone({ subject: "ms-only", title: "" })],
			phases: [phase({ subject: "p", milestone: "ms-only" })],
		});
		expect(groupPhasesByMilestone(untitled)[0]!.title).toBe("ms-only");

		stubFetch(makeSnapshot([milestoneEffort]));
		await mountDashboard();
		click('[data-act="show-finished-milestones"]');
		const harden = document.querySelector('[data-milestone="harden"]');
		expect(harden?.textContent).toContain("Harden");
		expect(harden?.textContent).toMatch(/in progress/);
		expect(harden?.textContent).toContain("0/2");
		const cutover = document.querySelector('[data-milestone="cutover"]');
		expect(cutover?.textContent).toContain("Cutover");
		expect(cutover?.textContent).toMatch(/done/);
		expect(cutover?.textContent).toContain("1/1");
	});

	it("R4: When an effort has no milestones, the phases list flat as rows.", async () => {
		expect(appSource).toMatch(/\{#if hasMilestones\}/);
		expect(appSource).toMatch(/\{:else\}/);
		expect(flatEffort.milestones?.length ?? 0).toBe(0);

		stubFetch(makeSnapshot([flatEffort]));
		await mountDashboard();
		expect(document.querySelector("[data-phases-block]")).toBeNull();
		expect(document.querySelector('[data-phase="a"]')).toBeTruthy();
		expect(document.querySelector('[data-phase="b"]')).toBeTruthy();
		expect(document.querySelector('[data-phase="all"]')).toBeNull();
	});

	it("R9: A phase row links to the phase page.", async () => {
		expect(appSource).toMatch(/phaseHref/);
		expect(phaseHref("dashboard", "p-hard")).toBe("#/phase/dashboard/p-hard");

		stubFetch(makeSnapshot([milestoneEffort]));
		await mountDashboard();
		const row = document.querySelector<HTMLElement>('[data-phase="p-hard"]');
		expect(row?.getAttribute("href")).toBe(phaseHref("dashboard", "p-hard"));
	});

	it("R10: Phase rows show title when present, otherwise subject, plus a done/total cue for that phase.", async () => {
		expect(appSource).toMatch(/phase\.title \|\| phase\.subject/);
		expect(appSource).toMatch(/phase\.done\}\/\{phase\.total/);
		expect(appSource).toMatch(/class="phase-row"/);
		expect(appSource).toMatch(/class="name"/);
		expect(appSource).toMatch(/class="cnt"/);

		const titled = milestoneEffort.phases.find((p) => p.subject === "p-cut")!;
		const untitled = milestoneEffort.phases.find(
			(p) => p.subject === "p-hard-2",
		)!;
		expect(titled.title || titled.subject).toBe("Cut phase");
		expect(`${titled.done}/${titled.total}`).toBe("1/1");
		expect(untitled.title || untitled.subject).toBe("p-hard-2");
		expect(`${untitled.done}/${untitled.total}`).toBe("1/3");

		stubFetch(makeSnapshot([milestoneEffort]));
		await mountDashboard();
		click('[data-act="show-finished-milestones"]');
		expect(document.querySelector('[data-phase="p-cut"]')).toBeNull();
		click('[data-milestone-toggle="cutover"]');
		const cutRow = document.querySelector('[data-phase="p-cut"]');
		expect(cutRow?.textContent).toContain("Cut phase");
		expect(cutRow?.textContent).toContain("1/1");
		const hard2 = document.querySelector('[data-phase="p-hard-2"]');
		expect(hard2?.textContent).toContain("p-hard-2");
		expect(hard2?.textContent).toContain("1/3");
	});

	it("opens every unfinished milestone and hides finished ones until asked", async () => {
		const two = effort({
			...milestoneEffort,
			effort: "dashboard",
			milestones: [
				...(milestoneEffort.milestones ?? []),
				milestone({ subject: "later", title: "Later", ordinal: 3 }),
			],
			phases: [
				...milestoneEffort.phases,
				phase({ subject: "p-later", ordinal: 4, milestone: "later" }),
				phase({ subject: "p-loose", ordinal: 5 }),
				phase({ subject: "p-loose-done", ordinal: 6, state: "done" }),
			],
		});
		stubFetch(makeSnapshot([two]));
		await mountDashboard();
		expect(phaseRows()).toEqual(["p-hard-2", "p-hard", "p-later", "p-loose"]);
		const toggle = document.querySelector(
			'[data-act="show-finished-milestones"]',
		);
		expect(toggle?.textContent?.trim()).toBe(
			"Show 1 finished milestone and 1 ungrouped done phase",
		);
		click('[data-milestone-toggle="harden"]');
		expect(phaseRows()).toEqual(["p-later", "p-loose"]);
		click('[data-act="show-finished-milestones"]');
		expect(phaseRows()).toEqual(["p-later", "p-loose-done", "p-loose"]);
	});

	it("finds phases of finished milestones with the filter", async () => {
		const many = effort({
			...milestoneEffort,
			effort: "dashboard",
			phases: [
				...milestoneEffort.phases,
				...Array.from({ length: 6 }, (_, index) =>
					phase({ subject: `extra-${index}`, milestone: "harden" }),
				),
			],
		});
		stubFetch(makeSnapshot([many]));
		await mountDashboard();
		const filter = document.querySelector<HTMLInputElement>(
			'input[aria-label="Filter phases"]',
		)!;
		filter.value = "cut phase";
		filter.dispatchEvent(new Event("input", { bubbles: true }));
		flushSync();
		expect(phaseRows()).toEqual(["p-cut"]);
	});

	it("keeps goal, criteria, and Outcome text off the effort page", async () => {
		stubFetch(makeSnapshot([detailedEffort]));
		await mountDashboard();
		click('[data-act="show-finished-milestones"]');
		click('[data-milestone-toggle="harden"]');
		expect(phaseRows()).toEqual(["p-new", "p-old"]);
		const text = document.querySelector("main")?.textContent;
		expect(text).not.toContain("Carry the milestone purpose.");
		expect(text).not.toContain("Ships");
		expect(text).not.toContain("blueprint check");
		expect(
			document
				.querySelector('[data-milestone-link="harden"]')
				?.getAttribute("href"),
		).toBe("#/milestone/dashboard/harden");
	});
});

function phaseRows(): (string | null)[] {
	return [...document.querySelectorAll("main [data-phase-row]")].map((el) =>
		el.getAttribute("data-phase-row"),
	);
}

const detailedEffort = effort({
	effort: "dashboard",
	milestones: [
		milestone({
			subject: "harden",
			title: "Harden",
			state: "done",
			done: 2,
			total: 2,
			goal: "Carry the milestone purpose.\n\n### Settled decisions\n- **Store cutover:** Refuse old writes.\n\n### Out of scope\nHooks.",
			exit_criteria: [
				{ text: "Ships `x`", met: true },
				{ text: "Ships `x`", met: false },
			],
			phases: [
				{
					subject: "p-old",
					title: "Old",
					ordinal: 1,
					state: "done",
					outcome: null,
				},
				{
					subject: "p-new",
					title: "New",
					ordinal: 2,
					state: "done",
					outcome: {
						landed: "Added `blueprint check`.",
						deviations: "",
						deferred: "",
						met_exit_criteria: "",
					},
				},
			],
		}),
	],
	phases: [
		phase({ subject: "p-old", ordinal: 1, state: "done", milestone: "harden" }),
		phase({ subject: "p-new", ordinal: 2, state: "done", milestone: "harden" }),
	],
});

describe("milestone page", () => {
	async function open(subject = "harden", effortName = "dashboard") {
		stubFetch(makeSnapshot([flatEffort, detailedEffort]));
		window.location.hash = milestoneHref(effortName, subject);
		await mountDashboard();
	}

	it("shows the goal, phases, and exit criteria of the milestone", async () => {
		await open();
		expect(
			document.querySelector("[data-milestone-title]")?.textContent?.trim(),
		).toBe("Harden");
		expect(
			document.querySelector("[data-milestone-goal]")?.textContent,
		).toContain("Carry the milestone purpose.");
		expect(phaseRows()).toEqual(["p-new", "p-old"]);
		expect(
			document.querySelector("[data-exit-criteria-summary]")?.textContent,
		).toBe("1 of 2 recorded as met");
		const criteria = [...document.querySelectorAll("[data-criterion]")];
		expect(criteria.map((el) => el.getAttribute("data-criterion"))).toEqual([
			"met",
			"not recorded",
		]);
		expect(criteria[0]?.querySelector("code")?.textContent).toBe("x");
	});

	it("opens Outcome text one phase at a time on request", async () => {
		await open();
		expect(document.querySelector("[data-phase-landed]")).toBeNull();
		click('[data-outcome-toggle="p-new"]');
		expect(
			document.querySelector('[data-phase-landed="p-new"] code')?.textContent,
		).toBe("blueprint check");
		expect(document.querySelector("[data-phase-no-outcome]")).toBeNull();
		click('[data-outcome-toggle="p-old"]');
		expect(
			document
				.querySelector('[data-phase-no-outcome="p-old"]')
				?.textContent?.trim(),
		).toBe("No Outcome. This phase closed before Outcomes existed.");
	});

	it("shows goal subsections as closed notes", async () => {
		await open();
		const notes = [
			...document.querySelectorAll<HTMLDetailsElement>(
				"details.milestone-note",
			),
		];
		expect(
			notes.map((el) => el.querySelector("summary")?.textContent?.trim()),
		).toEqual(["Store cutover", "Out of scope"]);
		expect(notes.every((el) => !el.open)).toBe(true);
	});

	it("selects the effort in the rail and ends the breadcrumb on the milestone", async () => {
		await open();
		expect(
			document
				.querySelector('[data-rail-item="dashboard"]')
				?.getAttribute("aria-current"),
		).toBe("page");
		expect(
			document.querySelector("[data-breadcrumb] [aria-current]")?.textContent,
		).toBe("Harden");
	});

	it("returns to the effort page on Escape", async () => {
		await open();
		window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
		expect(window.location.hash).toBe("#/effort/dashboard");
	});

	it.each([
		["ghost", "dashboard"],
		["harden", "nowhere"],
	])("names a missing milestone %s in effort %s", async (subject, name) => {
		await open(subject, name);
		expect(
			document.querySelector("[data-milestone-missing]")?.textContent,
		).toMatch(new RegExp(`${subject} in effort ${name}`));
	});
});
