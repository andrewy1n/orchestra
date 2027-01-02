// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveRun, StoryResponse } from "../../../api-types";
import {
	conversationEntry,
	liveRun,
	STORY_NOW,
	stepCheck,
	story,
	storyStep,
} from "../../../testing/storyFixture";
import { live } from "../../state/live.svelte";
import LiveLine from "./LiveLine.svelte";
import RunStory from "./RunStory.svelte";

let mounted: ReturnType<typeof mount> | undefined;
let body: StoryResponse;
let calls: string[];

const q = (selector: string) => document.querySelector<HTMLElement>(selector);

async function settle(): Promise<void> {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function show(data: StoryResponse): Promise<void> {
	body = data;
	live.now = STORY_NOW;
	live.runs = data.running ? [liveRun()] : [];
	mounted = mount(RunStory as Component<{ phase: string }>, {
		target: document.body,
		props: { phase: "phase-overview" },
	});
	await settle();
}

beforeEach(() => {
	vi.useFakeTimers();
	vi.setSystemTime(STORY_NOW * 1000);
	document.body.innerHTML = "";
	calls = [];
	globalThis.ResizeObserver ??= class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			calls.push(url);
			if (url.includes("deliver/story")) return Response.json(body);
			if (url.includes("deliver/check"))
				return Response.json({ text: "FAILED test_total", truncated: false });
			const first = url.includes("offset=0");
			return Response.json({
				entries: first
					? [
							conversationEntry({ id: "1", text: "I read the brief." }),
							conversationEntry({
								id: "2",
								text: "",
								verdict: {
									passed: false,
									findings: [
										{
											kind: "behavior-bug",
											severity: "major",
											blocking: true,
											observed: "The total drops the tax.",
											expected: "The total includes the tax.",
											consequence: "A buyer pays too little.",
											locations: ["shop/cart.py:12"],
										},
									],
									notes: [],
								},
							}),
						]
					: [],
				ends: [],
				offset: 50,
			});
		}),
	);
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	live.reset();
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

describe("run story", () => {
	it("keeps a refusal to one line and opens its output", async () => {
		await show(
			story({
				running: true,
				marks: [
					{
						at: STORY_NOW - 60,
						kind: "refused",
						text: "task-a: refused, fix 1 of 2: ruff-check failed",
						detail: "ruff-check: fail\nRUF043 Pattern passed to match",
					},
					{ at: STORY_NOW - 90, kind: "merge", text: "b merged", detail: "" },
				],
			}),
		);
		expect(document.body.textContent).not.toContain("RUF043");
		expect(document.querySelector('p[data-mark="merge"]')).not.toBeNull();
		document.querySelector<HTMLElement>('button[data-mark="refused"]')?.click();
		await settle();
		expect(
			document.querySelector("[data-mark-dialog] pre")?.textContent,
		).toContain("RUF043 Pattern");
	});

	it("shows a live card for each running job", async () => {
		await show(
			story({
				running: true,
				steps: [
					storyStep({ id: "a", title: "Build a", result: "running" }),
					storyStep({ id: "b", title: "Build b", result: "running" }),
					storyStep({ id: "c", title: "Build c" }),
				],
			}),
		);
		expect(
			[...document.querySelectorAll("[data-live-step] h3")].map(
				(item) => item.textContent,
			),
		).toEqual(["Build a", "Build b"]);
		expect(q("[data-live-step]")?.textContent).toContain("Claude Sonnet 5.5");
		expect(q("[data-live-step]")?.textContent).toContain("I read the brief.");
		expect(document.querySelectorAll("[data-step]")).toHaveLength(1);
	});

	it("says what the run does between two jobs", async () => {
		await show(story({ running: true, stage: "ci" }));
		expect(q("[data-live-idle]")?.textContent).toContain("Waiting for CI");
	});

	it("opens a finished review with its findings in a dialog", async () => {
		await show(
			story({
				steps: [
					storyStep({ role: "review", title: "Review", result: "needs_work" }),
				],
			}),
		);
		q("[data-step]")?.click();
		await settle();
		const dialog = q("[data-step-dialog]");
		expect(dialog?.querySelector("[data-verdict]")?.textContent).toContain(
			"The total drops the tax.",
		);
		expect(dialog?.textContent).toContain("Blocks the merge");
		expect(dialog?.textContent).toContain("shop/cart.py:12");
		expect(dialog?.textContent).not.toContain("verdict:");
	});

	it("opens the output of the check that the user picks", async () => {
		await show(
			story({
				running: true,
				steps: [
					storyStep({
						id: "checks",
						role: "checks",
						title: "Phase checks",
						model: "",
						result: "running",
						check_run: "run-7",
						checks: [
							stepCheck({ name: "lint" }),
							stepCheck({ name: "unit", status: "fail" }),
							stepCheck({
								name: "types",
								status: "running",
								started_at: STORY_NOW - 5,
							}),
							stepCheck({ name: "docs", status: "skip", seconds: null }),
						],
					}),
				],
			}),
		);
		expect(q("[data-check-output]")?.dataset.checkOutput).toBe("types");
		expect(q("[data-checks-skipped]")?.textContent).toContain("docs");
		q('[data-check="unit"]')?.click();
		await settle();
		const output = q("[data-step-dialog] [data-check-output]");
		expect(output?.dataset.checkOutput).toBe("unit");
		expect(output?.textContent).toContain("FAILED test_total");
		expect(calls.some((url) => url.includes("run=run-7&name=unit"))).toBe(true);
	});

	it("keeps a scrolled live chat in place while the run story updates", async () => {
		await show(
			story({
				running: true,
				steps: [storyStep({ id: "live", result: "running" })],
			}),
		);
		q("[data-live-step] button")?.click();
		await settle();
		const box = document.querySelector<HTMLElement>(
			"[data-step-dialog] section.box",
		);
		expect(box).not.toBeNull();
		if (!box) return;
		let top = 100;
		Object.defineProperties(box, {
			scrollHeight: { configurable: true, get: () => 1000 },
			clientHeight: { configurable: true, get: () => 200 },
			scrollTop: {
				configurable: true,
				get: () => top,
				set: (value: number) => {
					top = value;
				},
			},
		});
		box.dispatchEvent(new Event("scroll"));
		flushSync();
		expect(q("[data-step-dialog]")?.textContent).toContain("Follow live");
		await vi.advanceTimersByTimeAsync(2_100);
		await settle();
		expect(top).toBe(100);
	});

	it("shows nothing for a phase that never ran", async () => {
		await show(story());
		expect(q("[data-run-story]")).toBeNull();
	});
});

describe("live line", () => {
	function line(run: LiveRun): HTMLElement | null {
		live.now = STORY_NOW;
		mounted = mount(LiveLine as Component<{ run: LiveRun }>, {
			target: document.body,
			props: { run },
		});
		flushSync();
		return q("[data-live-line]");
	}

	it("shows the command that the agent runs", () => {
		const text = line(
			liveRun({
				steps: [
					{
						id: "a",
						title: "Build a",
						model: "gpt-5.5",
						started_at: STORY_NOW - 60,
						checks_done: 0,
						checks_total: 0,
						doing: { verb: "Run", text: "pytest", since: STORY_NOW - 4 },
					},
				],
			}),
		)?.textContent;
		expect(text).toContain("GPT-5.5");
		expect(text).toContain("pytest");
		expect(text).toContain("4s");
	});

	it("shows the stage when no step is active", () => {
		expect(line(liveRun({ stage: "merge" }))?.textContent).toContain("Merging");
	});
});
