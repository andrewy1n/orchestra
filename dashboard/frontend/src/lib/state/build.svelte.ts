import { untrack } from "svelte";
import { getJson } from "../../api";
import type { DeliverResponse } from "../../api-types";
import { isLive } from "../screens/phase/buildStatus";
import { phase } from "./phase.svelte";
import { polling } from "./polling.svelte";

export const REVALIDATE_TICKS = 3;

class BuildState {
	data = $state<DeliverResponse | null>(null);
	error = $state("");
	loading = $state(false);
	receivedAt = $state(0);
	key = "";

	reset() {
		this.data = null;
		this.error = "";
		this.loading = false;
		this.receivedAt = 0;
		this.key = "";
	}
}

export const build = new BuildState();

export function bindBuild() {
	build.reset();
	let controller: AbortController | null = null;
	let lastGeneration = -1;
	let lastTick = 0;
	let fetchedKey = "";

	function cancel() {
		controller?.abort();
		controller = null;
	}

	function load(key: string, path: string) {
		cancel();
		const own = new AbortController();
		controller = own;
		lastTick = polling.ticks;
		lastGeneration = polling.generation;
		build.loading = build.data === null;
		const query = path.replace(/^phase\?/, "");
		void Promise.all([
			getJson<DeliverResponse>(`deliver?${query}`, {
				signal: own.signal,
			}).then((data) => {
				if (!data?.totals)
					throw new Error(`GET deliver?${query} returned no totals`);
				return data;
			}),
			phase.refresh(own.signal).then(
				() => "",
				(err: unknown) => (err instanceof Error ? err.message : String(err)),
			),
		])
			.then(([data, phaseError]) => {
				if (own.signal.aborted || build.key !== key) return;
				build.data = data;
				build.receivedAt = Date.now();
				build.error = phaseError;
				build.loading = false;
			})
			.catch((err: unknown) => {
				if (own.signal.aborted || build.key !== key) return;
				build.error = err instanceof Error ? err.message : String(err);
				build.loading = false;
			});
	}

	$effect(() => {
		const active =
			phase.activeTab === "build" && !!phase.payload?.detail.blueprint;
		const path = phase.apiPath;
		const generation = polling.generation;
		const ticks = polling.ticks;
		untrack(() => {
			if (!active || !path) {
				cancel();
				build.loading = false;
				fetchedKey = "";
				return;
			}
			if (build.key !== path) {
				build.reset();
				build.key = path;
			}
			if (fetchedKey !== path) {
				fetchedKey = path;
				load(path, path);
				return;
			}
			if (generation !== lastGeneration) {
				load(path, path);
				return;
			}
			if (isLive(build.data) && ticks - lastTick >= REVALIDATE_TICKS) {
				load(path, path);
			}
		});
	});

	$effect(() => () => cancel());
}
