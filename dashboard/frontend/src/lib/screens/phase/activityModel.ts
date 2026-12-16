import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import type { GraphNode } from "../../../taskGraph";
import { isLive, nodeTone } from "./buildStatus";

interface ActivityRow {
	key: string;
	event: DeliverEvent;
	nodes: ReadonlySet<string>;
	search: string;
	issue: boolean;
}

interface ActivityGroup {
	key: string;
	label: string;
	rows: ActivityRow[];
	active: boolean;
	issues: number;
}

function strings(value: unknown): string[] {
	return Array.isArray(value)
		? value.filter((item): item is string => typeof item === "string")
		: [];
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
		group.rows.push({
			key: `${identity}:${count}`,
			event,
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
