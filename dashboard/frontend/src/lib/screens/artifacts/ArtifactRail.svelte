<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import PanelLeft from "@lucide/svelte/icons/panel-left";
  import { artifactLibrary } from "$lib/state/artifacts.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { artifactHref, artifactRoute } from "../../../router";
  import { sharedTitleContext } from "./libraryModel";

  let { onOpen }: { onOpen: () => void } = $props();

  const library = artifactLibrary();
  let query = $state("");
  let open = $state(false);
  const route = $derived(artifactRoute(navigation.route));
  const current = $derived("subject" in route ? route.subject : "");
  const contexts = $derived(sharedTitleContext(library.data ?? []));
  const shown = $derived((library.data ?? []).filter((entry) =>
    `${entry.latest.title} ${entry.subject}`.toLowerCase().includes(query.trim().toLowerCase()),
  ));

  function onNavigate(): void {
    if (open) onOpen();
    open = false;
  }
</script>

<div class="artifact-rail">
  <button class="rail-disclosure" type="button" aria-controls="artifact-list" aria-expanded={open} onclick={() => (open = !open)}>
    <PanelLeft size={16} aria-hidden="true" />
    <span>Artifacts</span>
    <ChevronDown size={16} aria-hidden="true" />
  </button>
  <nav class="rail" class:open id="artifact-list" aria-label="Artifact list">
    <input class="control mb-2 w-full"
      type="search" aria-label="Filter artifact list" placeholder="Search" bind:value={query} />
    {#if library.error}
      <p class="error-note text-sm" role="alert">Could not load artifacts. {library.error}</p>
    {:else}
      <ul class="m-0 flex list-none flex-col gap-0.5 p-0">
        {#each shown as entry (entry.subject)}
          <li>
            <a class={["block rounded-lg px-3 py-1.5 text-sm hover:bg-muted pointer-coarse:min-h-11", entry.subject === current && "bg-accent font-semibold"]}
              href={artifactHref(entry.subject)} aria-current={entry.subject === current ? "page" : undefined} onclick={onNavigate}>
              {entry.latest.title}
              <span class="block text-xs font-normal text-muted-foreground">
                {#if contexts.get(entry.subject)}{contexts.get(entry.subject)}{:else}<span class="uppercase">{entry.latest.format}</span>{/if}
              </span>
            </a>
          </li>
        {/each}
      </ul>
    {/if}
  </nav>
</div>

<style>
  .artifact-rail {
    min-height: 0;
    overflow-y: auto;
  }

  .rail {
    padding: 16px 12px;
    overflow-wrap: anywhere;
  }

  .rail-disclosure {
    display: none;
  }

  @media (max-width: 56.25rem) {
    .artifact-rail {
      overflow: visible;
    }

    .rail {
      display: none;
      border-bottom: 1px solid var(--line);
      padding: 10px 12px;
    }

    .rail.open {
      display: block;
    }

    .rail-disclosure {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      align-items: center;
      gap: 9px;
      width: 100%;
      min-height: 44px;
      padding: 8px 16px;
      border-block: 1px solid var(--line);
      background: var(--sidebar);
      color: var(--text-muted);
      font-weight: 600;
    }

    .rail-disclosure:hover,
    .rail-disclosure[aria-expanded="true"] {
      color: var(--brand);
    }

    .rail-disclosure[aria-expanded="true"] :global(svg:last-child) {
      rotate: 180deg;
    }

    .rail-disclosure:focus-visible {
      outline-offset: -3px;
    }
  }
</style>
