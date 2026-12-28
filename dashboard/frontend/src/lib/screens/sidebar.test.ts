// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AreasResponse } from "../../api-types";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;
let needs: { id: string }[] = [];

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "";
	needs = [];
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
				total: 2,
			},
		],
		tasks: [],
		needs_you: [],
		backlog: [],
		...partial,
	} as EffortView;
}

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [effort({ effort: "dashboard", area: "billing" })],
} as Snapshot;

const areas: AreasResponse = [
	{
		subject: "billing",
		title: "Billing",
		scope: "Invoices and payment flows.",
		icon: "",
		open_count: 0,
		ideas: [],
	},
];

const phasePayload = {
	detail: {
		subject: "phase-overview",
		title: "Phase overview UI",
		effort: "dashboard",
		state: "in_progress",
		body: "Phase notes body",
		spec_body: "",
		tasks: [],
	},
};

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
			if (url.includes("/api/artifacts")) return json([]);
			if (url.includes("/api/ideas")) return json([]);
			if (url.includes("/api/areas")) return json(areas);
			if (url.includes("/api/hub"))
				return json({ work_next: [], needs_you: needs, active_phases: [] });
			if (url.includes("/api/phase")) return json(phasePayload);
			return json(snapshot);
		}),
	);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

function tabs(): { label: string; href: string | null }[] {
	return [
		...document.querySelectorAll<HTMLElement>("[data-sidebar] [data-tab]"),
	].map((a) => ({
		label: a.querySelector(".side-label")?.textContent ?? "",
		href: a.getAttribute("href"),
	}));
}

function currentTab(): (string | undefined)[] {
	return [
		...document.querySelectorAll<HTMLElement>(
			"[data-sidebar] [aria-current='page']",
		),
	].map((tab) => tab.dataset.tab);
}

describe("sidebar", () => {
	it("lists every section with its name in the page", async () => {
		await mountApp("");
		expect(tabs()).toEqual([
			{ label: "Work", href: "#/" },
			{ label: "Runs", href: "#/runs" },
			{ label: "Shipped", href: "#/shipped" },
			{ label: "Areas", href: "#/areas" },
			{ label: "Ideas", href: "#/ideas" },
			{ label: "Repairs", href: "#/repairs" },
			{ label: "Artifacts", href: "#/artifacts" },
		]);
	});

	it.each([
		["", "work"],
		["#/runs", "runs"],
		["#/shipped", "shipped"],
		["#/areas", "product"],
		["#/effort/dashboard", "product"],
		["#/phase/dashboard/phase-overview", "product"],
		["#/ideas?area=dashboard", "ideas"],
		["#/artifacts", "artifacts"],
	])("marks one section current on %s", async (hash, tab) => {
		await mountApp(hash);
		expect(currentTab()).toEqual([tab]);
	});

	it("shows how many items need the reader on a page other than Work", async () => {
		needs = [{ id: "a" }, { id: "b" }];
		await mountApp("#/ideas");
		expect(document.querySelector("[data-needs-count]")?.textContent).toBe(
			"2 need you",
		);
	});

	it("shows no count when nothing needs the reader", async () => {
		await mountApp("#/ideas");
		expect(document.querySelector("[data-needs-count]")).toBeNull();
	});

	it("legacy Architecture bookmarks open Areas", async () => {
		await mountApp("#/architecture");
		expect(currentTab()).toEqual(["product"]);
		expect(window.location.hash).toBe("#/areas");
	});

	it("the hub has no breadcrumb and no Areas link of its own", async () => {
		await mountApp("");
		expect(document.querySelector("[data-breadcrumb]")).toBeNull();
		expect(
			document.querySelector("main [data-hub] a[href='#/areas']"),
		).toBeNull();
	});
});
