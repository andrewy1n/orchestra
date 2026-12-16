import type {
	DeliverEvent,
	DeliverResponse,
	HeadCheck,
	PhaseBlueprint,
	RepairRound,
	TaskAttempt,
} from "../../../api-types";
import type { GraphDetails, GraphNode, RoundMark } from "../../../taskGraph";
import { formatDuration, isLive } from "./buildStatus";
import { attemptStatus, lastEvent, newest, strings } from "./deliverEvidence";
import { formatModelName } from "./nodeLabels";

export const STABILIZE_ID = "stabilize";
export const NOT_RECORDED = "Not recorded";

const REVISION_PREFIX = 7;

export const CHECK_ID_PREFIX = "stabilize:check:";
export const LANE_ID_PREFIX = "stabilize:lane:";

export function checkId(round: number, name: string): string {
	return `${CHECK_ID_PREFIX}${round}:${name}`;
}

export function laneId(round: number, name: string): string {
	return `${LANE_ID_PREFIX}${round}:${name}`;
}

export type CellState =
	| "failing"
	| "fixed"
	| "broke"
	| "repairing"
	| "passing"
	| "unrecorded";

export const CELL_LABEL: Record<CellState, string> = {
	failing: "Failing",
	fixed: "Fixed",
	broke: "Broke",
	repairing: "Repairing",
	passing: "Passing",
	unrecorded: NOT_RECORDED,
};

const GROUPS: { state: CellState; label: string }[] = [
	{ state: "fixed", label: "Fixed" },
	{ state: "failing", label: "Still failing" },
	{ state: "broke", label: "Broke" },
	{ state: "repairing", label: "Being repaired" },
];

const LABEL_COLUMN_PX = 200;
const ROUND_COLUMN_PX = 34;
const DETAIL_MIN_PX = 360;

export function isStacked(width: number, rounds: number): boolean {
	return (
		width > 0 &&
		width < LABEL_COLUMN_PX + rounds * ROUND_COLUMN_PX + DETAIL_MIN_PX
	);
}

export function shortRevision(revision: string): string {
	return revision.slice(0, 7);
}

export interface RoundLane {
	id: string;
	name: string;
	model: string;
	status: string;
	duration: string;
	cost: string;
}

export interface RoundView {
	round: number;
	outcome: string;
	running: boolean;
	startFailing: number | null;
	endFailing: number | null;
	duration: string;
	cost: string;
	base: string;
	result: string;
	note: string;
	groups: { state: CellState; label: string; checks: string[] }[];
	lanes: RoundLane[];
}

export interface MatrixRow {
	check: string;
	cells: { round: number; state: CellState }[];
}

export interface StabilizeModel {
	rounds: RoundView[];
	rows: MatrixRow[];
	initial: { name: string; result: string }[];
	failing: number | null;
	cost: string;
	nodes: Map<string, GraphNode>;
}

function resultOf(checks: HeadCheck[], name: string): string | undefined {
	return checks.find((check) => check.name === name)?.run.result;
}

function recorded(value: string | undefined): string {
	return value ? value : NOT_RECORDED;
}

function sameRevision(left: string, right: string): boolean {
	if (!left || !right) return false;
	if (left === right) return true;
	const [shorter, longer] =
		left.length <= right.length ? [left, right] : [right, left];
	return shorter.length >= REVISION_PREFIX && longer.startsWith(shorter);
}

function verifyExcerpt(events: DeliverEvent[], revision: string): string {
	return (
		lastEvent(
			events,
			(event) =>
				event.kind === "VERIFY" &&
				Boolean(event.excerpt) &&
				typeof event.fields.revision === "string" &&
				sameRevision(event.fields.revision, revision),
		)?.excerpt ?? ""
	);
}

function checkHistory(
	name: string,
	sourced: RoundSource[],
): { label: string; value: string }[] {
	const before = sourced.find((source) => source.round === 1)?.before ?? [];
	return [
		{ label: "Before round 1", value: recorded(resultOf(before, name)) },
		...sourced.map((source) => ({
			label: `After round ${source.round}`,
			value: recorded(resultOf(source.after, name)),
		})),
	];
}

export function cellState(
	round: Pick<RepairRound, "before" | "after">,
	check: string,
	pending: boolean,
): CellState {
	const before = resultOf(round.before, check);
	if (before === undefined) return "unrecorded";
	const failedBefore = before !== "pass";
	if (pending) return failedBefore ? "repairing" : "passing";
	const after = resultOf(round.after, check);
	if (after === undefined) return "unrecorded";
	const failedAfter = after !== "pass";
	if (failedBefore) return failedAfter ? "failing" : "fixed";
	return failedAfter ? "broke" : "passing";
}

