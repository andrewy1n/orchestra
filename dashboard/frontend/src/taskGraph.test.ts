// @vitest-environment node
/**
 * Wave-lane task dependency graph (task-graph).
 */

import { describe, expect, it } from "vitest";
import { buildWaveGraph, toFlow } from "./taskGraph";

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
	it("R1: columns by wave left to right", () => {
		const graph = buildWaveGraph(threeTasks);
		expect(graph.show).toBe(true);
		expect(graph.lanes.map((l) => l.wave)).toEqual(["1", "2"]);
		expect(graph.lanes[0]?.nodes.map((n) => n.id)).toEqual(["t-a"]);
		expect(graph.lanes[1]?.nodes.map((n) => n.id).sort()).toEqual([
			"t-b",
			"t-c",
		]);
	});

	it("R2: nodes carry status and label", () => {
		const graph = buildWaveGraph(threeTasks);
		const alpha = graph.lanes[0]?.nodes[0];
		expect(alpha?.status).toBe("done");
		expect(alpha?.label).toBe("Alpha");
	});

	it("R3: edges follow depends_on; skip edges use the top handles", () => {
		const graph = buildWaveGraph(threeTasks);
		expect(graph.edges).toEqual(
			expect.arrayContaining([
				{ from: "t-a", to: "t-b" },
				{ from: "t-a", to: "t-c" },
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

	it("R3b: waits_on subjects resolve to edges", () => {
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
		});
	});

	it("R3c: tasks without dependencies get no edges", () => {
		const free = threeTasks.map((task) => ({ ...task, depends_on: [] }));
		expect(buildWaveGraph(free).edges).toEqual([]);
	});

	it("R6: hides the graph only when there are no tasks", () => {
		expect(buildWaveGraph(threeTasks.slice(0, 1)).show).toBe(true);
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
		const heights = toFlow(graph).nodes.map((node) => node.height);
		expect(new Set(heights).size).toBe(1);
	});
});
