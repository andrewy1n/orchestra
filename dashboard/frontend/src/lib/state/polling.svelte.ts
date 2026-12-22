import { untrack } from "svelte";
import { effortHref, phaseHref } from "../../detail";
import { visibleEfforts } from "../../efforts";
import {
	groupPhasesByMilestone,
	isFinished,
	type MilestoneGroup,
} from "../../milestones";
import { startTokenStream } from "../../poll";
import { effortName } from "../../router";
import { openBacklog } from "../../side";
import type { EffortView, Snapshot } from "../../types";
import { routeEffort, routePhase } from "./areas";
import { navigation } from "./route.svelte";

const JOURNAL_TEASER_KINDS = new Set(["repair", "evaluate"]);

class Polling {
	snapshot = $state<Snapshot | null>(null);
	token = $state("");
	generation = $state(0);
	ticks = $state(0);
	loading = $state(true);
	error = $state("");
	pollError = $state("");

	selectedEffort = $state("");
	showFinished = $state(false);
	showFinishedMilestones = $state(false);
	/** Folds the user changed, keyed by effort and milestone. */
	private milestoneFolds: Record<string, boolean> = $state({});

	rail = $derived(
		this.snapshot
			? visibleEfforts(this.snapshot.efforts, this.showFinished)
			: { shown: [] as EffortView[], hidden: 0 },
	);

	effort: EffortView | null = $derived.by(() => {
		const snapshot = this.snapshot;
		if (!snapshot) return null;
		const name = this.selectedEffort || this.rail.shown[0]?.effort || "";
		return snapshot.efforts.find((view) => view.effort === name) ?? null;
	});

	showNeedsInMain = $derived(
		!!this.effort &&
			navigation.route.name !== "journal" &&
			this.effort.needs_you.length > 0,
	);

	hasMilestones = $derived((this.effort?.milestones?.length ?? 0) > 0);

	milestoneGroups = $derived(
		this.effort && this.hasMilestones
			? groupPhasesByMilestone(this.effort)
			: [],
	);

	backlogItems = $derived(openBacklog(this.effort));

	showJournalTeaser = $derived(
		!!this.effort && JOURNAL_TEASER_KINDS.has(this.effort.kind),
	);

	reset() {
		this.snapshot = null;
		this.token = "";
		this.generation = 0;
		this.ticks = 0;
		this.loading = true;
		this.error = "";
		this.pollError = "";
		this.selectedEffort = "";
		this.showFinished = false;
		this.showFinishedMilestones = false;
		this.milestoneFolds = {};
	}

	applyToken = (token: string): void => {
		if (this.token !== token) this.generation += 1;
		this.token = token;
		this.pollError = "";
	};

	applySnapshot = (data: Snapshot) => {
		this.applyToken(data.token);
		this.snapshot = data;
		this.loading = false;
		this.error = "";
		this.pollError = "";
		if (!this.selectedEffort) {
			const { shown } = visibleEfforts(data.efforts, this.showFinished);
			if (shown[0]) this.selectedEffort = shown[0].effort;
		}
	};

	selectEffort(name: string) {
		this.selectedEffort = name;
	}

	milestoneOpen(effort: string, group: MilestoneGroup): boolean {
		return this.milestoneFolds[`${effort}/${group.key}`] ?? !isFinished(group);
	}

	toggleMilestone(effort: string, group: MilestoneGroup) {
		this.milestoneFolds[`${effort}/${group.key}`] = !this.milestoneOpen(
			effort,
			group,
		);
	}

	start(fetchSnapshot = true): () => void {
		this.loading = fetchSnapshot && this.snapshot === null;
		this.error = "";
		const stream = startTokenStream({
			fetchSnapshot,
			onToken: this.applyToken,
			onTick: () => {
				this.ticks += 1;
			},
			onSnapshot: this.applySnapshot,
			onError: (message) => {
				if (this.loading) {
					this.loading = false;
					this.error = message;
				} else {
					this.pollError = message;
				}
			},
		});
		return () => stream.stop();
	}
}

export const polling = new Polling();

export function bindSnapshotPolling(): void {
	const needsSnapshot = $derived(
		navigation.route.name !== "home" && navigation.route.name !== "ideas",
	);
	$effect(() => {
		const fetchSnapshot = needsSnapshot;
		return untrack(() => polling.start(fetchSnapshot));
	});
}

export function leaveHref(): string {
	const route = navigation.route;
	if (route.name === "task") {
		const onPhase = routePhase(route, polling.snapshot?.efforts ?? []);
		if (onPhase) return phaseHref(onPhase.effort.effort, onPhase.phase.subject);
	}
	const name =
		routeEffort(
			navigation.route,
			polling.snapshot?.efforts ?? [],
			polling.selectedEffort,
		)?.effort ?? polling.selectedEffort;
	return name ? effortHref(name) : "";
}

export function bindPolling() {
	polling.reset();
	navigation.reset();

	$effect(() => {
		const name = effortName(navigation.route);
		if (name && untrack(() => polling.selectedEffort) !== name)
			polling.selectEffort(name);
	});
}
