// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AreasResponse } from "../../api-types";
import { areaHref, effortHref } from "../../detail";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;
let served: Snapshot | undefined;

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
	served = undefined;
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

function need(id: string, text: string) {
	return {
		id,
		kind: "needs-human",
		next: "",
		phase: "",
		record_type: "finding",
		requirement: "",
		result: "",
		revision: "",
		status: "open",
		subject: id,
		task_id: "",
		text,
	};
}

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
		goal: "",
		kind: "deliver",
		finished: false,
		area: "billing",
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
			effort: "invoices",
			needs_you: [need("n1", "needs-human on p1: Confirm the tax rate")],
			backlog: [
				{ id: "b1", subject: "b1", text: "Backlog item", status: "open" },
			],
		}),
		effort({ effort: "refunds", kind: "repair" }),
	],
} as Snapshot;

const areas: AreasResponse = [
	{
		subject: "billing",
		title: "Billing",
		scope: "Invoices and payment flows.",
		open_count: 0,
		ideas: [],
	},
];

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

function stubFetch() {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/token")) return json({ token: snapshot.token });
			if (url.includes("/api/areas")) return json(areas);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			return json(served ?? snapshot);
		}),
	);
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountAt(hash: string) {
	stubFetch();
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

const SIDE_PANELS = [
	"[data-side-needs]",
	"[data-side-backlog]",
	"[data-side-journal-teaser]",
];

describe("side panels by level", () => {
	it("R15 the product index has no side panels", async () => {
		await mountAt("#/areas");
		expect(document.querySelector("[data-product-index]")).toBeTruthy();
		for (const selector of SIDE_PANELS) {
			expect(document.querySelector(selector)).toBeNull();
		}
		expect(document.querySelector("aside.side")).toBeNull();
	});

	it("R15 the area page has no side panels and one Needs-you list", async () => {
		await mountAt(areaHref("billing"));
		expect(document.querySelector("[data-area-screen]")).toBeTruthy();
		for (const selector of SIDE_PANELS) {
			expect(document.querySelector(selector)).toBeNull();
		}
		expect(document.querySelectorAll("[data-area-needs]")).toHaveLength(1);
		expect(document.querySelector("aside.side")).toBeNull();
	});

	it("R15 the effort page renders Needs you, Backlog, and Journal inline when present and omits empty panels", async () => {
		await mountAt(effortHref("invoices"));
		expect(document.querySelector("aside.side")).toBeNull();
		expect(document.querySelector("[data-side-needs]")).toBeTruthy();
		expect(document.querySelector("[data-side-backlog]")).toBeTruthy();

		unmount(mounted!);
		mounted = undefined;
		document.body.innerHTML = "";
		await mountAt(effortHref("refunds"));
		expect(document.querySelector("[data-side-journal-teaser]")).toBeTruthy();
		expect(document.querySelector("[data-side-needs]")).toBeNull();
		expect(document.querySelector("[data-side-backlog]")).toBeNull();
	});
});

function serveBacklog(item: Record<string, unknown>) {
	served = {
		...snapshot,
		efforts: [
			effort({
				effort: "invoices",
				backlog: [
					{
						id: "b1",
						subject: "b1",
						text: "Backlog item",
						status: "open",
						...item,
					},
				],
			} as DeepPartial<EffortView> & Pick<EffortView, "effort">),
		],
	} as Snapshot;
}

function backlogRow(): Element {
	const row = document.querySelector("[data-backlog=b1]");
	if (!row) throw new Error("backlog row not rendered");
	return row;
}

describe("backlog row idea fields", () => {
	it("backlog row shows kind chip", async () => {
		serveBacklog({ kind: "repair", labels: [], area: "", state: "open" });
		await mountAt(effortHref("invoices"));
		expect(backlogRow().querySelector("[data-idea-kind]")?.textContent).toBe(
			"Repair",
		);
	});

	it("backlog row shows label chips", async () => {
		serveBacklog({
			kind: "repair",
			labels: ["docs", "security"],
			area: "",
			state: "open",
		});
		await mountAt(effortHref("invoices"));
		const labels = [...backlogRow().querySelectorAll("[data-idea-label]")].map(
			(node) => node.textContent,
		);
		expect(labels).toEqual(["docs", "security"]);
	});

	it("backlog row shows area", async () => {
		serveBacklog({
			kind: "repair",
			labels: [],
			area: "billing",
			state: "open",
		});
		await mountAt(effortHref("invoices"));
		expect(backlogRow().querySelector("[data-idea-area]")?.textContent).toBe(
			"billing",
		);
	});

	it("backlog row omits empty fields", async () => {
		serveBacklog({ kind: "repair", labels: ["docs"], area: "billing" });
		served = {
			...served,
			efforts: served?.efforts.map((view) => ({
				...view,
				backlog: [
					...view.backlog,
					{
						id: "b2",
						subject: "b2",
						text: "Bare item",
						status: "open",
						kind: "",
						labels: [],
						area: "",
						state: "open",
					},
				],
			})),
		} as Snapshot;
		await mountAt(effortHref("invoices"));
		const bare = document.querySelector("[data-backlog=b2]");
		expect(bare).toBeTruthy();
		expect(backlogRow().querySelector("[data-idea-kind]")).toBeTruthy();
		expect(bare?.querySelector("[data-idea-kind]")).toBeNull();
		expect(bare?.querySelector("[data-idea-label]")).toBeNull();
		expect(bare?.querySelector("[data-idea-area]")).toBeNull();
	});
});
