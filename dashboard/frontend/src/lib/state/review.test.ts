import { afterEach, describe, expect, it, vi } from "vitest";
import { reviewResponse } from "../../testing/reviewFixture";
import { ReviewState } from "./review.svelte";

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
		state.actionError = "Merge refused: the head changed on GitHub.";
		state.actionErrorAction = "merge";
		await state.load(state.key, "phase/review?x");
		expect(state.actionError).toBe(
			"Merge refused: the head changed on GitHub.",
		);
		expect(state.actionErrorAction).toBe("merge");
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
		state.actionError = "Merge refused: the head changed on GitHub.";
		state.actionErrorAction = "merge";
		await state.load(state.key, "phase/review?x");
		expect(state.actionError).not.toBe("");
		await state.load(state.key, "phase/review?x");
		expect(state.data?.pull_request?.state).toBe("MERGED");
		expect(state.actionError).toBe("");
		expect(state.actionErrorAction).toBe("");
	});

	it("records which action failed and clears both fields on reset", () => {
		const state = new ReviewState();
		state.actionError = "Failed to fetch";
		state.actionErrorAction = "cancel";
		state.reset();
		expect(state.actionError).toBe("");
		expect(state.actionErrorAction).toBe("");
	});
});
