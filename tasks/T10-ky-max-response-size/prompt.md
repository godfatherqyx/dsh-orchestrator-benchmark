# Add a `maxResponseSize` option

Applications that fetch from servers they do not fully trust need a way to cap how much response body Ky will read. Add a `maxResponseSize` option.

Specification:

**Option.** `maxResponseSize` — type `number`, default `Infinity`. Maximum response body size in bytes. It must be a non-negative safe integer or `Infinity`; any other value (negative, fractional, `NaN`, `-Infinity`, above `Number.MAX_SAFE_INTEGER`, a string, `null`) throws a `TypeError` synchronously when the request is created, before anything is fetched. `0` allows only empty bodies. A per-request value overrides an inherited one (`ky.create` / `ky.extend`).

**Counting.** The limit counts bytes from the response stream after decompression, independently of `Content-Length` (a body within the limit is never rejected because of its `Content-Length`, and a lying `Content-Length` does not let a larger body through). It counts bytes, not characters, and each chunk's actual length. Bodies exactly at the limit are allowed. Concurrent requests from one instance have independent counts, and the count starts again for each retry attempt (HTTP retries and forced retries).

**When it applies.** It applies as the body is consumed, including reads in `afterResponse` hooks (before cloning can buffer an oversized body), for responses returned or replaced by hooks, for every body shortcut method (`.json()`, `.text()`, `.arrayBuffer()`, `.blob()`, `.formData()`, `.bytes()`) and when Ky reads an error body to populate `HTTPError.data`. With `await ky(url)`, the response can resolve before the limit is exceeded; reading its body then rejects instead. Streaming responses are returned before completion and caller cancellation is forwarded to the source.

**Exceeding it.** Exceeding the limit cancels the source stream and throws a `ResponseSizeError`. It is never retried automatically. For an oversized JSON body the error is thrown before a custom `parseJson` is called. If the limit is exceeded while populating `error.data`, Ky throws `ResponseSizeError` instead of `HTTPError`. Errors from the source stream itself are preserved instead of being reported as size failures. Download progress (`onDownloadProgress`) must not report completion (`percent: 1`) when the limit is exceeded or the download is canceled.

**Hooks.** `beforeError` hooks receive a `ResponseSizeError` raised during the request lifecycle, can replace it, and run only once for it. Errors raised while consuming an already returned `Response` (for example `await (await ky(url)).text()`) are outside the request lifecycle and do not run `beforeError`; using a body shortcut like `await ky(url).json()` keeps them inside it. A size error refers to the request that was actually sent, including a replacement request from a `beforeRequest` hook.

**`ResponseSizeError`.** A new error class exported from the package, extending `KyError`, with `name` `'ResponseSizeError'`, a `request` property (the `KyRequest` that was sent) and a `maxResponseSize` property (the configured limit). Constructor: `new ResponseSizeError(request, maxResponseSize)`. Add an exported type guard `isResponseSizeError(error)` that works like the existing guards (it also recognises errors from another copy of Ky by `name` and `isKyError`), and make `isKyError` recognise it.

**Types and docs.** Add the option to the public `Options` type (`number | undefined`). Document the option, the error, the type guard, and the `HTTPError.data` and `beforeError` behaviour in the readme, next to the existing options and errors.

Existing behaviour without the option must not change.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: dependencies are installed in `node_modules`. Run the tests with `npx ava` (Playwright browser tests in `test/browser.ts` need browsers that are not installed; skip them), the type tests with `npx tsc --project tsconfig.test.json`, and the build check with `npx tsc --project tsconfig.dist.json --noEmit`.
