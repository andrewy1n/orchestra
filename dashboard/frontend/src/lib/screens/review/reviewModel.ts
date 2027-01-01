import { apiUrl } from "../../../api";
import type {
	PhaseReviewResponse,
	ReviewCheck,
	ReviewDiffGroup,
	ReviewMedia,
	ReviewScreen,
} from "../../../api-types";
import { NO_PR_LABEL, type PrBadge } from "../../../phaseChrome";

export type CardTone = "ok" | "run" | "bad" | "done";
export type FactTone = "ok" | "run" | "bad" | "dim" | "done";
export type FactIcon = "ok" | "x" | "run" | "dot" | "merge";
export type ControlKind = "merge" | "enable" | "on";
export type CardKind = "none" | "pending" | "unavailable" | "full";

export interface Fact {
	icon: FactIcon;
	tone: FactTone;
	text: string;
}

export interface MergeControl {
	kind: ControlKind;
	label: string;
	title: string;
	action: "merge" | "cancel";
	head: string;
}

export interface GraphNode {
	at: number;
	label: string;
	note: string;
}

export interface Stat {
	value: string;
	label: string;
}

export interface MergedView {
	sha: string;
	nodes: GraphNode[];
	stats: Stat[];
}

export interface CardModel {
	kind: CardKind;
	tone: CardTone;
	title: string;
	number: number | null;
	url: string;
	facts: Fact[];
	additions: number;
	deletions: number;
	control: MergeControl | null;
	merged: MergedView | null;
	message: string;
}

export const MINUS = "\u2212";
const SHORT_SHA = 7;

export function formatDuration(seconds: number): string {
	const whole = Math.max(0, Math.round(seconds));
	if (whole < 60) return `${whole}s`;
	return `${Math.floor(whole / 60)}m ${whole % 60}s`;
}

export function formatSpan(milliseconds: number): string {
	const minutes = Math.max(0, Math.round(milliseconds / 60_000));
	if (minutes < 1) return "under 1 min";
	if (minutes < 120) return `${minutes} min`;
	const hours = Math.floor(minutes / 60);
	return `${hours} h ${minutes % 60} min`;
}

function plural(count: number, one: string, many = `${one}s`): string {
	return `${count} ${count === 1 ? one : many}`;
}

function sentenceCase(text: string): string {
	return text ? text[0].toUpperCase() + text.slice(1) : text;
}

export interface ChecksView {
	total: number;
	passed: number;
	failed: number;
	pending: number;
	missing: number;
}

export function checksView(checks: readonly ReviewCheck[]): ChecksView {
	const count = (state: ReviewCheck["state"]) =>
		checks.filter((check) => check.state === state).length;
	return {
		total: checks.length,
		passed: count("pass"),
		failed: count("fail"),
		pending: count("pending"),
		missing: count("missing"),
	};
}

export interface DiffTotals {
	files: number;
	additions: number;
	deletions: number;
}

export function diffTotals(diff: readonly ReviewDiffGroup[]): DiffTotals {
	return diff.reduce(
		(sum, group) => ({
			files: sum.files + group.files,
			additions: sum.additions + group.additions,
			deletions: sum.deletions + group.deletions,
		}),
		{ files: 0, additions: 0, deletions: 0 },
	);
}

export interface Finding {
	tag: string;
	blocking: boolean;
	text: string;
	expected: string;
	locations: string[];
	details: string[];
	tone?: "warn" | "bad";
}

export interface FindingsView {
	heading: string;
	problems: number;
	items: Finding[];
}

