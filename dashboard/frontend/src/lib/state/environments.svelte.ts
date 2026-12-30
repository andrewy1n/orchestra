import { untrack } from "svelte";
import { ApiError, getJson, postJson } from "../../api";
import type {
	EnvironmentActionResponse,
	EnvironmentLogsResponse,
	EnvironmentRow,
	EnvironmentsResponse,
} from "../../api-types";
import { phaseHref } from "../../detail";
import {
	EMPTY_ENVIRONMENTS,
	isEnvironmentsResponse,
	loopbackPreview,
	phaseEnvironment,
} from "../screens/environment/environmentModel";
import { inspector } from "./inspector.svelte";
import { phase } from "./phase.svelte";
import { navigation } from "./route.svelte";

export const ENVIRONMENT_POLL_MS = 2000;

export type EnvironmentLoad = "idle" | "loading" | "ready" | "error";

class EnvironmentsState {
	data = $state<EnvironmentsResponse | null>(null);
	status = $state<EnvironmentLoad>("idle");
	error = $state("");
	stale = $state(false);
	busyId = $state("");
	actionError = $state("");
	logs = $state<Record<string, EnvironmentLogsResponse>>({});
	logError = $state<Record<string, string>>({});
	focus = $state<{ effort: string; phase: string } | null>(null);
	generation = 0;

	rows = $derived(this.data?.environments ?? []);

	reset() {
		this.data = null;
		this.status = "idle";
		this.error = "";
		this.stale = false;
		this.busyId = "";
		this.actionError = "";
		this.logs = {};
		this.logError = {};
		this.focus = null;
		this.generation += 1;
	}

	phaseRow(effort: string, phaseName: string): EnvironmentRow | null {
		return phaseEnvironment(this.rows, effort, phaseName);
	}

	previewUrl(row: EnvironmentRow | null): string {
		if (row === null || row.state !== "healthy") return "";
		return loopbackPreview(row.preview_url);
	}

	requestFocus(effort: string, phaseName: string) {
		this.focus = { effort, phase: phaseName };
	}

	consumeFocus(effort: string, phaseName: string): boolean {
		if (
			this.focus &&
			this.focus.effort === effort &&
			this.focus.phase === phaseName
		) {
			this.focus = null;
			return true;
		}
		return false;
	}

	environmentHref(effort: string, phaseName: string): string {
		return phaseHref(effort, phaseName, "build");
	}
}

export const environments = new EnvironmentsState();

function visibleSurface(): boolean {
	if (
		typeof document !== "undefined" &&
		document.visibilityState === "hidden"
	) {
		return false;
	}
	const route = navigation.route.name;
	if (route === "home") return true;
	if (phase.page) return true;
	return inspector.open;
}

export function bindEnvironments() {
	environments.reset();
	let timer: ReturnType<typeof setInterval> | null = null;
	let inflight = 0;

	async function load(first: boolean) {
		const ticket = ++inflight;
		const generation = environments.generation;
		if (first && environments.status === "idle") {
			environments.status = "loading";
		}
		try {
			const payload = await getJson<unknown>("environments");
			if (ticket !== inflight || generation !== environments.generation) return;
			if (!isEnvironmentsResponse(payload)) {
				throw new Error("Environments response is not a listing");
			}
			environments.data = payload;
			environments.status = "ready";
			environments.error = "";
			environments.stale = false;
		} catch (err: unknown) {
			if (ticket !== inflight || generation !== environments.generation) return;
			environments.error = err instanceof Error ? err.message : String(err);
			if (environments.data) {
				environments.stale = true;
				environments.status = "ready";
			} else {
				environments.status = "error";
			}
		}
	}

	function stopPoll() {
		if (timer !== null) {
			clearInterval(timer);
			timer = null;
		}
	}

	$effect(() => {
		const visible = visibleSurface();
		navigation.route.name;
		phase.page?.effort;
		phase.page?.phase;
		inspector.selectedId;
		if (!visible) {
			untrack(() => stopPoll());
			return;
		}
		untrack(() => {
			void load(environments.data === null);
			stopPoll();
			timer = setInterval(() => {
				if (visibleSurface()) void load(false);
			}, ENVIRONMENT_POLL_MS);
		});
		return () => stopPoll();
	});

	$effect(() => () => {
		stopPoll();
		environments.reset();
	});
}

export async function loadEnvironmentLogs(id: string): Promise<void> {
	const generation = environments.generation;
	try {
		const payload = await getJson<EnvironmentLogsResponse>(
			`environments/${encodeURIComponent(id)}/logs`,
		);
		if (generation !== environments.generation) return;
		environments.logs = { ...environments.logs, [id]: payload };
		const next = { ...environments.logError };
		delete next[id];
		environments.logError = next;
	} catch (err: unknown) {
		if (generation !== environments.generation) return;
		environments.logError = {
			...environments.logError,
			[id]: err instanceof Error ? err.message : String(err),
		};
	}
}

export async function runEnvironmentAction(
	row: EnvironmentRow,
	action: "start" | "stop" | "restart",
	confirm = false,
): Promise<EnvironmentActionResponse | null> {
	if (environments.busyId) {
		environments.actionError = "An environment action is already running";
		return null;
	}
	if (!row.actions.includes(action)) {
		environments.actionError = "That action is not allowed";
		return null;
	}
	const generation = environments.generation;
	const policy = environments.data?.policy_revision ?? "";
	environments.busyId = row.id;
	environments.actionError = "";
	try {
		const result = await postJson<EnvironmentActionResponse>(
			`environments/${encodeURIComponent(row.id)}/actions`,
			{
				action,
				generation: row.generation,
				policy_revision: policy,
				confirm,
			},
		);
		if (generation !== environments.generation) return null;
		if (environments.data) {
			environments.data = {
				...environments.data,
				environments: environments.data.environments.map((item) =>
					item.id === result.environment.id ? result.environment : item,
				),
			};
		}
		return result;
	} catch (err: unknown) {
		if (generation !== environments.generation) return null;
		environments.actionError = err instanceof Error ? err.message : String(err);
		if (err instanceof ApiError && (err.status === 409 || err.status === 403)) {
			try {
				const payload = await getJson<unknown>("environments");
				if (
					generation === environments.generation &&
					isEnvironmentsResponse(payload)
				) {
					environments.data = payload;
					environments.stale = false;
				}
			} catch {
				environments.stale = true;
			}
		}
		return null;
	} finally {
		if (environments.busyId === row.id) environments.busyId = "";
	}
}

export { EMPTY_ENVIRONMENTS };
