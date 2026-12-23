import type { AreaView } from "../../api-types";
import { areaHref, effortHref, phaseHref } from "../../detail";
import { groupPhasesByMilestone, type MilestoneGroup } from "../../milestones";
import {
	areaSubject,
	artifactHref,
	artifactRoute,
	type Route,
} from "../../router";
import type { EffortView, Snapshot } from "../../types";

export interface AreaGroup {
	area: AreaView;
	efforts: EffortView[];
}

export interface AreaRollup {
	efforts: number;
	openIdeas: number;
	needs: number;
}

export interface RailItem {
	key: string;
	label: string;
	href: string;
	current: boolean;
	finished: boolean;
	dormant: boolean;
	needs: number;
}

export interface Rail {
	level: "product" | "area" | "effort" | "phase";
	items: RailItem[];
}

export interface CrumbPart {
	label: string;
	href?: string;
}

const EFFORT_ROUTES: ReadonlySet<string> = new Set([
	"effort",
	"task",
	"phase",
	"record",
	"milestone",
	"journal",
]);

export function groupByArea(
	efforts: EffortView[],
	areas: AreaView[],
): { groups: AreaGroup[]; unplaced: EffortView[] } {
	const known = new Set(areas.map((area) => area.subject));
	return {
		groups: areas.map((area) => ({
			area,
			efforts: efforts.filter((view) => view.area === area.subject),
		})),
		unplaced: efforts.filter((view) => !known.has(view.area)),
	};
}

export function areaRollup(efforts: EffortView[], area: AreaView): AreaRollup {
	const inArea = efforts.filter((view) => view.area === area.subject);
	return {
		efforts: inArea.length,
		openIdeas: area.open_count,
		needs: inArea.reduce((sum, view) => sum + view.needs_you.length, 0),
	};
}

export function routeEffort(
	route: Route,
	efforts: EffortView[],
	selected: string,
): EffortView | null {
	if (!EFFORT_ROUTES.has(route.name)) return null;
	let name = selected;
	if (route.name === "task") {
		const id = route.parts[1] ?? "";
		name =
			efforts.find((view) => view.tasks.some((task) => task.id === id))
				?.effort ?? selected;
	} else if (route.name !== "journal" && route.name !== "record") {
		name = route.parts[1] ?? selected;
	}
	return (
		efforts.find((view) => view.effort === name) ??
		(name ? null : (efforts[0] ?? null))
	);
}

export interface RoutePhase {
	effort: EffortView;
	phase: EffortView["phases"][number];
}

export function routePhase(
	route: Route,
	efforts: EffortView[],
): RoutePhase | null {
	let effortName: string | undefined = route.parts[1];
	let phaseName: string | undefined = route.parts[2];
	if (route.name === "task") {
		const id = route.parts[1];
		const owner = efforts.find((view) =>
			view.tasks.some((task) => task.id === id),
		);
		effortName = owner?.effort;
		phaseName = owner?.tasks.find((task) => task.id === id)?.phase ?? undefined;
	} else if (route.name !== "phase") {
		return null;
	}
	const effort = efforts.find((view) => view.effort === effortName);
	const phase = effort?.phases.find((row) => row.subject === phaseName);
	return effort && phase ? { effort, phase } : null;
}

export interface RouteMilestone {
	effort: EffortView;
	group: MilestoneGroup;
}

export function routeMilestone(
	route: Route,
	efforts: EffortView[],
): RouteMilestone | null {
	if (route.name !== "milestone") return null;
	const effort = efforts.find((view) => view.effort === route.parts[1]);
	if (!effort) return null;
	const group = groupPhasesByMilestone(effort).find(
		(item) => item.milestone && item.key === route.parts[2],
	);
	return group ? { effort, group } : null;
}

