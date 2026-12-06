// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AreasResponse } from "../../api-types";
import { areaHref, effortHref } from "../../detail";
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

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [
		effort({
			effort: "invoices",
			area: "billing",
			goal: "Send invoices",
			origin_ideas: [
				{ subject: "moved-idea", text: "Moved idea", state: "promoted" },
			],
		}),
		effort({ effort: "loose", area: "" }),
	],
} as Snapshot;

function idea(subject: string, text: string, status: string, effort: string) {
	return {
		subject,
		text,
		status,
		area: "billing",
		effort,
		phase: "",
		kind: "deliver",
		labels: [],
		state: "open",
		dismissed_reason: "",
		replaced_by: "",
	};
}

const billing = {
	subject: "billing",
	title: "Billing",
	scope: "Invoices.",
	open_count: 1,
	ideas: [
		idea("open-idea", "Open idea", "open", ""),
		idea("moved-idea", "Moved idea", "promoted", "invoices"),
		idea("other-moved", "Other moved idea", "promoted", "refunds"),
	],
};

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

function stubFetch(areas: AreasResponse) {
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
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountAt(hash: string, areas: AreasResponse = [billing]) {
	stubFetch(areas);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

describe("started as efforts and area chip", () => {
	it("shows the origin next to its matching effort", async () => {
		await mountAt(areaHref("billing"));
		const row = document.querySelector('[data-explorer-effort="invoices"]');
		expect(row?.querySelector("[data-effort-origin]")?.textContent).toContain(
			"Moved idea",
		);
		expect(row?.querySelector("[data-effort-row]")?.getAttribute("href")).toBe(
			effortHref("invoices"),
		);
		expect(
			document.querySelector("[data-area-open]")?.textContent,
		).not.toContain("Moved idea");
		expect(document.querySelector("main")?.textContent).not.toContain(
			"Other moved idea",
		);
		unmount(mounted!);
		mounted = undefined;
		document.body.innerHTML = "";
		await mountAt(areaHref("billing"), [
			{ ...billing, ideas: [idea("open-idea", "Open idea", "open", "")] },
		]);
		expect(document.querySelector("[data-area-screen]")).not.toBeNull();
		expect(
			document.querySelector("[data-effort-origin]")?.textContent,
		).toContain("Moved idea");
	});

	it("R19 the effort page shows an area chip linking to the area", async () => {
		await mountAt(effortHref("invoices"));
		const chip = document.querySelector(
			"a[data-area-chip]",
		) as HTMLAnchorElement | null;
		expect(chip).not.toBeNull();
		expect(chip?.classList.contains("area-chip")).toBe(true);
		expect(chip?.getAttribute("href")).toBe(areaHref("billing"));
		expect(chip?.textContent).toContain("Billing");
		unmount(mounted!);
		mounted = undefined;
		document.body.innerHTML = "";
		await mountAt(effortHref("loose"));
		expect(document.querySelector("[data-effort-title]")).not.toBeNull();
		expect(document.querySelector("[data-area-chip]")).toBeNull();
	});
});
