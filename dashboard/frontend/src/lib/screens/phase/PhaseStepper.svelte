<script lang="ts">
  import StageDots from "$lib/parts/StageDots.svelte";
  import type { PhaseChromeModel } from "../../../phaseChrome";

  let { chrome, running = false }: { chrome: PhaseChromeModel; running?: boolean } = $props();

  const next = $derived(chrome.done || running ? "" : chrome.next);
</script>

<div class="surface phase-progress" data-phase-chrome>
  {#if chrome.steps.length}
    <div data-phase-stepper>
      <StageDots stages={chrome.steps} current={chrome.current} note={next} />
    </div>
  {:else}
    <p class="empty-note" data-progress-unavailable>Phase progress is unavailable.</p>
  {/if}
  {#if next}
    <p class="phase-next" data-phase-next><b>Next</b> {next}</p>
  {/if}
</div>
