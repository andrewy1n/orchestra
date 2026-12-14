import type { DeliverEvent, TaskAttempt } from "../../../api-types";
import type { GraphNode } from "../../../taskGraph";
import { formatDuration, formatTokens } from "./buildStatus";

export const NOT_RECORDED = "Not recorded";

export interface Fact {
	label: string;
	value: string;
}

export interface AttemptRow {
	key: string;
	role: string;
	runner: string;
	status: string;
	detail: string;
	duration: string;
	cost: string;
	running: boolean;
}

export interface RoutingEvent {
	key: string;
	at: string;
	summary: string;
	detail: string[];
}

export interface TranscriptSource {
	file: string | null;
	running: boolean;
	reason: string;
}

export interface InspectorView {
	id: string;
	title: string;
	subject: string;
	status: string;
	deviation?: string;
	pick: Fact[];
	dropped: string[];
	moves: string[];
	routing: RoutingEvent[];
	attempts: AttemptRow[];
	attributes: Fact[];
	unavailable: string[];
	transcript: TranscriptSource;
}

function text(value: unknown): string {
	if (value === null || value === undefined || value === "") return "";
	if (Array.isArray(value)) return value.map(text).filter(Boolean).join(", ");
	if (typeof value === "object") return JSON.stringify(value);
	return String(value);
}

function attemptRow(attempt: TaskAttempt, index: number): AttemptRow {
	return {
		key: `${attempt.job_id ?? "none"}:${attempt.role}:${attempt.at ?? index}:${index}`,
		role: attempt.role || "job",
		runner: attempt.runner || NOT_RECORDED,
		status: attempt.running
			? "running"
			: attempt.error_kind && attempt.error_kind !== "none"
				? attempt.error_kind
				: attempt.status,
		detail: [attempt.model, attempt.policy].filter(Boolean).join(" · "),
		duration:
			attempt.duration_s != null
				? formatDuration(attempt.duration_s)
				: attempt.running
					? "running"
					: NOT_RECORDED,
		cost:
			attempt.cost_usd != null
				? `$${attempt.cost_usd.toFixed(2)}`
				: NOT_RECORDED,
		running: attempt.running,
	};
}

function sortAttempts(attempts: TaskAttempt[]): TaskAttempt[] {
	return [...attempts].sort((a, b) => (a.at ?? "").localeCompare(b.at ?? ""));
}

function routingEvent(event: DeliverEvent, index: number): RoutingEvent {
	return {
		key: `${event.at}:${event.kind}:${index}`,
		at: event.at,
		summary: event.summary,
		detail: Object.entries(event.fields)
			.map(([key, value]) => [key, text(value)] as const)
			.filter(([, value]) => value)
			.map(([key, value]) => `${key}: ${value}`),
	};
}

function transcriptSource(
	attempts: TaskAttempt[],
	hasChecks: boolean,
): TranscriptSource {
	const running = attempts.filter((attempt) => attempt.running);
	const withFile = [...running, ...[...attempts].reverse()].find(
		(attempt) => attempt.transcript_file,
	);
	if (withFile?.transcript_file)
		return {
			file: withFile.transcript_file,
			running: withFile.running,
			reason: "",
		};
	if (attempts.length)
		return {
			file: null,
			running: false,
			reason: "No transcript was recorded for this node's attempts.",
		};
	return {
		file: null,
		running: false,
		reason: hasChecks
			? "No agent transcript. Verification results are under Attributes."
			: "No agent attempt has run for this node yet.",
	};
}

export function inspectNode(node: GraphNode): InspectorView {
	const details = node.details;
	const evidence = details?.evidence;
	const task = evidence?.task;
	const ordered = sortAttempts(evidence?.attempts ?? []);
	const latest = ordered.at(-1);
	const events = evidence?.events ?? [];
	const unavailable: string[] = [];

	const routeEvents = events.filter((event) => event.kind === "ROUTING");
	const pool = latest?.pool.length ? latest.pool : (task?.pool ?? []);
	const policy = latest?.policy || task?.policy || "";
	const dropped = [
		...new Set([
			...(task?.dropped ?? []),
			...ordered.flatMap((a) => a.dropped),
		]),
	];
	const moves = [
		...new Set([
			...(task?.tier_moves ?? []),
			...ordered.flatMap((a) => a.tier_moves),
		]),
	];
	const runner = latest?.runner || task?.runner || "";
	const pick: Fact[] = [];
	if (runner) pick.push({ label: "Runner pick", value: runner });
	if (latest?.model || task?.model)
		pick.push({ label: "Model", value: latest?.model || task?.model || "" });
	if (pool.length) pick.push({ label: "Pool", value: pool.join(", ") });
	if (policy) pick.push({ label: "Policy", value: policy });
	if (!pick.length && !routeEvents.length && !moves.length && !dropped.length)
		unavailable.push("No routing data recorded for this node.");
	if (!ordered.length) unavailable.push("No attempts recorded for this node.");

	const attributes: Fact[] = [];
	if (task) {
		const rows: [string, unknown][] = [
			["Task", task.id],
			["Status", task.status],
			["Wave", task.wave],
			["Size", task.size],
			["Executor", task.executor],
			["Profile", task.profile],
			["Needs", task.needs],
			["Requirements", task.requirements],
			["Depends on", task.depends_on],
			["Waits on", task.waits_on],
			["Touches", task.touches],
			["Write root", task.write_root],
			[
				"Estimate",
				task.estimate_minutes != null ? `${task.estimate_minutes}m` : "",
			],
			["Retry budget", task.retry_budget],
			["Attempts", task.attempts],
			[
				"Tokens",
				task.tokens_total != null ? formatTokens(task.tokens_total) : "",
			],
			["Cost", task.cost_usd != null ? `$${task.cost_usd.toFixed(2)}` : ""],
		];
		for (const [label, value] of rows)
			attributes.push({ label, value: text(value) || NOT_RECORDED });
	} else {
		for (const fact of details?.facts ?? [])
			attributes.push({ label: fact.label, value: fact.value });
		for (const check of evidence?.checks ?? []) {
			if (attributes.some((fact) => fact.label === check.name)) continue;
			attributes.push({ label: check.name, value: check.run.result });
		}
		if (details?.sizeTier)
			attributes.push({ label: "Scope", value: details.sizeTier });
		if (details?.duration)
			attributes.push({ label: "Duration", value: details.duration });
		if (!attributes.length)
			unavailable.push("No planned attributes for this node.");
	}

	return {
		id: node.id,
		title: node.label,
		subject: details?.subject ?? node.id,
		status: node.status,
		deviation: details?.deviation,
		pick,
		dropped,
		moves,
		routing: routeEvents.map(routingEvent),
		attempts: ordered.map(attemptRow),
		attributes,
		unavailable,
		transcript: transcriptSource(ordered, (evidence?.checks.length ?? 0) > 0),
	};
}
