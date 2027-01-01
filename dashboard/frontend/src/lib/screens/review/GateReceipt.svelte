<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Shield from "@lucide/svelte/icons/shield";
  import ShieldAlert from "@lucide/svelte/icons/shield-alert";
  import ShieldCheck from "@lucide/svelte/icons/shield-check";
  import type { ProofView, ReviewAudit } from "../../../api-types";
  import type { RefContext } from "../../../links";
  import MarkdownBlock from "../phase/MarkdownBlock.svelte";
  import { NO_PACKET, packetModel } from "../phase/proofModel";

  let {
    audit,
    proof,
    linkCtx,
  }: {
    audit: ReviewAudit | null;
    proof: ProofView | null;
    linkCtx: RefContext | null;
  } = $props();

  const packet = $derived(packetModel(proof));
  const tone = $derived(
    audit ? (audit.passed === audit.total ? "ok" : "bad") : "dim",
  );

  function statusWord(status: string): string {
    if (status === "pass") return "Passed";
    if (status === "fail") return "Failed";
    if (status === "skip") return "Skipped";
    if (status === "blocked") return "Blocked";
    if (status === "insufficient") return "Insufficient";
    return status;
  }

  function statusTone(status: string): string {
    if (status === "pass") return "ok";
    if (status === "fail") return "bad";
    return "dim";
  }

  function reviewWord(verdict: string): string {
    if (verdict === "PASS") return "Review passed";
    if (verdict === "NEEDS_WORK") return "Review needs work";
    return `Review ${verdict.toLowerCase()}`;
  }
</script>

<details class="surface ledger ledger-row receipt" data-gate-receipt data-tone={tone}>
  <summary class="ledger-head">
    <span class="state">
      {#if tone === "ok"}
        <ShieldCheck size={20} aria-hidden="true" />
      {:else if tone === "bad"}
        <ShieldAlert size={20} aria-hidden="true" />
      {:else}
        <Shield size={20} aria-hidden="true" />
      {/if}
    </span>
    <span class="name">Gate receipt</span>
    <span class="outcome">
      {#if audit}
        <b>{audit.passed} of {audit.total} checks passed</b>
        {#if audit.review_verdict}<span>{reviewWord(audit.review_verdict)}</span>{/if}
      {:else}
        <span>No audit for this head</span>
      {/if}
    </span>
    <ChevronRight class="chev" size={16} aria-hidden="true" />
  </summary>
  <div class="ledger-evidence receipt-body">
    {#if audit}
      <dl class="receipt-facts">
        {#if audit.head}
          <div><dt>Head</dt><dd><code>{audit.head}</code></dd></div>
        {/if}
        {#if audit.base}
          <div><dt>Base</dt><dd><code>{audit.base}</code></dd></div>
        {/if}
        {#if audit.review_verdict}
          <div><dt>Review</dt><dd>{reviewWord(audit.review_verdict)}</dd></div>
        {/if}
      </dl>
      {#if audit.receipts?.length}
        <div class="receipt-group">
          <h3 class="receipt-label">Checks</h3>
          <div class="receipt-rows">
            {#each audit.receipts as check, index (index)}
              <details class="receipt-row" data-receipt-row={check.name}>
                <summary><ChevronRight class="chev" size={14} aria-hidden="true" /><span class="receipt-name">{check.name}</span><span class="receipt-status" data-tone={statusTone(check.status)}>{statusWord(check.status)}</span></summary>
                <dl class="receipt-facts">
                  <div><dt>Dimension</dt><dd>{check.dimension}</dd></div>
                  <div><dt>Record</dt><dd><code>{check.record_id}</code></dd></div>
                </dl>
              </details>
            {/each}
          </div>
        </div>
      {/if}
    {/if}
    <div class="receipt-group">
      <h3 class="receipt-label">Proof</h3>
      {#if packet}
        <p class="receipt-meta" data-packet-meta>{packet.meta}</p>
        <div class="receipt-rows">
          {#each packet.sections as section (section.title)}
            <details class="receipt-section" data-receipt-section={section.title}>
              <summary><ChevronRight class="chev" size={14} aria-hidden="true" /><span>{section.title}</span></summary>
              <div class="receipt-packet">
                <MarkdownBlock body={section.body} {linkCtx} />
              </div>
            </details>
          {/each}
        </div>
      {:else}
        <p class="receipt-empty" data-packet-empty>{NO_PACKET}</p>
      {/if}
    </div>
  </div>
</details>

<style>
  .receipt {
    overflow: hidden;
  }

  .receipt-body {
    gap: 14px;
    font-size: var(--text-sm);
  }

  .receipt-body p {
    margin: 0;
  }

  .receipt-facts {
    display: grid;
    gap: 4px;
    margin: 0;
  }

  .receipt-facts > div {
    display: grid;
    grid-template-columns: 88px minmax(0, 1fr);
    gap: 12px;
    align-items: baseline;
  }

  .receipt-facts dt {
    color: var(--text-muted);
  }

  .receipt-facts dd {
    margin: 0;
    min-width: 0;
    overflow-wrap: anywhere;
  }

  .receipt-facts code {
    font-family: var(--mono);
    font-size: var(--text-xs);
  }

  .receipt-group {
    display: grid;
    gap: 8px;
    min-width: 0;
  }

  .receipt-group + .receipt-group {
    padding-top: 12px;
    border-top: 1px solid var(--border);
  }

  .receipt-label {
    margin: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 650;
  }

  .receipt-rows {
    display: grid;
    min-width: 0;
  }

  .receipt-rows > * + * {
    border-top: 1px solid var(--border);
  }

  .receipt-row > summary,
  .receipt-section > summary {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    padding: 8px 0;
    cursor: pointer;
    list-style: none;
  }

  .receipt-row > summary::-webkit-details-marker,
  .receipt-section > summary::-webkit-details-marker {
    display: none;
  }

  .receipt-row > summary:focus-visible,
  .receipt-section > summary:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
    border-radius: var(--corner-small);
  }

  .receipt :global(.chev) {
    flex: none;
    color: var(--text-muted);
    transition: transform 0.15s;
  }

  .receipt details[open] > summary :global(.chev) {
    transform: rotate(90deg);
  }

  .receipt-name {
    font-weight: 600;
    color: var(--ink);
    overflow-wrap: anywhere;
  }

  .receipt-status {
    margin-left: auto;
    flex: none;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 650;
  }

  .receipt-status[data-tone="ok"] {
    color: var(--stage-done-text);
  }

  .receipt-status[data-tone="bad"] {
    color: var(--fail);
  }

  .receipt-row > .receipt-facts {
    margin: 0 0 10px 22px;
  }

  .receipt-packet {
    min-width: 0;
    max-width: 100%;
    padding: 4px 0 10px 22px;
  }

  .receipt-packet :global(pre) {
    max-height: 24rem;
    overflow: auto;
    white-space: pre;
    word-break: normal;
    overflow-wrap: normal;
  }

  .receipt-meta,
  .receipt-empty {
    color: var(--text-muted);
  }

  @media (prefers-reduced-motion: reduce) {
    .receipt :global(.chev) {
      transition: none;
    }
  }

  @media (max-width: 720px) {
    .receipt-facts > div {
      grid-template-columns: 76px minmax(0, 1fr);
      gap: 8px;
    }

    .receipt-row > .receipt-facts,
    .receipt-packet {
      margin-left: 0;
      padding-left: 22px;
    }
  }
</style>
