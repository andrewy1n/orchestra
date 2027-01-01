import { describe, expect, it } from "vitest";
import { deliver, taskAttempt } from "../../../testing/deliverFixture";
import { blueprint } from "../../../testing/phaseFixture";
import { headCheck, repairRound } from "../../../testing/stabilizeFixture";
import {
	buildStabilize,
	cellState,
	isStacked,
	NOT_RECORDED,
} from "./stabilizeModel";

const pass = (name: string) => headCheck(name, "pass");
const fail = (name: string) => headCheck(name, "fail");

describe("cellState", () => {
	it.each([
		["failing", [fail("t")], [fail("t")], false],
		["fixed", [fail("t")], [pass("t")], false],
		["broke", [pass("t")], [fail("t")], false],
		["passing", [pass("t")], [pass("t")], false],
		["repairing", [fail("t")], [], true],
		["passing", [pass("t")], [], true],
		["unrecorded", [], [pass("t")], false],
		["unrecorded", [fail("t")], [], false],
	] as const)("is %s", (state, before, after, pending) => {
		expect(
			cellState({ before: [...before], after: [...after] }, "t", pending),
		).toBe(state);
	});
});

describe("stabilize model", () => {
	const rounds = [
		repairRound(1, {
			outcome: "partial",
			before: [fail("tests"), fail("types"), pass("lint")],
			after: [fail("tests"), pass("types"), fail("lint")],
			lanes: ["tests"],
		}),
		repairRound(2, {
			outcome: "running",
			result_revision: "",
			before: [fail("tests"), pass("types"), fail("lint")],
			after: [],
		}),
	];

	it("derives every cell from before and after results, including a running round", () => {
		const model = buildStabilize(blueprint({ repair_rounds: rounds }), null);
		expect(model.rows).toEqual([
			{
				check: "tests",
				cells: [
					{ round: 1, state: "failing" },
					{ round: 2, state: "repairing" },
				],
			},
			{
				check: "types",
				cells: [
					{ round: 1, state: "fixed" },
					{ round: 2, state: "passing" },
				],
			},
			{
				check: "lint",
				cells: [
					{ round: 1, state: "broke" },
					{ round: 2, state: "repairing" },
				],
			},
		]);
	});

	it("leaves a check without a result at a round neutral", () => {
		const model = buildStabilize(
			blueprint({
				repair_rounds: [
					repairRound(1, { before: [fail("tests")], after: [pass("tests")] }),
					repairRound(2, { before: [], after: [] }),
				],
			}),
			null,
		);
		expect(model.rows[0]?.cells.map((cell) => cell.state)).toEqual([
			"fixed",
			"unrecorded",
		]);
	});

	it("shows rounds with empty revisions without error", () => {
		const model = buildStabilize(
			blueprint({
				repair_rounds: [
					repairRound(1, { base_revision: "", result_revision: "" }),
				],
			}),
			null,
		);
		expect(model.rows).toEqual([]);
		expect(model.rounds[0]).toMatchObject({
			outcome: "partial",
			running: false,
			base: "",
			result: "",
			startFailing: null,
			endFailing: null,
		});
	});

	it("reports counts, groups, revisions, note, cost and lanes for a round", () => {
		const model = buildStabilize(
			blueprint({
				repair_rounds: [
					{ ...rounds[0], outcome: "stalled" } as ReturnType<
						typeof repairRound
					>,
				],
			}),
			{
				...deliver(null),
				task_attempts: [
					taskAttempt({
						role: "repair",
						task: "r1-tests",
						model: "claude-sonnet-5-5",
						duration_s: 125,
						cost_usd: 0.4,
					}),
				],
				event_groups: [
					{
						group: "repair-1",
						step: "repair-1",
						counts: [],
						cost_usd: 0,
						tokens_total: 0,
						events: [
							{
								at: "2026-01-01T00:00:00Z",
								excerpt: "No diff",
								fields: { round: 1, outcome: "stalled" },
								group: "repair-1",
								issue: null,
								kind: "REPAIR",
								scope: "phase-overview",
								stats: {},
								summary: "",
							},
						],
					},
				],
			},
		);
		expect(model.rounds[0]).toMatchObject({
			startFailing: 2,
			endFailing: 2,
			duration: "1m 00s",
			cost: "$0.40",
			base: "base100",
			result: "result1",
			note: "No diff",
			groups: [
				{ state: "fixed", checks: ["types"] },
				{ state: "failing", checks: ["tests"] },
				{ state: "broke", checks: ["lint"] },
			],
			lanes: [
				{
					name: "tests",
					model: "Claude Sonnet 5.5",
					status: "done",
					duration: "2m 05s",
					cost: "$0.40",
				},
			],
		});
		expect(model.nodes.get("stabilize:lane:1:tests")?.status).toBe("done");
		expect(
			model.nodes.get("stabilize:check:1:lint")?.details?.facts,
		).toContainEqual({
			label: "Result",
			value: "fail",
		});
	});

	it("records check fields, history, and a verify excerpt on each cell", () => {
		const revision = "abc1234def5678";
		const model = buildStabilize(
			blueprint({
				repair_rounds: [
					repairRound(1, {
						result_revision: revision,
						before: [fail("tests")],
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
			}),
			{
				...deliver(null),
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
								excerpt: "FAIL tests expected 3",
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
			},
		);
		expect(model.nodes.get("stabilize:check:1:tests")?.details).toMatchObject({
			facts: [
				{ label: "Check", value: "tests" },
				{ label: "Round", value: "1" },
				{ label: "State", value: "Failing" },
				{ label: "Result", value: "fail" },
				{ label: "Method", value: "pytest" },
				{ label: "Revision", value: revision },
				{ label: "Recorded time", value: "2026-01-02T03:04:05Z" },
			],
			excerpt: "FAIL tests expected 3",
			history: [
				{ label: "Before round 1", value: "fail" },
				{ label: "After round 1", value: "fail" },
				{ label: "After round 2", value: NOT_RECORDED },
			],
		});
		expect(model.nodes.get("stabilize:check:2:tests")?.details).toMatchObject({
			excerpt: "",
			facts: expect.arrayContaining([
				{ label: "State", value: NOT_RECORDED },
				{ label: "Result", value: NOT_RECORDED },
				{ label: "Method", value: NOT_RECORDED },
				{ label: "Revision", value: NOT_RECORDED },
				{ label: "Recorded time", value: NOT_RECORDED },
			]),
		});
	});

	it("lists plain check results before any repair round", () => {
		const model = buildStabilize(
			blueprint({ checks: [pass("lint"), fail("tests")] }),
			null,
		);
		expect(model.rounds).toEqual([]);
		expect(model.initial).toEqual([
			{ name: "lint", result: "pass" },
			{ name: "tests", result: "fail" },
		]);
		expect(model.failing).toBe(1);
	});

	it("marks missing costs as not recorded", () => {
		const model = buildStabilize(
			blueprint({ repair_rounds: [repairRound(1)] }),
			null,
		);
		expect(model.rounds[0]?.cost).toBe(NOT_RECORDED);
	});
});

describe("isStacked", () => {
	it("stacks when the matrix and a detail pane do not fit", () => {
		expect(isStacked(390, 3)).toBe(true);
		expect(isStacked(1400, 3)).toBe(false);
		expect(isStacked(1000, 20)).toBe(true);
		expect(isStacked(0, 3)).toBe(false);
	});
});
