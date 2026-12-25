import type { AreaView } from "../../api-types";
import { areaCards } from "../../areaCards";
import {
	areaHref,
	effortHref,
	journalHref,
	milestoneHref,
	phaseHref,
} from "../../detail";
import { orderedPhases, stopState } from "../../milestoneBranch";
import { groupPhasesByMilestone, isFinished } from "../../milestones";
import { areaSubject, type Route } from "../../router";
import type { EffortView } from "../../types";
import { groupByArea, routeEffort, routeMilestone, routePhase } from "./areas";

export interface SiblingItem {
	key: string;
	label: string;
	href: string;
	current: boolean;
}

export interface SiblingGroup {
	title: string;
	items: SiblingItem[];
}

export interface Siblings {
	label: string;
	position: string;
	groups: SiblingGroup[];
	parent: { label: string; href: string } | null;
}

function siblings(
	label: string,
	noun: string,
	order: string[],
	groups: SiblingGroup[],
	parent: Siblings["parent"] = null,
): Siblings | null {
	if (order.length < 2 && !parent) return null;
	const current = groups
		.flatMap((group) => group.items)
		.find((item) => item.current)?.key;
	return {
		label,
		position: `${noun} ${order.indexOf(current ?? "") + 1} of ${order.length}`,
		groups: groups.filter((group) => group.items.length > 0),
		parent,
	};
}

function areaSiblings(
	current: string,
	efforts: EffortView[],
	areas: AreaView[],
): Siblings | null {
	const { groups, unplaced } = groupByArea(efforts, areas);
	const cards = areaCards(groups, unplaced);
	if (cards.length < 2) return null;
	const pick = (open: boolean): SiblingItem[] =>
		cards
			.filter((card) => card.active.length + card.planned.length > 0 === open)
			.map((card) => ({
				key: card.key,
				label: card.title,
				href: card.href,
				current: card.key === current,
			}));
	return {
		label: "Areas",
		position: String(cards.length),
		groups: [
			{ title: "Open work", items: pick(true) },
			{ title: "No planned work", items: pick(false) },
		].filter((group) => group.items.length > 0),
		parent: { label: "Open the overview", href: "#/areas" },
	};
}

const EFFORT_MENU_ROUTES: ReadonlySet<Route["name"]> = new Set([
	"effort",
	"journal",
	"record",
	"task",
]);

function effortSiblings(
	route: Route,
	efforts: EffortView[],
	areas: AreaView[],
	selected: string,
): Siblings | null {
	if (!EFFORT_MENU_ROUTES.has(route.name)) return null;
	const current = routeEffort(route, efforts, selected);
	if (!current || (current.area && areas.length === 0)) return null;
	const { groups, unplaced } = groupByArea(efforts, areas);
	const owner = groups.find((group) => group.area.subject === current.area);
	const rows = owner?.efforts ?? unplaced;
	const href = route.name === "journal" ? journalHref : effortHref;
	const pick = (finished: boolean): SiblingItem[] =>
		rows
			.filter((view) => view.finished === finished)
			.map((view) => ({
				key: view.effort,
				label: view.effort,
				href: href(view.effort),
				current: view.effort === current.effort,
			}));
	const open = pick(false);
	const done = pick(true);
	return siblings(
		owner ? owner.area.title || owner.area.subject : "Unassigned",
		"Effort",
		[...open, ...done].map((item) => item.key),
		[
			{ title: "Open", items: open },
			{ title: "Done", items: done },
		],
		{
			label: "Open the area",
			href: owner ? areaHref(owner.area.subject) : "#/areas/unassigned",
		},
	);
}

/** The other areas, the efforts of the same area, the phases of the same milestone, or the milestones of the same effort. */
export function routeSiblings(
	route: Route,
	efforts: EffortView[],
	areas: AreaView[],
	selected = "",
): Siblings | null {
	if (route.name === "area") {
		return areaSiblings(areaSubject(route), efforts, areas);
	}
	if (route.name === "areas") {
		return areaSiblings("unassigned", efforts, areas);
	}
	const onPhase = routePhase(route, efforts);
	if (onPhase) {
		const { effort, phase } = onPhase;
		const milestone = effort.milestones?.find(
			(row) => row.subject === phase.milestone,
		);
		const rows = orderedPhases(
			effort.phases.filter(
				(row) => (row.milestone || "") === (phase.milestone || ""),
			),
		);
		const pick = (state: ReturnType<typeof stopState>): SiblingItem[] =>
			rows
				.filter((row) => stopState(row) === state)
				.map((row) => ({
					key: row.subject,
					label: row.title || row.subject,
					href: phaseHref(effort.effort, row.subject),
					current: row.subject === phase.subject,
				}));
		return siblings(
			milestone ? milestone.title || milestone.subject : effort.effort,
			"Phase",
			rows.map((row) => row.subject),
			[
				{ title: "Now", items: pick("now") },
				{ title: "Next", items: pick("planned") },
				{ title: "Done", items: pick("done").reverse() },
			],
			milestone
				? {
						label: "Open the milestone",
						href: milestoneHref(effort.effort, milestone.subject),
					}
				: null,
		);
	}
	const onMilestone = routeMilestone(route, efforts);
	if (!onMilestone) return effortSiblings(route, efforts, areas, selected);
	const { effort, group: current } = onMilestone;
	const groups = groupPhasesByMilestone(effort).filter(
		(group) => group.milestone,
	);
	const pick = (finished: boolean): SiblingItem[] =>
		groups
			.filter((group) => isFinished(group) === finished)
			.map((group) => ({
				key: group.key,
				label: group.title,
				href: milestoneHref(effort.effort, group.key),
				current: group.key === current.key,
			}));
	return siblings(
		effort.effort,
		"Milestone",
		groups.map((group) => group.key),
		[
			{ title: "Open", items: pick(false) },
			{ title: "Done", items: pick(true).reverse() },
		],
	);
}
