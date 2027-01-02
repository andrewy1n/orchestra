<script lang="ts">
  import FileText from "@lucide/svelte/icons/file-text";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import PencilLine from "@lucide/svelte/icons/pencil-line";
  import { tick } from "svelte";
  import { Button } from "$lib/components/ui/button/index.js";
  import AreaMenu, { type AreaOption } from "$lib/parts/AreaMenu.svelte";
  import CardRow from "$lib/parts/CardRow.svelte";
  import Crumb from "$lib/parts/Crumb.svelte";
  import ItemPage from "$lib/parts/ItemPage.svelte";
  import Label from "$lib/parts/Label.svelte";
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { ideaSample } from "$lib/parts/loading/samples";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { getJson, postJson } from "../../api";
  import type { IdeaDetail } from "../../api-types";
  import { relativeTime } from "../../hubText";
  import { ideaHintStage, ideaHintTitle } from "../../ideaStage";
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
  let editing = $state(false);
  let startedRevision = $state("");
  let draftTitle = $state("");
  let draftArea = $state("");
  let draftProblem = $state("");
  let draftSuccess = $state("");
  let draftQuestion = $state("");
  let writeError = $state("");
  let busy = $state(false);
  let titleField = $state<HTMLTextAreaElement | null>(null);
  let problemField = $state<HTMLTextAreaElement | null>(null);
  let successField = $state<HTMLTextAreaElement | null>(null);
  let questionField = $state<HTMLTextAreaElement | null>(null);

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

  function sectionsOf(detail: IdeaDetail) {
    return [
      { name: "Problem", text: detail.problem },
      { name: "Success", text: detail.success },
      { name: "Question", text: detail.question },
      { name: "Answer", text: detail.answer },
    ];
  }
  const areaOptions = $derived<AreaOption[]>([
    { value: "", label: "Unassigned" },
    ...(idea?.areas ?? []).map((area) => ({ value: area.subject, label: area.title || area.subject })),
  ]);
  const liveStage = $derived(
    idea
      ? ideaHintStage({
          problem: draftProblem,
          success: draftSuccess,
          question: idea.question_locked ? idea.question : draftQuestion,
          research: idea.question_locked,
        })
      : "rough",
  );
  const changed = $derived(
    !!idea &&
      (draftTitle.trim() !== idea.title ||
        draftArea !== idea.area ||
        draftProblem.trim() !== idea.problem ||
        draftSuccess.trim() !== idea.success ||
        (!idea.question_locked && draftQuestion.trim() !== idea.question)),
  );

  async function startEdit(focus: "title" | "problem" | "success" | "question" = "title"): Promise<void> {
    if (!idea?.can_edit) return;
    draftTitle = idea.title;
    draftArea = idea.area;
    draftProblem = idea.problem;
    draftSuccess = idea.success;
    draftQuestion = idea.question;
    startedRevision = idea.revision;
    writeError = "";
    editing = true;
    await tick();
    const field =
      focus === "problem"
        ? problemField
        : focus === "success"
          ? successField
          : focus === "question"
            ? questionField
            : titleField;
    field?.focus();
    if (field) field.setSelectionRange(field.value.length, field.value.length);
  }

  function cancelEdit(): void {
    editing = false;
    writeError = "";
  }

  function onTextClick(focus: "title" | "problem" | "success" | "question"): void {
    if (!idea?.can_edit || editing) return;
    if (String(getSelection())) return;
    void startEdit(focus);
  }


  async function save(): Promise<void> {
    if (!idea || !draftTitle.trim() || busy) return;
    busy = true;
    writeError = "";
    try {
      const saved = await postJson<IdeaDetail>(`ideas/${encodeURIComponent(idea.subject)}/edit`, {
        title: draftTitle.trim(),
        area: draftArea,
        problem: draftProblem,
        success: draftSuccess,
        question: idea.question_locked ? idea.question : draftQuestion,
        revision: startedRevision,
      });
      idea = saved;
      editing = false;
      refresh += 1;
    } catch (cause) {
      writeError = cause instanceof Error ? cause.message : String(cause);
    } finally {
      busy = false;
    }
  }

  function onEditKey(event: KeyboardEvent): void {
    if (!editing) return;
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      void save();
    } else if (event.key === "Enter" && event.target === titleField) {
      event.preventDefault();
      void save();
    } else if (event.key === "Escape" && !changed) {
      cancelEdit();
    }
  }
