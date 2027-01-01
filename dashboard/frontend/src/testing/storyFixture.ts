import type {
	ConversationEntry,
	LiveRun,
	StepCheck,
	StoryResponse,
	StoryStep,
} from "../api-types";

export const STORY_NOW = Date.UTC(2026, 0, 1, 12, 0) / 1000;

export function storyStep(partial: Partial<StoryStep> = {}): StoryStep {
	return {
		id: "job-1",
		role: "build",
		title: "Build task-a",
		started_at: STORY_NOW - 300,
		seconds: 120,
		result: "finished",
		model: "claude-sonnet-5-5",
		summary: "",
		transcript_file: "0001-build-task-a.transcript",
		tokens_total: null,
		cost_usd: null,
		policy: "",
		pool: [],
		check_run: null,
		checks: [],
		...partial,
	};
}

export function stepCheck(partial: Partial<StepCheck> = {}): StepCheck {
	return {
		name: "types",
		status: "pass",
		started_at: null,
		queued_s: 0,
		seconds: 10,
		usual_s: null,
		output: "",
		reason: "",
		...partial,
	};
}

export function story(partial: Partial<StoryResponse> = {}): StoryResponse {
	return {
		phase: "phase-overview",
		running: false,
		stage: "",
		waiting_reason: null,
		waiting_until: null,
		cost_usd: null,
		steps: [],
		marks: [],
		...partial,
	};
}

export function liveRun(partial: Partial<LiveRun> = {}): LiveRun {
	return {
		phase: "phase-overview",
		stage: "build",
		started_at: STORY_NOW - 600,
		waiting_reason: null,
		waiting_until: null,
		steps: [],
		...partial,
	};
}

export function conversationEntry(
	partial: Partial<ConversationEntry> = {},
): ConversationEntry {
	return {
		id: "0",
		kind: "say",
		at: null,
		text: "",
		verb: null,
		running: false,
		ended_at: null,
		output: "",
		failed: false,
		exit_code: null,
		added: 0,
		removed: 0,
		verdict: null,
		...partial,
	};
}
