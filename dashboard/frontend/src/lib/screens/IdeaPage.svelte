<script lang="ts">
  import FileText from "@lucide/svelte/icons/file-text";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import { Button } from "$lib/components/ui/button/index.js";
  import CardRow from "$lib/parts/CardRow.svelte";
  import ItemPage from "$lib/parts/ItemPage.svelte";
  import Label from "$lib/parts/Label.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { getJson } from "../../api";
  import type { IdeaDetail } from "../../api-types";
  import { relativeTime } from "../../hubText";
  import { ideaHref } from "../../ideas";
  import { renderMarkdown } from "../../markdown";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import CopyPrompt from "./CopyPrompt.svelte";
  import DismissIdea from "./DismissIdea.svelte";
  import PromoteIdea from "./PromoteIdea.svelte";

  let { subject }: { subject: string } = $props();

  function isIdea(data: unknown): data is IdeaDetail {
    return typeof data === "object" && data !== null && "labels" in data && Array.isArray(data.labels) && "stage" in data;
  }
  let idea = $state<IdeaDetail | null>(null);
  let error = $state("");
  let refresh = $state(0);

  $effect(() => {
    polling.generation;
    refresh;
    const controller = new AbortController();
    void getJson<IdeaDetail>(`ideas/${encodeURIComponent(subject)}`, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return;
        if (!isIdea(result)) {
          idea = null;
          error = "Unexpected idea response.";
          return;
        }
        idea = result;
        error = "";
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) error = cause instanceof Error ? cause.message : String(cause);
      });
    return () => controller.abort();
  });

  const sections = $derived(
    idea
      ? [
          { name: "Problem", text: idea.problem },
          { name: "Success", text: idea.success },
          { name: "Question", text: idea.question },
          { name: "Answer", text: idea.answer },
        ]
      : [],
  );
</script>

{#snippet main(detail: IdeaDetail)}
  {#if detail.action === "promote" && detail.prompts.promote_phase && detail.prompts.promote_milestone}
    <PromoteIdea phase={detail.prompts.promote_phase} milestone={detail.prompts.promote_milestone} />
  {:else if detail.action === "research" && detail.prompts.research}
    <CopyPrompt prompt={detail.prompts.research} variant="default" size="sm" />
    <p class="why">An agent answers the question.</p>
  {:else if detail.action === "finish"}
    <Button size="sm" class="pointer-coarse:min-h-11" href={ideaHref(detail.subject)} data-finish-idea>Finish idea</Button>
    <p class="why">{detail.line}.</p>
  {/if}
{/snippet}

{#if error}
  <article class="page" data-idea-page>
    <nav class="crumb"><a href="#/ideas">Ideas</a></nav>
    <p class="error-note" role="alert">Idea unavailable. {error}</p>
  </article>
{:else if !idea}
  <article class="page" data-idea-page>
    <p class="empty-note" role="status">Loading idea…</p>
  </article>
{:else}
  {@const detail = idea}
  <ItemPage
    listHref="#/ideas"
    listLabel="Ideas"
    title={detail.title}
    facts={[
      { label: "Stage", value: detail.stage_title },
      { label: "Area", value: detail.area_title },
      { label: "Age", value: relativeTime(detail.recorded_at) },
    ]}
    action={detail.action ? mainAction : undefined}
    more={detail.can_dismiss ? dismissIdea : undefined}
    lead={detail.labels.length ? labelRow : undefined}
    data-idea-page
    data-idea-stage={detail.stage}
  >
    {#each sections as section (section.name)}
      {#if section.text}
        <section data-idea-section={section.name.toLowerCase()}>
          <SectionHeading title={section.name} />
          <div class="md text">{@html renderMarkdown(section.text, null)}</div>
        </section>
      {:else if detail.missing.includes(section.name)}
        <section data-idea-section={section.name.toLowerCase()} data-missing>
          <SectionHeading title={section.name} />
          <p class="muted">Not written yet. Add it before you promote this idea.</p>
        </section>
      {/if}
    {/each}
    {#if detail.research.length || detail.stage === "research"}
      <section data-idea-section="research">
        <SectionHeading title="Research" />
        {#each detail.research as pin (pin.revision)}
          <div class="surface">
            <CardRow tone="dim">
              {#snippet icon()}<FileText size={20} />{/snippet}
              {#snippet title()}<a class="explorer-link" href={pin.href}><b>{pin.title}</b></a>{/snippet}
              {#snippet facts()}
                <span>Revision {pin.ordinal} is pinned</span>
                {#if pin.compare_href}<span>Revision {pin.newest_ordinal} is newer</span>{/if}
              {/snippet}
              {#snippet action()}
                {#if pin.compare_href}<Button variant="outline" size="xs" href={pin.compare_href}>Compare</Button>{/if}
              {/snippet}
            </CardRow>
          </div>
        {:else}
          <p class="muted">Not started. An agent session answers the question and attaches the result here.</p>
        {/each}
      </section>
    {/if}
    <LinkedArtifacts kind="idea" name={detail.subject} />
    {#if detail.work}
      {@const work = detail.work}
      <section data-idea-section="work">
        <SectionHeading title={work.kind === "milestone" ? "Milestone" : "Phase"} />
        <div class="surface">
          <CardRow tone={work.state === "delivered" ? "done" : "now"} href={work.href ?? undefined}>
            {#snippet icon()}<GitBranch size={20} />{/snippet}
            {#snippet title()}<b>{work.title}</b>{/snippet}
            {#snippet facts()}<span class="capitalize">{work.state}</span>{/snippet}
          </CardRow>
        </div>
      </section>
    {/if}
  </ItemPage>

  {#snippet mainAction()}{@render main(detail)}{/snippet}
  {#snippet dismissIdea()}
    <DismissIdea
      subject={detail.subject}
      reasons={detail.dismiss_reasons}
      replacementReasons={detail.replacement_reasons}
      ondone={() => (refresh += 1)}
    />
  {/snippet}
  {#snippet labelRow()}
    <div class="labels">{#each detail.labels as label (label)}<Label>{label}</Label>{/each}</div>
  {/snippet}
{/if}

<style>
  section {
    display: grid;
    align-content: start;
    gap: 8px;
    min-width: 0;
  }

  .text {
    max-width: 64ch;
  }

  .muted {
    margin: 0;
    color: var(--text-muted);
  }

  .why {
    margin: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
    line-height: 1.45;
  }

  .labels {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
</style>
