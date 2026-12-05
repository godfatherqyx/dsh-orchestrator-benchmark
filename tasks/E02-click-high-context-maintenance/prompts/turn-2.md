# Styled `Usage:` prefix makes the usage line wrap too early

Tools that theme Click's help output pass a coloured prefix to the help formatter, for example:

```python
formatter = click.HelpFormatter(width=40)
formatter.write_usage("cli", "[OPTIONS]", prefix="\x1b[38;2;38;139;210m\x1b[1mUsage:\x1b[0m ")
```

With a plain `"Usage: "` prefix the output is `Usage: cli [OPTIONS]` on one line. With the styled prefix, `[OPTIONS]` moves to a second line even though the visible text is just as short. Styled text in help bodies wraps too early in the same way, and a long styled word can be broken in the middle of an escape sequence.

The test suite contains failing tests that reproduce the problem. Fix the bug so that the whole test suite passes. Do not modify the existing tests.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: a virtual environment with the test tools is in `.venv`. Run the tests with `PYTHONPATH=src .venv/bin/python -m pytest -q tests`.
