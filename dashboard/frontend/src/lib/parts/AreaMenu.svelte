<script lang="ts" module>
  export interface AreaOption {
    value: string;
    label: string;
  }
</script>

<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { DropdownMenu } from "bits-ui";

  let {
    value = $bindable(),
    options,
    label = "Area",
    tone = "muted",
  }: { value: string; options: AreaOption[]; label?: string; tone?: "muted" | "plain" } = $props();

  const current = $derived(options.find((option) => option.value === value)?.label ?? value);
</script>

<DropdownMenu.Root>
  <DropdownMenu.Trigger class="area-menu-trigger" data-tone={tone} aria-label={`${label}: ${current}`} data-area-menu>
    {current}
    <ChevronDown size={13} aria-hidden="true" />
  </DropdownMenu.Trigger>
  <DropdownMenu.Portal>
    <DropdownMenu.Content class="menu-panel" align="end" sideOffset={6} collisionPadding={12} aria-label={label}>
      <DropdownMenu.RadioGroup bind:value>
        {#each options as option (option.value)}
          <DropdownMenu.RadioItem class="menu-item" value={option.value}>
            {#snippet children({ checked })}
              <span>{option.label}</span>
              <Check size={14} aria-hidden="true" class={checked ? "" : "invisible"} />
            {/snippet}
          </DropdownMenu.RadioItem>
        {/each}
      </DropdownMenu.RadioGroup>
    </DropdownMenu.Content>
  </DropdownMenu.Portal>
</DropdownMenu.Root>

<style>
  :global(.area-menu-trigger) {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    min-height: 32px;
    color: var(--text-muted);
    font-size: var(--text-sm);
    white-space: nowrap;
  }

  :global(.area-menu-trigger[data-tone="plain"]) {
    color: var(--ink);
    font-weight: 500;
    text-decoration: underline;
    text-decoration-color: var(--text-muted);
    text-underline-offset: 4px;
  }

  :global(.area-menu-trigger:hover),
  :global(.area-menu-trigger[aria-expanded="true"]) {
    color: var(--ink);
  }

  @media (pointer: coarse) {
    :global(.area-menu-trigger) {
      min-height: 44px;
    }
  }
</style>
