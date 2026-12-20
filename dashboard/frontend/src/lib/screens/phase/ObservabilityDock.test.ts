// @vitest-environment jsdom

import { flushSync } from "svelte";
import { createClassComponent } from "svelte/legacy";
import { afterEach, describe, expect, it } from "vitest";
import type { DeliverEvent, DeliverResponse } from "../../../api-types";
import type { GraphNode } from "../../../taskGraph";
import { deliver, taskAttempt } from "../../../testing/deliverFixture";
import ObservabilityDock from "./ObservabilityDock.svelte";

function node(
	id: string,
	wave: string,
	status: string,
	subject = id,
): GraphNode {
	return {
		id,
		wave,
		label: subject,
		status,
		signal: status,
		lane: 0,
		index: 0,
		details: { subject },
	};
}

function addEvents(
	data: DeliverResponse,
	events: (Partial<DeliverEvent> &
		Pick<DeliverEvent, "group" | "kind" | "summary">)[],
): void {
	for (const [index, entry] of events.entries()) {
		let group = data.event_groups.find(({ group }) => group === entry.group);
		if (!group) {
			group = {
				group: entry.group,
				step: "step",
				events: [],
				counts: [],
				cost_usd: 0,
				tokens_total: 0,
			};
			data.event_groups.push(group);
		}
		group.events.push({
			at: new Date(Date.UTC(2026, 0, 1, 0, 0, index)).toISOString(),
			scope: data.phase,
			fields: {},
			stats: {},
			issue: null,
			excerpt: null,
			...entry,
		});
	}
}

const alpha = node("task-a", "2", "running", "alpha");
const beta = node("task-b", "2", "running", "beta");
const lane = node("stabilize:repair:1:types", "stabilize", "done");
const nodes = [node("task-old", "1", "done", "old"), alpha, beta, lane];
const excerpt = "<img src=x onerror=alert(1)> rate limit";

function liveData(): DeliverResponse {
	const data = deliver({ stage: "build" });
	data.task_attempts.push(
		taskAttempt({
			task: "alpha+1",
			members: ["alpha", "beta"],
			role: "batch",
			job_id: "shared",
			running: true,
		}),
	);
	addEvents(data, [
		{
			group: "wave-1",
			kind: "WAVE",
			summary: "Started first wave",
			fields: { tasks: ["old"] },
		},
		{
			group: "wave-2",
			kind: "WAVE",
			summary: "Started second wave",
			fields: { tasks: ["alpha", "beta"] },
		},
		{
			group: "batch",
			kind: "WAIT",
			summary: "Quota wait",
			scope: "alpha+1",
			issue: "quota",
		},
		{ group: "build", kind: "JOB", summary: "Old job ended", scope: "old" },
		{
			group: "batch",
			kind: "ROUTING",
			summary: "Batch runner selected",
			scope: "alpha+1",
			fields: { job_id: "shared" },
		},
		{
			group: "land",
			kind: "REFUSED",
			summary: "Alpha refused",
			scope: "alpha",
			issue: "refused",
		},
		{
			group: "batch",
			kind: "FAULT",
			summary: "Batch fault",
			scope: "alpha+1",
			issue: "rate_limit",
			excerpt,
			fields: { runner: "codex" },
		},
		{
			group: "phase-verify",
			kind: "VERIFY",
			summary: "Blocking checks failed",
			issue: "blocked",
		},
		{ group: "review", kind: "VERIFY", summary: "Review passed" },
		{
			group: "repair-1",
			kind: "REPAIR",
			summary: "Repair started",
			fields: { round: 1, lanes: ["types"] },
		},
		{
			group: "repair",
			kind: "JOB",
			summary: "Types lane committed",
			scope: "r1-types",
		},
		{
			group: "repair-1",
			kind: "REPAIR",
			summary: "Repair completed",
			fields: { round: 1, outcome: "repaired" },
		},
		{ group: "wave-3", kind: "WAVE", summary: "Started third wave" },
	]);
	return data;
}

let mounted: ReturnType<typeof setup> | undefined;
function setup(
	data: DeliverResponse | null,
	selected?: GraphNode,
	extra: { loading?: boolean; error?: string } = {},
) {
	return createClassComponent({
		component: ObservabilityDock,
		target: document.body,
		props: { data, nodes, selected, ...extra },
	});
}

function button(label: string): HTMLButtonElement {
	const result = [...document.querySelectorAll("button")].find((element) =>
		element.textContent?.includes(label),
	);
	if (!result) throw new Error(`Missing button ${label}`);
	return result;
}

function click(label: string): void {
	button(label).click();
	flushSync();
}

afterEach(() => {
	mounted?.$destroy();
	mounted = undefined;
});

