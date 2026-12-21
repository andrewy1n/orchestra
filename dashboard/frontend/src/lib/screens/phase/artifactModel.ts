import { apiUrl } from "../../../api";
import type { ArtifactFormat, PreviewArtifact } from "../artifacts/formats";

export interface ArtifactView extends PreviewArtifact {
	path: string;
	title: string;
	kind: "diagram" | "html" | "markdown" | "image" | "text";
}

const pathFormats: ReadonlyMap<string, ArtifactFormat> = new Map([
	["html", "html"],
	["htm", "html"],
	["md", "markdown"],
	["mmd", "mermaid"],
	["json", "json"],
	["svg", "svg"],
	["png", "png"],
	["jpg", "jpeg"],
	["jpeg", "jpeg"],
	["webp", "webp"],
]);

export function artifactView(
	effort: string,
	phase: string,
	path: string,
): ArtifactView {
	const query = [
		`effort=${encodeURIComponent(effort)}`,
		`phase=${encodeURIComponent(phase)}`,
		`path=${encodeURIComponent(path)}`,
	].join("&");
	const title = path.split("/").pop() || path;
	const dot = title.lastIndexOf(".");
	const locator =
		/^(rec-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.(.+)$/.exec(path);
	const suffix = dot === -1 ? "" : title.slice(dot + 1).toLowerCase();
	const format =
		pathFormats.get(suffix) ?? (locator && suffix !== "txt" ? suffix : "text");
	const kind =
		format === "mermaid"
			? "diagram"
			: format === "html" || format === "markdown"
				? format
				: format === "svg" ||
						format === "png" ||
						format === "jpeg" ||
						format === "webp"
					? "image"
					: "text";
	return {
		path,
		kind,
		title,
		id: locator?.[1] ?? path,
		format,
		url: apiUrl(`artifact?${query}`),
	};
}

export function diagramFence(source: string): string {
	return `\`\`\`mermaid\n${source.replace(/\n+$/, "")}\n\`\`\``;
}