</script>

<svelte:window onkeydown={onEditKey} />

{#snippet main(detail: IdeaDetail)}
  {#if editing}
    <div class="pair">
      <Button size="sm" variant="secondary" class="pointer-coarse:min-h-11" data-cancel-idea onclick={cancelEdit}>Cancel</Button>
      <Button size="sm" class="pointer-coarse:min-h-11" data-save-idea disabled={!draftTitle.trim() || busy} onclick={() => void save()}>Save</Button>
    </div>
    {#if writeError}<p class="err" role="alert" data-write-error>{writeError}</p>{/if}
  {:else if detail.action === "promote" && detail.prompts.promote_phase && detail.prompts.promote_milestone}
    <PromoteIdea phase={detail.prompts.promote_phase} milestone={detail.prompts.promote_milestone} />
  {:else if detail.action === "research" && detail.prompts.research}
    <CopyPrompt prompt={detail.prompts.research} variant="default" size="sm" />
    <p class="why">An agent answers the question.</p>
  {:else if detail.action === "finish"}
    <Button size="sm" class="pointer-coarse:min-h-11" data-finish-idea onclick={() => void startEdit(detail.problem ? "success" : "problem")}>Finish idea</Button>
    <p class="why">{detail.line}.</p>
  {/if}
{/snippet}

{#if error && !editing}
  <article class="page" data-idea-page>
    <Crumb href="#/ideas" label="Ideas" />
    <p class="error-note" role="alert">Idea unavailable. {error}</p>
  </article>
{:else}
  <div class="item-frame">
    <Crumb href="#/ideas" label="Ideas" />
    <Loadable data={idea} sample={ideaSample} label="idea">
      {#snippet children(detail)}
        <ItemPage
          crumb={false}
          listHref="#/ideas"
          listLabel="Ideas"
          title={editing ? draftTitle : detail.title}
          facts={[
            { label: "Stage", value: editing ? ideaHintTitle(liveStage) : detail.stage_title },
            { label: "Area", value: detail.area_title },
            { label: "Age", value: relativeTime(detail.recorded_at) },
          ]}
          action={detail.action || editing ? mainAction : undefined}
          more={detail.can_edit && !editing ? editControls : undefined}
          lead={detail.labels.length ? labelRow : undefined}
          heading={titleHeading}
          areaControl={editing ? areaMenu : undefined}
          data-idea-page
          data-idea-stage={detail.stage}
          data-idea-editing={editing}
        >
          {#if editing}
            <section data-idea-section="problem">
              <SectionHeading title="Problem" />
              <textarea class="in" rows="1" name="problem" aria-label="Problem" placeholder="What is wrong or missing today?" bind:this={problemField} bind:value={draftProblem}></textarea>
            </section>
            <section data-idea-section="success">
              <SectionHeading title="Success" />
              <textarea class="in" rows="1" name="success" aria-label="Success" placeholder="What can you see or do when it is finished?" bind:this={successField} bind:value={draftSuccess}></textarea>
            </section>
            <section data-idea-section="question">
              <SectionHeading title="Question" />
              {#if detail.question_locked}
                {#if detail.question}<div class="md text">{@html renderMarkdown(detail.question, null)}</div>{:else}<p class="muted">Not written yet</p>{/if}
              {:else}
                <textarea class="in" rows="1" name="question" aria-label="Question" placeholder="What must we find out first? Leave empty if nothing." bind:this={questionField} bind:value={draftQuestion}></textarea>
              {/if}
            </section>
          {:else}
            {#each sectionsOf(detail) as section (section.name)}
              {@const editable = detail.can_edit && (section.name === "Problem" || section.name === "Success" || (section.name === "Question" && !detail.question_locked))}
              {#if section.text}
                <section data-idea-section={section.name.toLowerCase()}>
                  <SectionHeading title={section.name} />
                  {#if editable}
                    <button
                      type="button"
                      class="md text can hit"
                      onclick={() => onTextClick(section.name.toLowerCase() as "problem" | "success" | "question")}
                    >{section.text}</button>
                  {:else}
                    <div class="md text">{@html renderMarkdown(section.text, null)}</div>
                  {/if}
                </section>
              {:else if detail.missing.includes(section.name)}
                <section data-idea-section={section.name.toLowerCase()} data-missing>
                  <SectionHeading title={section.name} />
                  {#if editable}
                    <button
                      type="button"
                      class="muted can hit"
                      onclick={() => onTextClick(section.name.toLowerCase() as "problem" | "success" | "question")}
                    >Not written yet. Add it before you promote this idea.</button>
                  {:else}
                    <p class="muted">Not written yet. Add it before you promote this idea.</p>
                  {/if}
                </section>
              {/if}
            {/each}
          {/if}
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

        {#snippet titleHeading()}
          {#if editing}
            <textarea class="in title" rows="1" name="title" aria-label="Title" bind:this={titleField} bind:value={draftTitle}></textarea>
          {:else}
            {#if detail.can_edit}
              <h1><button type="button" class="can hit title-hit" onclick={() => onTextClick("title")}>{detail.title}</button></h1>
            {:else}
              <h1>{detail.title}</h1>
            {/if}
          {/if}
        {/snippet}
        {#snippet areaMenu()}
          <AreaMenu label="Area" tone="plain" bind:value={draftArea} options={areaOptions} />
        {/snippet}
        {#snippet mainAction()}{@render main(detail)}{/snippet}
        {#snippet editControls()}
          <Button type="button" variant="ghost" size="sm" class="-ml-2 justify-start pointer-coarse:min-h-11" data-edit-idea onclick={() => void startEdit()}>
            <PencilLine size={14} aria-hidden="true" />
            Edit
          </Button>
          {#if detail.can_dismiss}
            <DismissIdea
              subject={detail.subject}
              reasons={detail.dismiss_reasons}
              replacementReasons={detail.replacement_reasons}
              ondone={() => (refresh += 1)}
            />
          {/if}
        {/snippet}
        {#snippet labelRow()}
          <div class="labels">{#each detail.labels as label (label)}<Label>{label}</Label>{/each}</div>
        {/snippet}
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

  .err {
    margin: 0;
    color: var(--destructive);
    font-size: var(--text-xs);
  }

  .labels {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .pair {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }

  .in {
    display: block;
    width: calc(100% + 20px);
    margin: -6px -10px;
    padding: 6px 10px;
    border: 0;
    border-radius: var(--corner);
    background: transparent;
    color: inherit;
    font: inherit;
    letter-spacing: inherit;
    line-height: inherit;
    resize: none;
    overflow: hidden;
    field-sizing: content;
    max-width: calc(64ch + 20px);
  }

  .in.title {
    font-size: var(--text-2xl);
    font-weight: 650;
    max-width: none;
  }

  .in:hover {
    background: color-mix(in oklab, var(--foreground) 4%, transparent);
  }

  .in:focus {
    background: color-mix(in oklab, var(--foreground) 7%, transparent);
    outline: 1px solid color-mix(in oklab, var(--foreground) 45%, transparent);
    outline-offset: 0;
  }

  .in::placeholder {
    color: var(--text-muted);
  }

  .hit {
    display: block;
    width: 100%;
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    white-space: pre-wrap;
  }

  .title-hit {
    font-size: inherit;
    font-weight: inherit;
    letter-spacing: inherit;
    line-height: inherit;
  }

  .can {
    border-radius: var(--corner);
    cursor: text;
  }

  .can:hover {
    background: color-mix(in oklab, var(--foreground) 5%, transparent);
    box-shadow: 0 0 0 6px color-mix(in oklab, var(--foreground) 5%, transparent);
  }
</style>
