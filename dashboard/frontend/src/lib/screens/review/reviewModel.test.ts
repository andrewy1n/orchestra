import { describe, expect, it } from "vitest";
import type {
	PhaseReviewResponse,
	ReviewCheck,
	ReviewMedia,
} from "../../../api-types";
import type { PrBadge } from "../../../phaseChrome";
import {
	REVIEW_HEAD,
	reviewFinding,
	reviewTour,
} from "../../../testing/reviewFixture";
import {
	cardModel,
	changeView,
	checksDetail,
	currentChapter,
	findingsView,
	formatDuration,
	formatSpan,
	landingRow,
	MINUS,
	mediaUrl,
	mergedView,
	nextScenario,
	playableChapters,
	screensView,
	skipTarget,
	tourMedia,
	verdictView,
} from "./reviewModel";

const HEAD = "a".repeat(40);
const FALLBACK: PrBadge = { label: "Open #9", tone: "ok", url: "https://x/9" };

function check(
	name: string,
	state: ReviewCheck["state"],
	seconds: number | null,
	extra: Partial<ReviewCheck> = {},
): ReviewCheck {
	return {
		name,
		source: "ci",
		state,
		url: "",
		duration_seconds: seconds,
		started_at: null,
		completed_at: null,
		...extra,
	};
}

function review(
	overrides: Partial<PhaseReviewResponse> = {},
): PhaseReviewResponse {
	return {
		demo_state: "no-demo",
		tour_state: "no-tour",
		github_state: "available",
		pull_request: {
			number: 242,
			title: "feat: shared style",
			url: "https://github.com/o/r/pull/242",
			state: "OPEN",
			is_draft: false,
			head_sha: HEAD,
			created_at: "2026-01-05T11:00:00Z",
			updated_at: "2026-01-05T11:30:00Z",
			merged_at: null,
			closed_at: null,
			merge_commit: null,
		},
		diff: [
			{ group: "components", files: 2, additions: 10, deletions: 4 },
			{ group: "tests", files: 1, additions: 30, deletions: 0 },
		],
		checks: [check("a", "pass", 10), check("b", "pass", 40)],
		review_state: "available",
		review: { verdict: "PASS", head: HEAD, findings: [] },
		media_state: "no-ui-change",
		merge_decision: {
			head: HEAD,
			decision: "wait-for-human",
			reasons: [{ kind: "human-policy", detail: "land.merge is human" }],
			pending_ci: false,
			mergeability_checked: true,
		},
		request_state: "none",
		merge_action: "merge",
		...overrides,
	};
}

function withPull(
	patch: Partial<NonNullable<PhaseReviewResponse["pull_request"]>>,
	overrides: Partial<PhaseReviewResponse> = {},
): PhaseReviewResponse {
	const base = review();
	return review({
		pull_request: { ...base.pull_request!, ...patch },
		...overrides,
	});
}

describe("time text", () => {
	it("formats seconds and spans", () => {
		expect(formatDuration(9)).toBe("9s");
		expect(formatDuration(333)).toBe("5m 33s");
		expect(formatSpan(28 * 60_000)).toBe("28 min");
		expect(formatSpan(10_000)).toBe("under 1 min");
		expect(formatSpan(125 * 60_000)).toBe("2 h 5 min");
	});
});

