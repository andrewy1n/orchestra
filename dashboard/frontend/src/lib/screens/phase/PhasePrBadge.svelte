<script lang="ts">
  import Status from "$lib/parts/Status.svelte";
  import type { PrBadge } from "../../../phaseChrome";

  let { pr }: { pr: PrBadge } = $props();
</script>

<p class="phase-pr" data-phase-pr data-pr-tone={pr.tone}>
  <Status tone={pr.tone} href={pr.url || undefined} data-phase-pr-badge>{pr.label}</Status>
</p>
