# Let a `beforeRetry` hook change options for the next attempts

Upload progress (`onUploadProgress`) needs a streamed request body. Chromium only sends streamed bodies over HTTP/2 or HTTP/3, so an upload with progress fails with a network error on an HTTP/1.1 connection. Users want to retry such an upload without upload progress, but a `beforeRetry` hook currently has no way to change options for the retry.

Add this to Ky. The behaviour should be:

- A `beforeRetry` hook may return `{options: {...}}` to change `onUploadProgress`, `onDownloadProgress`, `timeout`, `fetch`, or `throwHttpErrors` for this retry and the ones after it.
- Omitted options keep their value. `undefined` restores Ky's default, not the value from `ky.create()` or `ky.extend()`.
- Any other option, or an invalid value, throws an error.
- The remaining `beforeRetry` hooks still run, and see the new progress callbacks in their `options`. The `options` a hook receives never include `timeout`, `fetch`, or `throwHttpErrors`.
- The new options also apply when a later `beforeRetry` hook returns a `Response` for the retry.
- A change made for one request must not affect other requests made with the same instance, and must not reset the retry count or limit.
- The request body must still be sent on the retry, whether upload progress is turned off or on.
- Export a TypeScript type `BeforeRetryUpdate` (the `{options: ...}` value a hook can return) from the package, and accept it in the `BeforeRetryHook` return type, including for async hooks. The type must reject options other than the five above, reject invalid value types (for example a string `timeout` or a `null` `fetch`), and accept `undefined` for each of the five even with `exactOptionalPropertyTypes`.
- Document it in the readme under the `beforeRetry` hook, including the upload-progress example, and mention the fallback in the `onUploadProgress` docs.

Existing behaviour must not change.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: dependencies are installed in `node_modules`. Run the tests with `npx ava` (Playwright browser tests in `test/browser.ts` need browsers that are not installed; skip them), the type tests with `npx tsc --project tsconfig.test.json`, and the build check with `npx tsc --project tsconfig.dist.json --noEmit`.
