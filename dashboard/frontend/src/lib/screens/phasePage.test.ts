// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PhaseResponse } from "../../api-types";
import {
	blueprint,
	phaseResponse,
	pullRequest,
	stagesAt,
} from "../../testing/phaseFixture";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "";
	vi.useFakeTimers();
	if (!globalThis.ResizeObserver) {
		globalThis.ResizeObserver = class {
			observe() {}
			unobserve() {}
			disconnect() {}
		};
	}
	window.matchMedia = (query: string) =>
		({
			matches: false,
			media: query,
			onchange: null,
			addListener() {},
			removeListener() {},
			addEventListener() {},
			removeEventListener() {},
			dispatchEvent() {
				return false;
			},
		}) as MediaQueryList;
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

let current: PhaseResponse = phaseResponse();

function building(): PhaseResponse {
	return phaseResponse(
		{ blueprint: blueprint() },
		{ current: "build", stages: stagesAt("build") },
	);
}

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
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
		],
		tasks: [],
		needs_you: [],
		backlog: [],
		position: "Continue phase-overview",
		...partial,
	} as EffortView;
}

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [effort({ effort: "dashboard" })],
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

async function mountApp(hash: string, payload: PhaseResponse = building()) {
	current = payload;
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, _init?: RequestInit) => {
			const url = String(input);
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			if (url.includes("/api/phase")) return json(current);
			return json(snapshot);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
	return fetchMock;
}

const PAGE = "#/phase/dashboard/phase-overview";

async function visit(hash: string) {
	window.location.hash = hash;
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await settle();
}

function text(selector: string): string {
	return document.querySelector(`main ${selector}`)?.textContent ?? "";
}

function selectedTabs(): (string | null)[] {
	return [...document.querySelectorAll("main [data-phase-tab]")]
		.filter((el) => el.getAttribute("aria-selected") === "true")
		.map((el) => el.getAttribute("data-phase-tab"));
}

