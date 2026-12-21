// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from "vitest";
import { hasDiagram, type MermaidApi, renderDiagrams } from "./diagrams";
import { renderMarkdown } from "./markdown";
import { currentTheme, observeTheme } from "./theme";

function fakeMermaid() {
	const api = {
		initialize: vi.fn<MermaidApi["initialize"]>(),
		render: vi.fn<MermaidApi["render"]>(async (id) => ({
			svg: `<svg data-id="${id}"></svg>`,
		})),
	};
	const loader = vi.fn(async () => ({ default: api }));
	return { api, loader };
}

function host(html: string): HTMLElement {
	const node = document.createElement("div");
	node.innerHTML = html;
	return node;
}

afterEach(() => {
	document.documentElement.removeAttribute("data-theme");
});

describe("diagram detection", () => {
	it("marks a mermaid fence and leaves other fences alone", () => {
		expect(hasDiagram(renderMarkdown("```mermaid\ngraph TD\nA-->B\n```"))).toBe(
			true,
		);
		expect(hasDiagram(renderMarkdown("```ts\nconst x = 1\n```"))).toBe(false);
		expect(hasDiagram(renderMarkdown("plain text"))).toBe(false);
	});
});

describe("renderDiagrams", () => {
	it("never calls the loader when the section has no diagram", async () => {
		const { loader } = fakeMermaid();
		await renderDiagrams(host(renderMarkdown("- a\n- b")), "light", loader);
		expect(loader).not.toHaveBeenCalled();
	});

	it("loads mermaid with strict security and the default theme in light", async () => {
		const { api, loader } = fakeMermaid();
		const root = host(renderMarkdown("```mermaid\ngraph TD\nA-->B\n```"));
		await renderDiagrams(root, "light", loader);
		expect(loader).toHaveBeenCalledTimes(1);
		expect(api.initialize).toHaveBeenCalledWith({
			startOnLoad: false,
			securityLevel: "strict",
			theme: "default",
		});
		expect(api.render.mock.calls[0]?.[1]).toBe("graph TD\nA-->B");
		expect(root.querySelector("[data-diagram] svg")).not.toBeNull();
		expect(root.querySelector<HTMLElement>("pre")?.hidden).toBe(true);
	});

	it("re-renders in place with the dark theme", async () => {
		const { api, loader } = fakeMermaid();
		const root = host(renderMarkdown("```mermaid\ngraph TD\nA-->B\n```"));
		await renderDiagrams(root, "light", loader);
		await renderDiagrams(root, "dark", loader);
		expect(api.initialize).toHaveBeenLastCalledWith(
			expect.objectContaining({ theme: "dark" }),
		);
		expect(root.querySelectorAll("[data-diagram]")).toHaveLength(1);
	});

	it("keeps the source visible when mermaid rejects it", async () => {
		const { api, loader } = fakeMermaid();
		api.render.mockRejectedValueOnce(new Error("bad syntax"));
		const root = host(renderMarkdown("```mermaid\nnot a graph\n```"));
		await renderDiagrams(root, "light", loader);
		const pre = root.querySelector<HTMLElement>("pre");
		expect(pre?.hidden).toBe(false);
		expect(pre?.dataset.diagramError).toBe("bad syntax");
		const alert = root.querySelector<HTMLElement>(
			"p[role=alert][data-diagram-error]",
		);
		expect(alert?.textContent).toBe("bad syntax");
	});

	it("clears the error message after a later successful render", async () => {
		const { api, loader } = fakeMermaid();
		api.render.mockRejectedValueOnce(new Error("bad syntax"));
		const root = host(renderMarkdown("```mermaid\ngraph TD\nA-->B\n```"));
		await renderDiagrams(root, "light", loader);
		await renderDiagrams(root, "light", loader);
		expect(root.querySelector("[data-diagram-error]")).toBeNull();
		expect(root.querySelector("[data-diagram] svg")).not.toBeNull();
	});
});

describe("theme observation", () => {
	it("reports a data-theme change", async () => {
		const seen: string[] = [];
		const stop = observeTheme((theme) => seen.push(theme));
		document.documentElement.dataset.theme = "dark";
		await Promise.resolve();
		stop();
		expect(seen).toEqual(["dark"]);
		expect(currentTheme()).toBe("dark");
	});
});
