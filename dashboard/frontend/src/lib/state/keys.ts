import { effortHref, leafTarget, openHash } from "../../detail";
import { currentRoute } from "../../router";
import { inspector } from "./inspector.svelte";
import { openScreen } from "./openScreen.svelte";
import { overlay } from "./overlay.svelte";
import { leaveHref } from "./polling.svelte";

export function handleKey(
	event: KeyboardEvent,
	toggleTheme: () => void,
	openPalette: () => void,
) {
	if (
		(event.metaKey || event.ctrlKey) &&
		!event.altKey &&
		event.key.toLowerCase() === "k"
	) {
		if (!overlay.pendingWrite && !leafTarget(currentRoute())) {
			event.preventDefault();
			openPalette();
		}
		return;
	}
	const target = event.target;
	if (target instanceof HTMLElement && target.closest("[role='menu']")) return;
	const typing =
		target instanceof HTMLElement &&
		Boolean(
			target.closest("input, textarea, select, [contenteditable='true']"),
		);
	if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey) {
		if (!typing && !overlay.pendingWrite && !leafTarget(currentRoute())) {
			event.preventDefault();
			openPalette();
			return;
		}
	}
	if (event.key === "t" && !event.metaKey && !event.ctrlKey && !event.altKey) {
		if (typing) return;
		if (overlay.pendingWrite || leafTarget(currentRoute())) return;
		event.preventDefault();
		toggleTheme();
		return;
	}
	if (event.key !== "Escape") return;
	if (
		inspector.expanded ||
		openScreen.name ||
		(target instanceof HTMLElement && target.closest("[data-build-drawer]"))
	)
		return;
	if (overlay.pendingWrite) return;
	const current = currentRoute();
	if (leafTarget(current)) return;
	if (current.name === "journal") {
		openHash(leaveHref());
		return;
	}
	if (
		(current.name === "phase" || current.name === "milestone") &&
		current.parts[1]
	) {
		openHash(effortHref(current.parts[1]));
	}
}
