// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effortHref, taskHref } from "../../detail";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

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

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [effort({ effort: "dashboard" })],
} as Snapshot;

const taskPayload = {
	detail: { id: "t1", subject: "t1", title: "Sample task", status: "ready" },
};

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

function stubFetch() {
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = String(input);
			if ((init?.method || "GET").toUpperCase() === "POST") {
				return json({ ok: true });
			}
			if (url.includes("/api/task?")) return json(taskPayload);
			return json(snapshot);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
	return fetchMock;
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountApp() {
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

async function openDetail() {
	window.location.hash = taskHref("t1");
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await settle();
}

async function pressEscape() {
	const target = document.activeElement ?? document.body;
	target.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	await settle();
}

function detail() {
	return document.querySelector<HTMLElement>("[data-detail]");
}

describe("detail dialog", () => {
	beforeEach(async () => {
		stubFetch();
		await mountApp();
		await openDetail();
	});

	it("lays the detail dialog out as a column", () => {
		const content = detail();
		expect(content).toBeTruthy();
		expect(content!.classList.contains("flex-col")).toBe(true);
		expect(content!.classList.contains("flex")).toBe(true);
		expect(content!.classList.contains("grid")).toBe(false);
	});

	it("lets only the body of the detail dialog scroll", () => {
		const body = detail()!.querySelector<HTMLElement>(".overflow-y-auto");
		expect(body).toBeTruthy();
		expect(body!.classList.contains("min-h-0")).toBe(true);
		expect(body!.classList.contains("flex-1")).toBe(true);
	});

	it("closes the detail overlay on Escape", async () => {
		expect(detail()).toBeTruthy();
		await pressEscape();
		expect(detail()).toBeNull();
		expect(window.location.hash).not.toContain("/task/");
	});
});

describe("detail dialog opener focus", () => {
	it("returns focus to the opener after Escape closes the detail overlay", async () => {
		stubFetch();
		window.location.hash = effortHref("dashboard");
		await mountApp();
		const row = document.createElement("a");
		row.href = taskHref("t1");
		document.body.append(row);
		row.focus();
		window.location.hash = row.getAttribute("href") ?? "";
		window.dispatchEvent(new HashChangeEvent("hashchange"));
		await settle();
		expect(detail()).toBeTruthy();
		await pressEscape();
		expect(detail()).toBeNull();
		expect(document.activeElement).toBe(row);
	});
});
