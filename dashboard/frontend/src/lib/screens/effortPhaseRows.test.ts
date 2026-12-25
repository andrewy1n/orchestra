// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeEventSource } from "../../testing/fakeEventSource";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "";
	vi.useFakeTimers();
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
		goal: "Ship invoicing",
		kind: "deliver",
		finished: false,
		area: "",
		phases: [],
		tasks: [],
		needs_you: [],
		backlog: [],
		...partial,
	} as EffortView;
}

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [
		effort({
			effort: "invoicing",
			phases: [
				{
					subject: "draft",
					title: "Draft invoices",
					ordinal: 1,
					state: "done",
					done: 2,
					total: 2,
				},
				{
					subject: "send",
					title: "Send invoices",
					ordinal: 2,
					state: "in_progress",
					done: 1,
					total: 4,
				},
				{
					subject: "remind",
					title: "Remind payers",
					ordinal: 3,
					state: "planned",
					done: 0,
					total: 0,
				},
			],
			tasks: [
				{
					id: "t1",
					subject: "t1",
					title: "Render PDF",
					phase: "send",
					status: "running",
					wave: 1,
					depends_on: [],
					waits_on: [],
				},
			],
		}),
	],
} as Snapshot;

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountApp(hash: string) {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/artifacts")) return json([]);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			return json(snapshot);
		}),
	);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

function rows(): HTMLElement[] {
	return [...document.querySelectorAll<HTMLElement>("main [data-phase-row]")];
}

function openList(): void {
	document.querySelector<HTMLElement>('[data-act="list-phases"]')?.click();
	flushSync();
}

