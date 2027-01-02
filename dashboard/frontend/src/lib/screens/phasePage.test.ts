// @vitest-environment jsdom

import { type Component, flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
	LiveRun,
	PhaseResponse,
	PhaseReviewResponse,
} from "../../api-types";
import {
	blueprint,
	phaseResponse,
	pullRequest,
	stagesAt,
} from "../../testing/phaseFixture";
import {
	pullRequestReview,
	REVIEW_HEAD,
	reviewCheck,
	reviewDemos,
	reviewFinding,
	reviewMediaWithoutVideo,
	reviewResponse,
	reviewTour,
} from "../../testing/reviewFixture";
import { liveRun } from "../../testing/storyFixture";
import type { DeepPartial, EffortView, Snapshot } from "../../types";

let mounted: ReturnType<typeof mount> | undefined;

beforeEach(() => {
	liveRuns = [];
	mergeReply = { status: 200, body: { ok: true } };
	reviewData = reviewResponse({
		github_state: "no-pull-request",
		pull_request: null,
		checks: [],
		diff: [],
		review_state: "no-review",
		review: null,
		media_state: "no-ui-change",
		media: null,
		merge_decision: null,
		merge_action: null,
	});
	document.body.innerHTML = "";
	window.location.hash = "";
	vi.useFakeTimers();
	if (!globalThis.ResizeObserver) {
		globalThis.ResizeObserver = class {
			observe() {}
			unobserve() {}
			disconnect() {}
		};
	}
	window.matchMedia = (query: string) =>
		({
			matches: false,
			media: query,
			onchange: null,
			addListener() {},
			removeListener() {},
			addEventListener() {},
			removeEventListener() {},
			dispatchEvent() {
				return false;
			},
		}) as MediaQueryList;
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

let liveRuns: LiveRun[] = [];
let current: PhaseResponse = phaseResponse();
let reviewData: PhaseReviewResponse = reviewResponse({
	github_state: "no-pull-request",
	pull_request: null,
	checks: [],
	diff: [],
	review_state: "no-review",
	review: null,
	media_state: "no-ui-change",
	media: null,
	merge_decision: null,
	merge_action: null,
});
let mergeReply: { status: number; body: unknown } = {
	status: 200,
	body: { ok: true },
};

function building(): PhaseResponse {
	return phaseResponse(
		{ blueprint: blueprint() },
		{ current: "build", stages: stagesAt("build") },
	);
}

function effort(
	partial: DeepPartial<EffortView> & Pick<EffortView, "effort">,
): EffortView {
	return {
		goal: "",
		kind: "deliver",
		finished: false,
		area: "",
		phases: [
			{
				subject: "phase-overview",
				title: "Phase overview UI",
				ordinal: 1,
				state: "in_progress",
				done: 1,
				total: 3,
			},
		],
		tasks: [],
		needs_you: [],
		backlog: [],
		...partial,
	} as EffortView;
}

const snapshot = {
	token: "tok-1",
	generated_at: "2026-01-01T00:00:00Z",
	efforts: [effort({ effort: "dashboard" })],
} as Snapshot;

function json(body: unknown): Response {
	return new Response(JSON.stringify(body), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

async function settle() {
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

async function mountApp(
	hash: string,
	payload: PhaseResponse = building(),
	review?: PhaseReviewResponse,
) {
	current = payload;
	if (review) reviewData = review;
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, _init?: RequestInit) => {
			const url = String(input);
			if (url.includes("/api/areas")) return json([]);
			if (url.includes("/api/live")) return json({ runs: liveRuns });
			if (url.includes("/api/phase/merge"))
				return new Response(JSON.stringify(mergeReply.body), {
					status: mergeReply.status,
					headers: { "content-type": "application/json" },
				});
			if (url.includes("/api/phase/review")) return json(reviewData);
			if (url.includes("/api/phase")) return json(current);
			return json(snapshot);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
	window.location.hash = hash;
	const module = await import("../../App.svelte");
	mounted = mount(module.default as Component, { target: document.body });
	await settle();
	return fetchMock;
}

const PAGE = "#/phase/dashboard/phase-overview";

async function visit(hash: string) {
	window.location.hash = hash;
	window.dispatchEvent(new HashChangeEvent("hashchange"));
	await settle();
}

function text(selector: string): string {
	return document.querySelector(`main ${selector}`)?.textContent ?? "";
}

function selectedTabs(): (string | null)[] {
	return [...document.querySelectorAll("main [data-phase-tab]")]
		.filter((el) => el.getAttribute("aria-selected") === "true")
		.map((el) => el.getAttribute("data-phase-tab"));
}

describe("phase page", () => {
	it("R1 the phase route renders in the main pane and not in a dialog", async () => {
		await mountApp(PAGE);
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector('[role="dialog"]')).toBeNull();
	});

	it("R1 the header shows the title and state", async () => {
		await mountApp(PAGE);
		expect(text("[data-phase-title]").trim()).toBe("Phase overview UI");
		expect(text("[data-phase-state]")).toMatch(/in progress/i);
	});

	it("R1 the stepper shows six stages with the current one marked", async () => {
		await mountApp(PAGE);
		const steps = [...document.querySelectorAll("main [data-stage]")];
		expect(steps.map((el) => el.getAttribute("data-stage"))).toEqual([
			"plan",
			"build",
			"verify",
			"land",
			"merge",
			"close",
		]);
		expect(steps.map((el) => el.getAttribute("data-state"))).toEqual([
			"done",
			"current",
			"pending",
			"pending",
			"pending",
			"pending",
		]);
		expect(steps[0]?.querySelector(".sr-only")?.textContent?.trim()).toBe(
			"done",
		);
	});

	it("R1 the page shows the Next line and the PR fallback", async () => {
		await mountApp(PAGE);
		expect(text("[data-phase-next]")).toContain("Wait for the build");
		expect(text("[data-phase-pr]")).toContain("No pull request yet");
	});

	it("hides the Next line and the old blockers while a delivery runs", async () => {
		liveRuns = [liveRun()];
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "build",
					stages: stagesAt("build"),
					blockers: {
						items: ["test-canon fails"],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
		);
		expect(document.querySelector("main [data-phase-title]")).not.toBeNull();
		expect(document.querySelector("main [data-phase-next]")).toBeNull();
		expect(document.querySelector("main [data-phase-blockers]")).toBeNull();
	});

	it("R1 a draft PR shows its badge and the blocker card", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "land",
					stages: stagesAt("land", true),
					pull_request: pullRequest("draft"),
					blockers: {
						items: ["test-canon fails"],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
			pullRequestReview(
				{ number: 170, is_draft: true },
				{ merge_action: null },
			),
		);
		expect(text("[data-phase-pr]")).toContain("#170");
		expect(text("[data-phase-pr]")).toContain("Draft pull request");
		expect(text("[data-phase-blockers]")).toContain("Draft PR blockers");
		expect(text("[data-phase-blockers]")).toContain("test-canon fails");
		expect(
			document
				.querySelector('main [data-stage="land"]')
				?.getAttribute("data-state"),
		).toBe("blocked");
	});

	it("a done phase shows its notes on Overview and what landed on Review", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{
					state: "done",
					blueprint: blueprint({
						outcome: {
							landed: "- shipped **it**",
							deviations: "- one\n- two",
							deferred: "- later",
							met_exit_criteria: "",
						},
					}),
				},
				{
					current: "close",
					stages: stagesAt("done"),
					pull_request: pullRequest("merged", 163),
				},
			),
			pullRequestReview(
				{ number: 163, state: "MERGED" },
				{ merge_action: null },
			),
		);
		expect(text("[data-phase-pr]")).toContain("#163");
		expect(text("[data-phase-pr]")).toContain("Merged into main");
		expect(document.querySelector("main [data-phase-next]")).toBeNull();
		const lists = [...document.querySelectorAll("main [data-outcome-list]")];
		expect(
			lists.map((el) => [
				el.querySelector("h2")?.textContent?.trim(),
				[...el.querySelectorAll("li")].map((li) => li.textContent?.trim()),
			]),
		).toEqual([
			["Worth knowing", ["one", "two"]],
			["Left for later", ["later"]],
		]);
		await visit(`${PAGE}/tab/review`);
		expect(
			document.querySelector("main [data-outcome-landed] strong")?.textContent,
		).toBe("it");
	});

	it("R1 an open phase shows no Outcome", async () => {
		await mountApp(PAGE);
		expect(document.querySelector("main [data-phase-outcome]")).toBeNull();
	});

	it("R3 the page shows the four tabs with one empty panel", async () => {
		await mountApp(PAGE);
		const tabs = [...document.querySelectorAll("main [data-phase-tab]")].map(
			(el) => el.getAttribute("data-phase-tab"),
		);
		expect(tabs).toEqual(["build", "review", "contract", "plan"]);
		const panels = document.querySelectorAll("main [data-phase-panel]");
		expect(panels).toHaveLength(1);
		expect(panels[0]?.getAttribute("data-phase-panel")).toBe("build");
	});

	it("R3 the default tab follows the stage", async () => {
		await mountApp(PAGE);
		expect(selectedTabs()).toEqual(["build"]);
	});

	it("R3 the default tab stays Overview at the merge stage", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{ current: "merge", stages: stagesAt("merge") },
			),
		);
		expect(selectedTabs()).toEqual(["build"]);
	});

	it("R3 a tab in the URL overrides the default", async () => {
		await mountApp(`${PAGE}/tab/plan`);
		expect(selectedTabs()).toEqual(["plan"]);
		expect(
			document
				.querySelector("main [data-phase-panel]")
				?.getAttribute("data-phase-panel"),
		).toBe("plan");
	});

	it("R3 an unknown URL tab falls back to the default", async () => {
		await mountApp(`${PAGE}/tab/decisions`);
		expect(selectedTabs()).toEqual(["build"]);
	});

	it("R3 clicking a tab writes it to the URL", async () => {
		await mountApp(PAGE);
		document
			.querySelector<HTMLElement>('main [data-phase-tab="review"]')
			?.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
		document
			.querySelector<HTMLElement>('main [data-phase-tab="review"]')
			?.click();
		await settle();
		expect(window.location.hash).toBe(`${PAGE}/tab/review`);
	});

	it("R8 a phase without a blueprint shows three read-only sections and no tabs", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{
					blueprint: null,
					body: "Old phase body",
					spec_body: "## Requirements\n\nR1: old spec",
					design_body: "Old design",
				},
				{ current: "build", stages: stagesAt("build") },
			),
		);
		const sections = [
			...document.querySelectorAll("main [data-phase-section]"),
		].map((el) => el.getAttribute("data-phase-section"));
		expect(sections).toEqual(["phase", "specification", "design"]);
		expect(text('[data-phase-section="phase"]')).toContain("Old phase body");
		expect(text('[data-phase-section="specification"]')).toContain("old spec");
		expect(text('[data-phase-section="design"]')).toContain("Old design");
		expect(document.querySelector("main [data-phase-tabs]")).toBeNull();
		expect(document.querySelector("main [data-phase-stepper]")).toBeNull();
		expect(document.querySelector("main [data-requirements]")).toBeNull();
	});

	it("R9 the retired requirement hash opens the phase page", async () => {
		await mountApp("#/requirement/dashboard/phase-overview/R1");
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector('[role="dialog"]')).toBeNull();
		expect(window.location.hash).toBe(PAGE);
	});

	it("R9 the page shows no retired chips, requirement buttons, or task table", async () => {
		await mountApp(PAGE);
		for (const selector of [
			"[data-phase-chips]",
			"[data-phase-reqs]",
			"[data-phase-req]",
			"[data-task-table]",
			"[data-status-tabs]",
			"[data-evidence-board]",
		]) {
			expect(document.querySelector(`main ${selector}`)).toBeNull();
		}
	});

	it("shows the unavailable note when progress is omitted", async () => {
		await mountApp(PAGE, phaseResponse({ blueprint: blueprint() }, null));
		expect(text("[data-progress-unavailable]").trim()).toBe(
			"Phase progress is unavailable.",
		);
	});

	it("groups multiple check blockers into a summary with the names in a panel", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "land",
					stages: stagesAt("land", true),
					pull_request: pullRequest("draft"),
					blockers: {
						items: [
							"missing check-at-head:test-canon: exited 1",
							"missing check-at-head:test-dashboard: no check-run at head",
							"missing reviewer-pass-at-head: no review check-run",
						],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
		);
		expect(text("[data-phase-blockers]")).toContain(
			"2 checks failing or not yet run at HEAD",
		);
		expect(text("[data-phase-blockers]")).toContain(
			"Review not passing — no review check-run",
		);
		const button = document.querySelector<HTMLButtonElement>(
			"main [data-blocker-checks]",
		);
		expect(button?.textContent).toBe("Show 2 checks");
		button?.click();
		await settle();
		const checks = document.querySelector("[data-blocker-check-list]");
		expect(checks?.textContent).toContain("test-canon");
		expect(checks?.textContent).toContain("not run at HEAD");
	});

	it("renders duplicate check blocker names without crashing", async () => {
		await mountApp(
			PAGE,
			phaseResponse(
				{ blueprint: blueprint() },
				{
					current: "land",
					stages: stagesAt("land", true),
					pull_request: pullRequest("draft"),
					blockers: {
						items: [
							"missing check-at-head:test-canon: exited 1",
							"missing check-at-head:test-canon: timed out",
						],
						more: 0,
						shown: [],
						text: "",
					},
				},
			),
		);
		document
			.querySelector<HTMLButtonElement>("main [data-blocker-checks]")
			?.click();
		await settle();
		const items = [
			...document.querySelectorAll("[data-blocker-check-list] li"),
		].map((el) => el.textContent?.trim());
		expect(items).toHaveLength(2);
		expect(items[0]).toContain("test-canon");
		expect(items[0]).toContain("exited 1");
		expect(items[1]).toContain("test-canon");
		expect(items[1]).toContain("timed out");
	});

	it("R29 the page writes nothing to the store", async () => {
		const fetchMock = await mountApp(PAGE);
		for (const tab of ["contract", "plan", "build", "review"]) {
			await visit(`${PAGE}/tab/${tab}`);
		}
		expect(document.querySelector("main [data-phase-page]")).not.toBeNull();
		expect(document.querySelector("main [data-write-action]")).toBeNull();
		const writes = fetchMock.mock.calls.filter(([, init]) => {
			const method = (init?.method ?? "GET").toUpperCase();
			return method !== "GET";
		});
		expect(writes).toEqual([]);
	});
});

