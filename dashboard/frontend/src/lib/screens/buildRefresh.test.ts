// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeliverResponse, PhaseResponse } from "../../api-types";
import { deliver } from "../../testing/deliverFixture";
import { blueprint, phaseResponse, stagesAt } from "../../testing/phaseFixture";
import type { Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;
let token = "tok-1";
let deliverBody: DeliverResponse | Error = deliver({});
let deliverDelay = 0;

const snapshot = (): Snapshot =>
	({
		token,
		generated_at: "2026-01-01T00:00:00Z",
		efforts: [
			{
				effort: "dashboard",
				goal: "",
				kind: "deliver",
				finished: false,
				area: "",
				phases: [
					{
						subject: "phase-overview",
						title: "Phase overview UI",
						ordinal: 1,
						state: "in_progress",
						done: 1,
						total: 3,
					},
					{
						subject: "other-phase",
						title: "Other",
						ordinal: 2,
						state: "in_progress",
						done: 0,
						total: 1,
					},
				],
				tasks: [],
				needs_you: [],
				backlog: [],
				position: "",
			},
		],
	}) as unknown as Snapshot;

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

const phaseBody = (): PhaseResponse =>
	phaseResponse(
		{ blueprint: blueprint() },
		{ current: "build", stages: stagesAt("build") },
	);

let calls: string[] = [];

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function start(hash: string) {
	calls = [];
	const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
		const url = String(input);
		calls.push(url);
		if (url.includes("/api/token")) return json({ token });
		if (url.includes("/api/areas")) return json([]);
		if (url.includes("/api/journal")) return json({ open: [], rest: [] });
		if (url.includes("/api/phase")) return json(phaseBody());
		if (url.includes("/api/deliver")) {
			if (deliverDelay) await new Promise((r) => setTimeout(r, deliverDelay));
			if (deliverBody instanceof Error)
				return new Response("x", { status: 500 });
			return json(deliverBody);
		}
		return json(snapshot());
	});
	vi.stubGlobal("fetch", fetchMock);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

async function visit(hash: string) {
	window.location.hash = hash;
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await settle();
}

async function tick() {
	await vi.advanceTimersByTimeAsync(2000);
	flushSync();
	await settle();
}

const count = (needle: string) =>
	calls.filter((c) => c.includes(needle)).length;
const BUILD = "#/phase/dashboard/phase-overview/tab/build";
const bar = () => document.querySelector("main [data-build-status]");
const metric = (name: string) =>
	document.querySelector(`main [data-metric="${name}"] b`)?.textContent;

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "";
	token = "tok-1";
	deliverBody = deliver({});
	deliverDelay = 0;
	vi.useFakeTimers();
	globalThis.ResizeObserver ??= class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
	window.matchMedia = (query: string) =>
		({
			matches: false,
			media: query,
			addEventListener() {},
			removeEventListener() {},
		}) as unknown as MediaQueryList;
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("build refresh", () => {
	it("R1 shows run status and totals from the deliver response", async () => {
		await start(BUILD);
		expect(bar()?.getAttribute("data-run-state")).toBe("running");
		expect(
			document.querySelector("main [data-run-meta]")?.textContent,
		).toContain("PID 48219");
		expect(metric("cost")).toBe("$1.84");
		expect(metric("tokens")).toBe("2.1M");
	});

	it("R1 advances elapsed time locally without a request", async () => {
		await start(BUILD);
		const before = count("/api/deliver");
		await vi.advanceTimersByTimeAsync(1000);
		flushSync();
		expect(metric("elapsed")).toBe("14m 23s");
		expect(count("/api/deliver")).toBe(before);
	});

	it("R1 refetches on a token change and keeps the bar visible", async () => {
		await start(BUILD);
		deliverBody = deliver(
			{ status: "waiting", waiting_reason: "quota" },
			{ cost_usd: 2.5 },
		);
		token = "tok-2";
		deliverDelay = 500;
		await vi.advanceTimersByTimeAsync(2000);
		flushSync();
		expect(bar()).not.toBeNull();
		await vi.advanceTimersByTimeAsync(1000);
		flushSync();
		expect(bar()?.getAttribute("data-run-state")).toBe("waiting");
		expect(metric("cost")).toBe("$2.50");
	});

	it("R1 revalidates a live run on unchanged ticks within a bound", async () => {
		await start(BUILD);
		const before = count("/api/deliver");
		await tick();
		await tick();
		expect(count("/api/deliver")).toBe(before);
		deliverBody = deliver({ status: "stopped" });
		await tick();
		expect(count("/api/deliver")).toBe(before + 1);
		expect(bar()?.getAttribute("data-run-state")).toBe("stopped");
		await tick();
		await tick();
		await tick();
		expect(count("/api/deliver")).toBe(before + 1);
	});

	it("R1 shows an error and keeps the last status when a refresh fails", async () => {
		await start(BUILD);
		deliverBody = new Error("boom");
		token = "tok-2";
		await tick();
		expect(document.querySelector("main [data-build-error]")).not.toBeNull();
		expect(bar()).not.toBeNull();
	});

	it("R1 shows no run for an empty historical phase", async () => {
		deliverBody = deliver(null, { cost_usd: 0, elapsed_s: 0, tokens_total: 0 });
		await start(BUILD);
		expect(bar()?.getAttribute("data-run-state")).toBe("no run");
		expect(document.querySelector("main [data-tab-build]")).not.toBeNull();
	});

	it("R1 issues no telemetry requests off the Build tab", async () => {
		await start("#/phase/dashboard/phase-overview/tab/plan");
		await tick();
		await tick();
		expect(count("/api/deliver")).toBe(0);
		await visit(BUILD);
		expect(count("/api/deliver")).toBe(1);
		await visit("#/phase/dashboard/phase-overview/tab/plan");
		const after = count("/api/deliver");
		token = "tok-9";
		await tick();
		await tick();
		expect(count("/api/deliver")).toBe(after);
	});

	it("R1 drops a slow response after navigating to another phase", async () => {
		deliverDelay = 3000;
		await start(BUILD);
		await visit("#/phase/dashboard/other-phase/tab/build");
		deliverDelay = 0;
		deliverBody = deliver({ pid: 777 });
		await settle();
		await vi.advanceTimersByTimeAsync(4000);
		flushSync();
		expect(
			document.querySelector("main [data-run-meta]")?.textContent,
		).toContain("PID 777");
	});
});
