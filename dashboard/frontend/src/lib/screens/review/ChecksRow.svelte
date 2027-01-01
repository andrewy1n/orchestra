<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleDashed from "@lucide/svelte/icons/circle-dashed";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import type { ChecksDetail } from "./reviewModel";

  let { detail }: { detail: ChecksDetail } = $props();
</script>

<details class="ledger-row" data-tone={detail.tone} data-review-ci>
  <summary class="ledger-head">
    <span class="state">
      {#if detail.tone === "ok"}
        <Check size={20} aria-hidden="true" />
      {:else if detail.tone === "bad"}
        <X size={20} aria-hidden="true" />
      {:else if detail.tone === "run"}
        <LoaderCircle size={20} aria-hidden="true" />
      {:else}
        <CircleDashed size={20} aria-hidden="true" />
      {/if}
    </span>
    <span class="name">Checks</span>
    <span class="outcome">
      <b>{detail.summary}</b>
      {#if detail.meta}<span>{detail.meta}</span>{/if}
    </span>
    <ChevronRight class="chev" size={16} aria-hidden="true" />
  </summary>
  <div class="ledger-evidence">
    {#if detail.strip.length}
      <div class="check-strip" role="img" aria-label={detail.summary}>
        {#each detail.strip as state, index (index)}
          <i data-bar-state={state}></i>
        {/each}
      </div>
    {/if}
    {#each detail.groups as group (group.state)}
      <section class="check-group" data-check-group={group.state}>
        <div class="group-head">
          {#if group.state === "ok"}
            <Check size={14} aria-hidden="true" />
          {:else if group.state === "fail"}
            <X size={14} aria-hidden="true" />
          {:else if group.state === "run"}
            <LoaderCircle size={14} aria-hidden="true" />
          {:else}
            <CircleDashed size={14} aria-hidden="true" />
          {/if}
          <span>{group.label}</span>
          <span class="count">{group.items.length}</span>
        </div>
        <ul class="check-grid">
          {#each group.items as line (`${line.name}:${line.source}`)}
            <li data-check-line={line.name}>
              <span>
                {#if line.url}
                  <a href={line.url} target="_blank" rel="noreferrer">{line.name}</a>
                {:else}
                  {line.name}
                {/if}
              </span>
              {#if line.duration}<span class="time">{line.duration}</span>{/if}
            </li>
          {/each}
        </ul>
      </section>
    {/each}
  </div>
</details>
