// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	DeliverResponse,
	PhaseBlueprint,
	PhaseResponse,
	TaskRow,
	TranscriptResponse,
} from "../../api-types";
import { deliver, taskAttempt } from "../../testing/deliverFixture";
import { FakeEventSource } from "../../testing/fakeEventSource";
import {
	blueprint,
	phaseResponse,
	stagesAt,
	taskRow,
} from "../../testing/phaseFixture";
import { headCheck, repairRound } from "../../testing/stabilizeFixture";
import type { Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;
let token = "tok-1";
let deliverBody: DeliverResponse = deliver({});
let phaseBlueprint: PhaseBlueprint = blueprint();
let tasks: TaskRow[] = [];
let calls: string[] = [];
let transcript: (file: string) => Promise<Response> | Response;

const snapshot = (): Snapshot =>
	({
		token,
		generated_at: "2026-01-01T00:00:00Z",
		efforts: [
			{
				effort: "dashboard",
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
						total: 3,
					},
				],
				tasks: [],
				needs_you: [],
				backlog: [],
			},
		],
	}) as unknown as Snapshot;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "content-type": "application/json" },
	});
}

const ok = (text: string, truncated = false): Response =>
	json({ text, truncated } satisfies TranscriptResponse);

const phaseBody = (): PhaseResponse =>
	phaseResponse(
		{ blueprint: phaseBlueprint, tasks },
		{ current: "build", stages: stagesAt("build") },
	);

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function start(hash: string) {
	calls = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			calls.push(url);
			if (url.includes("/api/token")) return json({ token });
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/phase")) return json(phaseBody());
			if (url.includes("/api/deliver/transcript"))
				return transcript(
					new URL(url, "http://x").searchParams.get("file") ?? "",
				);
			if (url.includes("/api/deliver")) return json(deliverBody);
			return json(snapshot());
		}),
	);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
}

async function visit(hash: string) {
	window.location.hash = hash;
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await settle();
}

const BUILD = "#/phase/dashboard/phase-overview/tab/build";
const PLAN = "#/phase/dashboard/phase-overview/tab/plan";
const transcriptCalls = () => calls.filter((c) => c.includes("/transcript"));
const q = (selector: string) => document.querySelector<HTMLElement>(selector);
const drawer = () => q("[data-build-drawer]");
const dialog = () => q('[data-detail="node-inspector"]');

async function pick(subject: string) {
	q(`[data-work-card="${subject}"]`)?.click();
	await settle();
}

async function openTab(id: string, scope = "drawer") {
	q(`#${scope}-tab-${id}`)?.click();
	await settle();
}

async function advance(ms: number) {
	await vi.advanceTimersByTimeAsync(ms);
	flushSync();
}

function runningFixture(file: string | null = "job-1.transcript") {
	tasks = [
		taskRow("a", { status: "in_progress", wave: 1 }),
		taskRow("b", { wave: 2 }),
		taskRow("c", { wave: 2 }),
	];
	deliverBody = {
		...deliver({}),
		task_attempts: [
			taskAttempt({
				task: "a",
				role: "build",
				job_id: "job-1",
				runner: "codex-std",
				running: true,
				status: "running",
				transcript_file: file,
			}),
		],
	};
}

