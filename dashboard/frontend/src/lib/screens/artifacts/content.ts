import { currentTheme } from "../../../diagrams";
import type { ArtifactFormat } from "./formats";

type PreviewContent =
	| { kind: "html" | "markdown"; source: string }
	| { kind: "text"; source: string; preview: string }
	| { kind: "failed"; source: string; error: string }
	| { kind: "image"; image: Blob; source?: string };

let diagramId = 0;

async function renderArtifactDiagram(
	source: string,
	signal: AbortSignal,
): Promise<string> {
	const { default: mermaid } = await import("mermaid");
	signal.throwIfAborted();
	mermaid.initialize({
		startOnLoad: false,
		securityLevel: "strict",
		htmlLabels: false,
		suppressErrorRendering: true,
		secure: [
			...(mermaid.mermaidAPI.defaultConfig.secure ?? []),
			"htmlLabels",
			"themeCSS",
			"themeVariables",
			"suppressErrorRendering",
		],
		theme: currentTheme() === "dark" ? "dark" : "default",
	});
	const container = document.createElement("div");
	container.style.cssText =
		"position: absolute; visibility: hidden; pointer-events: none";
	document.body.append(container);
	try {
		const { svg } = await mermaid.render(
			`artifact-diagram-${++diagramId}`,
			source,
			container,
		);
		return svg;
	} finally {
		container.remove();
	}
}

function decode(bytes: ArrayBuffer): string {
	return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
		bytes,
	);
}

export function message(error: unknown): string {
	if (error instanceof Error) return error.message;
	if (error && typeof error === "object" && "message" in error) {
		return String(error.message);
	}
	return String(error);
}

export async function loadContent(
	format: ArtifactFormat,
	path: string,
	signal: AbortSignal,
): Promise<PreviewContent> {
	const url = new URL(path, location.href);
	if (
		url.origin !== location.origin ||
		(url.pathname !== "/api/artifact" &&
			url.pathname !== "/api/artifacts/content")
	) {
		throw new Error("Invalid artifact content URL");
	}
	const response = await fetch(path, { signal, redirect: "error" });
	if (!response.ok) {
		const body: unknown = await response.json().catch(() => null);
		const detail =
			body &&
			typeof body === "object" &&
			"error" in body &&
			typeof body.error === "string"
				? `: ${body.error}`
				: "";
		throw new Error(`GET ${path} failed: ${response.status}${detail}`);
	}

	const bytes = await response.arrayBuffer();
	switch (format) {
		case "html":
		case "markdown":
			return { kind: format, source: decode(bytes) };
		case "text": {
			const source = decode(bytes);
			return { kind: "text", source, preview: source };
		}
		case "json": {
			const source = decode(bytes);
			try {
				const parsed: unknown = JSON.parse(source.replace(/^\uFEFF/, ""));
				return {
					kind: "text",
					source,
					preview: JSON.stringify(parsed, null, 2),
				};
			} catch (error: unknown) {
				return {
					kind: "failed",
					source,
					error: `JSON parse failed: ${message(error)}`,
				};
			}
		}
		case "svg":
			return {
				kind: "image",
				image: new Blob([bytes], { type: "image/svg+xml" }),
				source: decode(bytes),
			};
		case "png":
		case "jpeg":
		case "webp":
			return {
				kind: "image",
				image: new Blob([bytes], { type: `image/${format}` }),
			};
		case "mermaid": {
			const source = decode(bytes);
			try {
				const svg = await renderArtifactDiagram(source, signal);
				return {
					kind: "image",
					image: new Blob([svg], { type: "image/svg+xml" }),
					source,
				};
			} catch (error: unknown) {
				return {
					kind: "failed",
					source,
					error: `Mermaid render failed: ${message(error)}`,
				};
			}
		}
	}
}
