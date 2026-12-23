<script lang="ts">
  import { artifactLibrary } from "$lib/state/artifacts.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { artifactHref, artifactRoute } from "../../../router";

  let { onNavigate }: { onNavigate: () => void } = $props();

  const library = artifactLibrary();
  let query = $state("");
  const route = $derived(artifactRoute(navigation.route));
  const current = $derived("subject" in route ? route.subject : "");
  const shown = $derived((library.data ?? []).filter((entry) =>
    `${entry.latest.title} ${entry.subject}`.toLowerCase().includes(query.trim().toLowerCase()),
  ));
</script>

<nav class="rail" id="context-navigation" aria-label="Artifact list">
  <input class="mb-2 w-full rounded-md border border-border bg-card px-3 py-1.5 text-sm"
    type="search" aria-label="Filter artifact list" placeholder="Search" bind:value={query} />
  {#if library.error}
    <p class="error-note text-sm" role="alert">Could not load artifacts. {library.error}</p>
  {:else}
    <ul class="m-0 flex list-none flex-col gap-0.5 p-0">
      {#each shown as entry (entry.subject)}
        <li>
          <a class={["block rounded-md px-3 py-1.5 text-sm hover:bg-muted pointer-coarse:min-h-11", entry.subject === current && "bg-accent font-semibold"]}
            href={artifactHref(entry.subject)} aria-current={entry.subject === current ? "page" : undefined} onclick={onNavigate}>
            {entry.latest.title}
            <span class="block text-xs font-normal uppercase text-muted-foreground">{entry.latest.format}</span>
          </a>
        </li>
      {/each}
    </ul>
  {/if}
</nav>
