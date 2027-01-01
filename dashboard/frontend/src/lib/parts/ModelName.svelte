<script lang="ts">
  import { formatModelName, modelProvider } from "$lib/screens/phase/nodeLabels";

  let { model }: { model: string } = $props();

  const icons = import.meta.glob<string>("./providers/*.svg", { query: "?raw", import: "default", eager: true });
  const icon = $derived(icons[`./providers/${modelProvider(model)}.svg`] ?? "");
</script>

{#if model}
  <span class="model-name" data-model={model}>{#if icon}<span class="icon" aria-hidden="true">{@html icon}</span>{/if}{formatModelName(model)}</span>
{/if}

<style>
  .model-name { display: inline-flex; align-items: center; gap: 6px; color: var(--ink); font-size: var(--text-xs); font-weight: 500; white-space: nowrap; }
  .icon { display: inline-flex; font-size: var(--text-sm); }
</style>
