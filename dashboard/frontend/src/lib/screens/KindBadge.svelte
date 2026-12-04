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
