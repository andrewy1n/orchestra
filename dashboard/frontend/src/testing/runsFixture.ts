import type {
	RunJob,
	RunnerStatus,
	RunPhase,
	RunRow,
	RunsResponse,
} from "../api-types";

export const RUNS_NOW = new Date(2026, 0, 7, 20, 0).getTime();

/** An ISO time on a January day in local time. */
export function localTime(day: number, hour: number, minute = 0): string {
	return new Date(2026, 0, day, hour, minute).toISOString();
}

export function runJob(partial: Partial<RunJob> = {}): RunJob {
	return {
		role: "build",
		name: "save-filters-build",
		runner: "sol",
		model: "gpt-5.5",
		started_at: localTime(6, 9),
		duration_s: 1200,
		tokens_total: 1_000_000,
		error_kind: "none",
		...partial,
	};
}

export function runRow(partial: Partial<RunRow> = {}): RunRow {
	return {
		phase: "save-filters",
		run_id: "run-1",
		started_at: localTime(6, 9),
		ended_at: localTime(6, 10),
		outcome: "stopped",
		cause: "Repair stopped",
		detail: "repair stopped after 3 rounds",
		tasks_merged: 0,
		jobs: [],
		next_run_at: null,
		...partial,
	};
}

export function runPhase(partial: Partial<RunPhase> = {}): RunPhase {
	return {
		subject: "save-filters",
		title: "Save the filters",
		effort: "saved-filters",
		state: "stopped",
		stage: "",
		prompt: "Fix the cause. Then run `deliver save-filters`.",
		merged_at: null,
		runs: 2,
		stops_in_a_row: 2,
		ended_runs_s: 7200,
		tokens_total: 2_000_000,
		tasks_done: 1,
		tasks_total: 3,
		...partial,
	};
}

export function runsResponse(
	runs: RunRow[],
	phases: RunPhase[] = [runPhase()],
	older = 0,
): RunsResponse {
	return { since: localTime(1, 0), older, phases, runs };
}

export function runnerStatus(
	partial: Partial<RunnerStatus> = {},
): RunnerStatus {
	return {
		name: "sol",
		model: "gpt-5.5",
		state: "idle",
		phase: null,
		role: null,
		task: null,
		fault_streak: 0,
		cooldown_end: null,
		quota_used: 0,
		quota_max: null,
		quota_reset: null,
		...partial,
	};
}
