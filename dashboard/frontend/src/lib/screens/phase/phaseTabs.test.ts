// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import { blueprint } from "../../../testing/phaseFixture";
import PlanTab from "./PlanTab.svelte";

const loaded = vi.hoisted(() => ({ count: 0 }));
const render = vi.hoisted(() => vi.fn());

vi.mock("mermaid", () => {
	loaded.count += 1;
	return {
		default: {
			initialize: vi.fn(),
			render: render.mockResolvedValue({ svg: "<svg></svg>" }),
		},
	};
});

let mounted: ReturnType<typeof mount> | undefined;

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
});

async function show(plan: string) {
	mounted = mount(PlanTab, {
		target: document.body,
		props: {
			blueprint: blueprint({ implementation_plan: plan }),
			linkCtx: null,
		},
	});
	flushSync();
	await vi.waitFor(() => undefined);
	await new Promise((resolve) => setTimeout(resolve, 20));
	flushSync();
}

describe("Plan tab diagrams", () => {
	it("does not import mermaid for a plan without a diagram", async () => {
		await show("### Touchpoints\n- one");
		expect(loaded.count).toBe(0);
		expect(document.body.textContent).toContain("Touchpoints");
	});

	it("imports mermaid and renders an svg for a mermaid fence", async () => {
		await show("```mermaid\ngraph TD\nA-->B\n```");
		await vi.waitFor(() =>
			expect(document.querySelector("[data-diagram] svg")).not.toBeNull(),
		);
		expect(loaded.count).toBe(1);
	});
});
