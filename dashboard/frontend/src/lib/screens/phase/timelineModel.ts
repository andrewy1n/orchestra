import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import { formatDuration, isLive } from "./buildStatus";

export interface TimelineRow {
	key: string;
	label: string;
	start: number;
	end: number;
	duration: string;
	note: string;
	live: boolean;
}

interface Span {
	key: string;
	label: string;
	from: number;
	to: number;
	note: string;
	live: boolean;
}

const BUILD_ROLES = ["build", "batch", "fix", "resolve", ""];

function plural(count: number, one: string, many: string): string {
	return `${count} ${count === 1 ? one : many}`;
}

function roughDuration(seconds: number): string {
	return seconds < 600 || seconds >= 3600
		? formatDuration(seconds)
		: `${Math.round(seconds / 60)}m`;
}

function names(value: unknown): string[] {
	return Array.isArray(value)
		? value.filter((item): item is string => typeof item === "string")
		: [];
}

function waveSpans(
	data: DeliverResponse,
	events: DeliverEvent[],
	now: number,
): Span[] {
	const waves = new Map<number, { from: number; tasks: Set<string> }>();
	const merged = new Map<string, number>();
	for (const event of events) {
		const at = Date.parse(event.at);
		if (event.kind === "WAVE" && typeof event.stats.wave === "number") {
			const wave = waves.get(event.stats.wave) ?? {
				from: at,
				tasks: new Set(),
			};
			wave.from = Math.min(wave.from, at);
			for (const task of names(event.fields.tasks)) wave.tasks.add(task);
			waves.set(event.stats.wave, wave);
		}
		if (event.kind === "MERGE")
			for (const task of names(event.fields.merged))
				merged.set(task, Math.max(merged.get(task) ?? 0, at));
	}
	return [...waves]
		.sort(([a], [b]) => a - b)
		.map(([number, wave]) => {
			const attempts = data.task_attempts.filter(
				(attempt) =>
					BUILD_ROLES.includes(attempt.role) &&
					(wave.tasks.has(attempt.task) ||
						attempt.members.some((member) => wave.tasks.has(member))),
			);
			const merges = [...wave.tasks].map((task) => merged.get(task));
			const open = merges.includes(undefined);
			const seen = [
				...merges,
				...attempts.map((attempt) =>
					attempt.at ? Date.parse(attempt.at) : undefined,
				),
			].filter((at): at is number => at !== undefined);
			const live = open && isLive(data);
			return {
				key: `wave-${number}`,
				label: `Wave ${number}`,
				from: wave.from,
				to: Math.max(wave.from, ...(live ? [now] : seen)),
				note: [
					plural(wave.tasks.size, "task", "tasks"),
					attempts.length ? plural(attempts.length, "try", "tries") : "",
				]
					.filter(Boolean)
					.join(", "),
				live,
			};
		});
}

function checkSpan(
	data: DeliverResponse,
	events: DeliverEvent[],
	now: number,
	building: boolean,
): Span | null {
	const checks = events.filter(
		(event) => event.kind === "VERIFY" || event.kind === "REPAIR",
	);
	if (!checks.length) return null;
	const times = checks.map((event) => Date.parse(event.at));
	const reviews = checks.filter(
		(event) => event.kind === "VERIFY" && "passed" in event.fields,
	).length;
	const runs =
		checks.filter((event) => event.kind === "VERIFY").length - reviews;
	const repairs = new Set(
		checks
			.filter((event) => event.kind === "REPAIR")
			.map((event) => event.fields.round),
	).size;
	const live = !building && isLive(data);
	return {
		key: "checks",
		label: "Checks and reviews",
		from: Math.min(...times),
		to: Math.max(...times, ...(live ? [now] : [])),
		note: [
			reviews
				? plural(reviews, "review", "reviews")
				: runs
					? plural(runs, "check run", "check runs")
					: "",
			repairs ? plural(repairs, "repair", "repairs") : "",
		]
			.filter(Boolean)
			.join(", "),
		live,
	};
}

export function timelineRows(
	data: DeliverResponse | null,
	now: number,
): TimelineRow[] {
	if (!data) return [];
	const events = data.event_groups.flatMap((group) => group.events);
	const spans = waveSpans(data, events, now);
	const checks = checkSpan(
		data,
		events,
		now,
		spans.some((span) => span.live),
	);
	if (checks) spans.push(checks);
	if (!spans.length) return [];
	const from = Math.min(...spans.map((span) => span.from));
	const total = Math.max(...spans.map((span) => span.to)) - from;
	if (total <= 0) return [];
	return spans.map((span) => ({
		key: span.key,
		label: span.label,
		start: (span.from - from) / total,
		end: (span.to - from) / total,
		duration: roughDuration((span.to - span.from) / 1000),
		note: span.note,
		live: span.live,
	}));
}
