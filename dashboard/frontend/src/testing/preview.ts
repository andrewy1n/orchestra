import type { PhasePreview } from "../api-types";

export function preview(over: Partial<PhasePreview> = {}): PhasePreview {
	return {
		goal: "",
		phases_done: 0,
		phases_total: 1,
		problem: "",
		requirements: [],
		tasks: [],
		...over,
	};
}