describe("merge control", () => {
	it("offers Merge when the evidence passes", () => {
		const control = cardModel(review(), "", FALLBACK).control;
		expect(control).toMatchObject({
			kind: "merge",
			label: "Merge",
			action: "merge",
			head: HEAD,
		});
	});

	it("offers auto-merge while CI is pending", () => {
		const model = cardModel(
			review({
				merge_decision: {
					head: HEAD,
					decision: "blocked",
					reasons: [{ kind: "ci-pending", detail: "x" }],
					pending_ci: true,
					mergeability_checked: true,
				},
			}),
			"",
			FALLBACK,
		);
		expect(model.control).toMatchObject({
			kind: "enable",
			label: "Enable auto-merge",
			action: "merge",
		});
	});

	it("turns a stored request off with a click", () => {
		const model = cardModel(
			review({ request_state: "requested", merge_action: "cancel" }),
			"",
			FALLBACK,
		);
		expect(model.control).toMatchObject({
			kind: "on",
			label: "Auto-merge on",
			title: "Click to turn off",
			action: "cancel",
		});
	});

	it.each([
		["a blocked phase", review({ merge_action: null })],
		[
			"a merged phase",
			withPull({ state: "MERGED" }, { merge_action: "merge" }),
		],
		[
			"a closed phase",
			withPull({ state: "CLOSED" }, { merge_action: "merge" }),
		],
	])("shows no control for %s", (_name, data) => {
		expect(cardModel(data, "", FALLBACK).control).toBeNull();
	});

	it("shows no control while GitHub data is missing", () => {
		for (const state of ["loading", "unavailable"] as const) {
			const model = cardModel(
				review({
					github_state: state,
					pull_request: null,
					merge_action: "merge",
				}),
				"",
				FALLBACK,
			);
			expect(model.control).toBeNull();
			expect(model.kind).toBe(state === "loading" ? "pending" : "unavailable");
		}
		expect(cardModel(null, "boom", FALLBACK)).toMatchObject({
			kind: "unavailable",
			control: null,
			message: "boom",
		});
	});
});

describe("card", () => {
	it("shows the pull request, its checks, the review and the size", () => {
		const model = cardModel(review(), "", FALLBACK);
		expect(model).toMatchObject({
			kind: "full",
			tone: "ok",
			title: "feat: shared style",
			number: 242,
			additions: 40,
			deletions: 4,
		});
		expect(model.facts.map((fact) => fact.text)).toEqual([
			"2 checks passed",
			"Review passed",
		]);
	});

	it("marks a running check and counts the passed ones", () => {
		const model = cardModel(
			review({
				checks: [
					check("a", "pass", 5),
					check("b", "pending", 3),
					check("c", "missing", null),
				],
			}),
			"",
			FALLBACK,
		);
		expect(model.tone).toBe("run");
		expect(model.facts[0]).toMatchObject({
			icon: "run",
			text: "1 of 3 checks passed",
		});
	});

	it("marks a failed check and a blocking finding as a problem", () => {
		const failed = cardModel(
			review({ checks: [check("a", "pass", 5), check("b", "fail", 3)] }),
			"",
			FALLBACK,
		);
		expect(failed.tone).toBe("bad");
		expect(failed.facts[0]?.text).toBe("1 of 2 checks passed, 1 failed");
		const blocked = cardModel(
			review({
				review: {
					verdict: "NEEDS_WORK",
					head: HEAD,
					findings: [
						reviewFinding({ severity: "major", observed: "o", blocking: true }),
					],
				},
			}),
			"",
			FALLBACK,
		);
		expect(blocked.tone).toBe("bad");
		expect(blocked.facts.at(-1)?.text).toBe("1 problem to fix");
	});

	it("says when the review belongs to an older commit", () => {
		const model = cardModel(
			review({
				review: { verdict: "PASS", head: "b".repeat(40), findings: [] },
			}),
			"",
			FALLBACK,
		);
		expect(model.facts.at(-1)?.text).toBe("Review is out of date");
	});

	it("falls back to the progress badge before a pull request exists", () => {
		const none = cardModel(
			review({ github_state: "no-pull-request", pull_request: null }),
			"",
			FALLBACK,
		);
		expect(none).toMatchObject({
			kind: "none",
			title: "No pull request yet",
			url: "",
		});
		expect(cardModel(null, "", FALLBACK)).toMatchObject({
			kind: "pending",
			title: "Open #9",
		});
	});

	it("marks a draft and a merged pull request", () => {
		const draft = cardModel(
			withPull({ is_draft: true }, { merge_action: null }),
			"",
			FALLBACK,
		);
		expect(draft.tone).toBe("run");
		expect(draft.facts[0]?.text).toBe("Draft pull request");
		const merged = cardModel(withPull({ state: "MERGED" }), "", FALLBACK);
		expect(merged.tone).toBe("done");
		expect(merged.facts[0]?.text).toBe("Merged into main");
	});

	it("keeps the card title in step with the GitHub loading and unavailable messages", () => {
		const missing: PrBadge = {
			label: "No pull request yet",
			tone: "dim",
			url: "",
		};
		expect(
			cardModel(
				review({
					github_state: "loading",
					pull_request: null,
					merge_decision: null,
				}),
				"",
				missing,
			),
		).toMatchObject({
			kind: "pending",
			title: "Loading GitHub data",
			facts: [],
		});
		expect(
			cardModel(
				review({
					github_state: "unavailable",
					github_error: "gh timed out",
					pull_request: null,
					merge_decision: null,
				}),
				"",
				missing,
			),
		).toMatchObject({
			kind: "unavailable",
			title: "GitHub data is unavailable",
			facts: [],
		});
		expect(cardModel(null, "boom", missing)).toMatchObject({
			kind: "unavailable",
			title: "Review data unavailable",
			facts: [],
		});
	});
});

