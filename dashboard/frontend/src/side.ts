import type { BacklogSummary } from "./api-types";
import type { EffortView } from "./types";

/** Open backlog items for an effort (snapshot already prefers open). */
export function openBacklog(effort: EffortView | null): BacklogSummary[] {
	if (!effort?.backlog) return [];
	return effort.backlog.filter((item) => item.status === "open");
}
