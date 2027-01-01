// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	HubItem,
	HubResponse,
	MilestoneDelivery,
	PlannedMilestone,
} from "../../api-types";
import { need } from "../../testing/need";
import { preview } from "../../testing/preview";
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
	efforts: [],
} as unknown as Snapshot;

const progress: NonNullable<HubItem["progress"]> = {
	available: true,
	weight: "full",
	current: "build",
	reason: "",
	stages: [{ id: "build", state: "current" }],
	tasks: {
		done: 0,
		running: 0,
		remaining: 1,
		total: 1,
		wave: 1,
		label: "0 of 1",
	},
	requirements: { proven: 0, total: 1, label: "0 of 1 proven" },
	repairs: null,
	blockers: { items: [], shown: [], more: 0, text: "Nothing blocks close" },
};

function item(overrides: Partial<HubItem>): HubItem {
	return {
		kind: "phase",
		effort: "dashboard",
		href: "#/phase/dashboard/work-hub",
		area: "",
		area_title: "Unassigned",
		effort_kind: "deliver",
		preview: preview({ goal: "Ship the work screen." }),
		reason: "Running now",
		running: true,
		step: "build",
		subject: "work-hub",
		title: "Work hub",
		updated_at: "2026-01-01T00:00:00Z",
		progress,
		...overrides,
	};
}

const delivery: MilestoneDelivery = {
	slug: "launch",
	title: "Launch",
	effort: "dashboard",
	state: "running",
	detail: "",
	phases: [
		{ subject: "foundation", title: "Foundation", ordinal: 1, state: "done" },
		{
			subject: "work-hub",
			title: "Work hub",
			ordinal: 2,
			state: "in_progress",
		},
		{ subject: "polish", title: "Polish", ordinal: 3, state: "planned" },
	],
};

const planned: PlannedMilestone = {
	slug: "settings",
	title: "Settings",
	effort: "dashboard",
	goal: "Let maintainers configure the product. Then they can ship.",
	updated_at: "2026-01-01T00:00:00Z",
	phases: [
		{
			subject: "settings-foundation",
			title: "Settings foundation",
			ordinal: 1,
			state: "planned",
			plan_ready: true,
		},
		{
			subject: "settings-page",
			title: "Settings page",
			ordinal: 2,
			state: "planned",
			plan_ready: false,
		},
	],
};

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

async function mountWork(hub: Partial<HubResponse>) {
	const response: HubResponse = {
		active_phases: [],
		milestone_deliveries: [],
		planned_milestones: [],
		generated_at: "2026-01-01T00:00:00Z",
		sync_error: "",
		needs_you: [],
		work_next: [],
		...hub,
	};
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/hub")) return json(response);
			if (url.includes("/api/environments")) {
				return json({
					environments: [],
					host: { ownership: true, reason: "", sandbox: true },
					policy: "missing",
					policy_revision: "",
					reason: "",
				});
			}
			return json(snapshot);
		}),
	);
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

