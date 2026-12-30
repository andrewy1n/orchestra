// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EnvironmentRow, HubItem } from "../../../api-types";
import { preview } from "../../../testing/preview";
import { environments } from "../../state/environments.svelte";
import { navigation } from "../../state/route.svelte";
import BranchPeek from "./BranchPeek.svelte";
import CopyValue from "./CopyValue.svelte";
import PhaseEnvironment from "./PhaseEnvironment.svelte";
import ReviewLaunch from "./ReviewLaunch.svelte";
import TaskEnvironment from "./TaskEnvironment.svelte";

let mounted: ReturnType<typeof mount> | undefined;

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

function row(over: Partial<EnvironmentRow> = {}): EnvironmentRow {
	return {
		actions: ["stop", "restart"],
		availability: "available",
		branch: "phase/bp-build",
		current: true,
		database_isolated: true,
		effort: "e2e-bp",
		generation: "healthy:1:2",
		health: "healthy",
		id: "env-1",
		identity: { device: 1, inode: 2 },
		kind: "phase",
		owner_class: "human",
		phase: "bp-build",
		preview_url: "http://127.0.0.1:5214/",
		reason: "",
		sandbox: true,
		seed: "demo",
		services: [
			{
				health: "healthy",
				name: "web",
				url: "http://127.0.0.1:5214/",
			},
		],
		state: "healthy",
		task: "",
		worktree: "/tmp/worktrees/bp-build",
		cleanup: [],
		...over,
	};
}

function item(): HubItem {
	return {
		effort: "e2e-bp",
		href: "#/phase/e2e-bp/bp-build",
		kind: "phase",
		reason: "Updated 2 days ago",
		running: true,
		step: "build",
		subject: "bp-build",
		title: "Building blueprint phase",
		updated_at: "2026-01-01T00:00:00Z",
		area: "e2e",
		area_title: "E2E",
		effort_kind: "deliver",
		progress: null,
		preview: preview(),
	};
}

function listing(rows: EnvironmentRow[]) {
	environments.data = {
		environments: rows,
		host: { ownership: true, reason: "", sandbox: true },
		policy: "trusted",
		policy_revision: "abc",
		reason: "",
	};
	environments.status = "ready";
	environments.error = "";
}

function labels(root: ParentNode): string[] {
	return [...root.querySelectorAll("dt, .peek-label")].map((node) =>
		(node.textContent ?? "").trim(),
	);
}

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "#/phase/e2e-bp/bp-build/tab/build";
	navigation.reset();
	environments.reset();
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => json({ chunks: [] })),
	);
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	environments.reset();
	vi.unstubAllGlobals();
});

describe("environment copy and facts", () => {
	it("keeps one visible label and places copy beside the value", () => {
		mounted = mount(CopyValue as Component<{ label: string; value: string }>, {
			target: document.body,
			props: { label: "Branch", value: "phase/bp-build" },
		});
		flushSync();
		expect(document.querySelector(".peek-label")).toBeNull();
		expect(document.querySelector("code")?.textContent).toBe("phase/bp-build");
		expect(document.querySelector("button")?.getAttribute("aria-label")).toBe(
			"Copy Branch",
		);
	});

	it("shows each phase fact label once and a disclosure summary", () => {
		listing([row()]);
		mounted = mount(PhaseEnvironment, { target: document.body });
		flushSync();
		const panel = document.querySelector("[data-phase-environment]");
		expect(panel).toBeTruthy();
		expect(labels(panel ?? document)).toEqual([
			"Branch",
			"Worktree",
			"Owner",
			"Sandbox",
			"Database",
			"Seed",
			"Cleanup",
		]);
		expect(panel?.querySelector("summary")?.textContent).toContain(
			"Phase environment",
		);
		expect(panel?.querySelector(".env-chevron")).toBeTruthy();
		expect(panel?.querySelector("[data-environment-health]")?.textContent).toBe(
			"1 service healthy",
		);
		expect(
			panel?.querySelector("[data-environment-services]")?.textContent,
		).toContain("web");
		expect(panel?.textContent).toContain("Isolated data");
		expect(panel?.textContent).not.toContain("Isolated with demo data");
	});

	it("does not repeat a missing-policy reason under the summary", () => {
		listing([
			row({
				availability: "unavailable",
				reason: "committed project policy is missing",
				state: "unknown",
				services: [],
				actions: [],
			}),
		]);
		mounted = mount(PhaseEnvironment, { target: document.body });
		flushSync();
		const panel = document.querySelector("[data-phase-environment]");
		const text = panel?.textContent ?? "";
		expect(text.split("committed project policy is missing")).toHaveLength(2);
		expect(panel?.querySelector("[data-environment-unavailable]")).toBeNull();
	});
});

describe("task inspector environment", () => {
	it("shows each task fact label once", () => {
		listing([
			row({
				id: "task-1",
				kind: "task",
				task: "bp-build-1",
				branch: "task/bp-build/bp-build-1",
				availability: "removed",
				state: "stopped",
				sandbox: null,
				services: [],
				actions: [],
			}),
		]);
		mounted = mount(TaskEnvironment as Component<{ task: string }>, {
			target: document.body,
			props: { task: "bp-build-1" },
		});
		flushSync();
		const panel = document.querySelector("[data-task-environment]");
		expect(labels(panel ?? document)).toEqual([
			"Branch",
			"Worktree",
			"Cleanup",
		]);
		expect((panel?.textContent ?? "").split("Worktree removed")).toHaveLength(
			2,
		);
	});
});

describe("work card branch peek", () => {
	it("keeps peek labels unique and marks the environment link", () => {
		listing([row()]);
		mounted = mount(BranchPeek as Component<{ item: HubItem }>, {
			target: document.body,
			props: { item: item() },
		});
		flushSync();
		const trigger = document.querySelector("[data-phase-branch]");
		expect(trigger?.querySelector("span")?.textContent).toBe("bp-build");
		trigger?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
		flushSync();
		const peek = document.querySelector("[data-peek]");
		expect(peek).toBeTruthy();
		expect(labels(peek ?? document)).toEqual(["Branch", "Worktree"]);
		const link = peek?.querySelector("[data-view-environment]");
		expect(link?.textContent).toContain("View environment");
		expect(link?.querySelector("svg")).toBeTruthy();
	});
});

describe("review launch", () => {
	it("does not repeat the health line when it matches the explanation", () => {
		listing([
			row({
				availability: "removed",
				reason: "Worktree removed",
				state: "stopped",
				services: [],
				actions: [],
				preview_url: null,
			}),
		]);
		mounted = mount(
			ReviewLaunch as Component<{ effort: string; phase: string }>,
			{
				target: document.body,
				props: { effort: "e2e-bp", phase: "bp-build" },
			},
		);
		flushSync();
		const launch = document.querySelector("[data-review-launch]");
		expect((launch?.textContent ?? "").split("Worktree removed")).toHaveLength(
			2,
		);
		expect(launch?.querySelector(".env-health")).toBeNull();
	});
});
