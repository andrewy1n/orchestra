import type { MilestoneRow } from "./api-types";
import { defaultPhase } from "./efforts";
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

/**
 * Milestone subjects that should start expanded.
 * Groups start collapsed; only the milestone that contains the default
 * phase opens.
 */
export function initialExpandedMilestones(effort: EffortView): Set<string> {
	const focus = defaultPhase(effort);
	const expanded = new Set<string>();
	if (focus) {
		const phase = effort.phases.find((row) => row.subject === focus);
		if (phase?.milestone) expanded.add(phase.milestone);
	}
	return expanded;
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
		label: `Exit criteria · ${met} of ${criteria.length} recorded as met`,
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