describe("merged view", () => {
	it("is absent until the pull request is merged", () => {
		expect(mergedView(review())).toBeNull();
	});

	it("shows the branch steps and the totals", () => {
		const data = withPull(
			{
				state: "MERGED",
				merged_at: "2026-01-05T11:28:00Z",
				merge_commit: "d0a90cd1234567890",
			},
			{
				checks: [
					check("a", "pass", 60, {
						started_at: "2026-01-05T11:18:00Z",
						completed_at: "2026-01-05T11:19:00Z",
					}),
					check("b", "pass", 300, {
						started_at: "2026-01-05T11:18:00Z",
						completed_at: "2026-01-05T11:23:00Z",
					}),
				],
				media: {
					revision: HEAD,
					video: "walkthrough.webm",
					files: [],
					chapters: [],
					screens: [
						{ name: "a", state: "changed", images: {} },
						{ name: "b", state: "unchanged", images: {} },
					],
				},
			},
		);
		const view = mergedView(data);
		expect(view?.sha).toBe("d0a90cd");
		expect(view?.nodes.map((node) => [node.label, node.note])).toEqual([
			["Opened", "start"],
			["Final commit", "after 18 min"],
			["Checks passed", "after 23 min"],
		]);
		expect(view?.stats).toEqual([
			{ value: "28 min", label: "from open to merge" },
			{ value: "2 of 2", label: "checks passed" },
			{ value: "+36", label: "lines in total" },
			{ value: "1", label: "screen changed" },
		]);
	});

	it("drops a step it cannot time and shows a net loss with a minus sign", () => {
		const data = withPull(
			{
				state: "MERGED",
				merged_at: "2026-01-05T11:20:00Z",
				merge_commit: null,
			},
			{ diff: [{ group: "code", files: 1, additions: 1, deletions: 5 }] },
		);
		const view = mergedView(data);
		expect(view?.nodes.map((node) => node.label)).toEqual(["Opened"]);
		expect(view?.stats.at(-1)).toEqual({
			value: `${MINUS}4`,
			label: "lines in total",
		});
		expect(view?.sha).toBe("");
	});
});

