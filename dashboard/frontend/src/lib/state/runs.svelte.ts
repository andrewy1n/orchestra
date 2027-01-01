import { getJson } from "../../api";
import type {
	RunnerStatus,
	RunnersResponse,
	RunsResponse,
} from "../../api-types";
import { polling } from "./polling.svelte";
import { navigation } from "./route.svelte";

const CLOCK_MS = 30_000;

class RunsState {
	data = $state.raw<RunsResponse | null>(null);
	error = $state("");
	runners = $state.raw<RunnerStatus[]>([]);
	runnersError = $state("");
	now = $state(Date.now());

	reset(): void {
		this.data = null;
		this.error = "";
		this.runners = [];
		this.runnersError = "";
		this.now = Date.now();
	}
}

export const runs = new RunsState();

function isRuns(data: unknown): data is RunsResponse {
	return (
		typeof data === "object" &&
		data !== null &&
		"phases" in data &&
		Array.isArray(data.phases) &&
		"runs" in data &&
		Array.isArray(data.runs)
	);
}

export function bindRuns(): void {
	runs.reset();
	const active = $derived(navigation.route.name === "runs");

	$effect(() => {
		if (!active) return;
		polling.generation;
		let cancelled = false;
		void getJson<RunsResponse>("runs")
			.then((data) => {
				if (cancelled) return;
				runs.now = Date.now();
				runs.data = isRuns(data) ? data : null;
				runs.error = runs.data ? "" : "Unexpected Runs response.";
			})
			.catch((error: unknown) => {
				if (cancelled) return;
				runs.data = null;
				runs.error = error instanceof Error ? error.message : String(error);
			});
		void getJson<RunnersResponse>("runners")
			.then((data) => {
				if (cancelled) return;
				if (!data?.runners) throw new Error("Unexpected runners response.");
				runs.runners = data.runners;
				runs.runnersError = "";
			})
			.catch((error: unknown) => {
				if (cancelled) return;
				runs.runners = [];
				runs.runnersError =
					error instanceof Error ? error.message : String(error);
			});
		return () => {
			cancelled = true;
		};
	});

	$effect(() => {
		if (!active) return;
		const timer = setInterval(() => {
			runs.now = Date.now();
		}, CLOCK_MS);
		return () => clearInterval(timer);
	});
}
