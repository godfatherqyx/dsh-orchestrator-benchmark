# Add `options.maxLevel` to `createSupportsColor`

Add an optional `maxLevel` option (`0 | 1 | 2 | 3`, i.e., `ColorSupportLevel`) to `Options` in `index.js` and `index.d.ts`:
- `maxLevel` only **clamps** the detected color level down (`Math.min(detectedLevel, maxLevel)`). It must **never** enable color when the terminal/stream has no color support (e.g. detected level `0` with `maxLevel: 2` must still return `false`).
- When clamped to `0` (e.g. `maxLevel: 0`), `createSupportsColor` must return `false` (the existing "no color" return value).
- When `maxLevel` is omitted (`undefined`), preserve existing behavior.
- The returned `ColorSupport` object's `level`, `hasBasic`, `has256`, and `has16m` flags must remain consistent with the clamped level.
- Ensure `npx xo`, `npx ava`, and `npx tsd` pass, and add tests covering `maxLevel`.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.
Environment: dependencies are installed in `node_modules`. Run `npx ava`, `npx xo`, and `npx tsd`.
