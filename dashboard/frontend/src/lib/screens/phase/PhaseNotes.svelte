<script lang="ts">
  import Peek from "$lib/parts/Peek.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { md } from "$lib/state/refs";
  import type { RefContext } from "../../../links";
  import type { OutcomeView } from "../../../phaseChrome";

  let { outcome, linkCtx }: { outcome: OutcomeView | null; linkCtx: RefContext | null } = $props();

  const groups = $derived(
    outcome
      ? [
          { key: "deviations", title: "Worth knowing", notes: outcome.deviations },
          { key: "deferred", title: "Left for later", notes: outcome.deferred },
        ].filter((group) => group.notes.length)
      : [],
  );
</script>

<div class="phase-notes" data-phase-outcome>
  {#if !outcome}
    <p class="m-0 text-sm text-muted-foreground" data-outcome-empty>No Outcome recorded for this phase.</p>
  {/if}
  {#each groups as group (group.key)}
    <section data-outcome-list={group.key}>
      <SectionHeading title={group.title} />
      <ul>
        {#each group.notes as note, index (index)}
          <li>
            <div class="md">{@html md(note.head, linkCtx)}</div>
            {#if note.rest}
              <Peek>
                {#snippet trigger(props)}
                  <button {...props} type="button" class="peek-hint">More<span class="sr-only"> about: {note.head}</span></button>
                {/snippet}
                <div class="md text-sm">{@html md(note.rest, linkCtx)}</div>
              </Peek>
            {/if}
          </li>
        {/each}
      </ul>
    </section>
  {/each}
</div>
