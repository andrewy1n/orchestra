// @vitest-environment node
/**
 * Wave-lane task dependency graph (task-graph).
 */

import { describe, expect, it } from "vitest";
import { buildWaveGraph, statusSignal, toFlow } from "./taskGraph";

const threeTasks = [
	{
		id: "t-a",
		subject: "a",
		title: "Alpha",
		status: "done",
		wave: 1,
		depends_on: [],
	},
	{
		id: "t-b",
		subject: "b",
		title: "Beta",
		status: "ready",
		wave: 2,
		depends_on: ["t-a"],
	},
	{
		id: "t-c",
		subject: "c",
		title: "Gamma",
		status: "ready",
		wave: 2,
		depends_on: ["t-a"],
	},
];

describe("buildWaveGraph", () => {
	it("R1: columns by wave left to right for ≥3 tasks", () => {
		const graph = buildWaveGraph(threeTasks);
		expect(graph.show).toBe(true);
		expect(graph.lanes.map((l) => l.wave)).toEqual(["1", "2"]);
		expect(graph.lanes[0]?.nodes.map((n) => n.id)).toEqual(["t-a"]);
		expect(graph.lanes[1]?.nodes.map((n) => n.id).sort()).toEqual([
			"t-b",
			"t-c",
		]);
	});

	it("R2: nodes carry status and signal", () => {
		const graph = buildWaveGraph(threeTasks);
		const alpha = graph.lanes[0]?.nodes[0];
		expect(alpha?.status).toBe("done");
		expect(alpha?.signal).toBe("done");
		expect(alpha?.label).toBe("Alpha");
		expect(statusSignal("ready")).toBe("ready");
		expect(statusSignal("running")).toBe("run");
	});

	it("R3: edges follow depends_on; skip edges use the top handles", () => {
		const graph = buildWaveGraph(threeTasks);
		expect(graph.edges).toEqual(
			expect.arrayContaining([
				{ from: "t-a", to: "t-b", kind: "depends" },
				{ from: "t-a", to: "t-c", kind: "depends" },
			]),
		);
		const flow = toFlow(graph);
		const beta = flow.nodes.find((node) => node.id === "t-b");
		const alpha = flow.nodes.find((node) => node.id === "t-a");
		expect(beta && alpha && beta.position.x).toBeGreaterThan(alpha!.position.x);
		expect(flow.edges.find((edge) => edge.id === "t-a->t-b")).toMatchObject({
			sourceHandle: "out",
			targetHandle: "in",
		});

		const skip = toFlow(
			buildWaveGraph([
				{
					id: "t-a",
					subject: "a",
					title: "A",
					status: "done",
					wave: 1,
					depends_on: [],
				},
				{
					id: "t-b",
					subject: "b",
					title: "B",
					status: "done",
					wave: 2,
					depends_on: ["t-a"],
				},
				{
					id: "t-c",
					subject: "c",
					title: "C",
					status: "done",
					wave: 3,
					depends_on: ["t-a", "t-b"],
				},
			]),
		);
		expect(skip.edges.find((edge) => edge.id === "t-a->t-c")).toMatchObject({
			sourceHandle: "skip-out",
			targetHandle: "skip-in",
		});
	});

	it("R3b: waits_on subjects resolve to edges; wave flow when no deps", () => {
		const viaWaits = buildWaveGraph([
			{
				id: "t-a",
				subject: "a",
				title: "A",
				status: "done",
				wave: 1,
				waits_on: [],
			},
			{
				id: "t-b",
				subject: "b",
				title: "B",
				status: "ready",
				wave: 2,
				waits_on: ["a"],
			},
			{
				id: "t-c",
				subject: "c",
				title: "C",
				status: "ready",
				wave: 2,
				waits_on: [],
			},
		]);
		expect(viaWaits.edges).toContainEqual({
			from: "t-a",
			to: "t-b",
			kind: "depends",
		});

		const flow = buildWaveGraph([
			{ id: "t-a", subject: "a", title: "A", status: "done", wave: 1 },
			{ id: "t-b", subject: "b", title: "B", status: "ready", wave: 2 },
			{ id: "t-c", subject: "c", title: "C", status: "ready", wave: 3 },
		]);
		expect(flow.edges.every((e) => e.kind === "flow")).toBe(true);
		expect(flow.edges).toEqual(
			expect.arrayContaining([
				{ from: "t-a", to: "t-b", kind: "flow" },
				{ from: "t-b", to: "t-c", kind: "flow" },
			]),
		);
	});

	it("R6: omit graph when two or fewer tasks", () => {
		expect(buildWaveGraph(threeTasks.slice(0, 2)).show).toBe(false);
		expect(buildWaveGraph([]).show).toBe(false);
	});
});

describe("build node height", () => {
	it("R2 gives every build node one height with or without a deviation", () => {
		const graph = buildWaveGraph([
			{ id: "a", subject: "a", status: "done", wave: 1, depends_on: [] },
			{ id: "b", subject: "b", status: "done", wave: 1, depends_on: [] },
			{ id: "c", subject: "c", status: "done", wave: 2, depends_on: ["a"] },
		]);
		const [first] = graph.lanes[0]?.nodes ?? [];
		if (first) first.details = { deviation: "Retried" };
		const heights = toFlow(graph, true).nodes.map((node) => node.height);
		expect(new Set(heights).size).toBe(1);
	});
});
