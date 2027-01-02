import type {
	PhaseReviewResponse,
	ReviewCheck,
	ReviewDemoManifest,
	ReviewFinding,
	ReviewMedia,
	ReviewTourManifest,
} from "../api-types";

export const REVIEW_HEAD = "c".repeat(40);

export function reviewCheck(
	name: string,
	state: ReviewCheck["state"],
	seconds: number | null = 10,
): ReviewCheck {
	return {
		name,
		source: "ci",
		state,
		url: `https://example.test/runs/${name}`,
		duration_seconds: seconds,
		started_at: null,
		completed_at: null,
	};
}

export function reviewFinding(
	overrides: Partial<ReviewFinding> = {},
): ReviewFinding {
	return {
		task: "review-page",
		kind: "visual",
		severity: "minor",
		expected: "The page keeps its height.",
		observed: "The effort page is 267 px taller on a phone than before.",
		blocking: false,
		consequence: "",
		escape: "",
		follow_up: "",
		requirement: "",
		trigger: "",
		locations: ["src/shared.css:14"],
		...overrides,
	};
}

export function reviewMedia(): ReviewMedia {
	return {
		revision: REVIEW_HEAD,
		video: "walkthrough.webm",
		files: [],
		chapters: [
			{ screen: "home", start: 0 },
			{ screen: "areas", start: 2 },
			{ screen: "effort", start: 4 },
		],
		screens: [
			{
				name: "home",
				state: "unchanged",
				images: { "1280": { before: null, after: "home-1280-after.webp" } },
			},
			{
				name: "areas",
				state: "changed",
				images: {
					"1280": {
						before: "areas-1280-before.webp",
						after: "areas-1280-after.webp",
					},
					"390": {
						before: "areas-390-before.webp",
						after: "areas-390-after.webp",
					},
				},
			},
			{
				name: "effort",
				state: "new",
				images: { "1280": { before: null, after: "effort-1280-after.webp" } },
			},
		],
	};
}

export function reviewDemos(): ReviewDemoManifest {
	return {
		revision: REVIEW_HEAD,
		base: "b".repeat(40),
		digest: "fixture",
		probe: "sources",
		scenarios: [
			{
				id: "deleted-source",
				title: "Deleted source lookup",
				short: "Deleted source",
				trigger: "Request a deleted source",
				summary_before: "Server error",
				summary_after: "Not found",
				changed: true,
				kind: "html",
				before: "<p>Server error</p>",
				after: "<p>Not found</p>",
			},
		],
	};
}

export function reviewMediaWithoutVideo(): ReviewMedia {
	const media = reviewMedia();
	return { ...media, video: null, chapters: [] };
}

export function reviewTour(): ReviewTourManifest {
	return {
		revision: REVIEW_HEAD,
		base: "b".repeat(40),
		digest: "fixture-tour",
		script: "tour.ts",
		scenarios: [
			{
				id: "review-tab",
				sentence: "The Review tab leads with the scenario tour.",
				new: false,
				result: "passed",
				error: null,
				screenshot: null,
				before_error: null,
				clip: "review-tab.webm",
				images: [
					{
						name: "review",
						width: 1280,
						before: "review-tab-review-1280-before.png",
						after: "review-tab-review-1280.png",
					},
					{
						name: "review",
						width: 390,
						before: "review-tab-review-390-before.png",
						after: "review-tab-review-390.png",
					},
				],
			},
			{
				id: "refused-merge",
				sentence: "The Review tab refuses a stale merge.",
				new: false,
				result: "passed",
				error: null,
				screenshot: null,
				before_error: null,
				clip: "refused-merge.webm",
				images: [
					{
						name: "refusal",
						width: 1280,
						before: "refused-merge-refusal-1280-before.png",
						after: "refused-merge-refusal-1280.png",
					},
				],
			},
		],
	};
}

export function reviewResponse(
	overrides: Partial<PhaseReviewResponse> = {},
): PhaseReviewResponse {
	return {
		demo_state: "no-demo",
		tour_state: "no-tour",
		tour: null,
		github_state: "available",
		pull_request: {
			number: 242,
			title: "feat(dashboard): give every page the shared Work style",
			url: "https://github.com/example/repo/pull/242",
			state: "OPEN",
			is_draft: false,
			head_sha: REVIEW_HEAD,
			created_at: "2026-01-05T11:00:00Z",
			updated_at: "2026-01-05T11:20:00Z",
			merged_at: null,
			closed_at: null,
			merge_commit: null,
		},
		diff: [
			{ group: "components", files: 3, additions: 40, deletions: 20 },
			{ group: "tests", files: 2, additions: 30, deletions: 2 },
		],
		checks: [
			reviewCheck("test-a", "pass", 20),
			reviewCheck("test-b", "pass", 90),
		],
		review_state: "available",
		review: {
			verdict: "PASS",
			head: REVIEW_HEAD,
			findings: [reviewFinding()],
		},
		media_state: "available",
		media: reviewMedia(),
		merge_decision: {
			head: REVIEW_HEAD,
			decision: "wait-for-human",
			reasons: [{ kind: "human-policy", detail: "land.merge is human" }],
			pending_ci: false,
			mergeability_checked: true,
		},
		request_state: "none",
		requested_head: null,
		merge_action: "merge",
		...overrides,
	};
}

export function pullRequestReview(
	patch: Partial<NonNullable<PhaseReviewResponse["pull_request"]>>,
	overrides: Partial<PhaseReviewResponse> = {},
): PhaseReviewResponse {
	const base = reviewResponse();
	return reviewResponse({
		pull_request: {
			...(base.pull_request as NonNullable<
				PhaseReviewResponse["pull_request"]
			>),
			...patch,
		},
		...overrides,
	});
}
