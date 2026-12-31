// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { detailTarget } from "./detail";
import { parseRoute } from "./router";
import type { DeepPartial, EffortView, Snapshot } from "./types";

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

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
		goal: "",
		kind: "deliver",
		finished: false,
		area: "",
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
	efforts: [
		effort({ effort: "invoicing", goal: "Ship invoicing" }),
		effort({ effort: "web" }),
	],
} as Snapshot;

const ideaPayload = {
	id: "b1",
	subject: "park-idea",
	title: "Park the idea",
	stage: "rough",
	stage_title: "Rough",
	action: "finish",
	area: "",
	area_title: "Unassigned",
	labels: [],
	recorded_at: "2026-01-01T00:00:00+00:00",
	problem: "",
	success: "",
	question: "",
	answer: "",
	missing: ["Problem", "Success"],
	line: "Needs a problem and a success statement",
	research: [],
	work: null,
	prompts: { promote_phase: null, promote_milestone: null, research: null },
	dismiss_reasons: ["obsolete"],
	replacement_reasons: [],
	can_dismiss: true,
	can_edit: true,
	revision:
		"sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
	question_locked: false,
	areas: [],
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

async function mountApp(hash: string) {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/ideas/")) return json(ideaPayload);
			return json(snapshot);
		}),
	);
	window.location.hash = hash;
	const module = await import("./App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

describe("retired needs route", () => {
	it("R5 the route #/needs renders the work hub", async () => {
		await mountApp("#/needs");
		expect(document.querySelector("[data-hub]")).not.toBeNull();
		expect(document.querySelector("main")?.getAttribute("data-route")).toBe(
			"home",
		);
	});

	it("R5 parseRoute returns home for #/needs", () => {
		expect(parseRoute("#/needs").name).toBe("home");
	});

	it("an old needs overlay deep link renders the work hub", async () => {
		await mountApp("#/needs/invoicing/n1");
		expect(detailTarget(parseRoute("#/needs/invoicing/n1"))).toBeNull();
		expect(document.querySelector("[data-hub]")).not.toBeNull();
		expect(document.querySelector("[data-detail]")).toBeNull();
		expect(document.querySelector(".error-note")).toBeNull();
	});
});

describe("retired backlog route", () => {
	it("R6 the route #/backlog renders the work hub", async () => {
		await mountApp("#/backlog");
		expect(document.querySelector("[data-hub]")).not.toBeNull();
		expect(document.querySelector("main")?.getAttribute("data-route")).toBe(
			"home",
		);
	});

	it("R6 parseRoute returns home for #/backlog", () => {
		expect(parseRoute("#/backlog").name).toBe("home");
	});

	it("R6 the backlog deep link is the idea page", () => {
		const route = parseRoute("#/backlog/invoicing/b1");
		expect(detailTarget(route)).toBeNull();
		expect(route).toMatchObject({ name: "ideas", raw: "ideas/b1" });
	});
});

describe("old idea links", () => {
	it("R6 deep link #/backlog/<effort>/<id> opens the idea page", async () => {
		await mountApp("#/backlog/invoicing/b1");
		expect(document.querySelector("main")?.getAttribute("data-route")).toBe(
			"ideas",
		);
		expect(window.location.hash).toBe("#/ideas/b1");
		expect(document.querySelector("[data-detail]")).toBeNull();
		expect(
			document.querySelector("main [data-idea-page] h1")?.textContent,
		).toBe("Park the idea");
	});
});
