import Microscope from "@lucide/svelte/icons/microscope";
import PencilLine from "@lucide/svelte/icons/pencil-line";
import type {
	AreasResponse,
	ArtifactLibraryResponse,
	HubItem,
	HubResponse,
	IdeaDetail,
	NeedsYouItem,
	PhaseResponse,
	PhaseReviewResponse,
	PhaseSummary,
	ProductResponse,
	Progress,
	RepairDetail,
	RunPhase,
	RunRow,
	RunsResponse,
	ShippedChange,
	ShippedResponse,
	TaskRow,
} from "../../../api-types";
import type { MilestoneGroup } from "../../../milestones";
import type { EffortView } from "../../../types";
import type { Siblings } from "../../state/siblings";
import type { ListGroup } from "../itemList";

const NAME = "A title of the usual length";
const SHORT = "A shorter title";
const SENTENCE =
	"One sentence that says what this item is about in a few words.";
const STAGES = ["plan", "build", "verify", "land", "merge", "close"];

function ago(hours: number): string {
	return new Date(Date.now() - hours * 3_600_000).toISOString();
}

const need: NeedsYouItem = {
	effort: "sample-effort",
	href: "#/",
	id: "sample-need",
	kind: "blueprint-review",
	phase: "sample-phase-3",
	prompt: "sample",
	text: SENTENCE,
	title: "Review the blueprint for this phase",
	updated_at: ago(3),
};

const progress: Progress = {
	available: true,
	blockers: { items: [], more: 0, shown: [], text: "" },
	current: "build",
	reason: "",
	repairs: null,
	requirements: { label: "1 of 2 requirements proven", proven: 1, total: 2 },
	stages: STAGES.map((id, index) => ({
		id,
		state: index === 0 ? "done" : index === 1 ? "current" : "pending",
	})),
	tasks: {
		done: 1,
		label: "1 of 3 tasks done",
		remaining: 1,
		running: 1,
		total: 3,
		wave: 2,
	},
	weight: "full",
};

function hubItem(subject: string, title: string): HubItem {
	return {
		area: "sample-area",
		area_title: "Area name",
		effort: "sample-effort",
		effort_kind: "deliver",
		href: `#/phase/sample-effort/${subject}`,
		kind: "phase",
		preview: {
			goal: SENTENCE,
			phases_done: 1,
			phases_total: 3,
			problem: "",
			requirements: [],
			tasks: [],
		},
		progress,
		reason: "Ready to build",
		running: false,
		step: "build",
		subject,
		title,
		updated_at: ago(2),
	};
}

export const hubSample: HubResponse = {
	active_phases: [
		hubItem("sample-phase-1", NAME),
		hubItem("sample-phase-2", SHORT),
	],
	generated_at: ago(0),
	milestone_deliveries: [],
	needs_you: [need],
	planned_milestones: [
		{
			effort: "sample-effort",
			goal: SENTENCE,
			phases: [],
			slug: "sample-planned",
			title: SHORT,
			updated_at: ago(30),
		},
	],
	sync_error: "",
	work_next: [],
};

function phaseRow(index: number, state: string, title: string): PhaseSummary {
	return {
		awaiting_signoff: false,
		done: state === "done" ? 3 : 1,
		elapsed_minutes: null,
		id: `sample-phase-${index}`,
		in_progress: [],
		milestone: "sample-milestone",
		milestone_title: "A milestone title",
		ordinal: index,
		pull_request: null,
		release_ready: state === "done",
		requirements: null,
		sitting: "",
		stage: "",
		state,
		subject: `sample-phase-${index}`,
		suite: "",
		title,
		total: 3,
		unset_estimates: 0,
		verified: null,
	};
}

function taskRow(phase: string, index: number, status: string): TaskRow {
	return {
		assignee: "",
		attempts: 0,
		cost_usd: null,
		depends_on: [],
		dropped: [],
		estimate_minutes: null,
		executor: "",
		id: `${phase}-${index}`,
		job_duration_s: null,
		last_record_at: null,
		model: "",
		needs: [],
		phase,
		policy: "",
		pool: [],
		profile: "",
		requirements: [],
		retry_budget: 0,
		runner: "",
		running_since: null,
		size: "",
		status,
		subject: `${phase}-${index}`,
		tier_moves: [],
		title: SHORT,
		tokens_total: null,
		touches: [],
		waits_on: [],
		wave: index,
		write_root: "",
	};
}

