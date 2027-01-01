import type { TaskRow } from "./api-types";
import { type BranchPhase, type StopState, stopState } from "./milestoneBranch";

export type ShapeTask = Pick<TaskRow, "phase" | "status" | "wave">;

/** Tasks of one phase that can run at the same time. */
export interface Wave {
	count: number;
	state: StopState;
}

export interface ShapeSize {
	/** Height of the lowest lane above the line. */
	lift: number;
	/** Space between two lanes. */
	gap: number;
	/** Longest curve between the line and the first task. */
	pad: number;
}

export interface ShapeEdge {
	path: string;
	state: StopState;
	step: number;
}

export interface ShapeNode {
	x: number;
	y: number;
	state: StopState;
}

export interface PhaseShape {
	edges: ShapeEdge[];
	nodes: ShapeNode[];
}

export const LARGE: ShapeSize = { lift: 30, gap: 15, pad: 40 };
export const SMALL: ShapeSize = { lift: 9, gap: 6, pad: 9 };

const MAX_LANES = 4;

const lanes = (wave: Wave): number => Math.min(wave.count, MAX_LANES);

export function phaseWaves(
	phase: Pick<BranchPhase, "subject" | "state">,
	tasks: ShapeTask[],
): Wave[] {
	const state = stopState(phase);
	const byWave = new Map<number, ShapeTask[]>();
	for (const task of tasks) {
		if (task.phase !== phase.subject || task.status === "withdrawn") continue;
		const wave = task.wave ?? 1;
		byWave.set(wave, [...(byWave.get(wave) ?? []), task]);
	}
	const rows = [...byWave].sort(([a], [b]) => a - b).map(([, row]) => row);
	if (rows.length === 0) return [{ count: 1, state }];
	if (state !== "now") return rows.map((row) => ({ count: row.length, state }));
	const isDone = (row: ShapeTask[]): boolean =>
		row.every((task) => task.status === "done");
	const current = rows.findIndex((row) => !isDone(row));
	return rows.map((row, index) => ({
		count: row.length,
		state: isDone(row) ? "done" : index === current ? "now" : "planned",
	}));
}

export function shapeHeight(waves: Wave[], size: ShapeSize): number {
	return size.lift + (Math.max(...waves.map(lanes)) - 1) * size.gap;
}

/**
 * A branch that leaves the line at `start`, splits into one lane for each task
 * of a wave, and joins the line again at `end`. `turned` draws the line downwards.
 */
export function phaseShape(
	waves: Wave[],
	state: StopState,
	size: ShapeSize,
	{
		start,
		end,
		line,
		turned = false,
	}: { start: number; end: number; line: number; turned?: boolean },
): PhaseShape {
	const middle =
		size.lift + ((Math.max(...waves.map(lanes)) - 1) * size.gap) / 2;
	const pad = Math.min((end - start) * 0.24, size.pad);
	const along = (index: number): number =>
		waves.length === 1
			? (start + end) / 2
			: start + pad + ((end - start - 2 * pad) * index) / (waves.length - 1);
	const lane = (wave: Wave, index: number): number =>
		middle + ((lanes(wave) - 1) / 2 - index) * size.gap;
	const point = (u: number, v: number): [number, number] =>
		turned ? [line + v, u] : [u, line - v];
	const text = (u: number, v: number): string =>
		point(u, v)
			.map((value) => value.toFixed(1))
			.join(" ");
	const curve = (u0: number, v0: number, u1: number, v1: number): string => {
		const half = (u1 - u0) / 2;
		return `M${text(u0, v0)}C${text(u0 + half, v0)} ${text(u1 - half, v1)} ${text(u1, v1)}`;
	};

	const edges: ShapeEdge[] = [];
	const nodes: ShapeNode[] = [];
	waves.forEach((wave, index) => {
		const count = lanes(wave);
		const previous = waves[index - 1];
		const from = previous ? lanes(previous) : 1;
		for (let row = 0; row < Math.max(count, from); row += 1) {
			edges.push({
				path: curve(
					previous ? along(index - 1) : start,
					previous ? lane(previous, Math.min(row, from - 1)) : 0,
					along(index),
					lane(wave, Math.min(row, count - 1)),
				),
				state: wave.state,
				step: index,
			});
		}
		for (let row = 0; row < count; row += 1) {
			const [x, y] = point(along(index), lane(wave, row));
			nodes.push({ x, y, state: wave.state });
		}
	});

	const last = waves.at(-1);
	if (last) {
		const back = state === "now" && last.state !== "done" ? "planned" : state;
		for (let row = 0; row < lanes(last); row += 1) {
			edges.push({
				path: curve(along(waves.length - 1), lane(last, row), end, 0),
				state: back,
				step: waves.length,
			});
		}
	}
	return { edges, nodes };
}

const MIN_COLUMN = 104;
const MAX_STRETCH = 1.6;

/** Widths that give a longer phase more room and never exceed `width` in total. */
export function columnWidths(waves: number[], width: number): number[] {
	const wanted = waves.map((count) => 110 + 26 * Math.min(count, 8));
	const total = wanted.reduce((sum, value) => sum + value, 0);
	if (total <= width) {
		const stretch = Math.min(MAX_STRETCH, width / total);
		return wanted.map((value) => value * stretch);
	}
	const free = width - MIN_COLUMN * waves.length;
	const extra = total - MIN_COLUMN * waves.length;
	return wanted.map(
		(value) => MIN_COLUMN + (free * (value - MIN_COLUMN)) / extra,
	);
}

export function columnLimit(width: number): number {
	return Math.floor(width / MIN_COLUMN);
}
