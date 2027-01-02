// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { IdeaDetail } from "../../api-types";
import IdeaPage from "./IdeaPage.svelte";

let mounted: ReturnType<typeof mount> | undefined;

const none = { promote_phase: null, promote_milestone: null, research: null };

function idea(over: Partial<IdeaDetail>): IdeaDetail {
	return {
		id: "rec-1",
		subject: "park-me",
		title: "Park the idea",
		stage: "ready",
		stage_title: "Ready to promote",
		action: "promote",
		area: "",
		area_title: "Unassigned",
		labels: [],
		recorded_at: "2026-01-01T00:00:00+00:00",
		problem: "It is slow.",
		success: "It is fast.",
		question: "",
		answer: "",
		missing: [],
		line: "No research needed",
		research: [],
		work: null,
		prompts: {
			promote_phase: "Run align on idea park-me and promote it to one phase",
			promote_milestone:
				"Run align on idea park-me and promote it to a milestone",
			research: null,
		},
		dismiss_reasons: ["obsolete", "duplicate"],
		replacement_reasons: ["duplicate"],
		can_dismiss: true,
		can_edit: true,
		revision:
			"sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
		question_locked: false,
		areas: [],
		...over,
	};
}

async function render(detail: IdeaDetail | Response): Promise<HTMLElement> {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () =>
			detail instanceof Response
				? detail
				: new Response(JSON.stringify(detail)),
		),
	);
	mounted = mount(IdeaPage, {
		target: document.body,
		props: { subject: "park-me" },
	});
	await vi.waitFor(() => {
		flushSync();
		expect(document.querySelector("[data-loading]")).toBeNull();
		expect(
			document.querySelector("[data-idea-page] h1, [role=alert]"),
		).not.toBeNull();
	});
	return document.querySelector<HTMLElement>("[data-idea-page]")!;
}

const text = (element: Element | null): string =>
	(element?.textContent ?? "").replace(/\s+/g, " ").trim();

beforeEach(() => {
	document.body.innerHTML = "";
});

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.unstubAllGlobals();
});

describe("IdeaPage", () => {
	it("shows Promote for a ready idea and nothing else as the main action", async () => {
		const page = await render(idea({}));
		const action = page.querySelector("[data-item-action]")!;
		expect(text(action.querySelector("button"))).toBe("Promote");
		expect(action.querySelectorAll("button")).toHaveLength(1);
		expect(text(page.querySelector('[data-fact="stage"]'))).toBe(
			"Stage Ready to promote",
		);
		expect(text(page.querySelector('[data-fact="area"]'))).toBe(
			"Area Unassigned",
		);
	});

	it("shows Copy prompt for an idea in research and copies its prompt", async () => {
		const writeText = vi.fn(async () => {});
		vi.stubGlobal("navigator", { clipboard: { writeText } });
		const page = await render(
			idea({
				stage: "research",
				action: "research",
				question: "Why?",
				prompts: { ...none, research: "Research the question of idea park-me" },
			}),
		);
		const button = page.querySelector<HTMLButtonElement>("[data-copy-prompt]")!;
		expect(text(button)).toBe("Copy prompt");
		button.click();
		await vi.waitFor(() => expect(text(button)).toBe("Copied"));
		expect(writeText).toHaveBeenCalledWith(
			"Research the question of idea park-me",
		);
		expect(
			text(page.querySelector('[data-idea-section="research"]')),
		).toContain("Not started");
	});

	it("shows the prompt as text when the browser refuses the clipboard", async () => {
		vi.stubGlobal("navigator", {
			clipboard: { writeText: () => Promise.reject(new Error("refused")) },
		});
		const page = await render(
			idea({
				stage: "research",
				action: "research",
				prompts: { ...none, research: "Research it" },
			}),
		);
		page.querySelector<HTMLButtonElement>("[data-copy-prompt]")!.click();
		await vi.waitFor(() =>
			expect(text(page.querySelector(".needs-prompt"))).toBe("Research it"),
		);
	});

	it("shows Finish idea for a rough idea and names the missing section", async () => {
		const page = await render(
			idea({
				stage: "rough",
				action: "finish",
				success: "",
				missing: ["Success"],
				line: "Needs a success statement",
				prompts: none,
			}),
		);
		const finish = page.querySelector<HTMLButtonElement>("[data-finish-idea]")!;
		expect(text(finish)).toBe("Finish idea");
		expect(text(page.querySelector('[data-idea-section="success"]'))).toContain(
			"Not written yet",
		);
		expect(text(page.querySelector("[data-item-action]"))).toContain(
			"Needs a success statement",
		);
	});

	it("shows no main action for a closed idea and links the work it became", async () => {
		const page = await render(
			idea({
				stage: "promoted",
				action: null,
				can_dismiss: false,
				can_edit: false,
				prompts: none,
				work: {
					kind: "phase",
					subject: "p1",
					title: "Phase one",
					state: "in progress",
					href: "#/phase/alpha/p1",
				},
			}),
		);
		expect(page.querySelector("[data-item-action]")).toBeNull();
		expect(page.querySelector("[data-dismiss-idea]")).toBeNull();
		expect(page.querySelector("[data-edit-idea]")).toBeNull();
		expect(
			page.querySelector('[data-idea-section="work"] a')?.getAttribute("href"),
		).toBe("#/phase/alpha/p1");
	});

	it("shows the pinned revision, the newer one and a Compare link", async () => {
		const page = await render(
			idea({
				research: [
					{
						revision: "rec-a",
						subject: "notes",
						title: "Notes",
						ordinal: 1,
						newest_revision: "rec-b",
						newest_ordinal: 2,
						href: "#/artifacts/notes/rec-a",
						compare_href: "#/artifacts/notes/compare/rec-a/rec-b",
					},
				],
			}),
		);
		const research = page.querySelector('[data-idea-section="research"]')!;
		expect(text(research)).toContain("Revision 1 is pinned");
		expect(text(research)).toContain("Revision 2 is newer");
		expect(
			research.querySelector('a[href$="compare/rec-a/rec-b"]'),
		).not.toBeNull();
	});

	it("shows an error message when the request fails", async () => {
		await render(new Response("{}", { status: 404 }));
		expect(text(document.querySelector("[role=alert]"))).toContain(
			"Idea unavailable.",
		);
	});
});