function reviewerFindings(review: PhaseReviewResponse): FindingsView {
	if (review.review_state === "no-review")
		return { heading: "No review yet", problems: 0, items: [] };
	if (review.review_state === "unavailable" || !review.review)
		return { heading: "Review unavailable", problems: 0, items: [] };
	const { verdict, findings } = review.review;
	const items = findings.map((finding) => ({
		tag: finding.blocking ? "Blocks merge" : sentenceCase(finding.severity),
		blocking: finding.blocking,
		text: finding.observed || finding.expected,
		expected: finding.expected,
		locations: finding.locations ?? [],
		details: [
			finding.expected,
			finding.trigger,
			finding.consequence,
			finding.escape,
			...(finding.locations ?? []),
		].filter(
			(detail): detail is string =>
				Boolean(detail) && detail !== finding.observed,
		),
	}));
	const problems = items.filter((item) => item.blocking).length;
	if (problems > 0)
		return {
			heading: `${plural(problems, "problem")} to fix`,
			problems,
			items,
		};
	if (verdict === "NEEDS_WORK")
		return { heading: "Needs work", problems, items };
	return {
		heading: !items.length
			? review.attention?.length
				? "Review passed"
				: "Passed, nothing to report"
			: items.length === 1
				? "Passed with a note"
				: `Passed with ${items.length} notes`,
		problems,
		items,
	};
}

export function findingsView(review: PhaseReviewResponse): FindingsView {
	const findings = reviewerFindings(review);
	const attention = review.attention ?? [];
	return {
		...findings,
		items: [
			...findings.items,
			...attention.map((item) => ({
				tag: item.tag,
				tone: item.tone,
				blocking: false,
				text: item.summary,
				expected: item.details?.[0] ?? "",
				locations: [],
				details: item.details ?? [],
			})),
		],
	};
}

export function nextScenario(
	index: number,
	count: number,
	key: string,
): number {
	if (count < 2) return index;
	if (key === "ArrowLeft") return (index + count - 1) % count;
	if (key === "ArrowRight") return (index + 1) % count;
	return index;
}

function reviewFact(review: PhaseReviewResponse): Fact | null {
	if (review.review_state === "no-review")
		return { icon: "dot", tone: "dim", text: "No review yet" };
	if (review.review_state === "unavailable" || !review.review)
		return { icon: "dot", tone: "dim", text: "Review unavailable" };
	const head = review.pull_request?.head_sha;
	if (head && review.review.head !== head)
		return { icon: "dot", tone: "run", text: "Review is out of date" };
	const view = reviewerFindings(review);
	if (view.problems > 0)
		return {
			icon: "x",
			tone: "bad",
			text: `${plural(view.problems, "problem")} to fix`,
		};
	if (review.review.verdict === "NEEDS_WORK")
		return { icon: "x", tone: "bad", text: "Review needs work" };
	return { icon: "ok", tone: "ok", text: "Review passed" };
}

function checksFact(view: ChecksView): Fact {
	if (view.total === 0)
		return { icon: "dot", tone: "dim", text: "No checks listed" };
	if (view.passed === view.total)
		return {
			icon: "ok",
			tone: "ok",
			text: `${plural(view.total, "check")} passed`,
		};
	const progress = `${view.passed} of ${plural(view.total, "check")} passed`;
	if (view.failed > 0)
		return {
			icon: "x",
			tone: "bad",
			text: `${progress}, ${view.failed} failed`,
		};
	if (view.pending > 0) return { icon: "run", tone: "run", text: progress };
	if (view.passed === 0)
		return { icon: "dot", tone: "dim", text: "Checks have not started" };
	return { icon: "dot", tone: "dim", text: progress };
}

function controlFor(review: PhaseReviewResponse): MergeControl | null {
	const head = review.pull_request?.head_sha;
	if (
		!head ||
		review.merge_action === null ||
		review.merge_action === undefined
	)
		return null;
	if (review.merge_action === "cancel")
		return {
			kind: "on",
			label: "Auto-merge on",
			title: "Click to turn off",
			action: "cancel",
			head,
		};
	return review.merge_decision?.pending_ci
		? {
				kind: "enable",
				label: "Enable auto-merge",
				title: "Merges as soon as checks and review pass",
				action: "merge",
				head,
			}
		: {
				kind: "merge",
				label: "Merge",
				title: "Squash and merge into main",
				action: "merge",
				head,
			};
}

function timeOf(value: string | null | undefined): number | null {
	if (!value) return null;
	const time = Date.parse(value);
	return Number.isNaN(time) ? null : time;
}

