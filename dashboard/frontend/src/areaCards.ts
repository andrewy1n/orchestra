import type { AreaView } from "./api-types";
import { areaHref } from "./detail";
import { firstSentence } from "./hubText";
import { orderedPhases, stopState } from "./milestoneBranch";
import {
	groupPhasesByMilestone,
	isFinished,
	type MilestoneGroup,
} from "./milestones";
import type { ShapeTask } from "./phaseShape";
import type { EffortView, PhaseRow } from "./types";

export interface EffortPhase {
	effort: string;
	phase: PhaseRow;
}

export interface WorkGroup {
	effort: string;
	group: MilestoneGroup;
	tasks: ShapeTask[];
}

export interface AreaCard {
	key: string;
	title: string;
	scope: string;
	icon: string;
	href: string;
	needs: number;
	/** Groups with a phase in progress. */
	active: WorkGroup[];
	planned: EffortPhase[];
}

export interface EffortWork {
	open: WorkGroup[];
	finished: WorkGroup[];
	/** Phases that have no milestone. */
	loose: PhaseRow[];
}

const hasCurrent = ({ group }: WorkGroup): boolean =>
	group.phases.some((phase) => stopState(phase) === "now");

function workGroups(efforts: EffortView[]): WorkGroup[] {
	return efforts.flatMap((view) =>
		groupPhasesByMilestone(view).map((group) => ({
			effort: view.effort,
			group,
			tasks: view.tasks,
		})),
	);
}

function plannedPhases(groups: WorkGroup[]): EffortPhase[] {
	return groups.flatMap(({ effort, group }) =>
		orderedPhases(group.phases)
			.filter((phase) => stopState(phase) === "planned")
			.map((phase) => ({ effort, phase })),
	);
}

export function effortWork(effort: EffortView): EffortWork {
	const groups = workGroups([effort]);
	const milestones = groups.filter(({ group }) => group.milestone);
	const open = milestones.filter(({ group }) => !isFinished(group));
	return {
		open: [
			...open.filter(hasCurrent),
			...open.filter((item) => !hasCurrent(item)),
		],
		finished: milestones.filter(({ group }) => isFinished(group)).reverse(),
		loose: groups
			.filter(({ group }) => !group.milestone)
			.flatMap(({ group }) => group.phases),
	};
}

function plain(scope: string): string {
	return firstSentence(scope.replace(/[*_`]/g, ""), 90);
}

function areaCard(
	base: Pick<AreaCard, "key" | "title" | "scope" | "icon" | "href">,
	efforts: EffortView[],
): AreaCard {
	const groups = workGroups(efforts);
	return {
		...base,
		needs: efforts.reduce((sum, view) => sum + view.needs_you.length, 0),
		active: groups.filter(hasCurrent),
		planned: plannedPhases(groups),
	};
}

export function areaCards(
	groups: { area: AreaView; efforts: EffortView[] }[],
	unplaced: EffortView[],
): AreaCard[] {
	const cards = groups.map(({ area, efforts }) =>
		areaCard(
			{
				key: area.subject,
				title: area.title || area.subject,
				scope: plain(area.scope),
				icon: area.icon,
				href: areaHref(area.subject),
			},
			efforts,
		),
	);
	if (unplaced.length > 0) {
		cards.push(
			areaCard(
				{
					key: "unassigned",
					title: "Unassigned",
					scope: "Efforts without an area.",
					icon: "",
					href: "#/areas/unassigned",
				},
				unplaced,
			),
		);
	}
	return cards;
}
