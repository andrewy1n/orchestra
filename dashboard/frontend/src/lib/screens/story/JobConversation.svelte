<script lang="ts">
  import { ConversationFeed } from "$lib/state/conversation.svelte";
  import { live } from "$lib/state/live.svelte";
  import Conversation from "./Conversation.svelte";

  let {
    phase,
    file,
    running,
    start,
    last,
  }: { phase: string; file: string | null; running: boolean; start: number | null; last?: number } = $props();
  const feed = new ConversationFeed(() => ({ phase, file, running }));
</script>

<Conversation {feed} {start} now={running ? live.now : null} {last} />