describe("effort page phase rows", () => {
	it("R21 the full list of the effort page shows the phases as rows with a progress bar", async () => {
		await mountApp("#/effort/invoicing");
		openList();
		expect(rows().map((el) => el.getAttribute("data-phase-row"))).toEqual([
			"remind",
			"send",
			"draft",
		]);
		for (const row of rows()) {
			expect(
				row.querySelector('progress, [role="progressbar"]'),
				row.getAttribute("data-phase-row") ?? "",
			).not.toBeNull();
		}
		expect(rows().map((el) => el.textContent)).toEqual([
			expect.stringContaining("Remind payers"),
			expect.stringContaining("Send invoices"),
			expect.stringContaining("Draft invoices"),
		]);
	});

	it("R22 a phase row links to the phase page", async () => {
		await mountApp("#/effort/invoicing");
		openList();
		const hrefs = rows().map((row) =>
			(row.closest("a") ?? row.querySelector("a"))?.getAttribute("href"),
		);
		expect(hrefs).toEqual([
			"#/phase/invoicing/remind",
			"#/phase/invoicing/send",
			"#/phase/invoicing/draft",
		]);
	});

	it("R23 the effort page has no task table", async () => {
		await mountApp("#/effort/invoicing");
		expect(document.querySelector("main [data-effort-title]")).not.toBeNull();
		expect(document.querySelector("[data-task-table]")).toBeNull();
		expect(document.querySelector("main [data-task]")).toBeNull();
	});

	it("R24 the effort page has no status tabs", async () => {
		await mountApp("#/effort/invoicing");
		expect(document.querySelector("main [data-effort-title]")).not.toBeNull();
		expect(document.querySelector("[data-status-tabs]")).toBeNull();
		expect(document.querySelector("main [data-tab]")).toBeNull();
	});

	it("marks a phase done only when canon state is done", async () => {
		const mixed = {
			token: "tok-1",
			generated_at: "2026-01-01T00:00:00Z",
			efforts: [
				effort({
					effort: "invoicing",
					phases: [
						{
							subject: "verifying",
							title: "Awaiting verify",
							ordinal: 1,
							state: "in_progress",
							done: 2,
							total: 2,
						},
						{
							subject: "shipped",
							title: "Shipped",
							ordinal: 2,
							state: "done",
							done: 2,
							total: 2,
						},
					],
				}),
			],
		} as Snapshot;
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/areas")) return json([]);
				if (url.includes("/api/artifacts")) return json([]);
				if (url.includes("/api/journal")) return json({ open: [], rest: [] });
				return json(mixed);
			}),
		);
		window.location.hash = "#/effort/invoicing";
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();
		openList();

		const verifying = document.querySelector('[data-phase-row="verifying"]');
		const shipped = document.querySelector('[data-phase-row="shipped"]');
		expect(verifying?.classList.contains("done")).toBe(false);
		expect(shipped?.classList.contains("done")).toBe(true);
	});

	it("resets the phase filter when navigating to another effort", async () => {
		const manyPhases = Array.from({ length: 9 }, (_, idx) => ({
			subject: `p${idx + 1}`,
			title: `Phase ${idx + 1}`,
			ordinal: idx + 1,
			state: "in_progress",
			done: 0,
			total: 1,
		}));
		const twoEfforts = {
			token: "tok-1",
			generated_at: "2026-01-01T00:00:00Z",
			efforts: [
				effort({ effort: "first", phases: manyPhases }),
				effort({
					effort: "second",
					phases: [
						{
							subject: "alpha",
							title: "Alpha",
							ordinal: 1,
							state: "in_progress",
							done: 0,
							total: 1,
						},
					],
				}),
			],
		} as Snapshot;
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/areas")) return json([]);
				if (url.includes("/api/artifacts")) return json([]);
				if (url.includes("/api/journal")) return json({ open: [], rest: [] });
				return json(twoEfforts);
			}),
		);
		window.location.hash = "#/effort/first";
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();

		const filter = document.querySelector<HTMLInputElement>(
			'input[aria-label="Filter phases"]',
		)!;
		filter.value = "Phase 1";
		filter.dispatchEvent(new Event("input", { bubbles: true }));
		flushSync();
		expect(rows().map((r) => r.getAttribute("data-phase-row"))).toEqual(["p1"]);

		window.location.hash = "#/effort/second";
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		await settle();
		expect(rows()).toEqual([]);
		expect(document.querySelector('main [data-stop="alpha"]')).not.toBeNull();
	});

	it("preserves the typed phase filter across snapshot token refreshes on the same effort", async () => {
		let currentToken = "tok-1";
		let snapshotFetches = 0;
		const manyPhases = Array.from({ length: 9 }, (_, idx) => ({
			subject: `p${idx + 1}`,
			title: `Phase ${idx + 1}`,
			ordinal: idx + 1,
			state: "in_progress",
			done: 0,
			total: 1,
		}));
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/areas")) return json([]);
				if (url.includes("/api/projects")) return json([]);
				if (url.includes("/api/artifacts")) return json([]);
				if (url.includes("/api/journal")) return json({ open: [], rest: [] });
				snapshotFetches += 1;
				return json({
					token: currentToken,
					generated_at: "2026-01-01T00:00:00Z",
					efforts: [effort({ effort: "first", phases: manyPhases })],
				} as Snapshot);
			}),
		);
		window.location.hash = "#/effort/first";
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();
		expect(snapshotFetches).toBe(1);

		const filter = document.querySelector<HTMLInputElement>(
			'input[aria-label="Filter phases"]',
		)!;
		filter.value = "Phase 2";
		filter.dispatchEvent(new Event("input", { bubbles: true }));
		flushSync();
		expect(rows().map((r) => r.getAttribute("data-phase-row"))).toEqual(["p2"]);

		currentToken = "tok-2";
		FakeEventSource.emit("tok-2");
		await settle();

		expect(snapshotFetches).toBeGreaterThanOrEqual(2);
		expect(filter.value).toBe("Phase 2");
		expect(rows().map((r) => r.getAttribute("data-phase-row"))).toEqual(["p2"]);
	});
});
