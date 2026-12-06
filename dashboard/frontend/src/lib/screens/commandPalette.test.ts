// @vitest-environment jsdom
import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	AreasResponse,
	HubResponse,
	IdeasResponse,
} from "../../api-types";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "#/";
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

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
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

const hub: HubResponse = {
	work_next: [],
	needs_you: [],
	active_phases: [],
	generated_at: "2026-01-01T00:00:00Z",
};

const areas: AreasResponse = [
	{
		subject: "billing",
		title: "Billing",
		scope: "Invoices.",
		open_count: 1,
		ideas: [],
	},
];

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [
		effort({
			effort: "invoices",
			phases: [
				{
					subject: "p1",
					title: "Invoice PDF export",
					ordinal: 1,
					state: "in_progress",
					done: 1,
					total: 2,
				},
			],
		}),
	],
} as Snapshot;

const ideas: IdeasResponse = {
	areas: [{ subject: "billing", title: "Billing" }],
	ideas: [
		{
			id: "i1",
			subject: "tax-calc",
			text: "Support VAT rules",
			kind: "deliver",
			labels: ["tax"],
			area: "billing",
			effort: "",
			backlog_available: false,
		},
	],
};

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

describe("CommandPalette", () => {
	it("opens on / shortcut, lazy-loads index data, filters, and navigates", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/token")) return json({ token: "tok-1" });
				if (url.includes("/api/hub")) return json(hub);
				if (url.includes("/api/areas")) return json(areas);
				if (url.includes("/api/ideas")) return json(ideas);
				return json(snapshot);
			}),
		);
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();

		window.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "/",
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();

		const palette = document.querySelector("[data-command-palette]");
		expect(palette).not.toBeNull();
		const input = palette?.querySelector<HTMLInputElement>(
			"[data-palette-input]",
		);
		expect(input).not.toBeNull();
		input!.value = "VAT";
		input!.dispatchEvent(new Event("input", { bubbles: true }));
		flushSync();

		const items = [...document.querySelectorAll("[data-palette-item]")];
		expect(items).toHaveLength(1);
		expect(items[0]?.textContent).toContain("Support VAT rules");

		input!.dispatchEvent(
			new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
		);
		flushSync();
		expect(window.location.hash).toContain("#/ideas?area=billing&kind=deliver");
	});

	it("opens on Cmd+K / Ctrl+K and ignores / while typing", async () => {
		window.location.hash = "#/ideas";
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/token")) return json({ token: "tok-1" });
				if (url.includes("/api/areas")) return json(areas);
				if (url.includes("/api/ideas")) return json(ideas);
				return json(snapshot);
			}),
		);
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();

		const searchInput = document.querySelector<HTMLInputElement>(
			"[data-ideas-search]",
		);
		expect(searchInput).not.toBeNull();
		searchInput!.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "/",
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();
		expect(document.querySelector("[data-command-palette]")).toBeNull();

		window.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "k",
				metaKey: true,
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();
		expect(document.querySelector("[data-command-palette]")).not.toBeNull();
	});

	it("blocks Cmd+K while a leaf overlay or pending write is active", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/token")) return json({ token: "tok-1" });
				if (url.includes("/api/areas")) return json(areas);
				if (url.includes("/api/ideas")) return json(ideas);
				return json(snapshot);
			}),
		);
		const module = await import("../../App.svelte");
		const { overlay } = await import("$lib/state/overlay.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();

		overlay.pendingWrite = {
			kind: "needs",
			effort: "invoices",
			id: "n1",
			action: "approve",
			label: "Approve",
			noteRequired: false,
		};
		window.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "k",
				ctrlKey: true,
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();
		expect(document.querySelector("[data-command-palette]")).toBeNull();

		overlay.pendingWrite = null;
		window.location.hash = "#/task/t1";
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		await settle();
		window.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "k",
				metaKey: true,
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();
		expect(document.querySelector("[data-command-palette]")).toBeNull();
	});

	it("shows an alert in the listbox instead of No matching items when a fetch fails", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/token")) return json({ token: "tok-1" });
				if (url.includes("/api/hub")) return json(hub);
				if (url.includes("/api/areas")) return json([]);
				if (url.includes("/api/ideas")) {
					return json({ areas: [], ideas: [] });
				}
				return new Response(JSON.stringify({ error: "db down" }), {
					status: 500,
					headers: { "content-type": "application/json" },
				});
			}),
		);
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();

		window.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "/",
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();

		const palette = document.querySelector("[data-command-palette]");
		expect(palette).not.toBeNull();
		const alert = palette?.querySelector('[role="alert"]');
		expect(alert).not.toBeNull();
		expect(alert?.textContent).toContain("Couldn't load snapshot:");
		expect(palette?.textContent).not.toContain("No matching items.");
	});

	it("clears loading after lazy fetch when no ideas were cached and shows No matching items", async () => {
		let ideasFetches = 0;
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL) => {
				const url = String(input);
				if (url.includes("/api/token")) return json({ token: "tok-1" });
				if (url.includes("/api/hub")) return json(hub);
				if (url.includes("/api/areas")) return json(areas);
				if (url.includes("/api/ideas")) {
					ideasFetches += 1;
					return json(ideas);
				}
				return json(snapshot);
			}),
		);
		const module = await import("../../App.svelte");
		mounted = mount(module.default as Component, { target: document.body });
		await settle();

		expect(ideasFetches).toBe(0);
		window.dispatchEvent(
			new KeyboardEvent("keydown", {
				key: "/",
				bubbles: true,
				cancelable: true,
			}),
		);
		await settle();

		expect(ideasFetches).toBe(1);
		const palette = document.querySelector("[data-command-palette]")!;
		const input = palette.querySelector<HTMLInputElement>(
			"[data-palette-input]",
		)!;
		input.value = "no-such-match-xyz";
		input.dispatchEvent(new Event("input", { bubbles: true }));
		flushSync();

		expect(palette.textContent).not.toContain("Loading index…");
		expect(palette.textContent).toContain("No matching items.");
	});
});
