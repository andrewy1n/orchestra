<script lang="ts">
  import FlaskConical from "@lucide/svelte/icons/flask-conical";
  import Package from "@lucide/svelte/icons/package";
  import Wrench from "@lucide/svelte/icons/wrench";

  let { kind }: { kind: string } = $props();
  const kinds = {
    deliver: { label: "Deliver", icon: Package },
    evaluate: { label: "Evaluate", icon: FlaskConical },
    repair: { label: "Repair", icon: Wrench },
  };
  const known = $derived(
    kind === "deliver" || kind === "evaluate" || kind === "repair" ? kinds[kind] : null,
  );
</script>

<span class="kind-badge" data-kind={kind}>
  {#if known}
    <known.icon size={13} aria-hidden="true" />{known.label}
  {:else}
    {kind}
  {/if}
</span>

<style>
  .kind-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    width: max-content;
    font-size: var(--text-xs);
    color: var(--text-muted);
  }

  :global(.section-heading) .kind-badge {
    gap: 7px;
    color: inherit;
    font-size: inherit;
    font-weight: inherit;
  }
</style>
