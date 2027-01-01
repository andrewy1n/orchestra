export interface CheckBlocker {
	name: string;
	detail: string;
}

export interface BlockerDisplay {
	headline: string[];
	checks: CheckBlocker[];
	overflow: string[];
	totalCount: number;
}

const MAX_HEADLINE_ITEMS = 3;
const CHECK_AT_HEAD_RE = /^missing check-at-head:([^:]+?)(?::\s*(.*))?$/i;
const REVIEWER_GATE_RE = /^missing reviewer-pass-at-head(?::\s*(.*))?$/i;
const WORK_ITEMS_RE = /^missing work-items-done(?::\s*(.*))?$/i;
const GENERIC_MISSING_RE = /^missing ([a-z0-9-]+)(?::\s*(.*))?$/i;
const CHECK_LIKE_RE =
	/^((?:test|lint|check|meta|typecheck|format|build|ruff|pyright|vitest|pytest)[-_.a-z0-9]+)\s+(fails|failed(?:\b.*)?|errored(?:\b.*)?|timed out(?:\b.*)?)$/i;

const CI_TIMEOUT = "CI timed out: ";
const CI_CHECK_RE =
	/^(.+?)(?: \(\d+\))?: required CI (?:check is (pending)|result is (missing)|check (failed))$/;

/** One sentence for the CI checks that a merge waits for, or null for other text. */
export function ciNote(raw: string): string | null {
	const timedOut = raw.startsWith(CI_TIMEOUT);
	const waiting: string[] = [];
	const failed: string[] = [];
	const others: string[] = [];
	for (const part of raw.slice(timedOut ? CI_TIMEOUT.length : 0).split("; ")) {
		const match = CI_CHECK_RE.exec(part);
		if (!match) others.push(part);
		else (match[4] ? failed : waiting).push(match[1]);
	}
	if (!waiting.length && !failed.length) return null;
	const named = (names: string[]) =>
		`${names.length} CI ${names.length === 1 ? "check" : "checks"}: ${names.join(", ")}`;
	const notes = [...others];
	if (waiting.length)
		notes.unshift(
			`${timedOut ? "Timed out on" : "Waiting for"} ${named(waiting)}`,
		);
	if (failed.length) notes.unshift(`Failed ${named(failed)}`);
	return notes
		.map((note) => note.charAt(0).toUpperCase() + note.slice(1))
		.join(". ");
}

function humanizeGateName(name: string): string {
	const words = name.replaceAll("-", " ").trim();
	return words ? words[0].toUpperCase() + words.slice(1) : name;
}

function humanizeCheckDetail(detail: string): string {
	const trimmed = detail.trim();
	if (/^no check-run at head$/i.test(trimmed)) return "not run at HEAD";
	return trimmed;
}

function parseCheck(raw: string): CheckBlocker | null {
	const gateMatch = CHECK_AT_HEAD_RE.exec(raw);
	if (gateMatch) {
		return {
			name: gateMatch[1].trim(),
			detail: humanizeCheckDetail(gateMatch[2] ?? ""),
		};
	}
	const checkMatch = CHECK_LIKE_RE.exec(raw);
	if (checkMatch) {
		return {
			name: checkMatch[1].trim(),
			detail: checkMatch[2].trim(),
		};
	}
	return null;
}

export function humanizeBlocker(raw: string): string {
	const trimmed = raw.trim();
	if (!trimmed) return "";
	const ci = ciNote(trimmed);
	if (ci) return ci;
	const check = parseCheck(trimmed);
	if (check) {
		return check.detail ? `${check.name} ${check.detail}` : check.name;
	}
	const reviewMatch = REVIEWER_GATE_RE.exec(trimmed);
	if (reviewMatch) {
		const detail = (reviewMatch[1] ?? "").trim();
		return detail
			? `Review not passing — ${detail}`
			: "Review not passing at HEAD";
	}
	const itemsMatch = WORK_ITEMS_RE.exec(trimmed);
	if (itemsMatch) {
		const detail = (itemsMatch[1] ?? "").trim();
		return detail
			? `Unfinished work items — ${detail}`
			: "Unfinished work items";
	}
	const genericMatch = GENERIC_MISSING_RE.exec(trimmed);
	if (genericMatch) {
		const label = humanizeGateName(genericMatch[1]);
		const detail = (genericMatch[2] ?? "").trim();
		return detail ? `${label} — ${detail}` : label;
	}
	return trimmed;
}

export function summarizeBlockers(items: readonly string[]): BlockerDisplay {
	const checks: CheckBlocker[] = [];
	const others: string[] = [];

	for (const item of items) {
		const trimmed = item.trim();
		if (!trimmed) continue;
		const check = parseCheck(trimmed);
		if (check) {
			checks.push(check);
		} else {
			others.push(humanizeBlocker(trimmed));
		}
	}

	const primary: string[] = [];
	if (checks.length === 1) {
		const only = checks[0];
		primary.push(only.detail ? `${only.name} ${only.detail}` : only.name);
	} else if (checks.length > 1) {
		primary.push(`${checks.length} checks failing or not yet run at HEAD`);
	}
	primary.push(...others);

	return {
		headline: primary.slice(0, MAX_HEADLINE_ITEMS),
		checks: checks.length > 1 ? checks : [],
		overflow: primary.slice(MAX_HEADLINE_ITEMS),
		totalCount: primary.length,
	};
}
