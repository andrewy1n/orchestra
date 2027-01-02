import { flushSync } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type MountedApp, mountApp } from "../../../testing/mountApp";
import { type Bone, bones } from "./bones";
import LoadableFixture from "./LoadableFixture.svelte";

let app: MountedApp | undefined;

afterEach(() => {
	app?.unmount();
	app = undefined;
	vi.restoreAllMocks();
});

const text = (selector: string) =>
	document.querySelector(selector)?.textContent?.trim();

describe("Loadable", () => {
	it("draws the view with sample data behind a status message", async () => {
		app = await mountApp(LoadableFixture, { props: { data: null } });
		flushSync();

		expect(text('[role="status"]')).toBe("Loading names…");
		const content = document.querySelector('[data-loading="names"] > div');
		expect(content?.hasAttribute("inert")).toBe(true);
		expect(content?.getAttribute("aria-hidden")).toBe("true");
		expect(text("[data-name]")).toBe("Sample name");
		expect(text("[data-in-sample]")).toBe("true");
	});

	it("draws only the view when the data is here", async () => {
		app = await mountApp(LoadableFixture, { props: { data: ["Real name"] } });

		expect(document.querySelector("[data-loading]")).toBeNull();
		expect(document.querySelector('[role="status"]')).toBeNull();
		expect(text("[data-name]")).toBe("Real name");
		expect(text("[data-in-sample]")).toBe("false");
	});
});

describe("bones", () => {
	it("covers text and icons, keeps graphs and leaves controls empty", async () => {
		document.body.innerHTML = `<div><div><p>Two words</p><svg></svg><svg data-graph></svg><input><span class="sr-only">Hidden</span></div><div></div></div>`;
		Element.prototype.checkVisibility = () => true;
		Range.prototype.getClientRects = () =>
			[new DOMRect(0, 0, 80, 20)] as unknown as DOMRectList;
		vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(
			new DOMRect(0, 0, 16, 16),
		);
		const root = document.body.firstElementChild as HTMLElement;
		const graph = root.querySelector("[data-graph]") as Element;
		graph.getBoundingClientRect = () => new DOMRect(0, 0, 300, 40);

		let found: Bone[] = [];
		const stop = bones((next) => (found = next))(root);
		await new Promise((resolve) => requestAnimationFrame(resolve));

		expect(found).toHaveLength(2);
		expect(graph.classList.contains("drawing")).toBe(true);
		stop();
		Reflect.deleteProperty(Element.prototype, "checkVisibility");
		Reflect.deleteProperty(Range.prototype, "getClientRects");
		document.body.innerHTML = "";
	});
});
