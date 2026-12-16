export class FakeEventSource {
	static instances: FakeEventSource[] = [];

	static reset(): void {
		FakeEventSource.instances = [];
	}

	static emit(data: string): void {
		for (const source of FakeEventSource.instances) {
			if (!source.closed) source.onmessage?.({ data });
		}
	}

	static fail(): void {
		for (const source of FakeEventSource.instances) source.onerror?.();
	}

	onmessage: ((event: { data: string }) => void) | null = null;
	onerror: (() => void) | null = null;
	closed = false;

	constructor(readonly url: string) {
		FakeEventSource.instances.push(this);
	}

	close(): void {
		this.closed = true;
	}
}