function failCount(checks: HeadCheck[]): number | null {
	return checks.length
		? checks.filter((check) => check.run.result !== "pass").length
		: null;
}

function money(value: number | null): string {
	return value == null ? NOT_RECORDED : `$${value.toFixed(2)}`;
}

function sumCost(attempts: TaskAttempt[]): number | null {
	const costs = attempts.flatMap((attempt) =>
		attempt.cost_usd == null ? [] : [attempt.cost_usd],
	);
	return costs.length ? costs.reduce((a, b) => a + b, 0) : null;
}

interface RoundSource {
	round: number;
	outcome: string;
	base: string;
	result: string;
	lanes: string[];
	duration: number | null;
	before: HeadCheck[];
	after: HeadCheck[];
}

function sources(
	blueprint: PhaseBlueprint,
	deliver: DeliverResponse | null,
	attempts: TaskAttempt[],
	events: DeliverEvent[],
): RoundSource[] {
	const found = new Map<number, RoundSource>();
	for (const round of blueprint.repair_rounds) {
		found.set(round.round, {
			round: round.round,
			outcome: round.outcome,
			base: round.base_revision,
			result: round.result_revision,
			lanes: [...round.lanes],
			duration: round.duration_s,
			before: round.before,
			after: round.after,
		});
	}
	const extra = new Set<number>();
	for (const event of events) {
		if (
			event.kind === "REPAIR" &&
			typeof event.fields.round === "number" &&
			event.scope === deliver?.phase
		)
			extra.add(event.fields.round);
	}
	for (const attempt of attempts) {
		const round =
			attempt.role === "repair" && /^r(\d+)-.+$/.exec(attempt.task)?.[1];
		if (round) extra.add(Number(round));
	}
	const latest = Math.max(0, ...found.keys(), ...extra);
	const active = isLive(deliver) && deliver?.run?.stage === "repair";
	for (const number of extra) {
		if (found.has(number)) continue;
		const last = lastEvent(
			events,
			(event) =>
				event.kind === "REPAIR" &&
				event.fields.round === number &&
				typeof event.fields.outcome === "string",
		);
		const outcome =
			typeof last?.fields.outcome === "string" ? last.fields.outcome : "";
		found.set(number, {
			round: number,
			outcome: outcome || (active && number === latest ? "running" : "waiting"),
			base: "",
			result: "",
			lanes: [],
			duration: null,
			before: [],
			after: [],
		});
	}
	return [...found.values()].sort((a, b) => a.round - b.round);
}

function stabilizeNode(
	id: string,
	label: string,
	status: string,
	details: GraphDetails,
): GraphNode {
	return {
		id,
		label,
		status,
		signal: status,
		wave: STABILIZE_ID,
		lane: 0,
		index: 0,
		details,
	};
}

