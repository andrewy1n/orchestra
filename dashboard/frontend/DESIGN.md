# Dashboard design

This guide describes what the dashboard should feel like and what it must do for the reader. It does
not describe one correct layout. Use it to judge an idea, not to limit the ideas you try.

## What it is for

One person directs work that agents do. They open the dashboard many times a day, often for a few
seconds. Each page helps them answer three questions:

1. What is happening?
2. What needs me?
3. Can I trust the result?

A design is good when it answers the question of its page faster, or makes the answer clearer.

## How it should feel

- **Calm.** Much can happen at once, but the page stays quiet. Something stands out because it
  matters now.
- **Clear at a glance.** The shape of the page tells the story before the reader reads a word. Detail
  is there when they want it.
- **Made for this product.** Phases, waves, repairs and proof have their own shape. Find a form that
  fits them. A design that could belong to any product needs another try.
- **One family.** Pages can differ in layout and character. They share type, colour, depth and
  behaviour, so the reader never has to learn the app again.
- **Crafted.** Alignment, spacing, motion and small states are finished with care, in light and dark.

## How to explore

Start from the question that the reader has, not from a current page or part. Try forms that are
different from each other, not versions of one form. A timeline, a map, a graph or a new kind of
control is welcome when it explains the work better than text or a card does.

For a new page or a large change, show a mockup with real data before you build it. Early feedback
is cheap.

## Questions for a review

- What does the reader see first? Is it the most important thing?
- Can they understand the page without reading all of it?
- What can you remove with no loss?
- Does each colour, border, icon and movement carry meaning?
- Does it work with no data, with one item, and with a hundred?

These are questions, not rules. A good reason can win against any of them.

## Hard rules

These are defects, not matters of taste. Keep the list short, and do not add a preference to it.

- Do not join text with dots, as in "3 tasks . 2 done". Tested.
- Do not put a status dot beside a word, as in a dot and "Active". Tested.
- Take colours, text sizes and corners from the tokens, so both themes work. Add a token when the
  design needs a new value. Tested.
- Do not put a `surface` inside a `surface`. Tested on the main pages. One exception: on Work,
  the phase card of an active phase of a milestone delivery sits inside the milestone delivery
  card. The milestone delivery card is the one surface for that delivery.
- Do not use colour as the only signal.
- Keep text readable, and make every control work with a keyboard and on a touch screen.
- Do not put information only in a hover panel. The reader must also reach it with a click.

## Pull request card and Review tab

The card is above the tabs of every phase. It shows the logo, the title, the number with its link,
the checks, the review result and the size. It has one merge control, and the control is absent when
the phase is blocked or merged, or when GitHub data is unavailable. A merged phase shows the branch
that joins `main`, with the totals. The Review tab opens with a verdict heading. Below it, one ledger has a row
for Checks, Review, Mergeable, Change, Landing and Phase app. Each row shows a word state and
opens to its evidence; blocking findings start open. The Review row contains reviewer findings
and other attention items. A retained tour leads the tab: its scenarios sit in a rail with the
sentence as the title, and the selected scenario shows its clip and its Before and After images.
The changed screens of the fixed capture follow under "Other screens that changed". Without a
tour, UI changes hold the walkthrough and the Before and After screens; a capture without a video
shows the screens and no walkthrough player. Demos show a focused Before and After comparison
inside one surface with a scenario rail for multiple scenarios. Wide stages show the panes side
by side; narrow stages stack them.
The Change map summarizes affected areas, and the Gate receipt starts collapsed with check and
proof details available on demand.

- The card is one `surface`. Its graph, facts and control are not surfaces.
- The Checks row lists every check by its full name and duration, grouped by state. No name is
  truncated or lives only in a hover.
- A state has a word and an icon, and the check strip adds a pattern for a running check. Colour is
  never the only signal.
- The verdict and Landing row follow the backend merge decision. A blocked decision shows its
  reasons.
- The parts live in `src/lib/screens/review`, and `reviewModel.ts` holds the state logic.

