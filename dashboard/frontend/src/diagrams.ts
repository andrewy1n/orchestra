import type { Theme } from "./theme";

export interface MermaidApi {
	initialize(config: {
		startOnLoad: boolean;
		securityLevel: "strict";
		theme: "dark" | "default";
	}): void;
	render(id: string, text: string): Promise<{ svg: string }>;
}

export type MermaidLoader = () => Promise<{ default: MermaidApi }>;

export const loadMermaid: MermaidLoader = () => import("mermaid");

export const DIAGRAM_SELECTOR = "pre[data-mermaid]";

export function hasDiagram(html: string): boolean {
	return html.includes("data-mermaid");
}

export function currentTheme(
	root: HTMLElement = document.documentElement,
): Theme {
	return root.dataset.theme === "dark" ? "dark" : "light";
}

export function observeTheme(
	onChange: (theme: Theme) => void,
	root: HTMLElement = document.documentElement,
): () => void {
	const observer = new MutationObserver(() => onChange(currentTheme(root)));
	observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
	return () => observer.disconnect();
}

let counter = 0;

export async function renderDiagrams(
	root: ParentNode,
	theme: Theme,
	loader: MermaidLoader = loadMermaid,
): Promise<void> {
	const sources = [...root.querySelectorAll<HTMLElement>(DIAGRAM_SELECTOR)];
	if (sources.length === 0) return;
	const mermaid = (await loader()).default;
	mermaid.initialize({
		startOnLoad: false,
		securityLevel: "strict",
		theme: theme === "dark" ? "dark" : "default",
	});
	for (const source of sources) {
		const next = source.nextElementSibling;
		const target =
			next instanceof HTMLElement && next.dataset.diagram !== undefined
				? next
				: document.createElement("div");
		target.dataset.diagram = theme;
		target.className = "md-diagram";
		if (target.parentNode !== source.parentNode) source.after(target);
		counter += 1;
		try {
			const { svg } = await mermaid.render(
				`diagram-${counter}`,
				source.textContent ?? "",
			);
			target.innerHTML = svg;
			source.hidden = true;
			delete source.dataset.diagramError;
		} catch (error) {
			const message = error instanceof Error ? error.message : String(error);
			const note = document.createElement("p");
			note.setAttribute("role", "alert");
			note.dataset.diagramError = "";
			note.className = "error-note";
			note.textContent = message;
			target.replaceChildren(note);
			source.hidden = false;
			source.dataset.diagramError = message;
		}
	}
}
