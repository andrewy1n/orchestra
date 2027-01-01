import type {
	RunJob,
	RunnerStatus,
	RunPhase,
	RunRow,
	RunsResponse,
} from "../../../api-types";
import { formatTokens } from "../phase/buildStatus";

export type RunTone = "running" | "finished" | "stopped" | "cancelled";
export type RunFilter = "all" | "stopped" | "finished" | "cancelled";

const HOUR_S = 3600;
const HOUR_PX = 34;
const SIDE_PX = 170;
const MIN_BAR_PX = 3;
const TICK_HOURS = [1, 2, 4, 6, 12, 24, 48];
const TICKS_PER_SIDE = 3;
const NOTED_TOKENS = 50_000;
const AT_ONCE_S = 60;

export interface RunEntry {
	id: string;
	run: RunRow;
	phase: RunPhase | undefined;
	title: string;
	tone: RunTone;
	result: string;
	start: number;
	seconds: number;
	/** Seconds from the end of the run to the next start or the merge. */
	wait: number | null;
	/** The phase still waits for its next start. */
	open: boolean;
}

export function plural(count: number, one: string, many = `${one}s`): string {
	return `${count} ${count === 1 ? one : many}`;
}

export function formatLength(seconds: number): string {
	const minutes = Math.round(Math.max(0, seconds) / 60);
	if (minutes < 1) return "under 1 min";
	const hours = Math.floor(minutes / 60);
	const rest = minutes % 60;
	if (!hours) return `${minutes} min`;
	return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

export function clockTime(at: number): string {
	return new Date(at).toLocaleTimeString("en-GB", {
		hour: "2-digit",
		minute: "2-digit",
	});
}

export function dayLabel(at: number): string {
	return new Date(at).toLocaleDateString("en-US", {
		month: "short",
		day: "numeric",
	});
}

const TONES: Record<RunRow["outcome"], RunTone> = {
	running: "running",
	ready: "finished",
	merged: "finished",
	stopped: "stopped",
	"no-result": "stopped",
	cancelled: "cancelled",
};

const RESULTS: Record<RunRow["outcome"], string> = {
	running: "Running",
	ready: "Ready to merge",
	merged: "Merged",
	stopped: "Stopped",
	"no-result": "No result recorded",
	cancelled: "Cancelled",
};

function waitAfterRun(
	run: RunRow,
	phase: RunPhase | undefined,
	now: number,
): Pick<RunEntry, "wait" | "open"> {
	if (!run.ended_at) return { wait: null, open: false };
	const until = run.next_run_at ?? phase?.merged_at;
	const open =
		!until && (phase?.state === "stopped" || phase?.state === "ready");
	if (!until && !open) return { wait: null, open };
	const end = until ? Date.parse(until) : now;
	return { wait: Math.max(0, (end - Date.parse(run.ended_at)) / 1000), open };
}

/** The runs in the order of the response, newest first. */
export function runEntries(data: RunsResponse, now: number): RunEntry[] {
	const phases = new Map(data.phases.map((phase) => [phase.subject, phase]));
	return data.runs.map((run) => {
		const phase = phases.get(run.phase);
		const start = Date.parse(run.started_at);
		const end = run.ended_at ? Date.parse(run.ended_at) : now;
		return {
			id: `${run.phase}/${run.run_id}`,
			run,
			phase,
			title: phase?.title ?? run.phase,
			tone: TONES[run.outcome],
			result: run.cause || RESULTS[run.outcome],
			start,
			seconds: Math.max(0, (end - start) / 1000),
			...waitAfterRun(run, phase, now),
		};
	});
}

export function countTones(entries: RunEntry[]): Record<RunTone, number> {
	const counts = { running: 0, finished: 0, stopped: 0, cancelled: 0 };
	for (const { tone } of entries) counts[tone] += 1;
	return counts;
}

export function filterRuns(entries: RunEntry[], filter: RunFilter): RunEntry[] {
	return filter === "all"
		? entries
		: entries.filter(({ tone }) => tone === filter);
}

export interface RunDay {
	key: string;
	label: string;
	entries: RunEntry[];
}

/** Consecutive runs of one local day, in the order they arrive. */
export function runDays(entries: RunEntry[]): RunDay[] {
	const days: RunDay[] = [];
	for (const entry of entries) {
		const key = new Date(entry.start).toDateString();
		const last = days.at(-1);
		if (last?.key === key) last.entries.push(entry);
		else days.push({ key, label: dayLabel(entry.start), entries: [entry] });
	}
	return days;
}

export interface FigureBar {
	entry: RunEntry;
	up: boolean;
	top: number;
	length: number;
	text: string;
}

export interface FigureDay {
	key: string;
	label: string;
	finished: number;
	bars: FigureBar[];
}

export interface RunFigure {
	height: number;
	baseline: number;
	ticks: { top: number; label: string }[];
	days: FigureDay[];
}

function goesUp({ tone }: RunEntry): boolean {
	return tone === "finished" || tone === "running";
}

function longestHours(entries: RunEntry[]): number {
	return Math.max(1, ...entries.map(({ seconds }) => seconds / HOUR_S));
}

export function barText(entry: RunEntry): string {
	return `${clockTime(entry.start)}, ${entry.title}: ${entry.result}, ${formatLength(entry.seconds)}`;
}

export function runFigure(entries: RunEntry[]): RunFigure {
	const above = longestHours(entries.filter(goesUp));
	const below = longestHours(entries.filter((entry) => !goesUp(entry)));
	const longest = Math.max(above, below);
	const scale = Math.min(HOUR_PX, SIDE_PX / longest);
	const baseline = Math.round(above * scale) + 4;
	const height = baseline + Math.round(below * scale) + 4;
	const step =
		TICK_HOURS.find((hours) => longest / hours <= TICKS_PER_SIDE) ??
		Math.ceil(longest / TICKS_PER_SIDE);
	const ticksOf = (hours: number, direction: 1 | -1) =>
		Array.from({ length: Math.floor(hours / step) }, (_, index) => ({
			top: Math.round(baseline + direction * (index + 1) * step * scale),
			label: `${(index + 1) * step} h`,
		}));
	return {
		height,
		baseline,
		ticks: [...ticksOf(above, -1).reverse(), ...ticksOf(below, 1)],
		days: runDays([...entries].reverse()).map(
			({ key, label, entries: day }) => ({
				key,
				label,
				finished: day.filter(({ tone }) => tone === "finished").length,
				bars: day.map((entry) => {
					const up = goesUp(entry);
					const length = Math.max(
						MIN_BAR_PX,
						Math.round((entry.seconds / HOUR_S) * scale),
					);
					return {
						entry,
						up,
						length,
						top: up ? baseline - length : baseline + 1,
						text: barText(entry),
					};
				}),
			}),
		),
	};
}

export interface NamedFact {
	name: string;
	value: string;
}

function total(values: number[]): number {
	return values.reduce((sum, value) => sum + value, 0);
}

function waitAfter(entries: RunEntry[], tone: RunTone): number {
	return total(
		entries.filter((entry) => entry.tone === tone).map(({ wait }) => wait ?? 0),
	);
}

export function runFacts(entries: RunEntry[], phases: RunPhase[]): NamedFact[] {
	const jobs = entries.flatMap(({ run }) => run.jobs);
	const ready = waitAfter(
		entries.filter(({ run }) => run.outcome === "ready"),
		"finished",
	);
	const tokens = total(jobs.map((job) => job.tokens_total ?? 0));
	const facts = [
		{
			name: "Phases merged",
			value: String(phases.filter(({ state }) => state === "merged").length),
		},
		{
			name: "Longest run",
			value: formatLength(Math.max(...entries.map(({ seconds }) => seconds))),
		},
		{
			name: "Time running",
			value: formatLength(total(entries.map(({ seconds }) => seconds))),
		},
		{
			name: "Time agents worked",
			value: formatLength(total(jobs.map((job) => job.duration_s ?? 0))),
		},
		{
			name: "Time stopped",
			value: formatLength(waitAfter(entries, "stopped")),
		},
	];
	if (ready >= AT_ONCE_S)
		facts.push({ name: "Time ready to merge", value: formatLength(ready) });
	facts.push({ name: "Tokens recorded", value: formatTokens(tokens) });
	return facts;
}

export interface StopCause {
	label: string;
	count: number;
	wait: string;
	percent: number;
}

function waitText(wait: number, known: boolean, open: boolean): string {
	if (!known) return "No later run";
	if (open) return `${formatLength(wait)} so far`;
	return wait < AT_ONCE_S
		? "Restarted at once"
		: `${formatLength(wait)} until the next start`;
}

export function stopCauses(entries: RunEntry[]): StopCause[] {
	const found = new Map<
		string,
		{ count: number; wait: number; known: boolean; open: boolean }
	>();
	for (const { tone, result, wait, open } of entries) {
		if (tone !== "stopped") continue;
		const cause = found.get(result);
		found.set(result, {
			count: (cause?.count ?? 0) + 1,
			wait: (cause?.wait ?? 0) + (wait ?? 0),
			known: (cause?.known ?? false) || wait !== null,
			open: (cause?.open ?? false) || open,
		});
	}
	const ordered = [...found].sort(
		([, a], [, b]) => b.wait - a.wait || b.count - a.count,
	);
	const longest = Math.max(1, ordered[0]?.[1].wait ?? 0);
	return ordered.map(([label, { count, wait, known, open }]) => ({
		label,
		count,
		wait: waitText(wait, known, open),
		percent: Math.max(1, Math.round((wait / longest) * 100)),
	}));
}

const FAULT_KINDS = ["rate_limit", "auth", "crash", "output"] as const;
const FAULTS: Record<
	(typeof FAULT_KINDS)[number],
	[one: string, many: string]
> = {
	rate_limit: ["rate limit", "rate limits"],
	auth: ["sign-in failure", "sign-in failures"],
	crash: ["crash", "crashes"],
	output: ["unusable answer", "unusable answers"],
};

export function faultLabel(kind: RunJob["error_kind"]): string {
	return kind === "none" ? "" : FAULTS[kind][0];
}

export interface ModelRow {
	model: string;
	jobs: number;
	detail: string;
	limit: string;
}

function limitText(runners: RunnerStatus[]): string {
	const notes = runners.flatMap((runner) => {
		if (runner.cooldown_end !== null)
			return [`Paused until ${clockTime(runner.cooldown_end * 1000)}`];
		if (runner.quota_reset !== null)
			return [`Quota used until ${clockTime(runner.quota_reset * 1000)}`];
		if (runner.quota_max !== null)
			return [`${runner.quota_used} of ${runner.quota_max} quota jobs used`];
		return [];
	});
	return [...new Set(notes)].join(", ");
}

/** The work of each model in the runs, and what limits it now. */
export function modelRows(
	entries: RunEntry[],
	runners: RunnerStatus[],
): ModelRow[] {
	const byModel = new Map<string, RunJob[]>();
	for (const job of entries.flatMap(({ run }) => run.jobs)) {
		const model = job.model || job.runner;
		byModel.set(model, [...(byModel.get(model) ?? []), job]);
	}
	for (const runner of runners) {
		const model = runner.model || runner.name;
		if (!byModel.has(model) && limitText([runner])) byModel.set(model, []);
	}
	return [...byModel]
		.sort(([, a], [, b]) => b.length - a.length)
		.map(([model, jobs]) => {
			const faults = FAULT_KINDS.flatMap((kind) => {
				const count = jobs.filter((job) => job.error_kind === kind).length;
				return count ? [plural(count, ...FAULTS[kind])] : [];
			});
			return {
				model,
				jobs: jobs.length,
				detail: jobs.length
					? [
							formatLength(total(jobs.map((job) => job.duration_s ?? 0))),
							...faults,
						].join(", ")
					: "",
				limit: limitText(
					runners.filter((runner) => (runner.model || runner.name) === model),
				),
			};
		});
}

/** What the agents did in one run, in a few words. */
export function runWork({ run }: RunEntry): string {
	const count = (...roles: string[]) =>
		run.jobs.filter((job) => roles.includes(job.role)).length;
	const parts: string[] = [];
	const builds = count("build", "batch");
	if (run.tasks_merged)
		parts.push(`${plural(run.tasks_merged, "task")} merged`);
	else if (builds) parts.push(plural(builds, "build job"));
	if (count("fix")) parts.push(plural(count("fix"), "fix", "fixes"));
	if (count("repair")) parts.push(plural(count("repair"), "repair"));
	if (count("review")) parts.push(plural(count("review"), "review"));
	const tokens = total(run.jobs.map((job) => job.tokens_total ?? 0));
	if (tokens >= NOTED_TOKENS) parts.push(`${formatTokens(tokens)} tokens`);
	if (parts.length) return parts.join(", ");
	return run.jobs.length ? "Outcome only" : "No agent work";
}

const STAGES: Readonly<Record<string, string>> = {
	build: "Building the tasks",
	verify: "Running the phase checks",
	repair: "Repairing the phase",
	finish: "Finishing the draft",
	ci: "Waiting for CI",
	merge: "Merging",
	"post-merge": "Checking the merged phase",
	close: "Closing the phase",
};

export function stageText(stage: string): string {
	return STAGES[stage] ?? "Running";
}

export function quietText(latest: RunEntry | undefined, now: number): string {
	if (!latest?.run.ended_at) return "Nothing is running.";
	const ended = Date.parse(latest.run.ended_at);
	const verb = {
		running: "ended",
		finished: "finished",
		stopped: "stopped",
		cancelled: "was cancelled",
	}[latest.tone];
	const today = new Date(ended).toDateString() === new Date(now).toDateString();
	return `Nothing is running. The last run ${verb} ${today ? "" : `on ${dayLabel(ended)} `}at ${clockTime(ended)}.`;
}