describe("checks detail", () => {
	it("sorts the checks by time and states the outcome", () => {
		const view = checksDetail([
			check("slow", "pass", 300),
			check("fast", "pass", 4),
			check("late", "missing", null),
			check("bad", "fail", 20),
			check("busy", "pending", 12),
		]);
		expect(view.tone).toBe("bad");
		expect(view.summary).toBe("2 of 5 passed, 1 failed");
		expect(view.meta).toBe("slowest 5m 0s");
		expect(view.lines.map((line) => [line.name, line.state])).toEqual([
			["slow", "ok"],
			["bad", "fail"],
			["busy", "run"],
			["fast", "ok"],
			["late", "wait"],
		]);
		expect(view.lines.find((line) => line.name === "busy")?.text).toBe(
			"busy, running for 12s",
		);
		expect(view.strip).toEqual(["ok", "fail", "run", "ok", "wait"]);
		expect(view.lines[0]?.source).toBe("ci");
	});

	it("names the slowest check when all pass", () => {
		const view = checksDetail([check("a", "pass", 5), check("b", "pass", 65)]);
		expect(view.tone).toBe("ok");
		expect(view.summary).toBe("2 of 2 passed");
		expect(view.meta).toBe("slowest 1m 5s");
	});

	it("reports running and missing checks while CI is pending", () => {
		const view = checksDetail([
			check("a", "pass", 5),
			check("b", "pending", 12),
			check("c", "missing", null),
		]);
		expect(view.tone).toBe("run");
		expect(view.summary).toBe("1 of 3 passed");
		expect(view.meta).toBe("1 running, 1 not started");
	});

	it("handles a pull request with no checks or none started", () => {
		expect(checksDetail([])).toMatchObject({
			tone: "dim",
			summary: "No checks",
			lines: [],
		});
		expect(checksDetail([check("a", "missing", null)])).toMatchObject({
			tone: "dim",
			summary: "Not started",
			meta: "no check has reported on this head",
		});
	});
});

describe("change view", () => {
	it("keeps the four largest groups and the file total", () => {
		const view = changeView(
			review({
				diff: [
					{ group: "code", files: 1, additions: 1, deletions: 1 },
					{ group: "tests", files: 2, additions: 100, deletions: 0 },
					{ group: "docs", files: 3, additions: 5, deletions: 5 },
					{ group: "styles", files: 4, additions: 50, deletions: 50 },
					{ group: "components", files: 5, additions: 20, deletions: 20 },
				],
			}),
		);
		expect(view.files).toBe("15 files");
		expect(view.rows.map((row) => row.label)).toEqual([
			"Styles",
			"Tests",
			"Components",
			"Docs",
		]);
		expect(view.rows[0]?.addShare).toBe(50);
	});

	it("reports conflicts only from the merge decision", () => {
		expect(changeView(review())).toMatchObject({
			note: "No conflicts with main",
			noteTone: "ok",
		});
		expect(
			changeView(
				review({
					merge_decision: {
						head: HEAD,
						decision: "blocked",
						reasons: [{ kind: "conflicts", detail: "x" }],
						pending_ci: false,
						mergeability_checked: true,
					},
				}),
			),
		).toMatchObject({ note: "Conflicts with main", noteTone: "bad" });
		expect(
			changeView(
				review({
					merge_decision: {
						head: HEAD,
						decision: "blocked",
						reasons: [{ kind: "mergeability-unavailable", detail: "unknown" }],
						pending_ci: false,
						mergeability_checked: true,
					},
				}),
			),
		).toMatchObject({
			note: "Mergeability is unavailable",
			noteTone: "dim",
		});
		expect(changeView(review({ merge_decision: null }))).toMatchObject({
			note: "Merge status unavailable",
			noteTone: "dim",
		});
	});

	it("does not claim mergeability when the backend never checked it", () => {
		const merged = withPull({
			state: "MERGED",
			merged_at: "2026-01-05T11:28:00Z",
			merge_commit: "d0a90cd1234",
		});
		expect(changeView(merged)).toMatchObject({
			note: "Merged into main",
			noteTone: "done",
		});
		const closed = withPull({
			state: "CLOSED",
			closed_at: "2026-01-05T11:28:00Z",
		});
		expect(changeView(closed)).toMatchObject({
			note: "Closed without a merge",
			noteTone: "bad",
		});
		const missingBase = review({
			merge_decision: {
				head: HEAD,
				decision: "blocked",
				reasons: [
					{
						kind: "phase-gate",
						detail: "base commit bbbb is not in the local repository",
					},
				],
				pending_ci: false,
				mergeability_checked: false,
			},
		});
		expect(changeView(missingBase)).toMatchObject({
			note: "Mergeability not checked",
			noteTone: "dim",
		});
	});
});

