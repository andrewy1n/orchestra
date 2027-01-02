# TypeScript and Svelte

- Use strict types. Give a one-line reason for any `any` or `@ts-ignore`.
- Use one component per `.svelte` file. Put tests beside the source as `*.test.ts`.
- Format with Biome.
- Do not hide a failure in a `catch`. `npm run lint` rejects it. See
  [Fail-loud lint rules](../../docs/testing.md#fail-loud-lint-rules).
- Read [DESIGN.md](DESIGN.md) before you change what the dashboard shows. Show a mockup before you
  build a new page or make a large layout change.
- Take colours, text sizes and corners from the tokens. `src/designRules.test.ts`,
  `src/typeScale.test.ts` and `src/separators.test.ts` check the source.
- Do not join text with dots and do not put a status dot beside a word, in the UI or in mockups.
- Run `npm run lint`, `npm run check`, and `npm test` here before closing frontend work.
- Add new dashboard screens to `e2e/design-rules.spec.ts`, to `e2e/loading.spec.ts` and to the
  seeded capture in `e2e/screens.capture.ts`.
- A loading view draws the real parts with sample data. In a browser test, wait until no
  `[data-loading]` element is left before you read or measure a page.
- Seed each pull request state of the Review tab in `e2e/serve.py` (`REVIEW_STATES`). Switch the
  state of `bp-build` with `setReviewState` from `e2e/blueprint-support.ts`, and reset it to
  `default` in the same test. Keep the state logic of the card and the tab in `reviewModel.ts`
  with unit tests.