export function screensChanged(media: ReviewMedia | null | undefined): number {
	return (media?.screens ?? []).filter((screen) => screen.state !== "unchanged")
		.length;
}

function nodePositions(count: number): number[] {
	if (count === 1) return [0.45];
	if (count === 2) return [0.3, 0.6];
	return [0.25, 0.45, 0.65];
}

export function mergedView(review: PhaseReviewResponse): MergedView | null {
	const pull = review.pull_request;
	if (pull?.state !== "MERGED") return null;
	const opened = timeOf(pull.created_at);
	const merged = timeOf(pull.merged_at);
	const view = checksView(review.checks ?? []);
	const totals = diffTotals(review.diff ?? []);
	const after = (time: number | null): string | null =>
		opened === null || time === null || time < opened
			? null
			: `after ${formatSpan(time - opened)}`;
	const starts = (review.checks ?? [])
		.map((check) => timeOf(check.started_at))
		.filter((time): time is number => time !== null);
	const ends = (review.checks ?? [])
		.map((check) => timeOf(check.completed_at))
		.filter((time): time is number => time !== null);
	const kept: { label: string; note: string }[] = [
		{ label: "Opened", note: "start" },
	];
	const final = starts.length ? after(Math.min(...starts)) : null;
	if (final) kept.push({ label: "Final commit", note: final });
	const passed =
		view.total > 0 && view.passed === view.total && ends.length
			? after(Math.max(...ends))
			: null;
	if (passed) kept.push({ label: "Checks passed", note: passed });
	const at = nodePositions(kept.length);
	const net = totals.additions - totals.deletions;
	const stats: Stat[] = [];
	if (opened !== null && merged !== null)
		stats.push({
			value: formatSpan(merged - opened),
			label: "from open to merge",
		});
	if (view.total > 0)
		stats.push({
			value: `${view.passed} of ${view.total}`,
			label: view.total === 1 ? "check passed" : "checks passed",
		});
	stats.push({
		value: net < 0 ? `${MINUS}${-net}` : net > 0 ? `+${net}` : "0",
		label: "lines in total",
	});
	const screens = screensChanged(review.media);
	if (review.media)
		stats.push({
			value: String(screens),
			label: screens === 1 ? "screen changed" : "screens changed",
		});
	return {
		sha: (pull.merge_commit ?? "").slice(0, SHORT_SHA),
		nodes: kept.map((mark, index) => ({ ...mark, at: at[index] })),
		stats,
	};
}

export function cardModel(
	review: PhaseReviewResponse | null,
	loadError: string,
	fallback: PrBadge,
): CardModel {
	const base: CardModel = {
		kind: "pending",
		tone: "ok",
		title: fallback.label,
		number: null,
		url: fallback.url,
		facts: [],
		additions: 0,
		deletions: 0,
		control: null,
		merged: null,
		message: "",
	};
	if (loadError)
		return {
			...base,
			kind: "unavailable",
			tone: "run",
			facts: [{ icon: "dot", tone: "dim", text: "Review data is unavailable" }],
			message: loadError,
		};
	if (review === null) return base;
	if (review.github_state === "no-pull-request")
		return {
			...base,
			kind: "none",
			tone: "ok",
			title: NO_PR_LABEL,
			url: "",
		};
	const pull = review.pull_request;
	if (review.github_state !== "available" || !pull)
		return {
			...base,
			kind: review.github_state === "loading" ? "pending" : "unavailable",
			tone: "run",
			facts: [
				{
					icon: "dot",
					tone: "dim",
					text:
						review.github_state === "loading"
							? "Loading GitHub data"
							: "GitHub data is unavailable",
				},
			],
			message: review.github_error ?? "",
		};
	const view = checksView(review.checks ?? []);
	const totals = diffTotals(review.diff ?? []);
	const merged = mergedView(review);
	const decision = review.merge_decision;
	const facts: Fact[] = [];
	let tone: CardTone = "ok";
	if (pull.state === "MERGED") {
		tone = "done";
		facts.push({ icon: "merge", tone: "done", text: "Merged into main" });
		facts.push(checksFact(view));
	} else if (pull.state === "CLOSED") {
		tone = "bad";
		facts.push({ icon: "x", tone: "bad", text: "Closed without a merge" });
		facts.push(checksFact(view));
	} else {
		if (pull.is_draft)
			facts.push({ icon: "dot", tone: "run", text: "Draft pull request" });
		facts.push(checksFact(view));
		const reviewNote = reviewFact(review);
		if (reviewNote) facts.push(reviewNote);
		const problem =
			view.failed > 0 ||
			facts.some((fact) => fact.tone === "bad") ||
			(decision?.decision === "blocked" &&
				!decision.pending_ci &&
				!pull.is_draft);
		tone = problem
			? "bad"
			: pull.is_draft || view.pending > 0 || decision?.pending_ci
				? "run"
				: "ok";
	}
	return {
		kind: "full",
		tone,
		title: pull.title,
		number: pull.number,
		url: pull.url,
		facts,
		additions: totals.additions,
		deletions: totals.deletions,
		control: pull.state === "OPEN" ? controlFor(review) : null,
		merged,
		message: "",
	};
}

