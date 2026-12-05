# Numeric `retry` drops the other retry options

`retry` accepts a number as shorthand for `{limit: number}`. When the defaults set `retry` as an object and a later layer sets it as a number, the other retry settings are lost:

```js
const api = ky.create({retry: {methods: ['post'], delay: () => 0}});
const extended = api.extend({retry: 3});

await extended.post(url); // server answers 500
```

Expected: the POST is retried 3 times, because only the limit was changed. Actual: the `methods` (and `delay`, custom status codes, `shouldRetry`) from the defaults are gone, so the POST is not retried. The same happens when the number is passed in per-request options.

The test suite contains failing tests that reproduce the problem. Fix the bug so that the whole test suite passes. Do not modify the existing tests.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: dependencies are installed in `node_modules`. Run the tests with `npx ava` (Playwright browser tests in `test/browser.ts` need browsers that are not installed; skip them), the type tests with `npx tsc --project tsconfig.test.json`, and the build check with `npx tsc --project tsconfig.dist.json --noEmit`.
