import type { NeedsYouItem } from "./api-types";

export const NEED_KIND_LABELS: Record<NeedsYouItem["kind"], string> = {
	"pr-awaiting-merge": "Merge PR",
	"merged-awaiting-close": "Run close",
	"draft-pr-blockers": "Fix blockers",
	"blueprint-review": "Review plan",
	"ideas-to-triage": "Triage ideas",
	"milestone-unmet": "Unmet criteria",
};

export function needTitle(title: string): string {
	return title.replace(/^(Unmet exit criteria|Unblock draft PR #\d+): /, "");
}
