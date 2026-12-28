<script lang="ts">
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import { Button } from "$lib/components/ui/button/index.js";
  import CardRow from "$lib/parts/CardRow.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { getJson, postJson } from "../../api";
  import type { RepairDetail, RepairEvidence } from "../../api-types";
  import { relativeTime } from "../../hubText";
  import CopyPrompt from "./CopyPrompt.svelte";

  let { slug }: { slug: string } = $props();
  let repair = $state<RepairDetail | null>(null);
  let error = $state("");
  let actionError = $state("");
  let busy = $state(false);
  let refresh = $state(0);
  let signedHead = $state<string | null>(null);
  const path = $derived(`repairs/${encodeURIComponent(slug)}`);
  const labels = {
    "needs-you": "Review the evidence.",
    "needs-repro": "Record a repro before the fix starts.",
    ready: "Start a phase to fix this repair.",
    fixing: "The fix is in progress.",
    closed: "This repair is closed.",
  };
  const methods: Record<string, string> = {
    regression: "Regression test", visual: "Visual proof", performance: "Performance proof",
    "repeat-run": "Repeat run", other: "Human sign-off",
  };

  $effect(() => {
    polling.generation;
    refresh;
    const controller = new AbortController();
    void getJson<RepairDetail>(path, { signal: controller.signal }).then((result) => {
      if (controller.signal.aborted) return;
      repair = result;
      error = "";
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) error = String(cause);
    });
    return () => controller.abort();
  });

  async function signOff(head: string) {
    busy = true;
    actionError = "";
    try {
      await postJson(`${path}/sign-off`, { head });
      signedHead = head;
      refresh += 1;
    } catch (cause) {
      actionError = String(cause);
    } finally {
      busy = false;
    }
  }
</script>

{#snippet run(title: string, evidence: RepairEvidence | null | undefined, before: boolean)}
  <div class="surface">
    <div class="surface-band band">
      <strong>{title}</strong>
      {#if evidence}
        {@const passed = ["pass", "passed"].includes(evidence.result)}
        {@const failed = ["fail", "failed"].includes(evidence.result)}
        <Status tone={before ? (failed ? "ok" : "bad") : (passed ? "ok" : "bad")}>
          {passed ? "Passes" : failed ? "Fails" : evidence.result}
          {before && passed ? ", but it should fail" : ""}
        </Status>
      {/if}
    </div>
    <div class="run-body">
      {#if evidence}
        {#if evidence.output}<code>{evidence.output}</code>{/if}
        <span class="muted">{evidence.revision}</span>
        {#if evidence.signed_by}<span class="muted">Signed off by {evidence.signed_by}</span>{/if}
      {:else}
        <span class="muted">Not run yet</span>
      {/if}
    </div>
  </div>
{/snippet}

<article class="page repair" data-repair-page>
  <nav class="crumbs" aria-label="Repair breadcrumb">
    <a href="#/repairs">Repairs</a>
    {#if repair}<span aria-hidden="true">›</span><span>{repair.area_title}</span>{/if}
  </nav>
  {#if error}
    <p class="error-note" role="alert">Repair unavailable. {error}</p>
  {:else if !repair}
    <p class="empty-note" role="status">Loading repair…</p>
  {:else}
    <header>
      <div class="head">
        <h1>{repair.title}</h1>
        <p class="facts muted"><span>{repair.source}</span><span>{relativeTime(repair.recorded_at)}</span></p>
      </div>
      {#if repair.sign_off_head && repair.sign_off_head !== signedHead}
        {@const head = repair.sign_off_head}
        <Button size="sm" class="pointer-coarse:min-h-11" disabled={busy} onclick={() => signOff(head)}>Sign off</Button>
      {:else if signedHead}
        <Status tone="ok" role="status">Signed off</Status>
      {:else if repair.prompt}
        <CopyPrompt prompt={repair.prompt} />
      {/if}
    </header>
    {#if actionError}<p class="error-note" role="alert">{actionError}</p>{/if}
    <p class="next">{repair.sign_off_head ? "Check the evidence and sign off on the published fix." : repair.reason || labels[repair.stage]}</p>
    <div class="pair">
      <section><SectionHeading title="What happens" /><p>{repair.observed}</p></section>
      <section><SectionHeading title="What should happen" /><p>{repair.expected}</p></section>
    </div>
    <section>
      <SectionHeading title="Repro" />
      {#if repair.repro}
        <div class="surface term">
          {#if repair.repro.command}<code>$ {repair.repro.command}</code>{/if}
          <code class="repro-output">{repair.repro.output}</code>
          <span class="muted">Recorded at {repair.repro.revision}</span>
        </div>
      {:else}
        <p class="muted">No repro recorded.</p>
      {/if}
    </section>
    {#if repair.cause}
      <section><SectionHeading title="Cause" /><p>{repair.cause}</p></section>
    {/if}
    {#if repair.phase}
      {@const phase = repair.phase}
      <section>
        <SectionHeading title="Phase" />
        <div class="surface">
          <CardRow tone={phase.state === "done" ? "done" : "now"} href={phase.href}>
            {#snippet icon()}<GitBranch size={20} />{/snippet}
            {#snippet title()}<b>{phase.title}</b>{/snippet}
            {#snippet facts()}<span class="capitalize">{phase.state.replaceAll("_", " ")}</span>{/snippet}
          </CardRow>
        </div>
      </section>
    {/if}
    <section>
      <SectionHeading title="Proof" />
      <p class="facts muted">
        <span>{methods[repair.proof] ?? repair.proof}</span>
        {#if repair.regression_test}<code>{repair.regression_test}</code>{/if}
        {#if repair.sign_off_head && repair.phase}<a class="explorer-link" href={`${repair.phase.href}/tab/review`}>Review phase evidence</a>{/if}
      </p>
      <div class="pair runs">
        {@render run("Before the fix", repair.before, true)}
        {@render run("After the fix", repair.after, false)}
      </div>
    </section>
  {/if}
</article>

<style>
  .repair { display: grid; gap: 26px; max-width: 62rem; container-type: inline-size; }
  .repair h1 { font-size: var(--text-2xl); }
  .crumbs { display: flex; align-items: center; gap: 8px; margin-bottom: -14px; color: var(--text-muted); font-size: var(--text-xs); }
  .crumbs a:hover { text-decoration: underline; }
  header { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 12px 20px; }
  .head { display: grid; flex: 1 1 14rem; gap: 6px; min-width: 0; }
  section { display: grid; align-content: start; gap: 8px; min-width: 0; }
  p { margin: 0; line-height: 1.55; overflow-wrap: anywhere; }
  .muted { color: var(--text-muted); font-size: var(--text-xs); }
  .facts { display: flex; flex-wrap: wrap; gap: 4px 16px; }
  .next { padding: 12px 16px; border-radius: var(--radius); background: color-mix(in oklab, var(--foreground) 6%, transparent); }
  .pair { display: grid; gap: 20px; }
  code { font-family: var(--mono); font-size: var(--text-xs); overflow-wrap: anywhere; white-space: pre-wrap; }
  .term { display: grid; gap: 8px; padding: 16px 20px; }
  .band { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; min-height: 46px; padding: 9px 18px; }
  .run-body { display: grid; overflow-wrap: anywhere; gap: 8px; padding: 14px 18px 16px; }
  .runs { margin-top: 4px; gap: 14px; }
  .repro-output { color: var(--fail); }
  @container (width >= 34rem) { .pair { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (pointer: coarse) { .crumbs a { min-height: 44px; align-content: center; } }
</style>
