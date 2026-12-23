import { flushSync, mount, unmount } from "svelte";
import { afterEach, expect, it, vi } from "vitest";
import ArtifactPreview from "./ArtifactPreview.svelte";
import ArtifactThumb from "./ArtifactThumb.svelte";
import { artifactFormat, previewOptions } from "./formats";

const artifact = {
	id: "rec-fixture",
	format: "markdown",
	url: "/api/artifacts/content?revision=rec-fixture",
};
let mounted: ReturnType<typeof mount> | undefined;

afterEach(async () => {
	if (mounted) await unmount(mounted);
	mounted = undefined;
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

it.each([
	["markdown", true, false],
	["html", true, true],
	["mermaid", true, true],
	["json", true, false],
	["text", false, false],
	["svg", true, true],
	["png", false, true],
	["jpeg", false, true],
	["webp", false, true],
] as const)("registers %s", (format, source, zoom) => {
	expect(artifactFormat(format)).toBe(format);
	expect(previewOptions(format)).toEqual({ source, zoom });
});

it.each(["pdf", "toString"])("rejects %s without fetching bytes", (format) => {
	const fetchArtifact = vi.fn();
	vi.stubGlobal("fetch", fetchArtifact);
	mounted = mount(ArtifactPreview, {
		target: document.body,
		props: { artifact: { ...artifact, format } },
	});
	flushSync();
	expect(document.querySelector('[role="alert"]')?.textContent).toContain(
		"rec-fixture: Unsupported format",
	);
	expect(fetchArtifact).not.toHaveBeenCalled();
});

it("escapes Markdown and preserves original source", async () => {
	const source = "\uFEFF# Heading\r\n\r\n<img src=x onerror=alert(1)>  \n";
	vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(source)));
	mounted = mount(ArtifactPreview, {
		target: document.body,
		props: { artifact },
	});
	await vi.waitFor(() => {
		flushSync();
		expect(document.querySelector(".md")?.textContent).toContain("<img src=x");
	});
	expect(document.querySelector("img")).toBeNull();
	const button = [...document.querySelectorAll("button")].find(
		(item) => item.getAttribute("aria-label") === "Source",
	);
	button?.click();
	flushSync();
	expect(document.querySelector("pre")?.textContent).toBe(source);
});

it("waits for intersection and surfaces the API failure on the card", async () => {
	let intersect: (() => void) | undefined;
	vi.stubGlobal(
		"IntersectionObserver",
		class {
			constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
				intersect = () => callback([{ isIntersecting: true }]);
			}
			observe() {}
			disconnect() {}
		},
	);
	const fetchArtifact = vi
		.fn()
		.mockResolvedValue(
			Response.json({ error: "Digest mismatch" }, { status: 500 }),
		);
	vi.stubGlobal("fetch", fetchArtifact);
	mounted = mount(ArtifactThumb, {
		target: document.body,
		props: { artifact },
	});
	flushSync();
	expect(fetchArtifact).not.toHaveBeenCalled();
	intersect?.();
	await vi.waitFor(() => {
		flushSync();
		expect(document.querySelector('[role="alert"]')?.textContent).toContain(
			"rec-fixture: GET /api/artifacts/content?revision=rec-fixture failed: 500: Digest mismatch",
		);
	});
});

it("frames HTML that is not UTF-8 and reports why source is unavailable", async () => {
	const latin1 = new Uint8Array([
		0x3c, 0x70, 0x3e, 0xe9, 0x3c, 0x2f, 0x70, 0x3e,
	]);
	vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(latin1)));
	mounted = mount(ArtifactPreview, {
		target: document.body,
		props: { artifact: { ...artifact, format: "html" } },
	});
	await vi.waitFor(() => {
		flushSync();
		expect(document.querySelector("iframe")).not.toBeNull();
	});
	expect(document.querySelector('[role="alert"]')?.textContent).toContain(
		"rec-fixture: Source view unavailable:",
	);
	expect(
		[...document.querySelectorAll("button")].some(
			(item) => item.getAttribute("aria-label") === "Source",
		),
	).toBe(false);
});

it("formats the label of a Markdown link", async () => {
	const source = "[**bold** `code`](https://example.com)";
	vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(source)));
	mounted = mount(ArtifactPreview, {
		target: document.body,
		props: { artifact },
	});
	await vi.waitFor(() => {
		flushSync();
		expect(document.querySelector(".md a strong")?.textContent).toBe("bold");
	});
	expect(document.querySelector(".md a code")?.textContent).toBe("code");
});
