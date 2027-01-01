import { ApiError, getJson } from "../../api";
import type {
	CheckOutputResponse,
	ConversationEntry,
	ConversationResponse,
} from "../../api-types";
import { addPart } from "../screens/story/storyModel";

const CONVERSATION_POLL_MS = 1_500;

export interface ConversationSource {
	phase: string;
	file: string | null;
	running: boolean;
}

/** The messages and tool calls of one agent job. New ones arrive while the job runs. */
export class ConversationFeed {
	entries = $state.raw<ConversationEntry[]>([]);
	status = $state<"loading" | "ready" | "absent" | "error">("loading");
	error = $state("");

	constructor(source: () => ConversationSource) {
		const phase = $derived(source().phase);
		const file = $derived(source().file);
		const running = $derived(source().running);
		let loaded = "";
		let offset = 0;

		$effect(() => {
			const key = `${phase}/${file}`;
			if (key !== loaded) {
				loaded = key;
				offset = 0;
				this.entries = [];
				this.error = "";
				this.status = file ? "loading" : "absent";
			}
			if (!file) return;
			const path = `deliver/conversation?phase=${encodeURIComponent(phase)}&file=${encodeURIComponent(file)}`;
			return poll(running, async (signal) => {
				try {
					const part = await getJson<ConversationResponse>(
						`${path}&offset=${offset}`,
						{ signal },
					);
					if (signal.aborted) return;
					offset = part.offset;
					if (part.entries.length || part.ends.length)
						this.entries = addPart(this.entries, part);
					this.status = "ready";
				} catch (error) {
					if (signal.aborted) return;
					if (error instanceof ApiError && error.status === 404) {
						this.status = running ? "loading" : "absent";
						return;
					}
					this.error = error instanceof Error ? error.message : String(error);
					this.status = "error";
				}
			});
		});
	}
}

export interface CheckSource {
	phase: string;
	run: string | null;
	name: string;
	running: boolean;
}

export class CheckOutputFeed {
	text = $state("");
	truncated = $state(false);
	error = $state("");
	loading = $state(true);

	constructor(source: () => CheckSource) {
		const phase = $derived(source().phase);
		const run = $derived(source().run);
		const name = $derived(source().name);
		const running = $derived(source().running);
		let loaded = "";

		$effect(() => {
			const key = `${phase}/${run}/${name}`;
			if (key !== loaded) {
				loaded = key;
				this.text = "";
				this.truncated = false;
				this.error = "";
				this.loading = true;
			}
			if (!run || !name) {
				this.loading = false;
				return;
			}
			const path = `deliver/check?phase=${encodeURIComponent(phase)}&run=${encodeURIComponent(run)}&name=${encodeURIComponent(name)}`;
			return poll(running, async (signal) => {
				try {
					const data = await getJson<CheckOutputResponse>(path, { signal });
					if (signal.aborted) return;
					this.text = data.text;
					this.truncated = data.truncated;
					this.error = "";
				} catch (error) {
					if (signal.aborted) return;
					this.error = error instanceof Error ? error.message : String(error);
				}
				this.loading = false;
			});
		});
	}
}

function poll(
	repeat: boolean,
	load: (signal: AbortSignal) => Promise<void>,
): () => void {
	const controller = new AbortController();
	let timer: ReturnType<typeof setTimeout> | undefined;
	const turn = async (): Promise<void> => {
		await load(controller.signal);
		if (repeat && !controller.signal.aborted)
			timer = setTimeout(turn, CONVERSATION_POLL_MS);
	};
	void turn();
	return () => {
		controller.abort();
		clearTimeout(timer);
	};
}
