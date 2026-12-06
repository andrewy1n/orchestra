// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AreasResponse } from "../../api-types";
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
		goal: "",
		kind: "deliver",
		finished: false,
		area: "",
		phases: [],
		tasks: [],
		needs_you: [],
		backlog: [],
		origin_ideas: [],
		...partial,
	} as EffortView;
}

function snapshotOf(efforts: EffortView[]): Snapshot {
	return {
		token: "tok-1",
		generated_at: "2026-01-01T00:00:00Z",
		efforts,
	} as Snapshot;
}

const placed = snapshotOf([
	effort({ effort: "invoicing", area: "billing" }),
	effort({ effort: "refunds", area: "billing" }),
	effort({ effort: "web" }),
]);

const allPlaced = snapshotOf([
	effort({ effort: "invoicing", area: "billing" }),
	effort({ effort: "refunds", area: "billing" }),
]);

const areas: AreasResponse = [
	{
		subject: "billing",
		title: "Billing",
		scope: "Invoices and **payment** flows. Refunds live elsewhere.",
		open_count: 3,
		ideas: [],
	},
	{
		subject: "ops",
		title: "Operations",
		scope: "Deploys and on-call",
		open_count: 1,
		ideas: [],
	},
];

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

async function mountApp(snapshot: Snapshot, hash = "#/areas") {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/token")) return json({ token: snapshot.token });
			if (url.includes("/api/areas")) return json(areas);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			return json(snapshot);
		}),
	);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

describe("Areas directory", () => {
	it("shows Product overview and lists areas on #/areas", async () => {
		await mountApp(placed);
		const index = document.querySelector("[data-product-index]");
		expect(index?.querySelector("h1")?.textContent).toBe("Product overview");
		expect(
			[...document.querySelectorAll("[data-area-choice]")].map((choice) =>
				choice.querySelector("h3")?.textContent?.trim(),
			),
		).toEqual(["Billing", "Operations"]);
		const preview = index?.querySelector('[data-area-preview="billing"]');
		expect(preview?.textContent).toContain("Invoices and payment flows.");
		expect(preview?.textContent).toContain("2 efforts");
		expect(preview?.textContent).toContain("3 open ideas");
		expect(
			index
				?.querySelector('[data-area-choice="billing"]')
				?.getAttribute("href"),
		).toBe("#/area/billing");
		expect(document.querySelector("[data-effort-title]")).toBeNull();
	});

	it("opens the area detail screen and highlights the area in the rail", async () => {
		await mountApp(placed);
		window.location.hash = "#/area/ops";
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		flushSync();
		expect(
			document
				.querySelector('[data-rail-item="ops"]')
				?.getAttribute("aria-current"),
		).toBe("page");
		expect(document.querySelector('[data-area-preview="billing"]')).toBeNull();
		const screen = document.querySelector('[data-area-screen="ops"]');
		expect(screen?.textContent).toContain("Deploys and on-call");
		expect(screen?.textContent).toContain("0 efforts");
		expect(screen?.textContent).toContain("1 open idea");
	});

	it("R8 shows unassigned efforts when that group is selected", async () => {
		await mountApp(placed);
		const choice = document.querySelector<HTMLAnchorElement>(
			'nav a[href="#/areas/unassigned"]',
		);
		expect(choice).not.toBeNull();
		for (const hash of ["#/areas/unassigned", "#/area/ops", "#/areas"]) {
			window.location.hash = hash;
			window.dispatchEvent(new HashChangeEvent("hashchange"));
			flushSync();
			expect(Boolean(document.querySelector('[data-effort-row="web"]'))).toBe(
				hash.endsWith("/unassigned"),
			);
		}
		window.location.hash = "#/areas/unassigned";
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		flushSync();
		expect(
			document.querySelector('[data-effort-row="web"]')?.getAttribute("href"),
		).toBe("#/effort/web");
		unmount(mounted!);
		mounted = undefined;
		document.body.innerHTML = "";
		await mountApp(allPlaced);
		expect(document.querySelector("[data-product-index]")).not.toBeNull();
		expect(document.querySelector("main")?.textContent).not.toContain(
			"Unassigned",
		);
	});
});
