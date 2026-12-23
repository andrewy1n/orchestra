<script lang="ts">
  import { Popover } from "bits-ui";
  import type { Snippet } from "svelte";

  let {
    trigger,
    children,
    open = $bindable(false),
    side = "bottom",
    align = "start",
    anchor = null,
    onpointerenter,
    onpointerleave,
  }: {
    trigger: Snippet<[Record<string, unknown>]>;
    children: Snippet;
    open?: boolean;
    side?: "bottom" | "top" | "left";
    align?: "start" | "center" | "end";
    anchor?: HTMLElement | null;
    onpointerenter?: (event: PointerEvent) => void;
    onpointerleave?: (event: PointerEvent) => void;
  } = $props();

  function closeOnBlur(event: FocusEvent): void {
    const next = event.relatedTarget;
    if (!(next instanceof Element && next.closest("[data-peek]"))) open = false;
  }

  function keepFocus(event: Event): void {
    event.preventDefault();
  }
</script>

<Popover.Root bind:open>
  <Popover.Trigger openOnHover openDelay={200} closeDelay={120}>
    {#snippet child({ props })}
      {@render trigger({ ...props, onblur: closeOnBlur, "aria-describedby": props["aria-controls"] })}
    {/snippet}
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content
      class="peek-panel"
      data-peek
      {side}
      {align}
      sideOffset={8}
      collisionPadding={12}
      customAnchor={anchor}
      trapFocus={false}
      onOpenAutoFocus={keepFocus}
      onCloseAutoFocus={keepFocus}
      {onpointerenter}
      {onpointerleave}
    >
      {@render children()}
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>
