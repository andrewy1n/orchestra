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
