// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HubItem } from "../../api-types";

type Progress = NonNullable<HubItem["progress"]>;

let mounted: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	vi.useRealTimers();
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
});

const FULL_STAGES = ["plan", "build", "verify", "land", "merge", "close"];

function stages(states: string[], ids: string[] = FULL_STAGES) {
	return ids.map((id, i) => ({ id, state: states[i] ?? "pending" }));
}

function progress(over: Partial<Progress> = {}): Progress {
	return {
		available: true,
		weight: "full",
		current: "build",
		reason: "task 't2' is not done",
		stages: stages(["done", "current"]),
		tasks: {
			done: 3,
			running: 1,
			remaining: 2,
			total: 6,
			wave: 2,
			label: "3 of 6, wave 2",
		},
		requirements: { proven: 3, total: 5, label: "3 of 5 proven" },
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
		progress: progress(p),
		...over,
	} as HubItem;
}

async function render(it: HubItem): Promise<HTMLElement> {
	const module = await import("./PhaseCard.svelte");
	mounted = mount(module.default as Component<{ item: HubItem }>, {
		target: document.body,
		props: { item: it },
	});
	flushSync();
	const card = document.querySelector<HTMLElement>("[data-phase-card]");
	if (!card) throw new Error("no [data-phase-card] rendered");
	return card;
}

function text(el: Element | null | undefined): string {
	return (el?.textContent ?? "").replace(/\s+/g, " ").trim();
}

describe("phase card header", () => {
	it("R4 header shows title, weight and the time since last write", async () => {
		const card = await render(item());
		const header = card.querySelector("[data-card-header]");
		expect(text(header)).toContain("Phase progress cards");
		expect(text(header?.querySelector("[data-weight]"))).toBe("full");
		expect(text(header?.querySelector("[data-reason]"))).toContain(
			"2 days ago",
		);
	});

	it("R4 a running phase shows running with the time", async () => {
		const now = new Date("2026-06-01T12:00:00Z");
		vi.useFakeTimers();
		vi.setSystemTime(now);
		const card = await render(
			item({
				running: true,
				reason: "Running now",
				updated_at: new Date(now.getTime() - 4 * 60_000).toISOString(),
			}),
		);
		const running = card.querySelector("[data-running]");
		expect(running).not.toBeNull();
		expect(text(running)).toContain("Running");
		expect(text(card.querySelector("[data-reason]"))).toContain("4 min ago");
	});

	it("R4 a phase that is not running shows no running marker", async () => {
		const card = await render(item());
		expect(card.querySelector("[data-running]")).toBeNull();
	});

	it("R4 the title links to the phase page", async () => {
		const it = item();
		const card = await render(it);
		const link = card.querySelector<HTMLAnchorElement>(
			"[data-card-header] a[data-title]",
		);
		expect(link?.getAttribute("href")).toBe(it.href);
		expect(text(link)).toBe("Phase progress cards");
	});
});

describe("phase card stepper", () => {
	it("R5 stepper shows the six stages in order with state marks", async () => {
		const card = await render(item());
		const segs = Array.from(card.querySelectorAll<HTMLElement>("[data-stage]"));
		expect(segs.map((s) => s.getAttribute("data-stage"))).toEqual(FULL_STAGES);
		expect(
			segs.map((s) => text(s.querySelector("[data-stage-label]"))),
		).toEqual(FULL_STAGES);
		expect(segs.map((s) => s.getAttribute("data-state"))).toEqual([
			"done",
			"current",
			"pending",
			"pending",
			"pending",
			"pending",
		]);
	});

	it("R5 the current stage is marked aria-current", async () => {
		const card = await render(item());
		const current = card.querySelectorAll('[data-stage][aria-current="step"]');
		expect(current).toHaveLength(1);
		expect(current[0]?.getAttribute("data-stage")).toBe("build");
	});

	it("R3 the stepper has no review cell", async () => {
		const card = await render(item());
		expect(card.querySelector('[data-stage="review"]')).toBeNull();
	});

	it("R3 the current stage carries its reason as a tooltip", async () => {
		const card = await render(item());
		const current = card.querySelector<HTMLElement>('[data-stage="build"]');
		expect(current?.getAttribute("title")).toBe("task 't2' is not done");
		const other = card.querySelector<HTMLElement>('[data-stage="plan"]');
		expect(other?.hasAttribute("title")).toBe(false);
	});

	it("R3 a blocked or unknown stage keeps its state mark", async () => {
		const card = await render(
			item(
				{},
				{
					current: "verify",
					stages: [
						{ id: "build", state: "done" },
						{ id: "verify", state: "blocked" },
						{ id: "land", state: "pending" },
						{ id: "close", state: "unknown" },
					],
				},
			),
		);
		const states = Array.from(
			card.querySelectorAll<HTMLElement>("[data-stage]"),
		).map((s) => s.getAttribute("data-state"));
		expect(states).toEqual(["done", "blocked", "pending", "unknown"]);
		expect(
			card.querySelector('[data-stage="verify"]')?.getAttribute("aria-current"),
		).toBe("step");
	});
});

