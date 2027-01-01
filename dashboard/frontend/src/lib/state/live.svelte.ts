import { getJson } from "../../api";
import type { LiveResponse, LiveRun } from "../../api-types";

const LIVE_POLL_MS = 3_000;
const QUIET_POLL_MS = 10_000;

class LiveState {
	runs = $state.raw<LiveRun[]>([]);
	error = $state("");
	/** Seconds since the epoch. It moves once a second while a delivery runs. */
	now = $state(Date.now() / 1000);

	run(phase: string): LiveRun | undefined {
		return this.runs.find((run) => run.phase === phase);
	}

	reset(): void {
		this.runs = [];
		this.error = "";
		this.now = Date.now() / 1000;
	}
}

export const live = new LiveState();

export function bindLive(): void {
	live.reset();

	$effect(() => {
		const controller = new AbortController();
		let timer: ReturnType<typeof setTimeout> | undefined;

		async function load(): Promise<void> {
			if (!document.hidden) {
				try {
					const data = await getJson<LiveResponse>("live", {
						signal: controller.signal,
					});
					live.runs = data.runs ?? [];
					live.error = "";
				} catch (error) {
					if (controller.signal.aborted) return;
					live.runs = [];
					live.error = error instanceof Error ? error.message : String(error);
				}
			}
			if (controller.signal.aborted) return;
			timer = setTimeout(load, live.runs.length ? LIVE_POLL_MS : QUIET_POLL_MS);
		}

		void load();
		return () => {
			controller.abort();
			clearTimeout(timer);
		};
	});

	const ticking = $derived(live.runs.length > 0);
	$effect(() => {
		if (!ticking) return;
		live.now = Date.now() / 1000;
		const timer = setInterval(() => {
			live.now = Date.now() / 1000;
		}, 1_000);
		return () => clearInterval(timer);
	});
}
