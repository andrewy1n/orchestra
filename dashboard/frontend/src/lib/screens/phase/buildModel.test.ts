import { describe, expect, it } from "vitest";
import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import { toFlow } from "../../../taskGraph";
import { deliver, taskAttempt } from "../../../testing/deliverFixture";
import { blueprint, taskRow } from "../../../testing/phaseFixture";
import { headCheck, repairRound } from "../../../testing/stabilizeFixture";
import { buildModel } from "./buildModel";

function snapshot(
	attempts: DeliverResponse["task_attempts"],
	events: Partial<DeliverEvent>[] = [],
): DeliverResponse {
	return {
		...deliver(null),
		task_attempts: attempts,
		event_groups: [
			{
				group: "test",
				step: "test",
				counts: [],
				cost_usd: 0,
				tokens_total: 0,
				events: events.map((event) => ({
					at: "2026-01-01T00:00:00Z",
					excerpt: null,
					fields: {},
					group: "",
					issue: null,
					kind: "",
					scope: "phase-overview",
					stats: {},
					summary: "",
					...event,
				})),
			},
		],
	};
}

describe("Build graph model", () => {
	it.each([0, 1, 2, 5])(
		"shows the graph for %s tasks only when nonempty",
		(count) => {
			const tasks = Array.from({ length: count }, (_, i) => taskRow(String(i)));
			const model = buildModel(blueprint(), tasks);
			expect(model.show).toBe(count > 0);
			expect(
				model.lanes
					.flatMap((lane) => lane.nodes)
					.filter((node) => node.details?.subject),
			).toHaveLength(count);
		},
	);

	it("uses Canon wave membership and keeps nonadjacent dependency edges", () => {
		const model = buildModel(
			blueprint({
				waves: [
					{ wave: 3, work_items: ["c"] },
					{ wave: 1, work_items: ["a"] },
					{ wave: 2, work_items: ["b"] },
				],
			}),
			[taskRow("a"), taskRow("b"), taskRow("c", { depends_on: ["task-a"] })],
		);
		expect(model.lanes.map((lane) => lane.heading)).toEqual([
			"Wave 1",
			"Wave 2",
			"Wave 3",
		]);
		expect(toFlow(model).edges).toEqual([
			expect.objectContaining({
				source: "task-a",
				target: "task-c",
				sourceHandle: "skip-out",
				targetHandle: "skip-in",
			}),
			expect.objectContaining({ source: "task-c", target: "stabilize" }),
		]);
	});

	it("keeps recorded task duration and cost when the latest attempt omits them", () => {
		const model = buildModel(
			blueprint(),
			[
				taskRow("a", {
					status: "done",
					runner: "recorded",
					job_duration_s: 19,
					cost_usd: 1.25,
					estimate_minutes: 40,
				}),
			],
			snapshot([
				taskAttempt({
					role: "build",
					task: "a",
					runner: "mini",
					model: "opencode-go/muse-ember-1.1",
					duration_s: null,
					cost_usd: null,
				}),
			]),
		);
		expect(model.lanes[0]?.nodes[0]?.details).toMatchObject({
			model: "opencode-go/muse-ember-1.1",
			duration: "19s",
			cost: "$1.25",
		});
	});

	it("frames each recorded batch by job identity and leaves ambiguous historical membership alone", () => {
		const tasks = ["a", "b", "c", "d", "e"].map((name) =>
			taskRow(name, {
				status: "done",
				size: "S",
				runner: "historical",
				job_duration_s: 19,
			}),
		);
		const model = buildModel(
			blueprint(),
			tasks,
			snapshot(
				[
					taskAttempt({
						role: "batch",
						task: "a+1",
						job_id: "one",
						members: ["a", "c"],
						runner: "mini",
						cost_usd: 0,
						duration_s: 24,
					}),
					taskAttempt({
						role: "batch",
						task: "b+1",
						job_id: "two",
						members: ["b", "d"],
					}),
					taskAttempt({ role: "batch", task: "e+1", job_id: "three" }),
				],
				[{ kind: "ROUTING", fields: { job_id: "one", tier: "light" } }],
			),
		);
		const nodes = model.lanes[0]?.nodes ?? [];
		expect(nodes.map((node) => node.id)).toEqual([
			"task-a",
			"task-c",
			"task-b",
			"task-d",
			"task-e",
		]);
		expect(nodes[0]?.frame?.id).toBe(nodes[1]?.frame?.id);
		expect(nodes[2]?.frame?.id).toBe(nodes[3]?.frame?.id);
		expect(nodes[0]?.frame?.id).not.toBe(nodes[2]?.frame?.id);
		expect(nodes[4]?.frame).toBeUndefined();
		expect(nodes[4]?.details).toMatchObject({
			model: "historical",
			duration: "19s",
		});
		expect(nodes[0]?.details).toMatchObject({
			model: "mini",
			duration: "24s",
			cost: "$0.00",
			sizeTier: "S light",
		});
		expect(
			toFlow(model).decorations.filter(
				(decoration) => decoration.kind === "batch",
			),
		).toHaveLength(2);
	});

	it.each([0, 1, 4])(
		"has no stabilize lane or repair frames and one summary node for %s rounds",
		(count) => {
			const rounds = Array.from({ length: count }, (_, i) =>
				repairRound(i + 1, {
					outcome: i + 1 === count ? "partial" : "regressed",
					before: [headCheck("tests", "fail"), headCheck("lint", "pass")],
					after: [headCheck("tests", "fail"), headCheck("lint", "pass")],
				}),
			);
			const model = buildModel(
				blueprint({
					repair_rounds: rounds,
					checks: [headCheck("tests", "fail"), headCheck("lint", "pass")],
				}),
				[taskRow("a", { wave: 1 }), taskRow("b", { wave: 2 })],
			);
			expect(model.lanes.map((lane) => lane.wave)).toEqual(["1", "2"]);
			const nodes = model.lanes.flatMap((lane) => lane.nodes);
			expect(nodes.some((node) => node.frame?.kind === "repair")).toBe(false);
			expect(nodes.some((node) => node.id.startsWith("stabilize"))).toBe(false);
			expect(model.summary).toMatchObject({
				id: "stabilize",
				details: {
					marks: rounds.map((round) => ({
						round: round.round,
						outcome: round.outcome,
					})),
					failing: "1 check failing",
					headline: count ? `Round ${count} partial` : "No repair rounds",
				},
			});
			const flow = toFlow(model);
			expect(flow.nodes.filter((node) => node.id === "stabilize")).toHaveLength(
				1,
			);
			expect(flow.edges.map((edge) => edge.id)).toContain("task-b->stabilize");
			expect(flow.decorations.map((item) => item.kind)).not.toContain("repair");
		},
	);

	it("sums repair cost on the summary node and marks a running round", () => {
		const model = buildModel(
			blueprint({
				repair_rounds: [
					repairRound(1, {
						outcome: "repaired",
						result_revision: "bbbbbbbb",
						before: [headCheck("tests", "fail")],
						after: [headCheck("tests", "pass")],
					}),
				],
			}),
			[taskRow("a")],
			{
				...snapshot(
					[
						taskAttempt({ role: "repair", task: "r1-tests", cost_usd: 0.5 }),
						taskAttempt({
							role: "repair",
							task: "r2-tests",
							cost_usd: 0.25,
							running: true,
						}),
					],
					[{ kind: "REPAIR", fields: { round: 2 }, scope: "phase-overview" }],
				),
				run: deliver({ stage: "repair" }).run,
			},
		);
		expect(model.summary).toMatchObject({
			status: "running",
			details: {
				headline: "Round 2 running",
				cost: "$0.75",
				marks: [
					{ round: 1, outcome: "repaired" },
					{ round: 2, outcome: "running" },
				],
			},
		});
	});

	it("adds deviations only for retries, escalations and blockers", () => {
		const model = buildModel(
			blueprint(),
			[
				taskRow("ordinary", { status: "done" }),
				taskRow("rerun"),
				taskRow("escalated", { tier_moves: ["standard → heavy"] }),
				taskRow("blocked"),
			],
			snapshot(
				[
					taskAttempt({ task: "rerun", role: "fix" }),
					taskAttempt({ task: "blocked", role: "", status: "blocked" }),
				],
				[{ kind: "JOB", issue: "interrupted", scope: "ordinary" }],
			),
		);
		expect(
			model.lanes[0]?.nodes.map((node) => node.details?.deviation),
		).toEqual([undefined, "Retried", "standard → heavy", "Blocked"]);
	});
});
