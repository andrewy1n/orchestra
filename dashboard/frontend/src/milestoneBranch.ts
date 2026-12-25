import type { PhaseRow } from "./types";

export type StopState = "done" | "now" | "planned";

export interface PhaseStop {
	kind: "phase";
	key: string;
	state: StopState;
	phase: PhaseRow;
	note: string;
}

export interface FoldStop {
	kind: "fold";
	key: "earlier" | "later";
	state: StopState;
	count: number;
}

export type BranchStop = PhaseStop | FoldStop;

const RANK: Record<StopState, number> = { done: 0, now: 1, planned: 2 };

export function stopState(phase: PhaseRow): StopState {
	if (phase.state === "done") return "done";
	return phase.state === "planned" ? "planned" : "now";
}

/** Phases in the order of the work: done, then in progress, then planned. */
export function orderedPhases(phases: PhaseRow[]): PhaseRow[] {
	return phases.toSorted(
		(a, b) => RANK[stopState(a)] - RANK[stopState(b)] || a.ordinal - b.ordinal,
	);
}

function stopNote(phase: PhaseRow, state: StopState): string {
	if (state === "done") return "";
	if (state === "planned") return "Planned";
	const pull = phase.pull_request;
	if (pull?.state === "open") return `PR #${pull.number} open`;
	const word = phase.state.replaceAll("_", " ");
	return word.charAt(0).toUpperCase() + word.slice(1);
}

function phaseStop(phase: PhaseRow): PhaseStop {
	const state = stopState(phase);
	return {
		kind: "phase",
		key: phase.subject,
		state,
		phase,
		note: stopNote(phase, state),
	};
}

/** At most `limit` stops, with the oldest done and the last open phases folded. */
export function branchStops(phases: PhaseRow[], limit: number): BranchStop[] {
	const stops = orderedPhases(phases).map(phaseStop);
	const max = Math.max(3, limit);
	if (stops.length <= max) return stops;
	const done = stops.filter((stop) => stop.state === "done");
	const open = stops.filter((stop) => stop.state !== "done");
	const room = max - (done.length > 0 ? 1 : 0);
	const tail: BranchStop[] =
		open.length <= room
			? open
			: [
					...open.slice(0, room - 1),
					{
						kind: "fold",
						key: "later",
						state: "planned",
						count: open.length - room + 1,
					},
				];
	const left = max - tail.length;
	if (done.length <= left) return [...done, ...tail];
	const shown = left > 1 ? done.slice(1 - left) : [];
	return [
		{
			kind: "fold",
			key: "earlier",
			state: "done",
			count: done.length - shown.length,
		},
		...shown,
		...tail,
	];
}
