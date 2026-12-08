// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NeedsYouItem } from "../../api-types";
import { NEED_KIND_LABELS } from "../../needKinds";
import { need } from "../../testing/need";
import NeedsRows from "./NeedsRows.svelte";

const item = need("alpha", "#/phase/alpha/p1", "Merge PR #7");

let mounted: ReturnType<typeof mount> | undefined;

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.unstubAllGlobals();
});

async function copy(writeText: (text: string) => Promise<void>) {
	vi.stubGlobal("navigator", { clipboard: { writeText } });
	mounted = mount(NeedsRows, {
		target: document.body,
		props: { items: [item] },
	});
	const button =
		document.querySelector<HTMLButtonElement>("[data-copy-prompt]")!;
	button.click();
	await Promise.resolve();
	await Promise.resolve();
	flushSync();
	return button;
}

describe("Needs you rows", () => {
	it("links to the target and copies the prompt", async () => {
		const writeText = vi.fn(async (_text: string) => {});
		const button = await copy(writeText);

		expect(document.querySelector("a")?.getAttribute("href")).toBe(item.href);
		expect(writeText).toHaveBeenCalledWith(item.prompt);
		expect(button.textContent?.trim()).toBe("Copied");
		expect(document.querySelector(".needs-prompt")).toBeNull();
	});

	it("shows the prompt when the clipboard refuses it", async () => {
		const button = await copy(() => Promise.reject(new Error("denied")));

		expect(button.textContent?.trim()).toBe("Copy failed");
		expect(document.querySelector(".needs-prompt")?.textContent).toBe(
			item.prompt,
		);
	});

	it("labels every kind and shows effort and phase", () => {
		const kinds = Object.keys(NEED_KIND_LABELS) as NeedsYouItem["kind"][];
		expect(kinds).toHaveLength(6);
		mounted = mount(NeedsRows, {
			target: document.body,
			props: {
				showEffort: true,
				items: kinds.map((kind) => ({
					...item,
					id: kind,
					kind,
					effort: "alpha",
					phase: "p1",
				})),
			},
		});
		const labels = [
			...document.querySelectorAll<HTMLElement>("[data-need-kind]"),
		].map((el) => [el.dataset.needKind, el.textContent?.trim()]);
		expect(labels).toEqual(kinds.map((kind) => [kind, NEED_KIND_LABELS[kind]]));
		expect(NEED_KIND_LABELS["merged-awaiting-close"]).toBe("Run close");
		const where = document.querySelector("[data-need-where]");
		expect(where?.textContent?.replace(/\s+/g, " ").trim()).toBe("alpha / p1");
	});
});
