<script lang="ts">
  import type { ProofView, ReviewAudit } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "../phase/MarkdownBlock.svelte";
  import { NO_PACKET, packetModel } from "../phase/proofModel";

  let { audit, proof, linkCtx }: {
    audit: ReviewAudit | null;
    proof: ProofView | null;
    linkCtx: RefContext | null;
  } = $props();
  const packet = $derived(audit ? null : packetModel(proof));
</script>

<details class="surface receipt" data-gate-receipt>
  <summary>
    Gate receipt
    {#if audit}<span>{audit.passed} of {audit.total} checks passed</span>{/if}
  </summary>
  <div class="body">
    {#if audit}
      <dl>
        {#if audit.head}<dt>Head</dt><dd><code>{audit.head}</code></dd>{/if}
        {#if audit.base}<dt>Base</dt><dd><code>{audit.base}</code></dd>{/if}
        {#if audit.review_verdict}<dt>Review</dt><dd>{audit.review_verdict}</dd>{/if}
      </dl>
      {#each audit.receipts ?? [] as check, index (index)}
        <details>
          <summary>{check.name} <span>{check.status}</span></summary>
          <p>{check.dimension} <code>{check.record_id}</code></p>
        </details>
      {/each}
    {:else if packet}
      <p data-packet-meta>{packet.meta}</p>
      {#each packet.sections as section (section.title)}
        <details data-receipt-section={section.title}>
          <summary>{section.title}</summary>
          <div class="min-w-0 max-w-full [&_pre]:max-h-96 [&_pre]:overflow-auto [&_pre]:whitespace-pre [&_pre]:break-normal">
            <MarkdownBlock body={section.body} {linkCtx} />
          </div>
        </details>
      {/each}
    {:else}
      <p data-packet-empty>{NO_PACKET}</p>
    {/if}
  </div>
</details>

<style>
  .receipt { padding: 14px 18px; min-width: 0; overflow-wrap: anywhere; }
  summary { cursor: pointer; font-weight: 650; }
  summary span { margin-inline-start: 8px; color: var(--text-muted); font-size: var(--text-sm); font-weight: 500; }
  .body { display: grid; gap: 8px; padding-top: 10px; font-size: var(--text-sm); }
  p, dl, dd { margin: 0; }
  dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; }
  dt { color: var(--text-muted); }
</style>
