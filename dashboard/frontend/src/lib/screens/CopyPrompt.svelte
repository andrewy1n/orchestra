<script lang="ts">
  import { Button, type ButtonSize, type ButtonVariant } from "$lib/components/ui/button/index.js";

  let {
    prompt,
    class: className = "",
    variant = "outline",
    size = "xs",
  }: {
    prompt: string;
    class?: string;
    variant?: ButtonVariant;
    size?: ButtonSize;
  } = $props();
  let result = $state<"Copied" | "Copy failed" | null>(null);

  async function copyPrompt(): Promise<void> {
    try {
      await navigator.clipboard.writeText(prompt);
      result = "Copied";
    } catch {
      result = "Copy failed";
    }
  }
</script>

<Button
  type="button"
  {variant}
  {size}
  class={`pointer-coarse:min-h-11 ${className}`}
  title={prompt}
  data-copy-prompt
  onclick={copyPrompt}
>
  <span aria-live="polite">{result ?? "Copy prompt"}</span>
</Button>
{#if result === "Copy failed"}
  <code class="needs-prompt">{prompt}</code>
{/if}

<style>
  .needs-prompt {
    grid-column: 1 / -1;
    user-select: all;
    overflow-wrap: anywhere;
    font-size: var(--text-xs);
  }
</style>
