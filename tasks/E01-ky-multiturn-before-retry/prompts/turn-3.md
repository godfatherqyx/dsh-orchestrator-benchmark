# Turn 3/3: Public TypeScript types and documentation

Final requirements for this feature:

- Export a TypeScript type `BeforeRetryUpdate` (the `{options: ...}` value a hook can return) from the package, and accept it in the `BeforeRetryHook` return type (including async hooks).
- Ensure the type rejects options other than `onUploadProgress`, `onDownloadProgress`, `timeout`, `fetch`, and `throwHttpErrors`, rejects invalid value types (e.g. string `timeout` or `null` `fetch`), and accepts `undefined` for each of the five even with `exactOptionalPropertyTypes`.
- Document this capability in `readme.md` under the `beforeRetry` hook (including the upload-progress fallback example), and mention the fallback under `onUploadProgress`.

Run `npx ava` (skipping `test/browser.ts`), `npx tsc --project tsconfig.dist.json && npx tsc --project tsconfig.test.json`, and `npx tsc --project tsconfig.dist.json --noEmit` before finishing. Leave final changes in the working tree without committing.
