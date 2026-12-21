import { flushSync, mount, unmount } from "svelte";
import { afterEach, expect, it, vi } from "vitest";
import LinkedArtifacts from "./LinkedArtifacts.svelte";

let mounted: ReturnType<typeof mount> | undefined;

afterEach(async () => {
	if (mounted) await unmount(mounted);
	mounted = undefined;
	vi.unstubAllGlobals();
});

function respond(body: unknown): void {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })),
	);
}

async function render(): Promise<void> {
	mounted = mount(LinkedArtifacts, {
		target: document.body,
		props: { kind: "idea", name: "rich-previews" },
	});
	await vi.waitFor(() => {
		flushSync();
		expect(document.body.textContent?.trim()).not.toBe("");
	});
}

it("names the request when the library response is not a list", async () => {
	respond({ token: "tok-1", efforts: [] });
	await render();
	expect(
		document.querySelector("[data-linked-artifacts-error]")?.textContent,
	).toContain("GET artifacts returned an unexpected response shape");
});

it("lists artifacts linked to the idea", async () => {
	respond([
		{
			subject: "preview-matrix",
			latest: { id: "rec-1", title: "Preview matrix", format: "json" },
			revision_count: 1,
			ideas: ["rich-previews"],
			efforts: [],
		},
	]);
	await render();
	expect(
		document.querySelector('[data-linked-artifact="preview-matrix"]')
			?.textContent,
	).toContain("Preview matrix");
});
