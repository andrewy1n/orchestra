<script lang="ts">
  import Status from "$lib/parts/Status.svelte";
  import type { Verdict } from "../../../api-types";
  import { sentenceCase } from "../phase/nodeLabels";

  let { verdict }: { verdict: Verdict } = $props();

  const findings = $derived([...verdict.findings].sort((a, b) => Number(b.blocking) - Number(a.blocking)));
</script>

<section class="verdict" data-verdict={verdict.passed ? "passed" : "needs_work"}>
  <h4>
    <Status tone={verdict.passed ? "ok" : "bad"}>{verdict.passed ? "Passed" : "Needs work"}</Status>
    <span>{findings.length ? `${findings.length} ${findings.length === 1 ? "finding" : "findings"}` : "No findings"}</span>
  </h4>
  {#if findings.length}
    <ol>
      {#each findings as finding, index (index)}
        <li data-verdict-finding={finding.kind}>
          <p class="kind"><b>{sentenceCase(finding.kind)}</b>{#if finding.blocking}<Status tone="bad">Blocks the merge</Status>{:else}<Status tone="dim">{finding.severity}</Status>{/if}</p>
          <p>{finding.observed || finding.expected}</p>
          {#if finding.observed && finding.expected}<p><b>Expected:</b> {finding.expected}</p>{/if}
          {#if finding.consequence}<p><b>Effect:</b> {finding.consequence}</p>{/if}
          {#if finding.locations.length}
            <ul>{#each finding.locations as location (location)}<li><code>{location}</code></li>{/each}</ul>
          {/if}
        </li>
      {/each}
    </ol>
  {/if}
  {#if verdict.notes.length}
    <dl>
      {#each verdict.notes as note (note.label)}<div><dt>{note.label}</dt><dd>{note.text}</dd></div>{/each}
    </dl>
  {/if}
</section>

<style>
  .verdict { display: grid; gap: 14px; max-width: 86ch; line-height: 1.5; overflow-wrap: anywhere; }
  h4, .kind { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 12px; }
  h4 { font-weight: 400; }
  h4 span, dt { color: var(--text-muted); font-size: var(--text-xs); }
  ol { display: grid; gap: 18px; margin: 0; padding: 0; list-style: none; }
  ol > li { display: grid; gap: 5px; }
  p { margin: 0; }
  b { font-weight: 620; }
  ul { display: flex; flex-wrap: wrap; gap: 2px 14px; margin: 0; padding: 0; list-style: none; }
  code { color: var(--text-muted); font-family: var(--mono); font-size: var(--text-xs); }
  dl { display: grid; gap: 10px; padding-top: 12px; border-top: 1px solid var(--line); }
  dd { margin: 0; }
</style>