describe("Build observability dock", () => {
	it("groups interleaved steps and keeps explicit expansions across refreshed snapshots", () => {
		const data = liveData();
		mounted = setup(data);
		expect(button("Wave 1").getAttribute("aria-expanded")).toBe("false");
		expect(button("Wave 2").getAttribute("aria-expanded")).toBe("true");
		expect(button("Phase verify 1").getAttribute("aria-expanded")).toBe("true");
		expect(button("Repair round 1").getAttribute("aria-expanded")).toBe(
			"false",
		);
		expect(button("Wave 3").getAttribute("aria-expanded")).toBe("false");
		expect(button("Wave 2").textContent).toContain("Active");
		click("Repair round 1");
		expect(button("Repair completed")).toBeTruthy();
		click("Wave 1");
		expect(button("Old job ended")).toBeTruthy();
		click("Batch fault");
		expect(document.body.textContent).toContain(excerpt);
		expect(document.querySelector("img")).toBeNull();
		click("Phase verify 1");
		const next = structuredClone(data);
		next.event_groups
			.find(({ group }) => group === "build")
			?.events.push({
				at: "2026-01-02T00:00:00Z",
				group: "build",
				scope: "old",
				kind: "JOB",
				summary: "Late first wave event",
				issue: null,
				fields: {},
				stats: {},
				excerpt: null,
			});
		mounted.$set({
			data: next,
			nodes: [...nodes, node("task-next", "3", "running")],
		});
		flushSync();
		expect(button("Wave 3").getAttribute("aria-expanded")).toBe("true");
		expect(button("Wave 1").getAttribute("aria-expanded")).toBe("true");
		expect(button("Late first wave event")).toBeTruthy();
		expect(button("Phase verify 1").getAttribute("aria-expanded")).toBe(
			"false",
		);
		expect(button("Batch fault").getAttribute("aria-expanded")).toBe("true");
	});

	it("keeps a pre-claim batch wait on its members and in their wave", () => {
		const data = deliver({ stage: "build" });
		data.task_attempts.push(
			taskAttempt({
				task: "alpha+1",
				members: ["old"],
				role: "batch",
				job_id: "earlier",
			}),
			taskAttempt({
				task: "alpha+1",
				members: ["beta"],
				role: "batch",
				job_id: "later",
			}),
		);
		addEvents(data, [
			{
				group: "wave-1",
				kind: "WAVE",
				summary: "Started first wave",
				fields: { tasks: ["old"] },
			},
			{
				group: "wave-2",
				kind: "WAVE",
				summary: "Started second wave",
				fields: { tasks: ["alpha", "beta"] },
			},
			{
				group: "batch",
				kind: "WAIT",
				summary: "Waiting before a claim",
				scope: "alpha+1",
				issue: "quota",
				fields: { members: ["alpha"] },
			},
			{
				group: "batch",
				kind: "ROUTING",
				summary: "No runner for the next batch",
				scope: "alpha+1",
				issue: "no-runner",
				fields: { members: ["beta"] },
			},
			{
				group: "batch",
				kind: "FAULT",
				summary: "Later batch fault",
				scope: "alpha+1",
				issue: "rate_limit",
				fields: { job_id: "later", members: ["beta"], runner: "codex" },
			},
		]);
		mounted = setup(data, alpha);
		expect(button("Wave 2").parentElement?.textContent).toContain(
			"Waiting before a claim",
		);
		expect(button("Wave 2").parentElement?.textContent).toContain(
			"No runner for the next batch",
		);
		expect(button("Wave 1").parentElement?.textContent).not.toContain(
			"Waiting before a claim",
		);
		const [issue, selected] = document.querySelectorAll<HTMLInputElement>(
			'input[type="checkbox"]',
		);
		issue.click();
		selected.click();
		flushSync();
		expect(document.body.textContent).toContain("Waiting before a claim");
		expect(document.body.textContent).not.toContain("Later batch fault");
		expect(document.body.textContent).not.toContain(
			"No runner for the next batch",
		);
		mounted.$set({ selected: beta });
		flushSync();
		expect(document.body.textContent).toContain("Later batch fault");
		expect(document.body.textContent).toContain("No runner for the next batch");
		expect(document.body.textContent).not.toContain("Waiting before a claim");
	});

	it("combines filters for the selected batch member and scopes the selected repair lane", () => {
		mounted = setup(liveData(), beta);
		const [issue, selected] = document.querySelectorAll<HTMLInputElement>(
			'input[type="checkbox"]',
		);
		const search = document.querySelector<HTMLInputElement>(
			'input[type="search"]',
		);
		const kind = document.querySelector("select");
		if (!search || !kind) throw new Error("Missing activity controls");
		issue.click();
		selected.click();
		search.value = "CODEX";
		search.dispatchEvent(new Event("input"));
		kind.value = "FAULT";
		kind.dispatchEvent(new Event("change"));
		flushSync();
		expect(button("Batch fault")).toBeTruthy();
		expect(document.body.textContent).not.toContain("Alpha refused");
		expect(document.body.textContent).not.toContain("Quota wait");

		mounted.$set({ selected: lane });
		flushSync();
		expect(document.body.textContent).toContain(
			"No events match the current filters.",
		);
		issue.click();
		search.value = "";
		search.dispatchEvent(new Event("input"));
		kind.value = "JOB";
		kind.dispatchEvent(new Event("change"));
		flushSync();
		expect(button("Types lane committed")).toBeTruthy();
		expect(document.body.textContent).not.toContain("Repair completed");
		expect(document.body.textContent).not.toContain("Old job ended");
	});

	it("shows empty views and renders runner and cost rows from the snapshot", () => {
		mounted = setup(deliver(null));
		expect(document.body.textContent).toContain(
			"No activity telemetry recorded.",
		);
		click("Runners");
		expect(document.body.textContent).toContain("No runner pools recorded.");
		click("Cost Breakdown");
		expect(document.body.textContent).toContain("No job costs recorded.");

		const data = liveData();
		data.runners = {
			tiers: [
				{ tier: "light", policy: "least-used", runners: ["codex", "haiku"] },
			],
			runners: [
				{
					name: "codex",
					state: "busy",
					phase: data.phase,
					role: "batch",
					task: "alpha+1",
					cooldown_end: null,
					fault_streak: 0,
					quota_used: 2,
					quota_max: 8,
					quota_reset: null,
				},
				{
					name: "haiku",
					state: "paused",
					phase: null,
					role: null,
					task: null,
					cooldown_end: 1767225600,
					fault_streak: 3,
					quota_used: 0,
					quota_max: null,
					quota_reset: null,
				},
			],
		};
		data.role_costs = [
			{ role: "batch", jobs: 1, cost_usd: 0.25, tokens_total: 4096, share: 1 },
		];
		mounted.$set({ data });
		flushSync();
		const cells = (row: HTMLTableRowElement): string[] =>
			[...row.cells].map((cell) => cell.textContent?.trim() ?? "");
		const costRow = document.querySelector(
			'table[aria-label="Cost by role"] tbody tr',
		);
		if (!(costRow instanceof HTMLTableRowElement))
			throw new Error("Missing cost row");
		expect(cells(costRow)).toEqual([
			"batch",
			"1",
			(4096).toLocaleString(),
			"$0.25",
			"100%",
		]);
		click("Runners (2)");
		const rows = [
			...document.querySelectorAll(
				'table[aria-label="Runner pools and usage"] tbody tr',
			),
		]
			.filter(
				(row): row is HTMLTableRowElement => row instanceof HTMLTableRowElement,
			)
			.map(cells);
		expect(rows[0]).toEqual([
			"light least-used",
			"codex",
			"busy",
			`batch, alpha+1, ${data.phase}`,
			"—",
			"2 / 8",
			"—",
		]);
		expect(rows[1]).toEqual([
			"light least-used",
			"haiku",
			"paused",
			"—",
			new Date(1767225600000).toLocaleString(),
			"—",
			"—",
		]);
	});

	it("caps long groups to 10 rows by default and formats expanded details cleanly", () => {
		const data = deliver({ stage: "build" });
		addEvents(
			data,
			Array.from({ length: 12 }, (_, idx) => ({
				group: "wave-1",
				kind: "ROUTING",
				summary: `Event number ${idx + 1}`,
				scope: "alpha",
				issue: idx === 11 ? "retry" : null,
				fields: {
					job_id: `job-${idx + 1}`,
					pool: ["sol", "sonnet"],
					dropped: [],
				},
			})),
		);
		mounted = setup(data, alpha);
		const more = document.querySelector<HTMLButtonElement>(
			'[data-activity-more="wave-2"]',
		);
		expect(more?.textContent?.trim()).toBe("Show 2 earlier events");
		expect(document.body.textContent).not.toContain("Event number 1\n");
		more?.click();
		flushSync();
		expect(document.body.textContent).toContain("Event number 1");
		click("Event number 12");
		expect(document.body.textContent).toContain("sol, sonnet");
		expect(document.body.textContent).not.toContain('["sol","sonnet"]');
		expect(document.body.textContent).toContain("job id: job-12");
	});

	it("shows loading and error copy instead of empty telemetry while deliver is loading or failed", () => {
		mounted = setup(null, undefined, { loading: true });
		expect(document.body.textContent).toContain("Loading activity telemetry…");
		expect(document.body.textContent).not.toContain(
			"No activity telemetry recorded.",
		);

		mounted.$set({ loading: false, error: "500 Internal Server Error" });
		flushSync();
		expect(document.body.textContent).toContain(
			"Activity telemetry unavailable.",
		);
		expect(document.body.textContent).not.toContain(
			"No activity telemetry recorded.",
		);
	});
});
