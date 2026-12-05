# Drop support for Python 3.10

Python 3.10 reaches end of life soon, and the maintainers have decided that the next Click release will require Python 3.11 or newer.

Remove Python 3.10 support from the project:

- Packaging metadata and every place that declares the supported Python versions (the project's `pyproject.toml`, including tool settings such as type-checker targets and the tox environment list, the CI workflow matrices, and the `pyproject.toml` files of the bundled examples).
- Code in `src/click` that exists only because of Python 3.10: compatibility branches, version checks that are always true or always false on 3.11+, and `typing_extensions` imports of names that the standard `typing` module provides from Python 3.11 on. Keep `typing_extensions` where a feature is newer than 3.11.
- Add a changelog entry to the unreleased section of `CHANGES.md`.

Behaviour on supported Python versions must not change, and the test suite and the strict mypy configuration must keep passing.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.

Environment: a virtual environment with the test tools is in `.venv`. Run the tests with `PYTHONPATH=src .venv/bin/python -m pytest -q tests` and the type check with `PYTHONPATH=src .venv/bin/python -m mypy`.
