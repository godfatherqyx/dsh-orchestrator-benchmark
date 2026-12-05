# Allow `parse()` to be called more than once on the same program

Today a Commander program can only be parsed once: calling `.parse()` (or `.parseAsync()`) again keeps option values and other state from the previous call, and the Readme tells users to create a new program each time. Make repeated parsing work.

Required behaviour:

- Before every `parse()` / `parseAsync()` call after the first, the state from the previous parse is reset, so the result is the same as parsing with a fresh program. This covers option values and their sources (including defaults, negated options, variadic options and options with custom processing such as a collecting or counting function), the implied program name, `args`, `rawArgs` and `processedArgs`.
- Subcommands are handled lazily: a command's state is saved the first time that command takes part in a parse, and restored when it takes part in a later parse. A command that is not part of the current parse chain is not touched. A subcommand is reset before its `preSubcommand` hooks are called.
- Add two public methods to `Command`, available for subclasses that keep custom state: `saveStateBeforeParse()` (called the first time parse is called, to save state) and `restoreStateBeforeParse()` (restores state before parse calls after the first). Add them, with doc comments describing this lazy behaviour, to the TypeScript declarations in `typings/index.d.ts` as well.
- When `storeOptionsAsProperties()` is in use, option values live on the command object itself and cannot be reset safely: calling parse a second time must throw an error.
- Remove the Readme note that says parsing multiple times is not supported, and note in the `parse()` doc comment that it modifies the command by storing options.

Existing behaviour of a single parse must not change.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: dependencies are installed in `node_modules`. Run the tests with `npx jest`, the typings tests with `npx tsd`, and the type checks with `npx tsc -p tsconfig.js.json` and `npx tsc -p tsconfig.ts.json`.
