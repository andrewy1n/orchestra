# Dashboard design

The Work page is the reference. A new page must look like it came from the same set of parts.

Rules marked **tested** fail `npm test` or `npm run e2e`. A person must review the others.

## Before you write the code

For a new page, a new shared part, or a new layout:

1. Build a mockup from the parts in the gallery, with real data. Show it in light and dark.
2. Name each new part and say why no current part fits.
3. Get approval, then write the code.

A small change to a current part does not need a mockup. Review the result in the running app.

## Principles

- **Show, then tell.** Use progress, position and grouping before text. A page is not a dump of the record.
- **Short first, full text one step away.** Show the first sentence. Put the rest in a hover panel or on the detail page.
- **Lead with what needs action.** Phase progress and blockers come before history.
- **Space makes the groups.** Use a heading and a gap. Do not add a line or another box.
- **Few boxes.** Titles, section headings and descriptive text sit directly on the page.
- **Quiet colour.** Controls are neutral. Colour means progress, a block or a failure.

## Do not use

| Do not use                                                                 | Use instead                                                  | Check            |
| -------------------------------------------------------------------------- | ------------------------------------------------------------ | ---------------- |
| Text joined by a dot, such as a middle dot, a bullet or a spaced full stop | A comma, a sentence, a gap or a column                       | Tested           |
| A status marker: a dot beside a word, such as a dot and "Active"           | The word alone. Colour the word only for progress or failure | Tested           |
| A raw colour, text size or corner                                          | A token from `src/app.css`                                   | Tested           |
| A `surface` inside a `surface`                                             | A gap, or `surface-band` for the title row                   | Tested           |
| A check mark that decorates a finished item                                | The word "Done", or a muted progress colour                  | New files tested |
| Walls of text                                                              | One sentence and a link to the full text                     | Review           |
| A line between items                                                       | Space                                                        | Review           |
| A number in a circle                                                       | The plain number beside its label                            | Review           |
| A legend that the reader must decode                                       | A label on the thing itself                                  | Review           |
| A panel that opens at the bottom of the page                               | `Peek`, `LinkPeek` or the graph drawer beside the item       | Review           |
| A dropdown inside a card                                                   | A tab, a detail page or a hover panel                        | Review           |

## Which part to use

| Need                                          | Part                                                  |
| --------------------------------------------- | ----------------------------------------------------- |
| Heading for a section, with an optional count | `SectionHeading`                                      |
| One discrete item, or one list                | `surface`, with `surface-list` for a list             |
| Title row of a surface                        | `surface-band`                                        |
| Phase summary                                 | `PhaseCard`                                           |
| Item that waits on a person                   | `NeedTile`                                            |
| More detail when the pointer is on a link     | `LinkPeek`, with a panel from `src/lib/screens/peeks` |
| More detail behind a button                   | `Peek`                                                |
| Text field or select                          | `control`                                             |
| Action                                        | `Button` from `src/lib/components/ui/button`          |
| Tabs                                          | `Tabs` from `src/lib/components/ui/tabs`              |
| First load                                    | `LoadingSkeleton`                                     |

Run `npm run dev` and open `/gallery.html` to see these parts and the tokens in both themes. Add a
new shared part to this table and to `src/gallery/Gallery.svelte`. A test compares the two.

A hover panel repeats or shortens detail. Its link opens the full page, so touch users lose nothing.

An area is a folder of work. Do not draw it as a phase card.

## Tokens

The tokens are in the `:root` and `html.dark` blocks of `src/app.css`. Dark is the default appearance.

| Token                                         | Use                                             |
| --------------------------------------------- | ----------------------------------------------- |
| `--text-xs` to `--text-3xl`                   | All text sizes                                  |
| `--corner-small`                              | Marks, inline code and thin bars                |
| `--corner`                                    | Small controls and menus                        |
| `--radius`                                    | Fields, graph cards and floating panels         |
| `--surface-radius`                            | `surface`                                       |
| `--pill`                                      | Pills, tab bars and round buttons               |
| `--lift`, `--lift-panel`                      | Shadow of a surface, shadow of a floating panel |
| `--stage-done`, `--stage-now`, `--stage-idle` | Progress                                        |
| `--fail`, `--fail-bg`                         | An actual block or failure only                 |

Pair a status colour with its word, so colour is never the only signal.

## Page layout

Work puts phase progress first and keeps actions beside it on wider screens. Task and requirement
counts describe progress. Explicit gates appear as blockers, with draft check details in a panel.

Ideas groups results by type within an area. Each group starts with two ideas and expands on its
own. Search includes the full group.

A phase page opens on Overview: the task graph, the timeline, and for a done phase the deviations
and deferred work. Contract, Plan and Proof hold the full text.

Keep Work, Areas and Ideas visible at every width. At 900 CSS pixels and below, put the contextual
navigation behind a disclosure above the page. Target 320 CSS pixels for
[reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html), and keep horizontal scrolling
local to content that needs two dimensions. Navigation and primary controls use 44-pixel targets on
a touch screen.
