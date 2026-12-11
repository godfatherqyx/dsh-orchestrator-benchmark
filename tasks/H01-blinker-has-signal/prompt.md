# Add `Namespace.has_signal(name)`

In `src/blinker/base.py`, `Namespace.signal(name, doc=None)` creates a new `NamedSignal` if `name` is not already present in the namespace. There is currently no dedicated method to check whether a signal name already exists in a `Namespace` without creating it.

Add `has_signal(self, name: str) -> bool` on `Namespace`:
- Return `True` if `name` is already registered in this `Namespace`, and `False` otherwise.
- Must **not** create a signal or mutate the namespace dictionary when checking.
- Each `Namespace` instance is independent.
- Add unit tests covering `has_signal`.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.
Environment: `.venv` is prepared with `pytest`. Run tests with `.venv/bin/python -m pytest -q`.
