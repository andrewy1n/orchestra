import { describe, expect, it } from "vitest";
import type { TaskRow } from "../../../api-types";
import { blueprint } from "../../../testing/phaseFixture";
import { buildModel, shortRevision, UNSCHEDULED } from "./buildModel";

function task(subject: string, status: string, title = ""): TaskRow {
	return { subject, status, title } as TaskRow;
}

describe("build model", () => {
	it("builds wave columns with task titles and status tones", () => {
		const model = buildModel(
			blueprint({
				waves: [
					{ wave: 1, work_items: ["a"] },
					{ wave: 2, work_items: ["b", "c"] },
					{ wave: null, work_items: ["d"] },
				],
			}),
			[task("a", "done", "Alpha"), task("b", "running"), task("c", "ready")],
		);
		expect(model.waves.map((w) => w.label)).toEqual([
			"Wave 1",
			"Wave 2",
			UNSCHEDULED,
		]);
		expect(model.waves[0]?.cards[0]).toMatchObject({
			title: "Alpha",
			tone: "done",
		});
		expect(model.waves[1]?.cards.map((c) => c.tone)).toEqual([
			"running",
			"waiting",
		]);
		expect(model.waves[2]?.cards[0]).toMatchObject({
			title: "d",
			tone: "waiting",
		});
	});

	it("lists repair rounds with short revisions", () => {
		const model = buildModel(
			blueprint({
				repair_rounds: [
					{
						round: 1,
						outcome: "repaired",
						base_revision: "42f7dd3aaaaaaa",
						result_revision: "7102b44bbbbbbb",
					},
					{
						round: 2,
						outcome: "stalled",
						base_revision: "",
						result_revision: "",
					},
				],
			}),
			[],
		);
		expect(model.repairs[0]).toMatchObject({
			label: "Repair 1",
			revisions: "42f7dd3 → 7102b44",
			tone: "done",
		});
		expect(model.repairs[1]).toMatchObject({ revisions: "", tone: "failed" });
		expect(shortRevision("abcdef0123")).toBe("abcdef0");
	});
});
