# TypeScript and Svelte

- Use strict types. Give a one-line reason for any `any` or `@ts-ignore`.
- Use one component per `.svelte` file. Put tests beside the source as `*.test.ts`.
- Format with Biome.
- Read [DESIGN.md](DESIGN.md) before you change what the dashboard shows. Show a mockup and get
  approval before you write a new page, a new shared part or a new layout.
- Take colours, text sizes and corners from the tokens. `src/designRules.test.ts`,
  `src/typeScale.test.ts` and `src/separators.test.ts` check the source.
- Do not join text with dots and do not put a status dot beside a word, in the UI or in mockups.
- Run `npm run lint`, `npm run check`, and `npm test` here before closing frontend work.
- Add new dashboard screens to `e2e/design-rules.spec.ts` and to the seeded capture in
  `e2e/screens.capture.ts`.
