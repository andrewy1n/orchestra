// @vitest-environment jsdom

import Check from "@lucide/svelte/icons/check";
import Search from "@lucide/svelte/icons/search";
import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it } from "vitest";
import ItemList from "./ItemList.svelte";
import type { ListGroup } from "./itemList";

let mounted: ReturnType<typeof mount> | undefined;

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	document.body.innerHTML = "";
});

function row(key: string, title: string, area: string, areaTitle: string) {
	return {
		key,
		href: `#/items/${key}`,
		title,
		line: `State of ${title}`,
		link: null,
		area,
		areaTitle,
		recordedAt: "2026-01-01T00:00:00+00:00",
	};
}

const groups: ListGroup[] = [
	{
		id: "ready",
		title: "Ready",
		open: true,
		tone: "now",
		icon: Search,
		rows: [
			row("a", "Alpha", "dash", "Dashboard"),
			row("b", "Beta", "", "Unassigned"),
		],
	},
	{
		id: "empty",
		title: "Empty",
		open: true,
		tone: "dim",
		icon: Search,
		rows: [],
	},
	{
		id: "done",
		title: "Done",
		open: false,
		tone: "done",
		icon: Check,
		rows: [row("c", "Gamma", "dash", "Dashboard")],
	},
];

function render(props: { initialArea?: string | null } = {}): HTMLElement {
	mounted = mount(ItemList, {
		target: document.body,
		props: { title: "Items", noun: "items", groups, ...props },
	});
	flushSync();
	return document.querySelector<HTMLElement>(".item-list")!;
}

const titles = (): string[] =>
	[...document.querySelectorAll("[data-item-row] a.title")].map(
		(link) => link.textContent ?? "",
	);

function search(text: string): void {
	const input = document.querySelector<HTMLInputElement>("[data-list-search]")!;
	input.value = text;
	input.dispatchEvent(new Event("input", { bubbles: true }));
	flushSync();
}

describe("ItemList", () => {
	it("shows the open groups first, counts both tabs and omits an empty group", () => {
		render();
		expect(titles()).toEqual(["Alpha", "Beta"]);
		expect(document.querySelectorAll("[data-group]")).toHaveLength(1);
		const tabs = [...document.querySelectorAll('[role="tab"]')].map((tab) =>
			tab.textContent?.replace(/\s+/g, " ").trim(),
		);
		expect(tabs).toEqual(["Open 2", "Closed 1"]);
	});

	it("shows the closed groups on the Closed tab", () => {
		render();
		const closed = document.querySelector<HTMLElement>(
			'[data-filter="closed"]',
		)!;
		closed.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
		closed.click();
		flushSync();
		expect(titles()).toEqual(["Gamma"]);
	});

	it("gives a row a link to its page, and no button", () => {
		render();
		expect(
			document
				.querySelector('[data-item-row="a"] a.title')
				?.getAttribute("href"),
		).toBe("#/items/a");
		expect(document.querySelectorAll("[data-item-row] button")).toHaveLength(0);
	});

	it("narrows the rows by search text and says when none match", () => {
		render();
		search("bet");
		expect(titles()).toEqual(["Beta"]);
		search("nothing like it");
		expect(titles()).toEqual([]);
		expect(document.querySelector(".empty-note")?.textContent).toBe(
			"No items match these filters.",
		);
	});

	it("starts on an area given by the address", () => {
		render({ initialArea: "dash" });
		expect(titles()).toEqual(["Alpha"]);
		unmount(mounted!);
		mounted = undefined;
		document.body.innerHTML = "";
		render({ initialArea: "" });
		expect(titles()).toEqual(["Beta"]);
	});

	it("names the area of each row, with Unassigned for none", () => {
		render();
		expect(
			[...document.querySelectorAll("[data-item-row] .area")].map((area) =>
				area.textContent?.trim(),
			),
		).toEqual(["Dashboard", "Unassigned"]);
	});
});
