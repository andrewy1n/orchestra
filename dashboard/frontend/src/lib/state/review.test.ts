import { afterEach, describe, expect, it, vi } from "vitest";
import { reviewResponse } from "../../testing/reviewFixture";
import { phase } from "./phase.svelte";
import { ReviewState } from "./review.svelte";
import { navigation } from "./route.svelte";

function json(data: unknown): Response {
	return new Response(JSON.stringify(data), {
		status: 200,
		headers: { "content-type": "application/json" },
	});
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("review state", () => {
	it("keeps an action error while the pull request state is the same", async () => {
		const open = reviewResponse();
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(json(open))
			.mockResolvedValueOnce(json(open));
		vi.stubGlobal("fetch", fetchMock);
		const state = new ReviewState();
		state.key = "e2e-bp/bp-build";
		await state.load(state.key, "phase/review?x");
		state.actionError = "stale head abc; pull request head is def.";
		state.actionErrorAction = "merge";
		state.actionErrorStatus = 409;
		await state.load(state.key, "phase/review?x");
		expect(state.actionError).toBe("stale head abc; pull request head is def.");
		expect(state.actionErrorAction).toBe("merge");
		expect(state.actionErrorStatus).toBe(409);
	});

	it("clears an action error when the pull request state changes", async () => {
		const open = reviewResponse();
		const pull = open.pull_request;
		if (!pull) throw new Error("fixture has no pull request");
		const merged = reviewResponse({
			pull_request: {
				...pull,
				state: "MERGED",
				merged_at: "2026-01-05T11:28:00Z",
				merge_commit: "d0a90cd1234",
			},
			merge_action: null,
		});
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(json(open))
			.mockResolvedValueOnce(json(open))
			.mockResolvedValueOnce(json(merged));
		vi.stubGlobal("fetch", fetchMock);
		const state = new ReviewState();
		state.key = "e2e-bp/bp-build";
		await state.load(state.key, "phase/review?x");
		state.actionError = "stale head abc; pull request head is def.";
		state.actionErrorAction = "merge";
		state.actionErrorStatus = 409;
		await state.load(state.key, "phase/review?x");
		expect(state.actionError).not.toBe("");
		await state.load(state.key, "phase/review?x");
		expect(state.data?.pull_request?.state).toBe("MERGED");
		expect(state.actionError).toBe("");
		expect(state.actionErrorAction).toBe("");
		expect(state.actionErrorStatus).toBeNull();
	});

	it("records which action failed and clears the error fields on reset", () => {
		const state = new ReviewState();
		state.actionError = "Failed to fetch";
		state.actionErrorAction = "cancel";
		state.actionErrorStatus = null;
		state.reset();
		expect(state.actionError).toBe("");
		expect(state.actionErrorAction).toBe("");
		expect(state.actionErrorStatus).toBeNull();
	});

	it("stores the HTTP status from a refused merge instead of the message text", async () => {
		window.location.hash = "#/phase/e2e-bp/bp-build";
		navigation.reset();
		expect(phase.page).toEqual({
			effort: "e2e-bp",
			phase: "bp-build",
			tab: undefined,
		});
		const open = reviewResponse();
		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/phase/merge")) {
				return new Response(
					JSON.stringify({
						error:
							"stale head abc; pull request head is def and worktree head is def",
					}),
					{
						status: 409,
						headers: { "content-type": "application/json" },
					},
				);
			}
			return json(open);
		});
		vi.stubGlobal("fetch", fetchMock);
		const state = new ReviewState();
		state.key = "e2e-bp/bp-build";
		await state.load(state.key, "phase/review?x");
		await state.act({
			kind: "merge",
			label: "Merge",
			title: "Merge",
			action: "merge",
			head: open.pull_request?.head_sha ?? "",
		});
		expect(state.actionError).toBe(
			"stale head abc; pull request head is def and worktree head is def",
		);
		expect(state.actionErrorAction).toBe("merge");
		expect(state.actionErrorStatus).toBe(409);
	});

	it("stores a missing status when the merge request fails without an API error", async () => {
		window.location.hash = "#/phase/e2e-bp/bp-build";
		navigation.reset();
		const open = reviewResponse();
		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.includes("/api/phase/merge")) {
				throw new Error("Failed to fetch");
			}
			return json(open);
		});
		vi.stubGlobal("fetch", fetchMock);
		const state = new ReviewState();
		state.key = "e2e-bp/bp-build";
		await state.load(state.key, "phase/review?x");
		await state.act({
			kind: "merge",
			label: "Merge",
			title: "Merge",
			action: "merge",
			head: open.pull_request?.head_sha ?? "",
		});
		expect(state.actionError).toBe("Failed to fetch");
		expect(state.actionErrorAction).toBe("merge");
		expect(state.actionErrorStatus).toBeNull();
	});
});
