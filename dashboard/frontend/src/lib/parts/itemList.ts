import type Check from "@lucide/svelte/icons/check";

export interface ListRow {
	key: string;
	href: string;
	title: string;
	line: string;
	link: { href: string; title: string } | null;
	area: string;
	areaTitle: string;
	recordedAt: string;
}

export interface ListGroup {
	id: string;
	title: string;
	open: boolean;
	tone: "now" | "done" | "dim";
	icon: typeof Check;
	rows: ListRow[];
}
