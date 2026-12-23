// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HubItem, HubResponse, NeedsYouItem } from "../../api-types";
import { need } from "../../testing/need";
import { preview } from "../../testing/preview";
import type { Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;
let fetchMock: ReturnType<typeof vi.fn>;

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
	efforts: [],
} as unknown as Snapshot;

function item(overrides: Partial<HubItem>): HubItem {
	return {
		effort: "dashboard",
		href: "#/",
		area: "",
		area_title: "Unassigned",
		effort_kind: "",
		preview: preview(),

		kind: "phase",
		reason: "Updated recently",
		running: false,
		step: "",
		subject: "subject",
		title: "Title",
		updated_at: "2026-01-01T00:00:00Z",
		...overrides,
	};
}

const progress: NonNullable<HubItem["progress"]> = {
	available: true,
	weight: "full",
	current: "build",
	reason: "",
	stages: [{ id: "build", state: "current" }],
	tasks: {
		done: 1,
		running: 1,
		remaining: 1,
		total: 3,
		wave: 1,
		label: "1 of 3",
	},
	requirements: { proven: 1, total: 2, label: "1 of 2 proven" },
	repairs: null,
	blockers: { items: [], shown: [], more: 0, text: "Nothing blocks close" },
};

const activePhases: HubItem[] = [
	item({
		effort: "dashboard",
		href: "#/phase/dashboard/work-hub",
		area: "",

		subject: "work-hub",
		title: "Work hub",
		step: "build",
		progress,
	}),
	item({
		effort: "workflow",
		href: "#/phase/workflow/skills-playbooks",
		area: "",

		subject: "skills-playbooks",
		title: "Skills playbooks",
		step: "verify",
		progress,
	}),
];

const needsYou: NeedsYouItem[] = [
	need("dashboard", "#/phase/dashboard/approve-spec", "Merge PR #7"),
	need("workflow", "#/phase/workflow/manual-check", "Review the blueprint"),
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

async function mountHub(hub: Partial<HubResponse>) {
	const response: HubResponse = {
		active_phases: [],
		generated_at: "2026-01-01T00:00:00Z",
		sync_error: "",
		needs_you: [],

		work_next: [],
		...hub,
	};
	fetchMock = vi.fn(async (input: RequestInfo | URL) => {
		const url = String(input);
		if (url.includes("/api/areas")) return json([]);
		if (url.includes("/api/hub")) return json(response);
		if (url.includes("/api/journal")) return json({ open: [], rest: [] });
		return json(snapshot);
	});
	vi.stubGlobal("fetch", fetchMock);
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

function panel(name: string): HTMLElement | null {
	return document.querySelector<HTMLElement>(
		`[data-hub] [data-panel="${name}"]`,
	);
}

function links(name: string): HTMLAnchorElement[] {
	return Array.from(
		panel(name)?.querySelectorAll<HTMLAnchorElement>("a") ?? [],
	);
}

describe("hub panels", () => {
	it("R2 active phases cards show effort, phase title and link", async () => {
		await mountHub({ active_phases: activePhases });
		const cards = Array.from(
			document.querySelectorAll<HTMLElement>(
				"[data-hub] [data-active-phases] [data-phase-card]",
			),
		);
		expect(cards).toHaveLength(activePhases.length);
		cards.forEach((card, i) => {
			const expected = activePhases[i] as HubItem;
			expect(card.querySelector("[data-title]")?.getAttribute("href")).toBe(
				expected.href,
			);
			expect(
				card.closest("[data-work-effort]")?.getAttribute("data-work-effort"),
			).toBe(expected.effort);
			expect(card.textContent).toContain(expected.title);
		});
	});

	it("R3 needs you panel shows the open items from needs_you", async () => {
		await mountHub({ needs_you: needsYou });
		const found = links("needs-you");
		expect(found.map((row) => row.getAttribute("href"))).toEqual(
			needsYou.map((entry) => entry.href),
		);
		found.forEach((row, i) => {
			expect(row.textContent).toContain((needsYou[i] as NeedsYouItem).title);
		});
	});

	it("R10 with all four lists empty one empty-state note shows and no panels render", async () => {
		await mountHub({});
		expect(
			document.querySelectorAll("[data-hub] [data-hub-empty]"),
		).toHaveLength(1);
		expect(
			document.querySelector("[data-hub-empty]")?.textContent?.trim(),
		).not.toBe("");
		expect(document.querySelectorAll("[data-panel]")).toHaveLength(0);
	});

	it("R11 the attention panel only copies prompts and the hub fires no non-GET request", async () => {
		await mountHub({
			active_phases: activePhases,
			needs_you: needsYou,
		});
		const attention = panel("needs-you");
		expect(attention).not.toBeNull();
		const hub = document.querySelector("[data-hub]");
		expect(hub).not.toBeNull();
		expect(hub?.querySelectorAll("form, input")).toHaveLength(0);
		expect(
			[...attention!.querySelectorAll("[data-copy-prompt]")].map((button) =>
				button.textContent?.trim(),
			),
		).toEqual(["Copy prompt", "Copy prompt"]);
		const methods = fetchMock.mock.calls.map((call) =>
			String(
				(call[1] as RequestInit | undefined)?.method ?? "GET",
			).toUpperCase(),
		);
		expect(methods.length).toBeGreaterThan(0);
		expect(methods.every((method) => method === "GET")).toBe(true);
	});
});
