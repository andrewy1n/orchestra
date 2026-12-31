<script lang="ts">
  import ArrowUp from "@lucide/svelte/icons/arrow-up";
  import Check from "@lucide/svelte/icons/check";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import Microscope from "@lucide/svelte/icons/microscope";
  import PencilLine from "@lucide/svelte/icons/pencil-line";
  import X from "@lucide/svelte/icons/x";
  import ItemList, { type ListGroup } from "$lib/parts/ItemList.svelte";
  import LoadingSkeleton from "$lib/parts/LoadingSkeleton.svelte";
  import type { IdeaDetail } from "../../api-types";
  import { ideaHref, readIdeaFilters } from "../../ideas";
  import { ideas, reloadIdeas } from "../state/ideas.svelte";
  import { navigation } from "../state/route.svelte";
  import NewIdea from "./NewIdea.svelte";

  const marks: Record<IdeaDetail["stage"], Pick<ListGroup, "icon" | "tone">> = {
    ready: { icon: ArrowUp, tone: "done" },
    research: { icon: Microscope, tone: "now" },
    rough: { icon: PencilLine, tone: "dim" },
    promoted: { icon: GitBranch, tone: "done" },
    answered: { icon: Check, tone: "done" },
    dismissed: { icon: X, tone: "dim" },
  };

  const groups = $derived<ListGroup[]>(
    (ideas.data?.groups ?? []).map((group) => ({
      id: group.stage,
      title: group.title,
      open: group.open,
      ...marks[group.stage],
      rows: group.ideas.map((idea) => ({
        key: idea.subject,
        href: ideaHref(idea.subject),
        title: idea.title || idea.subject,
        line: idea.line,
        link: idea.work?.href ? { href: idea.work.href, title: idea.work.title } : null,
        area: idea.area,
        areaTitle: idea.area_title,
        recordedAt: idea.recorded_at,
      })),
    })),
  );
  const areas = $derived((ideas.data?.areas ?? []).map((area) => ({ value: area.subject, label: area.title || area.subject })));
</script>

{#if ideas.error}
  <section class="page" data-ideas-index>
    <h1>Ideas</h1>
    <p class="error-note" role="alert">Ideas unavailable. {ideas.error}</p>
  </section>
{:else if !ideas.data}
  <section class="page" data-ideas-index>
    <h1>Ideas</h1>
    <LoadingSkeleton screen="ideas" />
  </section>
{:else}
  <ItemList
    title="Ideas"
    noun="ideas"
    {groups}
    {areas}
    initialArea={readIdeaFilters(navigation.route).area}
    action={newIdea}
    data-ideas-index
  />
{/if}

{#snippet newIdea()}
  <NewIdea {areas} oncreated={() => void reloadIdeas()} />
{/snippet}
