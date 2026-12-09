/**
 * Confirm-before-write helpers for the backlog overlay.
 *
 * Action buttons open a confirm control; only that control POSTs.
 * Write errors surface on the page.
 */

export interface ConfirmChoice {
	action: string;
	label: string;
}

export interface PendingWrite {
	effort: string;
	id: string;
	action: string;
	label: string;
}

export const BACKLOG_CHOICES: ConfirmChoice[] = [
	{ action: "promote", label: "Promote" },
	{ action: "dismiss", label: "Dismiss" },
];

/** Backlog id from the detail payload. */
export function backlogId(payload: unknown): string | undefined {
	if (!payload || typeof payload !== "object") return undefined;
	const item = (payload as { item?: unknown }).item;
	if (!item || typeof item !== "object") return undefined;
	const id = (item as { id?: unknown }).id;
	return typeof id === "string" && id ? id : undefined;
}

/** Build the pending confirm state for an action click. */
export function beginWrite(
	effort: string,
	payload: unknown,
	choice: ConfirmChoice,
): PendingWrite | null {
	const id = backlogId(payload);
	if (!id) return null;
	return { effort, id, action: choice.action, label: choice.label };
}

export const DISMISS_REASONS = [
	"duplicate",
	"done-elsewhere",
	"obsolete",
	"wont-do",
	"superseded",
];

const REPLACEMENT_REASONS = new Set(["duplicate", "superseded"]);

export function needsReplacement(reason: string): boolean {
	return REPLACEMENT_REASONS.has(reason);
}

export function isIdeaDismiss(pending: PendingWrite): boolean {
	return pending.action === "dismiss";
}

/** JSON body for POST /api/backlog after confirm. */
export function writeBody(
	pending: PendingWrite,
	reason = "",
	replacedBy = "",
): Record<string, string> {
	const body: Record<string, string> = {
		effort: pending.effort,
		id: pending.id,
		action: pending.action,
	};
	if (isIdeaDismiss(pending)) {
		body.reason = reason;
		const replacement = replacedBy.trim();
		if (replacement && needsReplacement(reason)) body.replaced_by = replacement;
	}
	return body;
}
