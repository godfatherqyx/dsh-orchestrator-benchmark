# Add `options.env` to `createSupportsColor`

In `index.js` and `index.d.ts`, `createSupportsColor(stream, options)` currently reads `process.env` directly at module load (`const {env} = process;`) and mutates module-level `flagForceColor` inside `_supportsColor`.

Add an optional `env` property to `Options` (`readonly env?: Record<string, string | undefined>;` in `index.d.ts`):
- When `options.env` is provided, color detection (`FORCE_COLOR`, `TERM`, `COLORTERM`, `TERM_PROGRAM`, `CI`, `TF_BUILD`/`AGENT_NAME`, `TEAMCITY_VERSION`, etc.) must read **only** from `options.env` and must **not** fall back to `process.env`.
- Consecutive calls with different `options.env` objects on the same stream/TTY configuration must remain completely isolated (no module-level cache/state leakage such as `flagForceColor` carrying over `FORCE_COLOR` from an earlier call).
- When `options.env` is omitted (`undefined`), preserve existing behavior (`process.env`).
- Ensure `npx xo`, `npx ava`, and `npx tsd` pass, and add unit/type tests.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.
Environment: dependencies are installed in `node_modules`. Run `npx ava`, `npx xo`, and `npx tsd`.