describe("phase card tasks", () => {
	it("R8 task bar shows done, running and remaining segments with the label", async () => {
		const card = await render(item());
		const row = card.querySelector("[data-tasks]");
		const seg = (k: string) =>
			Array.from(row?.querySelectorAll(`[data-segment="${k}"]`) ?? []);
		expect(seg("done")[0]?.getAttribute("style")).toContain("flex-grow: 3");
		expect(seg("running")).toHaveLength(1);
		expect(seg("remaining")[0]?.getAttribute("style")).toContain(
			"flex-grow: 2",
		);
		expect(text(row?.querySelector("[data-label]"))).toBe(
			"3 done, 1 running, 2 remaining",
		);
	});

	it("R9 no tasks shows no tasks yet and no bar", async () => {
		const card = await render(
			item(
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
		);
		const row = card.querySelector("[data-tasks]");
		expect(text(row)).toContain("No tasks yet");
		expect(row?.querySelector("[data-segment]")).toBeNull();
		expect(row?.querySelector("[data-bar]")).toBeNull();
	});
});

describe("phase card requirements", () => {
	it("R10 requirements row shows the proven label and a bar", async () => {
		const card = await render(item());
		const row = card.querySelector("[data-requirements]");
		expect(text(row)).toContain("3 of 5 proven");
		expect(row?.querySelector("[data-bar]")).not.toBeNull();
	});

	it("R10 no requirements shows no requirements and no bar", async () => {
		const card = await render(
			item(
				{},
				{
					requirements: { proven: 0, total: 0, label: "no requirements" },
				},
			),
		);
		const row = card.querySelector("[data-requirements]");
		expect(text(row)).toContain("No requirements yet");
		expect(row?.querySelector("[data-bar]")).toBeNull();
	});
});

describe("phase card repairs", () => {
	it("R11 repairs row is absent when repairs is null", async () => {
		const card = await render(item());
		expect(card.querySelector("[data-repairs]")).toBeNull();
	});

	it("R11 repairs row shows the label when repairs is present", async () => {
		const card = await render(
			item({}, { repairs: { used: 2, limit: 3, label: "2 of 3 fix tasks" } }),
		);
		const row = card.querySelector("[data-repairs]");
		expect(row).not.toBeNull();
		expect(text(row)).toContain("2 of 3 fix tasks");
	});
});

describe("phase card blocker context", () => {
	it("keeps the primary blocker visible and exposes the rest in a disclosure", async () => {
		const card = await render(
			item(
				{},
				{
					blockers: {
						shown: ["Review pending", "Task t1 failed"],
						more: 1,
						text: "",
						items: ["Review pending", "Task t1 failed", "Human sign-off"],
					},
				},
			),
		);
		const gate = card.querySelector("[data-gate]");
		expect(text(gate?.querySelector("[data-blocker]"))).toBe("Review pending");
		expect(text(gate?.querySelector("summary"))).toBe("2 more blockers");
		expect(gate?.querySelector("details")?.hasAttribute("open")).toBe(false);
		expect([...(gate?.querySelectorAll("li") ?? [])].map(text)).toEqual([
			"Task t1 failed",
			"Human sign-off",
		]);
	});

	it("exposes individual check names in the disclosure when checks are grouped", async () => {
		const card = await render(
			item(
				{},
				{
					blockers: {
						shown: [],
						more: 0,
						text: "",
						items: [
							"missing check-at-head:test-canon: exited 1",
							"missing check-at-head:test-dashboard: no check-run at head",
						],
					},
				},
			),
		);
		const gate = card.querySelector("[data-gate]");
		expect(text(gate?.querySelector("[data-blocker]"))).toBe(
			"2 checks failing or not yet run at HEAD",
		);
		expect(text(gate?.querySelector("summary"))).toBe("Show 2 checks");
		expect([...(gate?.querySelectorAll("li") ?? [])].map(text)).toEqual([
			"test-canon (exited 1)",
			"test-dashboard (not run at HEAD)",
		]);
	});

	it("suppresses raw progress.reason when it matches a grouped check blocker", async () => {
		const card = await render(
			item(
				{},
				{
					reason: "missing check-at-head:test-canon: exited 1",
					blockers: {
						shown: [],
						more: 0,
						text: "",
						items: [
							"missing check-at-head:test-canon: exited 1",
							"missing check-at-head:test-dashboard: no check-run at head",
						],
					},
				},
			),
		);
		expect(card.querySelector("[data-progress-reason]")).toBeNull();
		expect(text(card.querySelector("[data-blocker]"))).toBe(
			"2 checks failing or not yet run at HEAD",
		);
	});

	it("shows phase context when there are no blockers", async () => {
		const card = await render(item());
		expect(card.querySelector("[data-gate]")).toBeNull();
		expect(text(card.querySelector("[data-progress-reason]"))).toBe(
			"task 't2' is not done",
		);
	});

	it("keeps an unavailable phase reachable", async () => {
		const card = await render(item({ progress: null }));
		expect(text(card.querySelector("[data-progress-unavailable]"))).toBe(
			"Phase progress is unavailable.",
		);
		expect(card.querySelector("a[data-title]")).not.toBeNull();
	});

	it("R20 a running card shows running once with the time since the last write", async () => {
		const now = new Date("2026-06-01T12:00:00Z");
		vi.useFakeTimers();
		vi.setSystemTime(now);
		const card = await render(
			item({
				running: true,
				reason: "Running now",
				updated_at: new Date(now.getTime() - 4 * 60_000).toISOString(),
			}),
		);
		const header = text(card.querySelector("[data-card-header]"));
		expect(header.match(/running/gi)).toHaveLength(1);
		expect(header).not.toContain("Running now");
		expect(header).toContain("4 min ago");
		expect(text(card.querySelector("[data-running]"))).toBe("Running");
	});
});
