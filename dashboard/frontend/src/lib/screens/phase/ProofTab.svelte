<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import type { PhaseBlueprint, Progress, ProofView } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "./MarkdownBlock.svelte";
  import { NO_CHECKS, NO_PACKET, proofModel } from "./proofModel";

  let {
    blueprint,
    progress,
    proof,
    landed = "",
    linkCtx,
  }: {
    blueprint: PhaseBlueprint;
    progress: Progress | null;
    proof: ProofView | null;
    landed?: string;
    linkCtx: RefContext | null;
  } = $props();

  const model = $derived(proofModel(blueprint, progress, proof));
  const checkTones = {
    ok: "text-[var(--stage-done-text)]",
    failure: "text-[var(--fail)]",
    neutral: "text-muted-foreground",
    warn: "text-[var(--warn)]",
  };
</script>

<div class="phase-sections" data-tab-proof>
  <section>
    <SectionHeading><span data-proof-heading>{model.heading}</span></SectionHeading>
    {#if model.empty}
      <p class="m-0 text-sm text-muted-foreground" data-proof-empty>{NO_CHECKS}</p>
    {:else}
      <div class="surface proof-checks" data-proof-checks>
        {#each model.checks as check (check.name)}
          <span class="proof-check" data-check={check.name}>
            <span class="min-w-0 break-words">{check.name}</span>
            <b class={checkTones[check.tone]}>{check.label}</b>
          </span>
        {/each}
      </div>
    {/if}
  </section>
  <section>
    <SectionHeading title="Pull request" />
    <p class="m-0 text-sm" data-proof-pr>
      {#if model.pr.url}
        <Status tone={model.pr.tone} href={model.pr.url}>{model.pr.label}</Status>
      {:else}
        <span class="text-muted-foreground">{model.pr.label}</span>
      {/if}
    </p>
  </section>
  {#if landed}
    <section data-outcome-landed>
      <SectionHeading title="What landed" />
      <MarkdownBlock body={landed} {linkCtx} />
    </section>
  {/if}
  <section>
    <SectionHeading><span data-packet-heading>{model.packet?.heading ?? "Proof Packet"}</span></SectionHeading>
    {#if model.packet}
      <p class="m-0 text-xs text-muted-foreground" data-packet-meta>{model.packet.meta}</p>
      {#each model.packet.sections as section (section.title)}
        <section class="min-w-0" data-packet-section={section.title}>
          <h4 class="mb-1 text-xs font-semibold text-muted-foreground">{section.title}</h4>
          <div class="min-w-0 max-w-full [&_pre]:max-h-96 [&_pre]:overflow-auto [&_pre]:whitespace-pre [&_pre]:break-normal">
            <MarkdownBlock body={section.body} {linkCtx} />
          </div>
        </section>
      {/each}
    {:else}
      <p class="m-0 text-sm text-muted-foreground" data-packet-empty>{NO_PACKET}</p>
    {/if}
  </section>
</div>
