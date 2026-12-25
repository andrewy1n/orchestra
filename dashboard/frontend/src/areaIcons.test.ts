import { readFileSync } from "node:fs";
import Layers from "@lucide/svelte/icons/layers";
import { expect, it } from "vitest";
import { AREA_ICONS, areaIcon } from "./areaIcons";

const schema = JSON.parse(
	readFileSync("../../orchestra/composer/schemas/composer.json", "utf8"),
);

it("has a picture for each icon that an area record can name", () => {
	expect(Object.keys(AREA_ICONS).toSorted()).toEqual(
		schema.types.area.fields.icon.enum.toSorted(),
	);
});

it("shows the layers icon for an area with no icon", () => {
	expect(areaIcon("")).toBe(Layers);
});
