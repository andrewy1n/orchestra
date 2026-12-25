import { describe, expect, it } from "vitest";
import type { AreaView } from "./api-types";
import { areaCards, effortWork } from "./areaCards";
import type { EffortView, PhaseRow } from "./types";

function phase(subject: string, state: string, milestone = ""): PhaseRow {
	return { subject, title: subject, ordinal: 1, state, milestone } as PhaseRow;
}

function effort(name: string, phases: PhaseRow[], milestones: string[] = []) {
	return {
		effort: name,
		phases,
		needs_you: [],
		milestones: milestones.map((subject) => ({
			subject,
			title: subject,
			state: subject.startsWith("done") ? "done" : "planned",
		})),
	} as unknown as EffortView;
}

const area = (subject: string): AreaView => ({
	subject,
	title: subject,
	scope: "The `store`. More text.",
	icon: "database",
	open_count: 0,
	ideas: [],
});

describe("areaCards", () => {
	it("separates work in progress from planned work", () => {
		const busy = effort(
			"loop",
			[phase("a", "done", "m1"), phase("b", "in_progress", "m1")],
			["m1", "m2"],
		);
		const later = effort("ci", [phase("c", "planned"), phase("d", "done")]);
		const [first, second, third] = areaCards(
			[
				{ area: area("workflow"), efforts: [busy] },
				{ area: area("engineering"), efforts: [later] },
			],
			[effort("lost", [])],
		);
		expect(first?.active.map((item) => item.group.key)).toEqual(["m1"]);
		expect(first?.scope).toBe("The store.");
		expect(first?.icon).toBe("database");
		expect(second?.active).toEqual([]);
		expect(second?.planned.map((item) => item.phase.subject)).toEqual(["c"]);
		expect(third).toMatchObject({ key: "unassigned", planned: [], active: [] });
	});
});

describe("effortWork", () => {
	it("puts the milestone in progress first and keeps the phases with no milestone", () => {
		const work = effortWork(
			effort(
				"loop",
				[
					phase("a", "planned", "m1"),
					phase("b", "in_progress", "m2"),
					phase("c", "done", "done-1"),
					phase("d", "planned"),
					phase("e", "done"),
				],
				["m1", "m2", "done-1"],
			),
		);
		expect(work.open.map((item) => item.group.key)).toEqual(["m2", "m1"]);
		expect(work.finished.map((item) => item.group.key)).toEqual(["done-1"]);
		expect(work.loose.map((item) => item.subject)).toEqual(["d", "e"]);
	});
});
