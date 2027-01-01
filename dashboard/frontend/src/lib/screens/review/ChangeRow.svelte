<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import FileText from "@lucide/svelte/icons/file-text";
  import DiffSize from "$lib/parts/DiffSize.svelte";
  import type { ChangeView } from "./reviewModel";

  let {
    view,
    additions,
    deletions,
  }: { view: ChangeView; additions: number; deletions: number } = $props();
</script>

<details class="ledger-row" data-tone="ok" data-review-change>
  <summary class="ledger-head">
    <span class="state"><FileText size={20} aria-hidden="true" /></span>
    <span class="name">Change</span>
    <span class="outcome">
      <b data-change-files>{view.files}</b>
      <DiffSize {additions} {deletions} />
    </span>
    <ChevronRight class="chev" size={16} aria-hidden="true" />
  </summary>
  <div class="change-rows">
    {#each view.rows as row (row.label)}
      <div class="chg" data-change-row={row.label}>
        <span>{row.label}</span>
        <span class="stack" aria-hidden="true">
          <i class="add" style:width="{row.addShare}%"></i>
          <i class="del" style:width="{row.delShare}%"></i>
        </span>
        <span class="n">+{row.additions} {"\u2212"}{row.deletions}</span>
      </div>
    {/each}
  </div>
</details>