export type RowTone = "ok" | "run" | "bad" | "dim" | "done";
export type BarState = "ok" | "run" | "wait" | "fail";

export interface CheckLine {
	name: string;
	state: BarState;
	duration: string;
	text: string;
	url: string;
}

export interface CheckGroup {
	state: BarState;
	label: string;
	items: CheckLine[];
}

export interface ChecksDetail {
	tone: RowTone;
	summary: string;
	meta: string;
	strip: BarState[];
	lines: CheckLine[];
	groups: CheckGroup[];
}

const CHECK_GROUP_ORDER: readonly { state: BarState; label: string }[] = [
	{ state: "fail", label: "Failed" },
	{ state: "run", label: "Running" },
	{ state: "wait", label: "Not started" },
	{ state: "ok", label: "Passed" },
];

const BAR_STATES: Readonly<Record<ReviewCheck["state"], BarState>> = {
	pass: "ok",
	fail: "fail",
	pending: "run",
	missing: "wait",
};

function barText(check: ReviewCheck, state: BarState): string {
	const time =
		check.duration_seconds === null
			? ""
			: formatDuration(check.duration_seconds);
	switch (state) {
		case "ok":
			return time
				? `${check.name}, passed in ${time}`
				: `${check.name}, passed`;
		case "fail":
			return time
				? `${check.name}, failed after ${time}`
				: `${check.name}, failed`;
		case "run":
			return time
				? `${check.name}, running for ${time}`
				: `${check.name}, running`;
		case "wait":
			return `${check.name}, not started`;
	}
}

export function checksDetail(checks: readonly ReviewCheck[]): ChecksDetail {
	const view = checksView(checks);
	const sorted = [...checks].sort(
		(a, b) =>
			(b.duration_seconds ?? -1) - (a.duration_seconds ?? -1) ||
			a.name.localeCompare(b.name),
	);
	const lines = sorted.map((check) => {
		const state = BAR_STATES[check.state];
		return {
			name: check.name,
			state,
			duration:
				check.duration_seconds === null
					? ""
					: formatDuration(check.duration_seconds),
			text: barText(check, state),
			url: check.url,
		};
	});
	const slowest = Math.max(
		0,
		...checks.map((check) => check.duration_seconds ?? 0),
	);
	let tone: RowTone = "dim";
	let summary = "No checks";
	let meta = "";
	if (view.total > 0) {
		if (view.failed > 0) {
			tone = "bad";
			summary = `${view.passed} of ${view.total} passed, ${view.failed} failed`;
			meta = `slowest ${formatDuration(slowest)}`;
		} else if (view.pending > 0) {
			tone = "run";
			summary = `${view.passed} of ${view.total} passed`;
			meta =
				view.missing > 0
					? `${view.pending} running, ${view.missing} not started`
					: `${view.pending} running`;
		} else if (view.passed === view.total) {
			tone = "ok";
			summary = `${view.passed} of ${view.total} passed`;
			meta = `slowest ${formatDuration(slowest)}`;
		} else if (view.passed === 0) {
			tone = "dim";
			summary = "Not started";
			meta = "no check has reported on this head";
		} else {
			tone = "dim";
			summary = `${view.passed} of ${view.total} passed`;
			meta = view.missing > 0 ? `${view.missing} not started` : "";
		}
	}
	const groups = CHECK_GROUP_ORDER.flatMap(({ state, label }) => {
		const items = lines.filter((line) => line.state === state);
		return items.length ? [{ state, label, items }] : [];
	});
	return {
		tone,
		summary,
		meta,
		strip: sorted.map((check) => BAR_STATES[check.state]),
		lines,
		groups,
	};
}

