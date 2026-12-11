# Add `clsx/join-strings` subpath entry

Add a new subpath entry `clsx/join-strings` to `clsx`:
1. Create `src/join-strings.js` exporting `joinStrings` (both named `export function joinStrings()` and `export default joinStrings`).
   - Joins **only non-empty top-level `string` arguments** separated by a single `' '` space.
   - Must **not** flatten arrays (arrays and objects are ignored).
   - Must **not** trim whitespace inside non-empty strings (e.g. `'  a  '` stays `'  a  '`; `''` is ignored).
   - Non-string values (`null`, `undefined`, booleans, numbers, objects, arrays) are ignored.
   - Returns `''` when no non-empty string arguments are passed.
2. Register `"./join-strings"` in `package.json` `exports` pointing to `./dist/join-strings.mjs` (import) and `./dist/join-strings.js` (default), with matching TypeScript declarations.
3. Update `bin/index.js` so `npm run build` bundles `src/join-strings.js` into `dist/join-strings.mjs` and `dist/join-strings.js`, and run `npm run build` so `dist/` is up to date.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.
Environment: dependencies are installed in `node_modules`. Build with `npm run build` and test with `node`.
