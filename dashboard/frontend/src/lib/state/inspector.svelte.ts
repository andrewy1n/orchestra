import type { InspectorView } from "../screens/phase/inspectorModel";
import { phase } from "./phase.svelte";

export const INSPECTOR_TABS = [
	{ id: "summary", label: "Summary" },
	{ id: "environment", label: "Environment" },
	{ id: "attempts", label: "Attempts" },
	{ id: "transcript", label: "Transcript" },
] as const;

export type InspectorTab = (typeof INSPECTOR_TABS)[number]["id"];

class InspectorState {
	selectedId: string | null = $state(null);
	view: InspectorView | null = $state(null);
	tab: InspectorTab = $state("summary");
	expanded = $state(false);
	returnFocus: HTMLElement | null = null;
	opener: HTMLElement | null = null;

	open = $derived(this.selectedId !== null && this.view !== null);
	phaseName = $derived(phase.page?.phase ?? "");
	select(id: string) {
		const active = document.activeElement;
		this.opener =
			active instanceof HTMLElement &&
			(active.dataset.inspectorTarget === id || active.dataset.graphNode === id)
				? active
				: null;
		this.selectedId = id;
	}

	close() {
		this.expanded = false;
		this.selectedId = null;
		this.view = null;
		this.opener = null;
	}

	expand() {
		if (!this.open) return;
		const active = document.activeElement;
		this.returnFocus = active instanceof HTMLElement ? active : null;
		this.expanded = true;
	}

	collapse() {
		if (!this.expanded) return;
		this.expanded = false;
		const back = this.returnFocus;
		this.returnFocus = null;
		queueMicrotask(() => back?.focus());
	}

	reset() {
		this.close();
		this.tab = "summary";
		this.returnFocus = null;
	}
}

export const inspector = new InspectorState();

export function bindInspector() {
	inspector.reset();
	$effect(() => () => inspector.reset());
}
