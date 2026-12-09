// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { blueprint, phaseResponse, stagesAt } from "../../testing/phaseFixture";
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

const phasePayload = phaseResponse(
	{ blueprint: blueprint() },
	{ current: "build", stages: stagesAt("build") },
);

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
		goal: "",
		kind: "deliver",
		finished: false,
		area: "",
		phases: [
			{
				subject: "phase-overview",
				title: "Phase overview UI",
				ordinal: 1,
				state: "in_progress",
				done: 1,
				total: 2,
			},
		],
		tasks: [
			{
				id: "t1",
				subject: "t1",
				title: "Chrome",
				phase: "phase-overview",
				status: "done",
			},
		],
		needs_you: [],
		backlog: [],
		...partial,
	} as EffortView;
}

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [effort({ effort: "dashboard" })],
} as Snapshot;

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

async function mountApp(hash: string) {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/token")) return json({ token: snapshot.token });
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/journal")) return json({ open: [], rest: [] });
			if (url.includes("/api/phase")) return json(phasePayload);
			if (url.includes("/api/task?")) {
				return json({
					detail: { id: "t1", subject: "t1", title: "Chrome", status: "done" },
				});
			}
			return json(snapshot);
		}),
	);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

const PAGE = "#/phase/dashboard/phase-overview";

async function openTask() {
	window.location.hash = "#/task/t1";
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await settle();
}

describe("phase page leaf views", () => {
	it("R26 a leaf view opened from the phase page leaves the page in place behind it", async () => {
		await mountApp(PAGE);
		await openTask();
		expect(
			document.querySelector('[role="dialog"][data-detail="task"]'),
		).not.toBeNull();
		const page = document.querySelector("main [data-phase-page]");
		expect(page).not.toBeNull();
		expect(page?.querySelector("[data-phase-title]")?.textContent?.trim()).toBe(
			"Phase overview UI",
		);
	});

	it("R27 closing a leaf modal returns to the phase page URL", async () => {
		await mountApp(PAGE);
		await openTask();
		const back = document.querySelector<HTMLElement>(
			'[data-act="close-detail"]',
		);
		expect(back).not.toBeNull();
		back!.click();
		await settle();
		expect(window.location.hash).toBe(PAGE);
		expect(document.querySelector('[role="dialog"]')).toBeNull();
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
	});
});
