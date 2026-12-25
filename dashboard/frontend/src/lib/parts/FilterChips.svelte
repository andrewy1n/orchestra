<script lang="ts" generics="T extends string">
  let {
    label,
    options,
    value = $bindable(),
  }: {
    label: string;
    options: readonly { value: T; label: string; count: number }[];
    value: T;
  } = $props();
</script>

<fieldset class="filter-chips" aria-label={label}>
  {#each options as option (option.value)}
    <button type="button" aria-pressed={option.value === value} data-filter={option.value} onclick={() => (value = option.value)}>
      {option.label}{" "}<span>{option.count}</span>
    </button>
  {/each}
</fieldset>

<style>
  .filter-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  button {
    min-height: 28px;
    padding: 0 12px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--ink) 7%, transparent);
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-variant-numeric: tabular-nums;
    font-weight: 600;
  }

  button:hover {
    color: var(--ink);
  }

  button[aria-pressed="true"] {
    background: var(--ink);
    color: var(--bg);
  }

  @media (pointer: coarse) {
    button {
      min-height: 44px;
      padding-inline: 16px;
    }
  }
</style>
