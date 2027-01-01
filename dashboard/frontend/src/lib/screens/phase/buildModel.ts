import type {
	DeliverEvent,
	DeliverResponse,
	PhaseBlueprint,
	TaskAttempt,
	TaskRow,
} from "../../../api-types";
import {
	buildWaveGraph,
	type GraphDetails,
	type GraphNode,
	type WaveGraph,
} from "../../../taskGraph";
import { formatDuration } from "./buildStatus";
import { lastEvent, newest } from "./deliverEvidence";
import { buildStabilize, summaryNode } from "./stabilizeModel";

export { shortRevision } from "./stabilizeModel";

export const UNSCHEDULED = "Unscheduled";

function metadata(
	attempt: TaskAttempt | undefined,
	events: DeliverEvent[],
	task?: TaskRow,
): GraphDetails {
	const route = attempt?.job_id
		? lastEvent(
				events,
				(event) =>
					event.kind === "ROUTING" && event.fields.job_id === attempt.job_id,
			)
		: undefined;
	const tier = route?.fields.tier;
	const duration = attempt?.duration_s ?? task?.job_duration_s;
	const cost = attempt?.cost_usd ?? task?.cost_usd;
	return {
		subject: task?.subject,
		model: attempt?.model || attempt?.runner || task?.model || task?.runner,
		duration:
			duration != null
				? formatDuration(duration)
				: task?.estimate_minutes != null
					? `est ${task.estimate_minutes}m`
					: undefined,
		sizeTier: [task?.size, typeof tier === "string" ? tier : ""]
			.filter(Boolean)
			.join(" "),
		cost: cost != null ? `$${cost.toFixed(2)}` : undefined,
	};
}

function deviation(
	status: string,
	attempts: TaskAttempt[],
	events: DeliverEvent[],
	task?: TaskRow,
): string | undefined {
	const moves = [
		...(task?.tier_moves ?? []),
		...attempts.flatMap((attempt) => attempt.tier_moves),
	];
	const retry = lastEvent(events, (event) => event.kind === "REFUSED");
	const blocker = lastEvent(
		events,
		(event) => event.issue === "blocked" || event.issue === "no-runner",
	);
	if (status === "blocked" || (blocker && status !== "done"))
		return blocker?.summary || "Blocked";
	if (moves.length) return moves.at(-1);
	const jobsByRole = new Map<string, string>();
	if (
		retry ||
		attempts.some(({ role, job_id }) => {
			if (role === "fix") return true;
			if (!job_id) return false;
			const prior = jobsByRole.get(role);
			jobsByRole.set(role, job_id);
			return prior !== undefined && prior !== job_id;
		})
	)
		return "Retried";
}

function enrichTaskLanes(
	graph: WaveGraph,
	tasks: TaskRow[],
	attempts: TaskAttempt[],
	events: DeliverEvent[],
): void {
	const taskById = new Map(tasks.map((task) => [task.id, task]));
	for (const lane of graph.lanes) {
		lane.heading = lane.wave === "—" ? UNSCHEDULED : `Wave ${lane.wave}`;
		for (const node of lane.nodes) {
			const task = taskById.get(node.id);
			if (!task) continue;
			const names = new Set([task.id, task.subject]);
			const related = attempts.filter(
				(attempt) =>
					["build", "batch", "fix", "resolve", ""].includes(attempt.role) &&
					(attempt.members.some((member) => names.has(member)) ||
						(attempt.role !== "batch" && names.has(attempt.task))),
			);
			const batch = newest(
				related.filter((attempt) => attempt.role === "batch" && attempt.job_id),
			);
			if (batch?.job_id) {
				node.frame = {
					id: JSON.stringify([lane.wave, batch.job_id]),
					label: "Inline batch",
					kind: "batch",
				};
			}
			const latest = newest(related);
			if (task.status !== "done") {
				if (latest?.running)
					node.status = latest.role === "fix" ? "fixing" : "running";
				else if (latest?.status === "blocked") node.status = "blocked";
			}
			const jobs = new Set(
				related.flatMap((attempt) => (attempt.job_id ? [attempt.job_id] : [])),
			);
			node.details = {
				...metadata(latest, events, task),
				evidence: {
					task,
					attempts: related,
					checks: [],
					events: events.filter(
						(event) =>
							names.has(event.scope) ||
							(typeof event.fields.job_id === "string" &&
								jobs.has(event.fields.job_id)),
					),
				},
				deviation: deviation(
					node.status,
					related,
					events.filter((event) => names.has(event.scope)),
					task,
				),
			};
		}
		const groups = new Map<string, GraphNode[]>();
		for (const node of lane.nodes) {
			const key = node.frame?.id ?? node.id;
			const group = groups.get(key) ?? [];
			group.push(node);
			groups.set(key, group);
		}
		lane.nodes = [...groups.values()].flat();
	}
}

export function buildModel(
	blueprint: PhaseBlueprint,
	tasks: TaskRow[],
	deliver: DeliverResponse | null = null,
): WaveGraph {
	const waves = new Map(
		blueprint.waves.flatMap((wave) =>
			wave.work_items.map((subject) => [subject, wave.wave] as const),
		),
	);
	const graph = buildWaveGraph(
		tasks.map((task) => ({
			...task,
			wave: waves.has(task.subject) ? waves.get(task.subject) : task.wave,
		})),
	);
	if (!graph.show) return graph;

	const attempts = deliver?.task_attempts ?? [];
	const events = deliver?.event_groups.flatMap((group) => group.events) ?? [];
	enrichTaskLanes(graph, tasks, attempts, events);
	const summary = summaryNode(buildStabilize(blueprint, deliver));
	summary.lane = graph.lanes.length;
	graph.summary = summary;
	for (const node of graph.lanes.at(-1)?.nodes ?? [])
		graph.edges.push({ from: node.id, to: summary.id });
	return graph;
}
