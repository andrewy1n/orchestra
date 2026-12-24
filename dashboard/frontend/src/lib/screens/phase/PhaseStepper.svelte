<script lang="ts">
  import type { PhaseChromeModel } from "../../../phaseChrome";
  import StageDots from "../work/StageDots.svelte";

  let { chrome }: { chrome: PhaseChromeModel } = $props();
</script>

<div class="surface phase-progress" data-phase-chrome>
  {#if chrome.steps.length}
    <div data-phase-stepper>
      <StageDots stages={chrome.steps} current={chrome.current} note={chrome.done ? "" : chrome.next} />
    </div>
  {:else}
    <p class="empty-note" data-progress-unavailable>Phase progress is unavailable.</p>
  {/if}
  {#if !chrome.done}
    <p class="phase-next" data-phase-next><b>Next</b> {chrome.next}</p>
  {/if}
</div>
