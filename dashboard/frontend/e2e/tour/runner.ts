/// <reference lib="dom" />
import { type ChildProcess, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import {
	mkdir,
	mkdtemp,
	readFile,
	rename,
	rm,
	writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import { isAbsolute, join, resolve } from "node:path";
import { performance } from "node:perf_hooks";
import { pathToFileURL } from "node:url";
import { type Browser, test } from "@playwright/test";

import { assertWalkthroughWithinLimit } from "../../src/testing/walkthroughLimit.ts";
import { allocateLoopbackPort } from "../port.ts";
import { drawPointer } from "../recorder.ts";
import {
	beginTourScenario,
	clearRegisteredScenarios,
	endTourScenario,
	page as pageHelper,
	registeredScenarios,
	scenarioContext,
	scenario as scenarioHelper,
	seed as seedHelper,
	show as showHelper,
	type TourContext,
	type TourScenario,
} from "./helpers.ts";

interface ImageResult {
	name: string;
	width: number;
	file: string;
}

interface RunResult {
	result: "passed" | "failed";
	error: string | null;
	screenshot: string | null;
	clip: string | null;
	images: ImageResult[];
	durationMs: number;
}

interface ScenarioManifest {
	id: string;
	sentence: string;
	new: boolean;
	result: "passed" | "failed" | "skipped";
	error: string | null;
	screenshot: string | null;
	clip: string | null;
	images: ImageResult[];
}

interface Server {
	child: ChildProcess;
	url: string;
	stderr: () => string;
}

const HEAD_ROOT = resolve(import.meta.dirname, "../../../..");
const SERVER = join(import.meta.dirname, "server.py");

function requiredEnv(name: string): string {
	const value = process.env[name];
	if (!value) throw new Error(`${name} is required`);
	return value;
}

function resolvePath(value: string): string {
	return isAbsolute(value) ? value : resolve(process.cwd(), value);
}

interface PythonCommand {
	command: string;
	args: (script: string, rest: string[]) => string[];
}

function pythonCommand(): PythonCommand {
	const explicit = process.env.ORCHESTRA_TOUR_PYTHON;
	if (explicit) {
		return { command: explicit, args: (script, rest) => [script, ...rest] };
	}
	const venv = process.env.VIRTUAL_ENV;
	if (venv) {
		const candidate = join(venv, "bin", "python");
		if (existsSync(candidate)) {
			return { command: candidate, args: (script, rest) => [script, ...rest] };
		}
	}
	const local = join(HEAD_ROOT, ".venv", "bin", "python");
	if (existsSync(local)) {
		return { command: local, args: (script, rest) => [script, ...rest] };
	}
	return {
		command: "uv",
		args: (script, rest) => ["run", "python", script, ...rest],
	};
}

async function startServer(
	tree: string,
	revision: string,
	storeRoot: string,
): Promise<Server> {
	const port = await allocateLoopbackPort();
	const python = pythonCommand();
	const env: NodeJS.ProcessEnv = {
		...process.env,
		ORCHESTRA_TOUR_TREE: tree,
		ORCHESTRA_TOUR_REVISION: revision,
	};
	delete env.ORCHESTRA_JOB;
	delete env.CANON_STORE;
	delete env.ORCHESTRA_STORE;
	env.PYTHONPATH = [tree, env.PYTHONPATH].filter(Boolean).join(":");
	const child = spawn(
		python.command,
		python.args(SERVER, ["--port", String(port), "--store", storeRoot]),
		{ cwd: HEAD_ROOT, env, stdio: ["ignore", "pipe", "pipe"] },
	);
	let stderr = "";
	child.stderr?.setEncoding("utf8");
	child.stderr?.on("data", (chunk: string) => {
		stderr += chunk;
	});
	let stdout = "";
	child.stdout?.setEncoding("utf8");
	child.stdout?.on("data", (chunk: string) => {
		stdout += chunk;
	});
	const url = `http://127.0.0.1:${port}`;
	const deadline = Date.now() + 90_000;
	let lastFetchError = "";
	while (Date.now() < deadline) {
		if (child.exitCode !== null) {
			throw new Error(
				`tour server exited with ${child.exitCode}: ${(stderr || stdout).trim()}`,
			);
		}
		try {
			const response = await fetch(`${url}/api/token`);
			if (response.ok) {
				return { child, url, stderr: () => `${stderr}${stdout}` };
			}
		} catch (error) {
			lastFetchError = String(error);
		}
		await new Promise((done) => setTimeout(done, 200));
	}
	child.kill("SIGKILL");
	throw new Error(
		`tour server did not start: ${(stderr || stdout).trim()} ${lastFetchError}`,
	);
}

async function stopServer(child: ChildProcess): Promise<void> {
	if (child.exitCode !== null) return;
	const exited = new Promise<void>((done) => {
		child.once("exit", () => done());
	});
	child.kill("SIGTERM");
	await Promise.race([
		exited,
		new Promise<void>((done) => setTimeout(done, 5_000)),
	]);
	if (child.exitCode === null) {
		child.kill("SIGKILL");
	}
}

async function runScenarioAtWidth(
	browser: Browser,
	tree: string,
	revision: string,
	scenario: TourScenario,
	width: number,
	outDir: string,
): Promise<RunResult> {
	const work = await mkdtemp(join(tmpdir(), "orchestra-tour-"));
	const storeRoot = join(work, "store");
	const videoDir = join(work, "video");
	await mkdir(storeRoot, { recursive: true });
	await mkdir(videoDir, { recursive: true });
	let server: Server | null = null;
	let failure: RunResult["result"] = "passed";
	let error: string | null = null;
	let screenshot: string | null = null;
	let images: ImageResult[] = [];
	let clip: string | null = null;
	let durationMs = 0;
	let started = 0;
	try {
		server = await startServer(tree, revision, storeRoot);
		started = performance.now();
		const context = await browser.newContext({
			baseURL: server.url,
			viewport: { width, height: 900 },
			reducedMotion: "reduce",
			...(width === 1280
				? {
						recordVideo: {
							dir: videoDir,
							size: { width: 1280, height: 900 },
						},
					}
				: {}),
		});
		const page = await context.newPage();
		page.setDefaultTimeout(4_000);
		page.setDefaultNavigationTimeout(10_000);
		await page.clock.setFixedTime("2026-01-05T12:30:00Z");
		await drawPointer(page);
		const run = {
			page,
			url: server.url,
			scenarioId: scenario.id,
			width,
			outputDir: outDir,
			images: [] as ImageResult[],
		};
		beginTourScenario(run);
		try {
			await scenario.steps(scenarioContext(run));
		} catch (caught: unknown) {
			failure = "failed";
			error =
				caught instanceof Error
					? (caught.stack ?? caught.message)
					: String(caught);
			const name = `${scenario.id}-failure.png`;
			try {
				await page.screenshot({
					path: join(outDir, name),
					fullPage: true,
					animations: "disabled",
				});
				screenshot = name;
			} catch {
				screenshot = null;
			}
		} finally {
			images = [...run.images];
			endTourScenario();
		}
		await context.close();
		if (width === 1280) {
			durationMs = performance.now() - started;
			const video = page.video();
			if (video !== null) {
				const name = `${scenario.id}.webm`;
				await video.saveAs(join(outDir, name));
				clip = name;
			}
		}
	} finally {
		if (server !== null) await stopServer(server.child);
		await rm(work, { recursive: true, force: true });
	}
	return {
		result: failure,
		error,
		screenshot,
		clip,
		images,
		durationMs,
	};
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null;
}

function normalizeScenario(value: unknown): TourScenario | null {
	if (!isRecord(value) || typeof value.id !== "string") return null;
	const steps = value.steps ?? value.run ?? value.execute;
	if (typeof steps !== "function") return null;
	const sentence =
		typeof value.sentence === "string"
			? value.sentence
			: typeof value.title === "string"
				? value.title
				: value.id;
	const isNew = value.new === true;
	return {
		id: value.id,
		sentence,
		new: isNew,
		steps: steps as (context: TourContext) => Promise<void> | void,
	};
}

function collectScenarios(value: unknown): TourScenario[] {
	const found: TourScenario[] = [];
	const add = (item: unknown): void => {
		const normalized = normalizeScenario(item);
		if (normalized !== null) found.push(normalized);
	};
	if (Array.isArray(value)) {
		for (const item of value) add(item);
	} else {
		add(value);
	}
	return found;
}

const HELPERS_IMPORT = /from\s+["'][^"']*helpers(?:\.ts)?["']/g;

async function loadScenarios(scriptPath: string): Promise<TourScenario[]> {
	clearRegisteredScenarios();
	const source = await readFile(scriptPath, "utf8");
	const staged = join(import.meta.dirname, `.tour-script-${process.pid}.ts`);
	await writeFile(
		staged,
		source.replace(HELPERS_IMPORT, 'from "./helpers.ts"'),
	);
	let loaded: unknown;
	try {
		loaded = await import(pathToFileURL(staged).href);
	} finally {
		await rm(staged, { force: true });
	}
	let exported: unknown = loaded;
	if (isRecord(loaded)) {
		exported = loaded.default ?? loaded.scenarios ?? loaded.tour;
	}
	const api = {
		scenario: scenarioHelper,
		seed: seedHelper,
		page: pageHelper,
		show: showHelper,
	};
	if (typeof exported === "function") {
		const result: unknown = await (
			exported as (helpers: typeof api) => unknown
		)(api);
		const found = collectScenarios(result);
		if (found.length > 0) return found;
	} else {
		const found = collectScenarios(exported);
		if (found.length > 0) return found;
	}
	const registered = registeredScenarios();
	if (registered.length === 0) {
		throw new Error(`tour script exports no scenarios: ${scriptPath}`);
	}
	return registered;
}

test("tour", async ({ browser }) => {
	const scriptPath = resolvePath(requiredEnv("ORCHESTRA_TOUR_SCRIPT"));
	const tree = resolvePath(
		process.env.ORCHESTRA_TOUR_TREE ??
			resolve(import.meta.dirname, "../../../.."),
	);
	const revision = process.env.ORCHESTRA_TOUR_REVISION ?? "head";
	const outDir = resolvePath(requiredEnv("ORCHESTRA_TOUR_OUT"));
	await rm(outDir, { recursive: true, force: true });
	await mkdir(outDir, { recursive: true });
	const scenarios = await loadScenarios(scriptPath);
	const results: ScenarioManifest[] = [];
	let totalClipMs = 0;
	for (const scenario of scenarios) {
		if (scenario.new && revision === "base") {
			results.push({
				id: scenario.id,
				sentence: scenario.sentence,
				new: true,
				result: "skipped",
				error: null,
				screenshot: null,
				clip: null,
				images: [],
			});
			continue;
		}
		const wide = await runScenarioAtWidth(
			browser,
			tree,
			revision,
			scenario,
			1280,
			outDir,
		);
		totalClipMs += wide.durationMs;
		const narrow = await runScenarioAtWidth(
			browser,
			tree,
			revision,
			scenario,
			390,
			outDir,
		);
		const failed = wide.result === "failed" || narrow.result === "failed";
		results.push({
			id: scenario.id,
			sentence: scenario.sentence,
			new: scenario.new,
			result: failed ? "failed" : "passed",
			error: wide.error ?? narrow.error,
			screenshot: wide.screenshot ?? narrow.screenshot,
			clip: wide.clip,
			images: [...wide.images, ...narrow.images],
		});
	}
	assertWalkthroughWithinLimit(totalClipMs);
	const manifest = { revision, scenarios: results };
	const pending = join(outDir, "manifest.tmp");
	await writeFile(pending, JSON.stringify(manifest));
	await rename(pending, join(outDir, "manifest.json"));
});
