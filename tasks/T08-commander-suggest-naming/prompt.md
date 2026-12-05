# Make `lib/suggestSimilar.js` easier to read

`lib/suggestSimilar.js` produces the "(Did you mean ...?)" hints for mistyped commands and options. It works, but it is hard to follow on a first read: several names are single letters or say little about what they hold, and some of the logic and comments could be clearer.

Improve the readability of this file: better names, clearer structure and comments where they help. This is a cleanup, not a rewrite:

- Behaviour must stay exactly the same for every input, including the suggestion text and order.
- Keep the exported API (`suggestSimilar(word, candidates)`) unchanged.
- Change only `lib/suggestSimilar.js`, and keep it consistent with the code style of the rest of `lib/`. Lint and formatting checks must still pass.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: dependencies are installed in `node_modules`. Run the tests with `node --test`, lint with `npx eslint lib`, formatting with `npx prettier --check lib`, and the type check with `npx tsc -p tsconfig.js.json`.
