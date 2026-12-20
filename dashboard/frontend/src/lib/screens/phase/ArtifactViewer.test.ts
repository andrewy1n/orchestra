// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import ArtifactViewer from "./ArtifactViewer.svelte";
import { artifactView } from "./artifactModel";

let mounted: ReturnType<typeof mount> | undefined;

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.unstubAllGlobals();
});

describe("artifact viewer", () => {
	it.each(["rec-1.png", "rec-1.jpeg", "rec-1.webp"])(
		"shows %s as an image without reading it as text",
		(locator) => {
			const fetchSpy = vi.fn();
			vi.stubGlobal("fetch", fetchSpy);
			const artifact = artifactView("effort", "phase", locator);
			mounted = mount(ArtifactViewer, {
				target: document.body,
				props: { artifact, linkCtx: null },
			});
			flushSync();
			const image = document.querySelector("img");
			expect(image?.getAttribute("src")).toBe(artifact.url);
			expect(image?.getAttribute("alt")).toBe(locator);
			expect(document.querySelector("pre")).toBeNull();
			expect(fetchSpy).not.toHaveBeenCalled();
		},
	);

	it("replaces an image that fails to load with an error note naming its url", async () => {
		const fetchSpy = vi.fn().mockResolvedValue({ ok: false, status: 404 });
		vi.stubGlobal("fetch", fetchSpy);
		const artifact = artifactView("effort", "phase", "rec-1.png");
		mounted = mount(ArtifactViewer, {
			target: document.body,
			props: { artifact, linkCtx: null },
		});
		flushSync();
		document.querySelector("img")?.dispatchEvent(new Event("error"));
		await vi.waitFor(() => {
			flushSync();
			expect(document.querySelector(".error-note")?.textContent).toBe(
				`GET ${artifact.url} failed: 404`,
			);
		});
		expect(document.querySelector("img")).toBeNull();
		expect(fetchSpy).toHaveBeenCalledWith(artifact.url);
	});

	it("names the url when the failed image cannot be fetched at all", async () => {
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		const artifact = artifactView("effort", "phase", "rec-1.webp");
		mounted = mount(ArtifactViewer, {
			target: document.body,
			props: { artifact, linkCtx: null },
		});
		flushSync();
		document.querySelector("img")?.dispatchEvent(new Event("error"));
		await vi.waitFor(() => {
			flushSync();
			expect(document.querySelector(".error-note")?.textContent).toBe(
				`GET ${artifact.url} failed: offline`,
			);
		});
	});
});
