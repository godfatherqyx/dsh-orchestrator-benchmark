# Add `joinClasses` named export to `clsx/lite`

Add a named export `joinClasses` to the `clsx/lite` entry (`src/lite.js`) while keeping full backwards compatibility:
1. `clsx/lite` must continue exporting `clsx` (named) and `default` with unchanged behavior, and additionally export `joinClasses` (matching `clsx/lite` behavior: joins non-empty top-level string arguments with `' '`).
2. Both **ESM** (`dist/lite.mjs`) and **CommonJS** (`dist/lite.js`) built artifacts must expose `joinClasses`, `clsx`, and the default function (`require('clsx/lite').joinClasses`, `import { joinClasses } from 'clsx/lite'`). Update `bin/index.js` if needed and rebuild `dist/` via `npm run build`.
3. Update both TypeScript declaration files (`clsx.d.ts` and `clsx.d.mts`) so `joinClasses` is typed on `clsx/lite` (or exported alongside `clsx`).
4. Add a runnable JavaScript example in `readme.md` demonstrating `import { joinClasses } from 'clsx/lite';`.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.
Environment: dependencies are installed in `node_modules`. Build with `npm run build` and test with `node`.
