// @vitest-environment jsdom
/**
 * Detail-overlay acceptance cases for the web dashboard UI.
 *
 * R14: phase page shows GET /api/phase.
 * R15: task overlay shows GET /api/task.
 * R16: a retired requirement hash opens the phase page.
 * R17: record overlay shows GET /api/record.
 * R19: backlog overlay shows GET /api/backlog.
 */

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { appSource } from "./appSource";
import {
	backlogHref,
	detailTarget,
	phaseHref,
	recordHref,
	taskHref,
} from "./detail";
import { parseRoute } from "./router";
import { mountApp } from "./testing/mountApp";
import { phaseResponse } from "./testing/phaseFixture";
import type { DeepPartial, EffortView, Snapshot } from "./types";

const here = path.dirname(fileURLToPath(import.meta.url));

const detailSource = readFileSync(path.join(here, "detail.ts"), "utf8");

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

type DetailMap = Record<string, unknown>;

function stubFetch(snap: Snapshot, details: DetailMap = {}) {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/token")) {
				return new Response(JSON.stringify({ token: snap.token }), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}
			if (url.includes("/api/journal")) {
				return new Response(JSON.stringify({ open: [], rest: [] }), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}
			for (const [key, payload] of Object.entries(details)) {
				if (url.includes(key)) {
					return new Response(JSON.stringify(payload), {
						status: 200,
						headers: { "content-type": "application/json" },
					});
				}
			}
			if (url.includes("/api/snapshot")) {
				return new Response(JSON.stringify(snap), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}
			return new Response(JSON.stringify({ error: `unhandled ${url}` }), {
				status: 404,
				headers: { "content-type": "application/json" },
			});
		}),
	);
}

async function mountDashboard(): Promise<void> {
	const module = await import("./App.svelte");
	mounted = (await mountApp(module.default as Component)).instance;
}

async function openAndSettle(hash: string): Promise<void> {
	window.location.hash = hash.replace(/^#/, "");
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

function payloadText(): string {
	return document.querySelector("[data-detail-payload]")?.textContent ?? "";
}

describe("web-dashboard detail", () => {
	it("R14: Opening a phase shows the payload of GET /api/phase on the phase page, with a tab in the URL.", async () => {
		expect(detailSource).toMatch(/phase\?effort=/);

		const href = phaseHref("dashboard", "web-dashboard");
		expect(href).toBe("#/phase/dashboard/web-dashboard");
		expect(phaseHref("dashboard", "web-dashboard", "proof")).toBe(
			"#/phase/dashboard/web-dashboard/tab/proof",
		);
		expect(detailTarget(parseRoute(href))).toEqual({
			kind: "phase",
			apiPath: "phase?effort=dashboard&phase=web-dashboard",
			tab: undefined,
		});
		expect(
			detailTarget(parseRoute("#/phase/dashboard/web-dashboard/tab/plan"))?.tab,
		).toBe("plan");

		stubFetch(makeSnapshot([effort({ effort: "dashboard" })]), {
			"/api/phase?": phaseResponse({
				subject: "web-dashboard",
				title: "Web dashboard",
				blueprint: null,
				body: "Phase body marker",
			}),
		});

		await mountDashboard();
		await openAndSettle(href);
		expect(document.querySelector('[data-detail="phase"]')).toBeTruthy();
		const text = document.querySelector("[data-phase-page]")?.textContent ?? "";
		expect(text).toContain("Web dashboard");
		expect(text).toContain("Phase body marker");
	});

	it("R15: Opening a task shows the payload of GET /api/task.", async () => {
		expect(appSource).toMatch(/taskHref|\/api\/task|task\?id=/);
		expect(detailSource).toMatch(/task\?id=/);

		const href = taskHref("rec-task-1");
		expect(href).toBe("#/task/rec-task-1");
		expect(detailTarget(parseRoute(href))).toEqual({
			kind: "task",
			apiPath: "task?id=rec-task-1",
		});

		const taskPayload = {
			detail: {
				id: "rec-task-1",
				subject: "web-ui-detail",
				title: "Open detail overlays",
				status: "ready",
				description: "Task payload marker",
			},
		};

		stubFetch(
			makeSnapshot([
				effort({
					effort: "dashboard",
					tasks: [
						{
							id: "rec-task-1",
							subject: "web-ui-detail",
							title: "Open detail overlays",
							phase: "web-dashboard",
							status: "ready",
						},
					],
				}),
			]),
			{ "/api/task?": taskPayload },
		);

		await mountDashboard();
		await openAndSettle(href);
		expect(document.querySelector('[data-detail="task"]')).toBeTruthy();
		const text = payloadText();
		expect(text).toContain("web-ui-detail");
		expect(text).toContain("Task payload marker");
		expect(text).toContain("Open detail overlays");
	});

	it("R16: A retired requirement hash opens the phase page.", () => {
		const route = parseRoute("#/requirement/dashboard/web-dashboard/R14");
		expect(route.name).toBe("phase");
		expect(route.raw).toBe("phase/dashboard/web-dashboard");
		expect(detailTarget(route)).toEqual({
			kind: "phase",
			apiPath: "phase?effort=dashboard&phase=web-dashboard",
			tab: undefined,
		});
		expect(detailSource).not.toMatch(/requirement\?effort=/);
	});

	it("R17: Opening a record shows the payload of GET /api/record.", async () => {
		expect(detailSource).toMatch(/record\?id=/);
		expect(appSource).toMatch(/recordHref/);

		const href = recordHref("rec-journal-1");
		expect(href).toBe("#/record/rec-journal-1");
		expect(detailTarget(parseRoute(href))).toEqual({
			kind: "record",
			apiPath: "record?id=rec-journal-1",
		});

		const recordPayload = {
			record: {
				id: "rec-journal-1",
				record_type: "tuner:finding",
				subject: "open-finding",
				body: "Record payload marker",
			},
		};

		stubFetch(makeSnapshot([effort({ effort: "dashboard" })]), {
			"/api/record?": recordPayload,
		});

		await mountDashboard();
		await openAndSettle(href);
		expect(document.querySelector('[data-detail="record"]')).toBeTruthy();
		const text = payloadText();
		expect(text).toContain("tuner:finding");
		expect(text).toContain("Record payload marker");
		expect(text).toContain("open-finding");
	});

	it("R19: Opening a backlog item shows the payload of GET /api/backlog.", async () => {
		expect(detailSource).toMatch(/backlog\?effort=/);
		expect(appSource).toMatch(/backlogHref/);

		const href = backlogHref("dashboard", "b1");
		expect(href).toBe("#/backlog/dashboard/b1");
		expect(detailTarget(parseRoute(href))).toEqual({
			kind: "backlog",
			apiPath: "backlog?effort=dashboard&id=b1",
		});

		const backlogPayload = {
			item: {
				id: "b1",
				subject: "park-me",
				text: "parked work",
				status: "open",
				source: "chat",
				kind: "deliver",
				labels: [],
				area: "",
				state: "open",
			},
		};

		stubFetch(
			makeSnapshot([
				effort({
					effort: "dashboard",
					backlog: [
						{
							id: "b1",
							subject: "park-me",
							text: "parked work",
							status: "open",
							source: "chat",
							kind: "",
							labels: [],
							area: "",
							state: "open",
						},
					],
				}),
			]),
			{ "/api/backlog?": backlogPayload },
		);

		await mountDashboard();
		await openAndSettle(href);
		expect(document.querySelector('[data-detail="backlog"]')).toBeTruthy();
		const text = payloadText();
		expect(text).toContain("park-me");
		expect(text).toContain("parked work");
		expect(text).toContain('"status": "open"');
	});
});
