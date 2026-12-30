<script lang="ts">
  import CopyValue from "./CopyValue.svelte";

  export type EnvFact = {
    label: string;
    value: string;
    copy?: boolean;
    cleanup?: boolean;
  };

  let { facts }: { facts: EnvFact[] } = $props();
</script>

{#if facts.length}
  <dl class="env-facts">
    {#each facts as fact (fact.label)}
      <dt>{fact.label}</dt>
      <dd data-environment-cleanup={fact.cleanup ? "" : undefined}>
        {#if fact.copy}
          <CopyValue label={fact.label} value={fact.value} />
        {:else}
          {fact.value}
        {/if}
      </dd>
    {/each}
  </dl>
{/if}
