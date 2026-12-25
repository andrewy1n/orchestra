<script lang="ts">
  import { areas } from "$lib/state/areas.svelte";
  import { navigation } from "$lib/state/route.svelte";
  import AreaPage from "./areas/AreaPage.svelte";
  import AreasOverview from "./areas/AreasOverview.svelte";
</script>

{#if areas.subject || navigation.route.parts[1] === "unassigned"}
  <AreaPage subject={areas.subject} />
{:else}
  <AreasOverview />
{/if}
