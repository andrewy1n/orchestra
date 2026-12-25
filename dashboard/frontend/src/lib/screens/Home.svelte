<script lang="ts">
  import LinkPeek from "$lib/parts/LinkPeek.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { backlogHref, openHash } from "../../detail";
  import { ideaTitle } from "../../ideas";
  import type { EffortView } from "../../types";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import EffortPhases from "./EffortPhases.svelte";
  import IdeaMeta from "./IdeaMeta.svelte";
  import NeedsGrid from "./NeedsGrid.svelte";
  import IdeaPeek from "./peeks/IdeaPeek.svelte";
  import SiblingMenu from "./SiblingMenu.svelte";

  let { effort }: { effort: EffortView } = $props();
</script>

<div class="page effort-page">
  <SiblingMenu />
  <header class="effort-head">
    <h1 class="effort-title" data-effort-title>{effort.effort}</h1>
    <p class="goal" data-goal>{effort.goal}</p>
  </header>

  {#if polling.showNeedsInMain}
    <NeedsGrid efforts={[effort]} />
  {/if}

  {#key effort.effort}<EffortPhases {effort} />{/key}

  <LinkedArtifacts kind="effort" name={effort.effort} />

  {#if polling.backlogItems.length > 0}
    <section class="grid gap-3" data-side-backlog>
      <SectionHeading title="Backlog" count={polling.backlogItems.length} />
      <div class="surface surface-list">
      {#each polling.backlogItems as item (item.id)}
        <LinkPeek>
          {#snippet trigger(props)}
            <button
              {...props}
              type="button"
              class="lrow clickable"
              data-backlog={item.id}
              onclick={() => openHash(backlogHref(effort.effort, item.id))}
            >
              <span class="text">{ideaTitle(item.text || item.subject)}</span>
              {#if item.subject && item.subject !== item.text}
                <span class="truncate text-xs text-muted-foreground" data-record-id>
                  {item.subject}
                </span>
              {/if}
              <IdeaMeta kind={item.kind} labels={item.labels} area={item.area} />
            </button>
          {/snippet}
          <IdeaPeek effort={effort.effort} id={item.id} />
        </LinkPeek>
      {/each}
      </div>
    </section>
  {/if}
</div>

<style>
  .effort-page {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
  }

  .effort-head {
    display: grid;
    gap: 8px;
  }

  .goal {
    max-width: 80ch;
    color: var(--text-muted);
  }
</style>
