// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HubItem, PreviewTask } from "../../api-types";
import { environmentRow } from "../../testing/environmentFixture";
import { preview } from "../../testing/preview";
import { liveRun } from "../../testing/storyFixture";
import { environments } from "../state/environments.svelte";
import { live } from "../state/live.svelte";
import { EMPTY_ENVIRONMENTS } from "./environment/environmentModel";
import PhaseCard from "./PhaseCard.svelte";

type Progress = NonNullable<HubItem["progress"]>;
type Props = { item: HubItem; draftChecksInAttention?: string[] };

let mounted: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	live.reset();
	environments.reset();
	vi.useRealTimers();
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
});

const FULL_STAGES = ["plan", "build", "verify", "land", "merge", "close"];

function stages(states: string[], ids: string[] = FULL_STAGES) {
	return ids.map((id, i) => ({ id, state: states[i] ?? "pending" }));
}

function task(
	subject: string,
	status: string,
	over: Partial<PreviewTask> = {},
) {
	return {
		subject,
		title: `Task ${subject}`,
		status,
		wave: 1,
		model: "",
		attempts: 0,
		running_since: null,
		...over,
	};
}

const tasks = [
	task("t4", "waiting"),
	task("t1", "done"),
	task("t2", "running", { model: "small-model", attempts: 2 }),
	task("t5", "ready"),
];

function progress(over: Partial<Progress> = {}): Progress {
	return {
		available: true,
		weight: "full",
		current: "build",
		reason: "task 't2' is not done",
		stages: stages(["done", "current"]),
		tasks: {
			done: 1,
			running: 1,
			remaining: 2,
			total: 4,
			wave: 1,
			label: "1 of 4 done, wave 1",
		},
		requirements: { proven: 1, total: 2, label: "1 of 2 proven" },
		repairs: null,
		blockers: { items: [], shown: [], more: 0, text: "Nothing blocks close" },
		...over,
	};
}

function item(over: Partial<HubItem> = {}, p: Partial<Progress> = {}): HubItem {
	return {
		effort: "dashboard",
		href: "#/phase/dashboard/phase-progress-cards",
		kind: "phase",
		reason: "Updated 2 days ago",
		running: false,
		step: "build",
		subject: "phase-progress-cards",
		title: "Phase progress cards",
		updated_at: "2026-01-01T00:00:00Z",
		area: "dashboard",
		area_title: "Dashboard",
		effort_kind: "deliver",
		progress: progress(p),
		preview: preview({
			goal: "Make progress visible.",
			phases_done: 2,
			phases_total: 3,
			requirements: [
				{ id: "R1", text: "The card shows `stages`.", met: true },
				{ id: "R2", text: "", met: false },
			],
			tasks,
		}),
		...over,
	};
}

function blocked(items: string[]): Partial<Progress> {
	return { blockers: { items, shown: items, more: 0, text: "" } };
}

function render(props: Props): HTMLElement {
	mounted = mount(PhaseCard as Component<Props>, {
		target: document.body,
		props,
	});
	flushSync();
	const card = document.querySelector<HTMLElement>("[data-phase-card]");
	if (!card) throw new Error("no [data-phase-card] rendered");
	return card;
}

function text(el: Element | null | undefined): string {
	return (el?.textContent ?? "").replace(/\s+/g, " ").trim();
}

function open(trigger: Element | null | undefined): HTMLElement {
	if (!(trigger instanceof HTMLElement)) throw new Error("no trigger");
	trigger.click();
	flushSync();
	const panel = document.getElementById(
		trigger.getAttribute("aria-controls") ?? "",
	);
	if (!panel) throw new Error("the trigger opened no panel");
	return panel;
}

