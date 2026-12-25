import type { TaskRow } from "./api-types";
import type { EffortView } from "./types";

/** The first open effort, else the first finished effort that needs you. */
export function defaultEffort(efforts: EffortView[]): EffortView | null {
	return (
		efforts.find((view) => !view.finished) ??
		efforts.find((view) => view.needs_you.length > 0) ??
		null
	);
}

/** Default phase: first in_progress, else first planned by ordinal, else null (all). */
export function defaultPhase(effort: EffortView): string | null {
	if (!effort.phases.length) return null;
	const inProgress = effort.phases.filter((p) => p.state === "in_progress");
	if (inProgress.length) return inProgress[0]!.subject;
	const planned = effort.phases
		.filter((p) => p.state === "planned")
		.slice()
		.sort((a, b) => a.ordinal - b.ordinal);
	if (planned.length) return planned[0]!.subject;
	return null;
}

/**
 * Resolve the phase filter. `pinned` is `"all"`, a phase subject, or `null`
 * (follow the default phase).
 */
export function resolvedPhase(
	effort: EffortView,
	pinned: string | null,
): string | null {
	if (pinned === "all") return null;
	if (pinned && effort.phases.some((p) => p.subject === pinned)) return pinned;
	return defaultPhase(effort);
}

/** Tasks limited to one phase, or every task when `phaseSubject` is null. */
export function scopedTasks(
	effort: EffortView,
	phaseSubject: string | null,
): TaskRow[] {
	return effort.tasks.filter(
		(task) => phaseSubject === null || task.phase === phaseSubject,
	);
}
