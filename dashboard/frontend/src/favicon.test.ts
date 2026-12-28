// @vitest-environment node
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

describe("favicon", () => {
	it.each(["index.html", "gallery.html"])(
		"%s links the dashboard icon",
		(file) => {
			const html = readFileSync(path.join(root, file), "utf8");
			expect(html).toContain('rel="icon" href="/favicon.svg"');
			expect(html).toContain('rel="icon" href="/favicon.ico"');
			expect(html).toContain(
				'rel="apple-touch-icon" href="/apple-touch-icon.png"',
			);
		},
	);

	it("ships the icon files from the sidebar mark", () => {
		const svg = readFileSync(path.join(root, "public/favicon.svg"), "utf8");
		expect(svg).toContain(
			'<rect x="14.2" y="6.5" width="3" height="15.2" fill="#edeef0"/>',
		);
		expect(svg.indexOf("<ellipse")).toBeGreaterThan(
			svg.indexOf('<rect x="14.2" y="6.5"'),
		);
		expect(svg).toContain(
			'd="M14.2 6.5h3c4.7.35 7.7 2.7 8.15 7.35-1.7-2.55-4.15-4.15-7.15-4.7H14.2z"',
		);
		expect(existsSync(path.join(root, "public/favicon.ico"))).toBe(true);
		expect(existsSync(path.join(root, "public/apple-touch-icon.png"))).toBe(
			true,
		);
	});
});