describe("phase page", () => {
	it("R1 the phase route renders in the main pane and not in a dialog", async () => {
		await mountApp(PAGE);
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector('[role="dialog"]')).toBeNull();
	});

	it("R1 the header shows the title and state", async () => {
		await mountApp(PAGE);
		expect(text("[data-phase-title]").trim()).toBe("Phase overview UI");
		expect(text("[data-phase-state]")).toMatch(/in progress/i);
	});

	it("R1 the stepper shows six stages with the current one marked", async () => {
		await mountApp(PAGE);
		const steps = [...document.querySelectorAll("main [data-stage]")];
		expect(steps.map((el) => el.getAttribute("data-stage"))).toEqual([
			"plan",
			"build",
			"verify",
			"land",
			"merge",
			"close",
		]);
		expect(steps.map((el) => el.getAttribute("data-state"))).toEqual([
			"done",
			"current",
			"pending",
			"pending",
			"pending",
			"pending",
		]);
		expect(steps[0]?.querySelector(".sr-only")?.textContent?.trim()).toBe(
			"done",
		);
	});

	it("R1 the page shows the Next line and the PR fallback", async () => {
		await mountApp(PAGE);
		expect(text("[data-phase-next]")).toContain("Wait for the build");
		expect(text("[data-phase-pr]")).toContain("No pull request yet");
	});

	it("R1 a draft PR shows its badge and the blocker card", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "land",
					stages: stagesAt("land", true),
					pull_request: pullRequest("draft"),
					blockers: {
						items: ["test-canon fails"],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
		);
		expect(text("[data-phase-pr]")).toContain("Draft #170");
		expect(text("[data-phase-blockers]")).toContain("Draft PR blockers");
		expect(text("[data-phase-blockers]")).toContain("test-canon fails");
		expect(
			document
				.querySelector('main [data-stage="land"]')
				?.getAttribute("data-state"),
		).toBe("blocked");
	});

	it("a done phase shows its notes on Overview and what landed on Proof", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{
					state: "done",
					blueprint: blueprint({
						outcome: {
							landed: "- shipped **it**",
							deviations: "- one\n- two",
							deferred: "- later",
							met_exit_criteria: "",
						},
					}),
				},
				{
					current: "close",
					stages: stagesAt("done"),
					pull_request: pullRequest("merged", 163),
				},
			),
		);
		expect(text("[data-phase-pr]")).toContain("⇄ Merged #163");
		expect(document.querySelector("main [data-phase-next]")).toBeNull();
		const lists = [...document.querySelectorAll("main [data-outcome-list]")];
		expect(
			lists.map((el) => [
				el.querySelector("h2")?.textContent?.trim(),
				[...el.querySelectorAll("li")].map((li) => li.textContent?.trim()),
			]),
		).toEqual([
			["Worth knowing", ["one", "two"]],
			["Left for later", ["later"]],
		]);
		await visit(`${PAGE}/tab/proof`);
		expect(
			document.querySelector("main [data-outcome-landed] strong")?.textContent,
		).toBe("it");
	});

	it("R1 an open phase shows no Outcome", async () => {
		await mountApp(PAGE);
		expect(document.querySelector("main [data-phase-outcome]")).toBeNull();
	});

	it("R3 the page shows the four tabs with one empty panel", async () => {
		await mountApp(PAGE);
		const tabs = [...document.querySelectorAll("main [data-phase-tab]")].map(
			(el) => el.getAttribute("data-phase-tab"),
		);
		expect(tabs).toEqual(["build", "contract", "plan", "proof"]);
		const panels = document.querySelectorAll("main [data-phase-panel]");
		expect(panels).toHaveLength(1);
		expect(panels[0]?.getAttribute("data-phase-panel")).toBe("build");
	});

	it("R3 the default tab follows the stage", async () => {
		await mountApp(PAGE);
		expect(selectedTabs()).toEqual(["build"]);
	});

	it("R3 the default tab stays Overview at the merge stage", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{ current: "merge", stages: stagesAt("merge") },
			),
		);
		expect(selectedTabs()).toEqual(["build"]);
	});

	it("R3 a tab in the URL overrides the default", async () => {
		await mountApp(`${PAGE}/tab/plan`);
		expect(selectedTabs()).toEqual(["plan"]);
		expect(
			document
				.querySelector("main [data-phase-panel]")
				?.getAttribute("data-phase-panel"),
		).toBe("plan");
	});

	it("R3 an unknown URL tab falls back to the default", async () => {
		await mountApp(`${PAGE}/tab/decisions`);
		expect(selectedTabs()).toEqual(["build"]);
	});

	it("R3 clicking a tab writes it to the URL", async () => {
		await mountApp(PAGE);
		document
			.querySelector<HTMLElement>('main [data-phase-tab="proof"]')
			?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
		document
			.querySelector<HTMLElement>('main [data-phase-tab="proof"]')
			?.click();
		await settle();
		expect(window.location.hash).toBe(`${PAGE}/tab/proof`);
	});

	it("R8 a phase without a blueprint shows three read-only sections and no tabs", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{
					blueprint: null,
					body: "Old phase body",
					spec_body: "## Requirements\n\nR1: old spec",
					design_body: "Old design",
				},
				{ current: "build", stages: stagesAt("build") },
			),
		);
		const sections = [
			...document.querySelectorAll("main [data-phase-section]"),
		].map((el) => el.getAttribute("data-phase-section"));
		expect(sections).toEqual(["phase", "specification", "design"]);
		expect(text('[data-phase-section="phase"]')).toContain("Old phase body");
		expect(text('[data-phase-section="specification"]')).toContain("old spec");
		expect(text('[data-phase-section="design"]')).toContain("Old design");
		expect(document.querySelector("main [data-phase-tabs]")).toBeNull();
		expect(document.querySelector("main [data-phase-stepper]")).toBeNull();
		expect(document.querySelector("main [data-requirements]")).toBeNull();
	});

	it("R9 the retired requirement hash opens the phase page", async () => {
		await mountApp("#/requirement/dashboard/phase-overview/R1");
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector('[role="dialog"]')).toBeNull();
		expect(window.location.hash).toBe(PAGE);
	});

	it("R9 the page shows no retired chips, requirement buttons, or task table", async () => {
		await mountApp(PAGE);
		for (const selector of [
			"[data-phase-chips]",
			"[data-phase-reqs]",
			"[data-phase-req]",
			"[data-task-table]",
			"[data-status-tabs]",
			"[data-evidence-board]",
		]) {
			expect(document.querySelector(`main ${selector}`)).toBeNull();
		}
	});

	it("shows the unavailable note when progress is omitted", async () => {
		await mountApp(PAGE, phaseResponse({ blueprint: blueprint() }, null));
		expect(text("[data-progress-unavailable]").trim()).toBe(
			"Phase progress is unavailable.",
		);
	});

	it("groups multiple check blockers into a summary with the names in a panel", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "land",
					stages: stagesAt("land", true),
					pull_request: pullRequest("draft"),
					blockers: {
						items: [
							"missing check-at-head:test-canon: exited 1",
							"missing check-at-head:test-dashboard: no check-run at head",
							"missing reviewer-pass-at-head: no review check-run",
						],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
		);
		expect(text("[data-phase-blockers]")).toContain(
			"2 checks failing or not yet run at HEAD",
		);
		expect(text("[data-phase-blockers]")).toContain(
			"Review not passing — no review check-run",
		);
		const button = document.querySelector<HTMLButtonElement>(
			"main [data-blocker-checks]",
		);
		expect(button?.textContent).toBe("Show 2 checks");
		button?.click();
		await settle();
		const checks = document.querySelector("[data-blocker-check-list]");
		expect(checks?.textContent).toContain("test-canon");
		expect(checks?.textContent).toContain("not run at HEAD");
	});

	it("renders duplicate check blocker names without crashing", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "land",
					stages: stagesAt("land", true),
					pull_request: pullRequest("draft"),
					blockers: {
						items: [
							"missing check-at-head:test-canon: exited 1",
							"missing check-at-head:test-canon: timed out",
						],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
		);
		document
			.querySelector<HTMLButtonElement>("main [data-blocker-checks]")
			?.click();
		await settle();
		const items = [
			...document.querySelectorAll("[data-blocker-check-list] li"),
		].map((el) => el.textContent?.trim());
		expect(items).toHaveLength(2);
		expect(items[0]).toContain("test-canon");
		expect(items[0]).toContain("exited 1");
		expect(items[1]).toContain("test-canon");
		expect(items[1]).toContain("timed out");
	});

	it("R29 the page writes nothing to the store", async () => {
		const fetchMock = await mountApp(PAGE);
		for (const tab of ["contract", "plan", "build", "proof"]) {
			await visit(`${PAGE}/tab/${tab}`);
		}
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector("main [data-write-action]")).toBeNull();
		const writes = fetchMock.mock.calls.filter(([, init]) => {
			const method = (init?.method ?? "GET").toUpperCase();
			return method !== "GET";
		});
		expect(writes).toEqual([]);
	});
});
