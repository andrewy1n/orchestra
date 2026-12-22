/**
 * Milestone grouping helpers for the web dashboard Phases block.
 *
 * R3: Phases with no milestone appear in an Ungrouped group after all milestone groups.
 */

import { describe, expect, it } from "vitest";
import type { MilestoneRow } from "./api-types";
import {
	exitCriteriaView,
	goalView,
	groupPhasesByMilestone,
	milestonePhaseEntries,
} from "./milestones";
import type { DeepPartial, EffortView, PhaseRow } from "./types";

function phase(
	partial: Partial<PhaseRow> & Pick<PhaseRow, "subject">,
): PhaseRow {
	return {
		title: partial.subject,
		ordinal: 0,
		state: "planned",
		done: 0,
		total: 0,
		...partial,
	} as PhaseRow;
}

function milestone(
	partial: Partial<MilestoneRow> & Pick<MilestoneRow, "subject">,
): MilestoneRow {
	return {
		title: partial.subject,
		ordinal: 0,
		state: "planned",
		done: 0,
		total: 0,
		...partial,
	} as MilestoneRow;
}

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
		...partial,
	} as EffortView;
}

describe("groupPhasesByMilestone", () => {
	it("R3: places Ungrouped after milestone groups in snapshot order", () => {
		const view = effort({
			effort: "demo",
			milestones: [
				milestone({ subject: "cutover", title: "Cutover", ordinal: 1 }),
				milestone({ subject: "harden", title: "Harden", ordinal: 2 }),
			],
			phases: [
				phase({
					subject: "orphan",
					ordinal: 1,
					title: "Orphan phase",
				}),
				phase({
					subject: "p-cut",
					ordinal: 2,
					milestone: "cutover",
					milestone_title: "Cutover",
				}),
				phase({
					subject: "p-hard",
					ordinal: 3,
					milestone: "harden",
					milestone_title: "Harden",
				}),
			],
		});

		const groups = groupPhasesByMilestone(view);
		expect(groups.map((g) => g.key)).toEqual(["cutover", "harden", ""]);
		expect(groups.map((g) => g.title)).toEqual([
			"Cutover",
			"Harden",
			"Ungrouped",
		]);
		expect(groups[0]!.phases.map((p) => p.subject)).toEqual(["p-cut"]);
		expect(groups[1]!.phases.map((p) => p.subject)).toEqual(["p-hard"]);
		expect(groups[2]!.phases.map((p) => p.subject)).toEqual(["orphan"]);
		expect(groups[2]!.milestone).toBeNull();
	});

	it("R3: omits Ungrouped when every phase has a milestone", () => {
		const view = effort({
			effort: "demo",
			milestones: [milestone({ subject: "cutover", title: "Cutover" })],
			phases: [
				phase({
					subject: "p1",
					milestone: "cutover",
					milestone_title: "Cutover",
				}),
			],
		});
		const groups = groupPhasesByMilestone(view);
		expect(groups.map((g) => g.key)).toEqual(["cutover"]);
	});
});

describe("goalView", () => {
	it("keeps a goal without subsections whole", () => {
		expect(goalView("Ship it.\n\nThen rest.")).toEqual({
			intro: "Ship it.\n\nThen rest.",
			sections: [],
		});
	});

	it("splits bold list items into titles and bodies", () => {
		const view = goalView(
			"Ship it.\n\n### Settled decisions\n- **Store cutover:** Add `x`.\n  More text.\n- **Plan decides.** Then build.",
		);
		expect(view.intro).toBe("Ship it.");
		expect(view.sections[0]?.title).toBe("Settled decisions");
		expect(view.sections[0]?.items).toEqual([
			{ title: "Store cutover", body: "Add `x`.\nMore text." },
			{ title: "Plan decides", body: "Then build." },
		]);
	});

	it.each([
		["prose", "Not this."],
		["a list with an untitled item", "- **A.** One.\n- Two."],
		["a list followed by prose", "- **A.** One.\n\nTail."],
	])("keeps %s whole", (_name, body) => {
		const [section] = goalView(`Intro\n\n### Out of scope\n${body}`).sections;
		expect(section).toEqual({ title: "Out of scope", body, items: null });
	});

	it("does not split on a heading inside a code fence", () => {
		const goal = "Intro\n\n```\n### not a heading\n```";
		expect(goalView(goal)).toEqual({ intro: goal, sections: [] });
	});
});

describe("exitCriteriaView", () => {
	it("counts met criteria and marks each one", () => {
		const view = exitCriteriaView(
			milestone({
				subject: "m",
				exit_criteria: [
					{ text: "a", met: true },
					{ text: "b", met: false },
				],
			}),
		);
		expect(view?.label).toBe("1 of 2 recorded as met");
		expect(view?.items.map((item) => item.mark)).toEqual([
			"met",
			"not recorded",
		]);
	});

	it("returns null without criteria", () => {
		expect(exitCriteriaView(milestone({ subject: "m" }))).toBeNull();
		expect(exitCriteriaView(null)).toBeNull();
	});
});

describe("milestonePhaseEntries", () => {
	const outcome = {
		landed: "Added **x**.",
		deviations: "",
		deferred: "",
		met_exit_criteria: "",
	};
	const group = {
		key: "m",
		title: "M",
		milestone: milestone({
			subject: "m",
			phases: [
				{ subject: "a", title: "A", ordinal: 1, state: "done", outcome: null },
				{ subject: "b", title: "B", ordinal: 2, state: "done", outcome },
				{
					subject: "c",
					title: "C",
					ordinal: 3,
					state: "planned",
					outcome: null,
				},
			],
		}),
		phases: [
			phase({ subject: "a", ordinal: 1, state: "done" }),
			phase({ subject: "b", ordinal: 2, state: "done" }),
			phase({ subject: "c", ordinal: 3, state: "planned" }),
		],
	};

	it("orders phases newest first", () => {
		expect(
			milestonePhaseEntries(group).map((entry) => entry.phase.subject),
		).toEqual(["c", "b", "a"]);
	});

	it("keeps Landed text and flags only done phases without an Outcome", () => {
		const [c, b, a] = milestonePhaseEntries(group);
		expect(b).toMatchObject({ landed: "Added **x**.", noOutcome: false });
		expect(a).toMatchObject({ landed: "", noOutcome: true });
		expect(c).toMatchObject({ landed: "", noOutcome: false });
	});
});
