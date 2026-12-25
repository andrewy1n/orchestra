// @vitest-environment jsdom
/**
 * Effort page and milestone page acceptance cases.
 *
 * R1: milestones present → phases show under their milestone.
 * R2: milestone cards show title/subject and the done count.
 * R4: no milestones → the phases show on one line.
 * R9: a phase links to the phase page.
 * R10: phase rows show title (else subject) and done/total.
 *
 * Source wiring always asserts. DOM mounts when the Svelte vitest plugin
 * is loaded (npm run from dashboard/frontend); otherwise helpers cover scoping.
 */

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MilestoneRow, TaskRow } from "./api-types";
import { appSource } from "./appSource";
import { effortHref, milestoneHref, phaseHref } from "./detail";
import { groupPhasesByMilestone } from "./milestones";
import { mountApp } from "./testing/mountApp";
import type { DeepPartial, EffortView, PhaseRow, Snapshot } from "./types";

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

describe("effort page phases", () => {
	it("R1: phases show under their open milestone", async () => {
		const groups = groupPhasesByMilestone(milestoneEffort);
		expect(groups.map((g) => g.key)).toEqual(["cutover", "harden"]);
		expect(groups[0]!.phases.map((p) => p.subject)).toEqual(["p-cut"]);
		expect(groups[1]!.phases.map((p) => p.subject)).toEqual([
			"p-hard",
			"p-hard-2",
		]);

		stubFetch(makeSnapshot([milestoneEffort]));
		await mountDashboard();
		expect(stops("Phases of Harden")).toEqual(["p-hard", "p-hard-2"]);
		expect(
			document.querySelector('ol[aria-label="Phases of Cutover"]'),
		).toBeNull();
	});

	it("R2: a milestone shows its title, else its subject, and its done count", async () => {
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
		const page = document.querySelector("[data-effort-phases]");
		expect(page?.textContent).toContain("Harden");
		expect(page?.textContent).toContain("0 of 2 phases done");
		const finished = document.querySelector("[data-finished-milestones]");
		expect(finished?.textContent).toContain("Cutover");
		expect(finished?.textContent).toContain("1 phase");
	});

	it("R4: phases of an effort with no milestones show on one line", async () => {
		stubFetch(makeSnapshot([flatEffort]));
		await mountDashboard();
		expect(document.querySelector("[data-finished-milestones]")).toBeNull();
		expect(stops("Phases with no milestone")).toEqual(["earlier", "b"]);
	});

	it("R9: a phase links to the phase page", async () => {
		expect(phaseHref("dashboard", "p-hard")).toBe("#/phase/dashboard/p-hard");

		stubFetch(makeSnapshot([milestoneEffort]));
		await mountDashboard();
		const link = document.querySelector('[data-stop="p-hard"] a');
		expect(link?.getAttribute("href")).toBe(phaseHref("dashboard", "p-hard"));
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
		expect(document.querySelector('[data-phase="p-cut"]')).toBeNull();
		click('[data-act="list-phases"]');
		const cutRow = document.querySelector('[data-phase="p-cut"]');
		expect(cutRow?.textContent).toContain("Cut phase");
		expect(cutRow?.textContent).toContain("1/1");
		const hard2 = document.querySelector('[data-phase="p-hard-2"]');
		expect(hard2?.textContent).toContain("p-hard-2");
		expect(hard2?.textContent).toContain("1/3");
	});

	it("shows open milestones first, then phases with no milestone, then finished milestones", async () => {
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
		expect(phaseRows()).toEqual([]);
		expect(
			[...document.querySelectorAll("[data-phase-branches] ol")].map((list) =>
				list.getAttribute("aria-label"),
			),
		).toEqual([
			"Phases of Harden",
			"Phases of Later",
			"Phases with no milestone",
		]);
		expect(stops("Phases with no milestone")).toEqual(["earlier", "p-loose"]);
		expect(
			[...document.querySelectorAll("[data-milestone-link]")].map((link) =>
				link.getAttribute("data-milestone-link"),
			),
		).toEqual(["cutover"]);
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

function stops(label: string): (string | null)[] {
	return [
		...document.querySelectorAll(`ol[aria-label="${label}"] [data-stop]`),
	].map((stop) => stop.getAttribute("data-stop"));
}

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

	it("shows its phases on a branch in place of the left rail", async () => {
		await open();
		expect(document.querySelector("nav.rail")).toBeNull();
		expect(
			[...document.querySelectorAll("[data-phase-branches] [data-stop]")].map(
				(stop) => [
					stop.getAttribute("data-stop"),
					stop.getAttribute("data-state"),
					stop.querySelector("a")?.getAttribute("href"),
				],
			),
		).toEqual([
			["p-old", "done", "#/phase/dashboard/p-old"],
			["p-new", "done", "#/phase/dashboard/p-new"],
		]);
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
