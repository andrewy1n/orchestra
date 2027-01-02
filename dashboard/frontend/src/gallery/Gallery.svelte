<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import CircleStop from "@lucide/svelte/icons/circle-stop";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import Microscope from "@lucide/svelte/icons/microscope";
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Tabs from "$lib/components/ui/tabs/index.js";
  import AreaMenu from "$lib/parts/AreaMenu.svelte";
  import CardRow from "$lib/parts/CardRow.svelte";
  import DiffSize from "$lib/parts/DiffSize.svelte";
  import Fact from "$lib/parts/Fact.svelte";
  import FilterChips from "$lib/parts/FilterChips.svelte";
  import ItemList from "$lib/parts/ItemList.svelte";
  import ItemPage from "$lib/parts/ItemPage.svelte";
  import type { ListGroup } from "$lib/parts/itemList";
  import KindBadge from "$lib/parts/KindBadge.svelte";
  import Label from "$lib/parts/Label.svelte";
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import ModelName from "$lib/parts/ModelName.svelte";
  import Peek from "$lib/parts/Peek.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import NeedTile from "$lib/screens/NeedTile.svelte";
  import PhaseBranches from "$lib/screens/PhaseBranches.svelte";
  import PhaseCard from "$lib/screens/PhaseCard.svelte";
  import PhaseStrip from "$lib/screens/PhaseStrip.svelte";
  import { applyTheme, currentTheme, saveTheme, toggle } from "../theme";
  import Sample from "./Sample.svelte";
  import { branchPhases, branchTasks, colours, corners, kinds, needs, phases, textSizes } from "./samples";

  let theme = $state(currentTheme());
  let filter = $state("all");
  let area = $state("all");
  const areaOptions = [
    { value: "all", label: "All areas" },
    { value: "dashboard", label: "Dashboard" },
    { value: "none", label: "Unassigned" },
  ];
  const itemGroups: ListGroup[] = [
    {
      id: "research",
      title: "Needs research",
      open: true,
      tone: "now",
      icon: Microscope,
      rows: [
        {
          key: "measure-filters",
          href: "#/",
          title: "Measure how often people save a filter",
          line: "How many people reuse a saved filter?",
          link: null,
          area: "dashboard",
          areaTitle: "Dashboard",
          recordedAt: "2026-01-01T00:00:00+00:00",
        },
        {
          key: "filter-names",
          href: "#/",
          title: "Name the saved filters",
          line: "Became",
          link: { href: "#/", title: "Save the filters" },
          area: "",
          areaTitle: "Unassigned",
          recordedAt: "2026-01-01T00:00:00+00:00",
        },
      ],
    },
  ];

  function switchTheme(): void {
    theme = toggle(theme);
    saveTheme(theme);
    applyTheme(theme);
  }

  const pendingPhases = $state<(typeof phases)[number]["item"][] | null>(null);
</script>

