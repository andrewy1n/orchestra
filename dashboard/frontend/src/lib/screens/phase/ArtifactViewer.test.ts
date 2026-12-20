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
});
