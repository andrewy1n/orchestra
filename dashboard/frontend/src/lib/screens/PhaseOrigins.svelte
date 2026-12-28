<script lang="ts">
  import Lightbulb from "@lucide/svelte/icons/lightbulb";
  import Wrench from "@lucide/svelte/icons/wrench";
  import type { PhaseOrigin } from "../../api-types";

  let { origins = [] }: { origins?: PhaseOrigin[] } = $props();
  const first = $derived(origins[0]);
</script>

{#snippet entry(origin: PhaseOrigin)}
  {#if origin.kind === "repair"}<Wrench size={14} aria-hidden="true" />{:else}<Lightbulb size={14} aria-hidden="true" />{/if}
  {origin.kind === "repair" ? "Fixes" : "From idea"}
  {#if origin.href}<a class="explorer-link" href={origin.href}>{origin.title}</a>{:else}<span>{origin.title}</span>{/if}
{/snippet}

{#if first}
  <div class="origins" data-phase-origins>
    <span>{@render entry(first)}</span>
    {#if origins.length > 1}
      <details>
        <summary>+{origins.length - 1} more</summary>
        <ul>
          {#each origins.slice(1) as origin (origin)}
            <li>{@render entry(origin)}</li>
          {/each}
        </ul>
      </details>
    {/if}
  </div>
{/if}

<style>
  .origins { color: var(--text-muted); font-size: var(--text-sm); overflow-wrap: anywhere; flex-basis: 100%; }
  .origins :global(svg) { display: inline; vertical-align: -2px; margin-inline-end: 4px; }
  details { display: inline; margin-inline-start: 6px; }
  summary { display: inline-block; cursor: pointer; text-decoration: underline dotted; text-underline-offset: 3px; }
  ul { padding-inline-start: 16px; }
  @media (pointer: coarse) { summary { min-height: 44px; align-content: center; } }
</style>
