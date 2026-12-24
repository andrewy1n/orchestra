<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronsUpDown from "@lucide/svelte/icons/chevrons-up-down";
  import { DropdownMenu } from "bits-ui";
  import { onMount } from "svelte";
  import { projectHref, projects } from "$lib/state/projects.svelte";

  const label = $derived(projects.current?.name ?? "Select project");
  const useful = $derived(
    projects.error !== "" ||
      projects.rows.length > 1 ||
      (projects.rows.length === 1 && projects.current === null),
  );

  onMount(() => {
    void projects.load();
  });

  function onOpenChange(open: boolean): void {
    if (open) void projects.load();
  }
</script>

{#if useful}
  <DropdownMenu.Root {onOpenChange}>
    <DropdownMenu.Trigger class="project-trigger" aria-label={`Project: ${label}`}>
      <span>{label}</span>
      <ChevronsUpDown size={14} aria-hidden="true" />
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal>
      <DropdownMenu.Content class="project-menu" align="start" sideOffset={6} aria-label="Projects">
        {#if projects.error}
          <p class="project-item" role="alert">
            <small class="project-error">Cannot list projects: {projects.error}</small>
          </p>
        {/if}
        {#each projects.rows as row (row.id ?? "")}
          <DropdownMenu.Item textValue={row.name} disabled={row.error !== ""}>
            {#snippet child({ props })}
              <a
                {...props}
                class="project-item"
                href={row.error ? undefined : projectHref(row)}
                aria-current={row === projects.current ? "true" : undefined}
              >
                <span>{row.name}</span>
                {#if row === projects.current}<Check size={14} aria-hidden="true" />{/if}
                <small>{row.root}</small>
                {#if row.error}<small class="project-error">{row.error}</small>{/if}
              </a>
            {/snippet}
          </DropdownMenu.Item>
        {/each}
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  </DropdownMenu.Root>
{/if}

<style>
  :global(.project-trigger) {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    min-height: 38px;
    max-width: 14rem;
    padding: 0 9px;
    border: 1px solid var(--line);
    border-radius: var(--corner);
    background: var(--bg);
    font-size: var(--text-sm);
    font-weight: 550;
  }

  :global(.project-trigger:hover) {
    border-color: var(--input);
  }

  :global(.project-trigger) span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  :global(.project-trigger svg) {
    flex-shrink: 0;
  }

  :global(.project-menu) {
    z-index: 50;
    min-width: 16rem;
    max-width: min(26rem, calc(100vw - 24px));
    max-height: min(28rem, 70vh);
    overflow-y: auto;
    padding: 4px;
    border: 1px solid var(--line);
    border-radius: var(--corner);
    background: var(--panel);
  }

  .project-item {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 2px 12px;
    padding: 8px 10px;
    border-radius: var(--corner-small);
    color: var(--ink);
    font-size: var(--text-sm);
    font-weight: 550;
    text-decoration: none;
    overflow-wrap: anywhere;
  }

  .project-item[data-highlighted] {
    background: var(--sunken);
    outline: none;
  }

  .project-item[data-disabled] {
    color: var(--text-muted);
    cursor: not-allowed;
  }

  .project-item small {
    grid-column: 1 / -1;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 400;
  }

  .project-item .project-error {
    color: var(--fail);
  }
</style>