export interface VerdictView {
	label: string;
	tone: RowTone;
	why: string;
}

function joinSentence(parts: string[]): string {
	if (parts.length === 0) return "";
	if (parts.length === 1) return `${parts[0]}.`;
	const head = parts.slice(0, -1).join(", ");
	const tail = parts[parts.length - 1];
	return `${head} and ${tail}.`;
}

export function verdictView(review: PhaseReviewResponse): VerdictView {
	const pull = review.pull_request;
	if (review.github_state !== "available" || !pull)
		return {
			label: "Review unavailable",
			tone: "dim",
			why: review.github_error ?? "",
		};
	const view = checksView(review.checks ?? []);
	const findings = reviewerFindings(review);
	const merged = mergedView(review);
	const change = changeView(review);
	if (pull.state === "MERGED") {
		const parts: string[] = [];
		const span = merged?.stats[0];
		if (span) parts.push(`Merged ${span.value} after it opened`);
		if (merged?.sha) parts.push(`as commit ${merged.sha}`);
		if (view.total > 0)
			parts.push(`after ${view.passed} of ${view.total} checks passed`);
		const why = joinSentence(parts);
		return {
			label: "Merged into main",
			tone: "done",
			why: why
				? `${why[0].toUpperCase()}${why.slice(1)}`
				: "The pull request is merged into main.",
		};
	}
	if (pull.state === "CLOSED")
		return {
			label: "Closed without a merge",
			tone: "bad",
			why: "This pull request was closed before it landed.",
		};
	if (findings.problems > 0)
		return {
			label: `Blocked by ${plural(findings.problems, "problem")} to fix`,
			tone: "bad",
			why: `Fix ${findings.problems === 1 ? "the problem" : "the problems"} under Review, then merge.`,
		};
	if (view.failed > 0)
		return {
			label: `${plural(view.failed, "check")} failed`,
			tone: "bad",
			why: "Open Checks to see which check failed.",
		};
	if (change.note === "Conflicts with main")
		return {
			label: "Blocked by conflicts",
			tone: "bad",
			why: "Resolve the conflicts with main before merging.",
		};
	if (pull.is_draft)
		return {
			label: "Draft pull request",
			tone: "run",
			why: "Mark the pull request ready for review to land it.",
		};
	if (review.review && pull.head_sha && review.review.head !== pull.head_sha)
		return {
			label: "Review is out of date",
			tone: "run",
			why: "The latest review covers an older commit.",
		};
	if (review.review_state === "no-review")
		return {
			label: "No review yet",
			tone: "run",
			why: "The reviewer has not reported on this head.",
		};
	if (review.review_state === "unavailable")
		return {
			label: "Review unavailable",
			tone: "dim",
			why: "The review result cannot be read.",
		};
	if (review.merge_action === "cancel")
		return {
			label: "Auto-merge on",
			tone: "run",
			why: "Merges as soon as the remaining checks and review pass.",
		};
	if (view.pending > 0 || review.merge_decision?.pending_ci)
		return {
			label: "Waiting for checks",
			tone: "run",
			why: `${view.passed} of ${plural(view.total, "check")} passed, ${view.pending} still running.`,
		};
	const parts = [
		`${view.passed} of ${plural(view.total, "check")} passed`,
		review.attention?.length && !findings.items.length
			? "review passed"
			: findings.items.length
				? `review passed with ${plural(findings.items.length, "note")}`
				: "review passed",
		"no conflicts with main",
	];
	const policy =
		review.merge_decision?.decision === "wait-for-human"
			? "The landing policy asks a person to merge."
			: "";
	return {
		label: "Ready for you to merge",
		tone: "ok",
		why: [joinSentence(parts), policy].filter(Boolean).join(" "),
	};
}

