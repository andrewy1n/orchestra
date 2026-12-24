<script lang="ts">
  import type { PrBadge } from "../../../phaseChrome";

  let { pr }: { pr: PrBadge } = $props();
</script>

<p class="phase-pr" data-phase-pr data-pr-tone={pr.tone}>
  {#if pr.url}
    <a class="phase-pill" data-tone={pr.tone} href={pr.url} data-phase-pr-badge>{pr.label}</a>
  {:else}
    <span class="phase-pill" data-tone={pr.tone} data-phase-pr-badge>{pr.label}</span>
  {/if}
</p>
