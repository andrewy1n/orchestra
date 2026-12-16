import type {
	EffortSummary,
	PhaseSummary,
	SnapshotResponse,
} from "./api-types";

export type EffortView = EffortSummary;
export type PhaseRow = PhaseSummary;
export type Snapshot = SnapshotResponse;

export type DeepPartial<T> = T extends readonly (infer U)[]
	? DeepPartial<U>[]
	: T extends object
		? { [K in keyof T]?: DeepPartial<T[K]> }
		: T;