describe("findings", () => {
	const finding = {
		task: "t",
		kind: "k",
		expected: "e",
		follow_up: "",
		requirement: "",
		trigger: "",
		consequence: "",
		escape: "",
	};

	it("counts problems and includes the finding location in its details", () => {
		const view = findingsView(
			review({
				review: {
					verdict: "NEEDS_WORK",
					head: HEAD,
					findings: [
						{
							...finding,
							severity: "major",
							observed: "bad",
							blocking: true,
							locations: ["a.ts:1"],
						},
						{ ...finding, severity: "minor", observed: "meh", blocking: false },
					],
				},
			}),
		);
		expect(view.heading).toBe("1 problem to fix");
		expect(view.items.map((item) => item.tag)).toEqual([
			"Blocks merge",
			"Minor",
		]);
		expect(view.items[0]?.details).toContain("a.ts:1");
	});

	it("words a pass with and without notes", () => {
		const pass = (count: number) =>
			findingsView(
				review({
					review: {
						verdict: "PASS",
						head: HEAD,
						findings: Array.from({ length: count }, () => ({
							...finding,
							severity: "minor",
							observed: "o",
							blocking: false,
						})),
					},
				}),
			).heading;
		expect(pass(0)).toBe("Passed, nothing to report");
		expect(pass(1)).toBe("Passed with a note");
		expect(pass(3)).toBe("Passed with 3 notes");
	});

	it("says when no review exists or it cannot be read", () => {
		expect(
			findingsView(review({ review_state: "no-review", review: null })).heading,
		).toBe("No review yet");
		expect(
			findingsView(review({ review_state: "unavailable", review: null }))
				.heading,
		).toBe("Review unavailable");
	});
});

it("keeps attention details available before reviewer findings arrive", () => {
	const view = findingsView(
		review({
			review_state: "no-review",
			review: null,
			attention: [
				{
					tag: "Meta gap",
					tone: "bad",
					summary: "Missing check",
					details: ["Add a check."],
				},
			],
		}),
	);
	expect(view.heading).toBe("No review yet");
	expect(view.items).toMatchObject([
		{
			tag: "Meta gap",
			text: "Missing check",
			expected: "",
			details: ["Add a check."],
		},
	]);
});

it("wraps scenario navigation and leaves a lone scenario selected", () => {
	expect(nextScenario(0, 2, "ArrowLeft")).toBe(1);
	expect(nextScenario(1, 2, "ArrowRight")).toBe(0);
	expect(nextScenario(0, 2, "Enter")).toBe(0);
	expect(nextScenario(0, 1, "ArrowRight")).toBe(0);
});

