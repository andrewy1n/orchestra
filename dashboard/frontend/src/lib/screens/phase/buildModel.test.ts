import { describe, expect, it } from "vitest";
import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import { toFlow } from "../../../taskGraph";
import { deliver, taskAttempt } from "../../../testing/deliverFixture";
import { blueprint, taskRow } from "../../../testing/phaseFixture";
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
			"Stabilize",
		]);
		expect(toFlow(model, true).edges).toEqual([
			expect.objectContaining({
				source: "task-a",
				target: "task-c",
				sourceHandle: "skip-out",
				targetHandle: "skip-in",
			}),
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
					duration_s: null,
					cost_usd: null,
				}),
			]),
		);
		expect(model.lanes[0]?.nodes[0]?.details).toMatchObject({
			runner: "mini",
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
			runner: "historical",
			duration: "19s",
		});
		expect(nodes[0]?.details).toMatchObject({
			runner: "mini",
			duration: "24s",
			cost: "$0.00",
			sizeTier: "S light",
		});
		expect(
			toFlow(model, true).decorations.filter(
				(decoration) => decoration.kind === "batch",
			),
		).toHaveLength(2);
	});

	it("uses recorded verification and review verdicts and joins repair attempts to their round and lane", () => {
		const model = buildModel(
			blueprint({
				repair_rounds: [
					{
						round: 1,
						outcome: "repaired",
						base_revision: "42f7dd3aaaaaaa",
						result_revision: "7102b44bbbbbbb",
						lanes: ["tests", "routing"],
						duration_s: 75,
						before: [],
						after: [],
					},
				],
			}),
			[taskRow("a")],
			snapshot(
				[
					taskAttempt({
						role: "repair",
						task: "r1-routing",
						runner: "runner-a",
					}),
					taskAttempt({
						role: "repair",
						task: "r2-routing",
						runner: "runner-b",
						running: true,
					}),
					taskAttempt({
						role: "review",
						task: "phase-overview",
						runner: "reviewer",
						cost_usd: 0.5,
					}),
				],
				[
					{ kind: "VERIFY", group: "phase-verify", fields: { blocked: false } },
					{
						kind: "VERIFY",
						group: "review",
						fields: { passed: false },
						issue: "needs-work",
					},
					{
						kind: "REPAIR",
						group: "repair-2",
						fields: { round: 2, lanes: ["routing", "types"] },
					},
				],
			),
		);
		const nodes = model.lanes.at(-1)?.nodes ?? [];
		expect(nodes.map((node) => node.id)).toEqual([
			"stabilize:phase-verify",
			"stabilize:review",
			"stabilize:repair:1",
			"stabilize:repair:1:tests",
			"stabilize:repair:1:routing",
			"stabilize:repair:2",
			"stabilize:repair:2:routing",
			"stabilize:repair:2:types",
		]);
		expect(nodes[0]?.status).toBe("done");
		expect(nodes[1]).toMatchObject({
			status: "failed",
			details: { runner: "reviewer", cost: "$0.50" },
		});
		expect(nodes[1]?.details?.deviation).toBeUndefined();
		expect(nodes[2]).toMatchObject({
			status: "repaired",
			details: {
				duration: "1m 15s",
				facts: [{ label: "Revision", value: "42f7dd3 → 7102b44" }],
			},
		});
		expect(nodes[4]).toMatchObject({
			status: "done",
			details: { runner: "runner-a" },
			frame: { id: "stabilize:repair:1" },
		});
		expect(nodes[6]).toMatchObject({
			status: "running",
			details: { runner: "runner-b" },
			frame: { id: "stabilize:repair:2" },
		});
	});

	it("shows check evidence at the current head without a job or transcript", () => {
		const revision = "current";
		const check = {
			id: "check",
			evidence_kind: "",
			revision,
			signed_by: "",
			recorded_at: "",
		};
		const graph = buildModel(
			blueprint({
				checks_revision: revision,
				checks: [
					{ name: "tests", run: { ...check, method: "check", result: "pass" } },
					{
						name: "review",
						run: { ...check, method: "review", result: "fail" },
					},
				],
			}),
			[taskRow("a")],
			snapshot(
				[],
				[
					{
						kind: "VERIFY",
						group: "phase-verify",
						fields: { revision: "old", blocked: true },
						issue: "blocked",
					},
				],
			),
		);
		expect(graph.lanes.at(-1)?.nodes).toMatchObject([
			{
				status: "done",
				details: { facts: [{ label: "tests", value: "pass" }] },
			},
			{
				status: "failed",
				details: { facts: [{ label: "review", value: "fail" }] },
			},
		]);
		expect(graph.lanes.at(-1)?.nodes[1]?.details?.deviation).toBeUndefined();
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
