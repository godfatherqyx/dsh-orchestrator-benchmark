# Turn 1/3: Let a `beforeRetry` hook override core retry options

Upload progress (`onUploadProgress`) needs a streamed request body. Chromium only sends streamed bodies over HTTP/2 or HTTP/3, so an upload with progress fails with a network error on an HTTP/1.1 connection. Users want to retry such an upload without upload progress, and also adjust per-attempt retry options from `beforeRetry`.

In this first turn, implement the core runtime mechanism in Ky:

- A `beforeRetry` hook may return `{options: {...}}` to change `onUploadProgress`, `onDownloadProgress`, `timeout`, `fetch`, or `throwHttpErrors` for this retry and subsequent retries of that request.
- Omitted options keep their current value. Passing `undefined` restores Ky's default, not the value configured on `ky.create()` or `ky.extend()`.
- Returning any other option key, or an invalid value for one of those five options, throws an error.

Existing behaviour must not change.

---

Work in the repository in the current directory. Leave your changes in the working tree; do not commit yet (more follow-up requirements will arrive in the next turns).

Environment: dependencies are installed in `node_modules`. You can verify with `npx ava` (skip Playwright tests in `test/browser.ts`) and `npx tsc --project tsconfig.dist.json --noEmit`.
