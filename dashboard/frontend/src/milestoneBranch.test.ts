import { describe, expect, it } from "vitest";
import { type BranchStop, branchStops } from "./milestoneBranch";
import type { PhaseRow } from "./types";

function phases(...states: string[]): PhaseRow[] {
	return states.map(
		(state, index) =>
			({
				subject: `p${index + 1}`,
				title: `Phase ${index + 1}`,
				ordinal: index + 1,
				state,
			}) as PhaseRow,
	);
}

const keys = (stops: BranchStop[]) =>
	stops.map((stop) =>
		stop.kind === "fold" ? `${stop.key} ${stop.phases.length}` : stop.key,
	);

describe("branchStops", () => {
	it("puts done phases before the current phase and planned phases after it", () => {
		const rows = phases("planned", "done", "in_progress", "done");
		expect(keys(branchStops(rows, 10))).toEqual(["p2", "p4", "p3", "p1"]);
	});

	it("folds the oldest done phases first", () => {
		const rows = phases(
			"done",
			"done",
			"done",
			"done",
			"in_progress",
			"planned",
		);
		expect(keys(branchStops(rows, 4))).toEqual(["earlier 3", "p4", "p5", "p6"]);
	});

	it("folds the last planned phases when the open phases do not fit", () => {
		const rows = phases(
			"done",
			"done",
			"in_progress",
			...Array(6).fill("planned"),
		);
		expect(keys(branchStops(rows, 5))).toEqual([
			"earlier 2",
			"p3",
			"p4",
			"p5",
			"later 4",
		]);
	});

	it("folds every done phase on request while there is open work", () => {
		const rows = phases("done", "done", "in_progress", "planned");
		expect(keys(branchStops(rows, 10, true))).toEqual([
			"earlier 2",
			"p3",
			"p4",
		]);
		const finished = phases("done", "done");
		expect(keys(branchStops(finished, 10, true))).toEqual(["p1", "p2"]);
	});

	it.each([3, 4, 5, 6, 7, 8])(
		"never loses a phase at a limit of %i",
		(limit) => {
			for (let done = 0; done <= 9; done += 1) {
				const rows = phases(
					...Array.from({ length: 9 }, (_, i) =>
						i < done ? "done" : "planned",
					),
				);
				const stops = branchStops(rows, limit);
				const total = stops.reduce(
					(sum, stop) => sum + (stop.kind === "fold" ? stop.phases.length : 1),
					0,
				);
				expect(total).toBe(9);
				expect(stops.length).toBeLessThanOrEqual(limit);
			}
		},
	);

	it("notes an open pull request on a phase in progress", () => {
		const [row] = phases("in_progress") as [PhaseRow];
		const open = {
			...row,
			pull_request: { number: 262, url: "", state: "open", merged_at: null },
		} as PhaseRow;
		expect(branchStops([open], 5)).toMatchObject([{ note: "PR #262 open" }]);
		expect(branchStops([row], 5)).toMatchObject([{ note: "In progress" }]);
	});
});
