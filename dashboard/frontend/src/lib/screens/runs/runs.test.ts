// @vitest-environment jsdom
import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../../App.svelte";
import type { RunsResponse } from "../../../api-types";
import { type MountedApp, mountApp } from "../../../testing/mountApp";
import {
	localTime,
	RUNS_NOW,
	runJob,
	runPhase,
	runRow,
	runsResponse,
} from "../../../testing/runsFixture";

let app: MountedApp | undefined;
let requests: string[] = [];
const scrolled = vi.fn();

beforeEach(() => {
	window.location.hash = "#/runs";
	vi.useFakeTimers();
	vi.setSystemTime(RUNS_NOW);
	scrolled.mockClear();
	Element.prototype.scrollIntoView = scrolled;
	requests = [];
});

afterEach(() => {
	app?.unmount();
	app = undefined;
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

async function openRuns(
	body: RunsResponse | { error: string },
	status = 200,
): Promise<void> {
	vi.stubGlobal("fetch", async (url: string) => {
		const path = new URL(url, "http://x").pathname;
		requests.push(path);
		const json = (value: unknown, code = 200) =>
			new Response(JSON.stringify(value), {
				status: code,
				headers: { "content-type": "application/json" },
			});
		if (path === "/api/runs") return json(body, status);
		if (path === "/api/token") return json({ token: "t" });
		if (path === "/api/hub")
			return json({ work_next: [], needs_you: [], active_phases: [] });
		return json([]);
	});
	app = await mountApp(App);
}

const all = (selector: string) => [
	...document.querySelectorAll<HTMLElement>(selector),
];
const text = (selector: string) =>
	document.querySelector(selector)?.textContent?.replace(/\s+/g, " ").trim() ??
	"";

const older = Array.from({ length: 14 }, (_, index) =>
	runRow({
		run_id: `old-${index}`,
		started_at: localTime(5, 20 - index),
		ended_at: localTime(5, 20 - index, 10),
		outcome: index % 2 ? "cancelled" : "stopped",
		cause: index % 2 ? "" : "Store locked",
	}),
);

describe("Runs page", () => {
	it("shows a stopped phase with its reason and a prompt to copy", async () => {
		await openRuns(runsResponse([runRow({ ended_at: localTime(7, 19, 30) })]));
		const card = '[data-run-card="save-filters"]';
		expect(text(card)).toContain("Stopped 30 min ago");
		expect(text(card)).toContain("2 stops in a row");
		expect(text(card)).toContain("repair stopped after 3 rounds");
		expect(text(card)).toContain("1 of 3");
		expect(all(`${card} [data-copy-prompt]`)).toHaveLength(1);
		expect(requests).not.toContain("/api/snapshot");
	});

	it("shows a running phase with its stage and no prompt", async () => {
		await openRuns(
			runsResponse(
				[
					runRow({
						outcome: "running",
						cause: "",
						detail: "",
						started_at: localTime(7, 19),
						ended_at: null,
						jobs: [
							runJob({
								started_at: localTime(7, 19, 40),
								duration_s: null,
								tokens_total: null,
							}),
						],
					}),
				],
				[runPhase({ state: "running", stage: "verify", stops_in_a_row: 0 })],
			),
		);
		const card = '[data-run-state="running"]';
		expect(text(card)).toContain("Running the phase checks");
		expect(text(card)).toContain("Started 19:00, 1 h ago");
		expect(text(card)).toContain("3 h");
		expect(all(`${card} [data-copy-prompt]`)).toHaveLength(0);
		expect(text("[data-run]")).toContain("20 min so far");
	});

	it("says that nothing runs when each phase merged", async () => {
		await openRuns(
			runsResponse(
				[runRow({ outcome: "merged", cause: "" })],
				[runPhase({ state: "merged" })],
				3,
			),
		);
		expect(all("[data-run-card]")).toHaveLength(0);
		expect(text("[data-runs-active]")).toBe(
			"Nothing is running. The last run finished on Jan 6 at 10:00.",
		);
		expect(text("[data-runs-older]")).toBe("3 older runs not shown.");
	});

	it("shows no figure and no log when there are no runs", async () => {
		await openRuns(runsResponse([], []));
		expect(text("[data-runs-active]")).toBe("Nothing is running.");
		expect(all("[data-runs-figure], [data-run-log]")).toHaveLength(0);
	});

	it("filters the log and shows the rest on demand", async () => {
		await openRuns(runsResponse([runRow(), ...older]));
		expect(all("[data-run]")).toHaveLength(12);
		document.querySelector<HTMLElement>("[data-runs-more]")?.click();
		flushSync();
		expect(all("[data-run]")).toHaveLength(15);
		document.querySelector<HTMLElement>('[data-filter="cancelled"]')?.click();
		flushSync();
		expect(all("[data-run]")).toHaveLength(7);
		expect(all("[data-runs-more]")).toHaveLength(0);
	});

	it("opens the row of a selected bar even when a filter hides it", async () => {
		await openRuns(runsResponse([runRow(), ...older]));
		document.querySelector<HTMLElement>('[data-filter="cancelled"]')?.click();
		flushSync();
		document
			.querySelector<HTMLElement>('[data-bar="save-filters/old-12"]')
			?.click();
		await vi.advanceTimersByTimeAsync(0);
		flushSync();
		const row = document.querySelector<HTMLDetailsElement>(
			'[data-run="save-filters/old-12"]',
		);
		expect(row?.open).toBe(true);
		expect(scrolled.mock.contexts).toEqual([row?.querySelector("summary")]);
	});

	it("moves between the bars with the arrow keys as one tab stop", async () => {
		await openRuns(runsResponse([runRow(), ...older]));
		expect(all('[data-bar][tabindex="0"]')).toHaveLength(1);
		const last = document.querySelector<HTMLElement>(
			'[data-bar="save-filters/run-1"]',
		);
		last?.focus();
		last?.dispatchEvent(
			new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
		);
		flushSync();
		expect(document.activeElement?.getAttribute("data-bar")).toBe(
			"save-filters/old-0",
		);
		expect(text("[data-runs-readout]")).toBe(
			"20:00, Save the filters: Store locked, 10 min",
		);
		expect(all('[data-bar][tabindex="0"]')).toHaveLength(1);
	});

	it("reports a failed read", async () => {
		await openRuns({ error: "events.jsonl is damaged" }, 500);
		expect(text('main [role="alert"]')).toBe(
			"Runs unavailable. GET /api/runs failed: 500",
		);
	});
});