describe("Work milestone delivery cards", () => {
	it("R4 renders one card per delivery with its branch and active phase card", async () => {
		await mountWork({
			milestone_deliveries: [delivery],
			active_phases: [
				item({}),
				item({
					effort: "other",
					subject: "single",
					title: "Single phase",
					href: "#/phase/other/single",
				}),
			],
		});

		const cards = document.querySelectorAll("[data-milestone-delivery]");
		expect(cards).toHaveLength(1);
		const card = cards[0] as HTMLElement;
		expect(card.getAttribute("data-milestone")).toBe("launch");
		const title = card.querySelector<HTMLAnchorElement>(
			"[data-milestone-link]",
		);
		expect(title?.textContent).toBe("Launch");
		expect(title?.getAttribute("href")).toBe("#/milestone/dashboard/launch");
		expect(card.textContent).toContain("1 of 3 phases done");
		expect(card.textContent).toContain("Running");
		expect(
			[...card.querySelectorAll("[data-phase-branches] [data-stop]")].map(
				(stop) => stop.getAttribute("data-stop"),
			),
		).toEqual(["foundation", "work-hub", "polish"]);
		const inner = card.querySelectorAll("[data-phase-card]");
		expect(inner).toHaveLength(1);
		expect(inner[0].textContent).toContain("Work hub");
		const allCards = document.querySelectorAll(
			"[data-hub] [data-active-phases] [data-phase-card]",
		);
		expect(allCards).toHaveLength(2);
		const section = document.querySelector(
			"[data-hub] [data-active-phases] .section-count",
		);
		expect(section?.textContent).toBe("2");
	});

	it("R4 shows a stopped delivery without a phase card between phases", async () => {
		await mountWork({
			milestone_deliveries: [
				{
					...delivery,
					state: "stopped",
					detail: "The run was cancelled.",
				},
			],
		});
		const card = document.querySelector<HTMLElement>(
			"[data-milestone-delivery]",
		)!;
		expect(card.textContent).toContain("Stopped");
		expect(card.querySelector("[data-stop-detail]")?.textContent).toBe(
			"The run was cancelled.",
		);
		expect(card.querySelectorAll("[data-phase-card]")).toHaveLength(0);
		expect(
			document.querySelector("[data-hub] [data-active-phases] .section-count")
				?.textContent,
		).toBe("1");
	});

	it("R4 keeps a phase card for an active phase without a delivery", async () => {
		await mountWork({
			active_phases: [
				item({
					effort: "other",
					subject: "single",
					title: "Single phase",
					href: "#/phase/other/single",
				}),
			],
		});
		expect(document.querySelectorAll("[data-milestone-delivery]")).toHaveLength(
			0,
		);
		const cards = document.querySelectorAll(
			"[data-hub] [data-active-phases] [data-phase-card]",
		);
		expect(cards).toHaveLength(1);
	});
});

describe("Work planned milestones", () => {
	it("R5 shows planned milestones below Needs you with phase links and notes", async () => {
		await mountWork({
			needs_you: [
				need("dashboard", "#/phase/dashboard/work-hub", "Merge PR #7"),
			],
			planned_milestones: [planned],
		});
		const side = document.querySelector<HTMLElement>(".work-side")!;
		const needs = side.querySelector('[data-panel="needs-you"]');
		const plannedPanel = side.querySelector('[data-panel="planned"]');
		expect(needs).not.toBeNull();
		expect(plannedPanel).not.toBeNull();
		expect(
			needs!.compareDocumentPosition(plannedPanel!) &
				Node.DOCUMENT_POSITION_FOLLOWING,
		).toBeTruthy();
		const card = plannedPanel!.querySelector<HTMLElement>(
			'[data-planned-milestone="settings"]',
		)!;
		const link = card.querySelector<HTMLAnchorElement>("h3 a");
		expect(link?.textContent).toBe("Settings");
		expect(link?.getAttribute("href")).toBe("#/milestone/dashboard/settings");
		expect(card.querySelector("p")?.textContent).toBe(
			"Let maintainers configure the product.",
		);
		const stops = [
			...card.querySelectorAll("[data-phase-branches] [data-stop]"),
		];
		expect(stops).toHaveLength(2);
		expect(
			stops.map((stop) => stop.querySelector("a")?.getAttribute("href")),
		).toEqual([
			"#/phase/dashboard/settings-foundation",
			"#/phase/dashboard/settings-page",
		]);
		expect(
			stops.map((stop) => stop.querySelector(".stop-note")?.textContent),
		).toEqual(["Plan ready", "Outline"]);
		expect(card.querySelector("[data-plan-summary]")?.textContent?.trim()).toBe(
			"1 of 2 plans ready",
		);
		expect(
			card.querySelector("[data-planned-updated]")?.textContent,
		).toBeTruthy();
	});

	it("R5 shows planned milestones when Needs you is empty and hides an empty section", async () => {
		await mountWork({ planned_milestones: [planned] });
		expect(document.querySelector('[data-panel="needs-you"]')).toBeNull();
		expect(document.querySelector('[data-panel="planned"]')).not.toBeNull();

		unmount(mounted!);
		mounted = undefined;
		await mountWork({});
		expect(document.querySelector('[data-panel="planned"]')).toBeNull();
	});
});
