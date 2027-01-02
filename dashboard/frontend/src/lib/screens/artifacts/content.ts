import { apiUrl } from "../../../api";
import { currentTheme } from "../../../theme";
import type { ArtifactFormat } from "./formats";

type PreviewContent =
	| { kind: "markdown"; source: string }
	| { kind: "html"; source: string }
	| { kind: "html"; sourceError: string }
	| { kind: "text"; source: string; preview: string }
	| { kind: "failed"; source: string; error: string }
	| { kind: "image"; image: Blob; source?: string };

function renderArtifactDiagram(
	source: string,
	signal: AbortSignal,
): Promise<string> {
	signal.throwIfAborted();
	return new Promise((resolve, reject) => {
		const frame = document.createElement("iframe");
		frame.style.cssText =
			"position: fixed; visibility: hidden; pointer-events: none";
		frame.tabIndex = -1;
		frame.setAttribute("aria-hidden", "true");
		frame.title = "Artifact diagram renderer";
		frame.sandbox.add("allow-scripts");
		frame.src = "/artifact-diagram.html";

		const channel = new MessageChannel();
		const timeout = window.setTimeout(() => {
			cleanup();
			reject(new Error("Diagram renderer timed out"));
		}, 15000);
		function cleanup(): void {
			window.clearTimeout(timeout);
			signal.removeEventListener("abort", abort);
			channel.port1.close();
			channel.port2.close();
			frame.remove();
		}
		function abort(): void {
			cleanup();
			reject(signal.reason);
		}

		channel.port1.onmessage = (
			event: MessageEvent<{ svg?: string; error?: string }>,
		) => {
			cleanup();
			if (typeof event.data.svg === "string") resolve(event.data.svg);
			else reject(new Error(event.data.error ?? "Diagram renderer failed"));
		};
		frame.onload = () => {
			// The sandbox gives the renderer an opaque origin. Replies use the private port.
			frame.contentWindow?.postMessage(
				{ source, dark: currentTheme() === "dark" },
				"*",
				[channel.port2],
			);
		};
		signal.addEventListener("abort", abort, { once: true });
		document.body.append(frame);
	});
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
		(url.pathname !== apiUrl("artifact") &&
			url.pathname !== apiUrl("artifacts/content"))
	) {
		throw new Error("Invalid artifact content URL");
	}
	const response = await fetch(path, { signal, redirect: "error" });
	if (!response.ok) {
		// biome-ignore lint/plugin: the error below names the request and its status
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
			try {
				return { kind: "html", source: decode(bytes) };
			} catch (error: unknown) {
				return {
					kind: "html",
					sourceError: `Source view unavailable: ${message(error)}`,
				};
			}
		case "markdown":
			return { kind: "markdown", source: decode(bytes) };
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
