import type { NeedsYouItem } from "./api-types";

export const NEED_KIND_LABELS: Record<NeedsYouItem["kind"], string> = {
	"run-stopped": "Run stopped",
	"pr-awaiting-merge": "Merge PR",
	"merged-awaiting-close": "Run close",
	"draft-pr-blockers": "Fix blockers",
	"blueprint-review": "Review plan",
	"ideas-to-triage": "Triage ideas",
	"repair-sign-off": "Sign off repair",
	"repair-needs-you": "Review repair",
};

export function needTitle(title: string): string {
	return title.replace(/^Unblock draft PR #\d+: /, "");
}
