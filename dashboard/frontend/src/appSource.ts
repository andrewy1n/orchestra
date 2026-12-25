import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

const FILES = [
	"App.svelte",
	"lib/screens/Area.svelte",
	"lib/screens/AreasExplorer.svelte",
	"lib/screens/areas/AreaPage.svelte",
	"lib/screens/areas/AreasOverview.svelte",
	"lib/screens/Breadcrumb.svelte",
	"lib/screens/CommandPalette.svelte",
	"lib/screens/Rail.svelte",
	"lib/screens/StatusBar.svelte",
	"lib/screens/TopBar.svelte",
	"lib/screens/Home.svelte",
	"lib/screens/MilestoneHead.svelte",
	"lib/screens/MilestonePage.svelte",
	"lib/screens/PhaseLink.svelte",
	"lib/screens/Journal.svelte",
	"lib/screens/NeedsGrid.svelte",
	"lib/screens/NeedTile.svelte",
	"lib/screens/Overlay.svelte",
	"lib/screens/PhasePage.svelte",
	"lib/screens/ConfirmModal.svelte",
	"lib/state/polling.svelte.ts",
	"lib/state/areas.svelte.ts",
	"lib/state/journal.svelte.ts",
	"lib/state/overlay.svelte.ts",
	"lib/state/phase.svelte.ts",
	"lib/state/refs.ts",
	"lib/state/route.svelte.ts",
];

export const appSource = FILES.map((file) =>
	readFileSync(path.join(here, file), "utf8"),
).join("\n");
