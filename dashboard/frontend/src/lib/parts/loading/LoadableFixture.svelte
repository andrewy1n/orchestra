<script lang="ts">
  import Loadable from "./Loadable.svelte";
  import ScopeProbe from "./ScopeProbe.svelte";

  let { data }: { data: string[] | null } = $props();
</script>

<Loadable {data} sample={["Sample name"]} label="names">
  {#snippet children(names)}
    <div>
      {#each names as name (name)}<p data-name>{name}</p>{/each}
      <ScopeProbe />
    </div>
  {/snippet}
</Loadable>
