// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeliverResponse, PhaseResponse, TaskRow } from "../../api-types";
import { deliver } from "../../testing/deliverFixture";
import { FakeEventSource } from "../../testing/fakeEventSource";
import {
	blueprint,
	phaseResponse,
	stagesAt,
	taskRow,
} from "../../testing/phaseFixture";
import type { Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;
let token = "tok-1";
let deliverBody: DeliverResponse | Error = deliver({});
let deliverDelay = 0;
let phaseDelay = 0;
let tasks: TaskRow[] = [];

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
		{ blueprint: blueprint(), tasks },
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
		if (url.includes("/api/phase")) {
			if (phaseDelay) await new Promise((r) => setTimeout(r, phaseDelay));
			return json(phaseBody());
		}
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
	phaseDelay = 0;
	tasks = [];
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
	it.each([0, 1, 2, 4])(
		"R2 renders the Build route with %s tasks",
		async (size) => {
			tasks = Array.from({ length: size }, (_, i) =>
				taskRow(`node-${i}`, { wave: i + 1 }),
			);
			await start(BUILD);
			expect(document.querySelectorAll("main [data-work-card]")).toHaveLength(
				size,
			);
			expect(!!document.querySelector("main [data-build-empty]")).toBe(
				size === 0,
			);
			expect(!!document.querySelector("main .svelte-flow")).toBe(size > 0);
		},
	);

	it("R2 activates a node and retains selection on a same-phase refresh", async () => {
		tasks = [taskRow("a", { runner: "codex-mini", status: "done" })];
		await start(BUILD);
		const node = document.querySelector<HTMLButtonElement>(
			'[data-work-card="a"]',
		);
		node?.click();
		await settle();
		const drawer = () => document.querySelector("[data-build-drawer]");
		const attempts = drawer()?.querySelector<HTMLElement>(
			"#drawer-tab-attempts",
		);
		attempts?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
		attempts?.click();
		await settle();
		expect(drawer()?.textContent).toContain("codex-mini");
		expect(node?.getAttribute("aria-pressed")).toBe("true");
		expect(
			document.querySelector("main [data-tab-build]")?.textContent,
		).not.toContain("·");
		expect(
			document.querySelector("main [data-tab-build] .graph-signal"),
		).toBeNull();
		const stage = document.querySelector<HTMLElement>(
			"main [data-build-canvas] .task-graph-stage",
		);
		expect(stage?.style.height).toBe("");
		tasks = [taskRow("a", { runner: "codex-std", status: "done" })];
		token = "tok-2";
		FakeEventSource.emit("tok-2");
		await tick();
		expect(drawer()?.textContent).toContain("codex-std");
		drawer()
			?.querySelector<HTMLButtonElement>("[data-inspector-close]")
			?.click();
		await settle();
		expect(drawer()).toBeNull();
	});

	it("R1 renders a pan and zoom canvas with controls whose size ignores task count", async () => {
		tasks = [taskRow("a", { wave: 1 })];
		await start(BUILD);
		const small = document.querySelector<HTMLElement>("main .task-graph-flow");
		expect(small?.querySelector(".svelte-flow__pane.draggable")).not.toBeNull();
		expect(
			document.querySelectorAll("main .svelte-flow__controls button").length,
		).toBeGreaterThanOrEqual(3);
		const smallStyle = small?.getAttribute("style") ?? "";
		unmount(mounted as ReturnType<typeof mount>);
		mounted = undefined;
		document.body.innerHTML = "";
		tasks = Array.from({ length: 14 }, (_, i) =>
			taskRow(`node-${i}`, { wave: (i % 3) + 1 }),
		);
		await start(BUILD);
		const large = document.querySelector<HTMLElement>("main .task-graph-flow");
		expect(large?.getAttribute("style") ?? "").toBe(smallStyle);
		expect(large?.style.height).toBe("");
	});

	it("R1 opens the inspector over the canvas without a second column", async () => {
		tasks = [taskRow("a", { runner: "codex-mini", status: "done" })];
		await start(BUILD);
		document.querySelector<HTMLButtonElement>('[data-work-card="a"]')?.click();
		await settle();
		const split = document.querySelector("[data-build-graph-split]");
		expect(split?.classList.contains("drawer-open")).toBe(false);
		expect(
			split
				?.querySelector("[data-build-canvas]")
				?.contains(split.querySelector("[data-build-drawer]")),
		).toBe(false);
		expect(
			document.querySelector<HTMLButtonElement>('[data-work-card="a"]')
				?.tabIndex,
		).not.toBe(-1);
	});

	it("R2 shows status, title, then model, size, duration and cost without separators", async () => {
		tasks = [
			taskRow("a", {
				title:
					"A very long task title that needs to wrap over two lines of text",
				runner: "claude-sonnet-5-5",
				status: "done",
				size: "M",
				cost_usd: 0.88,
				job_duration_s: 542,
			}),
		];
		await start(BUILD);
		const node = document.querySelector<HTMLElement>('[data-work-card="a"]');
		const rows = Array.from(node?.children ?? [])
			.filter((el) => el.tagName === "SPAN")
			.map((el) => el.classList[0]);
		expect(rows).toEqual(["bn-top", "bn-title", "bn-meta"]);
		expect(node?.querySelector(".bn-status")?.textContent).toBe("Done");
		const meta = Array.from(
			node?.querySelectorAll(".bn-meta > span") ?? [],
		).map((el) => el.textContent);
		expect(meta[0]).toBe("Sonnet 5.5");
		expect(meta).toContain("$0.88");
		const build = document.querySelector("main [data-tab-build]");
		expect(build?.textContent).not.toMatch(/[·•●]/);
		expect(build?.querySelector(".graph-signal")).toBeNull();
	});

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
		FakeEventSource.emit("tok-2");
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
		FakeEventSource.emit("tok-2");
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
		FakeEventSource.emit("tok-9");
		await tick();
		await tick();
		expect(count("/api/deliver")).toBe(after);
	});

	it("R1 publishes a live refresh that outlasts the revalidation interval", async () => {
		await start(BUILD);
		const before = count("/api/deliver");
		deliverBody = deliver(
			{ status: "waiting", waiting_reason: "quota" },
			{ cost_usd: 3 },
		);
		deliverDelay = 7000;
		await tick();
		await tick();
		await tick();
		expect(count("/api/deliver")).toBe(before + 1);
		expect(bar()?.getAttribute("data-run-state")).toBe("running");
		await vi.advanceTimersByTimeAsync(7000);
		flushSync();
		expect(count("/api/deliver")).toBe(before + 1);
		expect(bar()?.getAttribute("data-run-state")).toBe("waiting");
		expect(metric("cost")).toBe("$3.00");
	});

	it("R1 publishes deliver telemetry while the phase read is still in flight", async () => {
		await start(BUILD);
		deliverBody = deliver({ status: "stopped" }, { cost_usd: 4 });
		phaseDelay = 7000;
		await tick();
		await tick();
		await tick();
		await vi.advanceTimersByTimeAsync(0);
		flushSync();
		expect(bar()?.getAttribute("data-run-state")).toBe("stopped");
		expect(metric("cost")).toBe("$4.00");
		await vi.advanceTimersByTimeAsync(7000);
		flushSync();
		expect(bar()?.getAttribute("data-run-state")).toBe("stopped");
	});

	it("R1 retries a failed first read while the token stays unchanged", async () => {
		deliverBody = new Error("boom");
		await start(BUILD);
		expect(document.querySelector("main [data-build-error]")).not.toBeNull();
		expect(bar()).toBeNull();
		const failed = count("/api/deliver");
		deliverBody = deliver({});
		await tick();
		expect(count("/api/deliver")).toBe(failed + 1);
		expect(bar()?.getAttribute("data-run-state")).toBe("running");
		expect(document.querySelector("main [data-build-error]")).toBeNull();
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
