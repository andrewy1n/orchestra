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
	let inflightKey = "";
	let lastGeneration = -1;
	let lastTick = 0;
	let fetchedKey = "";

	function cancel() {
		controller?.abort();
		controller = null;
		inflightKey = "";
	}

	function load(key: string, path: string) {
		cancel();
		const own = new AbortController();
		controller = own;
		inflightKey = key;
		lastTick = polling.ticks;
		lastGeneration = polling.generation;
		build.loading = build.data === null;
		if (!path.startsWith("phase?")) {
			throw new Error(`Unexpected phase API path: ${path}`);
		}
		const query = path.slice("phase?".length);
		let pending = 2;
		let deliverOk = false;
		let phaseDone = false;
		let phaseMessage = "";

		function stale(): boolean {
			return own.signal.aborted || build.key !== key;
		}

		function settled() {
			pending -= 1;
			if (pending === 0 && controller === own) {
				controller = null;
				inflightKey = "";
			}
		}

		void getJson<DeliverResponse>(`deliver?${query}`, {
			signal: own.signal,
		})
			.then((data) => {
				if (!data?.totals)
					throw new Error(`GET deliver?${query} returned no totals`);
				return data;
			})
			.then((data) => {
				if (stale()) return;
				deliverOk = true;
				build.data = data;
				build.receivedAt = Date.now();
				build.loading = false;
				build.error = phaseDone ? phaseMessage : "";
				fetchedKey = key;
			})
			.catch((err: unknown) => {
				if (stale()) return;
				build.error = err instanceof Error ? err.message : String(err);
				build.loading = false;
			})
			.finally(settled);

		void phase
			.refresh(own.signal)
			.then(
				() => "",
				(err: unknown) => (err instanceof Error ? err.message : String(err)),
			)
			.then((message) => {
				if (stale()) return;
				phaseDone = true;
				phaseMessage = message;
				if (deliverOk) build.error = message;
			})
			.finally(settled);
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
				fetchedKey = "";
			}
			if (
				controller !== null &&
				inflightKey === path &&
				generation === lastGeneration
			)
				return;
			if (fetchedKey !== path || generation !== lastGeneration) {
				load(path, path);
				return;
			}
			if (isLive(build.data) && ticks - lastTick >= REVALIDATE_TICKS)
				load(path, path);
		});
	});

	$effect(() => () => cancel());
}
