// @vitest-environment jsdom
import { type Component, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiUrl, projectPrefix } from "../../api";
import type { ProjectRow } from "../../api-types";
import { startTokenStream } from "../../poll";
import { FakeEventSource } from "../../testing/fakeEventSource";
import { type MountedApp, mountApp } from "../../testing/mountApp";
import { handleKey } from "../state/keys";
import { projects } from "../state/projects.svelte";
import ProjectSelector from "./ProjectSelector.svelte";

const ALPHA: ProjectRow = {
	id: "alpha",
	name: "Alpha",
	root: "/code/alpha",
	launch: true,
	error: "",
};
const BETA: ProjectRow = {
	id: "beta",
	name: "Beta",
	root: "/code/beta",
	launch: false,
	error: "",
};
const BROKEN: ProjectRow = {
	id: "gone",
	name: "Gone",
	root: "/code/gone",
	launch: false,
	error: "The repo of project gone is missing: /code/gone",
};

let mounted: MountedApp | undefined;
let requested: string[] = [];

async function show(rows: ProjectRow[], path = "/"): Promise<void> {
	await showResponse(JSON.stringify(rows), 200, path);
}

async function showResponse(
	body: string,
	status = 200,
	path = "/",
): Promise<void> {
	window.history.replaceState(null, "", path);
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL) => {
			requested.push(String(input));
			return new Response(body, { status });
		}),
	);
	mounted = await mountApp(ProjectSelector as Component<Record<string, never>>);
}

function trigger(): HTMLElement | null {
	return document.querySelector(".project-trigger");
}

async function openMenu(): Promise<HTMLElement[]> {
	trigger()?.focus();
	trigger()?.dispatchEvent(
		new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
	);
	await vi.waitFor(() =>
		expect(document.querySelector(".project-menu")).toBeTruthy(),
	);
	return [...document.querySelectorAll<HTMLElement>("a.project-item")];
}

beforeEach(() => {
	projects.rows = [];
	projects.error = "";
	requested = [];
	document.body.innerHTML = "";
});

afterEach(() => {
	if (mounted) unmount(mounted.instance);
	mounted = undefined;
	window.history.replaceState(null, "", "/");
	vi.unstubAllGlobals();
});

describe("project selector", () => {
	it("stays hidden when there is nothing to switch to", async () => {
		await show([ALPHA]);
		expect(trigger()).toBeNull();
	});

	it("links each project to its own path and marks the launch project at /", async () => {
		await show([ALPHA, BETA]);
		expect(trigger()?.textContent).toContain("Alpha");
		const items = await openMenu();
		expect(items.map((item) => item.getAttribute("href"))).toEqual([
			"/p/alpha/",
			"/p/beta/",
		]);
		expect(items.map((item) => item.getAttribute("aria-current"))).toEqual([
			"true",
			null,
		]);
	});

	it("names the project in the path and reads the shared list", async () => {
		await show([ALPHA, BETA], "/p/beta/#/areas");
		expect(trigger()?.textContent).toContain("Beta");
		expect(requested).toEqual(["/api/projects"]);
	});

	it("links an unregistered launch project to /", async () => {
		await show([{ ...ALPHA, id: null }, BETA], "/p/beta/");
		const items = await openMenu();
		expect(items[0]?.getAttribute("href")).toBe("/");
	});

	it("shows why a project is unavailable and does not link to it", async () => {
		await show([ALPHA, BROKEN]);
		const broken = (await openMenu())[1];
		expect(broken?.textContent).toContain(BROKEN.error);
		expect(broken?.getAttribute("href")).toBeNull();
		expect(broken?.getAttribute("aria-disabled")).toBe("true");
	});

	it("offers a way back from a path that names no project", async () => {
		await show([ALPHA], "/p/removed/");
		expect(trigger()?.textContent).toContain("Select project");
	});

	it.each<[string, string, number, string]>([
		["an HTTP 500", '{"error":"Invalid registry"}', 500, "failed: 500"],
		["invalid JSON", "{", 200, "JSON"],
		["a body that is not a list", '{"projects":[]}', 200, "Unexpected"],
		...Object.entries({
			id: 1,
			name: null,
			root: undefined,
			launch: "yes",
			error: null,
		}).map(([field, value]): [string, string, number, string] => [
			`a row with a bad ${field}`,
			JSON.stringify([ALPHA, { ...BETA, [field]: value }]),
			200,
			"Unexpected",
		]),
	])("shows an error for %s", async (_name, body, status, message) => {
		await showResponse(body, status);
		expect(trigger()).toBeTruthy();
		await openMenu();
		const alert = document.querySelector(".project-menu [role='alert']");
		expect(alert?.textContent).toContain("Cannot list projects");
		expect(alert?.textContent).toContain(message);
	});

	it("keeps the known projects when a later refresh fails", async () => {
		await show([ALPHA, BETA]);
		vi.stubGlobal(
			"fetch",
			vi.fn(async () => new Response("{}")),
		);
		const items = await openMenu();
		await vi.waitFor(() => expect(projects.error).not.toBe(""));
		expect(items).toHaveLength(2);
		expect(projects.rows).toHaveLength(2);
	});

	it("keeps page shortcuts away from the open menu", async () => {
		await show([ALPHA, BETA]);
		const [item] = await openMenu();
		const toggleTheme = vi.fn();
		const event = new KeyboardEvent("keydown", { key: "t" });
		Object.defineProperty(event, "target", { value: item });
		handleKey(event, toggleTheme, vi.fn());
		expect(toggleTheme).not.toHaveBeenCalled();
	});
});

describe("API paths", () => {
	it.each([
		["/", ""],
		["/p/beta", "/p/beta"],
		["/p/beta/", "/p/beta"],
		["/phase/beta/", ""],
	])("reads the project prefix of %s", (path, prefix) => {
		window.history.replaceState(null, "", path);
		expect(projectPrefix()).toBe(prefix);
		expect(apiUrl("snapshot")).toBe(`${prefix}/api/snapshot`);
	});

	it("opens the event stream of the project in the path", () => {
		window.history.replaceState(null, "", "/p/beta/");
		startTokenStream({ fetchSnapshot: false, onSnapshot: () => {} }).stop();
		expect(FakeEventSource.instances.map((source) => source.url)).toEqual([
			"/p/beta/api/events",
		]);
	});
});
