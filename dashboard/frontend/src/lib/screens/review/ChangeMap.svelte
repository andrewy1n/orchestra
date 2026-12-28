<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { ReviewChangeArea } from "../../../api-types";

  let { areas }: { areas: ReviewChangeArea[] } = $props();
</script>

<section class="grid min-w-0 gap-3" data-review-change-map>
  <SectionHeading title="Change map" />
  <ul class="surface surface-list">
    {#each areas as area (area.name)}
      <li class="lrow">
        <div class="text min-w-0 [overflow-wrap:anywhere]">
          <h3 class="m-0 text-sm font-semibold">{area.name}</h3>
          <p class="m-0 text-sm text-muted-foreground">{area.summary}</p>
          {#if area.files?.length}
            <details class="mt-1 text-xs">
              <summary class="cursor-pointer">{area.files.length} {area.files.length === 1 ? "file" : "files"}</summary>
              <ul>
                {#each area.files as file, index (index)}
                  <li><code>{file}</code></li>
                {/each}
              </ul>
            </details>
          {/if}
        </div>
      </li>
    {/each}
  </ul>
</section>
