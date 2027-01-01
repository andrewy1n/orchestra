<script lang="ts">
  let { additions, deletions }: { additions: number; deletions: number } = $props();
</script>

<span class="size" data-pr-size>
  <i class="add">+{additions}</i><i class="del">{"\u2212"}{deletions}</i>
</span>

<style>
  .size {
    display: inline-flex;
    gap: 6px;
    white-space: nowrap;
  }

  i {
    font-style: normal;
    font-variant-numeric: tabular-nums;
  }

  .add {
    color: var(--stage-done-text);
  }

  .del {
    color: var(--diff-del);
  }
</style>
