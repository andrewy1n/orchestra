import { untrack } from "svelte";
import { ApiError, getJson } from "../../api";
import type { TranscriptResponse } from "../../api-types";
import { isLive } from "../screens/phase/buildStatus";
import type { InspectorView } from "../screens/phase/inspectorModel";
import { build } from "./build.svelte";
import { phase } from "./phase.svelte";

export const TRANSCRIPT_POLL_MS = 2000;

export const INSPECTOR_TABS = [
	{ id: "summary", label: "Summary" },
	{ id: "environment", label: "Environment" },
	{ id: "attempts", label: "Attempts" },
	{ id: "transcript", label: "Transcript" },
] as const;

export type InspectorTab = (typeof INSPECTOR_TABS)[number]["id"];

export type TranscriptStatus =
	| "idle"
	| "loading"
	| "ready"
	| "absent"
	| "error";

class InspectorState {
	selectedId: string | null = $state(null);
	view: InspectorView | null = $state(null);
	tab: InspectorTab = $state("summary");
	expanded = $state(false);
	returnFocus: HTMLElement | null = null;
	opener: HTMLElement | null = null;

	transcriptStatus: TranscriptStatus = $state("idle");
	transcriptText = $state("");
	transcriptTruncated = $state(false);
	transcriptError = $state("");

	open = $derived(this.selectedId !== null && this.view !== null);
	transcriptFile = $derived(
		this.view && this.view.kind !== "check" ? this.view.transcript.file : null,
	);
	transcriptRunning = $derived(
		!!this.view &&
			this.view.kind !== "check" &&
			this.view.transcript.running &&
			isLive(build.data),
	);
	effort = $derived(phase.page?.effort ?? "");
	phaseName = $derived(phase.page?.phase ?? "");
	transcriptVisible = $derived(
		this.open &&
			!!this.view &&
			(this.view.kind === "lane" ||
				(this.view.kind === "task" && this.tab === "transcript")),
	);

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

	resetTranscript() {
		this.transcriptStatus = "idle";
		this.transcriptText = "";
		this.transcriptTruncated = false;
		this.transcriptError = "";
	}

	reset() {
		this.close();
		this.tab = "summary";
		this.returnFocus = null;
		this.resetTranscript();
	}
}

export const inspector = new InspectorState();

export function transcriptPath(
	effort: string,
	phaseSubject: string,
	file: string,
): string {
	return `deliver/transcript?effort=${encodeURIComponent(effort)}&phase=${encodeURIComponent(phaseSubject)}&file=${encodeURIComponent(file)}`;
}

export function bindInspector() {
	inspector.reset();
	let controller: AbortController | null = null;
	let loadedKey = "";
	let busy = false;

	function cancel() {
		controller?.abort();
		controller = null;
		busy = false;
	}

	function fetchTail(key: string, path: string, first: boolean) {
		cancel();
		const own = new AbortController();
		controller = own;
		busy = true;
		if (first) inspector.transcriptStatus = "loading";
		void getJson<TranscriptResponse>(path, { signal: own.signal })
			.finally(() => {
				if (controller === own) busy = false;
			})
			.then((data) => {
				if (own.signal.aborted || loadedKey !== key) return;
				inspector.transcriptText = data.text;
				inspector.transcriptTruncated = data.truncated;
				inspector.transcriptError = "";
				inspector.transcriptStatus = "ready";
			})
			.catch((err: unknown) => {
				if (own.signal.aborted || loadedKey !== key) return;
				if (err instanceof ApiError && err.status === 404) {
					inspector.transcriptText = "";
					inspector.transcriptStatus = "absent";
					return;
				}
				inspector.transcriptError =
					err instanceof Error ? err.message : String(err);
				inspector.transcriptStatus = "error";
			});
	}

	$effect(() => {
		const visible = inspector.transcriptVisible;
		const file = inspector.transcriptFile;
		const running = inspector.transcriptRunning;
		const effort = inspector.effort;
		const phaseName = inspector.phaseName;
		if (!visible || !effort || !phaseName || !file) {
			untrack(() => {
				cancel();
				loadedKey = "";
				inspector.resetTranscript();
			});
			return;
		}
		const key = `${effort}/${phaseName}/${file}`;
		const path = transcriptPath(effort, phaseName, file);
		untrack(() => {
			if (key !== loadedKey) {
				loadedKey = key;
				inspector.resetTranscript();
				fetchTail(key, path, true);
			} else if (!running) {
				fetchTail(key, path, false);
			}
		});
		if (!running) return;
		const timer = setInterval(() => {
			if (!busy) fetchTail(key, path, false);
		}, TRANSCRIPT_POLL_MS);
		return () => clearInterval(timer);
	});

	$effect(() => () => {
		cancel();
		loadedKey = "";
		inspector.reset();
	});
}
