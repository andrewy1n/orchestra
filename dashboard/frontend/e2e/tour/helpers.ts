/// <reference lib="dom" />
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { Page } from "@playwright/test";

import { stableScreenshot } from "../recorder.ts";

export interface TourShowOptions {
	fullPage?: boolean;
}

export interface TourSeedInput {
	operations?: unknown[];
	ops?: unknown[];
	files?: Record<string, string>;
	file?: { path: string; content: string } | { path: string; text: string };
	live?: "agent" | "checks" | null;
	live_run?: "agent" | "checks" | null;
	review?: string;
	review_state?: string;
}

export interface TourImageResult {
	name: string;
	width: number;
	file: string;
}

export interface TourScenario {
	id: string;
	sentence: string;
	new: boolean;
	steps: (context: TourContext) => Promise<void> | void;
}

export interface TourContext {
	page: Page;
	seed: (input: unknown) => Promise<void>;
	show: (name: string, options?: TourShowOptions) => Promise<string>;
}

interface ActiveRun {
	page: Page;
	url: string;
	scenarioId: string;
	width: number;
	outputDir: string;
	images: TourImageResult[];
}

let active: ActiveRun | null = null;
const registered: TourScenario[] = [];

export function beginTourScenario(run: ActiveRun): void {
	active = run;
}

export function endTourScenario(): ActiveRun | null {
	const finished = active;
	active = null;
	return finished;
}

export function clearRegisteredScenarios(): void {
	registered.length = 0;
}

export function registeredScenarios(): TourScenario[] {
	return [...registered];
}

export function scenario(id: string, ...args: unknown[]): TourScenario {
	let sentence = id;
	let isNew = false;
	let steps: ((context: TourContext) => Promise<void> | void) | undefined;
	for (const arg of args) {
		if (typeof arg === "string") {
			sentence = arg;
		} else if (typeof arg === "function") {
			steps = arg as (context: TourContext) => Promise<void> | void;
		} else if (typeof arg === "object" && arg !== null) {
			const options = arg as {
				sentence?: unknown;
				title?: unknown;
				new?: unknown;
			};
			if (typeof options.sentence === "string") sentence = options.sentence;
			else if (typeof options.title === "string") sentence = options.title;
			if (typeof options.new === "boolean") isNew = options.new;
		}
	}
	if (!steps) throw new Error(`scenario ${id} has no steps`);
	const entry: TourScenario = { id, sentence, new: isNew, steps };
	registered.push(entry);
	return entry;
}

export async function seed(input?: unknown, ...rest: unknown[]): Promise<void> {
	const run = requireRun();
	let payload: unknown;
	if (Array.isArray(input)) {
		const extra = rest.length === 1 && isRecord(rest[0]) ? rest[0] : {};
		payload = { operations: input, ...extra };
	} else if (isRecord(input) && rest.length === 1 && isRecord(rest[0])) {
		payload = { ...input, ...rest[0] };
	} else if (input === undefined) {
		payload = rest.length === 1 && isRecord(rest[0]) ? rest[0] : {};
	} else {
		payload = input;
	}
	const response = await fetch(`${run.url}/__tour__/seed`, {
		method: "POST",
		headers: { "content-type": "application/json" },
		body: JSON.stringify(payload),
	});
	if (!response.ok) {
		throw new Error(
			`tour seed failed (${response.status}): ${await response.text()}`,
		);
	}
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null;
}

function isPage(value: unknown): value is Page {
	return isRecord(value) && typeof value.screenshot === "function";
}

const pageCallable = function navigatePage() {};
export const page = new Proxy(pageCallable, {
	get(_target, property) {
		const current = requireRun().page;
		const value: unknown = Reflect.get(current, property, current);
		if (typeof value === "function") {
			return (value as (...args: unknown[]) => unknown).bind(current);
		}
		return value;
	},
	set(_target, property, value) {
		const current = requireRun().page;
		return Reflect.set(current, property, value, current);
	},
	apply(_target, _thisArg, args: unknown[]) {
		const current = requireRun().page;
		const first = args[0];
		if (typeof first === "string") {
			return current.goto(first);
		}
		return current;
	},
}) as unknown as Page;

export async function show(...args: unknown[]): Promise<string> {
	const run = requireRun();
	let target = run.page;
	let name = "";
	let options: TourShowOptions = {};
	for (const arg of args) {
		if (typeof arg === "string" && !name) {
			name = arg;
		} else if (isPage(arg)) {
			target = arg;
		} else if (isRecord(arg)) {
			if (typeof arg.name === "string" && !name) name = arg.name;
			if (typeof arg.fullPage === "boolean") {
				options = { fullPage: arg.fullPage };
			}
		}
	}
	if (!name && typeof args[0] === "string") name = args[0];
	if (!name) throw new Error("tour show requires an image name");
	const safeName =
		name.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^[.-]+|[.-]+$/g, "") ||
		"screen";
	const file = `${run.scenarioId}-${safeName}-${run.width}.png`;
	const screenshot = await stableScreenshot(target, {
		fullPage: options.fullPage ?? true,
	});
	await writeFile(join(run.outputDir, file), screenshot);
	const existing = run.images.findIndex(
		(image) => image.name === name && image.width === run.width,
	);
	const entry: TourImageResult = { name, width: run.width, file };
	if (existing >= 0) {
		run.images[existing] = entry;
	} else {
		run.images.push(entry);
	}
	return file;
}

function requireRun(): ActiveRun {
	if (active === null) {
		throw new Error("no active tour scenario");
	}
	return active;
}

export function scenarioContext(run: ActiveRun): TourContext {
	return {
		page: run.page,
		seed,
		show: (name: string, options?: TourShowOptions) => show(name, options),
	};
}