export function buildStabilize(
	blueprint: PhaseBlueprint,
	deliver: DeliverResponse | null,
): StabilizeModel {
	const attempts = deliver?.task_attempts ?? [];
	const events = deliver?.event_groups.flatMap((group) => group.events) ?? [];
	const nodes = new Map<string, GraphNode>();
	const sourced = sources(blueprint, deliver, attempts, events);
	const names = [
		...new Set(
			sourced.flatMap((source) =>
				[...source.before, ...source.after].map((check) => check.name),
			),
		),
	];

	const rounds: RoundView[] = [];
	const states = new Map<number, Map<string, CellState>>();
	for (const source of sourced) {
		const number = source.round;
		const pending =
			!source.result && ["", "running", "waiting"].includes(source.outcome);
		const map = new Map(
			names.map((name) => [name, cellState(source, name, pending)] as const),
		);
		states.set(number, map);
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
		const prefix = `r${number}-`;
		const laneJobs = attempts.filter(
			(attempt) => attempt.role === "repair" && attempt.task.startsWith(prefix),
		);
		const laneNames = new Set([
			...source.lanes,
			...roundEvents.flatMap((event) => strings(event.fields.lanes)),
			...laneJobs.map((attempt) => attempt.task.slice(prefix.length)),
		]);
		const lanes: RoundLane[] = [];
		for (const lane of laneNames) {
			const scope = `${prefix}${lane}`;
			const jobs = laneJobs.filter((attempt) => attempt.task === scope);
			const attempt = newest(jobs);
			const status = !attempt && !pending ? "recorded" : attemptStatus(attempt);
			const id = laneId(number, lane);
			const cost = sumCost(jobs);
			const duration = attempt?.duration_s;
			const durationText =
				duration != null
					? formatDuration(duration)
					: attempt?.running
						? "running"
						: NOT_RECORDED;
			const costText = money(cost);
			nodes.set(
				id,
				stabilizeNode(id, lane, status, {
					subject: `Repair lane in round ${number}`,
					runner: attempt?.runner,
					duration: durationText,
					cost: costText,
					evidence: {
						attempts: jobs,
						checks: [],
						events: events.filter((event) => event.scope === scope),
					},
				}),
			);
			lanes.push({
				id,
				name: lane,
				model:
					formatModelName(attempt?.model || attempt?.runner || "") ||
					NOT_RECORDED,
				status,
				duration: durationText,
				cost: costText,
			});
		}
		for (const name of names) {
			const state = map.get(name) ?? "unrecorded";
			const run = source.after.find((check) => check.name === name)?.run;
			const id = checkId(number, name);
			nodes.set(
				id,
				stabilizeNode(id, name, CELL_LABEL[state].toLowerCase(), {
					subject: `Check in round ${number}`,
					facts: [
						{ label: "Check", value: name },
						{ label: "Round", value: String(number) },
						{ label: "State", value: CELL_LABEL[state] },
						{ label: "Result", value: recorded(run?.result) },
						{ label: "Method", value: recorded(run?.method) },
						{ label: "Revision", value: recorded(run?.revision) },
						{ label: "Recorded time", value: recorded(run?.recorded_at) },
					],
					excerpt: verifyExcerpt(events, run?.revision || source.result),
					history: checkHistory(name, sourced),
					evidence: { attempts: [], checks: [], events: [] },
				}),
			);
		}
		const outcome =
			source.outcome ||
			(typeof last?.fields.outcome === "string" ? last.fields.outcome : "") ||
			"waiting";
		rounds.push({
			round: number,
			outcome,
			running: pending && outcome === "running",
			startFailing: failCount(source.before),
			endFailing: pending ? null : failCount(source.after),
			duration:
				source.duration != null
					? formatDuration(source.duration)
					: NOT_RECORDED,
			cost: money(sumCost(laneJobs)),
			base: shortRevision(source.base),
			result: shortRevision(source.result),
			note:
				outcome === "stalled" || outcome === "contract-contradiction"
					? last?.excerpt || last?.summary || ""
					: "",
			groups: GROUPS.flatMap(({ state, label }) => {
				const checks = names.filter((name) => map.get(name) === state);
				return checks.length ? [{ state, label, checks }] : [];
			}),
			lanes,
		});
	}

	const latest = rounds.at(-1);
	const failing = latest
		? latest.endFailing === null
			? latest.startFailing
			: latest.endFailing
		: failCount(blueprint.checks);
	const total = sumCost(
		attempts.filter((attempt) => attempt.role === "repair"),
	);
	return {
		rounds,
		rows: names.map((check) => ({
			check,
			cells: rounds.map(({ round }) => ({
				round,
				state: states.get(round)?.get(check) ?? "unrecorded",
			})),
		})),
		initial: blueprint.checks.map(({ name, run }) => ({
			name,
			result: run.result,
		})),
		failing,
		cost: total != null ? money(total) : "",
		nodes,
	};
}

export function summaryNode(model: StabilizeModel): GraphNode {
	const latest = model.rounds.at(-1);
	const marks: RoundMark[] = model.rounds.map(({ round, outcome }) => ({
		round,
		outcome,
	}));
	const status = latest
		? latest.running
			? "running"
			: latest.outcome
		: "waiting";
	const headline = latest
		? `Round ${latest.round} ${latest.running ? "running" : latest.outcome.replaceAll("-", " ")}`
		: "No repair rounds";
	return {
		id: STABILIZE_ID,
		label: "Stabilize",
		status,
		signal: status,
		wave: STABILIZE_ID,
		lane: 0,
		index: 0,
		details: {
			marks,
			headline,
			failing:
				model.failing == null
					? undefined
					: `${model.failing} ${model.failing === 1 ? "check" : "checks"} failing`,
			cost: model.cost || undefined,
		},
	};
}
