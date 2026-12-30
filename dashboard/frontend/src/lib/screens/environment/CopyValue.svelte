<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Copy from "@lucide/svelte/icons/copy";

  let {
    label,
    value,
    labelled = false,
  }: { label: string; value: string; labelled?: boolean } = $props();

  let copied = $state(false);
  let fallback = $state("");
  let codeEl: HTMLElement | undefined = $state();
  const parts = $derived(value.split("/"));

  async function copy() {
    fallback = "";
    try {
      await navigator.clipboard.writeText(value);
      copied = true;
      setTimeout(() => {
        copied = false;
      }, 1400);
    } catch {
      copied = false;
      if (codeEl) {
        const range = document.createRange();
        range.selectNodeContents(codeEl);
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
      }
      fallback = "Text selected. Use your device’s copy command.";
    }
  }
</script>

<div class="env-copy" class:labelled>
  {#if labelled}
    <span class="peek-label">{label}</span>
  {/if}
  <code bind:this={codeEl}
    >{#each parts as part, index (index)}{part}{#if index < parts.length - 1}/<wbr />{/if}{/each}</code
  >
  <button type="button" class="env-copy-btn" aria-label={`Copy ${label}`} onclick={() => void copy()}>
    {#if copied}
      <Check size={14} aria-hidden="true" />
    {:else}
      <Copy size={14} aria-hidden="true" />
    {/if}
  </button>
  {#if fallback}
    <span class="env-copy-fallback" role="status">{fallback}</span>
  {/if}
</div>