export interface LandingView {
	tone: RowTone;
	icon: "click" | "x" | "merge" | "run" | "dash";
	label: string;
	note: string;
}

export function landingRow(review: PhaseReviewResponse): LandingView {
	const pull = review.pull_request;
	if (!pull)
		return { tone: "dim", icon: "dash", label: "Not available", note: "" };
	if (pull.state === "MERGED") {
		const span = mergedView(review)?.stats[0];
		return {
			tone: "done",
			icon: "merge",
			label: "Merged into main",
			note: span ? `${span.value} from open to merge` : "",
		};
	}
	if (pull.state === "CLOSED")
		return {
			tone: "bad",
			icon: "x",
			label: "Closed without a merge",
			note: "",
		};
	const view = checksView(review.checks ?? []);
	const findings = reviewerFindings(review);
	const change = changeView(review);
	if (findings.problems > 0)
		return {
			tone: "bad",
			icon: "x",
			label: "Blocked",
			note: "until the problem is fixed",
		};
	if (view.failed > 0)
		return {
			tone: "bad",
			icon: "x",
			label: "Blocked",
			note: "until the failing checks pass",
		};
	if (change.note === "Conflicts with main")
		return {
			tone: "bad",
			icon: "x",
			label: "Blocked",
			note: "resolve the conflicts with main",
		};
	if (pull.is_draft)
		return {
			tone: "run",
			icon: "dash",
			label: "Draft",
			note: "mark it ready for review to land it",
		};
	if (review.merge_action === "cancel")
		return {
			tone: "run",
			icon: "run",
			label: "Auto-merge on",
			note: "merges when checks and review pass",
		};
	if (view.pending > 0 || review.merge_decision?.pending_ci)
		return {
			tone: "run",
			icon: "run",
			label: "Waiting for checks",
			note: "enable auto-merge to land it when checks pass",
		};
	return {
		tone: "run",
		icon: "click",
		label: "Needs your click",
		note:
			review.merge_decision?.decision === "wait-for-human"
				? "The landing policy asks a person to merge."
				: "Merge from the card above.",
	};
}

export function reviewTone(review: PhaseReviewResponse): RowTone {
	if (review.review_state === "no-review") return "dim";
	if (review.review_state === "unavailable" || !review.review) return "dim";
	const head = review.pull_request?.head_sha;
	if (head && review.review.head !== head) return "run";
	const view = reviewerFindings(review);
	if (view.problems > 0 || review.review.verdict === "NEEDS_WORK") return "bad";
	return "ok";
}

const GROUP_LABELS: Readonly<Record<ReviewDiffGroup["group"], string>> = {
	tests: "Tests",
	docs: "Docs",
	styles: "Styles",
	components: "Components",
	code: "Code",
	other: "Other",
};

export const CHANGE_ROWS = 4;

export interface ChangeRow {
	label: string;
	additions: number;
	deletions: number;
	addShare: number;
	delShare: number;
}

export interface ChangeView {
	files: string;
	rows: ChangeRow[];
	note: string;
}

export function changeView(review: PhaseReviewResponse): ChangeView {
	const diff = review.diff ?? [];
	const totals = diffTotals(diff);
	const largest = [...diff]
		.sort(
			(a, b) =>
				b.additions + b.deletions - (a.additions + a.deletions) ||
				a.group.localeCompare(b.group),
		)
		.slice(0, CHANGE_ROWS);
	const widest = Math.max(
		1,
		...largest.map((row) => row.additions + row.deletions),
	);
	const reasons = review.merge_decision?.reasons ?? [];
	const conflicts = reasons.some((reason) => reason.kind === "conflicts");
	const unknown = reasons.some(
		(reason) => reason.kind === "mergeability-unavailable",
	);
	return {
		files: plural(totals.files, "file"),
		rows: largest.map((row) => ({
			label: GROUP_LABELS[row.group],
			additions: row.additions,
			deletions: row.deletions,
			addShare: (100 * row.additions) / widest,
			delShare: (100 * row.deletions) / widest,
		})),
		note: !review.merge_decision
			? ""
			: conflicts
				? "Conflicts with main"
				: unknown
					? "Mergeability is unavailable"
					: "No conflicts with main",
	};
}

