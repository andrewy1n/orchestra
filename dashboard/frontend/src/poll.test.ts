import { describe, expect, it, vi } from "vitest";
import { type EventSourceLike, RETRY_MS, startTokenStream } from "./poll";
import type { Snapshot } from "./types";

function snapshot(token: string): Snapshot {
	return { token } as Snapshot;
}

function deferred<T>() {
	let resolve!: (value: T) => void;
	let reject!: (reason: Error) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

async function settle() {
	for (let i = 0; i < 5; i++) await Promise.resolve();
}

describe("startTokenStream", () => {
	it("retries the same token after a transient snapshot failure", async () => {
		vi.useFakeTimers();
		try {
			const events: EventSourceLike = {
				onmessage: null,
				onerror: null,
				close() {},
			};
			const outcomes = [
				Promise.resolve(snapshot("t0")),
				Promise.reject(new Error("503")),
				Promise.resolve(snapshot("t1")),
			];
			const seen: string[] = [];
			const stream = startTokenStream({
				openEvents: () => events,
				getSnapshot: () => outcomes.shift() ?? Promise.resolve(snapshot("t1")),
				onSnapshot: (value) => seen.push(value.token),
				onError: () => {},
			});
			await settle();
			events.onmessage?.({ data: "t1" });
			await settle();
			expect(seen).toEqual(["t0"]);
			await vi.advanceTimersByTimeAsync(RETRY_MS);
			expect(seen).toEqual(["t0", "t1"]);
			expect(stream.token).toBe("t1");
			stream.stop();
		} finally {
			vi.useRealTimers();
		}
	});

	it("refetches a token that arrived while a failing snapshot request was active", async () => {
		const events: EventSourceLike = {
			onmessage: null,
			onerror: null,
			close() {},
		};
		const first = deferred<Snapshot>();
		const second = deferred<Snapshot>();
		const pending = [first, second];
		let calls = 0;
		const seen: string[] = [];
		const stream = startTokenStream({
			openEvents: () => events,
			getSnapshot: () => {
				calls += 1;
				return pending.shift()?.promise ?? Promise.resolve(snapshot("t2"));
			},
			onSnapshot: (value) => seen.push(value.token),
			onError: () => {},
		});
		first.resolve(snapshot("t0"));
		await settle();
		events.onmessage?.({ data: "t1" });
		await settle();
		events.onmessage?.({ data: "t2" });
		second.reject(new Error("backend down"));
		await settle();
		expect(calls).toBe(3);
		expect(seen).toEqual(["t0", "t2"]);
		expect(stream.token).toBe("t2");
	});
});
