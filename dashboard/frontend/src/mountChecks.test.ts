// @vitest-environment jsdom

import { type Component, flushSync, type mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import pins from "./testing/fixtures/http_pins.json";
import { mountApp } from "./testing/mountApp";
import { story } from "./testing/storyFixture";

interface Recorded {
	status: number;
	body: unknown;
}

const RECORDED: Record<string, Recorded> = pins;

const TASK_ID = "<score:work-item:t-one>";
const RECORD_ID = "<tuner:finding:human-finding>";
const IDEA_ID = "<composer:idea:park-me>";
const IDEA = "park-me";

function recordedFor(url: URL): Recorded | undefined {
	const q = url.searchParams;
	switch (url.pathname) {
		case "/api/snapshot":
			return RECORDED.snapshot;
		case "/api/projects":
			return { status: 200, body: [] };
		case "/api/live":
			return { status: 200, body: { runs: [] } };
		case "/api/deliver/story":
			return { status: 200, body: story({ phase: "p-one" }) };
		case "/api/artifacts":
			return { status: 200, body: [] };
		case "/api/areas":
			return RECORDED.areas;
		case "/api/product":
			return RECORDED.product;
		case "/api/architecture":
			return RECORDED.architecture;
		case "/api/hub":
			return RECORDED.hub;
		case "/api/environments":
			return {
				status: 200,
				body: {
					environments: [],
					host: { ownership: true, reason: "", sandbox: true },
					policy: "missing",
					policy_revision: "",
					reason: "",
				},
			};
		case "/api/phase":
			return q.get("effort") === "alpha" && q.get("phase") === "p-one"
				? RECORDED.phase
				: undefined;
		case "/api/task":
			return q.get("id") === TASK_ID ? RECORDED.task : undefined;
		case "/api/record":
			return q.get("id") === RECORD_ID ? RECORDED.record : undefined;
		case "/api/ideas":
			return RECORDED["ideas-index"];
		case `/api/ideas/${IDEA}`:
		case `/api/ideas/${enc(IDEA_ID)}`:
			return RECORDED.idea;
	}
	return undefined;
}

const enc = encodeURIComponent;

const SCREENS: ReadonlyArray<{ name: string; hash: string; text: string }> = [
	{ name: "Hub", hash: "", text: "first phase" },
	{ name: "ProductIndex", hash: "#/areas", text: "Invoices." },
	{
		name: "Legacy Architecture bookmark",
		hash: "#/architecture",
		text: "Invoices.",
	},
	{ name: "Area", hash: "#/area/billing", text: "No efforts in this area." },
	{ name: "Home", hash: "#/effort/alpha", text: "ship alpha" },
	{ name: "PhasePage", hash: "#/phase/alpha/p-one", text: "first phase" },
	{
		name: "Overlay task",
		hash: `#/task/${enc(TASK_ID)}`,
		text: "placeholder text for Description.",
	},
	{
		name: "Overlay record",
		hash: `#/record/${enc(RECORD_ID)}`,
		text: "tuner:finding",
	},
	{
		name: "Retired needs bookmark",
		hash: `#/needs/alpha/${enc(RECORD_ID)}`,
		text: "first phase",
	},
	{ name: "Ideas", hash: "#/ideas", text: "Park this idea." },
	{ name: "Idea page", hash: `#/ideas/${IDEA}`, text: "Park this idea." },
	{
		name: "Retired backlog bookmark",
		hash: `#/backlog/alpha/${enc(IDEA_ID)}`,
		text: "Park this idea.",
	},
];

const FAILURE_SURFACES = [
	".error-note",
	".hub-status[role=alert]",
	".write-error",
	"[data-error]",
];

let mounted: ReturnType<typeof mount> | undefined;
let problems: string[] = [];
let unmatched: string[] = [];

function describeProblem(value: unknown): string {
	return value instanceof Error
		? (value.stack ?? value.message)
		: String(value);
}

function onWindowError(event: ErrorEvent) {
	problems.push(
		`window error: ${describeProblem(event.error ?? event.message)}`,
	);
	event.preventDefault();
}

function onRejection(event: PromiseRejectionEvent) {
	problems.push(`unhandled rejection: ${describeProblem(event.reason)}`);
	event.preventDefault();
}

beforeEach(() => {
	problems = [];
	unmatched = [];
	document.body.innerHTML = "";
	window.location.hash = "";
	vi.useFakeTimers();
	vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
		problems.push(`console.error: ${args.map(describeProblem).join(" ")}`);
	});
	vi.spyOn(console, "warn").mockImplementation((...args: unknown[]) => {
		problems.push(`console.warn: ${args.map(describeProblem).join(" ")}`);
	});
	window.addEventListener("error", onWindowError);
	window.addEventListener("unhandledrejection", onRejection);
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = new URL(String(input), "http://localhost");
			const hit = recordedFor(url);
			if (!hit) {
				unmatched.push(`${url.pathname}${url.search}`);
				return new Response(JSON.stringify({ error: "no recorded case" }), {
					status: 404,
				});
			}
			return new Response(JSON.stringify(hit.body), { status: hit.status });
		}),
	);
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	window.removeEventListener("error", onWindowError);
	window.removeEventListener("unhandledrejection", onRejection);
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

async function settle() {
	for (let i = 0; i < 4; i += 1) {
		await vi.advanceTimersByTimeAsync(0);
		flushSync();
	}
}

describe("dashboard components mount against the recorded HTTP bodies", () => {
	it("serves the recorded bodies it mounts against", () => {
		for (const name of [
			"token",
			"snapshot",
			"areas",
			"product",
			"architecture",
			"hub",
			"phase",
			"task",
			"record",
			"ideas-index",
			"idea",
		]) {
			expect(RECORDED[name]?.status, name).toBe(200);
		}
	});

	it.each(SCREENS)("$name mounts without an error", async ({ hash, text }) => {
		window.location.hash = hash;
		const module = await import("./App.svelte");
		mounted = (await mountApp(module.default as Component)).instance;
		await settle();

		expect(problems).toEqual([]);
		expect(unmatched).toEqual([]);
		for (const selector of FAILURE_SURFACES) {
			expect(
				[...document.querySelectorAll(selector)].map((el) => el.textContent),
				selector,
			).toEqual([]);
		}
		expect(document.body.textContent).toContain(text);
	});

	it("surfaces a failed answer instead of mounting silently", async () => {
		window.location.hash = "#/task/rec-missing";
		const module = await import("./App.svelte");
		mounted = (await mountApp(module.default as Component)).instance;
		await settle();
		expect(unmatched).toContain("/api/task?id=rec-missing");
		expect(document.querySelector(".error-note")).not.toBeNull();
	});
});
