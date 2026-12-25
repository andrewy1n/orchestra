import type { ShippedChange, ShippedPhase } from "../../../api-types";

const SHOWN_SCOPES = 5;
const REST = "rest";

export interface ChangeFilter {
	value: string;
	label: string;
	count: number;
}

export interface ShippedDay {
	key: string;
	label: string;
	newest: number;
	count: number;
	phases: { change: ShippedChange; phase: ShippedPhase }[];
	features: ShippedChange[];
	fixes: ShippedChange[];
	others: ShippedChange[];
	internal: ShippedChange[];
}

export function sentenceCase(text: string): string {
	return text.charAt(0).toUpperCase() + text.slice(1);
}

function shownScopes(changes: ShippedChange[]): [string, number][] {
	const counts = new Map<string, number>();
	for (const { scope } of changes)
		if (scope) counts.set(scope, (counts.get(scope) ?? 0) + 1);
	return [...counts]
		.sort(([a, one], [b, two]) => two - one || a.localeCompare(b))
		.slice(0, SHOWN_SCOPES);
}

export function changeFilters(changes: ShippedChange[]): ChangeFilter[] {
	const phases = changes.filter(({ phase }) => phase).length;
	const scopes = shownScopes(changes.filter(({ phase }) => !phase));
	const named = scopes.reduce((sum, [, count]) => sum + count, phases);
	return [
		{ value: "all", label: "All", count: changes.length },
		{ value: "phases", label: "Phases", count: phases },
		...scopes.map(([scope, count]) => ({
			value: `scope:${scope}`,
			label: sentenceCase(scope),
			count,
		})),
		{ value: REST, label: "Other", count: changes.length - named },
	].filter(({ value, count }) => value === "all" || count > 0);
}

export function filterChanges(
	changes: ShippedChange[],
	filter: string,
): ShippedChange[] {
	if (filter === "all") return changes;
	const listed = new Set(changeFilters(changes).map(({ value }) => value));
	return changes.filter((change) => {
		const own = change.phase ? "phases" : `scope:${change.scope}`;
		return filter === REST ? !listed.has(own) : own === filter;
	});
}

export function shippedDays(changes: ShippedChange[]): ShippedDay[] {
	const days: ShippedDay[] = [];
	for (const change of changes) {
		const merged = new Date(change.merged_at);
		const key = merged.toDateString();
		let day = days.at(-1);
		if (day?.key !== key) {
			day = {
				key,
				label: merged.toLocaleDateString("en-US", {
					weekday: "long",
					month: "short",
					day: "numeric",
				}),
				newest: merged.getTime(),
				count: 0,
				phases: [],
				features: [],
				fixes: [],
				others: [],
				internal: [],
			};
			days.push(day);
		}
		day.count += 1;
		if (change.phase) day.phases.push({ change, phase: change.phase });
		else if (change.kind === "feature") day.features.push(change);
		else if (change.kind === "fix") day.fixes.push(change);
		else if (change.kind === "internal") day.internal.push(change);
		else day.others.push(change);
	}
	return days;
}

/** The first day with nothing newer than the last visit, when newer days come before it. */
export function seenDay(days: ShippedDay[], lastVisit: number | null): string {
	if (lastVisit === null) return "";
	const at = days.findIndex(({ newest }) => newest <= lastVisit);
	return at > 0 ? (days[at]?.key ?? "") : "";
}

export function requirementsText(phase: ShippedPhase): string {
	const { requirements_proven: proven, requirements_total: total } = phase;
	const noun = total === 1 ? "requirement" : "requirements";
	return proven === total
		? `${total} ${noun} proven`
		: `${proven} of ${total} ${noun} proven`;
}
