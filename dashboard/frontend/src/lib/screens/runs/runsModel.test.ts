// @vitest-environment node
import { describe, expect, it } from "vitest";
import type { RunPhase, RunRow } from "../../../api-types";
import {
	localTime,
	RUNS_NOW,
	runJob,
	runnerStatus,
	runPhase,
	runRow,
	runsResponse,
} from "../../../testing/runsFixture";
import {
	countTones,
	filterRuns,
	formatLength,
	modelRows,
	quietText,
	runDays,
	runEntries,
	runFacts,
	runFigure,
	runWork,
	stopCauses,
} from "./runsModel";

function entries(runs: RunRow[], phases: RunPhase[] = [runPhase()]) {
	return runEntries(runsResponse(runs, phases), RUNS_NOW);
}

const merged = runPhase({ state: "merged", merged_at: localTime(7, 12) });

describe("runs model", () => {
	it.each([
		[20, "under 1 min"],
		[60 * 44, "44 min"],
		[3600, "1 h"],
		[3600 * 2 + 60 * 50, "2 h 50 min"],
	])("shows %d seconds as %s", (seconds, text) => {
		expect(formatLength(seconds)).toBe(text);
	});

	it("counts a run with no result as stopped and a cancelled run apart", () => {
		const found = entries([
			runRow({ run_id: "a", outcome: "merged", cause: "" }),
			runRow({ run_id: "b", outcome: "ready", cause: "" }),
			runRow({ run_id: "c", outcome: "no-result", cause: "" }),
			runRow({ run_id: "d", outcome: "stopped" }),
			runRow({ run_id: "e", outcome: "cancelled", cause: "" }),
			runRow({ run_id: "f", outcome: "running", cause: "", ended_at: null }),
		]);
		expect(countTones(found)).toEqual({
			running: 1,
			finished: 2,
			stopped: 2,
			cancelled: 1,
		});
		expect(filterRuns(found, "stopped").map(({ result }) => result)).toEqual([
			"No result recorded",
			"Repair stopped",
		]);
		expect(filterRuns(found, "all")).toHaveLength(6);
	});

	it("draws finished runs up and stopped runs down in start order", () => {
		const figure = runFigure(
			entries([
				runRow({
					run_id: "b",
					outcome: "ready",
					cause: "",
					started_at: localTime(7, 9),
					ended_at: localTime(7, 11),
				}),
				runRow({ run_id: "a" }),
			]),
		);
		const [first, second] = figure.days.flatMap(({ bars }) => bars);
		expect(figure.days.map(({ label }) => label)).toEqual(["Jan 6", "Jan 7"]);
		expect(figure.days.map(({ finished }) => finished)).toEqual([0, 1]);
		expect(first?.up).toBe(false);
		expect(first?.top).toBeGreaterThan(figure.baseline);
		expect(second?.up).toBe(true);
		expect((second?.top ?? 0) + (second?.length ?? 0)).toBe(figure.baseline);
		expect(second?.length).toBe((first?.length ?? 0) * 2);
		expect(second?.text).toBe("09:00, Save the filters: Ready to merge, 2 h");
	});

	it("keeps the figure small when one run is very long", () => {
		const figure = runFigure(
			entries([
				runRow({ started_at: localTime(5, 0), ended_at: localTime(6, 16) }),
			]),
		);
		expect(figure.height).toBeLessThan(230);
		expect(figure.ticks.map(({ label }) => label)).toEqual(["24 h"]);
		for (const { top } of figure.ticks) {
			expect(top).toBeGreaterThanOrEqual(0);
			expect(top).toBeLessThanOrEqual(figure.height);
		}
	});

	it("groups the log by local day", () => {
		const days = runDays(
			entries([
				runRow({ run_id: "c", started_at: localTime(7, 0, 5) }),
				runRow({ run_id: "b", started_at: localTime(6, 23, 55) }),
				runRow({ run_id: "a", started_at: localTime(6, 1) }),
			]),
		);
		expect(days.map(({ label, entries: day }) => [label, day.length])).toEqual([
			["Jan 7", 1],
			["Jan 6", 2],
		]);
	});

	it("adds the waits after stopped runs and after a ready run", () => {
		const found = entries(
			[
				runRow({
					run_id: "b",
					outcome: "ready",
					cause: "",
					started_at: localTime(7, 9),
					ended_at: localTime(7, 10),
				}),
				runRow({ run_id: "a", next_run_at: localTime(6, 13) }),
			],
			[merged],
		);
		const facts = new Map(
			runFacts(found, [merged]).map(({ name, value }) => [name, value]),
		);
		expect(facts.get("Time stopped")).toBe("3 h");
		expect(facts.get("Time ready to merge")).toBe("2 h");
		expect(facts.get("Phases merged")).toBe("1");
		expect(facts.get("Time running")).toBe("2 h");
	});

	it.each<[string, Partial<RunRow>, Partial<RunPhase>, string]>([
		[
			"a closed wait",
			{ next_run_at: localTime(6, 12) },
			{ state: "running" },
			"2 h until the next start",
		],
		[
			"a quick restart",
			{ next_run_at: localTime(6, 10) },
			{ state: "running" },
			"Restarted at once",
		],
		[
			"an open stop",
			{ ended_at: localTime(7, 19) },
			{ state: "stopped" },
			"1 h so far",
		],
		["a phase that ended", {}, { state: "idle" }, "No later run"],
	])("tells the wait after %s", (_case, run, phase, wait) => {
		const found = entries([runRow(run)], [runPhase(phase)]);
		expect(stopCauses(found)).toMatchObject([
			{ label: "Repair stopped", count: 1, wait },
		]);
	});

	it("orders the causes by the time they cost", () => {
		const found = entries([
			runRow({
				run_id: "b",
				cause: "Store locked",
				next_run_at: localTime(6, 11),
			}),
			runRow({ run_id: "a", next_run_at: localTime(6, 14) }),
		]);
		expect(
			stopCauses(found).map(({ label, percent }) => [label, percent]),
		).toEqual([
			["Repair stopped", 100],
			["Store locked", 25],
		]);
	});

	it("counts the jobs and the faults of each model", () => {
		const found = entries([
			runRow({
				jobs: [
					runJob({
						model: "grok-4.7",
						duration_s: 60,
						error_kind: "crash",
					}),
					runJob(),
					runJob({ runner: "sol-high", error_kind: "rate_limit" }),
					runJob({ error_kind: "rate_limit" }),
				],
			}),
		]);
		expect(modelRows(found, [])).toEqual([
			{ model: "gpt-5.5", jobs: 3, detail: "1 h, 2 rate limits", limit: "" },
			{ model: "grok-4.7", jobs: 1, detail: "1 min, 1 crash", limit: "" },
		]);
	});

	it("shows what limits a model, also when the model has no job", () => {
		const until = Date.parse(localTime(7, 21, 30)) / 1000;
		const rows = modelRows(entries([runRow({ jobs: [runJob()] })]), [
			runnerStatus({ model: "gpt-5.5", quota_used: 3, quota_max: 10 }),
			runnerStatus({ model: "grok-4.7", cooldown_end: until }),
			runnerStatus({ model: "auto" }),
		]);
		expect(rows.map(({ model, limit }) => [model, limit])).toEqual([
			["gpt-5.5", "3 of 10 quota jobs used"],
			["grok-4.7", "Paused until 21:30"],
		]);
	});

	it.each<[Partial<RunRow>, string]>([
		[{}, "No agent work"],
		[{ jobs: [runJob({ role: "outcome", tokens_total: 9 })] }, "Outcome only"],
		[{ jobs: [runJob({ tokens_total: null })] }, "1 build job"],
		[
			{
				tasks_merged: 2,
				jobs: [runJob(), runJob({ role: "fix" }), runJob({ role: "fix" })],
			},
			"2 tasks merged, 2 fixes, 3.0M tokens",
		],
	])("sums up the work of a run", (run, text) => {
		const [entry] = entries([runRow(run)]);
		expect(entry && runWork(entry)).toBe(text);
	});

	it("names the day of the last run when it was not today", () => {
		const [today] = entries([
			runRow({ outcome: "ready", cause: "", ended_at: localTime(7, 19, 52) }),
		]);
		const [before] = entries([runRow()]);
		expect(quietText(today, RUNS_NOW)).toBe(
			"Nothing is running. The last run finished at 19:52.",
		);
		expect(quietText(before, RUNS_NOW)).toBe(
			"Nothing is running. The last run stopped on Jan 6 at 10:00.",
		);
	});
});
