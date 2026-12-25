<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { DropdownMenu } from "bits-ui";
  import { areas } from "$lib/state/areas.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import { routeSiblings } from "$lib/state/siblings";

  const menu = $derived(
    routeSiblings(
      navigation.route,
      polling.snapshot?.efforts ?? [],
      areas.items,
      polling.selectedEffort || polling.effort?.effort,
    ),
  );
  const label = $derived(menu?.label);
</script>

{#snippet link(href: string, label: string, current: boolean)}
  <DropdownMenu.Item textValue={label}>
    {#snippet child({ props })}
      <a {...props} class="sibling" {href} aria-current={current ? "page" : undefined}>{label}</a>
    {/snippet}
  </DropdownMenu.Item>
{/snippet}

{#if menu}
  <div class="sibling-menu">
    <DropdownMenu.Root>
      <DropdownMenu.Trigger class="sibling-trigger" data-siblings>
        <span class="sibling-label">{label}</span>
        <span class="sibling-position">{menu.position}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content class="sibling-panel" align="start" sideOffset={8} collisionPadding={12} aria-label={label}>
          {#each menu.groups as group (group.title)}
            <DropdownMenu.Group data-sibling-group={group.title}>
              <DropdownMenu.GroupHeading class="sibling-heading">{group.title}</DropdownMenu.GroupHeading>
              {#each group.items as item (item.key)}
                {@render link(item.href, item.label, item.current)}
              {/each}
            </DropdownMenu.Group>
          {/each}
          {#if menu.parent}
            <div class="sibling-parent">{@render link(menu.parent.href, menu.parent.label, false)}</div>
          {/if}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  </div>
{/if}

<style>
  .sibling-menu {
    min-width: 0;
    margin-bottom: -10px;
  }

  :global(.sibling-trigger) {
    display: inline-flex;
    align-items: center;
    gap: 10px;
    max-width: 100%;
    min-height: 36px;
    padding: 6px 14px;
    border-radius: var(--pill);
    background: var(--card);
    box-shadow: var(--lift);
    font-size: var(--text-sm);
    font-weight: 600;
    cursor: pointer;
  }

  :global(.sibling-trigger:is(:hover, [data-state="open"])) {
    background: color-mix(in oklab, var(--foreground) 8%, var(--card));
  }

  :global(.sibling-trigger:focus-visible) {
    outline: 2px solid var(--ring);
    outline-offset: 2px;
  }

  :global(.sibling-trigger svg) {
    flex: none;
    color: var(--text-muted);
  }

  .sibling-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .sibling-position {
    flex: none;
    color: var(--text-muted);
    font-weight: 500;
  }

  :global(.sibling-panel) {
    z-index: 50;
    width: min(24rem, calc(100vw - 24px));
    max-height: min(32rem, var(--bits-floating-available-height));
    overflow-y: auto;
    padding: 4px 8px 10px;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--foreground) 8%, var(--card));
    box-shadow: var(--lift-panel);
  }

  :global(.sibling-heading) {
    padding: 12px 10px 4px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .sibling {
    display: flex;
    align-items: center;
    min-height: 34px;
    padding: 6px 10px;
    border-radius: var(--corner);
    color: var(--ink);
    font-size: var(--text-sm);
    font-weight: 500;
    line-height: 1.4;
    text-decoration: none;
    overflow-wrap: anywhere;
  }

  .sibling[data-highlighted] {
    background: color-mix(in oklab, var(--foreground) 10%, transparent);
    outline: none;
  }

  .sibling[aria-current="page"] {
    background: color-mix(in oklab, var(--foreground) 14%, transparent);
    font-weight: 650;
  }

  .sibling-parent {
    margin-top: 10px;
  }

  .sibling-parent .sibling {
    color: var(--text-muted);
  }

  @media (pointer: coarse) {
    :global(.sibling-trigger),
    .sibling {
      min-height: 44px;
    }
  }
</style>
