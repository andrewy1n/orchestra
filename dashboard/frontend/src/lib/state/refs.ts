import { openHash, taskHref } from "../../detail";
import type { RefContext } from "../../links";
import { renderMarkdown } from "../../markdown";
import { polling } from "./polling.svelte";

export function linkContext(
	effort: string | null,
	phase: string | null,
	detail: unknown,
): RefContext | null {
	const snapshot = polling.snapshot;
	if (!snapshot) return null;
	return {
		snapshot,
		effort,
		phase,
		detail:
			detail && typeof detail === "object"
				? (detail as Record<string, unknown>)
				: null,
	};
}

export function md(body: string, linkCtx: RefContext | null): string {
	return renderMarkdown(body, linkCtx);
}

export function openGraphTask(id: string) {
	if (!id) return;
	openHash(taskHref(id));
}
