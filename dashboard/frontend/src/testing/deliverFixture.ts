import type { DeliverResponse } from "../api-types";

export function deliver(
	run: Partial<NonNullable<DeliverResponse["run"]>> | null,
	totals: Partial<DeliverResponse["totals"]> = {},
): DeliverResponse {
	return {
		phase: "phase-overview",
		event_groups: [],
		role_costs: [],
		runners: { runners: [], tiers: [] },
		task_attempts: [],
		totals: {
			cost_usd: 1.84,
			elapsed_s: 862,
			tokens_total: 2_100_000,
			verify_rounds: 0,
			wait_s: 0,
			...totals,
		},
		run: run && {
			blocker: null,
			flags: { exclude: [], prefer: ["codex-std"], runner: null },
			phase: "phase-overview",
			pid: 48219,
			stage: "wave 2",
			started_at: "2026-01-01T00:00:00Z",
			status: "running",
			updated_at: "2026-01-01T00:00:00Z",
			waiting_reason: null,
			waiting_until: null,
			...run,
		},
	} as DeliverResponse;
}

export function taskAttempt(
	overrides: Partial<DeliverResponse["task_attempts"][number]>,
): DeliverResponse["task_attempts"][number] {
	return {
		at: "2026-01-01T00:00:00Z",
		cost_usd: null,
		dropped: [],
		duration_s: null,
		error_kind: "none",
		job_id: null,
		members: [],
		model: "",
		policy: "",
		pool: [],
		prompt_file: null,
		role: "build",
		runner: "",
		running: false,
		status: "ok",
		task: "",
		tier_moves: [],
		tokens_total: null,
		transcript_file: null,
		...overrides,
	};
}
