// @vitest-environment jsdom
/**
 * Side-column acceptance cases for the web dashboard UI.
 *
 * R11: Needs you items for the selected effort.
 * R13: open backlog items for the selected effort.
 */

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { NeedsYouItem } from "./api-types";
import { appSource } from "./appSource";
import { openBacklog } from "./side";
import { mountApp } from "./testing/mountApp";
import type { DeepPartial, EffortView, Snapshot } from "./types";

let mounted: ReturnType<typeof mount> | undefined;

function resetDocument() {
	if (mounted) {
		unmount(mounted);
		mounted = undefined;
	}
	document.body.innerHTML = "";
}

beforeEach(() => {
	resetDocument();
	window.location.hash = "";
	vi.useFakeTimers();
});

afterEach(() => {
	resetDocument();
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
		...partial,
	} as EffortView;
}

function makeSnapshot(efforts: EffortView[], token = "tok-1"): Snapshot {
	return { token, efforts, generated_at: "2026-01-01T00:00:00Z" } as Snapshot;
}

function stubFetch(snap: Snapshot) {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/artifacts")) return Response.json([]);
			return new Response(JSON.stringify(snap), {
				status: 200,
				headers: { "content-type": "application/json" },
			});
		}),
	);
}

async function mountDashboard(): Promise<void> {
	const module = await import("./App.svelte");
	mounted = (await mountApp(module.default as Component)).instance;
}

describe("web-dashboard side", () => {
	it("R11: The side column lists the selected effort's Needs you items.", async () => {
		expect(appSource).toContain("data-side-needs");
		expect(appSource).toContain("data-needs=");
		expect(appSource).toMatch(/effort\?\.needs_you/);

		const needs = [
			{
				kind: "blueprint-review",
				id: "q1",
				title: "Review plan",
				text: "which backend",
			},
			{
				kind: "draft-pr-blockers",
				id: "c1",
				title: "Unblock draft PR #1: Alpha",
				text: "missing reviewer",
			},
		] as NeedsYouItem[];
		const alpha = effort({ effort: "alpha", needs_you: needs });
		const beta = effort({
			effort: "beta",
			needs_you: [
				{
					kind: "blueprint-review",
					id: "nh1",
					title: "Review the blueprint: Beta",
					text: "decide",
				},
			],
		});

		expect(alpha.needs_you.map((n) => n.id)).toEqual(["q1", "c1"]);
		expect(beta.needs_you.map((n) => n.id)).toEqual(["nh1"]);

		stubFetch(makeSnapshot([alpha, beta]));
		window.location.hash = "#/effort/alpha";
		await mountDashboard();
		const side = document.querySelector("[data-side-needs]");
		expect(side).toBeTruthy();
		expect(document.querySelector('[data-needs="q1"]')).toBeTruthy();
		expect(document.querySelector('[data-needs="c1"]')).toBeTruthy();
		expect(document.querySelector('[data-needs="nh1"]')).toBeNull();

		window.location.hash = "#/effort/beta";
		await vi.advanceTimersByTimeAsync(0);
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		flushSync();
		await vi.advanceTimersByTimeAsync(0);
		flushSync();

		expect(document.querySelector('[data-needs="nh1"]')).toBeTruthy();
		expect(document.querySelector('[data-needs="q1"]')).toBeNull();
	});

	it("R13: The side column lists the selected effort's open backlog items.", async () => {
		expect(appSource).toContain("data-side-backlog");
		expect(appSource).toContain("data-backlog=");
		expect(appSource).toMatch(/openBacklog|backlogItems/);

		const alpha = effort({
			effort: "alpha",
			backlog: [
				{
					id: "b1",
					subject: "park-me",
					text: "parked work",
					status: "open",
					kind: "",
					labels: [],
					area: "",
					state: "open",
					source: "chat",
				},
				{
					id: "b2",
					subject: "already-done",
					text: "closed",
					status: "dismissed",
					kind: "",
					labels: [],
					area: "",
					state: "open",
				},
			],
		});
		const beta = effort({
			effort: "beta",
			backlog: [
				{
					id: "b3",
					subject: "other-park",
					text: "beta park",
					status: "open",
					kind: "",
					labels: [],
					area: "",
					state: "open",
				},
			],
		});

		expect(openBacklog(alpha).map((b) => b.id)).toEqual(["b1"]);
		expect(openBacklog(beta).map((b) => b.id)).toEqual(["b3"]);

		stubFetch(makeSnapshot([alpha, beta]));
		window.location.hash = "#/effort/alpha";
		await mountDashboard();
		expect(document.querySelector('[data-backlog="b1"]')).toBeTruthy();
		expect(
			document.querySelector('[data-backlog="b1"]')?.textContent,
		).toContain("park-me");
		expect(document.querySelector('[data-backlog="b2"]')).toBeNull();
		expect(document.querySelector('[data-backlog="b3"]')).toBeNull();

		window.location.hash = "#/effort/beta";
		await vi.advanceTimersByTimeAsync(0);
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		flushSync();
		await vi.advanceTimersByTimeAsync(0);
		flushSync();

		expect(document.querySelector('[data-backlog="b3"]')).toBeTruthy();
		expect(document.querySelector('[data-backlog="b1"]')).toBeNull();
	});
});
