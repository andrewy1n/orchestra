import { describe, expect, it } from "vitest";
import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import { deliver, taskAttempt } from "../../../testing/deliverFixture";
import { timelineRows } from "./timelineModel";

const at = (hour: number) => new Date(Date.UTC(2026, 0, 1, hour)).toISOString();

function event(
	kind: string,
	hour: number,
	fields: DeliverEvent["fields"],
	stats: DeliverEvent["stats"] = {},
): DeliverEvent {
	return {
		at: at(hour),
		excerpt: null,
		fields,
		group: "",
		issue: null,
		kind,
		scope: "phase-overview",
		stats,
		summary: "",
	};
}

function run(status: string, events: DeliverEvent[]): DeliverResponse {
	return {
		...deliver({ status }),
		event_groups: [
			{
				group: "all",
				step: "step",
				counts: [],
				cost_usd: 0,
				tokens_total: 0,
				events,
			},
		],
		task_attempts: [
			taskAttempt({ task: "a", at: at(1) }),
			taskAttempt({ task: "a", role: "fix", at: at(2) }),
			taskAttempt({ task: "phase", role: "review", at: at(3) }),
		],
	};
}

const WAVE_ONE = event("WAVE", 0, { tasks: ["a"] }, { wave: 1 });
const WAVE_TWO = event("WAVE", 2, { tasks: ["b", "c"] }, { wave: 2 });

describe("timelineRows", () => {
	it("gives each wave its share of the run and counts build tries only", () => {
		const rows = timelineRows(
			run("done", [
				WAVE_ONE,
				event("MERGE", 2, { merged: ["a"] }),
				WAVE_TWO,
				event("MERGE", 3, { merged: ["b"] }),
				event("MERGE", 4, { merged: ["c"] }),
				event("VERIFY", 6, { blocked: false }),
				event("VERIFY", 7, { passed: false }),
				event("REPAIR", 7, { round: 1 }),
				event("REPAIR", 8, { round: 1, outcome: "repaired" }),
			]),
			0,
		);
		expect(rows).toEqual([
			{
				key: "wave-1",
				label: "Wave 1",
				start: 0,
				end: 0.25,
				duration: "2h 00m",
				note: "1 task, 2 tries",
				live: false,
			},
			{
				key: "wave-2",
				label: "Wave 2",
				start: 0.25,
				end: 0.5,
				duration: "2h 00m",
				note: "2 tasks",
				live: false,
			},
			{
				key: "checks",
				label: "Checks and reviews",
				start: 0.75,
				end: 1,
				duration: "2h 00m",
				note: "1 review, 1 repair",
				live: false,
			},
		]);
	});

	it("extends the open wave to now while the run is live", () => {
		const events = [WAVE_ONE, event("MERGE", 2, { merged: ["a"] }), WAVE_TWO];
		const rows = timelineRows(run("running", events), Date.parse(at(5)));
		expect(rows.map((row) => [row.live, row.duration])).toEqual([
			[false, "2h 00m"],
			[true, "3h 00m"],
		]);
	});

	it("ends an unmerged wave at its last attempt when the run stopped", () => {
		const rows = timelineRows(run("stopped", [WAVE_ONE]), Date.parse(at(9)));
		expect(rows[0]).toMatchObject({ live: false, duration: "2h 00m" });
	});

	it("keeps every live row at or after its start when the clock is behind", () => {
		const events = [WAVE_ONE, event("MERGE", 2, { merged: ["a"] }), WAVE_TWO];
		const waves = timelineRows(run("running", events), Date.parse(at(1)));
		expect(waves[1]).toMatchObject({ start: 1, end: 1, live: true });
		const checks = timelineRows(
			run("running", [
				WAVE_ONE,
				event("MERGE", 2, { merged: ["a"] }),
				event("VERIFY", 3, { passed: true }),
				event("REPAIR", 4, { round: 1 }),
			]),
			Date.parse(at(1)),
		);
		expect(checks[1]).toMatchObject({ start: 0.75, end: 1, live: true });
	});

	it("names only the repairs when no check ran", () => {
		const rows = timelineRows(
			run("done", [
				WAVE_ONE,
				event("MERGE", 2, { merged: ["a"] }),
				event("REPAIR", 3, { round: 1 }),
			]),
			0,
		);
		expect(rows.at(-1)?.note).toBe("1 repair");
	});

	it("shows nothing before a wave starts", () => {
		expect(timelineRows(null, 0)).toEqual([]);
		expect(timelineRows(run("running", []), 0)).toEqual([]);
	});
});
