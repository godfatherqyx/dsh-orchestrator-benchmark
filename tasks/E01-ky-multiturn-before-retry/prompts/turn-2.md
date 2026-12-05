# Turn 2/3: Multi-hook interaction, isolation, and request body preservation

Follow-up requirements on top of Turn 1:

- Remaining `beforeRetry` hooks still run and see the updated `onUploadProgress` / `onDownloadProgress` callbacks in their `options`, while `options` passed to hooks never include `timeout`, `fetch`, or `throwHttpErrors`.
- The updated options also apply when a later `beforeRetry` hook returns a `Response` for the retry.
- A change made for one request must not leak to other requests on the same Ky instance, and must not reset the retry count or retry limit.
- The request body must still be sent on retry, whether `onUploadProgress` is turned off or on.

Verify that existing `npx ava` tests (skipping `test/browser.ts`) and `npx tsc --project tsconfig.dist.json --noEmit` still pass. Do not commit.
