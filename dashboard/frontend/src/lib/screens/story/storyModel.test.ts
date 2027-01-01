import { describe, expect, it } from "vitest";
import {
	conversationEntry,
	STORY_NOW,
	stepCheck,
	story,
	storyStep,
} from "../../../testing/storyFixture";
import {
	addPart,
	blocks,
	checksSummary,
	costText,
	idleText,
	lookText,
	pastItems,
	secondsLeft,
	stepResult,
	stepSeconds,
} from "./storyModel";

describe("conversation", () => {
	it("closes a command that an earlier part started", () => {
		const running = conversationEntry({
			id: "c1",
			kind: "tool",
			verb: "Run",
			text: "pytest",
			running: true,
		});
		const entries = addPart([running], {
			entries: [conversationEntry({ id: "m2", text: "Done." })],
			ends: [
				{
					id: "c1",
					ended_at: 12,
					output: "1 failed",
					failed: true,
					exit_code: 1,
					added: 0,
					removed: 0,
				},
			],
			offset: 9,
		});
		expect(entries.map(({ id }) => id)).toEqual(["c1", "m2"]);
		expect(entries[0]).toMatchObject({
			running: false,
			failed: true,
			exit_code: 1,
			output: "1 failed",
		});
	});

	it("joins reads and searches that follow each other", () => {
		const look = (id: string, verb: "Read" | "Search", text: string) =>
			conversationEntry({ id, kind: "tool", verb, text });
		const found = blocks([
			look("1", "Read", "a.py"),
			look("2", "Read", "a.py"),
			look("3", "Search", "needle"),
			conversationEntry({ id: "4", text: "Found it." }),
			look("5", "Read", "b.py"),
		]);
		expect(found.map(({ kind }) => kind)).toEqual(["look", "message", "look"]);
		const first = found[0];
		expect(first?.kind === "look" && lookText(first.items)).toBe(
			"Read 1 file, ran 1 search",
		);
	});

	it("shows a failed read on its own", () => {
		const failed = conversationEntry({
			kind: "tool",
			verb: "Read",
			failed: true,
		});
		expect(blocks([failed])[0]?.kind).toBe("tool");
	});
});

describe("steps", () => {
	it("counts the time of a running step from its start", () => {
		const step = storyStep({ result: "running", seconds: null });
		expect(stepSeconds(step, STORY_NOW)).toBe(300);
		expect(stepSeconds(storyStep(), STORY_NOW)).toBe(120);
	});

	it("names the number of failed checks", () => {
		const step = storyStep({
			role: "checks",
			result: "failed",
			checks: [stepCheck({ status: "fail" }), stepCheck({ name: "lint" })],
		});
		expect(stepResult(step)).toEqual({ text: "1 failed", tone: "bad" });
		expect(checksSummary(step.checks)).toBe("types failed. 1 passed.");
	});

	it("estimates the time left only when each open check has an earlier time", () => {
		const running = stepCheck({
			status: "running",
			started_at: STORY_NOW - 20,
			usual_s: 60,
		});
		const waiting = stepCheck({ name: "e2e", status: "waiting", usual_s: 30 });
		expect(secondsLeft([running, waiting], STORY_NOW)).toBe(70);
		expect(
			secondsLeft([running, { ...waiting, usual_s: null }], STORY_NOW),
		).toBeNull();
	});
});

describe("story", () => {
	it("lists the finished steps and the marks, newest first", () => {
		const items = pastItems(
			story({
				steps: [
					storyStep({ id: "old", started_at: 1 }),
					storyStep({ id: "now", started_at: 9, result: "running" }),
					storyStep({ id: "new", started_at: 5 }),
				],
				marks: [{ at: 3, kind: "merge", text: "task-a merged", detail: "" }],
			}),
		);
		expect(items.map(({ key }) => key)).toEqual(["new", "mark-0", "old"]);
	});

	it("says when a cost covers only a part of the jobs", () => {
		const steps = [storyStep({ cost_usd: 1.5 }), storyStep({ id: "2" })];
		expect(costText(story({ cost_usd: 1.5, steps }))).toBe("$1.50 recorded");
		expect(costText(story({ cost_usd: 1.5, steps: steps.slice(0, 1) }))).toBe(
			"$1.50",
		);
		expect(costText(story())).toBe("");
	});

	it("names the stage when no job runs", () => {
		expect(idleText({ stage: "ci", waiting_reason: null })).toBe(
			"Waiting for CI",
		);
		expect(idleText({ stage: "ci", waiting_reason: "quota" })).toBe("quota");
		expect(
			idleText({
				stage: "ci",
				waiting_reason: "web (15368): required CI check is pending",
			}),
		).toBe("Waiting for 1 CI check: web");
	});
});
