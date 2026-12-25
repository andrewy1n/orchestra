<script lang="ts">
  import { type ChangeView, MINUS } from "./reviewModel";

  let { view }: { view: ChangeView } = $props();
</script>

<div class="change" data-review-change>
  <div class="head">
    <b>Change</b>
    <span class="files" data-change-files>{view.files}</span>
  </div>
  <div class="kv">
    {#each view.rows as row (row.label)}
      <div class="row" data-change-row={row.label}>
        <span>{row.label}</span>
        <span class="stack" aria-hidden="true">
          <i class="add" style:width="{row.addShare}%"></i>
          <i class="del" style:width="{row.delShare}%"></i>
        </span>
        <span class="n">+{row.additions} {MINUS}{row.deletions}</span>
      </div>
    {/each}
  </div>
  {#if view.note}<p class="note" data-change-note>{view.note}</p>{/if}
</div>

<style>
  .change {
    display: grid;
    gap: 14px;
    align-content: space-between;
    min-width: 0;
  }

  .head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
  }

  .head b {
    font-size: var(--text-sm);
    font-weight: 650;
  }

  .files,
  .note {
    margin: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .kv {
    display: grid;
    gap: 7px;
  }

  .row {
    display: grid;
    grid-template-columns: 80px minmax(0, 1fr) 66px;
    gap: 10px;
    align-items: center;
    font-size: var(--text-xs);
  }

  .stack {
    display: flex;
    gap: 3px;
    height: 12px;
  }

  .stack i {
    min-width: 4px;
    border-radius: var(--corner-small);
  }

  .stack i.add {
    background: var(--stage-done);
  }

  .stack i.del {
    background: var(--fail);
  }

  .n {
    color: var(--text-muted);
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
</style>
