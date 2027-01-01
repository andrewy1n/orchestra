import type { PhaseOutcome, PhaseResponse, Progress } from "./api-types";
import {
	firstParagraph,
	listItems,
	markdownSection,
	type SplitText,
	splitSentence,
} from "./lib/screens/phase/sentences";

export const PHASE_TABS = ["build", "review", "contract", "plan"] as const;
export type PhaseTab = (typeof PHASE_TABS)[number];

export const PHASE_TAB_LABELS: Record<PhaseTab, string> = {
	build: "Overview",
	review: "Review",
	contract: "Contract",
	plan: "Plan",
};

const RETIRED_TABS: Readonly<Record<string, PhaseTab>> = { proof: "review" };

export const STAGE_LABELS: Record<string, string> = {
	plan: "Plan",
	build: "Build",
	verify: "Verify",
	land: "Land",
	merge: "Merge",
	close: "Close",
};

export type StageState = "done" | "current" | "pending" | "blocked" | "unknown";

export interface StepView {
	id: string;
	label: string;
	state: StageState;
}

export type PrTone = "ok" | "warn" | "bad" | "merged" | "dim";

export interface PrBadge {
	label: string;
	tone: PrTone;
	url: string;
}

export interface OutcomeView {
	landed: string;
	deviations: SplitText[];
	deferred: SplitText[];
}

export interface BlockersView {
	title: string;
	items: string[];
}

export interface PhaseChromeModel {
	title: string;
	lead: string;
	state: string;
	stateTone: "ok" | "now" | "merged" | "";
	steps: StepView[];
	current: string;
	next: string;
	pr: PrBadge;
	blockers: BlockersView | null;
	done: boolean;
	outcome: OutcomeView | null;
}

export const NO_PR_LABEL = "No pull request yet";

const STAGE_STATES: ReadonlySet<string> = new Set([
	"done",
	"current",
	"pending",
	"blocked",
	"unknown",
]);

function stageState(value: string): StageState {
	if (!STAGE_STATES.has(value))
		throw new Error(`Unknown stage state: ${value}`);
	return value as StageState;
}

export function isPhaseDone(payload: PhaseResponse): boolean {
	return payload.detail.state === "done";
}

const BUILT_STAGES: ReadonlySet<string> = new Set([
	"build",
	"verify",
	"land",
	"merge",
	"close",
]);

export function defaultPhaseTab(current: string, phaseDone: boolean): PhaseTab {
	return phaseDone || BUILT_STAGES.has(current) ? "build" : "contract";
}

export function resolvePhaseTab(
	urlTab: string | undefined,
	current: string,
	phaseDone: boolean,
): PhaseTab {
	const wanted =
		urlTab !== undefined && Object.hasOwn(RETIRED_TABS, urlTab)
			? RETIRED_TABS[urlTab]
			: urlTab;
	const found = PHASE_TABS.find((tab) => tab === wanted);
	return found ?? defaultPhaseTab(current, phaseDone);
}

export function payloadPhaseTab(
	payload: PhaseResponse,
	urlTab: string | undefined,
): PhaseTab {
	return resolvePhaseTab(
		urlTab,
		payload.progress?.current ?? "",
		isPhaseDone(payload),
	);
}

export function prBadge(progress: Progress | null | undefined): PrBadge {
	const pr = progress?.pull_request;
	if (!pr) return { label: NO_PR_LABEL, tone: "dim", url: "" };
	const label = (name: string) => `${name} #${pr.number}`;
	if (pr.state === "draft")
		return { label: label("Draft"), tone: "warn", url: pr.url };
	if (pr.state === "open")
		return { label: label("Open"), tone: "ok", url: pr.url };
	if (pr.state === "merged")
		return { label: `⇄ ${label("Merged")}`, tone: "merged", url: pr.url };
	if (pr.state === "closed")
		return { label: label("Closed"), tone: "bad", url: pr.url };
	if (pr.state === "unknown")
		return { label: `PR #${pr.number}`, tone: "dim", url: pr.url };
	throw new Error(`Unknown pull request state: ${String(pr.state)}`);
}

function nextLine(
	progress: Progress | null | undefined,
	phaseDone: boolean,
	blocked: boolean,
	draft: boolean,
): string {
	if (phaseDone) return "Closed. Nothing to do.";
	if (blocked || draft) return "Fix the blockers. Then run deliver again.";
	switch (progress?.current) {
		case "plan":
			return "Read the plan. Then run deliver.";
		case "build":
			return "Wait for the build to finish.";
		case "verify":
			return "Wait for verification to finish.";
		case "land":
			return "Wait for the pull request.";
		case "merge":
			return "Review and merge the pull request.";
		case "close":
			return "Run close.";
		default:
			return progress?.reason || "Progress is unavailable.";
	}
}

function notes(body: string): SplitText[] {
	return listItems(body).map(splitSentence);
}

export function outcomeView(outcome: PhaseOutcome | null): OutcomeView | null {
	if (!outcome) return null;
	return {
		landed: outcome.landed,
		deviations: notes(outcome.deviations),
		deferred: notes(outcome.deferred),
	};
}

export function buildPhaseChrome(payload: PhaseResponse): PhaseChromeModel {
	const { detail, progress } = payload;
	const phaseDone = isPhaseDone(payload);
	const steps: StepView[] = (progress?.stages ?? []).map((stage) => ({
		id: stage.id,
		label: STAGE_LABELS[stage.id] ?? stage.id,
		state: stageState(stage.state),
	}));
	const blocked = steps.some((step) => step.state === "blocked");
	const pr = prBadge(progress);
	const draft = progress?.pull_request?.state === "draft";
	const items = progress?.blockers.items ?? [];
	const blockers: BlockersView | null =
		draft || (blocked && items.length > 0)
			? { title: draft ? "Draft PR blockers" : "Blockers", items }
			: null;
	const readyToClose =
		!phaseDone &&
		(progress?.current === "close" ||
			progress?.pull_request?.state === "merged");
	return {
		title: detail.title || detail.subject,
		lead: splitSentence(firstParagraph(markdownSection(detail.body, "Problem")))
			.head,
		state: readyToClose ? "ready to close" : detail.state.replace(/_/g, " "),
		stateTone: phaseDone
			? "ok"
			: readyToClose
				? "merged"
				: detail.state === "in_progress"
					? "now"
					: "",
		steps,
		current: progress?.current ?? "",
		next: nextLine(progress, phaseDone, blocked, draft),
		pr,
		blockers,
		done: phaseDone,
		outcome: phaseDone ? outcomeView(detail.blueprint?.outcome ?? null) : null,
	};
}
