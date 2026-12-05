# Warn about parameter names that Click 9.0 will refuse

Click 9.0 is going to tighten how parameter names work (pallets/click#3827). Users need a deprecation period first, so the next 8.x release should warn them about code that will break.

Today Click accepts some names that cannot work as Python parameter names. For example `@click.argument("foo.bar")` or `@click.argument("0-file")` are accepted, and the value reaches the callback only through `**kwargs` under a name that is not a valid identifier.

What the 9.0 proposal in #3827 currently says, summarised from the discussion:

- Arguments and options must produce a valid Python identifier as their name. Names such as `0-file`, `foo.bar` and `foo bar` will be rejected.
- `expose_value=False` will no longer skip this check, and every argument and option needs at least one non-empty declaration.
- Explicit option names will be normalized like other declarations, so `--in-file` with the name `Input_File` will give `input_file`. Dashes still become underscores and names are still lower-cased.
- The proposal's title says names must be "non-keyword" identifiers, but in the discussion the author also noted that `from` and `in` are common option names and that rejecting keywords would block options like `--import` or `--from`.

Add deprecation warnings in Click 8.x for the names that Click 9.0 will refuse, so users see them before upgrading. Code that works today must keep working in 8.x. Document the change in the changelog (unreleased section of `CHANGES.md`) and in the upgrade guide (`docs/upgrade-guides.md`).

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: a virtual environment with the test tools is in `.venv`. Run the tests with `PYTHONPATH=src .venv/bin/python -m pytest -q tests`. Note that the test configuration turns warnings into errors.
