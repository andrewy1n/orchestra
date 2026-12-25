// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NeedsYouItem } from "../../api-types";
import { NEED_KIND_LABELS } from "../../needKinds";
import { need } from "../../testing/need";
import NeedTile from "./NeedTile.svelte";

let mounted: ReturnType<typeof mount> | undefined;

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.unstubAllGlobals();
});

function render(over: Partial<NeedsYouItem>): HTMLElement {
	mounted = mount(NeedTile, {
		target: document.body,
		props: {
			item: {
				...need("alpha", "#/phase/alpha/p1", "Merge PR #7"),
				...over,
			},
			titles: new Map([["t1", "Capture the dashboard"]]),
		},
	});
	flushSync();
	return document.querySelector<HTMLElement>("[data-needs]")!;
}

function text(el: Element | null | undefined): string {
	return (el?.textContent ?? "").replace(/\s+/g, " ").trim();
}

function open(tile: HTMLElement): HTMLElement {
	const trigger = tile.querySelector<HTMLButtonElement>(".peek-hint")!;
	trigger.click();
	flushSync();
	return document.getElementById(trigger.getAttribute("aria-controls")!)!;
}

describe("Needs you tile", () => {
	it("counts the gate checks of a draft PR and explains them in its panel", () => {
		const tile = render({
			kind: "draft-pr-blockers",
			title: "Unblock draft PR #12: Single review",
			details: [
				"missing work-items-done: work-items not done: t1",
				"missing reviewer-pass-at-head: no review check-run",
			],
		});
		expect(tile.classList.contains("alert")).toBe(true);
		expect(text(tile.querySelector(".need-title"))).toBe("Single review");
		expect(text(tile)).toContain("PR #12");
		expect(text(tile)).toContain("2 gate checks need attention.");
		const panel = open(tile);
		expect(text(panel)).toContain("What blocks it");
		expect(text(panel)).toContain("Capture the dashboard");
		expect(text(panel)).toContain("The code review has not passed yet");
	});

	it("says why a run stopped and lists the gate terms that are left", () => {
		const tile = render({
			kind: "run-stopped",
			title: "Repair stopped: Single review",
			text: "max repair rounds (3) reached. The last 3 runs stopped.",
			details: [
				"max repair rounds (3) reached",
				"missing reviewer-pass-at-head: no review check-run",
			],
		});
		expect(tile.classList.contains("alert")).toBe(true);
		expect(text(tile.querySelector(".need-title"))).toBe(
			"Repair stopped: Single review",
		);
		expect(text(tile.querySelector("[data-need-why]"))).toBe(
			"max repair rounds (3) reached. The last 3 runs stopped.",
		);
		const panel = open(tile);
		expect(text(panel)).toContain("Why it stopped");
		expect(text(panel)).toContain("The code review has not passed yet");
	});

	it("labels every kind of need", () => {
		for (const [kind, label] of Object.entries(NEED_KIND_LABELS)) {
			const tile = render({ kind: kind as NeedsYouItem["kind"] });
			expect(text(tile.querySelector("[data-need-kind]"))).toBe(label);
			unmount(mounted!);
			mounted = undefined;
		}
	});

	it.each([
		["copies the prompt", () => Promise.resolve(), "Copied", null],
		[
			"shows the prompt when the clipboard refuses it",
			() => Promise.reject(new Error("denied")),
			"Copy failed",
			"Run `close p1`.",
		],
	])("%s", async (_name, write, label, shown) => {
		const writeText = vi.fn((_text: string) => write());
		vi.stubGlobal("navigator", { clipboard: { writeText } });
		const button = render({}).querySelector<HTMLElement>("[data-copy-prompt]")!;
		button.click();
		await vi.waitFor(() => {
			flushSync();
			expect(text(button)).toBe(label);
		});
		expect(writeText).toHaveBeenCalledWith("Run `close p1`.");
		expect(document.querySelector(".needs-prompt")?.textContent ?? null).toBe(
			shown,
		);
	});

	it("shows the prompt it copies", () => {
		const tile = render({});
		expect(text(open(tile).querySelector("code"))).toBe("Run `close p1`.");
	});
});