export const WIDTHS = [
	{ id: "1280", label: "Desktop" },
	{ id: "390", label: "Phone" },
] as const;
export type WidthId = (typeof WIDTHS)[number]["id"];

export function screenLabel(name: string): string {
	return sentenceCase(name.replace(/-/g, " "));
}

export interface ScreenRow {
	name: string;
	label: string;
	state: ReviewScreen["state"];
	before: string | null;
	after: string;
}

export interface ScreensView {
	rows: ScreenRow[];
	unchanged: number;
}

const SCREEN_ORDER: Readonly<Record<ReviewScreen["state"], number>> = {
	changed: 0,
	new: 1,
	unchanged: 2,
};

export function screensView(
	media: ReviewMedia,
	width: WidthId,
	showUnchanged: boolean,
): ScreensView {
	const rows = media.screens
		.flatMap((screen, index) => {
			const pair = screen.images[width];
			if (!pair) return [];
			return [
				{
					index,
					row: {
						name: screen.name,
						label: screenLabel(screen.name),
						state: screen.state,
						before: screen.state === "unchanged" ? pair.after : pair.before,
						after: pair.after,
					},
				},
			];
		})
		.sort(
			(a, b) =>
				SCREEN_ORDER[a.row.state] - SCREEN_ORDER[b.row.state] ||
				a.index - b.index,
		)
		.map(({ row }) => row);
	return {
		rows: showUnchanged
			? rows
			: rows.filter((row) => row.state !== "unchanged"),
		unchanged: rows.filter((row) => row.state === "unchanged").length,
	};
}

export interface PlayableChapter {
	screen: string;
	label: string;
	start: number;
	end: number;
}

export function playableChapters(media: ReviewMedia): PlayableChapter[] {
	const states = new Map(
		media.screens.map((screen) => [screen.name, screen.state]),
	);
	const ordered = [...media.chapters].sort((a, b) => a.start - b.start);
	return ordered.flatMap((chapter, index) => {
		const state = states.get(chapter.screen);
		if (state !== "changed" && state !== "new") return [];
		return [
			{
				screen: chapter.screen,
				label: screenLabel(chapter.screen),
				start: chapter.start,
				end: ordered[index + 1]?.start ?? Number.POSITIVE_INFINITY,
			},
		];
	});
}

export type SkipTarget = number | "end" | null;

export function skipTarget(
	time: number,
	chapters: readonly PlayableChapter[],
): SkipTarget {
	if (chapters.length === 0) return null;
	if (chapters.some((chapter) => time >= chapter.start && time < chapter.end))
		return null;
	const next = chapters.find((chapter) => chapter.start > time);
	return next ? next.start : "end";
}

export function currentChapter(
	time: number,
	chapters: readonly PlayableChapter[],
): number {
	return chapters.findLastIndex((chapter) => chapter.start <= time);
}

export function mediaUrl(
	effort: string,
	phase: string,
	revision: string,
	file: string,
): string {
	const query = new URLSearchParams({ effort, phase, revision, file });
	return `${apiUrl("phase/review/media")}?${query.toString()}`;
}

export function reviewPath(effort: string, phase: string): string {
	const query = new URLSearchParams({ effort, phase });
	return `phase/review?${query.toString()}`;
}

export interface MergeBody {
	effort: string;
	phase: string;
	head: string;
	action: "merge" | "cancel";
}

export function mergeBody(
	effort: string,
	phase: string,
	control: MergeControl,
): MergeBody {
	return { effort, phase, head: control.head, action: control.action };
}
