import type { DeliverEvent, TaskAttempt } from "../../../api-types";

export function newest(attempts: TaskAttempt[]): TaskAttempt | undefined {
	return attempts.reduce<TaskAttempt | undefined>(
		(latest, attempt) =>
			!latest || (attempt.at ?? "") >= (latest.at ?? "") ? attempt : latest,
		undefined,
	);
}

export function strings(value: unknown): string[] {
	return Array.isArray(value)
		? value.filter((item): item is string => typeof item === "string")
		: [];
}

export function lastEvent(
	events: DeliverEvent[],
	predicate: (event: DeliverEvent) => boolean,
): DeliverEvent | undefined {
	return events.reduce<DeliverEvent | undefined>(
		(latest, event) =>
			predicate(event) && (!latest || event.at >= latest.at) ? event : latest,
		undefined,
	);
}

export function attemptStatus(attempt: TaskAttempt | undefined): string {
	if (!attempt) return "waiting";
	if (attempt.running) return "running";
	return attempt.status === "ok" ? "done" : attempt.status;
}