export const effortSample: EffortView = {
	area: "sample-area",
	backlog: [],
	dormant: false,
	effort: "sample-effort",
	finished: false,
	goal: SENTENCE,
	kind: "deliver",
	milestones: [
		{
			done: 1,
			exit_criteria: [],
			goal: SENTENCE,
			id: "sample-milestone",
			ordinal: 1,
			phases: [],
			state: "in_progress",
			subject: "sample-milestone",
			title: "A milestone title",
			total: 3,
		},
	],
	needs_you: [need],
	origin_ideas: [],
	phases: [
		phaseRow(1, "done", NAME),
		phaseRow(2, "in_progress", SHORT),
		phaseRow(3, "planned", NAME),
	],
	release_ready: false,
	tasks: ["sample-phase-1", "sample-phase-2", "sample-phase-3"].flatMap(
		(phase) => [
			taskRow(phase, 1, "done"),
			taskRow(phase, 2, "running"),
			taskRow(phase, 3, "ready"),
		],
	),
};

export const milestoneSample: { effort: EffortView; group: MilestoneGroup } = {
	effort: effortSample,
	group: {
		key: "sample-milestone",
		title: "A milestone title",
		milestone: effortSample.milestones[0] ?? null,
		phases: effortSample.phases,
	},
};

function area(subject: string, title: string): AreasResponse[number] {
	return {
		icon: "",
		ideas: [],
		open_count: 0,
		scope: SENTENCE,
		subject,
		title,
	};
}

export const areasSample: AreasResponse = [
	area("sample-area", "Area name"),
	area("sample-area-2", "Another area"),
	area("sample-area-3", "Area"),
];

export const productSample: ProductResponse = {
	capabilities: [
		{
			description: SENTENCE,
			status: "current",
			subject: "sample-capability",
			title: SHORT,
		},
	],
	goals: [],
	statement: { audience: SENTENCE, purpose: `${SENTENCE} ${SENTENCE}` },
};

function runPhase(subject: string, title: string): RunPhase {
	return {
		effort: "sample-effort",
		ended_runs_s: 5400,
		merged_at: null,
		prompt: "sample",
		runs: 3,
		stage: "build",
		state: "stopped",
		stops_in_a_row: 1,
		subject,
		tasks_done: 2,
		tasks_total: 5,
		title,
		tokens_total: 420_000,
	};
}

function runRow(index: number, phase: string, startedHoursAgo: number): RunRow {
	return {
		cause: "",
		detail: SENTENCE,
		ended_at: ago(startedHoursAgo - 1.5),
		jobs: [],
		next_run_at: null,
		outcome: index % 2 ? "stopped" : "ready",
		phase,
		run_id: `sample-run-${index}`,
		started_at: ago(startedHoursAgo),
		tasks_merged: 1,
	};
}

export const runsSample: RunsResponse = {
	older: 0,
	phases: [runPhase("sample-phase-1", NAME), runPhase("sample-phase-2", SHORT)],
	runs: [
		runRow(1, "sample-phase-1", 3),
		runRow(2, "sample-phase-2", 8),
		runRow(3, "sample-phase-1", 26),
		runRow(4, "sample-phase-2", 30),
	],
	since: ago(168),
};

function change(
	number: number,
	kind: ShippedChange["kind"],
	title: string,
): ShippedChange {
	return {
		additions: 240,
		deletions: 35,
		kind,
		merged_at: ago(number),
		number,
		phase:
			kind === "phase"
				? {
						effort: "sample-effort",
						requirements_proven: 3,
						requirements_total: 3,
						subject: "sample-phase-1",
						tasks_done: 4,
						title: NAME,
					}
				: null,
		scope: "",
		title,
		url: "#/",
	};
}

