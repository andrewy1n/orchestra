<script lang="ts">
  import type { NeedsYouItem } from "../../../api-types";
  import { NEED_KIND_LABELS, needTitle } from "../../../needKinds";

  let { items }: { items: NeedsYouItem[] } = $props();
</script>

<div class="peek-body" data-needs-peek>
  <strong>Needs you</strong>
  <ul class="peek-needs">
    {#each items as item (item.id)}
      <li><span class="peek-label">{NEED_KIND_LABELS[item.kind]}</span> {needTitle(item.title)}</li>
    {/each}
  </ul>
</div>
