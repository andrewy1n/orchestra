// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { HubItem, HubResponse } from "../../api-types";
import type { Snapshot } from "../../types";

type Progress = NonNullable<HubItem["progress"]>;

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
	efforts: [],
} as unknown as Snapshot;

const progress: Progress = {
	available: true,
	weight: "full",
	current: "execute",
	reason: "",
	stages: ["spec", "design", "tasks", "execute"].map((id, i) => ({
		id,
		state: i < 3 ? "done" : "current",
	})),
	tasks: {
		done: 3,
		running: 1,
		remaining: 2,
		total: 6,
		wave: 2,
		label: "3 of 6 · wave 2",
	},
	requirements: { proven: 3, total: 5, label: "3 of 5 proven" },
	repairs: null,
	blockers: { items: [], shown: [], more: 0, text: "Nothing blocks close" },
};

function item(overrides: Partial<HubItem>): HubItem {
	return {
		effort: "dashboard",
		href: "#/",
		area: "",
		area_title: "",
		effort_kind: "",
		idea_kind: "",
		labels: [],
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

const activePhases: HubItem[] = [
	item({
		href: "#/phase/dashboard/work-hub",
		area: "",
		idea_kind: "",
		labels: [],
		subject: "work-hub",
		title: "Work hub",
		step: "execute",
		progress,
	}),
	item({
		effort: "workflow",
		href: "#/phase/workflow/skills-playbooks",
		area: "",
		idea_kind: "",
		labels: [],
		subject: "skills-playbooks",
		title: "Skills playbooks",
		step: "verify",
		progress,
	}),
];

const workNext: HubItem[] = [
	item({
		href: "#/backlog/dashboard/dark-mode",
		area: "",
		idea_kind: "",
		labels: [],
		kind: "idea",
		subject: "dark-mode",
		title: "Dark mode toggle",
		reason: "Updated 3 days ago",
	}),
];

const needsYou: HubItem[] = [
	item({
		href: "#/needs/dashboard/approve-spec",
		area: "",
		idea_kind: "",
		labels: [],
		kind: "needs",
		subject: "approve-spec",
		title: "Approve the spec",
	}),
	item({
		effort: "workflow",
		href: "#/needs/workflow/sign-manual-check",
		area: "",
		idea_kind: "",
		labels: [],
		kind: "needs",
		subject: "sign-manual-check",
		title: "Sign the manual check",
	}),
];

const openIdeas: HubItem[] = [
	item({
		href: "#/backlog/dashboard/dark-mode",
		area: "",
		idea_kind: "",
		labels: [],
		kind: "idea",
		subject: "dark-mode",
		title: "Dark mode toggle",
	}),
	item({
		effort: "workflow",
		href: "#/backlog/workflow/retry-budget",
		area: "",
		idea_kind: "",
		labels: [],
		kind: "idea",
		subject: "retry-budget",
		title: "Retry budget",
	}),
	item({
		href: "#/backlog/dashboard/export-csv",
		area: "",
		idea_kind: "",
		labels: [],
		kind: "idea",
		subject: "export-csv",
		title: "Export to CSV",
	}),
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
		needs_you: [],
		open_ideas: [],
		work_next: [],
		...hub,
	};
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/token")) return json({ token: snapshot.token });
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/hub")) return json(response);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			return json(snapshot);
		}),
	);
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

const full = () => ({
	active_phases: activePhases,
	needs_you: needsYou,
	open_ideas: openIdeas,
	work_next: workNext,
});

function one(selector: string): HTMLElement {
	const found = document.querySelector<HTMLElement>(`[data-hub] ${selector}`);
	expect(found, selector).not.toBeNull();
	return found as HTMLElement;
}

function precedes(a: Element, b: Element): boolean {
	return Boolean(
		a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING,
	);
}

function links(root: Element): HTMLAnchorElement[] {
	return Array.from(root.querySelectorAll<HTMLAnchorElement>("a"));
}

describe("hub layout", () => {
	it("puts Needs you before the grouped active phases", async () => {
		await mountHub(full());
		expect(
			precedes(one('[data-panel="needs-you"]'), one("[data-active-phases]")),
		).toBe(true);
		expect(document.querySelector("[data-work-next]")).toBeNull();
	});

	it("keeps the full set of active phase links", async () => {
		await mountHub(full());
		expect(
			[...document.querySelectorAll("[data-phase-card] [data-title]")].map(
				(card) => card.getAttribute("href"),
			),
		).toEqual(activePhases.map((entry) => entry.href));
	});

	it("R14 Needs you rows are unchanged", async () => {
		await mountHub(full());
		const found = links(one('[data-panel="needs-you"]'));
		expect(found.map((row) => row.getAttribute("href"))).toEqual(
			needsYou.map((entry) => entry.href),
		);
		found.forEach((row, i) => {
			expect(row.textContent).toContain((needsYou[i] as HubItem).title);
		});
	});

	it("R15 with no active phase there is no active phases section and no card", async () => {
		await mountHub({ ...full(), active_phases: [] });
		expect(document.querySelectorAll("[data-active-phases]")).toHaveLength(0);
		expect(document.querySelectorAll("[data-phase-card]")).toHaveLength(0);
		expect(
			document.querySelectorAll('[data-panel="active-phases"]'),
		).toHaveLength(0);
	});

	it("keeps Needs you available when there are no active phases", async () => {
		await mountHub({ ...full(), active_phases: [] });
		expect(one('[data-panel="needs-you"]')).not.toBeNull();
		expect(one("[data-hub-empty]").textContent).toContain("No active phases.");
	});
});