describe("pull request card and Review tab", () => {
	const REVIEW_PAGE = `${PAGE}/tab/review`;
	const pending = reviewResponse({
		checks: [
			reviewCheck("test-a", "pass", 20),
			reviewCheck("test-b", "pending", 33),
			reviewCheck("test-c", "missing", null),
		],
		merge_decision: {
			head: REVIEW_HEAD,
			decision: "blocked",
			reasons: [{ kind: "ci-pending", detail: "test-b is running" }],
			pending_ci: true,
			mergeability_checked: true,
		},
	});

	function control(): HTMLButtonElement | null {
		return document.querySelector("main [data-merge-control]");
	}

	it("R9 the card sits above the tabs and shows the checks, review and size", async () => {
		await mountApp(PAGE, building(), reviewResponse());
		const card = document.querySelector("main [data-phase-pr]");
		const tabs = document.querySelector("main [data-phase-tabs]");
		expect(card).not.toBeNull();
		expect(
			(card as Node).compareDocumentPosition(tabs as Node) &
				Node.DOCUMENT_POSITION_FOLLOWING,
		).toBeTruthy();
		const link = document.querySelector<HTMLAnchorElement>(
			"main [data-phase-pr-badge]",
		);
		expect(link?.href).toBe("https://github.com/example/repo/pull/242");
		expect(link?.textContent).toContain("#242");
		expect(text("[data-pr-facts]")).toContain("2 checks passed");
		expect(text("[data-pr-facts]")).toContain("Review passed");
		expect(text("[data-pr-size]")).toContain("+70");
		expect(control()?.textContent?.trim()).toBe("Merge");
	});

	it("R9 the card stays above every tab", async () => {
		await mountApp(PAGE, building(), reviewResponse());
		for (const tab of ["contract", "plan", "build", "review"]) {
			await visit(`${PAGE}/tab/${tab}`);
			expect(document.querySelector("main [data-phase-pr]")).not.toBeNull();
		}
	});

	it("R9 the control reads Enable auto-merge while CI is pending", async () => {
		await mountApp(PAGE, building(), pending);
		expect(control()?.textContent?.trim()).toBe("Enable auto-merge");
		expect(text("[data-pr-facts]")).toContain("1 of 3 checks passed");
	});

	it("R9 a stored request reads Auto-merge on and a click turns it off", async () => {
		const stored = reviewResponse({
			...pending,
			request_state: "requested",
			requested_head: REVIEW_HEAD,
			merge_action: "cancel",
		});
		const fetchMock = await mountApp(PAGE, building(), stored);
		expect(control()?.textContent?.trim()).toBe("Auto-merge on");
		expect(control()?.title).toBe("Click to turn off");
		reviewData = pending;
		control()?.click();
		await settle();
		const post = fetchMock.mock.calls.find(
			([url]) => String(url) === "/api/phase/merge",
		);
		expect(JSON.parse(String(post?.[1]?.body))).toEqual({
			effort: "dashboard",
			phase: "phase-overview",
			head: REVIEW_HEAD,
			action: "cancel",
		});
		expect(control()?.textContent?.trim()).toBe("Enable auto-merge");
	});

	it("R9 a merge request goes to the server and the card reloads", async () => {
		const fetchMock = await mountApp(PAGE, building(), reviewResponse());
		reviewData = reviewResponse({
			request_state: "requested",
			requested_head: REVIEW_HEAD,
			merge_action: "cancel",
		});
		control()?.click();
		await settle();
		const post = fetchMock.mock.calls.find(
			([url]) => String(url) === "/api/phase/merge",
		);
		expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
			action: "merge",
			head: REVIEW_HEAD,
		});
		expect(control()?.textContent?.trim()).toBe("Auto-merge on");
	});

	it("R9 a refused merge request shows its message on the card", async () => {
		mergeReply = { status: 409, body: { error: "Checks changed. Reload." } };
		await mountApp(`${PAGE}/tab/review`, building(), reviewResponse());
		control()?.click();
		await settle();
		expect(text("[data-phase-pr] [data-merge-error]")).toBe(
			"Checks changed. Reload.",
		);
		expect(text("[data-review-verdict]")).toBe("Merge refused");
		expect(control()?.textContent?.trim()).toBe("Merge");
	});

	it("R9 a merge request that fails without a refusal status is labeled failed", async () => {
		mergeReply = {
			status: 500,
			body: { error: "Merge refused: the command crashed." },
		};
		await mountApp(`${PAGE}/tab/review`, building(), reviewResponse());
		control()?.click();
		await settle();
		expect(text("[data-phase-pr] [data-merge-error]")).toBe(
			"Merge refused: the command crashed.",
		);
		expect(text("[data-review-verdict]")).toBe("Merge failed");
		expect(control()?.textContent?.trim()).toBe("Merge");
	});

	it("R9 a blocked phase shows the problem and no control", async () => {
		await mountApp(
			PAGE,
			building(),
			reviewResponse({
				merge_action: null,
				review: {
					verdict: "NEEDS_WORK",
					head: REVIEW_HEAD,
					findings: [
						reviewFinding({
							severity: "major",
							observed: "The close button shows no focus ring.",
							blocking: true,
						}),
					],
				},
				merge_decision: {
					head: REVIEW_HEAD,
					decision: "blocked",
					reasons: [{ kind: "phase-gate", detail: "x" }],
					pending_ci: false,
					mergeability_checked: true,
				},
			}),
		);
		expect(control()).toBeNull();
		expect(
			document
				.querySelector("main [data-phase-pr]")
				?.getAttribute("data-pr-tone"),
		).toBe("bad");
		expect(text("[data-pr-facts]")).toContain("1 problem to fix");
	});

	it("R9 unavailable GitHub data shows no control", async () => {
		await mountApp(
			PAGE,
			building(),
			reviewResponse({
				github_state: "unavailable",
				github_error: "gh timed out",
				pull_request: null,
				merge_action: null,
				merge_decision: null,
			}),
		);
		expect(control()).toBeNull();
		expect(text("[data-pr-message]")).toBe("gh timed out");
	});

	it("R9 a merged phase shows the branch joining main and no control", async () => {
		await mountApp(
			PAGE,
			building(),
			reviewResponse({
				merge_action: null,
				pull_request: {
					...(reviewResponse().pull_request as NonNullable<
						PhaseReviewResponse["pull_request"]
					>),
					state: "MERGED",
					merged_at: "2026-01-05T11:28:00Z",
					merge_commit: "d0a90cd1234",
				},
			}),
		);
		expect(control()).toBeNull();
		expect(text("[data-merged-stats]")).toContain("28 min");
		expect(text("[data-pr-facts]")).toContain("Merged into main");
	});

	it("R9 the Review tab lists Checks, Review, Change, Walkthrough and Screens in order", async () => {
		await mountApp(REVIEW_PAGE, building(), reviewResponse());
		const sections = [
			"[data-review-ci]",
			"[data-review-findings]",
			"[data-review-change]",
			"[data-review-walkthrough]",
			"[data-review-screens]",
		].map((selector) => document.querySelector(`main ${selector}`));
		expect(sections.every((node) => node !== null)).toBe(true);
		for (const [index, node] of sections.slice(1).entries()) {
			expect(
				(sections[index] as Node).compareDocumentPosition(node as Node) &
					Node.DOCUMENT_POSITION_FOLLOWING,
			).toBeTruthy();
		}
		expect(text("[data-review-result]")).toBe("Passed with a note");
		expect(
			[...document.querySelectorAll("main [data-chapter]")].map((el) =>
				el.getAttribute("data-chapter"),
			),
		).toEqual(["areas", "effort"]);
		const shots = [...document.querySelectorAll("main [data-screen] img")];
		expect(shots.length).toBeGreaterThan(0);
		expect(shots.every((img) => img.getAttribute("loading") === "lazy")).toBe(
			true,
		);
	});

	it("R9 the Review tab shows a changed screen before and after, and hides unchanged ones", async () => {
		await mountApp(REVIEW_PAGE, building(), reviewResponse());
		expect(
			[...document.querySelectorAll("main [data-screen]")].map((el) =>
				el.getAttribute("data-screen"),
			),
		).toEqual(["areas", "effort"]);
		expect(text("[data-screen-new]")).toBe("This screen is new");
		document
			.querySelector<HTMLButtonElement>("main [data-show-unchanged]")
			?.click();
		await settle();
		expect(document.querySelector('main [data-screen="home"]')).not.toBeNull();
	});

	it("R9 shows a Review tab error when the merge decision is unknown", async () => {
		const data = reviewResponse();
		const decision = data.merge_decision;
		if (!decision) throw new Error("fixture has no merge decision");
		const raw: { decision: string } = decision;
		raw.decision = "mystery";
		await mountApp(REVIEW_PAGE, building(), data);
		expect(document.querySelector("[data-review-error]")).not.toBeNull();
		expect(text("[data-review-error]")).toContain("Unknown merge decision");
	});

	it("R9 shows reviewer findings without GitHub data", async () => {
		for (const state of [
			"loading",
			"unavailable",
			"no-pull-request",
		] as const) {
			await mountApp(
				REVIEW_PAGE,
				building(),
				reviewResponse({
					github_state: state,
					github_error: state === "unavailable" ? "gh timed out" : null,
					pull_request: null,
					checks: [],
					diff: [],
					media_state: "no-ui-change",
					media: null,
					merge_decision: null,
					merge_action: null,
					review_state: "available",
					review: {
						verdict: "NEEDS_WORK",
						head: REVIEW_HEAD,
						findings: [
							reviewFinding({
								severity: "major",
								observed: "The close button shows no focus ring.",
								blocking: true,
							}),
						],
					},
				}),
			);
			expect(
				document.querySelector('main [data-finding][data-blocking="true"]'),
			).not.toBeNull();
			expect(text("[data-review-findings]")).toContain("shows no focus ring");
			expect(text("[data-review-result]")).toBe("1 problem to fix");
		}
	});

	it("R9 a phase with no UI change shows no Walkthrough and no Screens", async () => {
		await mountApp(
			REVIEW_PAGE,
			building(),
			reviewResponse({ media_state: "no-ui-change", media: null }),
		);
		expect(document.querySelector("main [data-review-ci]")).not.toBeNull();
		expect(document.querySelector("main [data-review-walkthrough]")).toBeNull();
		expect(document.querySelector("main [data-review-screens]")).toBeNull();
	});

	it("R9 a proof link opens the Review tab", async () => {
		await mountApp(`${PAGE}/tab/proof`, building(), reviewResponse());
		expect(selectedTabs()).toEqual(["review"]);
	});

	it("R9 the Review tab keeps stored proof in the collapsed receipt and shows the landed summary", async () => {
		await mountApp(
			REVIEW_PAGE,
			phaseResponse(
				{
					state: "done",
					blueprint: blueprint({
						outcome: {
							landed: "- shipped it",
							deviations: "",
							deferred: "",
							met_exit_criteria: "",
						},
					}),
					proof: {
						id: "p",
						kind: "claims",
						revision: "abcdef1234",
						base: "main",
						sections: [{ title: "Summary", body: "ok" }],
					},
				},
				{ current: "close", stages: stagesAt("done") },
			),
			reviewResponse({
				audit: { passed: 1, total: 2, head: REVIEW_HEAD, base: "base" },
			}),
		);
		expect(text("[data-outcome-landed]")).toContain("shipped it");
		expect(document.querySelector("[data-gate-receipt][open]")).toBeNull();
		expect(text("[data-gate-receipt] > summary")).toContain(
			"1 of 2 checks passed",
		);
		expect(text("[data-packet-meta]")).toContain("claims");
		expect(
			document.querySelector('[data-receipt-section="Summary"]'),
		).not.toBeNull();
		expect(document.querySelector("[data-packet-section]")).toBeNull();
	});

	it("R5 shows a single sandboxed demo and structured proof", async () => {
		await mountApp(
			REVIEW_PAGE,
			building(),
			reviewResponse({
				demo_state: "available",
				demos: reviewDemos(),
				attention: [
					{
						tag: "Notice",
						tone: "warn",
						summary: "Token required",
						details: ["Set the updater token."],
					},
				],
				change_map: [{ name: "Sources", summary: "Handle deleted sources." }],
				audit: { passed: 1, total: 2, head: REVIEW_HEAD, base: "base" },
			}),
		);
		expect(document.querySelector("[data-demo-rail]")).toBeNull();
		expect(
			document.querySelectorAll('[data-review-demos] iframe[sandbox=""]'),
		).toHaveLength(2);
		expect(
			document
				.querySelector("[data-review-demos] iframe")
				?.getAttribute("srcdoc"),
		).toContain("Server error");
		expect(text("[data-review-findings]")).toContain("Token required");
		expect(text("[data-review-change-map]")).toContain("Sources");
		expect(text("[data-gate-receipt] > summary")).toContain(
			"1 of 2 checks passed",
		);
	});

	it.each(["no-demo", "unavailable"] as const)(
		"R5 handles demo state %s",
		async (state) => {
			await mountApp(
				REVIEW_PAGE,
				building(),
				reviewResponse({ demos: null, demo_state: state }),
			);
			expect(document.querySelector("[data-review-demos]")).toBeNull();
			expect(
				Boolean(document.querySelector("[data-review-demo-unavailable]")),
			).toBe(state === "unavailable");
		},
	);

	it("R9 leads with the tour and puts the other changed screens after it", async () => {
		await mountApp(
			REVIEW_PAGE,
			building(),
			reviewResponse({ tour_state: "available", tour: reviewTour() }),
		);
		const tour = document.querySelector("main [data-review-tour]");
		const other = document.querySelector("main [data-review-other-screens]");
		expect(tour).not.toBeNull();
		expect(other).not.toBeNull();
		expect(text("[data-review-tour] h3")).toBe(
			"The Review tab leads with the scenario tour.",
		);
		expect(
			[...document.querySelectorAll("main [data-tour-rail] button strong")].map(
				(node) => node.textContent?.trim(),
			),
		).toEqual([
			"The Review tab leads with the scenario tour.",
			"The Review tab refuses a stale merge.",
		]);
		expect(text("[data-review-other-screens] h2").trim()).toBe(
			"Other screens that changed",
		);
		expect(
			(tour as Node).compareDocumentPosition(other as Node) &
				Node.DOCUMENT_POSITION_FOLLOWING,
		).toBeTruthy();
		expect(document.querySelector("main [data-review-walkthrough]")).toBeNull();
		expect(
			document.querySelectorAll(
				"main [data-review-other-screens] [data-screen]",
			),
		).toHaveLength(2);
		expect(
			document.querySelectorAll(
				"main [data-review-other-screens] [data-show-unchanged]",
			),
		).toHaveLength(0);
		const video = document.querySelector<HTMLVideoElement>(
			"main [data-review-tour] [data-tour-clip]",
		);
		expect(video?.getAttribute("src")).toContain("review-tab.webm");
		expect(
			document.querySelectorAll("main [data-review-tour] [data-tour-image] img")
				.length,
		).toBeGreaterThan(0);
		const rail = document.querySelectorAll<HTMLButtonElement>(
			"main [data-tour-rail] button",
		);
		rail[1]?.click();
		await settle();
		expect(text("[data-review-tour] h3")).toBe(
			"The Review tab refuses a stale merge.",
		);
		expect(
			document
				.querySelector("main [data-review-tour] [data-tour-clip]")
				?.getAttribute("src"),
		).toContain("refused-merge.webm");
		expect(
			document.querySelector(
				'main [data-review-tour] [data-tour-image="refusal"]',
			),
		).not.toBeNull();
	});

	it("R8 shows the screens and no walkthrough player for a capture without a video", async () => {
		await mountApp(
			REVIEW_PAGE,
			building(),
			reviewResponse({
				media_state: "available",
				media: reviewMediaWithoutVideo(),
			}),
		);
		expect(document.querySelector("main [data-review-walkthrough]")).toBeNull();
		expect(document.querySelector("main [data-review-screens]")).not.toBeNull();
		expect(document.querySelector("main [data-review-tour]")).toBeNull();
	});

	it("R8 shows a tour and other screens without a walkthrough player when the capture has no video", async () => {
		await mountApp(
			REVIEW_PAGE,
			building(),
			reviewResponse({
				tour_state: "available",
				tour: reviewTour(),
				media_state: "available",
				media: reviewMediaWithoutVideo(),
			}),
		);
		expect(document.querySelector("main [data-review-tour]")).not.toBeNull();
		expect(
			document.querySelector("main [data-review-other-screens]"),
		).not.toBeNull();
		expect(document.querySelector("main [data-review-walkthrough]")).toBeNull();
	});

	it("R9 keeps the rest of the tab when the tour is unavailable", async () => {
		await mountApp(
			REVIEW_PAGE,
			building(),
			reviewResponse({ tour_state: "unavailable", tour: null }),
		);
		expect(text("[data-review-tour-unavailable]")).toContain(
			"The tour is unavailable for this revision.",
		);
		expect(document.querySelector("main [data-review-tour]")).toBeNull();
		expect(document.querySelector("main [data-review-ci]")).not.toBeNull();
		expect(document.querySelector("main [data-review-screens]")).not.toBeNull();
		expect(
			document.querySelector("main [data-review-walkthrough]"),
		).not.toBeNull();
	});
});
