/**
 * Wave-lane dependency graph for phase Overview.
 */

import type {
	DeliverEvent,
	HeadCheck,
	TaskAttempt,
	TaskRow,
} from "./api-types";

export interface NodeEvidence {
	task?: TaskRow;
	attempts: TaskAttempt[];
	events: DeliverEvent[];
	checks: HeadCheck[];
}

export interface GraphTask {
	id: string;
	subject?: string;
	title?: string;
	status: string;
	wave?: number | null;
	depends_on?: string[] | null;
	/** Unfinished dependency subjects (legacy / waits_on). */
	waits_on?: string[] | null;
}

export interface RoundMark {
	round: number;
	outcome: string;
}

export interface GraphDetails {
	evidence?: NodeEvidence;
	subject?: string;
	runner?: string;
	duration?: string;
	sizeTier?: string;
	cost?: string;
	deviation?: string;
	facts?: { label: string; value: string }[];
	excerpt?: string;
	history?: { label: string; value: string }[];
	/** Present on the Stabilize summary node, including an empty list. */
	marks?: RoundMark[];
	headline?: string;
	failing?: string;
}

export interface GraphNode {
	id: string;
	label: string;
	status: string;
	wave: string;
	lane: number;
	details?: GraphDetails;
	frame?: { id: string; label: string; kind: "batch" | "repair" };
}

export interface GraphEdge {
	from: string;
	to: string;
}

export interface WaveGraph {
	lanes: { wave: string; nodes: GraphNode[]; heading?: string }[];
	edges: GraphEdge[];
	/** False when the phase has no tasks. */
	show: boolean;
	/** One node after the last wave. Not a lane. */
	summary?: GraphNode;
}

function waveKey(wave: number | null | undefined): string {
	if (wave == null || wave === ("" as unknown as number)) return "—";
	return String(wave);
}

function collectDependsIds(
	task: GraphTask,
	bySubject: Map<string, string>,
): string[] {
	const ids = new Set<string>();
	for (const dep of task.depends_on ?? []) {
		if (dep) ids.add(bySubject.get(dep) ?? dep);
	}
	for (const subject of task.waits_on ?? []) {
		const id = bySubject.get(subject);
		if (id) ids.add(id);
	}
	return [...ids];
}

/** Build columns by wave (left → right) and edges from depends_on / waits_on. */
export function buildWaveGraph(tasks: GraphTask[]): WaveGraph {
	if (!tasks.length) {
		return { lanes: [], edges: [], show: false };
	}

	const bySubject = new Map<string, string>();
	for (const task of tasks) {
		if (task.subject) bySubject.set(task.subject, task.id);
	}

	const laneMap = new Map<string, GraphTask[]>();
	for (const task of tasks) {
		const key = waveKey(task.wave);
		const list = laneMap.get(key) ?? [];
		list.push(task);
		laneMap.set(key, list);
	}

	const waveOrder = [...laneMap.keys()].sort((a, b) => {
		if (a === "—") return 1;
		if (b === "—") return -1;
		return Number(a) - Number(b);
	});

	const lanes = waveOrder.map((wave, lane) => {
		const group = laneMap.get(wave) ?? [];
		const laneNodes = group.map((task) => {
			const label = (task.title || task.subject || task.id).trim();
			return {
				id: task.id,
				label,
				status: task.status,
				wave,
				lane,
			} satisfies GraphNode;
		});
		return { wave, nodes: laneNodes };
	});

	const known = new Set(tasks.map((task) => task.id));
	const edges: GraphEdge[] = [];
	const seen = new Set<string>();
	for (const task of tasks) {
		for (const dep of collectDependsIds(task, bySubject)) {
			if (!known.has(dep)) continue;
			const key = `${dep}->${task.id}`;
			if (seen.has(key)) continue;
			seen.add(key);
			edges.push({ from: dep, to: task.id });
		}
	}

	return { lanes, edges, show: true };
}

export interface FlowNodeModel {
	id: string;
	label: string;
	status: string;
	position: { x: number; y: number };
	details: GraphDetails;
	height: number;
}

