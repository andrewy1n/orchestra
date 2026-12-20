import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import type { GraphNode } from "../../../taskGraph";
import { isLive, nodeTone } from "./buildStatus";

export interface ActivityDetail {
	label: string;
	value: string;
}

export interface ActivityRow {
	key: string;
	event: DeliverEvent;
	kindLabel: string;
	scopeLabel: string;
	displaySummary: string;
	summaryClipped: boolean;
	details: ActivityDetail[];
	meta: ActivityDetail[];
	nodes: ReadonlySet<string>;
	search: string;
	issue: boolean;
}

export interface ActivityGroup {
	key: string;
	label: string;
	rows: ActivityRow[];
	active: boolean;
	issues: number;
}

const MAX_SUMMARY_LENGTH = 160;
const INTERNAL_FIELDS = new Set([
	"job_id",
	"prompt_file",
	"transcript_file",
	"point",
]);

const KIND_LABELS: Record<string, string> = {
	JOB: "Job",
	ROUTING: "Routing",
	VERIFY: "Verify",
	WAVE: "Wave",
	MERGE: "Merge",
	REPAIR: "Repair",
	WAIT: "Wait",
	FAULT: "Fault",
	REFUSED: "Refused",
};

function strings(value: unknown): string[] {
	return Array.isArray(value)
		? value.filter((item): item is string => typeof item === "string")
		: [];
}

function formatKindLabel(kind: string): string {
	return (
		KIND_LABELS[kind] ??
		(kind ? kind[0].toUpperCase() + kind.slice(1).toLowerCase() : kind)
	);
}

function formatFieldValue(value: unknown): string {
	if (value === null || value === undefined || value === "") return "";
	if (Array.isArray(value)) {
		if (!value.length) return "";
		return value
			.map((item) => formatFieldValue(item))
			.filter(Boolean)
			.join(", ");
	}
	if (typeof value === "object") return JSON.stringify(value);
	return String(value);
}

function clipSummary(summary: string): { text: string; clipped: boolean } {
	const singleLine = summary.replace(/\s+/g, " ").trim();
	if (singleLine.length <= MAX_SUMMARY_LENGTH) {
		return { text: singleLine, clipped: false };
	}
	return {
		text: `${singleLine.slice(0, MAX_SUMMARY_LENGTH - 1).trimEnd()}…`,
		clipped: true,
	};
}

function buildDetails(event: DeliverEvent): {
	details: ActivityDetail[];
	meta: ActivityDetail[];
} {
	const details: ActivityDetail[] = [];
	const meta: ActivityDetail[] = [];
	const combined = { ...event.fields, ...event.stats };
	for (const [name, raw] of Object.entries(combined)) {
		const value = formatFieldValue(raw);
		if (!value) continue;
		const item = { label: name.replaceAll("_", " "), value };
		if (INTERNAL_FIELDS.has(name)) meta.push(item);
		else details.push(item);
	}
	return { details, meta };
}