describe("screens and chapters", () => {
	const media: ReviewMedia = {
		revision: HEAD,
		video: "walkthrough.webm",
		files: [],
		chapters: [
			{ screen: "home", start: 0 },
			{ screen: "areas", start: 2 },
			{ screen: "phase-plan", start: 4 },
			{ screen: "ideas", start: 6 },
		],
		screens: [
			{
				name: "home",
				state: "unchanged",
				images: { "1280": { before: null, after: "home.webp" } },
			},
			{
				name: "areas",
				state: "new",
				images: {
					"1280": { before: null, after: "areas.webp" },
					"390": { before: null, after: "areas-p.webp" },
				},
			},
			{
				name: "phase-plan",
				state: "changed",
				images: { "1280": { before: "pb.webp", after: "pa.webp" } },
			},
			{
				name: "ideas",
				state: "unchanged",
				images: { "1280": { before: null, after: "ideas.webp" } },
			},
		],
	};

	it("puts changed screens first and hides the unchanged ones", () => {
		const view = screensView(media, "1280", false);
		expect(view.rows.map((row) => row.name)).toEqual(["phase-plan", "areas"]);
		expect(view.unchanged).toBe(2);
		expect(view.rows[0]).toMatchObject({
			label: "Phase plan",
			before: "pb.webp",
			after: "pa.webp",
		});
		expect(view.rows[1]?.before).toBeNull();
	});

	it("shows an unchanged screen on both sides when asked", () => {
		const rows = screensView(media, "1280", true).rows;
		expect(rows.map((row) => row.name)).toEqual([
			"phase-plan",
			"areas",
			"home",
			"ideas",
		]);
		expect(rows[2]).toMatchObject({ before: "home.webp", after: "home.webp" });
	});

	it("skips screens that have no image at the chosen width", () => {
		expect(screensView(media, "390", true).rows.map((row) => row.name)).toEqual(
			["areas"],
		);
	});

	it("plays only changed and new chapters", () => {
		const chapters = playableChapters(media);
		expect(
			chapters.map((chapter) => [chapter.label, chapter.start, chapter.end]),
		).toEqual([
			["Areas", 2, 4],
			["Phase plan", 4, 6],
		]);
		expect(skipTarget(0.5, chapters)).toBe(2);
		expect(skipTarget(2.5, chapters)).toBeNull();
		expect(skipTarget(5.9, chapters)).toBeNull();
		expect(skipTarget(6.1, chapters)).toBe("end");
		expect(skipTarget(1, [])).toBeNull();
		expect(currentChapter(4.5, chapters)).toBe(1);
		expect(currentChapter(0.5, chapters)).toBe(-1);
	});

	it("builds a media link with the encoded file", () => {
		const url = mediaUrl("e", "p", HEAD, "a b.webp");
		expect(url).toContain("/api/phase/review/media?");
		expect(url).toContain(`revision=${HEAD}`);
		expect(url).toContain("file=a+b.webp");
	});

	it("turns a tour scenario into the image pairs of ScreenPairs", () => {
		const tour = reviewTour();
		const first = tour.scenarios?.[0];
		if (!first) throw new Error("tour fixture has no scenario");
		const view = tourMedia(tour, first);
		expect(view.revision).toBe(REVIEW_HEAD);
		expect(view.video).toBeNull();
		expect(view.screens).toEqual([
			{
				name: "review",
				state: "changed",
				images: {
					"1280": {
						before: "review-tab-review-1280-before.png",
						after: "review-tab-review-1280.png",
					},
					"390": {
						before: "review-tab-review-390-before.png",
						after: "review-tab-review-390.png",
					},
				},
			},
		]);
	});

	it("accepts a capture without a video or chapters", () => {
		const withoutVideo: ReviewMedia = {
			revision: HEAD,
			files: ["home.webp"],
			screens: [
				{
					name: "home",
					state: "changed",
					images: { "1280": { before: null, after: "home.webp" } },
				},
			],
		};
		expect(playableChapters(withoutVideo)).toEqual([]);
		expect(screensView(withoutVideo, "1280", false).rows).toHaveLength(1);
	});
});

