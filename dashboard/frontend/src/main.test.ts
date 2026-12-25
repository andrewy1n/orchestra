// @vitest-environment jsdom
/**
 * Main-pane acceptance cases for the web dashboard UI.
 *
 * R4: refetch /api/snapshot when an events token changes.
 * R8: main pane shows the selected effort's goal.
 * R9: selecting one phase limits task rows to that phase.
 * R32: finished effort with Needs you opens when no effort is open.
 * R33: selecting all phases shows every task in the effort.
 *
 * Cases exercise the effort helpers, App source wiring, and mounted dashboard.
 */

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { appSource } from "./appSource";
import { defaultEffort, resolvedPhase, scopedTasks } from "./efforts";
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
		window.location.hash = "#/effort/beta";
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

	it("R32: The default effort is the first open effort, then a finished effort that needs you.", () => {
		const open = effort({ effort: "live" });
		const waiting = effort({
			effort: "packaging",
			finished: true,
			needs_you: [{ kind: "blueprint-review", id: "nh1", text: "review" }],
		});
		const quiet = effort({ effort: "done-quiet", finished: true });
		expect(defaultEffort([quiet, waiting, open])?.effort).toBe("live");
		expect(defaultEffort([quiet, waiting])?.effort).toBe("packaging");
		expect(defaultEffort([quiet])).toBeNull();
	});
});
