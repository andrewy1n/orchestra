import { tick } from "svelte";
import { getJson } from "../../api";
import { type LeafTarget, leafTarget } from "../../detail";
import { detailView } from "../../detailView";
import { defaultPhase } from "../../efforts";
import type { RefContext } from "../../links";
import { routePhase } from "./areas";
import { polling } from "./polling.svelte";
import { linkContext } from "./refs";
import { navigation } from "./route.svelte";

class OverlayState {
	detailPayload: unknown = $state(null);
	detailError = $state("");
	detailLoading = $state(false);

	target: LeafTarget | null = $derived(leafTarget(navigation.route));

	linkCtx: RefContext | null = $derived.by(() => {
		const route = navigation.route;
		const effort = polling.effort;
		const efforts = polling.snapshot?.efforts ?? [];
		const effortName = effort?.effort ?? polling.selectedEffort ?? null;
		const view = efforts.find((row) => row.effort === effortName);
		const phaseSubject =
			routePhase(route, efforts)?.phase.subject ??
			(view ? defaultPhase(view) : null);
		return linkContext(effortName, phaseSubject, this.detailPayload);
	});

	overlayView = $derived.by(() => {
		if (!this.target || !this.detailPayload) return null;
		return detailView(this.target.kind, this.detailPayload);
	});

	reset() {
		this.detailPayload = null;
		this.detailError = "";
		this.detailLoading = false;
	}
}

export const overlay = new OverlayState();

export function bindOverlay() {
	overlay.reset();

	$effect(() => {
		const next = overlay.target;
		if (!next) {
			overlay.detailPayload = null;
			overlay.detailError = "";
			overlay.detailLoading = false;
			return;
		}
		let cancelled = false;
		overlay.detailPayload = null;
		overlay.detailError = "";
		overlay.detailLoading = true;
		void getJson<unknown>(next.apiPath)
			.then((data) => {
				if (!cancelled) {
					overlay.detailPayload = data;
					overlay.detailError = "";
					overlay.detailLoading = false;
				}
			})
			.catch((err: unknown) => {
				if (!cancelled) {
					overlay.detailPayload = null;
					overlay.detailError =
						err instanceof Error ? err.message : String(err);
					overlay.detailLoading = false;
				}
			});
		return () => {
			cancelled = true;
		};
	});

	let restoreFocus: HTMLElement | null = null;
	let focusLock = "";

	$effect(() => {
		const target = overlay.target;
		const key = target ? `detail:${target.kind}` : "";
		if (key === focusLock) return;
		const prev = focusLock;
		focusLock = key;
		if (!key) {
			const back = restoreFocus;
			restoreFocus = null;
			if (prev) queueMicrotask(() => back?.focus());
			return;
		}
		if (!prev) {
			const active = document.activeElement;
			if (active instanceof HTMLElement) restoreFocus = active;
		}
		void tick().then(() => {
			document.querySelector<HTMLElement>('[data-act="close-detail"]')?.focus();
		});
	});
}
