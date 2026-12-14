import type {
	DeliverEvent,
	DeliverResponse,
	HeadCheck,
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
import { formatDuration, isLive } from "./buildStatus";

export const UNSCHEDULED = "Unscheduled";

export function shortRevision(revision: string): string {
	return revision.slice(0, 7);
}

function newest(attempts: TaskAttempt[]): TaskAttempt | undefined {
	return attempts.reduce<TaskAttempt | undefined>(
		(latest, attempt) =>
			!latest || (attempt.at ?? "") >= (latest.at ?? "") ? attempt : latest,
		undefined,
	);
}

function strings(value: unknown): string[] {
	return Array.isArray(value)
		? value.filter((item): item is string => typeof item === "string")
		: [];
}

function lastEvent(
	events: DeliverEvent[],
	predicate: (event: DeliverEvent) => boolean,
): DeliverEvent | undefined {
	return events.reduce<DeliverEvent | undefined>(
		(latest, event) =>
			predicate(event) && (!latest || event.at >= latest.at) ? event : latest,
		undefined,
	);
}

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
	const duration = attempt ? attempt.duration_s : task?.job_duration_s;
	const cost = attempt ? attempt.cost_usd : task?.cost_usd;
	return {
		subject: task?.subject,
		runner: attempt?.runner || task?.runner,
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

function attemptStatus(attempt: TaskAttempt | undefined): string {
	if (!attempt) return "waiting";
	if (attempt.running) return "running";
	return attempt.status === "ok" ? "done" : attempt.status;
}

function verificationStatus(
	role: "phase-verify" | "review",
	checks: HeadCheck[],
	event: DeliverEvent | undefined,
	attempt: TaskAttempt | undefined,
	active: boolean,
): string {
	if (attempt?.running || active) return "running";
	if (checks.some(({ run }) => run.result === "blocked")) return "blocked";
	const passed = event?.fields.passed;
	const blocked = event?.fields.blocked;
	if (role === "phase-verify" && blocked === true) return "blocked";
	if (checks.some(({ run }) => run.result === "fail")) return "failed";
	if (checks.some(({ run }) => run.result === "insufficient"))
		return "insufficient";
	if (checks.length || (role === "phase-verify" && blocked === false))
		return "done";
	if (role === "review" && typeof passed === "boolean")
		return passed ? "done" : "failed";
	return attempt?.status === "ok" ? "waiting" : attemptStatus(attempt);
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

function stabilizeLane(
	laneIndex: number,
	blueprint: PhaseBlueprint,
	deliver: DeliverResponse | null,
	attempts: TaskAttempt[],
	events: DeliverEvent[],
): WaveGraph["lanes"][number] {
	const nodes: GraphNode[] = [];
	const wave = "stabilize";
	function step(
		id: string,
		label: string,
		status: string,
		details: GraphDetails,
		frame?: GraphNode["frame"],
	): void {
		nodes.push({
			id,
			label,
			status,
			signal: status,
			details,
			frame,
			wave,
			lane: laneIndex,
			index: nodes.length,
		});
	}

	const verifying = isLive(deliver) && deliver?.run?.stage === "verify";
	for (const role of ["phase-verify", "review"] as const) {
		const checks = blueprint.checks.filter(
			({ run }) => (run.method === "review") === (role === "review"),
		);
		const event = lastEvent(
			events,
			(event) =>
				event.kind === "VERIFY" &&
				event.group === role &&
				event.scope === deliver?.phase &&
				(!blueprint.checks_revision ||
					typeof event.fields.revision !== "string" ||
					event.fields.revision === blueprint.checks_revision),
		);
		const attempt =
			role === "review"
				? newest(
						attempts.filter(
							(attempt) =>
								attempt.role === "review" && attempt.task === deliver?.phase,
						),
					)
				: undefined;
		const activeVerify =
			role === "phase-verify" &&
			verifying &&
			!attempts.some(
				(attempt) => attempt.role === "review" && attempt.running,
			) &&
			(!event || event.at < (deliver?.run?.updated_at ?? ""));
		const status = verificationStatus(
			role,
			checks,
			event,
			attempt,
			activeVerify,
		);
		step(
			`stabilize:${role}`,
			role === "review" ? "Phase review" : "Phase verification",
			status,
			{
				...metadata(attempt, events),
				sizeTier: checks.length
					? `${checks.length} ${checks.length === 1 ? "check" : "checks"}`
					: undefined,
				deviation:
					status === "blocked"
						? event?.summary || "Blocked"
						: deviation(status, attempt ? [attempt] : [], []),
				facts: checks.map(({ name, run }) => ({
					label: name,
					value: run.result,
				})),
				evidence: {
					attempts: attempt ? [attempt] : [],
					checks,
					events: events.filter(
						(item) =>
							item.kind === "VERIFY" &&
							item.group === role &&
							item.scope === deliver?.phase,
					),
				},
			},
		);
	}

	const rounds = new Map(
		blueprint.repair_rounds.map((round) => [round.round, round]),
	);
	const numbers = new Set(rounds.keys());
	for (const event of events) {
		if (
			event.kind === "REPAIR" &&
			typeof event.fields.round === "number" &&
			event.scope === deliver?.phase
		)
			numbers.add(event.fields.round);
	}
	for (const attempt of attempts) {
		const round =
			attempt.role === "repair" && /^r(\d+)-.+$/.exec(attempt.task)?.[1];
		if (round) numbers.add(Number(round));
	}
	for (const number of [...numbers].sort((a, b) => a - b)) {
		const round = rounds.get(number);
		const roundEvents = events.filter(
			(event) =>
				event.kind === "REPAIR" &&
				event.fields.round === number &&
				event.scope === deliver?.phase,
		);
		const last = lastEvent(
			roundEvents,
			(event) => typeof event.fields.outcome === "string",
		);
		const outcome =
			round?.outcome ??
			(typeof last?.fields.outcome === "string"
				? last.fields.outcome
				: undefined);
		const frame = {
			id: `stabilize:repair:${number}`,
			label: `Repair round ${number}`,
			kind: "repair",
		} as const;
		const prefix = `r${number}-`;
		const laneJobs = attempts.filter(
			(attempt) => attempt.role === "repair" && attempt.task.startsWith(prefix),
		);
		const lanes = new Set([
			...(round?.lanes ?? []),
			...roundEvents.flatMap((event) => strings(event.fields.lanes)),
			...laneJobs.map((attempt) => attempt.task.slice(prefix.length)),
		]);
		const active =
			isLive(deliver) &&
			deliver?.run?.stage === "repair" &&
			number === Math.max(...numbers);
		const base = round?.base_revision;
		const result = round?.result_revision;
		step(
			frame.id,
			"Round outcome",
			outcome ?? (active ? "running" : "waiting"),
			{
				duration:
					round?.duration_s != null
						? formatDuration(round.duration_s)
						: undefined,
				sizeTier: lanes.size
					? `${lanes.size} ${lanes.size === 1 ? "lane" : "lanes"}`
					: undefined,
				deviation:
					last?.excerpt ||
					outcome === "stalled" ||
					outcome === "contract-contradiction"
						? last?.excerpt || "Blocked"
						: undefined,
				evidence: { attempts: [], checks: [], events: roundEvents },
				facts:
					base || result
						? [
								{
									label: "Revision",
									value: `${shortRevision(base ?? "") || "?"} → ${shortRevision(result ?? "") || "?"}`,
								},
							]
						: [],
			},
			frame,
		);
		for (const lane of lanes) {
			const name = `r${number}-${lane}`;
			const jobs = laneJobs.filter((attempt) => attempt.task === name);
			const attempt = newest(jobs);
			const status = !attempt && outcome ? "recorded" : attemptStatus(attempt);
			step(
				`${frame.id}:${lane}`,
				lane,
				status,
				{
					...metadata(attempt, events),
					evidence: {
						attempts: jobs,
						checks: [],
						events: events.filter((event) => event.scope === name),
					},
					deviation: deviation(
						status,
						jobs,
						events.filter((event) => event.scope === name),
					),
				},
				frame,
			);
		}
	}
	return { wave, heading: "Stabilize", nodes };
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
		true,
	);
	if (!graph.show) return graph;

	const attempts = deliver?.task_attempts ?? [];
	const events = deliver?.event_groups.flatMap((group) => group.events) ?? [];
	enrichTaskLanes(graph, tasks, attempts, events);
	graph.lanes.push(
		stabilizeLane(graph.lanes.length, blueprint, deliver, attempts, events),
	);
	return graph;
}
