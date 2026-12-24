import type {
	BlueprintRequirement,
	DeliverEvent,
	TaskAttempt,
} from "../../../api-types";
import type { GraphNode } from "../../../taskGraph";
import { formatDuration, formatTokens } from "./buildStatus";
import { formatModelName, sentenceCase } from "./nodeLabels";
import { firstParagraph, splitSentence } from "./sentences";
import { CHECK_ID_PREFIX, LANE_ID_PREFIX } from "./stabilizeModel";

export const NOT_RECORDED = "Not recorded";

export interface Fact {
	label: string;
	value: string;
}

export interface TouchedFile {
	name: string;
	dir: string;
	path: string;
}

export interface TouchesSummary {
	count: number;
	summary: string;
	files: TouchedFile[];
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

interface InspectorBase {
	id: string;
	title: string;
	subject: string;
	status: string;
}

export interface TaskInspector extends InspectorBase {
	kind: "task";
	deviation?: string;
	delivers: string[];
	pick: Fact[];
	dropped: string[];
	moves: string[];
	routing: RoutingEvent[];
	attempts: AttemptRow[];
	attributes: Fact[];
	unrecordedAttributes: string[];
	touches: TouchesSummary | null;
	unavailable: string[];
	transcript: TranscriptSource;
}

export interface CheckInspector extends InspectorBase {
	kind: "check";
	fields: Fact[];
	excerpt: string;
	history: Fact[];
}

export interface LaneInspector extends InspectorBase {
	kind: "lane";
	fields: Fact[];
	attempts: AttemptRow[];
	unavailable: string[];
	transcript: TranscriptSource;
}

export type InspectorView = TaskInspector | CheckInspector | LaneInspector;

function text(value: unknown): string {
	if (value === null || value === undefined || value === "") return "";
	if (Array.isArray(value)) return value.map(text).filter(Boolean).join(", ");
	if (typeof value === "object") return JSON.stringify(value);
	return String(value);
}

function summarizeTouches(paths: readonly string[]): TouchesSummary | null {
	const cleaned = paths.map((item) => item.trim()).filter(Boolean);
	if (!cleaned.length) return null;

	const files: TouchedFile[] = [...new Set(cleaned)]
		.sort((a, b) => a.localeCompare(b))
		.map((path) => {
			const slash = path.lastIndexOf("/");
			if (slash === -1) return { name: path, dir: "", path };
			return {
				name: path.slice(slash + 1) || path,
				dir: path.slice(0, slash),
				path,
			};
		});

	const dirBuckets = new Set<string>();
	for (const file of files) {
		if (!file.dir) continue;
		const parts = file.dir.split("/").filter(Boolean);
		dirBuckets.add(parts.slice(0, 2).join("/"));
	}

	const dirs = [...dirBuckets];
	const noun = files.length === 1 ? "file" : "files";
	let summary = `${files.length} ${noun}`;
	if (dirs.length === 1) {
		summary += ` in ${dirs[0]}`;
	} else if (dirs.length === 2) {
		summary += ` in ${dirs[0]}, ${dirs[1]}`;
	} else if (dirs.length > 2) {
		summary += ` in ${dirs[0]}, ${dirs[1]} +${dirs.length - 2} more`;
	}

	return { count: files.length, summary, files };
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
		detail: [attempt.model, attempt.policy].filter(Boolean).join(", "),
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
			? "No agent transcript. Verification results are under Summary."
			: "No agent attempt has run for this node yet.",
	};
}

function inspectCheck(node: GraphNode): CheckInspector {
	const details = node.details;
	return {
		kind: "check",
		id: node.id,
		title: node.label,
		subject: details?.subject ?? node.id,
		status: node.status,
		fields: details?.facts ?? [],
		excerpt: details?.excerpt ?? "",
		history: details?.history ?? [],
	};
}

function inspectLane(node: GraphNode): LaneInspector {
	const details = node.details;
	const ordered = sortAttempts(details?.evidence?.attempts ?? []);
	const latest = ordered.at(-1);
	const model =
		formatModelName(latest?.model || latest?.runner || "") || NOT_RECORDED;
	return {
		kind: "lane",
		id: node.id,
		title: node.label,
		subject: details?.subject ?? node.id,
		status: node.status,
		fields: [
			{ label: "Model", value: model },
			{ label: "Status", value: sentenceCase(node.status) || NOT_RECORDED },
			{ label: "Duration", value: details?.duration || NOT_RECORDED },
			{ label: "Cost", value: details?.cost || NOT_RECORDED },
		],
		attempts: ordered.map((attempt, index) => ({
			...attemptRow(attempt, index),
			detail: [formatModelName(attempt.model), attempt.policy]
				.filter(Boolean)
				.join(", "),
		})),
		unavailable: ordered.length ? [] : ["No attempts recorded for this lane."],
		transcript: transcriptSource(ordered, false),
	};
}

export function inspectNode(
	node: GraphNode,
	requirements: readonly BlueprintRequirement[] = [],
): InspectorView {
	if (node.id.startsWith(CHECK_ID_PREFIX)) return inspectCheck(node);
	if (node.id.startsWith(LANE_ID_PREFIX)) return inspectLane(node);
	return inspectTask(node, requirements);
}

function inspectTask(
	node: GraphNode,
	requirements: readonly BlueprintRequirement[],
): TaskInspector {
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
	const unrecordedAttributes: string[] = [];
	const touches = task ? summarizeTouches(task.touches) : null;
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
		for (const [label, value] of rows) {
			const formatted = text(value);
			if (formatted) attributes.push({ label, value: formatted });
			else unrecordedAttributes.push(label);
		}
		if (!touches) unrecordedAttributes.push("Touches");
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
		kind: "task",
		id: node.id,
		title: node.label,
		subject: details?.subject ?? node.id,
		status: node.status,
		deviation: details?.deviation,
		delivers: requirements
			.filter((requirement) => task?.requirements.includes(requirement.id))
			.map(
				(requirement) => splitSentence(firstParagraph(requirement.text)).head,
			),
		pick,
		dropped,
		moves,
		routing: routeEvents.map(routingEvent),
		attempts: ordered.map(attemptRow),
		attributes,
		unrecordedAttributes,
		touches,
		unavailable,
		transcript: transcriptSource(ordered, (evidence?.checks.length ?? 0) > 0),
	};
}
