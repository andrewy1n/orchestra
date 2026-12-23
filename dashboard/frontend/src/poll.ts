import { apiUrl, getJson } from "./api";
import type { Snapshot } from "./types";

export const RETRY_MS = 2000;
export const TICK_MS = 2000;

export interface EventSourceLike {
	onmessage: ((event: { data: string }) => void) | null;
	onerror: (() => void) | null;
	close: () => void;
}

export interface TokenStream {
	token: string;
	/** Close the event stream. */
	stop: () => void;
}

export interface TokenStreamOptions {
	fetchSnapshot?: boolean;
	onToken?: (token: string) => void;
	/** Called every TICK_MS while the stream is open. It makes no network request. */
	onTick?: () => void;
	/** Called whenever a fresh snapshot is loaded. */
	onSnapshot: (snapshot: Snapshot) => void;
	/** Called when the stream or a snapshot load fails. */
	onError?: (message: string) => void;
	/** Injected helpers for tests. */
	openEvents?: (url: string) => EventSourceLike;
	getSnapshot?: () => Promise<Snapshot>;
}

function messageOf(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

export function startTokenStream(options: TokenStreamOptions): TokenStream {
	const fetchSnapshot = options.fetchSnapshot ?? true;
	const controller = new AbortController();
	const openEvents =
		options.openEvents ??
		((url: string) => new EventSource(url) as EventSourceLike);
	const getSnapshot =
		options.getSnapshot ??
		(() => getJson<Snapshot>("snapshot", { signal: controller.signal }));

	const state: TokenStream = { token: "", stop: () => {} };
	let stopped = false;
	let loading = false;
	let wanted = "";
	let retry: ReturnType<typeof setTimeout> | undefined;

	async function loadSnapshot(): Promise<void> {
		const snapshot = await getSnapshot();
		if (stopped) return;
		state.token = snapshot.token;
		options.onToken?.(snapshot.token);
		options.onSnapshot(snapshot);
	}

	async function refresh(): Promise<void> {
		if (loading) return;
		loading = true;
		let failed: string | undefined;
		try {
			while (!stopped && wanted !== state.token) {
				const seen = wanted;
				failed = seen;
				if (fetchSnapshot) {
					await loadSnapshot();
					failed = undefined;
					if (wanted === seen) break;
				} else {
					state.token = seen;
					options.onToken?.(seen);
					failed = undefined;
				}
			}
		} catch (err) {
			if (!stopped) options.onError?.(messageOf(err));
		} finally {
			loading = false;
		}
		if (stopped || failed === undefined) return;
		if (wanted !== failed) {
			void refresh();
		} else {
			clearTimeout(retry);
			retry = setTimeout(() => void refresh(), RETRY_MS);
		}
	}

	const eventsUrl = apiUrl("events");
	const events = openEvents(eventsUrl);
	events.onmessage = (event) => {
		if (stopped) return;
		wanted = event.data;
		if (!loading && wanted === state.token) {
			options.onToken?.(wanted);
			return;
		}
		void refresh();
	};
	if (fetchSnapshot) {
		loading = true;
		loadSnapshot()
			.catch((err) => {
				if (!stopped) options.onError?.(messageOf(err));
			})
			.finally(() => {
				loading = false;
				if (!stopped && wanted && wanted !== state.token) void refresh();
			});
	}
	events.onerror = () => {
		if (!stopped) options.onError?.(`GET ${eventsUrl} failed`);
	};

	const ticker = options.onTick
		? setInterval(() => {
				if (!stopped) options.onTick?.();
			}, TICK_MS)
		: undefined;

	state.stop = () => {
		stopped = true;
		clearTimeout(retry);
		if (ticker !== undefined) clearInterval(ticker);
		controller.abort();
		events.close();
	};

	return state;
}
