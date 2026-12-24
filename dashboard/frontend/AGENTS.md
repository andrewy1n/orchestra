# TypeScript and Svelte

- Use strict types. Give a one-line reason for any `any` or `@ts-ignore`.
- Use one component per `.svelte` file. Put tests beside the source as `*.test.ts`.
- Format with Biome.
- Do not use a middle dot or a bullet character as a separator in UI text or mockups.
  Use spacing, punctuation, columns or separate elements. `src/separators.test.ts` checks the UI source.
- Run `npm run lint`, `npm run check`, and `npm test` here before closing frontend work.
- Add new dashboard screens to the seeded capture in `e2e/screens.capture.ts`.