export function activityGroups(
	data: DeliverResponse,
	nodes: GraphNode[],
): ActivityGroup[] {
	const bySubject = new Map<string, GraphNode>();
	for (const node of nodes) {
		if (node.wave === "stabilize") continue;
		bySubject.set(node.id, node);
		if (node.details?.subject) bySubject.set(node.details.subject, node);
	}
	const attempts = new Map(
		data.task_attempts.flatMap((attempt) =>
			attempt.job_id ? [[attempt.job_id, attempt] as const] : [],
		),
	);
	const batches = new Map<string, string[]>();
	for (const attempt of data.task_attempts) {
		if (attempt.role !== "batch") continue;
		const members = [...attempt.members].sort();
		const previous = batches.get(attempt.task);
		batches.set(
			attempt.task,
			previous && JSON.stringify(previous) !== JSON.stringify(members)
				? []
				: members,
		);
	}
	const events = data.event_groups
		.flatMap((group) => group.events)
		.sort(
			(a, b) =>
				a.at.localeCompare(b.at) ||
				Number(b.group === "phase-verify") - Number(a.group === "phase-verify"),
		);
	const waves = new Map<string, string>();
	for (const event of events) {
		if (event.kind !== "WAVE") continue;
		for (const name of strings(event.fields.tasks))
			waves.set(name, event.group);
	}
	const groups = new Map<string, ActivityGroup>();
	const occurrences = new Map<string, number>();
	const live = isLive(data);
	let verifyRound = 0;
	for (const event of events) {
		const { fields } = event;
		const attempt =
			typeof fields.job_id === "string"
				? attempts.get(fields.job_id)
				: undefined;
		const listed = strings(fields.members);
		const linked = attempt ? [...attempt.members] : [];
		const explicit = listed.length > 0 ? listed : linked;
		const inherited =
			explicit.length > 0 || attempt
				? []
				: event.group === "batch"
					? (batches.get(event.scope) ?? [])
					: [];
		const names = new Set([
			event.scope,
			...explicit,
			...inherited,
			...strings(fields.merged),
		]);
		const waveKeys = new Set(
			[...names, ...strings(fields.tasks)].flatMap((name) => {
				const node = bySubject.get(name);
				const wave =
					waves.get(name) ??
					(node && node.wave !== "—" ? `wave-${node.wave}` : undefined);
				return wave ? [wave] : [];
			}),
		);
		const related = new Set(
			[...names].flatMap((name) => {
				const node = bySubject.get(name);
				return node ? [node.id] : [];
			}),
		);
		let step =
			event.kind !== "WAVE" && waveKeys.size === 1
				? [...waveKeys][0]
				: event.group;

		const repairLane =
			event.group === "repair" ? /^r(\d+)-(.+)$/.exec(event.scope) : null;
		if (repairLane) {
			step = `repair-${repairLane[1]}`;
			related.add(`stabilize:repair:${repairLane[1]}:${repairLane[2]}`);
			related.add(`stabilize:repair:${repairLane[1]}`);
		} else if (event.kind === "REPAIR" && typeof fields.round === "number") {
			step = `repair-${fields.round}`;
			related.add(`stabilize:repair:${fields.round}`);
		} else if (
			event.scope === data.phase &&
			["phase-verify", "review"].includes(event.group)
		) {
			if (event.kind === "VERIFY" && event.group === "phase-verify")
				verifyRound++;
			step = verifyRound ? `verify-${verifyRound}` : event.group;
			related.add(`stabilize:${event.group}`);
		}

		const match = /^(wave|repair|verify)-(.+)$/.exec(step);
		const labels: Record<string, string> = {
			wave: "Wave",
			repair: "Repair round",
			verify: "Phase verify",
		};
		const label = match
			? `${labels[match[1]]} ${match[2]}`
			: step.replaceAll("-", " ");
		const group = groups.get(step) ?? {
			key: step,
			label,
			rows: [],
			active: false,
			issues: 0,
		};
		const issue =
			Boolean(event.issue) ||
			event.kind === "FAULT" ||
			event.kind === "REFUSED" ||
			(event.kind === "JOB" &&
				fields.point === "end" &&
				typeof fields.status === "string" &&
				fields.status !== "ok") ||
			strings(fields.tier_moves).length > 0;
		const identity = JSON.stringify([
			event.at,
			event.group,
			event.scope,
			event.kind,
			fields.job_id,
			fields.point,
			event.summary,
		]);
		const count = occurrences.get(identity) ?? 0;
		occurrences.set(identity, count + 1);
		const scopeNode = bySubject.get(event.scope);
		const scopeLabel =
			event.scope === data.phase ? "" : (scopeNode?.label ?? event.scope);
		const clipped = clipSummary(event.summary);
		const { details, meta } = buildDetails(event);
		group.rows.push({
			key: `${identity}:${count}`,
			event,
			kindLabel: formatKindLabel(event.kind),
			scopeLabel,
			displaySummary: clipped.text,
			summaryClipped: clipped.clipped,
			details,
			meta,
			nodes: related,
			search: [
				label,
				...names,
				event.kind,
				event.summary,
				event.issue,
				JSON.stringify(fields),
				JSON.stringify(event.stats),
				event.excerpt,
			]
				.join(" ")
				.toLowerCase(),
			issue,
		});
		if (issue) group.issues++;
		group.active ||= live && Boolean(attempt?.running);
		groups.set(step, group);
	}
	for (const node of nodes) {
		if (!live || (nodeTone(node.status) !== "run" && node.status !== "fixing"))
			continue;
		const key =
			node.wave !== "stabilize"
				? `wave-${node.wave}`
				: node.frame
					? `repair-${node.frame.id.split(":")[2]}`
					: verifyRound
						? `verify-${verifyRound}`
						: node.id.slice("stabilize:".length);
		const group = groups.get(key);
		if (group) group.active = true;
	}
	return [...groups.values()]
		.reverse()
		.map((group) => ({ ...group, rows: group.rows.reverse() }));
}