## Shared parts

These are a starting point. Use one when it fits. Make a new one when it does not, and share it when
a second page needs it. They live in `src/lib/parts`, and a part carries its own styles where it can.

Run `npm run dev` and open `/gallery.html` to see them and the tokens in both themes. Add a new
shared part to this table and to `src/gallery/Gallery.svelte`. A test compares the two.

| Need                                          | Part                                                         |
| --------------------------------------------- | ------------------------------------------------------------ |
| Heading for a section, with an optional count | `SectionHeading`                                             |
| One discrete item, or one list                | `surface`, with `surface-list` for a list                    |
| Title row of a surface                        | `surface-band`                                               |
| Phase summary                                 | `PhaseCard`                                                  |
| Phases of a milestone or an effort            | `PhaseBranches`. A branch is always one phase                |
| Finished phases in a small space              | `PhaseStrip`                                                 |
| Item that waits on a person                   | `NeedTile`                                                   |
| More detail when the pointer is on a link     | `LinkPeek`, with a panel from `src/lib/screens/peeks`        |
| More detail behind a button                   | `Peek`                                                       |
| State of an item                              | `Status`. A state is a word, and only a problem gets a shape |
| Tag on an item                                | `Label`                                                      |
| Model that did some work                      | `ModelName`. Always the full name, with the provider icon    |
| List of items by state, with tabs and search  | `ItemList`. Ideas and Repairs both use it                    |
| Page of one item with a side column           | `ItemPage`. Ideas and Repairs both use it                    |
| Choice of an area                             | `AreaMenu`                                                   |
| Text field or select                          | `control`                                                    |
| Summary line of a phase or a merged change    | `CardRow`, with a `Fact` for each fact                       |
| Lines added and removed                       | `DiffSize`                                                   |
| Filter of a list, with counts                 | `FilterChips`                                                |
| Action                                        | `Button` from `src/lib/components/ui/button`                 |
| Tabs                                          | `Tabs` from `src/lib/components/ui/tabs`                     |
| Server data that is not here yet              | `Loadable`                                                   |
| Free text that is not here yet                | `LoadingLines`                                               |

## Loading

Every wait for server data looks the same. `Loadable` draws the real view with sample data and
puts bones where its text, icons and shapes are, so no one draws a skeleton by hand. A graph,
which is any `svg` larger than an icon, keeps its own shape and shows faintly.

- The title, tabs, search and filters show at once and work. Keep them outside `Loadable`.
- Only server data gets bones. A button or field inside a view stays as empty space.
- The caller handles errors and empty results. `Loadable` handles only the wait.
- The view takes its data from the snippet argument and has one root element.
- Sample data is typed with the API types, in `src/lib/parts/loading/samples.ts`.
- A part that fetches its own data calls `inSample()` and does not fetch for a sample.
- A mark that shows a job at work, such as a spinner in a check row, is not a loading state.

`src/loading.test.ts` checks that no source file has another loading message.

## Tokens

The tokens are in the `:root` and `html.dark` blocks of `src/tokens.css`. Dark is the default appearance.

| Token                                         | Use                                             |
| --------------------------------------------- | ----------------------------------------------- |
| `--text-xs` to `--text-3xl`                   | All text sizes                                  |
| `--corner-small`                              | Marks, inline code and thin bars                |
| `--corner`                                    | Small controls and menus                        |
| `--radius`                                    | Fields, graph cards and floating panels         |
| `--surface-radius`                            | `surface`                                       |
| `--pill`                                      | Pills, tab bars and round buttons               |
| `--selected`                                  | The selected tab                                |
| `--lift`, `--lift-panel`                      | Shadow of a surface, shadow of a floating panel |
| `--stage-done`, `--stage-now`, `--stage-idle` | Progress                                        |
| `--landed`                                    | A merged change, in the card and its graph      |
| `--fail`, `--fail-bg`                         | An actual block or failure only                 |
| `--diff-del`                                  | Lines removed in a diff, not a failure          |
