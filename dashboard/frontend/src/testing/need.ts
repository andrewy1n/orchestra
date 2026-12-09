import type { NeedsYouItem } from "../api-types";

export function need(
	effort: string,
	href: string,
	title: string,
): NeedsYouItem {
	return {
		kind: "pr-awaiting-merge",
		id: title,
		effort,
		phase: "",
		title,
		text: `${title} now.`,
		prompt: "Run `close p1`.",
		href,
		updated_at: null,
	};
}
