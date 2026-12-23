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
