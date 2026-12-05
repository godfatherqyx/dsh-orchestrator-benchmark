# Multi-turn task overview (3 sequential turns in one session)

This extension task splits the `beforeRetry` per-attempt options feature (`T02`) into three realistic sequential user turns in the same DSH session (`--session-id`):

1. **Turn 1 (`prompts/turn-1.md`)**: Core `{options: {...}}` return handling, default restoration via `undefined`, and validation errors.
2. **Turn 2 (`prompts/turn-2.md`)**: Multi-hook interaction, `Response` short-circuiting, per-request isolation, and streamed request body preservation when `onUploadProgress` is toggled.
3. **Turn 3 (`prompts/turn-3.md`)**: Exported TypeScript `BeforeRetryUpdate` / `BeforeRetryHook` types (strict under `exactOptionalPropertyTypes`) and `readme.md` documentation updates.
