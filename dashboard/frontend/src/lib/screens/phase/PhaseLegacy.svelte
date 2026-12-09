<script lang="ts">
  import { md } from "$lib/state/refs";
  import type { RefContext } from "../../../links";

  let {
    body,
    spec,
    design,
    linkCtx,
  }: { body: string; spec: string; design: string; linkCtx: RefContext | null } = $props();

  const sections = $derived([
    { key: "phase", title: "Phase", text: body, open: true },
    { key: "specification", title: "Specification", text: spec, open: false },
    { key: "design", title: "Design", text: design, open: false },
  ]);
</script>

<div class="flex min-w-0 flex-col gap-3" data-phase-legacy>
  {#each sections as section (section.key)}
    <details class="min-w-0 max-w-[72ch] rounded-[10px] border bg-card p-3.5" open={section.open} data-phase-section={section.key}>
      <summary class="cursor-pointer font-semibold">{section.title}</summary>
      <div class="md mt-2 text-sm">{@html md(section.text || "Nothing recorded.", linkCtx)}</div>
    </details>
  {/each}
</div>
