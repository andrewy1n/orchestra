// @vitest-environment jsdom
/**
 * Main-pane acceptance cases for the web dashboard UI.
 *
 * R4: refetch /api/snapshot when an events token changes.
 * R6: effort rail shows name, kind, and needs-you count.
 * R7: finished effort with no Needs you is hidden until asked.
 * R8: main pane shows the selected effort's goal.
 * R9: selecting one phase limits task rows to that phase.
 * R32: finished effort with Needs you stays on the rail.
 * R33: selecting all phases shows every task in the effort.
 *
 * Cases exercise the effort helpers, App source wiring, and mounted dashboard.
 */

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { appSource } from "./appSource";
import { resolvedPhase, scopedTasks, visibleEfforts } from "./efforts";
import { FakeEventSource } from "./testing/fakeEventSource";
import { mountApp } from "./testing/mountApp";
import type { DeepPartial, EffortView, Snapshot } from "./types";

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

async function mountDashboard(): Promise<void> {
	const module = await import("./App.svelte");
	mounted = (await mountApp(module.default as Component)).instance;
}

describe("web-dashboard main", () => {
	it("R4: The page refetches /api/snapshot when an events token changes and sends no /api/token request.", async () => {
		let snap = makeSnapshot(
			[effort({ effort: "alpha", goal: "Ship alpha" })],
			"tok-1",
		);
		const fetcher = vi.fn(async (input: RequestInfo | URL) =>
			String(input) === "/api/artifacts"
				? Response.json([])
				: Response.json(snap),
		);
		vi.stubGlobal("fetch", fetcher);
		const snapshotCalls = () =>
			fetcher.mock.calls.filter(([input]) => String(input) === "/api/snapshot")
				.length;

		window.location.hash = "#/effort/alpha";
		await mountDashboard();
		expect(FakeEventSource.instances.map((source) => source.url)).toEqual([
			"/api/events",
		]);
		expect(snapshotCalls()).toBe(1);

		FakeEventSource.emit("tok-1");
		await vi.advanceTimersByTimeAsync(10_000);
		expect(snapshotCalls()).toBe(1);

		snap = makeSnapshot(
			[effort({ effort: "alpha", goal: "Updated alpha goal" })],
			"tok-2",
		);
		FakeEventSource.emit("tok-2");
		await vi.advanceTimersByTimeAsync(0);
		expect(snapshotCalls()).toBe(2);
		expect(document.querySelector("[data-goal]")?.textContent).toBe(
			"Updated alpha goal",
		);
		await vi.advanceTimersByTimeAsync(10_000);
		expect(snapshotCalls()).toBe(2);
		expect(fetcher.mock.calls.map(([input]) => String(input))).not.toContain(
			"/api/token",
		);

		resetDocument();
		expect(FakeEventSource.instances[0]?.closed).toBe(true);
	});

	it("R6: The effort rail shows each effort's name, kind, and needs-you count.", async () => {
		expect(appSource).toContain("data-rail-item=");
		expect(appSource).toMatch(/view\.kind/);
		expect(appSource).toMatch(/needs you/);

		const views = [
			effort({
				effort: "dashboard",
				kind: "deliver",
				needs_you: [
					{
						kind: "pr-awaiting-merge",
						id: "c1",
						title: "Merge PR #1",
						text: "merge",
					},
					{
						kind: "blueprint-review",
						id: "c2",
						title: "Review plan",
						text: "review",
					},
				],
			}),
			effort({
				effort: "flaky-suite",
				kind: "repair",
				needs_you: [],
			}),
		];
		const { shown } = visibleEfforts(views, false);
		expect(shown.map((v) => v.effort)).toEqual(["dashboard", "flaky-suite"]);
		expect(shown[0]!.kind).toBe("deliver");
		expect(shown[0]!.needs_you.length).toBe(2);
		expect(shown[1]!.kind).toBe("repair");

		// When the Svelte plugin is present, assert the rail markup too.
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input?: RequestInfo | URL) => {
				if (String(input) === "/api/artifacts") return Response.json([]);
				return new Response(JSON.stringify(makeSnapshot(views)), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}),
		);
		window.location.hash = "#/effort/dashboard";
		await mountDashboard();
		const dash = document.querySelector('[data-rail-item="dashboard"]');
		expect(dash?.textContent).toContain("dashboard");
		expect(
			dash?.querySelector('[data-kind="deliver"]')?.textContent?.trim(),
		).toBe("Deliver");
		expect(dash?.querySelector("[data-rail-needs]")?.textContent).toBe(
			"2 needs you",
		);
		const repair = document.querySelector('[data-rail-item="flaky-suite"]');
		expect(
			repair?.querySelector('[data-kind="repair"]')?.textContent?.trim(),
		).toBe("Repair");
		expect(repair?.querySelector("[data-rail-needs]")).toBeNull();
	});

	it("R7: A finished effort with no Needs you items is hidden until the user asks to show finished efforts.", async () => {
		expect(appSource).toContain('data-act="show-finished"');
		expect(appSource).toMatch(/showFinished/);

		const views = [
			effort({ effort: "live", finished: false }),
			effort({
				effort: "done-quiet",
				kind: "incidental",
				finished: true,
				needs_you: [],
			}),
		];
		expect(visibleEfforts(views, false).shown.map((v) => v.effort)).toEqual([
			"live",
		]);
		expect(visibleEfforts(views, false).hidden).toBe(1);
		expect(visibleEfforts(views, true).shown.map((v) => v.effort)).toEqual([
			"live",
			"done-quiet",
		]);
	});

	it("R8: The main pane shows the selected effort's goal.", async () => {
		expect(appSource).toContain("data-goal");
		expect(appSource).toMatch(/effort\.goal/);

		const alpha = effort({ effort: "alpha", goal: "Alpha goal text" });
		const beta = effort({ effort: "beta", goal: "Beta goal text" });
		expect(alpha.goal).toBe("Alpha goal text");
		expect(beta.goal).toBe("Beta goal text");

		vi.stubGlobal(
			"fetch",
			vi.fn(async (input?: RequestInfo | URL) => {
				if (String(input) === "/api/artifacts") return Response.json([]);
				return new Response(JSON.stringify(makeSnapshot([alpha, beta])), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}),
		);
		window.location.hash = "#/effort/alpha";
		await mountDashboard();
		expect(document.querySelector("[data-effort-title]")?.textContent).toBe(
			"alpha",
		);
		expect(document.querySelector("[data-goal]")?.textContent).toBe(
			"Alpha goal text",
		);
		document
			.querySelector<HTMLAnchorElement>('[data-rail-item="beta"]')!
			.click();
		await vi.advanceTimersByTimeAsync(0);
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		flushSync();
		expect(document.querySelector("[data-goal]")?.textContent).toBe(
			"Beta goal text",
		);
	});

	it("R9: Selecting one phase limits the task rows to that phase.", async () => {
		expect(appSource).toContain("data-phase=");

		const view = effort({
			effort: "dashboard",
			phases: [
				{
					subject: "phase-a",
					title: "Phase A",
					ordinal: 1,
					state: "done",
					done: 1,
					total: 1,
				},
				{
					subject: "phase-b",
					title: "Phase B",
					ordinal: 2,
					state: "in_progress",
					done: 0,
					total: 2,
				},
			],
			tasks: [
				{
					id: "ta",
					subject: "a",
					title: "Task A",
					phase: "phase-a",
					status: "done",
				},
				{
					id: "tb1",
					subject: "b1",
					title: "Task B1",
					phase: "phase-b",
					status: "ready",
				},
				{
					id: "tb2",
					subject: "b2",
					title: "Task B2",
					phase: "phase-b",
					status: "waiting",
				},
			],
		});

		expect(resolvedPhase(view, null)).toBe("phase-b");
		const scoped = scopedTasks(view, "phase-a");
		expect(scoped.map((t) => t.id)).toEqual(["ta"]);
	});

	it("R32: A finished effort that has Needs you items stays visible on the rail.", async () => {
		const views = [
			effort({ effort: "live", finished: false }),
			effort({
				effort: "packaging",
				finished: true,
				needs_you: [
					{
						kind: "milestone-unmet",
						id: "nh1",
						text: "unmet criterion",
					},
				],
			}),
			effort({
				effort: "done-quiet",
				finished: true,
				needs_you: [],
			}),
		];
		const { shown, hidden } = visibleEfforts(views, false);
		expect(shown.map((v) => v.effort)).toEqual(["live", "packaging"]);
		expect(hidden).toBe(1);
		expect(shown.find((v) => v.effort === "packaging")!.needs_you.length).toBe(
			1,
		);
	});
});
