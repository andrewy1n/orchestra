// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AreasResponse } from "../../api-types";
import { areaHref } from "../../detail";
import { parseRoute } from "../../router";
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
		effort({ effort: "dashboard" }),
		effort({
			effort: "web",
			area: "stateful",
			origin_ideas: [
				{ subject: "shipped-idea", text: "Shipped idea", state: "delivered" },
			],
		}),
	],
} as Snapshot;

const billing = {
	subject: "billing",
	title: "Billing",
	scope: "Invoices and **payment** flows.",
	icon: "",
	open_count: 2,
	ideas: [
		{
			subject: "moved-phase",
			text: "Receipt PDFs",
			status: "promoted",
			area: "billing",
			effort: "dashboard",
			phase: "areas-and-ideas",
			kind: "deliver",
			labels: [],
			state: "promoted",
			dismissed_reason: "",
			replaced_by: "",
		},
		{
			subject: "refund-flow",
			text: "Refund flow",
			status: "open",
			area: "billing",
			effort: "",
			phase: "",
			kind: "deliver",
			labels: [],
			state: "open",
			dismissed_reason: "",
			replaced_by: "",
		},
		{
			subject: "moved-effort",
			text: "Tax export",
			status: "promoted",
			area: "billing",
			effort: "web",
			phase: "",
			kind: "deliver",
			labels: [],
			state: "promoted",
			dismissed_reason: "",
			replaced_by: "",
		},
		{
			subject: "invoice-pdf",
			text: "Invoice PDF",
			status: "open",
			area: "billing",
			effort: "",
			phase: "",
			kind: "deliver",
			labels: [],
			state: "open",
			dismissed_reason: "",
			replaced_by: "",
		},
	],
};

const tagged = {
	subject: "tagged",
	title: "Tagged",
	scope: "Kinds and labels.",
	icon: "",
	open_count: 3,
	ideas: [
		{
			subject: "fix-crash",
			text: "Fix crash",
			status: "open",
			area: "tagged",
			effort: "",
			phase: "",
			kind: "repair",
			labels: ["docs", "performance"],
			state: "open",
			dismissed_reason: "",
			replaced_by: "",
		},
		{
			subject: "new-export",
			text: "New export",
			status: "open",
			area: "tagged",
			effort: "",
			phase: "",
			kind: "deliver",
			labels: ["performance"],
			state: "open",
			dismissed_reason: "",
			replaced_by: "",
		},
		{
			subject: "no-kind",
			text: "No kind",
			status: "open",
			area: "tagged",
			effort: "",
			phase: "",
			kind: "",
			labels: [],
			state: "open",
			dismissed_reason: "",
			replaced_by: "",
		},
	],
};

const stateful = {
	subject: "stateful",
	title: "Stateful",
	scope: "States and reasons.",
	icon: "",
	open_count: 1,
	ideas: [
		{
			subject: "still-open",
			text: "Still open",
			status: "open",
			state: "open",
			dismissed_reason: "",
			replaced_by: "",
			area: "stateful",
			effort: "",
			phase: "",
			kind: "deliver",
			labels: [],
		},
		{
			subject: "shipped-idea",
			text: "Shipped idea",
			status: "promoted",
			state: "delivered",
			dismissed_reason: "",
			replaced_by: "",
			area: "stateful",
			effort: "web",
			phase: "ship",
			kind: "deliver",
			labels: [],
		},
		{
			subject: "dropped-idea",
			text: "Dropped idea",
			status: "dismissed",
			state: "dismissed",
			dismissed_reason: "duplicate of still-open",
			replaced_by: "still-open",
			area: "stateful",
			effort: "",
			phase: "",
			kind: "deliver",
			labels: [],
		},
	],
};

function ideaNode(subject: string) {
	return document.querySelector(`[data-idea="${subject}"]`);
}

function dismissedToggle(): HTMLInputElement | null {
	const label = [...document.querySelectorAll("label")].find((node) =>
		/show dismissed/i.test(node.textContent ?? ""),
	);
	return label?.querySelector<HTMLInputElement>("input[type=checkbox]") ?? null;
}

function visibleIdeas(): string[] {
	return [...document.querySelectorAll("[data-area-open] [data-idea]")].map(
		(node) => node.getAttribute("data-idea") ?? "",
	);
}

function choose(selector: string, value: string) {
	const select = document.querySelector<HTMLSelectElement>(selector);
	expect(select).not.toBeNull();
	select!.value = value;
	select!.dispatchEvent(new Event("change", { bubbles: true }));
	flushSync();
}

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

