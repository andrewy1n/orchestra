import type {
	PhaseBlueprint,
	PhaseDetail,
	PhaseResponse,
	Progress,
	PullRequest,
	TaskRow,
} from "../api-types";

export const STAGE_IDS = [
	"plan",
	"build",
	"verify",
	"land",
	"merge",
	"close",
] as const;

export function stagesAt(
	current: (typeof STAGE_IDS)[number] | "done",
	blocked = false,
): Progress["stages"] {
	const at = current === "done" ? STAGE_IDS.length : STAGE_IDS.indexOf(current);
	return STAGE_IDS.map((id, index) => ({
		id,
		state:
			index < at
				? "done"
				: index === at
					? blocked
						? "blocked"
						: "current"
					: "pending",
	}));
}

export function pullRequest(
	state: PullRequest["state"],
	number = 170,
): PullRequest {
	return {
		merged_at: null,
		number,
		state,
		url: `https://example.test/${number}`,
	};
}

export function blueprint(
	overrides: Partial<PhaseBlueprint> = {},
): PhaseBlueprint {
	return {
		artifact_pins: [],
		artifacts: [],
		checks: [],
		checks_revision: null,
		diagrams: [],
		implementation_plan: "",
		non_goals: "",
		outcome: null,
		repair_rounds: [],
		requirements: [],
		waves: [],
		...overrides,
	};
}

export function progress(overrides: Partial<Progress> = {}): Progress {
	return {
		available: true,
		blockers: { items: [], more: 0, shown: [], text: "" },
		current: "build",
		pull_request: null,
		reason: "",
		repairs: null,
		requirements: { label: "", proven: 0, total: 0 },
		stages: stagesAt("build"),
		tasks: {
			done: 0,
			label: "",
			remaining: 0,
			running: 0,
			total: 0,
			wave: null,
		},
		weight: "",
		...overrides,
	};
}

export function phaseDetail(overrides: Partial<PhaseDetail> = {}): PhaseDetail {
	return {
		awaiting_signoff: false,
		blueprint: blueprint(),
		body: "",
		constraints: [],
		decisions: [],
		design_body: "",
		effort: "dashboard",
		evidence: null,
		milestone: "",
		milestone_title: "",
		proof: null,
		spec_body: "",
		state: "in_progress",
		structured: true,
		subject: "phase-overview",
		tasks: [],
		title: "Phase overview UI",
		...overrides,
	};
}

export function phaseResponse(
	detail: Partial<PhaseDetail> = {},
	progressOverrides: Partial<Progress> | null = {},
): PhaseResponse {
	return {
		detail: phaseDetail(detail),
		progress: progressOverrides === null ? null : progress(progressOverrides),
	};
}

export function taskRow(
	subject: string,
	overrides: Partial<TaskRow> = {},
): TaskRow {
	return {
		assignee: "",
		attempts: 0,
		cost_usd: null,
		depends_on: [],
		dropped: [],
		estimate_minutes: null,
		executor: "",
		id: `task-${subject}`,
		job_duration_s: null,
		last_record_at: null,
		model: "",
		needs: [],
		phase: "phase-overview",
		policy: "",
		pool: [],
		profile: "",
		requirements: [],
		retry_budget: 2,
		runner: "",
		running_since: null,
		size: "",
		status: "waiting",
		subject,
		tier_moves: [],
		title: subject,
		tokens_total: null,
		touches: [],
		waits_on: [],
		wave: 1,
		write_root: "",
		...overrides,
	};
}
