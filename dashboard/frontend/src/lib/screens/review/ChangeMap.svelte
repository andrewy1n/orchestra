<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { ReviewChangeArea } from "../../../api-types";

  let { areas }: { areas: ReviewChangeArea[] } = $props();
</script>

<section class="map" data-review-change-map>
  <SectionHeading title="Change map" />
  <ul class="surface list">
    {#each areas as area (area.name)}
      <li class="area" data-change-area={area.name}>
        <h3>{area.name}</h3>
        <p>{area.summary}</p>
        {#if area.files?.length}
          <details class="files">
            <summary>
              <ChevronRight size={14} aria-hidden="true" />
              <span>{area.files.length} {area.files.length === 1 ? "file" : "files"}</span>
            </summary>
            <ul>
              {#each area.files as file, index (index)}
                <li><code>{file}</code></li>
              {/each}
            </ul>
          </details>
        {/if}
      </li>
    {/each}
  </ul>
</section>

<style>
  .map {
    display: grid;
    gap: 12px;
    min-width: 0;
  }

  .list {
    margin: 0;
    padding: 0;
    list-style: none;
    overflow: hidden;
  }

  .area {
    display: grid;
    gap: 6px;
    padding: 14px 18px;
    min-width: 0;
  }

  .area + .area {
    border-top: 1px solid var(--border);
  }

  h3 {
    margin: 0;
    font-size: var(--text-sm);
    font-weight: 650;
  }

  p {
    margin: 0;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  .files {
    margin-top: 2px;
  }

  .files summary {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    cursor: pointer;
    list-style: none;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .files summary::-webkit-details-marker {
    display: none;
  }

  .files summary:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
    border-radius: var(--corner-small);
  }

  .files summary :global(svg) {
    color: var(--text-muted);
    transition: transform 0.15s;
  }

  .files[open] summary :global(svg) {
    transform: rotate(90deg);
  }

  .files ul {
    display: grid;
    gap: 4px;
    margin: 8px 0 0;
    padding: 0;
    list-style: none;
  }

  .files code {
    font-family: var(--mono);
    font-size: var(--text-xs);
    color: var(--ink);
    overflow-wrap: anywhere;
  }

  @media (prefers-reduced-motion: reduce) {
    .files summary :global(svg) {
      transition: none;
    }
  }
</style>