<main class="page grid gap-10 px-4 py-8 sm:px-8" data-gallery>
  <header class="flex flex-wrap items-center justify-between gap-4">
    <div>
      <h1 class="text-3xl font-semibold">Part gallery</h1>
      <p class="text-sm text-muted-foreground">A starting point for new designs. DESIGN.md describes the intent.</p>
    </div>
    <Button variant="outline" onclick={switchTheme}>Show {toggle(theme)} theme</Button>
  </header>

  <Sample title="PhaseCard" use="Summary of one phase.">
    <div class="grid items-start gap-5 lg:grid-cols-2">
      {#each phases as { state, item } (state)}
        <div class="grid min-w-0 gap-2" data-state-sample={state}>
          <span class="text-xs text-muted-foreground">{state}</span>
          <PhaseCard {item} />
        </div>
      {/each}
    </div>
  </Sample>

  <Sample title="PhaseBranches" use="Phases on one line. Each phase is a branch, and it splits where tasks run at the same time.">
    <div class="surface p-5">
      <PhaseBranches effort="saved-filters" phases={branchPhases} tasks={branchTasks} label="Phases of Saved filters" />
    </div>
  </Sample>

  <Sample title="PhaseStrip" use="Finished phases in a list row, as a small drawing with no names.">
    <PhaseStrip phases={branchPhases.filter((phase) => phase.state === "done")} tasks={branchTasks} width={440} />
  </Sample>

  <Sample title="NeedTile" use="An item that waits on a person. Only a blocked item is red.">
    <div class="grid items-start gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {#each needs as item (item.id)}
        <NeedTile {item} titles={new Map()} />
      {/each}
    </div>
  </Sample>

  <Sample title="surface" use="One discrete item, or one list. Do not put a surface inside a surface.">
    <div class="grid items-start gap-5 lg:grid-cols-2">
      <div class="surface p-5 text-sm">One discrete item.</div>
      <div class="surface">
        <div class="surface-band px-5 py-3 text-sm font-semibold">Title row with surface-band</div>
        <p class="p-5 text-sm">The body of the item.</p>
      </div>
      <ul class="surface surface-list" data-surface-list>
        {#each ["Read the saved filters", "Show the filter menu", "Remember the last filter"] as row (row)}
          <li class="lrow"><span class="text">{row}</span></li>
        {/each}
      </ul>
    </div>
  </Sample>

  <Sample title="SectionHeading" use="A heading that sits directly on the page, with an optional count.">
    <div class="flex flex-wrap gap-10">
      <SectionHeading title="In progress" count={3} />
      <SectionHeading title="Timeline" />
    </div>
  </Sample>

  <Sample title="CardRow, Fact and DiffSize" use="The summary line of a phase or a merged change. The whole row can be a link.">
    <div class="grid items-start gap-4 lg:grid-cols-2">
      <div class="surface">
        <CardRow tone="done" href="#/">
          {#snippet icon()}<GitMerge size={22} />{/snippet}
          {#snippet title()}<b>Save the filters</b>{" "}<span>#12</span>{/snippet}
          {#snippet facts()}
            <Fact tone="ok">{#snippet icon()}<Check size={14} aria-hidden="true" />{/snippet}3 requirements proven</Fact>
            <DiffSize additions={120} deletions={14} />
          {/snippet}
        </CardRow>
      </div>
      <div class="surface">
        <CardRow tone="bad">
          {#snippet icon()}<CircleStop size={22} />{/snippet}
          {#snippet title()}<b>Remember the last filter</b>{/snippet}
          {#snippet facts()}<Fact>Stopped 12 min ago</Fact>{/snippet}
          {#snippet action()}<Button variant="outline" size="xs">Copy prompt</Button>{/snippet}
        </CardRow>
      </div>
    </div>
  </Sample>

  <Sample title="ItemList" use="A list of items by state. Ideas and Repairs use it. The tabs split open from closed, and the search and the area menu narrow the list. A row has no button.">
    <ItemList title="Sample items" noun="items" groups={itemGroups} />
  </Sample>

  <Sample title="ItemPage" use="The page of one item. The text is on the left. One side column holds the main action and the facts. On a phone the side column is below the title.">
    <ItemPage
      listHref="#/"
      listLabel="Sample items"
      title="Measure how often people save a filter"
      facts={[
        { label: "Stage", value: "Needs research" },
        { label: "Area", value: "Dashboard" },
        { label: "Age", value: "3 days ago" },
      ]}
    >
      {#snippet action()}<Button size="sm">Copy prompt</Button>{/snippet}
      <p>People save filters, but nobody knows whether they come back to them.</p>
    </ItemPage>
  </Sample>

  <Sample title="AreaMenu" use="The choice of an area. It opens with a click or a key, moves with the arrow keys, and closes with Escape.">
    <AreaMenu bind:value={area} options={areaOptions} />
  </Sample>

  <Sample title="FilterChips" use="A filter for a list. Each choice shows its count.">
    <FilterChips
      label="Sample filter"
      options={[{ value: "all", label: "All", count: 12 }, { value: "stopped", label: "Stopped", count: 4 }]}
      bind:value={filter}
    />
  </Sample>

  <Sample title="Peek and LinkPeek" use="More detail in a panel. Peek opens from a button and LinkPeek opens from a link.">
    <div class="flex flex-wrap gap-10 text-sm">
      <Peek>
        {#snippet trigger(props)}
          <button {...props} type="button" class="peek-hint">Full weight</button>
        {/snippet}
        <strong>How much process this phase gets</strong>
        <p>The spec and design are reviewed before the build.</p>
      </Peek>
      <LinkPeek>
        {#snippet trigger(props)}
          <a {...props} href="#/">Save the filters</a>
        {/snippet}
        <strong>Save the filters</strong>
        <p>People set the same filters each time they open the page.</p>
      </LinkPeek>
    </div>
  </Sample>

  <Sample title="Status and Label" use="A state is a plain word. Only a problem gets a shape. A label is a tag on an item. A model shows its full name.">
    <div class="flex flex-wrap items-center gap-5">
      <Status>Not started</Status>
      <Status tone="now">In progress</Status>
      <Status tone="ok">Done</Status>
      <Status tone="bad">Blocked</Status>
      <Status tone="ok" href="#/">Open #12</Status>
    </div>
    <div class="flex flex-wrap gap-2">
      {#each ["dashboard", "design"] as label (label)}<Label>{label}</Label>{/each}
    </div>
    <div class="flex flex-wrap gap-5">
      {#each ["claude-opus-5-5", "gpt-5.5", "opencode-go/deepseek-v4.1-flash", "opencode-go/subq-savant-1.5"] as model (model)}<ModelName {model} />{/each}
    </div>
  </Sample>

  <Sample title="Controls" use="Controls are neutral. Use one primary button in a group.">
    <div class="flex flex-wrap items-center gap-4">
      <Button>Primary</Button>
      <Button variant="outline">Outline</Button>
      <Button variant="ghost">Ghost</Button>
      <Button disabled>Disabled</Button>
      <input class="control" aria-label="Search sample" placeholder="Search" />
      <select class="control" aria-label="Area sample"><option>All areas</option></select>
    </div>
    <Tabs.Root value="overview">
      <Tabs.List class="phase-tabs" aria-label="Sample tabs">
        {#each ["Overview", "Contract", "Plan", "Proof"] as tab (tab)}
          <Tabs.Trigger class="phase-tab" value={tab.toLowerCase()}>{tab}</Tabs.Trigger>
        {/each}
      </Tabs.List>
    </Tabs.Root>
  </Sample>

  <Sample title="KindBadge" use="The kind of an effort.">
    <div class="flex flex-wrap gap-6">
      {#each kinds as kind (kind)}<KindBadge {kind} />{/each}
    </div>
  </Sample>

  <Sample title="Loadable" use="A view that waits for server data. It draws the view with sample data.">
    <Loadable data={pendingPhases} sample={phases.map(({ item }) => item)} label="phases">
      {#snippet children(items)}
        <div class="grid gap-3">
          {#each items.slice(0, 1) as item (item.subject)}<PhaseCard {item} />{/each}
        </div>
      {/snippet}
    </Loadable>
  </Sample>

  <Sample title="LoadingLines" use="Text, a preview or a hover panel that waits for server data.">
    <LoadingLines label="text" card />
  </Sample>

  <Sample title="Colour" use="Colour means progress, a block or a failure.">
    <div class="grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-7">
      {#each colours as [token, label] (token)}
        <div class="grid gap-1 text-xs">
          <span class="h-12 rounded-[var(--corner)]" style:background="var(--{token})"></span>
          <b>{label}</b>
          <code class="text-muted-foreground">--{token}</code>
        </div>
      {/each}
    </div>
  </Sample>

  <Sample title="Text size" use="All text uses one of these sizes.">
    <div class="grid gap-2">
      {#each textSizes as size (size)}
        <p class={size}>Save the filters <code class="text-xs text-muted-foreground">{size}</code></p>
      {/each}
    </div>
  </Sample>

  <Sample title="Corner" use="Larger parts have larger corners.">
    <div class="grid grid-cols-2 gap-4 sm:grid-cols-5">
      {#each corners as token (token)}
        <div class="grid gap-1 text-xs">
          <span class="h-14 bg-accent" style:border-radius="var(--{token})"></span>
          <code class="text-muted-foreground">--{token}</code>
        </div>
      {/each}
    </div>
  </Sample>
</main>