beforeEach(() => {
	document.body.innerHTML = "";
	window.location.hash = "";
	token = "tok-1";
	deliverBody = deliver({});
	phaseBlueprint = blueprint();
	tasks = [];
	transcript = () => ok("line one\nline two");
	vi.useFakeTimers();
	globalThis.ResizeObserver ??= class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
	window.matchMedia = (query: string) =>
		({
			matches: false,
			media: query,
			addEventListener() {},
			removeEventListener() {},
		}) as unknown as MediaQueryList;
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("node inspector", () => {
	it("R3 keeps the drawer closed until a node is selected", async () => {
		runningFixture();
		await start(BUILD);
		expect(drawer()).toBeNull();
		await pick("a");
		expect(drawer()).not.toBeNull();
		expect(
			[...document.querySelectorAll("[data-build-drawer] [role=tab]")].map(
				(tab) => tab.textContent?.replace(/\s*\(\d+\)/, ""),
			),
		).toEqual(["Summary", "Environment", "Attempts", "Transcript"]);
		expect(transcriptCalls()).toHaveLength(0);
	});

	it("R6 shows the task inspector header with its title and Close on the Waves canvas", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		const header = q(
			"[data-build-drawer] .build-graph-drawer-panel > .node-inspector > header",
		);
		expect(header?.querySelector("h2")?.textContent).toBe("a");
		expect(
			[...(header?.querySelectorAll("button") ?? [])].map((b) =>
				b.getAttribute("aria-label"),
			),
		).toEqual(["Expand", "Close"]);
	});

	it("R3 shows runner pick, dropped candidates, tier moves, and attempts", async () => {
		tasks = [
			taskRow("a", { wave: 1 }),
			taskRow("b", { wave: 2 }),
			taskRow("c", { wave: 2 }),
		];
		deliverBody = {
			...deliver({}),
			task_attempts: [
				taskAttempt({
					task: "a",
					job_id: "job-1",
					runner: "codex-std",
					model: "gpt-x",
					policy: "preference",
					pool: ["codex-std", "claude-sonnet"],
					dropped: ["claude-sonnet: paused"],
					tier_moves: ["standard → heavy"],
					duration_s: 62,
					cost_usd: 0.31,
				}),
				taskAttempt({
					task: "a",
					role: "fix",
					job_id: "job-2",
					status: "refused",
					at: "2026-01-02T00:00:00Z",
				}),
			],
		};
		await start(BUILD);
		await pick("a");
		await openTab("attempts");
		const text = drawer()?.textContent ?? "";
		expect(text).toContain("codex-std");
		expect(text).toContain("claude-sonnet: paused");
		expect(text).toContain("standard → heavy");
		expect(text).toContain("1m 02s");
		expect(text).toContain("Not recorded");
		expect(
			document.querySelectorAll("[data-inspector-attempts] li"),
		).toHaveLength(2);
	});

	it("R3 lists planned attributes and marks missing values", async () => {
		tasks = [
			taskRow("a", { wave: 1, size: "M", touches: ["x.py"] }),
			taskRow("b", { wave: 2 }),
			taskRow("c", { wave: 2 }),
		];
		await start(BUILD);
		await pick("a");
		await openTab("summary");
		const text = q("[data-inspector-summary]")?.textContent ?? "";
		expect(text).toContain("x.py");
		expect(text).toContain("Not recorded");
		expect(q("[data-inspector-unavailable]")).toBeNull();
	});

	it("R3 opens the Stabilize view from the summary node and the view control", async () => {
		tasks = [
			taskRow("a", { wave: 1 }),
			taskRow("b", { wave: 2 }),
			taskRow("c", { wave: 2 }),
		];
		await start(BUILD);
		expect(q("[data-stabilize-view]")).toBeNull();
		q('[data-graph-node="stabilize"]')?.click();
		await settle();
		expect(q("[data-stabilize-view]")).not.toBeNull();
		q("[data-stabilize-expand]")?.click();
		await settle();
		expect(q('[data-detail="stabilize"] [data-stabilize-view]')).not.toBeNull();
		q('[data-detail="stabilize"] [data-stabilize-back]')?.click();
		await settle();
		expect(q('[data-detail="stabilize"]')).toBeNull();
		expect(q("[data-stabilize-view]")).not.toBeNull();
		q("[data-stabilize-close]")?.click();
		await settle();
		expect(q("[data-stabilize-view]")).toBeNull();
		expect(transcriptCalls()).toHaveLength(0);
	});

	it("R3 reports a historical attempt without a transcript file", async () => {
		runningFixture(null);
		deliverBody.task_attempts[0].running = false;
		deliverBody.task_attempts[0].status = "ok";
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		expect(q("[data-inspector-unavailable]")?.textContent).toContain(
			"No transcript was recorded",
		);
		expect(transcriptCalls()).toHaveLength(0);
	});

	it("R3 fetches a bounded tail on demand and notes truncation", async () => {
		runningFixture();
		transcript = () => ok("tail text <b>x</b>", true);
		await start(BUILD);
		await pick("a");
		expect(transcriptCalls()).toHaveLength(0);
		await openTab("transcript");
		expect(transcriptCalls()).toHaveLength(1);
		expect(transcriptCalls()[0]).toContain("file=job-1.transcript");
		expect(transcriptCalls()[0]).toContain("effort=dashboard");
		expect(q(".node-inspector-transcript")?.textContent).toBe(
			"tail text <b>x</b>",
		);
		expect(q(".node-inspector-transcript b")).toBeNull();
		expect(q("[data-transcript-truncated]")).not.toBeNull();
	});

	it("R3 distinguishes a missing file from a read error", async () => {
		runningFixture();
		deliverBody.task_attempts[0].running = false;
		transcript = () => json({ error: "gone" }, 404);
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		expect(q('[data-inspector-transcript="absent"]')).not.toBeNull();
		await openTab("attempts");
		transcript = () => json({ error: "boom" }, 500);
		await openTab("transcript");
		expect(q('[data-inspector-transcript="error"]')).not.toBeNull();
		expect(q("[role=alert]")?.textContent).toContain("500");
	});

	it("R3 polls every 2 seconds only while the transcript is visible for a running job", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(0);
		await openTab("transcript");
		expect(transcriptCalls()).toHaveLength(1);
		await advance(2000);
		expect(transcriptCalls()).toHaveLength(2);
		await advance(4000);
		expect(transcriptCalls()).toHaveLength(4);
	});

	it("R3 does not stack requests while one is in flight", async () => {
		runningFixture();
		let release: () => void = () => {};
		transcript = () =>
			new Promise<Response>((resolve) => {
				release = () => resolve(ok("slow"));
			});
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(1);
		release();
		await settle();
		expect(q(".node-inspector-transcript")?.textContent).toBe("slow");
	});

	it("R3 stops polling when the subtab changes", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		await openTab("summary");
		const before = transcriptCalls().length;
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(before);
	});

	it("R3 stops polling when the drawer closes", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		q("[data-inspector-close]")?.click();
		await settle();
		const before = transcriptCalls().length;
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(before);
		expect(drawer()).toBeNull();
	});

	it("R3 stops polling after the Build tab or route changes", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		await visit(PLAN);
		expect(drawer()).toBeNull();
		const before = transcriptCalls().length;
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(before);
		await visit(BUILD);
		expect(drawer()).toBeNull();
		await visit("#/");
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(before);
	});

	it("R3 stops polling after unmount", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		unmount(mounted as ReturnType<typeof mount>);
		mounted = undefined;
		const before = transcriptCalls().length;
		await advance(6000);
		expect(transcriptCalls()).toHaveLength(before);
	});

	it("R3 stops polling and fetches the final tail when the job completes", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		deliverBody = {
			...deliverBody,
			task_attempts: [
				{ ...deliverBody.task_attempts[0], running: false, status: "ok" },
			],
		};
		transcript = () => ok("final tail");
		token = "tok-2";
		FakeEventSource.emit("tok-2");
		await advance(2000);
		await settle();
		expect(q(".node-inspector-transcript")?.textContent).toBe("final tail");
		const before = transcriptCalls().length;
		await advance(10000);
		expect(transcriptCalls()).toHaveLength(before);
	});

	it("R3 stops polling when the run is no longer live", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		deliverBody = {
			...deliverBody,
			...deliver({ status: "stopped" }),
			task_attempts: deliverBody.task_attempts,
		};
		token = "tok-2";
		FakeEventSource.emit("tok-2");
		await advance(2000);
		await settle();
		const before = transcriptCalls().length;
		await advance(10000);
		expect(transcriptCalls()).toHaveLength(before);
	});

	it("R3 ignores a late response after a new selection", async () => {
		tasks = [
			taskRow("a", { wave: 1 }),
			taskRow("b", { wave: 2 }),
			taskRow("c", { wave: 2 }),
		];
		deliverBody = {
			...deliver({}),
			task_attempts: [
				taskAttempt({
					task: "a",
					job_id: "ja",
					transcript_file: "a.transcript",
					running: true,
				}),
				taskAttempt({
					task: "b",
					job_id: "jb",
					transcript_file: "b.transcript",
					running: true,
				}),
			],
		};
		const pending = new Map<string, () => void>();
		transcript = (file) =>
			new Promise<Response>((resolve) => {
				pending.set(file, () => resolve(ok(`text of ${file}`)));
			});
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		await pick("b");
		expect(pending.has("b.transcript")).toBe(true);
		pending.get("a.transcript")?.();
		await settle();
		expect(q(".node-inspector-transcript")).toBeNull();
		pending.get("b.transcript")?.();
		await settle();
		expect(q(".node-inspector-transcript")?.textContent).toBe(
			"text of b.transcript",
		);
	});

	it("R3 moves between subtabs with the arrow keys", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		q("#drawer-tab-summary")?.dispatchEvent(
			new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }),
		);
		await settle();
		expect(q("#drawer-tab-environment")?.getAttribute("aria-selected")).toBe(
			"true",
		);
		expect(document.activeElement?.id).toBe("drawer-tab-environment");
	});

	it("R3 closes the drawer with Escape and returns focus to the node", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		q("#drawer-tab-summary")?.dispatchEvent(
			new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		await settle();
		expect(drawer()).toBeNull();
		expect(document.activeElement).toBe(q(`[data-work-card="a"]`));
	});

	it("R3 expands into the Overlay dialog and returns focus on close", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		const expand = q("[data-inspector-expand]");
		expand?.focus();
		expand?.click();
		await settle();
		expect(dialog()).not.toBeNull();
		expect(document.activeElement?.id).toBe("dialog-tab-summary");
		await openTab("attempts", "dialog");
		expect(dialog()?.textContent).toContain("codex-std");
		await openTab("transcript", "dialog");
		expect(
			q('[data-detail="node-inspector"] .node-inspector-transcript')
				?.textContent,
		).toContain("line one");
		q('[data-detail="node-inspector"] [data-inspector-close]')?.click();
		await settle();
		await advance(0);
		expect(dialog()).toBeNull();
		expect(drawer()).not.toBeNull();
		expect(document.activeElement).toBe(expand);
	});

	it("R3 closes the expanded dialog with Escape", async () => {
		runningFixture();
		await start(BUILD);
		await pick("a");
		q("[data-inspector-expand]")?.click();
		await settle();
		document.dispatchEvent(
			new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		await settle();
		await advance(0);
		expect(dialog()).toBeNull();
	});

	it("R6 opens a matrix cell and shows its fields, history, and verify excerpt", async () => {
		const revision = "abc1234def5678";
		const excerpt = "FAIL tests <b>expected 3</b>";
		tasks = [
			taskRow("a", { wave: 1 }),
			taskRow("b", { wave: 2 }),
			taskRow("c", { wave: 2 }),
		];
		phaseBlueprint = blueprint({
			repair_rounds: [
				repairRound(1, {
					result_revision: revision,
					before: [headCheck("tests", "fail")],
					after: [
						headCheck("tests", "fail", {
							method: "pytest",
							revision,
							recorded_at: "2026-01-02T03:04:05Z",
						}),
					],
				}),
				repairRound(2, { before: [], after: [] }),
			],
		});
		deliverBody = {
			...deliver({}),
			event_groups: [
				{
					group: "phase-verify",
					step: "verify",
					counts: [],
					cost_usd: 0,
					tokens_total: 0,
					events: [
						{
							at: "2026-01-02T03:04:05Z",
							excerpt,
							fields: { revision: revision.slice(0, 7) },
							group: "phase-verify",
							issue: "blocked",
							kind: "VERIFY",
							scope: "phase-overview",
							stats: {},
							summary: "blocking checks failed",
						},
					],
				},
			],
		};
		await start(BUILD);
		q('[data-graph-node="stabilize"]')?.click();
		await settle();
		const cell = () => q('[data-cell="1:tests"]');
		cell()?.focus();
		cell()?.click();
		await settle();
		expect(q("[data-inspector-kind]")?.dataset.inspectorKind).toBe("check");
		expect(q("[data-build-drawer] [role=tab]")).toBeNull();
		expect(q('[data-inspector-field="Check"]')?.textContent).toContain("tests");
		expect(q('[data-inspector-field="Round"]')?.textContent).toContain("1");
		expect(q('[data-inspector-field="State"]')?.textContent).toContain(
			"Failing",
		);
		expect(q('[data-inspector-field="Result"]')?.textContent).toContain("fail");
		expect(q('[data-inspector-field="Method"]')?.textContent).toContain(
			"pytest",
		);
		expect(q('[data-inspector-field="Revision"]')?.textContent).toContain(
			revision,
		);
		expect(q('[data-inspector-field="Recorded time"]')?.textContent).toContain(
			"2026-01-02T03:04:05Z",
		);
		expect(q("[data-inspector-excerpt]")?.textContent).toBe(excerpt);
		expect(q("[data-inspector-excerpt] b")).toBeNull();
		expect(
			[...document.querySelectorAll("[data-history]")].map((item) =>
				item.textContent?.replace(/\s+/g, " ").trim(),
			),
		).toEqual([
			"Before round 1 fail",
			"After round 1 fail",
			"After round 2 Not recorded",
		]);
		expect(transcriptCalls()).toHaveLength(0);
		const expand = q("[data-inspector-expand]");
		expand?.focus();
		expand?.click();
		await settle();
		expect(dialog()?.textContent).toContain(excerpt);
		q('[data-detail="node-inspector"] [data-inspector-close]')?.click();
		await settle();
		await advance(0);
		expect(dialog()).toBeNull();
		expect(document.activeElement).toBe(expand);
		q("[data-build-drawer]")?.dispatchEvent(
			new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		await settle();
		expect(q("[data-stabilize-view]")).not.toBeNull();
		expect(document.activeElement).toBe(cell());

		q('[data-cell="2:tests"]')?.click();
		await settle();
		for (const label of ["Result", "Method", "Revision", "Recorded time"]) {
			expect(q(`[data-inspector-field="${label}"]`)?.textContent).toContain(
				"Not recorded",
			);
		}
		expect(q("[data-inspector-excerpt]")).toBeNull();
		expect(q('[data-inspector-field="State"]')?.textContent).toContain(
			"Not recorded",
		);

		q('[data-build-view="waves"]')?.click();
		await settle();
		await pick("a");
		expect(
			[...document.querySelectorAll("[data-build-drawer] [role=tab]")].map(
				(tab) => tab.textContent?.replace(/\s*\(\d+\)/, ""),
			),
		).toEqual(["Summary", "Environment", "Attempts", "Transcript"]);
	});

	it("R6 opens a repair lane and shows its attempts, transcript, expand, and focus return", async () => {
		tasks = [
			taskRow("a", { wave: 1 }),
			taskRow("b", { wave: 2 }),
			taskRow("c", { wave: 2 }),
		];
		phaseBlueprint = blueprint({
			repair_rounds: [
				repairRound(1, {
					lanes: ["tests"],
					before: [headCheck("tests", "fail")],
					after: [headCheck("tests", "pass")],
				}),
			],
		});
		deliverBody = {
			...deliver({}),
			task_attempts: [
				taskAttempt({
					role: "repair",
					task: "r1-tests",
					runner: "codex-std",
					model: "claude-haiku-5-5",
					status: "failed",
					duration_s: 20,
					cost_usd: 0.2,
				}),
				taskAttempt({
					role: "repair",
					task: "r1-tests",
					runner: "claude-sonnet-5-5",
					model: "claude-sonnet-5-5",
					status: "ok",
					at: "2026-01-01T00:05:00Z",
					duration_s: 90,
					cost_usd: 0.3,
					transcript_file: "lane.transcript",
				}),
			],
		};
		transcript = () => ok("lane tail <b>x</b>");
		await start(BUILD);
		q('[data-graph-node="stabilize"]')?.click();
		await settle();
		const lane = () => q('[data-inspector-target="stabilize:lane:1:tests"]');
		lane()?.focus();
		lane()?.click();
		await settle();
		expect(q("[data-inspector-kind]")?.dataset.inspectorKind).toBe("lane");
		expect(q("[data-build-drawer] [role=tab]")).toBeNull();
		expect(q('[data-inspector-field="Model"]')?.textContent).toContain(
			"Sonnet 5.5",
		);
		expect(q('[data-inspector-field="Status"]')?.textContent).toContain("Done");
		expect(q('[data-inspector-field="Duration"]')?.textContent).toContain(
			"1m 30s",
		);
		expect(q('[data-inspector-field="Cost"]')?.textContent).toContain("$0.50");
		expect(q("[data-inspector-attempts]")?.textContent).toContain("codex-std");
		expect(q("[data-inspector-attempts]")?.textContent).toContain("Haiku 5.5");
		expect(
			document.querySelectorAll("[data-inspector-attempts] li"),
		).toHaveLength(2);
		expect(transcriptCalls()).toHaveLength(1);
		expect(transcriptCalls()[0]).toContain("file=lane.transcript");
		expect(q(".node-inspector-transcript")?.textContent).toBe(
			"lane tail <b>x</b>",
		);
		expect(q(".node-inspector-transcript b")).toBeNull();
		const expand = q("[data-inspector-expand]");
		expand?.focus();
		expand?.click();
		await settle();
		expect(
			q('[data-detail="node-inspector"] .node-inspector-transcript')
				?.textContent,
		).toBe("lane tail <b>x</b>");
		q('[data-detail="node-inspector"] [data-inspector-close]')?.click();
		await settle();
		await advance(0);
		expect(dialog()).toBeNull();
		expect(document.activeElement).toBe(expand);
		q("[data-build-drawer]")?.dispatchEvent(
			new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		await settle();
		expect(q("[data-stabilize-view]")).not.toBeNull();
		expect(document.activeElement).toBe(lane());
		q("[data-build-drawer]")?.dispatchEvent(
			new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		await settle();
		expect(drawer()).toBeNull();
	});

	it("renders structured NDJSON transcripts as a readable timeline with a raw toggle", async () => {
		runningFixture();
		const ndjson = [
			'{"type":"thread.started","thread_id":"t1"}',
			'{"type":"item.completed","item":{"id":"m1","type":"agent_message","text":"Checking **tests**."}}',
			'{"type":"item.completed","item":{"id":"c1","type":"command_execution","command":"/usr/bin/zsh -lc \\"uv run pytest\\"","aggregated_output":"FAILED test_x","exit_code":1}}',
		].join("\n");
		transcript = () => ok(ndjson);
		await start(BUILD);
		await pick("a");
		await openTab("transcript");
		expect(q("[data-transcript-timeline]")).not.toBeNull();
		expect(q('[data-tx-entry="message"]')?.textContent).toContain(
			"Checking tests.",
		);
		const cmd = q('[data-tx-step="command"]');
		expect(cmd?.hasAttribute("open")).toBe(true);
		expect(cmd?.textContent).toContain("uv run pytest");
		expect(cmd?.textContent).toContain("exit 1");
		q("[data-transcript-raw-toggle]")?.click();
		await settle();
		expect(q("[data-transcript-timeline]")).toBeNull();
		expect(q("pre.node-inspector-transcript")?.textContent).toContain(
			'"thread.started"',
		);
	});

	it("opens on what the task delivers and the files in scope", async () => {
		tasks = [
			taskRow("a", {
				wave: 1,
				size: "M",
				requirements: ["R1"],
				touches: [
					"orchestra/a/one.py",
					"orchestra/a/two.py",
					"tests/a/test_one.py",
					"tests/b/test_two.py",
				],
			}),
		];
		phaseBlueprint = blueprint({
			requirements: [
				{
					id: "R1",
					text: "The page loads fast. It also caches.\n- Pre: none.",
					proof_intent: "",
					status: "built",
					work_items: ["a"],
				},
				{
					id: "R2",
					text: "Another task owns this.",
					proof_intent: "",
					status: "built",
					work_items: ["b"],
				},
			],
		});
		await start(BUILD);
		await pick("a");
		expect(q("[data-inspector-delivers] .md")?.textContent?.trim()).toBe(
			"The page loads fast.",
		);
		expect(q("[data-inspector-delivers]")?.textContent).not.toContain(
			"Another task",
		);
		const touches = q("[data-inspector-touches]");
		expect(touches).not.toBeNull();
		expect(touches?.querySelectorAll("li")).toHaveLength(4);
		expect(touches?.textContent).toContain("one.py");
		expect(q("[data-inspector-unrecorded]")).not.toBeNull();
	});
});
