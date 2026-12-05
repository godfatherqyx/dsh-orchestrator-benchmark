# Short help is cut off at abbreviations

When a command has no explicit `short_help`, Click derives one from the first sentence of its help text. The first sentence is detected wrongly when it contains an abbreviation:

```python
@click.command(help="Weigh apples vs. pears.")
def weigh(): ...
```

The command list of the parent group shows `Weigh apples vs.` instead of `Weigh apples vs. pears.`. Some related edge cases of the same logic (very small widths, long or hyphenated words) are also wrong.

The test suite contains failing tests that reproduce the problem. Fix the bug so that the whole test suite passes. Do not modify the existing tests.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: a virtual environment with the test tools is in `.venv`. Run the tests with `PYTHONPATH=src .venv/bin/python -m pytest -q tests`.
