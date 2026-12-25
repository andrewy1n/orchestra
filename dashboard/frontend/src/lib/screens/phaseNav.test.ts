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

function phase(
	subject: string,
	title: string,
	ordinal: number,
	state: string,
): EffortView["phases"][number] {
	return {
		subject,
		title,
		ordinal,
		state,
		done: 0,
		total: 0,
	} as EffortView["phases"][number];
}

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
		...partial,
	} as EffortView;
}

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [
		effort({
			effort: "invoicing",
			area: "billing",
			phases: [
				phase("draft", "Draft invoices", 1, "in_progress"),
				phase("send", "Send invoices", 2, "planned"),
				phase("remind", "Remind payers", 3, "planned"),
			],
		}),
		effort({
			effort: "web",
			phases: [phase("launch", "Launch", 1, "in_progress")],
		}),
		effort({
			effort: "ledger",
			area: "billing",
			phases: [
				phase("l1", "Ledger one", 1, "done"),
				phase("l2", "Ledger two", 2, "done"),
				phase("l3", "Ledger three", 3, "done"),
				phase("l4", "Ledger four", 4, "in_progress"),
				phase("l5", "Ledger five", 5, "planned"),
			],
		}),
	],
} as Snapshot;

const areas: AreasResponse = [
	{
		subject: "billing",
		title: "Billing",
		scope: "",
		icon: "",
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

function phasePayload(effortName: string, subject: string) {
	const row = snapshot.efforts
		.find((view) => view.effort === effortName)
		?.phases.find((item) => item.subject === subject);
	return {
		detail: {
			subject,
			title: row?.title ?? subject,
			effort: effortName,
			state: row?.state ?? "planned",
			body: "Phase notes body",
			tasks: [],
		},
	};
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
			if (url.includes("/api/areas")) return json(areas);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			if (url.includes("/api/phase")) {
				const query = new URL(url, "http://localhost").searchParams;
				return json(
					phasePayload(query.get("effort") ?? "", query.get("phase") ?? ""),
				);
			}
			return json(snapshot);
		}),
	);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

function crumbText(): string {
	return (
		document
			.querySelector("[data-breadcrumb]")
			?.textContent?.replace(/\s+/g, " ")
			.trim() ?? ""
	);
}

async function openMenu(): Promise<void> {
	const trigger = document.querySelector<HTMLButtonElement>("[data-siblings]")!;
	trigger.focus();
	trigger.dispatchEvent(
		new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
	);
	await settle();
}

function menuGroups(): [string | null, (string | null)[]][] {
	return [...document.querySelectorAll("[data-sibling-group]")].map((group) => [
		group.getAttribute("data-sibling-group"),
		[...group.querySelectorAll("a")].map((link) => link.getAttribute("href")),
	]);
}

describe("phase page navigation", () => {
	it("R2 an effort with an area gives the breadcrumb Areas, area, effort, phase", async () => {
		await mountApp("#/phase/invoicing/send");
		expect(crumbText()).toBe("Areas › Billing › invoicing › Send invoices");
	});

	it("R3 an effort with no area gives the breadcrumb Areas, effort, phase", async () => {
		await mountApp("#/phase/web/launch");
		expect(crumbText()).toBe("Areas › web › Launch");
	});

	it("the phase page has a menu of its phases in place of the left rail", async () => {
		await mountApp("#/phase/ledger/l4");
		expect(document.querySelector("nav.rail")).toBeNull();
		expect(document.querySelector("[data-siblings]")?.textContent).toMatch(
			/ledger\s*Phase 4 of 5/,
		);
		await openMenu();
		expect(menuGroups()).toEqual([
			["Now", ["#/phase/ledger/l4"]],
			["Next", ["#/phase/ledger/l5"]],
			["Done", ["#/phase/ledger/l3", "#/phase/ledger/l2", "#/phase/ledger/l1"]],
		]);
		expect(
			document
				.querySelector('[data-sibling-group] [aria-current="page"]')
				?.getAttribute("href"),
		).toBe("#/phase/ledger/l4");
	});

	it("an effort with one phase and no milestone has no menu", async () => {
		await mountApp("#/phase/web/launch");
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector("[data-siblings]")).toBeNull();
	});

	it("R28 Esc on the phase page opens the effort page", async () => {
		await mountApp("#/phase/invoicing/send");
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		(document.activeElement ?? document.body).dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "Escape",
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();
		expect(window.location.hash).toBe("#/effort/invoicing");
		expect(document.querySelector("main [data-phase-page]")).toBeNull();
		expect(document.querySelector("main [data-effort-title]")).not.toBeNull();
	});
});
