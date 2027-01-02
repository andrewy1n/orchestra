<script lang="ts">
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import { linkContext, md } from "$lib/state/refs";
  import { getJson } from "../../../api";
  import type { PhaseResponse } from "../../../api-types";
  import { buildPhaseChrome, STAGE_LABELS } from "../../../phaseChrome";

  let { effort, phase }: { effort: string; phase: string } = $props();

  const loading = $derived(
    getJson<PhaseResponse>(`phase?${new URLSearchParams({ effort, phase })}`).then(buildPhaseChrome),
  );
</script>

<div class="peek-body" data-phase-peek={phase}>
  {#await loading}
    <LoadingLines label="phase" />
  {:then chrome}
    {#if chrome.lead}<div class="md">{@html md(chrome.lead, linkContext(effort, phase, null))}</div>{/if}
    <p class="peek-label">
      {#if chrome.done}
        Done
      {:else if chrome.current}
        <strong>{STAGE_LABELS[chrome.current] ?? chrome.current} stage.</strong> {chrome.next}
      {:else}
        {chrome.next}
      {/if}
    </p>
  {:catch error}
    <p class="error-note m-0" role="alert">Could not load the phase. {error instanceof Error ? error.message : error}</p>
  {/await}
</div>
