import type { MilestoneRow } from "./api-types";
import type { EffortView, PhaseRow } from "./types";

/** One milestone (or Ungrouped) bucket of phases for the Phases block. */
export interface MilestoneGroup {
	/** Milestone subject, or `""` for Ungrouped. */
	key: string;
	title: string;
	milestone: MilestoneRow | null;
	phases: PhaseRow[];
}

/**
 * Group phases under snapshot milestones (order preserved), then Ungrouped.
 * Phases with no `milestone` land in Ungrouped when that bucket is non-empty.
 */
export function groupPhasesByMilestone(effort: EffortView): MilestoneGroup[] {
	const milestones = effort.milestones ?? [];
	const byKey = new Map<string, PhaseRow[]>();
	for (const phase of effort.phases) {
		const key = phase.milestone || "";
		const list = byKey.get(key);
		if (list) list.push(phase);
		else byKey.set(key, [phase]);
	}
	const groups: MilestoneGroup[] = milestones.map((milestone) => ({
		key: milestone.subject,
		title: milestone.title || milestone.subject,
		milestone,
		phases: byKey.get(milestone.subject) ?? [],
	}));
	const ungrouped = byKey.get("") ?? [];
	if (ungrouped.length > 0) {
		groups.push({
			key: "",
			title: "Ungrouped",
			milestone: null,
			phases: ungrouped,
		});
	}
	return groups;
}

/** Text beside a group title: state and phase count, or the count alone for Ungrouped. */
export function groupMeta(group: MilestoneGroup): string {
	const { milestone, phases } = group;
	if (!milestone)
		return `${phases.length} ${phases.length === 1 ? "phase" : "phases"}`;
	const state = String(milestone.state || "").replaceAll("_", " ");
	return [state, `${milestone.done}/${milestone.total}`]
		.filter(Boolean)
		.join(", ");
}

export function isFinished(group: MilestoneGroup): boolean {
	return group.milestone?.state === "done";
}

/** Groups with open work. Ungrouped keeps only its unfinished phases. */
export function unfinishedGroups(groups: MilestoneGroup[]): MilestoneGroup[] {
	return groups
		.filter((group) => !isFinished(group))
		.map((group) =>
			group.milestone
				? group
				: {
						...group,
						phases: group.phases.filter((phase) => phase.state !== "done"),
					},
		)
		.filter((group) => group.milestone || group.phases.length > 0);
}

/** What `unfinishedGroups` leaves out, or an empty string for nothing. */
export function finishedSummary(groups: MilestoneGroup[]): string {
	const milestones = groups.filter(isFinished).length;
	const phases = groups
		.filter((group) => !group.milestone)
		.flatMap((group) => group.phases)
		.filter((phase) => phase.state === "done").length;
	const parts = [
		milestones &&
			`${milestones} finished milestone${milestones === 1 ? "" : "s"}`,
		phases && `${phases} ungrouped done phase${phases === 1 ? "" : "s"}`,
	];
	return parts.filter(Boolean).join(" and ");
}

export interface GoalItem {
	title: string;
	body: string;
}

export interface GoalSection {
	title: string;
	body: string;
	/** One entry per list item, or null unless every item opens with a bold title. */
	items: GoalItem[] | null;
}

function titledItems(body: string): GoalItem[] | null {
	const items: string[][] = [];
	for (const line of body.trim().split("\n")) {
		const bullet = /^[-*]\s+(.*)$/.exec(line);
		if (bullet) items.push([bullet[1] ?? ""]);
		else if (items.length && (!line.trim() || /^\s/.test(line)))
			items.at(-1)?.push(line.replace(/^ {1,2}/, ""));
		else return null;
	}
	const titled: GoalItem[] = [];
	for (const item of items) {
		const match = /^\*\*(.+?)\*\*[.:]?\s*([\s\S]*)$/.exec(item.join("\n"));
		if (!match) return null;
		titled.push({
			title: (match[1] ?? "").replace(/[.:]$/, ""),
			body: (match[2] ?? "").trim(),
		});
	}
	return titled;
}

/** Split a milestone goal into its opening text and its `###` sections. */
export function goalView(goal: string): {
	intro: string;
	sections: GoalSection[];
} {
	const intro: string[] = [];
	const sections: { title: string; lines: string[] }[] = [];
	let fenced = false;
	for (const line of goal.split("\n")) {
		if (/^\s*```/.test(line)) fenced = !fenced;
		const heading = fenced ? null : /^###\s+(.+)$/.exec(line);
		if (heading) sections.push({ title: heading[1] ?? "", lines: [] });
		else (sections.at(-1)?.lines ?? intro).push(line);
	}
	return {
		intro: intro.join("\n").trim(),
		sections: sections.map(({ title, lines }) => {
			const body = lines.join("\n").trim();
			return { title, body, items: titledItems(body) };
		}),
	};
}

export interface CriterionView {
	text: string;
	met: boolean;
	mark: "met" | "not recorded";
}

export interface ExitCriteriaView {
	met: number;
	total: number;
	label: string;
	items: CriterionView[];
}

export const NO_OUTCOME_NOTE =
	"No Outcome. This phase closed before Outcomes existed.";

/** Exit criteria with a met count, or null when the milestone has none. */
export function exitCriteriaView(
	milestone: MilestoneRow | null,
): ExitCriteriaView | null {
	const criteria = milestone?.exit_criteria ?? [];
	if (criteria.length === 0) return null;
	const met = criteria.filter((criterion) => criterion.met).length;
	return {
		met,
		total: criteria.length,
		label: `${met} of ${criteria.length} recorded as met`,
		items: criteria.map((criterion) => ({
			text: criterion.text,
			met: criterion.met,
			mark: criterion.met ? "met" : "not recorded",
		})),
	};
}

export interface MilestonePhaseEntry {
	phase: PhaseRow;
	landed: string;
	noOutcome: boolean;
}

/** Phases of a milestone group, newest first, each with its Outcome state. */
export function milestonePhaseEntries(
	group: MilestoneGroup,
	phases: PhaseRow[] = group.phases,
): MilestonePhaseEntry[] {
	const outcomes = new Map(
		(group.milestone?.phases ?? []).map((entry) => [entry.subject, entry]),
	);
	return phases
		.slice()
		.sort((a, b) => b.ordinal - a.ordinal)
		.map((phase) => {
			const outcome = outcomes.get(phase.subject)?.outcome ?? null;
			const landed = outcome?.landed.trim() ?? "";
			return {
				phase,
				landed,
				noOutcome: outcome === null && phase.state === "done",
			};
		});
}
