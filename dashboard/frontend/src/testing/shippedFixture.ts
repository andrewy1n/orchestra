import type { ShippedChange, ShippedPhase } from "../api-types";
import { localTime } from "./runsFixture";

export function shippedPhase(
	partial: Partial<ShippedPhase> = {},
): ShippedPhase {
	return {
		subject: "save-filters",
		title: "Save the filters",
		effort: "saved-filters",
		tasks_done: 5,
		requirements_proven: 3,
		requirements_total: 3,
		...partial,
	};
}

export function shippedChange(
	partial: Partial<ShippedChange> = {},
): ShippedChange {
	const number = partial.number ?? 1;
	return {
		number,
		url: `https://github.com/o/r/pull/${number}`,
		title: "remember the last filter",
		kind: "feature",
		scope: "dashboard",
		merged_at: localTime(7, 12),
		additions: 120,
		deletions: 14,
		phase: null,
		...partial,
	};
}
