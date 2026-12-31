<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { DropdownMenu } from "bits-ui";
  import { Button } from "$lib/components/ui/button/index.js";

  let { phase, milestone }: { phase: string; milestone: string } = $props();
  let result = $state<"idle" | "copied" | "refused">("idle");
  let shown = $state("");

  const choices = $derived([
    { id: "phase", label: "One phase", note: "A change that one delivery can finish", prompt: phase },
    { id: "milestone", label: "A milestone", note: "A larger change in several phases", prompt: milestone },
  ]);

  async function copy(prompt: string): Promise<void> {
    shown = prompt;
    try {
      await navigator.clipboard.writeText(prompt);
      result = "copied";
    } catch {
      result = "refused";
    }
  }
</script>

<DropdownMenu.Root>
  <DropdownMenu.Trigger data-promote>
    {#snippet child({ props })}
      <Button {...props} type="button" size="sm" class="pointer-coarse:min-h-11">
        Promote
        <ChevronDown size={14} aria-hidden="true" />
      </Button>
    {/snippet}
  </DropdownMenu.Trigger>
  <DropdownMenu.Portal>
    <DropdownMenu.Content class="menu-panel promote-menu" align="end" sideOffset={6} collisionPadding={12} aria-label="Promote to">
      {#each choices as choice (choice.id)}
        <DropdownMenu.Item class="menu-item" data-promote-choice={choice.id} onSelect={() => copy(choice.prompt)}>
          <span>{choice.label}<small>{choice.note}</small></span>
        </DropdownMenu.Item>
      {/each}
    </DropdownMenu.Content>
  </DropdownMenu.Portal>
</DropdownMenu.Root>
<p class="why" aria-live="polite" data-promote-status>
  {#if result === "copied"}
    The prompt is copied. Paste it into a session.
  {:else if result === "refused"}
    The browser refused the copy. Copy this prompt.
  {/if}
</p>
{#if result === "refused"}<code class="prompt-text" data-prompt-text>{shown}</code>{/if}

<style>
  .why {
    margin: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
    line-height: 1.45;
  }

  .prompt-text {
    font-family: var(--mono);
    font-size: var(--text-xs);
    overflow-wrap: anywhere;
    user-select: all;
  }

  :global(.promote-menu) {
    width: 15rem;
  }
</style>