function stubFetch(areas: AreasResponse) {
	const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
		const url = String(input);
		if (url.includes("/api/areas")) return json(areas);
		return json(snapshot);
	});
	vi.stubGlobal("fetch", fetchMock);
	return fetchMock;
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountApp(areas: AreasResponse, hash = "") {
	stubFetch(areas);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

describe("areas", () => {
	it("R6 effort home no longer lists the areas block", async () => {
		await mountApp([billing], "#/effort/dashboard");
		expect(document.querySelector("[data-areas]")).toBeNull();
		expect(document.querySelector("[data-task-table]")).toBeNull();
	});

	it("lists the area choice as a deep link", async () => {
		await mountApp([billing], "#/areas");
		expect(
			document.querySelectorAll('[data-area-choice="billing"]'),
		).toHaveLength(1);
		expect(
			document
				.querySelector('[data-area-choice="billing"]')
				?.getAttribute("href"),
		).toBe("#/area/billing");
		expect(document.querySelector("[data-task-table]")).toBeNull();
	});

	it("area screen renders the scope markdown and the breadcrumb title", async () => {
		await mountApp([billing], areaHref("billing"));
		const screen = document.querySelector("[data-area-screen]");
		expect(screen?.querySelector("[data-area-scope] strong")?.textContent).toBe(
			"payment",
		);
		expect(document.querySelector("[data-breadcrumb]")?.textContent).toContain(
			"Billing",
		);
		expect(screen?.querySelector("[data-area-moved]")).toBeNull();
		expect(screen?.innerHTML).not.toMatch(/promote\b|dismiss/i);
	});

	it("router resolves the area hash to the area screen and survives a reload", async () => {
		const route = parseRoute(areaHref("billing"));
		expect(route.name).toBe("area");
		expect(route.parts).toEqual(["area", "billing"]);
		await mountApp([billing], areaHref("billing"));
		expect(document.querySelector("[data-area-screen]")).not.toBeNull();
		expect(document.querySelector("[data-task-table]")).toBeNull();
		unmount(mounted!);
		mounted = undefined;
		document.body.innerHTML = "";
		await mountApp([billing], areaHref("billing"));
		expect(document.querySelector("[data-area-screen]")?.textContent).toContain(
			"Invoices and",
		);
	});

	it("R4 an open idea shows no kind badge whatever its kind", async () => {
		await mountApp([tagged], areaHref("tagged"));
		expect(visibleIdeas()).toEqual(["fix-crash", "new-export", "no-kind"]);
		expect(document.querySelector("[data-idea-kind]")).toBeNull();
	});

	it("each open idea shows its labels as chips", async () => {
		await mountApp([tagged], areaHref("tagged"));
		const labels = (subject: string) =>
			[
				...document.querySelectorAll(
					`[data-idea="${subject}"] [data-idea-label]`,
				),
			].map((node) => node.textContent?.trim());
		expect(labels("fix-crash")).toEqual(["docs", "performance"]);
		expect(labels("new-export")).toEqual(["performance"]);
		expect(labels("no-kind")).toEqual([]);
	});

	it("an idea row keeps its labels in a compact row, not a full-width bar", async () => {
		await mountApp([tagged], areaHref("tagged"));
		const row = document.querySelector('[data-idea="fix-crash"]');
		const meta = row?.querySelector("[data-idea-meta]");
		expect(meta).toBeTruthy();
		expect(meta?.querySelector("[data-idea-label]")).toBeTruthy();
	});

	it("an idea row shows the whole text because the row has no detail view", async () => {
		const text = "Measure the reviews. Compare them by category.";
		const area = {
			...tagged,
			ideas: tagged.ideas.map((idea) => ({ ...idea, text })),
		};
		await mountApp([area], areaHref("tagged"));
		expect(
			document.querySelector('[data-idea="fix-crash"] .text')?.textContent,
		).toBe(text);
	});

	it("R4 the area has no kind filter", async () => {
		await mountApp([tagged], areaHref("tagged"));
		expect(document.querySelector("[data-filter-kind]")).toBeNull();
		expect(document.querySelector("[data-filter-label]")).not.toBeNull();
	});

	it("R19 the label filter narrows the ideas to one label", async () => {
		await mountApp([tagged], areaHref("tagged"));
		expect(visibleIdeas()).toEqual(["fix-crash", "new-export", "no-kind"]);
		choose("[data-filter-label]", "performance");
		expect(visibleIdeas()).toEqual(["fix-crash", "new-export"]);
		choose("[data-filter-label]", "docs");
		expect(visibleIdeas()).toEqual(["fix-crash"]);
		choose("[data-filter-label]", "");
		expect(visibleIdeas()).toHaveLength(3);
	});

	it("R4 an area whose open ideas have no label shows no filter", async () => {
		const unlabelled = {
			...tagged,
			ideas: tagged.ideas.map((idea) => ({ ...idea, labels: [] })),
		};
		await mountApp([unlabelled], areaHref("tagged"));
		expect(visibleIdeas()).toHaveLength(3);
		expect(document.querySelector("[data-idea-filters]")).toBeNull();
	});

	it("R20 a promoted idea shows its state as a chip", async () => {
		await mountApp([stateful], areaHref("stateful"));
		const chip = ideaNode("shipped-idea")?.querySelector("[data-idea-state]");
		expect(chip?.textContent?.trim()).toBe("delivered");
	});

	it("R20 a dismissed idea shows its dismissal reason once dismissed ideas are shown", async () => {
		await mountApp([stateful], areaHref("stateful"));
		const toggle = dismissedToggle();
		expect(toggle).not.toBeNull();
		toggle!.click();
		flushSync();
		const reason =
			ideaNode("dropped-idea")?.querySelector("[data-idea-reason]");
		expect(reason?.textContent).toContain("duplicate of still-open");
	});

	it("R20 dismissed ideas are hidden until Show dismissed is switched on", async () => {
		await mountApp([stateful], areaHref("stateful"));
		const toggle = dismissedToggle();
		expect(toggle).not.toBeNull();
		expect(toggle!.checked).toBe(false);
		expect(ideaNode("dropped-idea")).toBeNull();
		expect(ideaNode("still-open")).not.toBeNull();
		toggle!.click();
		flushSync();
		expect(ideaNode("dropped-idea")).not.toBeNull();
		toggle!.click();
		flushSync();
		expect(ideaNode("dropped-idea")).toBeNull();
	});
});
