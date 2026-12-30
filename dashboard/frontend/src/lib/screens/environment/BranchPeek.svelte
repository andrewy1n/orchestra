<script lang="ts">
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import Peek from "$lib/parts/Peek.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { environments } from "$lib/state/environments.svelte";
  import type { HubItem } from "../../../api-types";
  import CopyValue from "./CopyValue.svelte";
  import {
    healthSummary,
    sandboxLabel,
    shortenBranch,
  } from "./environmentModel";

  let { item }: { item: HubItem } = $props();

  const row = $derived(environments.phaseRow(item.effort, item.subject));
  const branch = $derived(row?.branch ?? "");
  const short = $derived(shortenBranch(branch));
  const sandbox = $derived(sandboxLabel(row));
  const health = $derived(healthSummary(row));

  function viewEnvironment(event: MouseEvent) {
    event.preventDefault();
    environments.requestFocus(item.effort, item.subject);
    location.hash = environments.environmentHref(item.effort, item.subject);
  }
</script>

{#if row && branch}
  <Peek>
    {#snippet trigger(props)}
      <button
        {...props}
        type="button"
        class="peek-hint branch"
        data-phase-branch={branch}
        aria-label={`Phase branch ${branch}`}
      >
        <GitBranch size={13} aria-hidden="true" />
        {short}
      </button>
    {/snippet}
    <strong>Phase environment</strong>
    <CopyValue label="Branch" value={branch} />
    {#if row.worktree}
      <CopyValue label="Worktree" value={row.worktree} />
    {/if}
    {#if sandbox}<span>{sandbox}</span>{/if}
    <Status tone={row.state === "healthy" ? "ok" : row.state === "failed" ? "bad" : "dim"}>{health}</Status>
    <a
      class="env-view"
      data-view-environment
      href={environments.environmentHref(item.effort, item.subject)}
      onclick={viewEnvironment}
    >View environment</a>
  </Peek>
{/if}
