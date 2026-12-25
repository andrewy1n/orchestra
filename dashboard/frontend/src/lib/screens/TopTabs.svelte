<script lang="ts">
  import Archive from "@lucide/svelte/icons/archive";
  import Layers3 from "@lucide/svelte/icons/layers";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Lightbulb from "@lucide/svelte/icons/lightbulb";
  import { navigation } from "$lib/state/route.svelte";

  const onWork = $derived(navigation.route.name === "home");
  const onArtifacts = $derived(navigation.route.name === "artifacts");
  const onIdeas = $derived(navigation.route.name === "ideas");
</script>

<nav class="top-tabs" data-top-tabs aria-label="Sections">
  <a
    class="top-tab"
    data-tab="work"
    href="#/"
    aria-current={onWork ? "page" : undefined}><LayoutGrid size={16} aria-hidden="true" /> Work</a
  >
  <a
    class="top-tab"
    data-tab="product"
    href="#/areas"
    aria-current={onWork || onIdeas || onArtifacts ? undefined : "page"}><Layers3 size={16} aria-hidden="true" /> Areas</a
  >
  <a
    class="top-tab"
    data-tab="ideas"
    href="#/ideas"
    aria-current={onIdeas ? "page" : undefined}><Lightbulb size={16} aria-hidden="true" /> Ideas</a
  >
  <a class="top-tab" data-tab="artifacts" href="#/artifacts" aria-current={onArtifacts ? "page" : undefined}><Archive size={16} aria-hidden="true" /> Artifacts</a>
</nav>

<style>
  .top-tabs {
    display: flex;
    align-items: center;
    justify-self: start;
    gap: 4px;
    min-width: 0;
    padding: 4px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--foreground) 6%, var(--background));
  }

  .top-tab {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 7px;
    min-width: 0;
    min-height: 34px;
    padding: 0 14px;
    border-radius: var(--pill);
    font-weight: 550;
    color: var(--text-muted);
    text-decoration: none;
  }

  .top-tab:hover {
    background: var(--sunken);
    color: var(--ink);
  }

  .top-tab[aria-current="page"] {
    background: var(--selected);
    box-shadow: var(--lift);
    color: var(--ink);
    font-weight: 650;
  }

  @media (pointer: coarse) {
    .top-tab {
      min-height: 44px;
    }
  }

  @media (max-width: 56.25rem) {
    .top-tabs {
      grid-column: 1 / -1;
      justify-self: stretch;
      margin-block: 6px 8px;
    }

    .top-tab {
      flex: 1;
      padding-inline: 4px;
    }
  }
</style>