describe("phase card header", () => {
	it("shows the area, effort, title, weight and time since the last write", () => {
		const card = render({ item: item() });
		expect(text(card.querySelector("[data-area]"))).toBe("Dashboard");
		expect(text(card.querySelector("[data-effort]"))).toBe("dashboard");
		const header = card.querySelector("[data-card-header]");
		expect(text(header)).toContain("Phase progress cards");
		expect(text(header?.querySelector("[data-weight]"))).toBe("full weight");
		expect(text(header?.querySelector("[data-reason]"))).toContain(
			"2 days ago",
		);
	});

	it("explains the effort in a panel", () => {
		const card = render({ item: item() });
		const panel = open(card.querySelector("[data-effort]"));
		expect(text(panel)).toContain("Make progress visible.");
		expect(text(panel)).toContain("2 of 3 phases done");
	});

	it("shows running once, with the time since the last write", () => {
		const now = new Date("2026-06-01T12:00:00Z");
		vi.useFakeTimers();
		vi.setSystemTime(now);
		const card = render({
			item: item({
				running: true,
				reason: "Running now",
				updated_at: new Date(now.getTime() - 4 * 60_000).toISOString(),
			}),
		});
		const header = text(card.querySelector("[data-card-header]"));
		expect(header.match(/running/gi)).toHaveLength(1);
		expect(header).toContain("4 min ago");
		expect(text(card.querySelector("[data-running]"))).toBe("Running");
	});

	it("lists the running tasks in the Running panel", () => {
		const card = render({ item: item({ running: true }) });
		const panel = open(card.querySelector("[data-running]"));
		expect(text(panel)).toContain("Task t2");
		expect(text(panel)).toContain("small-model");
		expect(text(panel)).not.toContain("Task t1");
	});

	it("shows no running marker for an idle phase", () => {
		const card = render({ item: item() });
		expect(card.querySelector("[data-running]")).toBeNull();
	});

	it("links the title to the phase page", () => {
		const it = item();
		const card = render({ item: it });
		const link = card.querySelector<HTMLAnchorElement>("a[data-title]");
		expect(link?.getAttribute("href")).toBe(it.href);
		expect(text(link)).toBe("Phase progress cards");
	});

	it("keeps the title a link when it has a problem preview", () => {
		const card = render({
			item: item({ preview: preview({ problem: "Cards hide detail." }) }),
		});
		const link = card.querySelector("a[data-title]");
		expect(link?.hasAttribute("role")).toBe(false);
		expect(link?.hasAttribute("aria-expanded")).toBe(false);
	});
});

describe("phase card stages", () => {
	it("shows the six stages in order with their states", () => {
		const card = render({ item: item() });
		const found = [...card.querySelectorAll<HTMLElement>("[data-stage]")];
		expect(found.map((s) => s.dataset.stage)).toEqual(FULL_STAGES);
		expect(
			found.map((s) => text(s.querySelector("[data-stage-label]"))),
		).toEqual(FULL_STAGES);
		expect(found.map((s) => s.dataset.state)).toEqual([
			"done",
			"current",
			"pending",
			"pending",
			"pending",
			"pending",
		]);
	});

	it("marks only the current stage aria-current", () => {
		const card = render({ item: item() });
		const current = card.querySelectorAll('[data-stage][aria-current="step"]');
		expect(current).toHaveLength(1);
		expect(current[0]?.getAttribute("data-stage")).toBe("build");
	});

	it("names the awaited task in the current stage panel", () => {
		const card = render({ item: item() });
		const panel = open(card.querySelector('[data-stage="build"] button'));
		expect(text(panel)).toContain("Waiting for: Task t2");
	});

	it("gives other stages no waiting note", () => {
		const card = render({ item: item() });
		const panel = open(card.querySelector('[data-stage="plan"] button'));
		expect(text(panel)).toContain("finished");
		expect(panel.querySelector("[data-stage-note]")).toBeNull();
	});
});

describe("phase card tasks", () => {
	it("draws one segment per task, done first, then running", () => {
		const card = render({ item: item() });
		const row = card.querySelector("[data-tasks]");
		expect(
			[...(row?.querySelectorAll("button") ?? [])].map((b) => [
				b.getAttribute("data-segment"),
				b.getAttribute("aria-label"),
			]),
		).toEqual([
			["done", "Task t1: Done"],
			["running", "Task t2: Running"],
			["remaining", "Task t4: Not started"],
			["remaining", "Task t5: Ready to start"],
		]);
		expect(text(row?.querySelector("[data-label]"))).toBe(
			"1 done, 1 running, 2 remaining",
		);
	});

	it("shows one task's details in its panel", () => {
		const card = render({ item: item() });
		const panel = open(card.querySelector('[data-segment="running"]'));
		expect(text(panel)).toContain("Task t2");
		expect(text(panel)).toContain("Wave 1");
		expect(text(panel)).toContain("Retries: 2");
	});

	it("says there are no tasks yet and draws no bar", () => {
		const card = render({
			item: item(
				{},
				{
					tasks: {
						done: 0,
						running: 0,
						remaining: 0,
						total: 0,
						wave: null,
						label: "no tasks yet",
					},
				},
			),
		});
		const row = card.querySelector("[data-tasks]");
		expect(text(row)).toContain("No tasks yet");
		expect(row?.querySelector("button")).toBeNull();
	});
});

