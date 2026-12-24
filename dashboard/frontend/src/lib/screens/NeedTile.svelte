<script lang="ts">
  import type { NeedsYouItem } from "../../api-types";
  import { firstSentence } from "../../hubText";
  import { NEED_KIND_LABELS } from "../../needKinds";
  import CopyPrompt from "./CopyPrompt.svelte";
  import Peek from "./Peek.svelte";
  import { plainReasons, type Reason } from "./work/blockers";

  let { item, titles, showEffort = true }: {
    item: NeedsYouItem;
    titles: ReadonlyMap<string, string>;
    showEffort?: boolean;
  } = $props();

  let tile = $state<HTMLElement | null>(null);
  let open = $state(false);
  let openedByTile = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const side = $derived(open && tile && tile.getBoundingClientRect().left >= 376 ? "left" : "bottom");
  const draft = $derived(item.kind === "draft-pr-blockers");
  const details = $derived(item.details ?? []);
  const checksPassed = $derived(draft && item.details != null && details.length === 0);
  const alert = $derived(draft && !checksPassed);
  const pullRequest = $derived(/^Unblock draft PR (#\d+): /.exec(item.title)?.[1]);
  const title = $derived(item.title.replace(/^(Unmet exit criteria|Unblock draft PR #\d+): /, ""));
  const heading = $derived(
    alert ? "What blocks it" : item.kind === "milestone-unmet" ? "What is not met" : "Details",
  );
  const reasons = $derived.by((): Reason[] => {
    if (details.length) return plainReasons(details, titles);
    const lines = item.kind === "milestone-unmet" ? item.text.split(/\.;\s*/) : [item.text];
    return lines.map((line) => ({ text: firstSentence(line.replaceAll("`", ""), 140), items: [] }));
  });

  function hover(next: boolean, event: PointerEvent): void {
    if (event.pointerType === "touch") return;
    clearTimeout(timer);
    if (!next && !openedByTile) return;
    timer = setTimeout(() => {
      openedByTile = next;
      open = next;
    }, next ? 200 : 120);
  }

  function keepOpen(event: MouseEvent): void {
    if (!open || !openedByTile) return;
    openedByTile = false;
    event.stopPropagation();
  }

  $effect(() => () => clearTimeout(timer));
</script>

<article
  class="surface need-tile"
  class:alert
  data-needs={item.id}
  bind:this={tile}
  onpointerenter={(event) => hover(true, event)}
  onpointerleave={(event) => hover(false, event)}
>
  <span class="need-kind" data-need-kind={item.kind}>{NEED_KIND_LABELS[item.kind]}</span>
  <a class="need-title" href={item.href}>{title}</a>
  <div class="need-where">
    {#if showEffort && item.effort}<span data-need-effort>{item.effort}</span>{/if}
    {#if pullRequest}<span>PR {pullRequest}</span>{/if}
    {#if alert}
      <span>
        {details.length === 0
          ? "Review the draft’s gate checks."
          : details.length === 1
            ? "One gate check needs attention."
            : `${details.length} gate checks need attention.`}
      </span>
    {/if}
  </div>
  <footer>
    <span class="need-peek" onclickcapture={keepOpen}>
      <Peek
        bind:open
        {side}
        anchor={tile}
        onpointerenter={(event) => hover(true, event)}
        onpointerleave={(event) => hover(false, event)}
      >
        {#snippet trigger(props)}
          <button {...props} type="button" class="peek-hint">{heading}</button>
        {/snippet}
        <strong>{heading}</strong>
        <ul class="peek-list">
          {#each reasons as reason, index (index)}
            <li>
              {reason.text}
              {#if reason.items.length}
                <ul>
                  {#each reason.items as name, at (at)}<li>{name}</li>{/each}
                </ul>
              {/if}
            </li>
          {/each}
        </ul>
        <span class="peek-label">The prompt you copy</span>
        <code>{item.prompt}</code>
      </Peek>
    </span>
    <CopyPrompt prompt={item.prompt} />
  </footer>
</article>