export function railItems(
	route: Route,
	snapshot: Snapshot | null,
	areas: AreaView[],
	areasLoaded: boolean,
	selected = "",
): Rail {
	const efforts = snapshot?.efforts ?? [];
	if (route.name === "areas" || route.name === "area") {
		const subject = route.name === "area" ? areaSubject(route) : "";
		const { unplaced } = groupByArea(efforts, areas);
		const items: RailItem[] = areas.map((area) => ({
			key: area.subject,
			label: area.title,
			href: areaHref(area.subject),
			current: route.name === "area" && area.subject === subject,
			finished: false,
			dormant: false,
			needs: areaRollup(efforts, area).needs,
		}));
		if (areasLoaded && unplaced.length > 0) {
			items.push({
				key: "__unassigned__",
				label: "Unassigned",
				href: "#/areas/unassigned",
				current: route.name === "areas" && route.parts[1] === "unassigned",
				finished: false,
				dormant: false,
				needs: unplaced.reduce((sum, view) => sum + view.needs_you.length, 0),
			});
		}
		return {
			level: "area",
			items,
		};
	}
	const onPhase = routePhase(route, efforts);
	if (onPhase) {
		const { effort, phase } = onPhase;
		return {
			level: "phase",
			items: [...effort.phases]
				.sort((a, b) => a.ordinal - b.ordinal)
				.map((row) => ({
					key: row.subject,
					label: row.title || row.subject,
					href: phaseHref(effort.effort, row.subject),
					current: row.subject === phase.subject,
					finished: row.state === "done",
					dormant: false,
					needs: 0,
				})),
		};
	}
	const current = routeEffort(route, efforts, selected);
	if (!current) {
		return {
			level: EFFORT_ROUTES.has(route.name) ? "effort" : "product",
			items: [],
		};
	}
	const known = new Set(areas.map((area) => area.subject));
	const siblings = efforts.filter((view) =>
		known.has(current.area)
			? view.area === current.area
			: !known.has(view.area),
	);
	return {
		level: "effort",
		items: siblings.map((view) => ({
			key: view.effort,
			label: view.effort,
			href: effortHref(view.effort),
			current: view.effort === current.effort,
			finished: view.finished,
			dormant: view.dormant,
			needs: view.needs_you.length,
		})),
	};
}

export function breadcrumbParts(
	route: Route,
	snapshot: Snapshot | null,
	areas: AreaView[],
	selected = "",
): CrumbPart[] {
	const directory: CrumbPart = { label: "Areas", href: "#/areas" };
	const finish = (parts: CrumbPart[]): CrumbPart[] =>
		parts.map((part, index) =>
			index === parts.length - 1 ? { label: part.label } : part,
		);
	if (route.name === "home" || route.name === "ideas") return [];
	if (route.name === "artifacts") {
		const artifact = artifactRoute(route);
		const library: CrumbPart = { label: "Artifacts", href: artifactHref() };
		if (artifact.kind === "library" || artifact.kind === "invalid") return [];
		const subject: CrumbPart = {
			label: artifact.subject,
			href: artifactHref(artifact.subject),
		};
		return finish(
			artifact.kind === "compare"
				? [library, subject, { label: "Compare" }]
				: [library, subject],
		);
	}
	if (route.name === "areas") {
		if (route.parts[1] === "unassigned") {
			return finish([directory, { label: "Unassigned" }]);
		}
		return [];
	}
	if (route.name === "area") {
		const subject = areaSubject(route);
		const title = areas.find((area) => area.subject === subject)?.title;
		return finish([directory, { label: title ?? subject }]);
	}
	const current = routeEffort(route, snapshot?.efforts ?? [], selected);
	if (!current) return finish([directory]);
	const parts = [directory];
	const owner = areas.find((area) => area.subject === current.area);
	if (owner) parts.push({ label: owner.title, href: areaHref(owner.subject) });
	parts.push({ label: current.effort, href: effortHref(current.effort) });
	const onPhase = routePhase(route, snapshot?.efforts ?? []);
	if (onPhase)
		parts.push({ label: onPhase.phase.title || onPhase.phase.subject });
	const onMilestone = routeMilestone(route, snapshot?.efforts ?? []);
	if (onMilestone) parts.push({ label: onMilestone.group.title });
	return finish(parts);
}
