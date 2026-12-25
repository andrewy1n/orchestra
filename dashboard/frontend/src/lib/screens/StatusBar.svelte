<script lang="ts">
  import { hub } from "$lib/state/hub.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { navigation } from "$lib/state/route.svelte";

  const syncError = $derived(
    (navigation.route.name === "home" ? hub.data?.sync_error : polling.snapshot?.sync_error) ?? "",
  );
</script>

{#if polling.pollError || syncError}
  <footer
    class="[grid-area:status] flex min-h-7 flex-col justify-center gap-1 border-t border-[var(--line)] px-4 py-1.5 text-xs text-muted-foreground"
    role="alert"
  >
    {#if polling.pollError}
      <span class="text-[var(--fail)]" data-status-text>{polling.pollError}</span>
    {/if}
    {#if syncError}
      <span class="text-[var(--fail)]" data-sync-error>Store sync failed: {syncError}. Showing the last synced data.</span>
    {/if}
  </footer>
{/if}
