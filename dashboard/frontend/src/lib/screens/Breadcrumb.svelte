<script lang="ts">
  import { breadcrumbParts } from "$lib/state/areas";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { navigation } from "$lib/state/route.svelte";

  const parts = $derived(
    breadcrumbParts(
      navigation.route,
      polling.snapshot,
      areas.items,
      polling.selectedEffort,
    ),
  );
</script>

{#if parts.length > 0}
<nav class="breadcrumb" data-breadcrumb aria-label="Breadcrumb">
  {#each parts as part, index (index)}
    {#if index > 0}<span class="crumb-sep" aria-hidden="true">{" › "}</span>{/if}
    {#if part.href}
      <a href={part.href}>{part.label}</a>
    {:else}
      <span aria-current="page">{part.label}</span>
    {/if}
  {/each}
</nav>
{/if}

<style>
  .breadcrumb {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 2px 7px;
    min-width: 0;
    padding: 9px 0 11px;
  }

  .breadcrumb a {
    max-width: min(14rem, 100%);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    text-decoration: none;
  }

  .breadcrumb a:hover {
    color: var(--brand);
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }

  .breadcrumb [aria-current="page"] {
    min-width: 0;
    color: var(--ink);
    font-weight: 550;
    overflow-wrap: anywhere;
  }
</style>