describe("phase card requirements", () => {
	it("shows the met count and lists each requirement in its panel", () => {
		const card = render({ item: item() });
		const ring = card.querySelector("[data-requirements] button");
		expect(ring?.getAttribute("aria-label")).toBe("1 of 2 requirements met");
		expect(text(ring)).toBe("1/2");
		const rows = [...open(ring).querySelectorAll("li")].map(text);
		expect(rows).toEqual(["The card shows stages. met", "R2 not met"]);
	});

	it("says there are no requirements and offers no panel", () => {
		const card = render({
			item: item(
				{},
				{ requirements: { proven: 0, total: 0, label: "no requirements" } },
			),
		});
		const row = card.querySelector("[data-requirements]");
		expect(text(row)).toContain("No requirements yet");
		expect(row?.querySelector("button")).toBeNull();
	});
});

describe("phase card repairs", () => {
	it("is silent when there are no repairs", () => {
		const card = render({ item: item() });
		expect(card.querySelector("[data-repairs]")).toBeNull();
	});

	it("shows the repair label", () => {
		const card = render({
			item: item(
				{},
				{ repairs: { used: 2, limit: 3, label: "2 of 3 fix tasks used" } },
			),
		});
		expect(text(card.querySelector("[data-repairs]"))).toBe(
			"2 of 3 fix tasks used",
		);
	});
});

describe("phase card blockers", () => {
	const items = [
		"missing work-items-done: work-items not done: t1, unknown-task",
		"missing check-at-head:test-canon: exited 1",
		"missing check-at-head:test-dashboard: no check-run at head",
		"missing req:R1: awaiting verifier(s) at HEAD: review",
		"missing reviewer-pass-at-head: no review check-run",
	];

	it("shows no Blocked marker without a blocker", () => {
		const card = render({ item: item() });
		expect(card.querySelector("[data-blocked]")).toBeNull();
		expect(card.querySelector("[data-gate]")).toBeNull();
	});

	it("lists every blocker in plain words in the Blocked panel", () => {
		const card = render({ item: item({}, blocked(items)) });
		const panel = open(card.querySelector("[data-blocked]"));
		expect([...panel.querySelectorAll("li")].map(text)).toEqual([
			"2 tasks are not done Task t1unknown-task",
			"Task t1",
			"unknown-task",
			"The test-canon check does not pass: exited 1",
			"The test-dashboard check has not run on the latest commit",
			"The code review has not passed yet",
			"1 requirement is not verified yet",
		]);
	});

	it("replaces stale blockers with the live step while a delivery runs", () => {
		live.runs = [
			liveRun({
				phase: "phase-progress-cards",
				steps: [
					{
						id: "job-1",
						title: "Build task-a",
						model: "gpt-5.5",
						started_at: 0,
						checks_done: 0,
						checks_total: 0,
						doing: null,
					},
				],
			}),
		];
		const card = render({ item: item({}, blocked(items)) });
		expect(card.querySelector("[data-blocked]")).toBeNull();
		expect(card.querySelector("[data-gate]")).toBeNull();
		expect(text(card.querySelector("[data-live-line]"))).toContain(
			"Build task-a",
		);
	});

	it("keeps a failed environment setup visible while a delivery runs", () => {
		live.runs = [liveRun({ phase: "phase-progress-cards" })];
		environments.data = {
			...EMPTY_ENVIRONMENTS,
			environments: [
				environmentRow({
					effort: "dashboard",
					phase: "phase-progress-cards",
					state: "failed",
					reason: "The setup command failed",
				}),
			],
		};
		const card = render({ item: item({}, blocked(items)) });
		expect(card.querySelector("[data-blocked]")).not.toBeNull();
		expect(text(card.querySelector("[data-gate]"))).toContain(
			"The setup command failed",
		);
	});

	it("keeps a blocker visible when Needs you does not list it", () => {
		const card = render({
			item: item({}, blocked(["human gate: confirm rollout"])),
		});
		expect(text(card.querySelector("[data-gate]"))).toBe(
			"human gate: confirm rollout",
		);
	});

	it("does not repeat blockers that Needs you lists", () => {
		const card = render({
			item: item({}, blocked(items)),
			draftChecksInAttention: items,
		});
		expect(card.querySelector("[data-gate]")).toBeNull();
		expect(card.querySelector("[data-blocked]")).not.toBeNull();
	});

	it("gives a blocked stage a reason even with no blocker items", () => {
		const card = render({
			item: item(
				{},
				{
					current: "verify",
					reason: "integration is failing",
					stages: stages(["done", "done", "blocked"]),
				},
			),
		});
		const panel = open(card.querySelector("[data-blocked]"));
		expect(text(panel)).toContain("integration is failing");
	});

	it("keeps a phase with unavailable progress reachable", () => {
		const card = render({ item: item({ progress: null }) });
		expect(text(card.querySelector("[data-progress-unavailable]"))).toBe(
			"Phase progress is unavailable.",
		);
		expect(card.querySelector("a[data-title]")).not.toBeNull();
	});
});
