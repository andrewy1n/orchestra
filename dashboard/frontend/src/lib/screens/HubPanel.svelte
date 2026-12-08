<script lang="ts">
  import type { NeedsYouItem } from "../../api-types";
  import NeedsRows from "./NeedsRows.svelte";

  let { items }: { items: NeedsYouItem[] } = $props();
</script>

<section class="hub-panel work-attention" data-panel="needs-you">
  <h2 class="hub-panel-head">Needs you <span class="hub-count">{items.length}</span></h2>
  <div class="hub-panel-body">
    <NeedsRows {items} showEffort />
  </div>
</section>
