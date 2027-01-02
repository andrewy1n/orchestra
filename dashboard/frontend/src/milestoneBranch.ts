import type { PullRequest } from "./api-types";

export type StopState = "done" | "now" | "planned";

/** The phase fields a branch drawing needs. */
export interface BranchPhase {
	subject: string;
	title: string;
	ordinal: number;
	state: string;
	pull_request?: Pick<PullRequest, "number" | "state"> | null;
	milestone_title?: string;
}

export interface PhaseStop {
	kind: "phase";
	key: string;
	state: StopState;
	phase: BranchPhase;
	note: string;
}

export interface FoldStop {
	kind: "fold";
	key: "earlier" | "later";
	state: StopState;
	phases: BranchPhase[];
}

export type BranchStop = PhaseStop | FoldStop;

const RANK: Record<StopState, number> = { done: 0, now: 1, planned: 2 };

export function stopState(phase: Pick<BranchPhase, "state">): StopState {
	if (phase.state === "done") return "done";
	return phase.state === "planned" ? "planned" : "now";
}

/** Phases in the order of the work: done, then in progress, then planned. */
export function orderedPhases<T extends Pick<BranchPhase, "state" | "ordinal">>(
	phases: T[],
): T[] {
	return phases.toSorted(
		(a, b) => RANK[stopState(a)] - RANK[stopState(b)] || a.ordinal - b.ordinal,
	);
}

function stopNote(phase: BranchPhase, state: StopState): string {
	if (state === "done") return "";
	if (state === "planned") return "Planned";
	const pull = phase.pull_request;
	if (pull?.state === "open") return `PR #${pull.number} open`;
	const word = phase.state.replaceAll("_", " ");
	return word.charAt(0).toUpperCase() + word.slice(1);
}

function phaseStop(phase: BranchPhase): PhaseStop {
	const state = stopState(phase);
	return {
		kind: "phase",
		key: phase.subject,
		state,
		phase,
		note: stopNote(phase, state),
	};
}

/**
 * At most `limit` stops, with the oldest done and the last open phases folded.
 * `foldDone` folds every done phase when there is open work.
 */
export function branchStops(
	phases: BranchPhase[],
	limit: number,
	foldDone = false,
): BranchStop[] {
	const rows = orderedPhases(phases);
	const done = rows.filter((phase) => stopState(phase) === "done");
	const open = rows.filter((phase) => stopState(phase) !== "done");
	const max = Math.max(3, limit);
	const hideDone = foldDone && open.length > 0 && done.length > 0;
	if (rows.length <= max && !hideDone) return rows.map(phaseStop);
	const room = max - (done.length > 0 ? 1 : 0);
	const tail: BranchStop[] =
		open.length <= room
			? open.map(phaseStop)
			: [
					...open.slice(0, room - 1).map(phaseStop),
					{
						kind: "fold",
						key: "later",
						state: "planned",
						phases: open.slice(room - 1),
					},
				];
	const left = max - tail.length;
	if (!hideDone && done.length <= left)
		return [...done.map(phaseStop), ...tail];
	const shown = hideDone ? 0 : Math.max(0, left - 1);
	const folded = done.slice(0, done.length - shown);
	return [
		{ kind: "fold", key: "earlier", state: "done", phases: folded },
		...done.slice(folded.length).map(phaseStop),
		...tail,
	];
}
