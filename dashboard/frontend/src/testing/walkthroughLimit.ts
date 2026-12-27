export const WALKTHROUGH_LIMIT_SECONDS = 120;
export const CAPTURE_BUDGET_MS = 180_000;
export const CAPTURE_TEST_TIMEOUT_MS =
	WALKTHROUGH_LIMIT_SECONDS * 1000 + CAPTURE_BUDGET_MS;

export function assertWalkthroughWithinLimit(elapsedMs: number): void {
	if (elapsedMs > WALKTHROUGH_LIMIT_SECONDS * 1000) {
		throw new Error(
			`walkthrough took ${(elapsedMs / 1000).toFixed(1)} s, over the ${WALKTHROUGH_LIMIT_SECONDS} s limit`,
		);
	}
}
