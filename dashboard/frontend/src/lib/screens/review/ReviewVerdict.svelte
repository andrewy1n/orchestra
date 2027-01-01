<script lang="ts">
  import type { VerdictView } from "./reviewModel";

  let { view }: { view: VerdictView } = $props();
</script>

<h2 class="verdict-head">
  <span class="verdict-line">
    <span class="verdict-label">Review</span>
    <span class="verdict-result" data-tone={view.tone} data-review-verdict>{view.label}</span>
  </span>
  {#if view.why}<span class="verdict-why">{view.why}</span>{/if}
</h2>
