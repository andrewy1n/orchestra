<script lang="ts">
  import ArrowRight from "@lucide/svelte/icons/arrow-right";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import Peek from "$lib/parts/Peek.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { environments } from "$lib/state/environments.svelte";
  import type { HubItem } from "../../../api-types";
  import EnvFacts, { type EnvFact } from "./EnvFacts.svelte";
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
  const facts = $derived.by((): EnvFact[] => {
    if (!row || !branch) return [];
    const items: EnvFact[] = [{ label: "Branch", value: branch, copy: true }];
    if (row.worktree) items.push({ label: "Worktree", value: row.worktree, copy: true });
    return items;
  });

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
        <span>{short}</span>
      </button>
    {/snippet}
    <div class="env-peek">
      <strong>Phase environment</strong>
      <EnvFacts {facts} />
      {#if sandbox}<span class="env-peek-note">{sandbox}</span>{/if}
      <Status tone={row.state === "healthy" ? "ok" : row.state === "failed" ? "bad" : "dim"}>{health}</Status>
      <a
        class="env-view"
        data-view-environment
        href={environments.environmentHref(item.effort, item.subject)}
        onclick={viewEnvironment}
      >
        View environment
        <ArrowRight size={13} aria-hidden="true" />
      </a>
    </div>
  </Peek>
{/if}
