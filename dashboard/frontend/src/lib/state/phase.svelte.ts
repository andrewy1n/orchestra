import { untrack } from "svelte";
import { getJson } from "../../api";
import type { PhaseResponse } from "../../api-types";
import { detailTarget, openHash, phaseHref } from "../../detail";
import type { RefContext } from "../../links";
import {
	buildPhaseChrome,
	type PhaseTab,
	payloadPhaseTab,
} from "../../phaseChrome";
import type { EffortView } from "../../types";
import { contractModel } from "../screens/phase/contractModel";
import { proofModel } from "../screens/phase/proofModel";
import { routePhase } from "./areas";
import { polling } from "./polling.svelte";
import { linkContext } from "./refs";
import { navigation } from "./route.svelte";

class PhaseState {
	payload = $state<PhaseResponse | null>(null);
	error = $state("");
	loading = $state(false);

	keptTab: string | undefined = $state(undefined);
	keptFor = $state("");

	page: { effort: string; phase: string; tab?: string } | null = $derived.by(
		() => {
			const route = navigation.route;
			if (route.name === "task") {
				const onPhase = routePhase(route, polling.snapshot?.efforts ?? []);
				return onPhase
					? {
							effort: onPhase.effort.effort,
							phase: onPhase.phase.subject,
							tab: this.keptTab,
						}
					: null;
			}
			if (route.name !== "phase") return null;
			const target = detailTarget(route);
			const effort = route.parts[1];
			const phase = route.parts[2];
			if (!target || !effort || !phase) return null;
			return {
				effort,
				phase,
				tab: target.tab,
			};
		},
	);

	apiPath = $derived(
		this.page
			? `phase?effort=${encodeURIComponent(this.page.effort)}&phase=${encodeURIComponent(this.page.phase)}`
			: "",
	);

	linkCtx: RefContext | null = $derived.by(() => {
		if (!this.page) return null;
		return linkContext(this.page.effort, this.page.phase, this.payload);
	});

	routeEffort: EffortView | null = $derived.by(() => {
		if (!this.page) return null;
		const name = this.page.effort;
		return (
			polling.snapshot?.efforts.find((view) => view.effort === name) ?? null
		);
	});

	routePhase: string | null = $derived(this.page?.phase ?? null);

	routeKey = $derived(
		this.routeEffort && this.routePhase
			? `${this.routeEffort.effort}/${this.routePhase}`
			: "",
	);

	chrome = $derived.by(() => {
		if (!this.page || !this.payload) return null;
		return buildPhaseChrome(this.payload);
	});

	activeTab: PhaseTab = $derived(
		this.payload ? payloadPhaseTab(this.payload, this.page?.tab) : "contract",
	);

	reset() {
		this.keptTab = undefined;
		this.keptFor = "";
		this.payload = null;
		this.error = "";
		this.loading = false;
	}

	async refresh(signal: AbortSignal): Promise<void> {
		const page = this.page;
		const path = this.apiPath;
		if (!page || !path) return;
		const data = await getJson<PhaseResponse>(path, { signal });
		if (!data?.detail) throw new Error(`GET ${path} returned no phase detail`);
		validatePayload(data, page);
		if (!signal.aborted && this.apiPath === path) this.payload = data;
	}

	selectPhaseTab(tab: PhaseTab) {
		if (!this.page) return;
		openHash(phaseHref(this.page.effort, this.page.phase, tab));
	}
}

export const phase = new PhaseState();

function validatePayload(
	data: PhaseResponse,
	page: { effort: string; phase: string } | null,
): void {
	buildPhaseChrome(data);
	const blueprint = data.detail.blueprint;
	if (!blueprint) return;
	contractModel(blueprint, page?.effort ?? "", page?.phase ?? "");
	proofModel(blueprint, data.progress ?? null);
}

export function bindPhase() {
	phase.reset();

	$effect(() => {
		const route = navigation.route;
		const key = phase.routeKey;
		untrack(() => {
			if (route.name === "phase") {
				phase.keptTab = detailTarget(route)?.tab;
				phase.keptFor = key;
			} else if (key !== phase.keptFor) {
				phase.keptTab = undefined;
				phase.keptFor = key;
			}
		});
	});

	$effect(() => {
		const path = phase.apiPath;
		if (!path) {
			phase.reset();
			return;
		}
		let cancelled = false;
		phase.payload = null;
		phase.error = "";
		phase.loading = true;
		void getJson<PhaseResponse>(path)
			.then((data) => {
				if (!data?.detail)
					throw new Error(`GET ${path} returned no phase detail`);
				validatePayload(data, phase.page);
				if (!cancelled) {
					phase.payload = data;
					phase.error = "";
					phase.loading = false;
				}
			})
			.catch((err: unknown) => {
				if (!cancelled) {
					phase.payload = null;
					phase.error = err instanceof Error ? err.message : String(err);
					phase.loading = false;
				}
			});
		return () => {
			cancelled = true;
		};
	});
}
