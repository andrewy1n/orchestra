<script lang="ts">
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import { Button } from "$lib/components/ui/button/index.js";
  import CardRow from "$lib/parts/CardRow.svelte";
  import Crumb from "$lib/parts/Crumb.svelte";
  import ItemPage from "$lib/parts/ItemPage.svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { repairSample } from "$lib/parts/loading/samples";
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

{#snippet mainAction(detail: RepairDetail)}
  {#if detail.sign_off_head && detail.sign_off_head !== signedHead}
    {@const head = detail.sign_off_head}
    <Button size="sm" class="pointer-coarse:min-h-11" disabled={busy} onclick={() => signOff(head)}>Sign off</Button>
  {:else if signedHead}
    <Status tone="ok" role="status">Signed off</Status>
  {:else if detail.prompt}
    <CopyPrompt prompt={detail.prompt} />
  {/if}
  {#if actionError}<p class="error-note" role="alert">{actionError}</p>{/if}
{/snippet}

{#if error}
  <article class="page" data-repair-page>
    <Crumb href="#/repairs" label="Repairs" />
    <p class="error-note" role="alert">Repair unavailable. {error}</p>
  </article>
{:else}
  <div class="item-frame">
    <Crumb href="#/repairs" label="Repairs" />
    <Loadable data={repair} sample={repairSample} label="repair">
      {#snippet children(detail)}
        {@const hasAction = Boolean(detail.sign_off_head || signedHead || detail.prompt)}
        <ItemPage
          crumb={false}
          listHref="#/repairs"
          listLabel="Repairs"
          title={detail.title}
          facts={[
            { label: "Stage", value: detail.stage_title },
            { label: "Area", value: detail.area_title },
            { label: "Age", value: relativeTime(detail.recorded_at) },
            { label: "Source", value: detail.source },
          ]}
          action={hasAction ? action : undefined}
          data-repair-page
        >
          <p class="next">{detail.sign_off_head ? "Check the evidence and sign off on the published fix." : detail.reason || labels[detail.stage]}</p>
          <div class="pair">
            <section><SectionHeading title="What happens" /><p>{detail.observed}</p></section>
            <section><SectionHeading title="What should happen" /><p>{detail.expected}</p></section>
          </div>
          <section>
            <SectionHeading title="Repro" />
            {#if detail.repro}
              <div class="surface term">
                {#if detail.repro.command}<code>$ {detail.repro.command}</code>{/if}
                <code class="repro-output">{detail.repro.output}</code>
                <span class="muted">Recorded at {detail.repro.revision}</span>
              </div>
            {:else}
              <p class="muted">No repro recorded.</p>
            {/if}
          </section>
          {#if detail.cause}
            <section><SectionHeading title="Cause" /><p>{detail.cause}</p></section>
          {/if}
          {#if detail.phase}
            {@const phase = detail.phase}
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
              <span>{methods[detail.proof] ?? detail.proof}</span>
              {#if detail.regression_test}<code>{detail.regression_test}</code>{/if}
              {#if detail.sign_off_head && detail.phase}<a class="explorer-link" href={`${detail.phase.href}/tab/review`}>Review phase evidence</a>{/if}
            </p>
            <div class="pair runs">
              {@render run("Before the fix", detail.before, true)}
              {@render run("After the fix", detail.after, false)}
            </div>
          </section>
        </ItemPage>

        {#snippet action()}{@render mainAction(detail)}{/snippet}
      {/snippet}
    </Loadable>
  </div>
{/if}

<style>
  section {
    display: grid;
    align-content: start;
    gap: 8px;
    min-width: 0;
  }

  p {
    margin: 0;
    line-height: 1.55;
    overflow-wrap: anywhere;
  }

  .muted {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .facts {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 16px;
  }

  .next {
    padding: 12px 16px;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--foreground) 6%, transparent);
  }

  .pair {
    display: grid;
    gap: 20px;
  }

  code {
    font-family: var(--mono);
    font-size: var(--text-xs);
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }

  .term {
    display: grid;
    gap: 8px;
    padding: 16px 20px;
  }

  .band {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    min-height: 46px;
    padding: 9px 18px;
  }

  .run-body {
    display: grid;
    overflow-wrap: anywhere;
    gap: 8px;
    padding: 14px 18px 16px;
  }

  .runs {
    margin-top: 4px;
    gap: 14px;
  }

  .repro-output {
    color: var(--fail);
  }

  @container (width >= 34rem) {
    .pair {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
</style>