describe("verdict heading", () => {
	it("calls a passing pull request ready for a person to merge", () => {
		const view = verdictView(
			review({
				review: {
					verdict: "PASS",
					head: HEAD,
					findings: [reviewFinding()],
				},
			}),
		);
		expect(view).toEqual({
			label: "Ready for you to merge",
			tone: "ok",
			why: "2 of 2 checks passed, review passed with 1 note and no conflicts with main. The landing policy asks a person to merge.",
		});
	});

	it("puts a blocking problem first", () => {
		const view = verdictView(
			review({
				merge_decision: {
					head: HEAD,
					decision: "blocked",
					reasons: [
						{ kind: "human-findings", detail: "The focus ring is missing." },
					],
					pending_ci: false,
					mergeability_checked: true,
				},
				review: {
					verdict: "NEEDS_WORK",
					head: HEAD,
					findings: [
						reviewFinding({
							severity: "major",
							observed: "o",
							blocking: true,
						}),
					],
				},
			}),
		);
		expect(view).toMatchObject({
			label: "Blocked by 1 problem to fix",
			tone: "bad",
			why: "The focus ring is missing.",
		});
	});

	it("follows a blocked merge decision even when checks and review pass", () => {
		const data = review({
			merge_decision: {
				head: HEAD,
				decision: "blocked",
				reasons: [
					{
						kind: "phase-gate",
						detail: "phase worktree .worktrees/x is missing",
					},
				],
				pending_ci: false,
				mergeability_checked: false,
			},
		});
		const verdict = verdictView(data);
		expect(verdict).toEqual({
			label: "Merge is blocked",
			tone: "bad",
			why: "Phase worktree .worktrees/x is missing.",
		});
		expect(verdict.why).not.toContain("no conflicts");
		expect(landingRow(data)).toMatchObject({
			label: "Blocked",
			tone: "bad",
			note: "Phase worktree .worktrees/x is missing.",
		});
		expect(changeView(data)).toMatchObject({
			note: "Mergeability not checked",
			noteTone: "dim",
		});
	});

	it("does not claim mergeability when mergeability is unknown", () => {
		const data = review({
			merge_decision: {
				head: HEAD,
				decision: "blocked",
				reasons: [{ kind: "mergeability-unavailable", detail: "unknown" }],
				pending_ci: false,
				mergeability_checked: true,
			},
		});
		expect(verdictView(data)).toEqual({
			label: "Mergeability is unavailable",
			tone: "bad",
			why: "Mergeability is unavailable for this head.",
		});
		expect(landingRow(data)).toMatchObject({
			label: "Blocked",
			tone: "bad",
			note: "Mergeability is unavailable for this head.",
		});
		expect(changeView(data)).toMatchObject({
			note: "Mergeability is unavailable",
			noteTone: "dim",
		});
	});

	it("reports a missing merge decision instead of assuming ready", () => {
		const data = review({ merge_decision: null });
		expect(verdictView(data)).toEqual({
			label: "Merge status unavailable",
			tone: "dim",
			why: "The backend did not return a merge decision for this head.",
		});
		expect(landingRow(data)).toMatchObject({
			label: "Merge status unavailable",
			tone: "dim",
		});
	});

	it("agrees between verdict and Landing for a stale review", () => {
		const data = review({
			review: { verdict: "PASS", head: "b".repeat(40), findings: [] },
		});
		expect(verdictView(data).label).toBe("Review is out of date");
		expect(landingRow(data).label).toBe("Review is out of date");
	});

	it("describes waiting checks, auto-merge and a merge", () => {
		const waiting = verdictView(
			review({
				checks: [check("a", "pass", 5), check("b", "pending", 3)],
				merge_decision: {
					head: HEAD,
					decision: "blocked",
					reasons: [{ kind: "ci-pending", detail: "x" }],
					pending_ci: true,
					mergeability_checked: true,
				},
			}),
		);
		expect(waiting).toMatchObject({
			label: "Waiting for checks",
			tone: "run",
		});
		const auto = verdictView(
			review({ request_state: "requested", merge_action: "cancel" }),
		);
		expect(auto).toMatchObject({ label: "Auto-merge on", tone: "run" });
		const merged = verdictView(
			withPull({
				state: "MERGED",
				merged_at: "2026-01-05T11:28:00Z",
				merge_commit: "d0a90cd1234",
			}),
		);
		expect(merged).toMatchObject({ label: "Merged into main", tone: "done" });
	});
	it("does not call a phase ready when checks have not started and reflects a refused merge", () => {
		const data = review({
			checks: [check("a", "missing", null), check("b", "missing", null)],
			merge_decision: {
				head: HEAD,
				decision: "wait-for-human",
				reasons: [{ kind: "human-policy", detail: "land.merge is human" }],
				pending_ci: false,
				mergeability_checked: true,
			},
			merge_action: "merge",
		});
		expect(verdictView(data)).toEqual({
			label: "Checks have not started",
			tone: "run",
			why: "No check has reported on this head; 0 of 2 passed.",
		});
		expect(verdictView(data).why).not.toContain("no conflicts");
		expect(landingRow(data)).toMatchObject({
			label: "Checks have not started",
			tone: "run",
		});
		const refused = `stale head ${HEAD}; pull request head is ${"b".repeat(40)} and worktree head is ${"b".repeat(40)}`;
		const failure = {
			action: "merge" as const,
			message: refused,
			status: 409,
		};
		expect(verdictView(data, failure)).toEqual({
			label: "Merge refused",
			tone: "bad",
			why: refused,
		});
		expect(landingRow(data, failure)).toMatchObject({
			label: "Merge refused",
			tone: "bad",
			note: refused,
		});
		expect(
			verdictView(data, {
				action: "merge",
				message: "Checks changed. Reload.",
				status: 409,
			}),
		).toMatchObject({
			label: "Merge refused",
			why: "Checks changed. Reload.",
		});
		expect(
			verdictView(data, {
				action: "merge",
				message: "Merge refused: the head changed on GitHub. Reload the page.",
				status: 500,
			}),
		).toMatchObject({
			label: "Merge failed",
			why: "Merge refused: the head changed on GitHub. Reload the page.",
		});
		expect(
			verdictView(data, {
				action: "merge",
				message: "Failed to fetch",
				status: null,
			}),
		).toMatchObject({ label: "Merge failed", why: "Failed to fetch" });
		expect(
			verdictView(data, {
				action: "cancel",
				message: "no request is possible in this state",
				status: 409,
			}),
		).toMatchObject({ label: "Auto-merge cancel refused" });
		expect(
			verdictView(data, {
				action: "cancel",
				message: "Failed to fetch",
				status: null,
			}),
		).toMatchObject({ label: "Auto-merge cancel failed" });
		const mergedData = withPull({
			state: "MERGED",
			merged_at: "2026-01-05T11:28:00Z",
			merge_commit: "d0a90cd1234",
		});
		expect(verdictView(mergedData, failure)).toMatchObject({
			label: "Merged into main",
			tone: "done",
		});
		expect(landingRow(mergedData, failure)).toMatchObject({
			label: "Merged into main",
			tone: "done",
		});
		const closedData = withPull({
			state: "CLOSED",
			closed_at: "2026-01-05T11:28:00Z",
		});
		expect(verdictView(closedData, failure)).toMatchObject({
			label: "Closed without a merge",
			tone: "bad",
		});
	});
});

