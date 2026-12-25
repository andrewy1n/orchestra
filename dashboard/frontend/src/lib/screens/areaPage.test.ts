// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AreasResponse } from "../../api-types";
import { areaHref } from "../../detail";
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

function need(id: string, effort: string, text: string) {
	return {
		id,
		kind: "milestone-unmet" as const,
		effort,
		phase: "",
		title: `Unmet exit criteria: ${id}`,
		text,
		prompt: "Run `align`.",
		href: `#/milestone/${effort}/${id}`,
		updated_at: null,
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
			goal: "Send invoices",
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
			origin_ideas: [
				{ subject: "moved-idea", text: "Moved idea", state: "promoted" },
			],
			needs_you: [need("n1", "invoices", "Confirm the tax rate")],
		}),
		effort({
			effort: "refunds",
			goal: "Refund flow",
			needs_you: [need("n2", "refunds", "Approve the refund cap")],
		}),
		effort({ effort: "search", area: "search", goal: "Search it" }),
	],
} as Snapshot;

const billing = {
	subject: "billing",
	title: "Billing",
	scope: "Invoices and **payment** flows.",
	icon: "",
	open_count: 1,
	ideas: [
		{
			subject: "refund-idea",
			text: "Refund idea",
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
			subject: "moved-idea",
			text: "Moved idea",
			status: "promoted",
			area: "billing",
			effort: "invoices",
			phase: "",
			kind: "deliver",
			labels: [],
			state: "promoted",
			dismissed_reason: "",
			replaced_by: "",
		},
	],
};

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

function stubFetch(areas: AreasResponse, extra: EffortView[]) {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/areas")) return json(areas);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			return json({ ...snapshot, efforts: [...snapshot.efforts, ...extra] });
		}),
	);
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountArea(extra: EffortView[] = []) {
	stubFetch([billing], extra);
	window.location.hash = areaHref("billing");
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
	return document.querySelector("[data-area-screen]") as HTMLElement;
}

describe("area page", () => {
	it("R10 each effort of the area is a row that links to its effort page", async () => {
		const screen = await mountArea();
		const rows = [...screen.querySelectorAll("a[data-effort-row]")];
		expect(rows.map((row) => row.getAttribute("data-effort-row"))).toEqual([
			"invoices",
			"refunds",
		]);
		expect(rows.map((row) => row.getAttribute("href"))).toEqual([
			"#/effort/invoices",
			"#/effort/refunds",
		]);
		expect(
			screen.querySelector('[data-explorer-effort="invoices"]')?.textContent,
		).toContain("Send invoices");
	});

	it("R11 the Ideas section lists only the open ideas of the area", async () => {
		const screen = await mountArea();
		const open = screen.querySelector("[data-area-open]");
		expect(
			[...open!.querySelectorAll("[data-idea]")].map((el) =>
				el.getAttribute("data-idea"),
			),
		).toEqual(["refund-idea"]);
		expect(screen.querySelector("[data-effort-row] [data-idea]")).toBeNull();
		expect(screen.querySelector("[data-area-efforts]")?.textContent).toContain(
			"Moved idea",
		);
		expect(open?.textContent).not.toContain("Moved idea");
	});

	it("R15 one Needs-you list merges the items of every effort in the area", async () => {
		const screen = await mountArea();
		const lists = screen.querySelectorAll("[data-side-needs]");
		expect(lists).toHaveLength(1);
		const rows = lists[0]!.querySelectorAll("[data-needs]");
		expect([...rows].map((row) => row.getAttribute("data-needs"))).toEqual([
			"n1",
			"n2",
		]);
		expect(lists[0]?.textContent).not.toContain("Search it");
	});

	it("R16 each Needs-you row names its effort", async () => {
		const screen = await mountArea();
		const rows = [...screen.querySelectorAll("[data-side-needs] [data-needs]")];
		expect(rows[0]?.querySelector("[data-need-effort]")?.textContent).toBe(
			"invoices",
		);
		expect(rows[1]?.querySelector("[data-need-effort]")?.textContent).toBe(
			"refunds",
		);
		expect(rows[0]?.querySelector("[data-need-kind]")?.textContent).toBe(
			"Unmet criteria",
		);
	});

	it("R17 each Needs-you tile explains itself and copies a prompt", async () => {
		const screen = await mountArea();
		const buttons = [...screen.querySelectorAll("[data-side-needs] button")];
		expect(buttons.map((button) => button.textContent?.trim())).toEqual([
			"What is not met",
			"Copy prompt",
			"What is not met",
			"Copy prompt",
		]);
		expect(screen.querySelector("[data-act]")).toBeNull();
	});

	it("each Needs-you row links to the item target", async () => {
		const screen = await mountArea();
		const rows = [...screen.querySelectorAll("[data-side-needs] a")];
		expect(rows.map((row) => row.getAttribute("href"))).toEqual([
			"#/milestone/invoices/n1",
			"#/milestone/refunds/n2",
		]);
	});

	it("shows open efforts as branches and finished efforts as rows", async () => {
		const screen = await mountArea([
			effort({
				effort: "ledger",
				finished: true,
				phases: [
					{ subject: "books", title: "Books", ordinal: 1, state: "done" },
				],
			}),
		]);
		const invoices = screen.querySelector('[data-explorer-effort="invoices"]');
		expect(invoices?.textContent).toContain("1 of 2 phases left");
		expect(
			[...invoices!.querySelectorAll("[data-stop]")].map((stop) => [
				stop.getAttribute("data-stop"),
				stop.querySelector("a")?.getAttribute("href"),
			]),
		).toEqual([
			["earlier", undefined],
			["verifying", "#/phase/invoices/verifying"],
		]);
		const ledger = screen.querySelector('[data-explorer-effort="ledger"]');
		expect(ledger?.textContent).toContain("1 phase done");
		expect(ledger?.querySelector("[data-phase-strip]")).not.toBeNull();
		expect(ledger?.querySelector("[data-stop]")).toBeNull();
	});

	it("names the milestone under a planned phase", async () => {
		const screen = await mountArea([
			effort({
				effort: "payouts",
				phases: [
					{
						subject: "batch",
						title: "Batch payouts",
						ordinal: 1,
						state: "planned",
						milestone: "scale",
						milestone_title: "Scale up",
					},
				],
			}),
		]);
		expect(
			screen.querySelector('[data-stop="batch"] .stop-note')?.textContent,
		).toBe("Scale up");
	});
});
