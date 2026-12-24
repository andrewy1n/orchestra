<script lang="ts">
  import { LinkPreview } from "bits-ui";
  import type { Snippet } from "svelte";

  let {
    trigger,
    children,
    side = "bottom",
    wide = false,
  }: {
    trigger: Snippet<[Record<string, unknown>]>;
    children: Snippet;
    side?: "bottom" | "right";
    wide?: boolean;
  } = $props();
</script>

<LinkPreview.Root openDelay={250} closeDelay={120}>
  <LinkPreview.Trigger>
    {#snippet child({ props })}
      {@render trigger({
        ...props,
        role: undefined,
        "aria-haspopup": undefined,
        "aria-expanded": undefined,
        "aria-controls": undefined,
        "aria-describedby": props["aria-controls"],
      })}
    {/snippet}
  </LinkPreview.Trigger>
  <LinkPreview.Portal>
    <LinkPreview.Content
      class={["peek-panel", wide && "is-wide"]}
      data-peek
      {side}
      align="start"
      sideOffset={8}
      collisionPadding={12}
    >
      {@render children()}
    </LinkPreview.Content>
  </LinkPreview.Portal>
</LinkPreview.Root>