describe("landing row", () => {
	it("asks for a click when the policy is human", () => {
		expect(landingRow(review())).toMatchObject({
			tone: "run",
			label: "Needs your click",
			note: "The landing policy asks a person to merge.",
		});
	});

	it("states a block, a draft and a merge in words", () => {
		expect(
			landingRow(
				review({
					merge_decision: {
						head: HEAD,
						decision: "blocked",
						reasons: [
							{ kind: "human-findings", detail: "The focus ring is missing." },
						],
						pending_ci: false,
						mergeability_checked: true,
					},
					review: {
						verdict: "NEEDS_WORK",
						head: HEAD,
						findings: [reviewFinding({ blocking: true, observed: "o" })],
					},
				}),
			),
		).toMatchObject({
			tone: "bad",
			label: "Blocked",
			note: "The focus ring is missing.",
		});
		expect(
			landingRow(
				withPull(
					{ is_draft: true },
					{
						merge_decision: {
							head: HEAD,
							decision: "blocked",
							reasons: [{ kind: "draft", detail: "pull request is a Draft" }],
							pending_ci: false,
							mergeability_checked: true,
						},
					},
				),
			),
		).toMatchObject({ tone: "run", label: "Draft" });
		expect(
			landingRow(
				withPull({
					state: "MERGED",
					merged_at: "2026-01-05T11:28:00Z",
				}),
			),
		).toMatchObject({
			tone: "done",
			label: "Merged into main",
			note: "28 min from open to merge",
		});
	});

	it("does not use a stat as the merged duration when timestamps are missing", () => {
		const data = withPull({
			state: "MERGED",
			merged_at: null,
			merge_commit: null,
		});
		expect(landingRow(data).note).toBe("");
		expect(verdictView(data).why).toBe("After 2 of 2 checks passed.");
	});
});
