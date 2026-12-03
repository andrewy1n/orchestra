// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { backlogHref } from "../../detail";
import type { Snapshot } from "../../types";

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

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [
		{
			effort: "invoices",
			goal: "",
			kind: "deliver",
			finished: false,
			area: "billing",
			phases: [],
			tasks: [],
			needs_you: [],
			backlog: [],
		},
	],
} as unknown as Snapshot;

const item = {
	id: "b1",
	subject: "refund-flow",
	text: "Refund flow",
	status: "open",
	source: "",
	kind: "repair",
	labels: ["docs", "docs"],
	area: "billing",
	state: "open",
};

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

async function settle() {
	for (let i = 0; i < 3; i++) {
		await vi.advanceTimersByTimeAsync(0);
		flushSync();
	}
}

async function openOverlay() {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/token")) return json({ token: snapshot.token });
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			if (url.includes("/api/backlog")) return json({ item });
			return json(snapshot);
		}),
	);
	window.location.hash = backlogHref("invoices", "b1");
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

describe("backlog overlay chips", () => {
	it("the area chip is a link to the area page", async () => {
		await openOverlay();
		const link = document.querySelector(
			"[data-detail-chips] a[data-chip-link]",
		);
		expect(link?.getAttribute("href")).toBe("#/area/billing");
		expect(link?.textContent).toContain("area: billing");
	});

	it("a repeated label still renders one chip per label", async () => {
		await openOverlay();
		const chips = [
			...document.querySelectorAll("[data-detail-chips] *"),
		].filter((node) => node.textContent?.trim() === "label: docs");
		expect(chips.length).toBeGreaterThanOrEqual(2);
	});
});
