import type {
	HubItem,
	NeedsYouItem,
	PhaseSummary,
	PreviewTask,
	Progress,
} from "../api-types";
import type { ShapeTask } from "../phaseShape";
import { need } from "../testing/need";
import { progress, stagesAt } from "../testing/phaseFixture";
import { preview } from "../testing/preview";

function task(title: string, status: string, wave: number): PreviewTask {
	return {
		attempts: status === "ready" ? 0 : 1,
		model: status === "ready" ? "" : "claude-opus-5-5",
		running_since: null,
		status,
		subject: title.toLowerCase().replaceAll(" ", "-"),
		title,
		wave,
	};
}

const tasks = [
	task("Read the saved filters", "done", 1),
	task("Show the filter menu", "running", 2),
	task("Remember the last filter", "ready", 2),
];

function phase(title: string, over: Partial<HubItem>, at: Progress): HubItem {
	return {
		area: "dashboard",
		area_title: "Dashboard",
		effort: "saved-filters",
		effort_kind: "deliver",
		href: "#/",
		kind: "phase",
		preview: preview({
			goal: "Let people return to the same view.",
			phases_total: 3,
			phases_done: 1,
			problem: "People set the same filters each time they open the page.",
			requirements: [
				{ id: "R1", met: true, text: "The page reads the saved filter." },
				{ id: "R2", met: false, text: "The menu shows each saved filter." },
			],
			tasks,
		}),
		progress: at,
		reason: "Ready to build",
		running: false,
		step: "build",
		subject: title,
		title,
		updated_at: new Date().toISOString(),
		...over,
	};
}

const counts: Partial<Progress> = {
	weight: "full",
	requirements: { label: "1 of 2 requirements proven", proven: 1, total: 2 },
	tasks: {
		done: 1,
		label: "1 of 3 tasks done",
		remaining: 1,
		running: 1,
		total: 3,
		wave: 2,
	},
};

export const phases: { state: string; item: HubItem }[] = [
	{
		state: "Running",
		item: phase(
			"Save the filters",
			{ running: true },
			progress({ ...counts, current: "build", stages: stagesAt("build") }),
		),
	},
	{
		state: "Blocked",
		item: phase(
			"Share a filter",
			{ reason: "Checks failed" },
			progress({
				...counts,
				current: "verify",
				reason: "The type check failed.",
				stages: stagesAt("verify", true),
			}),
		),
	},
	{
		state: "No progress data",
		item: phase(
			"Rename a filter",
			{},
			progress({ available: false, weight: "full" }),
		),
	},
];

function branchPhase(
	title: string,
	ordinal: number,
	state: string,
): PhaseSummary {
	return {
		awaiting_signoff: false,
		done: state === "done" ? 3 : 0,
		elapsed_minutes: null,
		id: title,
		in_progress: [],
		milestone: "saved-filters",
		milestone_title: "Saved filters",
		ordinal,
		pull_request: null,
		release_ready: state === "done",
		requirements: null,
		sitting: "",
		stage: "",
		state,
		subject: title.toLowerCase().replaceAll(" ", "-"),
		suite: "",
		title,
		total: 3,
		unset_estimates: 0,
		verified: null,
	};
}

export const branchPhases: PhaseSummary[] = [
	branchPhase("Read the saved filters", 1, "done"),
	branchPhase("Show the filter menu", 2, "done"),
	branchPhase("Share a filter", 3, "in_progress"),
	branchPhase("Rename a filter", 4, "planned"),
];

export const branchTasks: ShapeTask[] = [
	{ phase: "read-the-saved-filters", status: "done", wave: 1 },
	{ phase: "read-the-saved-filters", status: "done", wave: 2 },
	{ phase: "read-the-saved-filters", status: "done", wave: 2 },
	{ phase: "read-the-saved-filters", status: "done", wave: 3 },
	{ phase: "show-the-filter-menu", status: "done", wave: 1 },
	{ phase: "show-the-filter-menu", status: "done", wave: 1 },
	{ phase: "show-the-filter-menu", status: "done", wave: 1 },
	{ phase: "show-the-filter-menu", status: "done", wave: 2 },
	{ phase: "share-a-filter", status: "done", wave: 1 },
	{ phase: "share-a-filter", status: "running", wave: 2 },
	{ phase: "share-a-filter", status: "ready", wave: 2 },
	{ phase: "share-a-filter", status: "ready", wave: 3 },
];

export const needs: NeedsYouItem[] = [
	{
		...need("saved-filters", "#/", "Unblock draft PR #12: Share a filter"),
		kind: "draft-pr-blockers",
		details: ["The type check failed.", "One review point is open."],
	},
	{
		...need("saved-filters", "#/", "Review the blueprint: Rename a filter"),
		kind: "blueprint-review",
		text: "The plan is ready for review.",
	},
];

export const kinds = ["deliver", "evaluate", "repair"];

export const textSizes = [
	"text-xs",
	"text-sm",
	"text-base",
	"text-xl",
	"text-2xl",
	"text-3xl",
];

export const corners = [
	"corner-small",
	"corner",
	"radius",
	"surface-radius",
	"pill",
];

export const colours = [
	["stage-done", "Done"],
	["stage-now", "In progress"],
	["stage-idle", "Not started"],
	["fail", "Block or failure"],
	["card", "Surface"],
	["surface-band", "Title row"],
	["selected", "Selected tab"],
] as const;
