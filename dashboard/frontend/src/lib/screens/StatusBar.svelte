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
    class="flex min-h-7 flex-col justify-center gap-1 border-t border-[var(--line)] px-4 py-1.5 text-xs text-muted-foreground"
    role="alert"
  >
    {#if polling.pollError}
      <span class="flex items-center gap-2">
        <span class="size-2 shrink-0 rounded-full bg-[var(--fail)]" data-status-dot></span>
        <span data-status-text>{polling.pollError}</span>
      </span>
    {/if}
    {#if syncError}
      <span class="flex items-center gap-2">
        <span class="size-2 shrink-0 rounded-full bg-[var(--fail)]" data-sync-dot></span>
        <span data-sync-error>Store sync failed: {syncError}. Showing the last synced data.</span>
      </span>
    {/if}
  </footer>
{/if}
