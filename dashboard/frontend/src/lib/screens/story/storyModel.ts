import type {
	ConversationEntry,
	ConversationResponse,
	LiveRun,
	StepCheck,
	StoryMark,
	StoryResponse,
	StoryStep,
} from "../../../api-types";
import { ciNote } from "../phase/blockerSummary";
import { stageText } from "../runs/runsModel";

export type Block =
	| { kind: "message"; key: string; entry: ConversationEntry }
	| { kind: "tool"; key: string; entry: ConversationEntry }
	| { kind: "look"; key: string; items: ConversationEntry[] };

/** Add the next part of a transcript. Its ends close tool calls of earlier parts. */
export function addPart(
	entries: readonly ConversationEntry[],
	part: ConversationResponse,
): ConversationEntry[] {
	const ends = new Map(part.ends.map((end) => [end.id, end]));
	const closed = entries.map((entry) => {
		const end = entry.running ? ends.get(entry.id) : undefined;
		if (!end) return entry;
		return {
			...entry,
			running: false,
			ended_at: end.ended_at,
			output: end.output || entry.output,
			failed: end.failed,
			exit_code: end.exit_code,
			added: end.added || entry.added,
			removed: end.removed || entry.removed,
		};
	});
	return [...closed, ...part.entries];
}

export function blocks(entries: readonly ConversationEntry[]): Block[] {
	const found: Block[] = [];
	for (const entry of entries) {
		const key = entry.id;
		if (entry.kind !== "tool") {
			found.push({ kind: "message", key, entry });
			continue;
		}
		if ((entry.verb === "Read" || entry.verb === "Search") && !entry.failed) {
			const last = found.at(-1);
			if (last?.kind === "look") last.items.push(entry);
			else found.push({ kind: "look", key, items: [entry] });
			continue;
		}
		found.push({ kind: "tool", key, entry });
	}
	return found;
}

function count(n: number, one: string, many = `${one}s`): string {
	return `${n} ${n === 1 ? one : many}`;
}

export function lookText(items: readonly ConversationEntry[]): string {
	const files = new Set(
		items.filter((item) => item.verb === "Read").map((item) => item.text),
	).size;
	const searches = items.filter((item) => item.verb === "Search").length;
	return [
		files ? `Read ${count(files, "file")}` : "",
		searches
			? `${files ? "ran" : "Ran"} ${count(searches, "search", "searches")}`
			: "",
	]
		.filter(Boolean)
		.join(", ");
}

export function stepSeconds(step: StoryStep, now: number): number | null {
	return step.result === "running"
		? Math.max(0, now - step.started_at)
		: step.seconds;
}

export function stepResult(step: StoryStep): {
	text: string;
	tone: "now" | "ok" | "bad" | "dim";
} {
	const failed = step.checks.filter(isFailed).length;
	switch (step.result) {
		case "running":
			return { text: "Running", tone: "now" };
		case "passed":
			return { text: "Passed", tone: "ok" };
		case "needs_work":
			return { text: "Needs work", tone: "bad" };
		case "failed":
			return { text: failed ? `${failed} failed` : "Failed", tone: "bad" };
		case "interrupted":
			return { text: "Interrupted", tone: "dim" };
		default:
			return { text: "Finished", tone: "dim" };
	}
}

const ACTIVE = new Set(["waiting", "queued", "running"]);

export function isFailed(check: StepCheck): boolean {
	return check.status === "fail" || check.status === "timeout";
}

export function isDone(check: StepCheck): boolean {
	return !ACTIVE.has(check.status);
}

export function checkWord(check: StepCheck): string {
	switch (check.status) {
		case "pass":
			return "passed";
		case "fail":
			return "failed";
		case "timeout":
			return "timed out";
		case "skip":
			return "skipped";
		case "queued":
			return "waits for the test queue";
		default:
			return check.status;
	}
}

export function checkSeconds(check: StepCheck, now: number): number | null {
	if (check.status === "running" && check.started_at !== null)
		return Math.max(0, now - check.started_at);
	return isDone(check) ? check.seconds : null;
}

/** Seconds until the checks end, or null when a check has no earlier time to compare with. */
export function secondsLeft(
	checks: readonly StepCheck[],
	now: number,
): number | null {
	let left = 0;
	for (const check of checks) {
		if (isDone(check)) continue;
		if (check.usual_s === null) return null;
		left += Math.max(0, check.usual_s - (checkSeconds(check, now) ?? 0));
	}
	return left;
}

export function checksSummary(checks: readonly StepCheck[]): string {
	if (!checks.length) return "The details were not recorded.";
	const failed = checks.filter(isFailed);
	const passed = checks.filter((check) => check.status === "pass").length;
	const skipped = checks.filter((check) => check.status === "skip").length;
	return [
		failed.length
			? `${failed.map((check) => check.name).join(", ")} failed.`
			: "",
		passed ? `${passed} passed.` : "",
		skipped ? `${skipped} skipped.` : "",
	]
		.filter(Boolean)
		.join(" ");
}

export interface StoryItem {
	key: string;
	at: number;
	step: StoryStep | null;
	mark: StoryMark | null;
}

/** Finished steps and marks, newest first. */
export function pastItems(story: StoryResponse): StoryItem[] {
	return [
		...story.steps
			.filter((step) => step.result !== "running")
			.map((step) => ({
				key: step.id,
				at: step.started_at,
				step,
				mark: null,
			})),
		...story.marks.map((mark, index) => ({
			key: `mark-${index}`,
			at: mark.at,
			step: null,
			mark,
		})),
	].sort((a, b) => b.at - a.at);
}

export function costText(story: StoryResponse): string {
	if (story.cost_usd === null) return "";
	const partial = story.steps.some(
		(step) => step.model && step.result !== "running" && step.cost_usd === null,
	);
	const cost = `$${story.cost_usd.toFixed(2)}`;
	if (partial) return `${cost} recorded`;
	return story.running ? `${cost} so far` : cost;
}

/** What a run does when no agent and no check is active. */
export function idleText(
	run: Pick<LiveRun, "stage" | "waiting_reason">,
): string {
	const reason = run.waiting_reason;
	return reason ? (ciNote(reason) ?? reason) : stageText(run.stage);
}
