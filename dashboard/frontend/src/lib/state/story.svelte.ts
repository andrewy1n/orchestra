import { untrack } from "svelte";
import { getJson } from "../../api";
import type { StoryResponse } from "../../api-types";
import { live } from "./live.svelte";
import { polling } from "./polling.svelte";

const STORY_POLL_MS = 2_000;

/** The run story of one phase. Create it while a component starts. */
export class StoryFeed {
	data = $state.raw<StoryResponse | null>(null);
	error = $state("");

	constructor(phase: () => string) {
		$effect(() => {
			const name = phase();
			const running = !!live.run(name);
			polling.generation;
			if (untrack(() => this.data?.phase) !== name) this.data = null;
			const controller = new AbortController();
			let timer: ReturnType<typeof setTimeout> | undefined;
			const load = async (): Promise<void> => {
				try {
					const data = await getJson<StoryResponse>(
						`deliver/story?phase=${encodeURIComponent(name)}`,
						{ signal: controller.signal },
					);
					if (controller.signal.aborted) return;
					if (!data?.steps) throw new Error("The run story has no steps.");
					this.data = data;
					this.error = "";
				} catch (error) {
					if (controller.signal.aborted) return;
					this.error = error instanceof Error ? error.message : String(error);
				}
				if (running) timer = setTimeout(load, STORY_POLL_MS);
			};
			void load();
			return () => {
				controller.abort();
				clearTimeout(timer);
			};
		});
	}
}
