import { flushSync, mount, unmount } from "svelte";
import { expect, it, vi } from "vitest";
import ArtifactViewer from "./ArtifactViewer.svelte";
import { artifactView } from "./artifactModel";

it("opens the phase content endpoint in the shared HTML preview", async () => {
	const artifact = artifactView("effort", "phase", "design/page.html");
	const fetchArtifact = vi
		.fn()
		.mockResolvedValue(new Response("<p>Design</p>"));
	vi.stubGlobal("fetch", fetchArtifact);
	const mounted = mount(ArtifactViewer, {
		target: document.body,
		props: { artifact, linkCtx: null },
	});
	try {
		await vi.waitFor(() => {
			flushSync();
			const frame = document.querySelector("iframe");
			expect(frame?.getAttribute("src")).toBe(artifact.url);
			expect(frame?.getAttribute("sandbox")).toBe("allow-scripts");
		});
		expect(fetchArtifact).toHaveBeenCalledWith(
			artifact.url,
			expect.objectContaining({ redirect: "error" }),
		);
	} finally {
		await unmount(mounted);
		vi.unstubAllGlobals();
	}
});
