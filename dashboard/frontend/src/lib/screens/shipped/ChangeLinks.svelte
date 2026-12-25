<script lang="ts">
  import type { ShippedChange } from "../../../api-types";
  import { sentenceCase } from "./shippedModel";

  let { changes }: { changes: ShippedChange[] } = $props();
</script>

<ul>
  {#each changes as change (change.number)}
    <li>
      <a href={change.url} target="_blank" rel="noreferrer" data-change={change.number}>
        {sentenceCase(change.title)}{" "}<span>#{change.number}</span>
      </a>
    </li>
  {/each}
</ul>

<style>
  li + li {
    border-top: 1px solid var(--line);
  }

  a {
    display: block;
    padding: 8px 0;
    color: inherit;
    font-size: var(--text-sm);
    text-decoration: none;
    overflow-wrap: anywhere;
  }

  a:hover {
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  span {
    color: var(--text-muted);
    white-space: nowrap;
  }

  @media (pointer: coarse) {
    a {
      padding-block: 12px;
    }
  }
</style>