export interface FlowEdgeModel {
	id: string;
	source: string;
	target: string;
	/** Side handles for the next wave; top handles when the edge skips a column. */
	sourceHandle: "out" | "skip-out";
	targetHandle: "in" | "skip-in";
}

interface FlowDecoration {
	id: string;
	label: string;
	kind: "heading" | "batch" | "repair";
	x: number;
	y: number;
	height: number;
}

export const BUILD_NODE_W = 250;
export const BUILD_NODE_H = 104;
const FRAME_INSET = 6;
export const BUILD_COLUMN_W = BUILD_NODE_W + 2 * FRAME_INSET;
const BUILD_COLUMN_GAP = 42;

function summaryHeight(marks: number): number {
	const rows = Math.max(1, Math.ceil(marks / 12));
	return Math.max(BUILD_NODE_H, 70 + rows * 18);
}

/** Place tasks in wave columns. Svelte Flow draws the edges and arrowheads. */
export function toFlow(graph: WaveGraph): {
	nodes: FlowNodeModel[];
	edges: FlowEdgeModel[];
	height: number;
	decorations: FlowDecoration[];
} {
	const byId = new Map<string, GraphNode>();
	for (const lane of graph.lanes) {
		for (const node of lane.nodes) byId.set(node.id, node);
	}
	if (graph.summary) byId.set(graph.summary.id, graph.summary);
	const skip = graph.edges.some((edge) => {
		const from = byId.get(edge.from);
		const to = byId.get(edge.to);
		return !!from && !!to && Math.abs(from.lane - to.lane) > 1;
	});
	const top = skip ? 84 : 35;
	let bottom = top + BUILD_NODE_H;
	const nodes: FlowNodeModel[] = [];
	const decorations: FlowDecoration[] = [];
	for (const [laneIndex, lane] of graph.lanes.entries()) {
		const x = laneIndex * (BUILD_COLUMN_W + BUILD_COLUMN_GAP) + 2;
		let nextY = top;
		let frame: FlowDecoration | undefined;
		decorations.push({
			id: lane.wave,
			label: lane.heading ?? lane.wave,
			kind: "heading",
			x,
			y: 4,
			height: 23,
		});
		for (const node of lane.nodes) {
			if (node.frame?.id !== frame?.id) {
				if (frame) nextY += FRAME_INSET;
				frame = undefined;
				if (node.frame) {
					frame = { ...node.frame, x, y: nextY, height: 0 };
					decorations.push(frame);
					nextY += 24;
				}
			}
			const y = nextY;
			const height = BUILD_NODE_H;
			if (frame) frame.height = y + height + FRAME_INSET - frame.y;
			nextY = y + height + 7;
			bottom = Math.max(bottom, y + height + FRAME_INSET);
			nodes.push({
				id: node.id,
				label: node.label,
				status: node.status,
				position: { x: x + FRAME_INSET, y },
				details: node.details ?? {},
				height,
			});
		}
	}
	if (graph.summary) {
		const x = graph.lanes.length * (BUILD_COLUMN_W + BUILD_COLUMN_GAP) + 2;
		const marks = graph.summary.details?.marks?.length ?? 0;
		const height = summaryHeight(marks);
		const y = top;
		bottom = Math.max(bottom, y + height + FRAME_INSET);
		decorations.push({
			id: graph.summary.id,
			label: graph.summary.label,
			kind: "heading",
			x,
			y: 4,
			height: 23,
		});
		nodes.push({
			id: graph.summary.id,
			label: graph.summary.label,
			status: graph.summary.status,
			position: { x: x + FRAME_INSET, y },
			details: graph.summary.details ?? {},
			height,
		});
	}
	const edges: FlowEdgeModel[] = [];
	for (const edge of graph.edges) {
		const from = byId.get(edge.from);
		const to = byId.get(edge.to);
		if (!from || !to) continue;
		const spans = Math.abs(from.lane - to.lane) > 1;
		edges.push({
			id: `${edge.from}->${edge.to}`,
			source: edge.from,
			target: edge.to,
			sourceHandle: spans ? "skip-out" : "out",
			targetHandle: spans ? "skip-in" : "in",
		});
	}
	return {
		nodes,
		edges,
		height: bottom + 20,
		decorations,
	};
}
