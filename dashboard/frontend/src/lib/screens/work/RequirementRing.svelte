<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Peek from "$lib/parts/Peek.svelte";
  import type { PreviewRequirement, RequirementProgress } from "../../../api-types";
  import { firstSentence } from "../../../hubText";

  let { progress, rows }: { progress: RequirementProgress; rows: PreviewRequirement[] } = $props();

  const share = $derived(progress.total ? (100 * progress.proven) / progress.total : 0);
  const summary = $derived(`${progress.proven} of ${progress.total} requirements met`);
</script>

<div class="pc-requirements" data-requirements>
  {#if progress.total > 0}
    <Peek>
      {#snippet trigger(props)}
        <button {...props} type="button" class="pc-ring" style:--share={share} aria-label={summary}>
          <b>{progress.proven}/{progress.total}</b>
        </button>
      {/snippet}
      <strong>{summary}</strong>
      <ul class="peek-requirements">
        {#each rows as row (row.id)}
          <li class:met={row.met}>
            <span class="peek-tick" aria-hidden="true">
              {#if row.met}<Check size={10} strokeWidth={4} />{/if}
            </span>
            <span>
              {firstSentence(row.text.replaceAll("`", ""), 90) || row.id}
              <span class="sr-only">{row.met ? "met" : "not met"}</span>
            </span>
          </li>
        {/each}
      </ul>
    </Peek>
  {:else}
    <span class="pc-ring" data-empty aria-hidden="true"><b>–</b></span>
    <span class="sr-only">No requirements yet</span>
  {/if}
</div>
