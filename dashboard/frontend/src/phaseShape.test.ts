import { describe, expect, it } from "vitest";
import {
	columnLimit,
	columnWidths,
	LARGE,
	phaseShape,
	phaseWaves,
	type ShapeTask,
} from "./phaseShape";
import type { PhaseRow } from "./types";

const phase = (state: string): PhaseRow =>
	({ subject: "p", title: "P", ordinal: 1, state }) as PhaseRow;

const task = (
	wave: number,
	status: ShapeTask["status"] = "done",
	owner = "p",
): ShapeTask => ({ phase: owner, status, wave });

const SPAN = { start: 0, end: 200, line: 100 };

describe("phaseWaves", () => {
	it("counts the tasks of each wave and leaves out withdrawn and foreign tasks", () => {
		const tasks = [
			task(2),
			task(1),
			task(1),
			task(1, "withdrawn"),
			task(1, "done", "other"),
		];
		expect(phaseWaves(phase("done"), tasks)).toEqual([
			{ count: 2, state: "done" },
			{ count: 1, state: "done" },
		]);
	});

	it("gives a phase with no tasks one plain curve", () => {
		expect(phaseWaves(phase("planned"), [])).toEqual([
			{ count: 1, state: "planned" },
		]);
	});

	it("marks the first unfinished wave as the current one", () => {
		const tasks = [task(1), task(2), task(2, "running"), task(3, "ready")];
		expect(
			phaseWaves(phase("in_progress"), tasks).map((wave) => wave.state),
		).toEqual(["done", "now", "planned"]);
	});
});

describe("phaseShape", () => {
	it("draws at most four lanes", () => {
		const { nodes } = phaseShape(
			[{ count: 9, state: "done" }],
			"done",
			LARGE,
			SPAN,
		);
		expect(nodes).toHaveLength(4);
	});

	it("leaves the line at the start and joins it at the end", () => {
		const { edges } = phaseShape(
			[
				{ count: 2, state: "done" },
				{ count: 1, state: "done" },
			],
			"done",
			LARGE,
			SPAN,
		);
		expect(edges[0]?.path).toMatch(/^M0\.0 100\.0C/);
		expect(edges.at(-1)?.path).toMatch(/ 200\.0 100\.0$/);
	});

	it("keeps the way back planned while tasks are open", () => {
		const { edges } = phaseShape(
			[{ count: 1, state: "now" }],
			"now",
			LARGE,
			SPAN,
		);
		expect(edges.map((edge) => edge.state)).toEqual(["now", "planned"]);
	});
});

describe("columnWidths", () => {
	it.each([360, 700, 1280])("fits the stops in %ipx", (width) => {
		const waves = Array.from({ length: columnLimit(width) }, (_, i) => i + 1);
		const widths = columnWidths(waves, width);
		expect(widths.reduce((sum, value) => sum + value, 0)).toBeLessThanOrEqual(
			width + 0.01,
		);
		expect(Math.min(...widths)).toBeGreaterThanOrEqual(104);
	});

	it("gives a longer phase more room", () => {
		const [short = 0, long = 0] = columnWidths([1, 6], 900);
		expect(long).toBeGreaterThan(short);
	});
});
