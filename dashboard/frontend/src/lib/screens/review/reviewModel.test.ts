import { describe, expect, it } from "vitest";
import type {
	PhaseReviewResponse,
	ReviewCheck,
	ReviewMedia,
} from "../../../api-types";
import type { PrBadge } from "../../../phaseChrome";
import { reviewFinding } from "../../../testing/reviewFixture";
import {
	cardModel,
	changeView,
	ciView,
	currentChapter,
	findingsView,
	formatDuration,
	formatSpan,
	MINUS,
	mediaUrl,
	mergedView,
	nextScenario,
	playableChapters,
	screensView,
	skipTarget,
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

describe("CI bars", () => {
	it("sorts the checks by time and marks each state", () => {
		const view = ciView([
			check("slow", "pass", 300),
			check("fast", "pass", 4),
			check("busy", "pending", 12),
			check("late", "missing", null),
			check("bad", "fail", 20),
		]);
		expect(view.count).toBe("2 of 5 passed");
		expect(view.bars.map((bar) => [bar.name, bar.state])).toEqual([
			["late", "wait"],
			["fast", "ok"],
			["busy", "run"],
			["bad", "fail"],
			["slow", "ok"],
		]);
		expect(view.bars.find((bar) => bar.name === "busy")?.text).toBe(
			"busy, running for 12s",
		);
		expect(view.bars.at(-1)?.height).toBe(100);
		expect(view.bars[0]?.height).toBe(8);
	});

	it("names the slowest check when all pass", () => {
		const view = ciView([check("a", "pass", 5), check("b", "pass", 65)]);
		expect(view.caption).toBe("Each bar is one check. The slowest took 1m 5s.");
	});

	it("handles a pull request with no checks", () => {
		expect(ciView([])).toMatchObject({ count: "No checks", bars: [] });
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
		expect(changeView(review()).note).toBe("No conflicts with main");
		expect(
			changeView(
				review({
					merge_decision: {
						head: HEAD,
						decision: "blocked",
						reasons: [{ kind: "conflicts", detail: "x" }],
						pending_ci: false,
					},
				}),
			).note,
		).toBe("Conflicts with main");
		expect(changeView(review({ merge_decision: null })).note).toBe("");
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
		{ tag: "Meta gap", text: "Missing check", details: ["Add a check."] },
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
});
