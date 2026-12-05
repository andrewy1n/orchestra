// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { expect, it } from "vitest";
import HubTag from "./HubTag.svelte";

it.each([
	["deliver", "Deliver"],
	["evaluate", "Evaluate"],
	["repair", "Repair"],
])(
	"shows the shared %s icon and label in a Work idea tag",
	async (kind, label) => {
		const target = document.createElement("div");
		const tag = mount(HubTag, {
			target,
			props: { kind: "idea", ideaKind: kind },
		});
		try {
			flushSync();
			const badge = target.querySelector('[data-kind="' + kind + '"]');
			expect(badge?.textContent?.trim()).toBe(label);
			expect(badge?.querySelector("svg[aria-hidden=true]")).not.toBeNull();
		} finally {
			await unmount(tag);
		}
	},
);
