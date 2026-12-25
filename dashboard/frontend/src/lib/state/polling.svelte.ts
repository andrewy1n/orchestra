import { untrack } from "svelte";
import { effortHref, phaseHref } from "../../detail";
import { defaultEffort } from "../../efforts";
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

	effort: EffortView | null = $derived.by(() => {
		const snapshot = this.snapshot;
		if (!snapshot) return null;
		if (!this.selectedEffort) return defaultEffort(snapshot.efforts);
		return (
			snapshot.efforts.find((view) => view.effort === this.selectedEffort) ??
			null
		);
	});

	showNeedsInMain = $derived(
		!!this.effort &&
			navigation.route.name !== "journal" &&
			this.effort.needs_you.length > 0,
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
			this.selectedEffort = defaultEffort(data.efforts)?.effort ?? "";
		}
	};

	selectEffort(name: string) {
		this.selectedEffort = name;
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
