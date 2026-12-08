// @vitest-environment jsdom
/**
 * Write-action acceptance cases for the web dashboard UI.
 *
 * R20: The page asks for confirmation before it sends a store write.
 * R27: When the write fails, the page shows that error.
 */

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
	BACKLOG_CHOICES,
	beginWrite,
	DISMISS_REASONS,
	writeBody,
} from "./actions";
import { appSource } from "./appSource";
import { backlogHref, needsHref } from "./detail";
import { mountApp } from "./testing/mountApp";
import type { DeepPartial, EffortView, Snapshot } from "./types";

const here = path.dirname(fileURLToPath(import.meta.url));

const actionsSource = readFileSync(path.join(here, "actions.ts"), "utf8");
const apiSource = readFileSync(path.join(here, "api.ts"), "utf8");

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

function stubFetch(
	snap: Snapshot,
	details: DetailMap = {},
	options: {
		postBacklog?: (body: unknown) => Response | Promise<Response>;
	} = {},
) {
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = String(input);
			const method = (init?.method || "GET").toUpperCase();

			if (method === "POST" && url.includes("/api/backlog")) {
				const body = init?.body ? JSON.parse(String(init.body)) : {};
				if (options.postBacklog) return options.postBacklog(body);
				return new Response(JSON.stringify({ ok: true }), {
					status: 200,
					headers: { "content-type": "application/json" },
				});
			}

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
		},
	);
	vi.stubGlobal("fetch", fetchMock);
	return fetchMock;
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

function postCalls(fetchMock: ReturnType<typeof vi.fn>): string[] {
	return fetchMock.mock.calls
		.filter((call) => {
			const init = call[1] as RequestInit | undefined;
			return (init?.method || "GET").toUpperCase() === "POST";
		})
		.map((call) => String(call[0]));
}

const backlogPayload = {
	item: {
		id: "b1",
		subject: "later-idea",
		text: "later idea",
		status: "open",
		labels: [],
	},
};

function backlogSnapshot(): Snapshot {
	return makeSnapshot([effort({ effort: "dashboard" })]);
}

async function settle(): Promise<void> {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function openPromoteConfirm(): Promise<void> {
	await mountDashboard();
	await openAndSettle(backlogHref("dashboard", "b1"));
	document
		.querySelector<HTMLButtonElement>('[data-write-action="promote"]')!
		.click();
	flushSync();
}

describe("web-dashboard actions", () => {
	it("R20: The page asks for confirmation before it sends a store write.", async () => {
		expect(appSource).toContain("data-confirm-submit");
		expect(actionsSource).toMatch(/beginWrite|writeBody/);
		expect(apiSource).toContain('method: "POST"');

		const pending = beginWrite(
			"dashboard",
			backlogPayload,
			BACKLOG_CHOICES[0]!,
		);
		expect(pending).toEqual({
			effort: "dashboard",
			id: "b1",
			action: "promote",
			label: "Promote",
		});
		expect(writeBody(pending!)).toEqual({
			effort: "dashboard",
			id: "b1",
			action: "promote",
		});

		const fetchMock = stubFetch(backlogSnapshot(), {
			"/api/backlog?": backlogPayload,
		});
		await openPromoteConfirm();
		expect(document.querySelector("[data-confirm]")).toBeTruthy();
		expect(document.querySelector("[data-confirm-note]")).toBeNull();
		expect(postCalls(fetchMock)).toEqual([]);

		document.querySelector<HTMLButtonElement>("[data-confirm-submit]")!.click();
		await settle();

		expect(postCalls(fetchMock)).toEqual([
			expect.stringContaining("/api/backlog"),
		]);
		const postCall = fetchMock.mock.calls.find((call) => {
			const init = call[1] as RequestInit | undefined;
			return (init?.method || "").toUpperCase() === "POST";
		});
		expect(JSON.parse(String((postCall![1] as RequestInit).body))).toEqual({
			effort: "dashboard",
			id: "b1",
			action: "promote",
		});
	});

	it("R27: When the write fails, the page shows that error.", async () => {
		const message = "record changed since opened";
		stubFetch(
			backlogSnapshot(),
			{ "/api/backlog?": backlogPayload },
			{
				postBacklog: () =>
					new Response(JSON.stringify({ error: message }), {
						status: 409,
						headers: { "content-type": "application/json" },
					}),
			},
		);

		await openPromoteConfirm();
		document.querySelector<HTMLButtonElement>("[data-confirm-submit]")!.click();
		await settle();

		expect(document.querySelector("[data-write-error]")?.textContent).toContain(
			message,
		);
		expect(document.querySelector("[data-confirm]")).toBeTruthy();
	});

	it.each(["needs-human", "unsigned-check", "blocking-question"])(
		"R7: a %s Needs you item has no action buttons",
		async (kind) => {
			const item = {
				kind,
				id: "n1",
				subject: "waiting-item",
				text: "waiting item",
				revision: "sha256:abc",
			};
			stubFetch(
				makeSnapshot([effort({ effort: "dashboard", needs_you: [item] })]),
				{ "/api/needs?": { item } },
			);

			await mountDashboard();
			await openAndSettle(needsHref("dashboard", "n1"));

			const detail = document.querySelector('[data-detail="needs"]')!;
			expect(detail.textContent).toContain("waiting item");
			expect(detail.querySelector("[data-write-actions]")).toBeNull();
			expect(
				[...detail.querySelectorAll("button")].map((button) =>
					button.textContent?.trim(),
				),
			).toEqual(["Back"]);
		},
	);
});

describe("R18 idea dismiss body", () => {
	const dismiss = {
		effort: "alpha",
		id: "rec-1",
		action: "dismiss",
		label: "Dismiss",
	};

	it("R18 carries the reason", () => {
		expect(writeBody(dismiss, "wont-do")).toEqual({
			effort: "alpha",
			id: "rec-1",
			action: "dismiss",
			reason: "wont-do",
		});
	});

	it("R18 carries replaced_by only for duplicate and superseded", () => {
		expect(writeBody(dismiss, "duplicate", " other ")).toMatchObject({
			reason: "duplicate",
			replaced_by: "other",
		});
		expect(writeBody(dismiss, "obsolete", "other")).not.toHaveProperty(
			"replaced_by",
		);
	});

	it("R18 never offers unrecorded", () => {
		expect(DISMISS_REASONS).not.toContain("unrecorded");
	});
});