export const shippedSample: ShippedResponse = {
	changes: [
		change(1, "phase", NAME),
		change(2, "feature", "A change that adds a small feature"),
		change(3, "fix", "A change that fixes one problem"),
		change(26, "feature", "A change that adds another feature"),
		change(27, "fix", "A change that fixes a second problem"),
	],
	state: "available",
};

function listRow(key: string, title: string): ListGroup["rows"][number] {
	return {
		key,
		href: "#/",
		title,
		line: SENTENCE,
		link: null,
		area: "sample-area",
		areaTitle: "Area name",
		recordedAt: ago(48),
	};
}

export const listSample: ListGroup[] = [
	{
		id: "sample-first",
		title: "Group name",
		open: true,
		tone: "now",
		icon: Microscope,
		rows: [listRow("sample-1", NAME), listRow("sample-2", SHORT)],
	},
	{
		id: "sample-second",
		title: "Group",
		open: true,
		tone: "dim",
		icon: PencilLine,
		rows: [listRow("sample-3", SHORT), listRow("sample-4", NAME)],
	},
];

export const ideaSample: IdeaDetail = {
	action: null,
	answer: "",
	area: "sample-area",
	area_title: "Area name",
	areas: [],
	can_dismiss: false,
	can_edit: false,
	dismiss_reasons: [],
	id: "sample-idea",
	labels: [],
	line: SENTENCE,
	missing: [],
	problem: `${SENTENCE} ${SENTENCE}`,
	prompts: { promote_milestone: null, promote_phase: null, research: null },
	question: "",
	question_locked: false,
	recorded_at: ago(72),
	replacement_reasons: [],
	research: [],
	revision: "sample",
	stage: "rough",
	stage_title: "Stage",
	subject: "sample-idea",
	success: SENTENCE,
	title: NAME,
	work: null,
};

export const repairSample: RepairDetail = {
	area: "sample-area",
	area_title: "Area name",
	expected: SENTENCE,
	observed: SENTENCE,
	proof: "regression",
	reason: SENTENCE,
	recorded_at: ago(72),
	repro: { output: SENTENCE, result: "fail", revision: "a1b2c3d4" },
	slug: "sample-repair",
	source: "Source",
	stage: "ready",
	stage_title: "Stage",
	title: NAME,
};

function artifact(
	subject: string,
	title: string,
): ArtifactLibraryResponse[number] {
	return {
		efforts: [],
		ideas: [],
		latest: {
			byte_count: 2048,
			digest: "sample",
			format: "markdown",
			id: subject,
			recorded_at: ago(48),
			title,
		},
		phases: [],
		pinned_by: [],
		revision_count: 2,
		subject,
	};
}

export const librarySample: ArtifactLibraryResponse = [
	artifact("sample-artifact-1", NAME),
	artifact("sample-artifact-2", SHORT),
	artifact("sample-artifact-3", NAME),
	artifact("sample-artifact-4", SHORT),
];

export const siblingsSample: Siblings = {
	label: "Area name",
	position: "Effort 1 of 3",
	groups: [],
	parent: null,
};

export const phaseSample: PhaseResponse = {
	detail: {
		awaiting_signoff: false,
		blueprint: {
			artifact_pins: [],
			artifacts: [],
			checks: [],
			checks_revision: null,
			diagrams: [],
			implementation_plan: "",
			non_goals: SENTENCE,
			outcome: null,
			repair_rounds: [],
			requirements: ["R1", "R2", "R3"].map((id) => ({
				id,
				proof_intent: "test",
				status: null,
				text: SENTENCE,
				work_items: [],
			})),
			waves: [],
		},
		body: `## Problem\n\n${SENTENCE}`,
		constraints: [],
		decisions: [],
		design_body: "",
		effort: "sample-effort",
		evidence: null,
		milestone: "",
		milestone_title: "",
		proof: null,
		spec_body: "",
		state: "in_progress",
		structured: true,
		subject: "sample-phase-1",
		tasks: [],
		title: NAME,
	},
	progress,
};

export const reviewSample: PhaseReviewResponse = {
	demo_state: "no-demo",
	github_state: "available",
	media_state: "no-ui-change",
	request_state: "none",
	review_state: "no-review",
	tour_state: "no-tour",
};
